/**
 * Week 7: Camera Image Upload via HTTP Multipart/form-data
 *
 * 向服务器 POST /api/images 上传图片。
 * 使用轻量级 C 实现构造 multipart/form-data 报文。
 */

#ifndef CAMERA_UPLOAD_H
#define CAMERA_UPLOAD_H

#include "esp_err.h"
#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief 上传 JPEG 图片到服务器 /api/images
 *
 * @param jpeg_buf    JPEG 数据缓冲区
 * @param jpeg_len    JPEG 数据长度
 * @param device_id   设备 ID（如 "esp32-s3-eye"）
 * @param request_id  可选的 request_id（可为 NULL）
 * @param server_url  服务器基础 URL（如 "http://10.1.41.154:8000"）
 * @return ESP_OK 上传成功（HTTP 2xx）
 */
esp_err_t camera_upload_image(const uint8_t *jpeg_buf,
                              size_t jpeg_len,
                              const char *device_id,
                              const char *request_id,
                              const char *server_url);

#ifdef __cplusplus
}
#endif

#endif /* CAMERA_UPLOAD_H */
