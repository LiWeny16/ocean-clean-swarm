idf_component_register(SRCS "tracked_chassis.c"
                    INCLUDE_DIRS "."
                    PRIV_REQUIRES nvs_flash esp_driver_uart esp_driver_gpio light_control motion_control power_management)
