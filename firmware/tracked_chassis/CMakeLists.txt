# For more information about build system see
# https://docs.espressif.com/projects/esp-idf/en/latest/api-guides/build-system.html
# The following five lines of boilerplate have to be in your project's
# CMakeLists in this exact order for cmake to work correctly
cmake_minimum_required(VERSION 3.16)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(tracked_chassis)

# Workaround for legacy managed components on ESP-IDF v6.x
idf_component_get_property(led_strip_lib espressif__led_strip COMPONENT_LIB)
if(TARGET ${led_strip_lib})
    target_compile_options(${led_strip_lib} PRIVATE -include esp_heap_caps.h)
endif()

idf_component_get_property(led_indicator_lib espressif__led_indicator COMPONENT_LIB)
if(TARGET ${led_indicator_lib})
    idf_component_get_property(esp_driver_gpio_lib esp_driver_gpio COMPONENT_LIB)
    idf_component_get_property(esp_driver_ledc_lib esp_driver_ledc COMPONENT_LIB)
    target_link_libraries(${led_indicator_lib} PUBLIC ${esp_driver_gpio_lib} ${esp_driver_ledc_lib})
endif()
