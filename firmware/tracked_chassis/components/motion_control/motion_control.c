/*
 * SPDX-FileCopyrightText: 2023-2024 Espressif Systems (Shanghai) CO LTD
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include "math.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "driver/ledc.h"
#include "esp_err.h"
#include "esp_log.h"
#include "nvs.h"
#include "motion_control.h"

#define LEDC_TIMER                  LEDC_TIMER_0
#define LEDC_MODE                   LEDC_LOW_SPEED_MODE
#define LEDC_DUTY_RES               LEDC_TIMER_13_BIT // Set duty resolution to 13 bits
#define LEDC_FREQUENCY              (4000) // Frequency in Hertz. Set frequency at 4 kHz

#define LEDC_CHANNEL_COUNT          (4)
#define LEDC_M1_CHANNEL_A           LEDC_CHANNEL_0
#define LEDC_M1_CHANNEL_B           LEDC_CHANNEL_1
#define LEDC_M2_CHANNEL_A           LEDC_CHANNEL_2
#define LEDC_M2_CHANNEL_B           LEDC_CHANNEL_3

#define LEDC_M1_CHANNEL_A_IO        (4)
#define LEDC_M1_CHANNEL_B_IO        (5)
#define LEDC_M2_CHANNEL_A_IO        (6)
#define LEDC_M2_CHANNEL_B_IO        (7)

static const char *TAG = "motion_control";

float m1_coefficient = 1.0;
float m2_coefficient = 1.0;
static volatile float s_speed_scale = 1.0f;
static volatile bool s_left_invert = false;
static volatile bool s_right_invert = true; // Right track motor (M2) hardware polarity is inverted relative to M1
static volatile bool s_swap_lr = false;
static volatile bool s_dance_abort = false;
static volatile bool s_dance_running = false;
static SemaphoreHandle_t s_motor_mutex = NULL;

static void load_motor_calibration_from_nvs(void)
{
    nvs_handle_t handle;
    esp_err_t err = nvs_open("chassis_cfg", NVS_READONLY, &handle);
    if (err != ESP_OK) {
        return;
    }
    uint8_t mask = 2;
    if (nvs_get_u8(handle, "motor_mask", &mask) == ESP_OK) {
        s_left_invert = (mask & 0x01) != 0;
        s_right_invert = (mask & 0x02) != 0;
        s_swap_lr = (mask & 0x04) != 0;
        ESP_LOGI(TAG, "Loaded motor calibration mask=%u (L_inv=%d R_inv=%d swap=%d)",
                 mask, s_left_invert, s_right_invert, s_swap_lr);
    }
    nvs_close(handle);
}

static void save_motor_calibration_to_nvs(uint8_t mask)
{
    nvs_handle_t handle;
    esp_err_t err = nvs_open("chassis_cfg", NVS_READWRITE, &handle);
    if (err != ESP_OK) {
        return;
    }
    if (nvs_set_u8(handle, "motor_mask", mask) == ESP_OK) {
        nvs_commit(handle);
    }
    nvs_close(handle);
}

void motor_ledc_init(void)
{
    if (s_motor_mutex == NULL) {
        s_motor_mutex = xSemaphoreCreateMutex();
        assert(s_motor_mutex != NULL);
    }
    load_motor_calibration_from_nvs();
    // Prepare and then apply the LEDC PWM timer configuration
    ledc_timer_config_t ledc_timer = {
        .speed_mode       = LEDC_MODE,
        .timer_num        = LEDC_TIMER,
        .duty_resolution  = LEDC_DUTY_RES,
        .freq_hz          = LEDC_FREQUENCY,  // Set output frequency at 4 kHz
        .clk_cfg          = LEDC_AUTO_CLK
    };
    ESP_ERROR_CHECK(ledc_timer_config(&ledc_timer));

    // Array of channel configurations for easy iteration
    const uint8_t motor_ledc_channel[LEDC_CHANNEL_COUNT] = {LEDC_M1_CHANNEL_A, LEDC_M1_CHANNEL_B, LEDC_M2_CHANNEL_A, LEDC_M2_CHANNEL_B};
    const int32_t ledc_channel_pins[LEDC_CHANNEL_COUNT] = {LEDC_M1_CHANNEL_A_IO, LEDC_M1_CHANNEL_B_IO, LEDC_M2_CHANNEL_A_IO, LEDC_M2_CHANNEL_B_IO};
    for (int i = 0; i < LEDC_CHANNEL_COUNT; i++) {
        ledc_channel_config_t ledc_channel = {
            .speed_mode     = LEDC_MODE,
            .channel        = motor_ledc_channel[i], // Assuming channel values increment for each new channel
            .timer_sel      = LEDC_TIMER,
            .intr_type      = LEDC_INTR_DISABLE,
            .gpio_num       = ledc_channel_pins[i],
            .duty           = 0, // Set duty to 0%
            .hpoint         = 0
        };
        ESP_ERROR_CHECK(ledc_channel_config(&ledc_channel));
    }
}

#define MOTOR_MIN_EFFECTIVE_DUTY    (24)

static int apply_motor_deadband(int speed)
{
    if (speed == 0) {
        return 0;
    }
    int mag = (speed > 0) ? speed : -speed;
    if (mag > MOTOR_SPEED_MAX) {
        mag = MOTOR_SPEED_MAX;
    }
    // Map [1..100] linearly to [MOTOR_MIN_EFFECTIVE_DUTY..100] so small stick throws overcome track stiction.
    int effective = MOTOR_MIN_EFFECTIVE_DUTY + ((mag * (MOTOR_SPEED_MAX - MOTOR_MIN_EFFECTIVE_DUTY)) / MOTOR_SPEED_MAX);
    return (speed > 0) ? effective : -effective;
}

static void set_left_motor_speed(int speed)
{
    speed = apply_motor_deadband(speed);
    if (speed >= 0) {
        uint32_t m1a_duty = (uint32_t)((speed * m1_coefficient * 8192) / 100);
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M1_CHANNEL_A, m1a_duty));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M1_CHANNEL_A));
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M1_CHANNEL_B, 0));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M1_CHANNEL_B));
    } else {
        uint32_t m1b_duty = (uint32_t)((-speed * m1_coefficient * 8192) / 100);
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M1_CHANNEL_A, 0));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M1_CHANNEL_A));
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M1_CHANNEL_B, m1b_duty));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M1_CHANNEL_B));
    }
}

static void set_right_motor_speed(int speed)
{
    speed = apply_motor_deadband(speed);
    if (speed >= 0) {
        uint32_t m2a_duty = (uint32_t)((speed * m2_coefficient * 8192) / 100);
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M2_CHANNEL_A, m2a_duty));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M2_CHANNEL_A));
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M2_CHANNEL_B, 0));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M2_CHANNEL_B));
    } else {
        uint32_t m2b_duty = (uint32_t)((-speed * m2_coefficient * 8192) / 100);
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M2_CHANNEL_A, 0));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M2_CHANNEL_A));
        ESP_ERROR_CHECK(ledc_set_duty(LEDC_MODE, LEDC_M2_CHANNEL_B, m2b_duty));
        ESP_ERROR_CHECK(ledc_update_duty(LEDC_MODE, LEDC_M2_CHANNEL_B));
    }
}

static int clamp_motor_speed(int speed)
{
    if (speed > MOTOR_SPEED_MAX) {
        return MOTOR_SPEED_MAX;
    }
    if (speed < -MOTOR_SPEED_MAX) {
        return -MOTOR_SPEED_MAX;
    }
    return speed;
}

static void apply_motor_outputs(int logical_left, int logical_right)
{
    int m1_speed = clamp_motor_speed(logical_left);
    int m2_speed = clamp_motor_speed(logical_right);

    if (s_left_invert) {
        m1_speed = -m1_speed;
    }
    if (s_right_invert) {
        m2_speed = -m2_speed;
    }
    if (s_swap_lr) {
        int tmp = m1_speed;
        m1_speed = m2_speed;
        m2_speed = tmp;
    }

    set_left_motor_speed(m1_speed);
    set_right_motor_speed(m2_speed);
}

void spark_bot_motion_control(float x, float y)
{
    s_dance_abort = true;

    if (isnan(x)) x = 0.0f;
    if (isnan(y)) y = 0.0f;
    if (x > 1.0f) x = 1.0f; else if (x < -1.0f) x = -1.0f;
    if (y > 1.0f) y = 1.0f; else if (y < -1.0f) y = -1.0f;

    // Mild progressive expo curve keeps low-speed micro-adjustments smooth while reaching full power at 1.0.
    float curved_y = y * (0.65f + 0.35f * fabsf(y));
    float curved_x = x * (0.60f + 0.40f * fabsf(x));

    float scale = s_speed_scale;
    float max_allowed = MOTOR_SPEED_MAX * scale;
    float raw_left = (curved_y + curved_x) * max_allowed;
    float raw_right = (curved_y - curved_x) * max_allowed;

    // Preserve differential steering curvature when combined throttle + yaw exceeds max speed.
    float peak = fmaxf(fabsf(raw_left), fabsf(raw_right));
    if (peak > max_allowed && peak > 0.0f) {
        float ratio = max_allowed / peak;
        raw_left *= ratio;
        raw_right *= ratio;
    }

    int left_speed = (int)lroundf(raw_left);
    int right_speed = (int)lroundf(raw_right);

    if (s_motor_mutex != NULL) {
        xSemaphoreTake(s_motor_mutex, portMAX_DELAY);
    }
    apply_motor_outputs(left_speed, right_speed);
    if (s_motor_mutex != NULL) {
        xSemaphoreGive(s_motor_mutex);
    }
}

void set_motor_calibration(bool left_invert, bool right_invert, bool swap_lr)
{
    s_left_invert = left_invert;
    s_right_invert = right_invert;
    s_swap_lr = swap_lr;
    uint8_t mask = get_motor_calibration_mask();
    save_motor_calibration_to_nvs(mask);
    ESP_LOGI(TAG, "Updated motor calibration mask=%u (L_inv=%d R_inv=%d swap=%d)",
             mask, left_invert, right_invert, swap_lr);
}

uint8_t get_motor_calibration_mask(void)
{
    return (uint8_t)((s_left_invert ? 0x01 : 0) |
                     (s_right_invert ? 0x02 : 0) |
                     (s_swap_lr ? 0x04 : 0));
}

void set_global_speed_scale(float scale)
{
    if (isnan(scale)) {
        return;
    }
    if (scale < 0.2f) {
        scale = 0.2f;
    } else if (scale > 1.0f) {
        scale = 1.0f;
    }
    s_speed_scale = scale;
}

void set_motor_speed_coefficients(float coefficient)
{
    if (coefficient < 0) {
        if (m1_coefficient >= 0.7) {
            m1_coefficient -= 0.025;
        }
        m2_coefficient = 1.0;
    } else {
        if (m2_coefficient >= 0.7) {
            m2_coefficient -= 0.025;
        }
        m1_coefficient = 1.0;
    }
    printf("m1_coefficient = %f, m2_coefficient = %f\n", m1_coefficient, m2_coefficient);
}

typedef struct {
    int         left_speed;
    int         right_speed;
    uint16_t    time;
} dance_motion_t;

static void dance_task(void *arg)
{
    // 使用左右履带速度和时间定义舞蹈动作
    static const dance_motion_t dance_moves[] = {
        // 第一段舞蹈
        {MOTOR_SPEED_MAX, MOTOR_SPEED_MAX, 1000},  // 向前快速移动 1 秒
        {MOTOR_SPEED_80, -MOTOR_SPEED_80, 800},    // 左转，0.8 秒
        {-MOTOR_SPEED_60, -MOTOR_SPEED_60, 1200},  // 向后慢速移动 1.2 秒
        {-MOTOR_SPEED_80, MOTOR_SPEED_80, 800},    // 右转，0.8 秒
        {MOTOR_SPEED_80, MOTOR_SPEED_80, 1000},    // 向前中速移动 1 秒
        {-MOTOR_SPEED_80, MOTOR_SPEED_80, 800},    // 右转，0.8 秒
        {-MOTOR_SPEED_MAX, -MOTOR_SPEED_MAX, 1000},// 向后快速移动 1 秒
        {MOTOR_SPEED_80, -MOTOR_SPEED_80, 800},    // 左转，0.8 秒
        {0, 0, 500},                               // 停止，0.5 秒

        // 逆向动作，确保回到起点
        {-MOTOR_SPEED_80, MOTOR_SPEED_80, 800},    // 右转，0.8 秒
        {MOTOR_SPEED_MAX, MOTOR_SPEED_MAX, 1000},  // 向前快速移动 1 秒
        {MOTOR_SPEED_80, -MOTOR_SPEED_80, 800},    // 左转，0.8 秒
        {-MOTOR_SPEED_80, -MOTOR_SPEED_80, 1000},  // 向后中速移动 1 秒
        {MOTOR_SPEED_80, -MOTOR_SPEED_80, 800},    // 左转，0.8 秒
        {MOTOR_SPEED_60, MOTOR_SPEED_60, 1200},    // 向前慢速移动 1.2 秒
        {-MOTOR_SPEED_80, MOTOR_SPEED_80, 800},    // 右转，0.8 秒
        {-MOTOR_SPEED_MAX, -MOTOR_SPEED_MAX, 1000},// 向后快速移动 1 秒
        {0, 0, 500},                               // 停止，0.5 秒
    };

    // 遍历动作列表并执行
    for (size_t i = 0; i < sizeof(dance_moves) / sizeof(dance_moves[0]); i++) {
        if (s_dance_abort) {
            break;
        }

        // 控制左右电机速度（持有互斥锁时再次确认未中止，防止覆盖新的运动指令）
        if (s_motor_mutex != NULL) {
            xSemaphoreTake(s_motor_mutex, portMAX_DELAY);
        }
        if (!s_dance_abort) {
            apply_motor_outputs(dance_moves[i].left_speed, dance_moves[i].right_speed);
        }
        if (s_motor_mutex != NULL) {
            xSemaphoreGive(s_motor_mutex);
        }

        // 按 50ms 切片延时，便于及时响应外部中止
        uint16_t remaining = dance_moves[i].time;
        while (remaining > 0 && !s_dance_abort) {
            uint16_t slice = (remaining > 50) ? 50 : remaining;
            vTaskDelay(pdMS_TO_TICKS(slice));
            remaining -= slice;
        }

        // 停止电机的PWM输出（仅在未被外部运动指令接管时清零）
        if (s_motor_mutex != NULL) {
            xSemaphoreTake(s_motor_mutex, portMAX_DELAY);
        }
        if (!s_dance_abort) {
            apply_motor_outputs(0, 0);
        }
        if (s_motor_mutex != NULL) {
            xSemaphoreGive(s_motor_mutex);
        }

        if (s_dance_abort) {
            break;
        }
    }

    s_dance_running = false;
    vTaskDelete(NULL);
}

void spark_bot_dance(void)
{
    if (s_dance_running) {
        return;
    }
    s_dance_abort = false;
    s_dance_running = true;
    if (xTaskCreate(dance_task, "dance_task", 2048, NULL, 5, NULL) != pdPASS) {
        s_dance_running = false;
        ESP_LOGE(TAG, "Failed to create dance_task");
    }
}

