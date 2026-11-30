/**
 * Week 7: OV2640 Camera Module Implementation
 */

#include "camera_module.h"
#include "esp_camera.h"
#include "esp_log.h"
#include <string.h>
#include <stdlib.h>

static const char *TAG = "camera";

/* ESP32-S3-EYE OV2640 pin mapping */
#define CAM_PIN_D0      11
#define CAM_PIN_D1       9
#define CAM_PIN_D2       8
#define CAM_PIN_D3      10
#define CAM_PIN_D4      12
#define CAM_PIN_D5      18
#define CAM_PIN_D6      17
#define CAM_PIN_D7      16
#define CAM_PIN_XCLK    15
#define CAM_PIN_PCLK    13
#define CAM_PIN_VSYNC    6
#define CAM_PIN_HREF     7
#define CAM_PIN_SDA      4    /* SIOD - shared with QMA7981 */
#define CAM_PIN_SCL      5    /* SIOC - shared with QMA7981 */
#define CAM_PIN_PWDN    -1
#define CAM_PIN_RESET   -1

static bool s_initialized = false;

esp_err_t camera_module_init(void)
{
    if (s_initialized) {
        ESP_LOGW(TAG, "Camera already initialized");
        return ESP_OK;
    }

    ESP_LOGI(TAG, "Initializing OV2640 camera (VGA JPEG, PSRAM fb)");

    camera_config_t config = {
        .pin_d0       = CAM_PIN_D0,
        .pin_d1       = CAM_PIN_D1,
        .pin_d2       = CAM_PIN_D2,
        .pin_d3       = CAM_PIN_D3,
        .pin_d4       = CAM_PIN_D4,
        .pin_d5       = CAM_PIN_D5,
        .pin_d6       = CAM_PIN_D6,
        .pin_d7       = CAM_PIN_D7,
        .pin_xclk     = CAM_PIN_XCLK,
        .pin_pclk     = CAM_PIN_PCLK,
        .pin_vsync    = CAM_PIN_VSYNC,
        .pin_href     = CAM_PIN_HREF,
        .pin_sccb_sda = CAM_PIN_SDA,
        .pin_sccb_scl = CAM_PIN_SCL,
        .pin_pwdn     = CAM_PIN_PWDN,
        .pin_reset    = CAM_PIN_RESET,

        .xclk_freq_hz = 20000000,           /* 20 MHz XCLK */

        /* PSRAM 帧缓冲：ESP32-S3-EYE 通常有 8MB PSRAM */
        .fb_location  = CAMERA_FB_IN_PSRAM,

        /* JPEG 输出，VGA 640x480 */
        .pixel_format = PIXFORMAT_JPEG,
        .frame_size   = FRAMESIZE_VGA,      /* 640x480 */
        .jpeg_quality = 12,                  /* 0-63, 越小质量越高 */

        /* 单帧缓冲（拍照模式，非连续流） */
        .fb_count     = 1,
        .grab_mode    = CAMERA_GRAB_WHEN_EMPTY,

        /* SCCB: 让 camera 组件自己初始化软件 I2C */
        .sccb_i2c_port = -1,
    };

    esp_err_t err = esp_camera_init(&config);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "Camera init failed: %s", esp_err_to_name(err));
        return err;
    }

    /* 可选：调整传感器参数 */
    sensor_t *s = esp_camera_sensor_get();
    if (s) {
        /* 关闭测试图案，使用真实画面 */
        s->set_brightness(s, 0);
        s->set_contrast(s, 0);
        s->set_saturation(s, 0);
        s->set_whitebal(s, 1);
        s->set_awb_gain(s, 1);
        s->set_exposure_ctrl(s, 1);
        s->set_aec2(s, 0);
        s->set_gain_ctrl(s, 1);
        s->set_hmirror(s, 0);
        s->set_vflip(s, 0);
    }

    s_initialized = true;
    ESP_LOGI(TAG, "Camera initialized OK (VGA JPEG, quality=12)");
    return ESP_OK;
}

esp_err_t camera_module_capture(uint8_t **out_buf, size_t *out_len)
{
    if (!s_initialized) {
        ESP_LOGE(TAG, "Camera not initialized");
        return ESP_ERR_INVALID_STATE;
    }
    if (!out_buf || !out_len) {
        return ESP_ERR_INVALID_ARG;
    }

    ESP_LOGI(TAG, "Taking photo...");

    camera_fb_t *fb = esp_camera_fb_get();
    if (!fb) {
        ESP_LOGE(TAG, "Camera capture failed (fb_get returned NULL)");
        return ESP_FAIL;
    }

    ESP_LOGI(TAG, "Captured: %zu bytes, %dx%d, format=%d",
             fb->len, fb->width, fb->height, fb->format);

    /* 验证是否为 JPEG（格式 6 = PIXFORMAT_JPEG） */
    if (fb->format != PIXFORMAT_JPEG) {
        ESP_LOGW(TAG, "Unexpected format %d, expected JPEG", fb->format);
    }

    /* 检查 JPEG 有效性（前两字节应为 FF D8） */
    if (fb->len < 2 || fb->buf[0] != 0xFF || fb->buf[1] != 0xD8) {
        ESP_LOGW(TAG, "JPEG header check: 0x%02X 0x%02X (expected FF D8)",
                 fb->buf[0], fb->buf[1]);
    }

    /* 将帧数据复制出来（out_buf 由调用者负责释放） */
    uint8_t *copy = (uint8_t *)malloc(fb->len);
    if (!copy) {
        ESP_LOGE(TAG, "malloc(%zu) failed for frame copy", fb->len);
        esp_camera_fb_return(fb);
        return ESP_ERR_NO_MEM;
    }
    memcpy(copy, fb->buf, fb->len);

    *out_buf = copy;
    *out_len = fb->len;

    /* 释放 camera 帧缓冲 */
    esp_camera_fb_return(fb);

    ESP_LOGI(TAG, "Frame copied: %zu bytes ready for upload", *out_len);
    return ESP_OK;
}

void camera_module_free_frame(void)
{
    /* out_buf 由 capture 分配（malloc），这里不需要额外操作
     * 调用者应直接 free(out_buf) */
}

void camera_module_get_resolution(int *width, int *height)
{
    if (width)  *width  = 640;
    if (height) *height = 480;
}
