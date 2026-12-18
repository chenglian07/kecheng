/*
 * cloud_client.c — 本地服务器数据上传客户端
 *
 * 职责：
 *   1. 周期读取 QMA7981 加速度并上传到本地服务器（POST /api/ingest）
 *   2. 把 JPEG 图片上传到本地服务器（POST /api/images，multipart）
 *   3. WiFi 断开时暂停上传，重连后自动恢复
 *   4. Week 14: 断网缓存 — 环形缓冲区缓存 20 条 IMU 数据，恢复后补传
 *
 * 数据协议（本地服务器，与 cmd_poll.c 共用 SERVER_BASE_URL）：
 *   IMU上传:  POST /api/ingest  {"device_id":...,"sensor":"qma7981","ts_device":...,"ax":...}
 *   图片上传: POST /api/images  multipart/form-data (由 camera_upload.c 处理)
 *
 * 修改记录（2026-11-13）：
 *   - 移除公网 HTTPS 上传（CLOUD_BASE_URL / 123.58.43.162:8443）
 *   - 移除 Token 登录流程（本地服务器无需认证）
 *   - 所有 HTTP 请求统一走 SERVER_BASE_URL（本地 HTTP），释放 ESP32 TLS 资源
 *
 * Week 14 修改记录：
 *   - 新增环形缓冲区（Ring Buffer），容量 20 条 IMU 数据
 *   - HTTP 上传失败时，数据存入缓冲区而非丢弃
 *   - 网络恢复后，优先补传缓冲区旧数据（保留原始 ts_device 时间戳）
 *   - 缓冲区满时覆盖最旧数据并打印警告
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

/* ---------- Week 14: 环形缓冲区（Ring Buffer） ---------- */
#define RING_BUF_CAPACITY 20

typedef struct {
    qma7981_accel_t accel;
    double ts_device;         /* 设备端原始时间戳（秒） */
} ring_buf_entry_t;

static ring_buf_entry_t s_ring_buf[RING_BUF_CAPACITY];
static int s_ring_head = 0;   /* 下一个写入位置 */
static int s_ring_count = 0;  /* 当前有效条目数 */

/* ---------- 运行状态 ---------- */
static volatile int s_upload_count = 0;
static volatile int s_backfill_count = 0;  /* Week 14: 补传成功计数 */
static SemaphoreHandle_t s_mutex = NULL;

/* 周期上报开关：cmd_poll.c 通过 cloud_client_set_reporting() 控制 */
static volatile bool s_reporting_enabled = true;

/* ---------- Week 14: 环形缓冲区操作 ---------- */

static void ring_buf_push(const qma7981_accel_t *accel, double ts)
{
    /* 调用者须持有 s_mutex */
    if (s_ring_count >= RING_BUF_CAPACITY) {
        /* 缓冲区满：覆盖最旧数据（head 位置即是最旧） */
        ESP_LOGW(TAG, "[Week14] Ring buffer FULL (%d/%d), overwriting oldest entry (ts=%.3f)",
                 s_ring_count, RING_BUF_CAPACITY, s_ring_buf[s_ring_head].ts_device);
        /* head 位置就是最旧的数据，直接覆盖 */
    } else {
        s_ring_count++;
    }
    s_ring_buf[s_ring_head].accel = *accel;
    s_ring_buf[s_ring_head].ts_device = ts;
    s_ring_head = (s_ring_head + 1) % RING_BUF_CAPACITY;
}

static bool ring_buf_peek_oldest(ring_buf_entry_t *out)
{
    /* 调用者须持有 s_mutex */
    if (s_ring_count == 0) return false;
    /* 最旧的数据在 (head - count + CAPACITY) % CAPACITY */
    int oldest_idx = (s_ring_head - s_ring_count + RING_BUF_CAPACITY) % RING_BUF_CAPACITY;
    *out = s_ring_buf[oldest_idx];
    return true;
}

static void ring_buf_pop_oldest(void)
{
    /* 调用者须持有 s_mutex */
    if (s_ring_count > 0) {
        s_ring_count--;
        /* count 减 1 即可，最旧条目自然被"遗忘" */
    }
}

/* ---------- IMU 上传到本地 /api/ingest ---------- */

