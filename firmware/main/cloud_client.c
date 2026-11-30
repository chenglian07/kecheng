/*
 * cloud_client.c — 本地服务器数据上传客户端
 *
 * 职责：
 *   1. 周期读取 QMA7981 加速度并上传到本地服务器（POST /api/ingest）
 *   2. 把 JPEG 图片上传到本地服务器（POST /api/images，multipart）
 *   3. WiFi 断开时暂停上传，重连后自动恢复
 *
 * 数据协议（本地服务器，与 cmd_poll.c 共用 SERVER_BASE_URL）：
 *   IMU上传:  POST /api/ingest  {"device_id":...,"sensor":"qma7981","ts_device":...,"ax":...}
 *   图片上传: POST /api/images  multipart/form-data (由 camera_upload.c 处理)
 *
 * 修改记录（2026-11-13）：
 *   - 移除公网 HTTPS 上传（CLOUD_BASE_URL / 123.58.43.162:8443）
 *   - 移除 Token 登录流程（本地服务器无需认证）
 *   - 所有 HTTP 请求统一走 SERVER_BASE_URL（本地 HTTP），释放 ESP32 TLS 资源
 */

#include "cloud_client.h"

#include "qma7981.h"
#include "wifi_conn.h"
#include "http_post.h"
#include "camera_upload.h"
#include "secrets.h"

#include <stdio.h>
#include <string.h>
#include <stdlib.h>

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"

static const char *TAG = "cloud_client";

/* 上传间隔（毫秒）— 本地服务器无配额限制，保持 30s */
#define CLOUD_UPLOAD_INTERVAL_MS 500

/* ---------- 运行状态 ---------- */
static volatile int s_upload_count = 0;
static SemaphoreHandle_t s_mutex = NULL;

/* 周期上报开关：cmd_poll.c 通过 cloud_client_set_reporting() 控制 */
static volatile bool s_reporting_enabled = true;

/* ---------- IMU 上传到本地 /api/ingest ---------- */

static esp_err_t upload_sample_local(const qma7981_accel_t *accel)
{
    double ts_device = (double)esp_timer_get_time() / 1.0e6;
    char json[320];
    snprintf(json, sizeof(json),
        "{\"device_id\":\"%s\","
        "\"sensor\":\"qma7981\","
        "\"ts_device\":%.3f,"
        "\"ax\":%.4f,\"ay\":%.4f,\"az\":%.4f,"
        "\"unit\":\"g\","
        "\"raw\":[%d,%d,%d],"
        "\"status\":\"ok\"}",
        DEVICE_ID, ts_device,
        (double)accel->ax, (double)accel->ay, (double)accel->az,
        accel->raw_x, accel->raw_y, accel->raw_z);

    char url[160];
    snprintf(url, sizeof(url), "%s/api/ingest", SERVER_BASE_URL);

    return http_post_json(url, json);
}

/* ---------- 图片上传到本地 /api/images（multipart，由 camera_upload.c 处理） ---------- */

esp_err_t cloud_client_upload_image(const uint8_t *jpeg_buf, size_t jpeg_len, double ts_device)
{
    if (!jpeg_buf || jpeg_len == 0) {
        return ESP_ERR_INVALID_ARG;
    }
    /* 直接调用 camera_upload_image()，它会把 multipart 发到 SERVER_BASE_URL/api/images */
    return camera_upload_image(jpeg_buf, jpeg_len, DEVICE_ID, NULL, SERVER_BASE_URL);
}

/* ---------- 后台上传任务 ---------- */

static void cloud_task(void *arg)
{
    (void)arg;
    ESP_LOGI(TAG, "upload task started, server=%s", SERVER_BASE_URL);

    while (1) {
        /* WiFi 断开：暂停上传，等待重连 */
        if (!wifi_is_connected()) {
            ESP_LOGW(TAG, "WiFi offline, pause upload");
            vTaskDelay(pdMS_TO_TICKS(5000));
            continue;
        }

        /* 周期上报开关：服务端 set_reporting 命令控制 */
        if (!s_reporting_enabled) {
            vTaskDelay(pdMS_TO_TICKS(CLOUD_UPLOAD_INTERVAL_MS));
            continue;
        }

        /* 读一次传感器 */
        qma7981_accel_t accel;
        esp_err_t ret = qma7981_read_accel(&accel);
        if (ret != ESP_OK) {
            ESP_LOGE(TAG, "read accel failed: %s, skip upload", esp_err_to_name(ret));
            vTaskDelay(pdMS_TO_TICKS(CLOUD_UPLOAD_INTERVAL_MS));
            continue;
        }

        /* 上传到本地服务器 */
        ret = upload_sample_local(&accel);
        if (ret == ESP_OK) {
            xSemaphoreTake(s_mutex, portMAX_DELAY);
            s_upload_count++;
            int cnt = s_upload_count;
            xSemaphoreGive(s_mutex);
            ESP_LOGI(TAG, "upload OK (count=%d, ax=%.3f ay=%.3f az=%.3f)",
                     cnt, (double)accel.ax, (double)accel.ay, (double)accel.az);
        } else {
            ESP_LOGW(TAG, "upload failed: %s", esp_err_to_name(ret));
        }

        vTaskDelay(pdMS_TO_TICKS(CLOUD_UPLOAD_INTERVAL_MS));
    }

    vTaskDelete(NULL);
}

/* ---------- 公共接口 ---------- */

esp_err_t cloud_client_init(void)
{
    if (s_mutex == NULL) {
        s_mutex = xSemaphoreCreateMutex();
        if (!s_mutex) {
            ESP_LOGE(TAG, "failed to create mutex");
            return ESP_ERR_NO_MEM;
        }
    }

    BaseType_t ret = xTaskCreate(cloud_task, "cloud_client", 8192, NULL, 2, NULL);
    if (ret != pdPASS) {
        ESP_LOGE(TAG, "failed to create cloud_client task");
        return ESP_FAIL;
    }
    ESP_LOGI(TAG, "cloud_client task created");
    return ESP_OK;
}

bool cloud_client_is_logged_in(void)
{
    /* 本地服务器无需登录，始终返回 true */
    return true;
}

int cloud_client_get_upload_count(void)
{
    return s_upload_count;
}

void cloud_client_set_reporting(bool enabled)
{
    s_reporting_enabled = enabled;
    ESP_LOGI(TAG, "periodic reporting %s (by set_reporting command)",
             enabled ? "RESUMED" : "PAUSED");
}

bool cloud_client_is_reporting(void)
{
    return s_reporting_enabled;
}
