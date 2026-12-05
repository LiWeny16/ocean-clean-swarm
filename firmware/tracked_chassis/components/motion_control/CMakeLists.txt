idf_component_register(SRCS "motion_control.c"
                    INCLUDE_DIRS "include"
                    PRIV_REQUIRES esp_driver_ledc nvs_flash)
