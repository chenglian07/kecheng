#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "qma7981.h"
#include "wifi_conn.h"
#include "cmd_poll.h"
#include "sos_button.h"
#include "sos_feedback.h"
#include "sos_event.h"

/* Week 7: Camera */
#include "camera_module.h"

/* 数据上传客户端（定时上传 IMU 到本地服务器） */
#include "cloud_client.h"

/* secrets.h 由使用者从 secrets_template.h 复制并填充 */
#include "secrets.h"

static const char *TAG = "main";

/* ---------- Week 7: 拍照上传函数 ---------- */

/**
 * @brief 拍一张照片并上传到本地服务器 /api/images
 *
 * 可在任何地方调用（启动时、按键触发、命令触发等）。
 * 需要 WiFi 已连接。
 *
 * @return ESP_OK 拍照+上传均成功
 */
esp_err_t take_and_upload_photo(void)
{
    if (!wifi_is_connected()) {
        ESP_LOGW(TAG, "WiFi not connected, skip photo upload");
        return ESP_ERR_INVALID_STATE;
    }

    uint8_t *jpeg_buf = NULL;
    size_t jpeg_len = 0;

    /* 1. 抓拍 */
    esp_err_t ret = camera_module_capture(&jpeg_buf, &jpeg_len);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Camera capture failed: %s", esp_err_to_name(ret));
        return ret;
    }

    ESP_LOGI(TAG, "Photo captured: %zu bytes, uploading to cloud...", jpeg_len);

    /* 2. 上传公网（Base64） */
    double ts_device = (double)esp_timer_get_time() / 1.0e6;
    ret = cloud_client_upload_image(jpeg_buf, jpeg_len, ts_device);

    /* 3. 释放帧缓冲 */
    free(jpeg_buf);

    if (ret == ESP_OK) {
        ESP_LOGI(TAG, "✅ Photo upload success!");
    } else {
        ESP_LOGW(TAG, "❌ Photo upload failed: %s", esp_err_to_name(ret));
    }

    return ret;
}

/* ---------- Week 3: SOS 按键回调 ---------- */

/**
 * @brief 按键按下时的回调函数
 *
 * 此函数在按键检测任务中调用，触发 SOS 求助事件。
 * 断网时仍可触发，进入 local_ack 状态。
 */
static void on_sos_button_pressed(bool pressed)
{
    if (pressed) {
        ESP_LOGI(TAG, "SOS button pressed, triggering event");
        sos_event_trigger();

        /* Week 7: 同时触发拍照上传 */
        ESP_LOGI(TAG, "SOS button also triggers photo capture");
        take_and_upload_photo();
    }
}

/* ---------- 串口 JSON 输出 ---------- */

/**
 * JSON 包含字段：
 *   device_id  — 设备标识
 *   sensor     — 传感器型号
 *   ts_device  — 板端时间戳（秒，自启动以来）
 *   ax/ay/az   — 三轴加速度（单位：g）
 *   unit       — 单位
 *   raw        — 14-bit 原始值数组 [x, y, z]
 *   status     — 状态："ok" / "read_error"
 */
static void print_json(const qma7981_accel_t *accel, const char *status)
{
    double ts_device = (double)esp_timer_get_time() / 1.0e6;

    printf("{\"device_id\":\"%s\","
           "\"sensor\":\"qma7981\","
           "\"ts_device\":%.3f,"
           "\"ax\":%.4f,\"ay\":%.4f,\"az\":%.4f,"
           "\"unit\":\"g\","
           "\"raw\":[%d,%d,%d],"
           "\"status\":\"%s\"}\n",
           DEVICE_ID,
           ts_device,
           (double)accel->ax,
           (double)accel->ay,
           (double)accel->az,
           accel->raw_x,
           accel->raw_y,
           accel->raw_z,
           status);
}

/* ---------- 主程序 ---------- */

