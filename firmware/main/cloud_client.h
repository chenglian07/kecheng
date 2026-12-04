#ifndef CLOUD_CLIENT_H
#define CLOUD_CLIENT_H

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "esp_err.h"

/**
 * @brief 初始化数据上传客户端（创建后台上传任务）
 *
 * 自动执行: 定时读取传感器 -> 上传到本地服务器 /api/ingest
 * WiFi 断开时暂停，重连后自动恢复。
 * 所有上传走本地 HTTP（SERVER_BASE_URL），无需 HTTPS/Token。
 *
 * @return ESP_OK 任务创建成功
 */
esp_err_t cloud_client_init(void);

/**
 * @brief 查询是否已就绪（本地服务器无需登录，始终返回 true）
 */
bool cloud_client_is_logged_in(void);

/**
 * @brief 获取当前上传成功计数
 */
int cloud_client_get_upload_count(void);

/**
 * @brief 把一张 JPEG 图片以 multipart 上传到本地服务器 /api/images
 *
 * @param jpeg_buf   JPEG 二进制数据
 * @param jpeg_len   JPEG 字节数
 * @param ts_device  板端时间戳（秒）— 保留参数兼容性，实际由 camera_upload.c 处理
 * @return ESP_OK 上传成功
 */
esp_err_t cloud_client_upload_image(const uint8_t *jpeg_buf, size_t jpeg_len, double ts_device);

/**
 * @brief 设置周期上报开关（供 cmd_poll.c 的 set_reporting 命令调用）
 *
 * @param enabled  true = 允许周期上传，false = 暂停周期上传
 */
void cloud_client_set_reporting(bool enabled);

/**
 * @brief 查询周期上报是否启用
 * @return true = 正在上报
 */
bool cloud_client_is_reporting(void);

/**
 * @brief Week 14: 获取补传成功计数（断网恢复后补传到服务器的旧数据条数）
 */
int cloud_client_get_backfill_count(void);

/**
 * @brief Week 14: 获取当前缓冲区中待补传的数据条数
 */
int cloud_client_get_cached_count(void);

#endif /* CLOUD_CLIENT_H */
