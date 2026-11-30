/**
 * Week 7: OV2640 Camera Module for ESP32-S3-EYE
 *
 * ESP32-S3-EYE pin mapping (official):
 *   D0-D7:  GPIO11,9,8,10,12,18,17,16
 *   XCLK:   GPIO15
 *   PCLK:   GPIO13
 *   VSYNC:  GPIO6
 *   HREF:   GPIO7
 *   SIOD:   GPIO4  (shared with QMA7981 I2C SDA)
 *   SIOC:   GPIO5  (shared with QMA7981 I2C SCL)
 *   PWDN:   -1
 *   RESET:  -1
 *
 * I2C 共享说明：
 *   SIOD/SIOC 与 QMA7981 共用 GPIO4/GPIO5。
 *   解决方案：先初始化摄像头（esp32-camera 的 sccb-ng.c 会创建
 *   I2C master bus），然后 QMA7981 通过 i2c_master_get_bus_handle()
 *   获取该总线的句柄，将 QMA7981 设备挂载到同一条 I2C 总线上，
 *   实现真正的总线共享（而非各建各的）。
 */

#ifndef CAMERA_MODULE_H
#define CAMERA_MODULE_H

#include "esp_err.h"
#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief 初始化 OV2640 摄像头（VGA 640x480, JPEG, PSRAM 帧缓冲）
 *
 * 注意：必须在 QMA7981 I2C 初始化之前调用！
 *
 * @return ESP_OK 成功
 */
esp_err_t camera_module_init(void);

/**
 * @brief 抓拍一帧 JPEG 图片
 *
 * @param out_buf   输出：指向 JPEG 数据缓冲区的指针（内部分配，调用者需调用 camera_module_free_frame 释放）
 * @param out_len   输出：JPEG 数据长度
 * @return ESP_OK 成功
 */
esp_err_t camera_module_capture(uint8_t **out_buf, size_t *out_len);

/**
 * @brief 释放上一次 capture 分配的帧缓冲区
 */
void camera_module_free_frame(void);

/**
 * @brief 获取当前分辨率的宽和高
 */
void camera_module_get_resolution(int *width, int *height);

#ifdef __cplusplus
}
#endif

#endif /* CAMERA_MODULE_H */