void app_main(void)
{
    ESP_LOGI(TAG, "=== KECHENG Week7 (Camera) ===");
    ESP_LOGI(TAG, "device_id = %s", DEVICE_ID);
    ESP_LOGI(TAG, "I2C: SDA=GPIO4  SCL=GPIO5  target addr=0x%02X", QMA7981_ADDR);

    /* ---- 1. Week 7: 初始化摄像头（必须在 QMA7981 I2C 之前！） ---- */
    ESP_LOGI(TAG, "--- Week 7: Camera init ---");
    esp_err_t ret = camera_module_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "camera_module_init failed: %s", esp_err_to_name(ret));
        ESP_LOGW(TAG, "Camera disabled, continuing without camera support");
        /* 摄像头初始化失败不中止程序，继续运行 IMU 等功能 */
    }

    /* ---- 2. 初始化 I2C 总线 + QMA7981 ---- */
    ret = qma7981_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "qma7981_init failed, aborting");
        return;
    }

    /* ---- 2. I2C 扫描（基于 i2c_master_probe） ---- */
    qma7981_i2c_scan();

    /* ---- 3. 读取 Chip ID ---- */
    uint8_t chip_id = 0;
    ret = qma7981_get_chip_id(&chip_id);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "read CHIP_ID failed: %s", esp_err_to_name(ret));
        return;
    }

    if (chip_id == QMA7981_CHIP_ID_VAL) {
        ESP_LOGI(TAG, "QMA7981 CHIP_ID = 0x%02X (matched)", chip_id);
    } else if (chip_id == 0x00 || chip_id == 0xFF) {
        ESP_LOGW(TAG, "QMA7981 CHIP_ID = 0x%02X (bus may be faulty)", chip_id);
    } else {
        ESP_LOGI(TAG, "QMA7981 CHIP_ID = 0x%02X (unexpected, but non-zero)", chip_id);
    }

    /* ---- 4. Week 3: 初始化 SOS 反馈模块（LED/蜂鸣器，无硬件时仅串口） ---- */
    ret = sos_feedback_init();
    if (ret != ESP_OK) {
        ESP_LOGW(TAG, "sos_feedback_init failed: %s (continuing)", esp_err_to_name(ret));
    }

    /* ---- 5. Week 3: 初始化 SOS 事件模块 ---- */
    ret = sos_event_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "sos_event_init failed: %s", esp_err_to_name(ret));
    }

    /* ---- 6. Week 3: 初始化 SOS 按键（GPIO0 BOOT键，内部上拉） ---- */
    ret = sos_button_init(on_sos_button_pressed);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "sos_button_init failed: %s", esp_err_to_name(ret));
    }

    /* ---- 7. 连接 WiFi ---- */
    ESP_LOGI(TAG, "connecting WiFi...");
    ret = wifi_connect(20000);  /* 最多等 20 秒 */
    if (ret != ESP_OK) {
        ESP_LOGW(TAG, "WiFi connect failed, continue without network");
        ESP_LOGW(TAG, "SOS button still works in offline mode (local_ack only)");
    } else {
        ESP_LOGI(TAG, "WiFi connected, IP: %s", wifi_get_ip());

        /* ---- 数据上传任务：定时上传 IMU 到本地服务器（无条件直接启动） ---- */
        ESP_LOGI(TAG, "--- data upload client init ---");
        esp_err_t cloud_ret = cloud_client_init();
        if (cloud_ret != ESP_OK) {
            ESP_LOGW(TAG, "cloud_client_init failed: %s (continuing)",
                     esp_err_to_name(cloud_ret));
        }

        /* 启动命令轮询任务（接收 Web 下发的 take_photo 抓拍命令） */
        cmd_poll_start();
    }

    /* ---- 8. 循环读取加速度 + 串口输出 + HTTP 上传 ---- */
    ESP_LOGI(TAG, "--- start periodic reading (100ms interval, ~10Hz) ---");
    vTaskDelay(pdMS_TO_TICKS(100));

    while (1) {
        /* Week2: 如果周期上报被暂停，跳过本次上报但继续等待 */
        if (cmd_is_reporting_paused()) {
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }

        qma7981_accel_t accel;
        ret = qma7981_read_accel(&accel);

        if (ret == ESP_OK) {
            /* 串口输出 JSON（本地服务器上传由 cloud_client 后台任务负责，每 30s 一次） */
            print_json(&accel, "ok");
        } else {
            qma7981_accel_t dummy = {0};
            print_json(&dummy, "read_error");
            ESP_LOGE(TAG, "read error: %s", esp_err_to_name(ret));
        }

        vTaskDelay(pdMS_TO_TICKS(100));
    }
}