/*
 * Minimal jpeg_decoder stub implementation.
 * Returns ESP_ERR_NOT_SUPPORTED - we only capture JPEG, no decoding.
 */
#include "jpeg_decoder.h"

esp_err_t esp_jpeg_decode(const esp_jpeg_image_cfg_t *cfg, esp_jpeg_image_output_t *outimg)
{
    (void)cfg;
    (void)outimg;
    return ESP_ERR_NOT_SUPPORTED;
}

esp_err_t esp_jpeg_get_image_info(const esp_jpeg_image_cfg_t *cfg, esp_jpeg_image_output_t *outimg)
{
    (void)cfg;
    (void)outimg;
    return ESP_ERR_NOT_SUPPORTED;
}
