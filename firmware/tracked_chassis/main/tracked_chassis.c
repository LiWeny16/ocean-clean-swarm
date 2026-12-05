#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/uart.h"
#include "driver/gpio.h"
#include "sdkconfig.h"
#include "esp_log.h"
#include "nvs_flash.h"
#include "light_control.h"
#include "motion_control.h"
#include "power_management.h"

static const char *TAG = "Tracked-Chassis";

#define UART_ECHO_TXD (GPIO_NUM_10)
#define UART_ECHO_RXD (GPIO_NUM_18)
#define UART_ECHO_RTS (-1)
#define UART_ECHO_CTS (-1)

#define ECHO_UART_PORT_NUM      (1)
#define ECHO_UART_BAUD_RATE     (115200)
#define ECHO_TASK_STACK_SIZE    (4096)
#define BUF_SIZE                (1024)
#define RX_CHUNK_SIZE           (128)
#define LEGACY_PKT_TIMEOUT_MS   (20)
#define MOTION_WATCHDOG_MS      (350)
#define TELEMETRY_INTERVAL_MS   (1000)

static void process_command_line(const char *line, bool *is_moving, TickType_t *last_motion_tick)
{
    char command = '\0';
    float value = 0.0f;
    float x_value = 0.0f;
    float y_value = 0.0f;

    if (sscanf(line, "x%f y%f", &x_value, &y_value) == 2) {
        ESP_LOGD(TAG, "Parsed x: %.2f, y: %.2f", x_value, y_value);
        spark_bot_motion_control(x_value, y_value);
        if (x_value == 0.0f && y_value == 0.0f) {
            *is_moving = false;
        } else {
            *is_moving = true;
            *last_motion_tick = xTaskGetTickCount();
        }
    } else if (sscanf(line, " %c%f", &command, &value) == 2) {
        ESP_LOGI(TAG, "Command: %c, Value: %.2f", command, value);
        if (command == 'w') {
            rgb_ws2812_mode_set((light_mode_t)value);
            set_power_current_light_mode((light_mode_t)value);
        } else if (command == 'c') {
            set_motor_speed_coefficients(value);
        } else if (command == 's') {
            set_global_speed_scale(value);
        } else if (command == 'm') {
            int mask = (int)value;
            set_motor_calibration((mask & 0x01) != 0, (mask & 0x02) != 0, (mask & 0x04) != 0);
        } else if (command == 'd') {
            spark_bot_dance();
        } else {
            ESP_LOGW(TAG, "Unknown command: %s", line);
        }
    } else {
        ESP_LOGW(TAG, "Unknown command: %s", line);
    }
}

static void echo_task(void *arg)
{
    /* Configure parameters of an UART driver,
     * communication pins and install the driver */
    uart_config_t uart_config = {
        .baud_rate = ECHO_UART_BAUD_RATE,
        .data_bits = UART_DATA_8_BITS,
        .parity    = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    int intr_alloc_flags = 0;

#if CONFIG_UART_ISR_IN_IRAM
    intr_alloc_flags = ESP_INTR_FLAG_IRAM;
#endif

    ESP_ERROR_CHECK(uart_driver_install(ECHO_UART_PORT_NUM, BUF_SIZE * 2, 0, 0, NULL, intr_alloc_flags));
    ESP_ERROR_CHECK(uart_param_config(ECHO_UART_PORT_NUM, &uart_config));
    ESP_ERROR_CHECK(uart_set_pin(ECHO_UART_PORT_NUM, UART_ECHO_TXD, UART_ECHO_RXD, UART_ECHO_RTS, UART_ECHO_CTS));

    static uint8_t rx_chunk[RX_CHUNK_SIZE];
    static char line_buf[BUF_SIZE];
    size_t line_len = 0;
    TickType_t last_rx_tick = 0;

    bool s_is_moving = false;
    TickType_t last_motion_tick = 0;
    TickType_t last_telemetry_tick = xTaskGetTickCount();

    while (1) {
        // Wait for the first byte (returns immediately on arrival) then drain all buffered bytes without blocking.
        int len = uart_read_bytes(ECHO_UART_PORT_NUM, rx_chunk, 1, pdMS_TO_TICKS(10));
        if (len == 1) {
            size_t buffered = 0;
            if (uart_get_buffered_data_len(ECHO_UART_PORT_NUM, &buffered) == ESP_OK && buffered > 0) {
                size_t to_read = buffered;
                if (to_read > sizeof(rx_chunk) - 1) {
                    to_read = sizeof(rx_chunk) - 1;
                }
                int extra = uart_read_bytes(ECHO_UART_PORT_NUM, rx_chunk + 1, to_read, 0);
                if (extra > 0) {
                    len += extra;
                }
            }
        }
        TickType_t now = xTaskGetTickCount();

        if (len > 0) {
            last_rx_tick = now;
            for (int i = 0; i < len; i++) {
                char ch = (char)rx_chunk[i];
                if (ch == '\n' || ch == '\r' || ch == '\0') {
                    if (line_len > 0) {
                        line_buf[line_len] = '\0';
                        process_command_line(line_buf, &s_is_moving, &last_motion_tick);
                        line_len = 0;
                    }
                } else {
                    if (line_len >= sizeof(line_buf) - 1) {
                        line_buf[line_len] = '\0';
                        process_command_line(line_buf, &s_is_moving, &last_motion_tick);
                        line_len = 0;
                    }
                    line_buf[line_len++] = ch;
                }
            }
        }

        // Flush legacy commands sent without a trailing newline after >30ms idle
        if (line_len > 0 && (now - last_rx_tick) >= pdMS_TO_TICKS(LEGACY_PKT_TIMEOUT_MS)) {
            line_buf[line_len] = '\0';
            process_command_line(line_buf, &s_is_moving, &last_motion_tick);
            line_len = 0;
        }

        if (s_is_moving && (now - last_motion_tick) >= pdMS_TO_TICKS(MOTION_WATCHDOG_MS)) {
            s_is_moving = false;
            spark_bot_motion_control(0, 0);
        }

        if ((now - last_telemetry_tick) >= pdMS_TO_TICKS(TELEMETRY_INTERVAL_MS)) {
            last_telemetry_tick = now;
            char telemetry_buf[32];
            int telemetry_len = snprintf(telemetry_buf, sizeof(telemetry_buf), "B:%d C:%d\n",
                                         power_get_battery_percent(), power_is_charging() ? 1 : 0);
            if (telemetry_len > 0) {
                size_t tx_len = (telemetry_len >= (int)sizeof(telemetry_buf))
                                    ? (sizeof(telemetry_buf) - 1)
                                    : (size_t)telemetry_len;
                uart_write_bytes(ECHO_UART_PORT_NUM, telemetry_buf, tx_len);
            }
        }
    }
}

void app_main(void)
{
    ESP_LOGI(TAG, "Let's go!");
    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);
    motor_ledc_init();
    rgb_ws2812_init();
    battery_voltage_monitor_start();
    xTaskCreate(echo_task, "uart_echo_task", ECHO_TASK_STACK_SIZE, NULL, 10, NULL);
}