static esp_err_t upload_sample_with_ts(const qma7981_accel_t *accel, double ts_device, bool is_backfill)
{
    char json[340];
    snprintf(json, sizeof(json),
        "{\"device_id\":\"%s\","
        "\"sensor\":\"qma7981\","
        "\"ts_device\":%.3f,"
        "\"ax\":%.4f,\"ay\":%.4f,\"az\":%.4f,"
        "\"unit\":\"g\","
        "\"raw\":[%d,%d,%d],"
        "\"status\":\"ok\","
        "\"is_backfill\":%s}",
        DEVICE_ID, ts_device,
        (double)accel->ax, (double)accel->ay, (double)accel->az,
        accel->raw_x, accel->raw_y, accel->raw_z,
        is_backfill ? "true" : "false");

    char url[160];
    snprintf(url, sizeof(url), "%s/api/ingest", SERVER_BASE_URL);

    return http_post_json(url, json);
}

static esp_err_t upload_sample_local(const qma7981_accel_t *accel)
{
    double ts_device = (double)esp_timer_get_time() / 1.0e6;
    return upload_sample_with_ts(accel, ts_device, false);
}

/* ---------- Week 14: 补传缓冲区中的旧数据 ---------- */

static void flush_ring_buffer(void)
{
    ring_buf_entry_t entry;
    int flushed = 0;

    while (1) {
        xSemaphoreTake(s_mutex, portMAX_DELAY);
        bool has_data = ring_buf_peek_oldest(&entry);
        xSemaphoreGive(s_mutex);

        if (!has_data) break;

        /* 用原始 ts_device 补传，并显式标记 is_backfill=true */
        esp_err_t ret = upload_sample_with_ts(&entry.accel, entry.ts_device, true);
        if (ret != ESP_OK) {
            ESP_LOGW(TAG, "[Week14] Backfill upload failed (ts=%.3f): %s, stop flushing",
                     entry.ts_device, esp_err_to_name(ret));
            break;  /* 网络又断了，停止补传 */
        }

        /* 补传成功，从缓冲区移除 */
        xSemaphoreTake(s_mutex, portMAX_DELAY);
        ring_buf_pop_oldest();
        flushed++;
        int remaining = s_ring_count;
        xSemaphoreGive(s_mutex);

        ESP_LOGI(TAG, "[Week14] Backfill OK (ts=%.3f, remaining=%d)", entry.ts_device, remaining);
        vTaskDelay(pdMS_TO_TICKS(100));  /* 补传间隔 100ms，避免洪泛服务器 */
    }

    if (flushed > 0) {
        xSemaphoreTake(s_mutex, portMAX_DELAY);
        s_backfill_count += flushed;
        xSemaphoreGive(s_mutex);
        ESP_LOGI(TAG, "[Week14] Flushed %d cached entries", flushed);
    }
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
    ESP_LOGI(TAG, "upload task started, server=%s (Week14: ring buffer capacity=%d)", SERVER_BASE_URL, RING_BUF_CAPACITY);

    while (1) {
        /* WiFi 断开：暂停上传，等待重连 */
        if (!wifi_is_connected()) {
            ESP_LOGW(TAG, "WiFi offline, pause upload");
            vTaskDelay(pdMS_TO_TICKS(5000));
            continue;
        }

        /* Week 14: 网络恢复后，优先补传缓冲区中的旧数据 */
        {
            int cached;
            xSemaphoreTake(s_mutex, portMAX_DELAY);
            cached = s_ring_count;
            xSemaphoreGive(s_mutex);
            if (cached > 0) {
                ESP_LOGI(TAG, "[Week14] Network recovered, %d cached entries to backfill", cached);
                flush_ring_buffer();
            }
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
            /* Week 14: 上传失败，将数据存入环形缓冲区 */
            double ts_now = (double)esp_timer_get_time() / 1.0e6;
            xSemaphoreTake(s_mutex, portMAX_DELAY);
            ring_buf_push(&accel, ts_now);
            int cached = s_ring_count;
            xSemaphoreGive(s_mutex);
            ESP_LOGW(TAG, "[Week14] Queueing data due to network error (ts=%.3f, cached=%d/%d)",
                     ts_now, cached, RING_BUF_CAPACITY);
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

int cloud_client_get_backfill_count(void)
{
    return s_backfill_count;
}

int cloud_client_get_cached_count(void)
{
    int c;
    xSemaphoreTake(s_mutex, portMAX_DELAY);
    c = s_ring_count;
    xSemaphoreGive(s_mutex);
    return c;
}
