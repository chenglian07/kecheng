/**
 * Week 7: Camera Image Upload — Multipart/form-data HTTP POST
 *
 * 构造 multipart/form-data 报文，将 JPEG 帧缓冲上传到
 * 服务器 POST /api/images?device_id=xxx&request_id=yyy
 *
 * Multipart 格式示例：
 *   --BOUNDARY\r\n
 *   Content-Disposition: form-data; name="file"; filename="capture.jpg"\r\n
 *   Content-Type: image/jpeg\r\n
 *   \r\n
 *   <binary JPEG data>
 *   \r\n--BOUNDARY--\r\n
 */

#include "camera_upload.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include <string.h>
#include <stdlib.h>
#include <stdio.h>

static const char *TAG = "cam_upload";

/* Multipart boundary（固定值，足够唯一即可） */
#define MP_BOUNDARY "----ESP32CamBoundary7f3a2c1e"

/* HTTP 超时（毫秒）— 图片上传需要更长时间 */
#define UPLOAD_TIMEOUT_MS  30000

esp_err_t camera_upload_image(const uint8_t *jpeg_buf,
                              size_t jpeg_len,
                              const char *device_id,
                              const char *request_id,
                              const char *server_url)
{
    if (!jpeg_buf || jpeg_len == 0 || !device_id || !server_url) {
        ESP_LOGE(TAG, "Invalid arguments");
        return ESP_ERR_INVALID_ARG;
    }

    /* ---- 1. 构造完整 URL ---- */
    char url[256];
    int url_len = snprintf(url, sizeof(url),
        "%s/api/images?device_id=%s",
        server_url, device_id);
    if (request_id && request_id[0] != '\0') {
        url_len += snprintf(url + url_len, sizeof(url) - url_len,
            "&request_id=%s", request_id);
    }
    ESP_LOGI(TAG, "Upload URL: %s", url);

    /* ---- 2. 构造 multipart body ---- */

    /* 头部（boundary + Content-Disposition + Content-Type + \r\n） */
    char header[512];
    int hdr_len = snprintf(header, sizeof(header),
        "--%s\r\n"
        "Content-Disposition: form-data; name=\"file\"; filename=\"capture.jpg\"\r\n"
        "Content-Type: image/jpeg\r\n"
        "\r\n",
        MP_BOUNDARY);

    /* 尾部（\r\n + closing boundary） */
    char footer[128];
    int ftr_len = snprintf(footer, sizeof(footer),
        "\r\n--%s--\r\n",
        MP_BOUNDARY);

    /* 总长度 = header + jpeg_data + footer */
    size_t total_len = (size_t)hdr_len + jpeg_len + (size_t)ftr_len;
    ESP_LOGI(TAG, "Multipart body: header=%d, jpeg=%zu, footer=%d, total=%zu bytes",
             hdr_len, jpeg_len, ftr_len, total_len);

    /* ---- 3. 分配并组装完整 body ---- */
    uint8_t *body = (uint8_t *)malloc(total_len);
    if (!body) {
        ESP_LOGE(TAG, "malloc(%zu) failed for multipart body", total_len);
        return ESP_ERR_NO_MEM;
    }

    /* 拼接：header | jpeg_data | footer */
    memcpy(body, header, hdr_len);
    memcpy(body + hdr_len, jpeg_buf, jpeg_len);
    memcpy(body + hdr_len + jpeg_len, footer, ftr_len);

    /* ---- 4. 发送 HTTP POST ---- */
    esp_http_client_config_t config = {
        .url = url,
        .method = HTTP_METHOD_POST,
        .timeout_ms = UPLOAD_TIMEOUT_MS,
        .transport_type = HTTP_TRANSPORT_OVER_TCP,
    };

    esp_http_client_handle_t client = esp_http_client_init(&config);
    if (!client) {
        ESP_LOGE(TAG, "HTTP client init failed");
        free(body);
        return ESP_FAIL;
    }

    /* 设置 Content-Type 为 multipart/form-data + boundary */
    char content_type[128];
    snprintf(content_type, sizeof(content_type),
             "multipart/form-data; boundary=%s", MP_BOUNDARY);
    esp_http_client_set_header(client, "Content-Type", content_type);

    /* 设置 POST body */
    esp_http_client_set_post_field(client, (const char *)body, (int)total_len);

    ESP_LOGI(TAG, "Uploading %zu bytes...", total_len);

    esp_err_t err = esp_http_client_perform(client);
    esp_err_t result = ESP_FAIL;

    if (err == ESP_OK) {
        int status = esp_http_client_get_status_code(client);
        ESP_LOGI(TAG, "HTTP POST %s -> %d", url, status);

        if (status >= 200 && status < 300) {
            /* 读取服务器响应（打印 file_path 等信息） */
            int content_length = esp_http_client_get_content_length(client);
            if (content_length > 0 && content_length < 2048) {
                char *resp_buf = (char *)malloc(content_length + 1);
                if (resp_buf) {
                    int read_len = esp_http_client_read_response(client, resp_buf, content_length);
                    if (read_len > 0) {
                        resp_buf[read_len] = '\0';
                        ESP_LOGI(TAG, "Server response: %s", resp_buf);
                    }
                    free(resp_buf);
                }
            }
            ESP_LOGI(TAG, "✅ Upload success!");
            result = ESP_OK;
        } else {
            ESP_LOGW(TAG, "❌ Upload failed: HTTP %d", status);
        }
    } else {
        ESP_LOGE(TAG, "❌ HTTP POST failed: %s", esp_err_to_name(err));
    }

    esp_http_client_cleanup(client);
    free(body);
    return result;
}
