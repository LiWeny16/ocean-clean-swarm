#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

void set_power_current_light_mode(light_mode_t mode);
void battery_voltage_monitor_start(void);
int power_get_battery_percent(void);
bool power_is_charging(void);

#ifdef __cplusplus
}
#endif
