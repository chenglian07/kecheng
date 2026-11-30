idf_component_register(SRCS "main.c" "qma7981.c" "wifi_conn.c" "http_post.c" "http_get.c" "cmd_poll.c"
                            "sos_button.c" "sos_feedback.c" "sos_event.c"
                            "camera_module.c" "camera_upload.c"
                            "cloud_client.c"
                    INCLUDE_DIRS "."
                    REQUIRES esp_driver_i2c
                             esp_driver_gpio
                             esp_event
                             esp_http_client
                             esp_netif
                             esp_timer
                             esp_wifi
                             json
                             nvs_flash
                             esp32-camera)
