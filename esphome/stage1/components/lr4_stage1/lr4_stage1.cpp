#include "lr4_stage1.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "esphome/core/log.h"
#include "esphome/components/wifi/wifi_component.h"

#include "esp_app_desc.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_heap_caps.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "esp_random.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

namespace esphome {
namespace lr4_stage1 {

static const char *const TAG = "lr4_stage1";

static int hex_nibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

static std::string url_decode(const char *src) {
  std::string out;
  out.reserve(strlen(src));
  for (size_t i = 0; src[i] != '\0'; i++) {
    if (src[i] == '%' && src[i + 1] != '\0' && src[i + 2] != '\0') {
      int hi = hex_nibble(src[i + 1]);
      int lo = hex_nibble(src[i + 2]);
      if (hi >= 0 && lo >= 0) {
        out.push_back(static_cast<char>((hi << 4) | lo));
        i += 2;
        continue;
      }
    }
    out.push_back(src[i]);
  }
  return out;
}

static bool query_param(httpd_req_t *req, const char *key, std::string &out) {
  size_t qlen = httpd_req_get_url_query_len(req);
  if (qlen == 0 || qlen > 512) return false;
  std::string q(qlen + 1, '\0');
  if (httpd_req_get_url_query_str(req, &q[0], qlen + 1) != ESP_OK) return false;
  char val[256];
  if (httpd_query_key_value(q.c_str(), key, val, sizeof(val)) != ESP_OK) return false;
  out = url_decode(val);
  return true;
}

bool Lr4Stage1Component::check_token(httpd_req_t *req) const {
  std::string tok;
  if (!query_param(req, "token", tok)) return false;
  if (tok.size() != token_.size()) return false;
  uint8_t diff = 0;
  for (size_t i = 0; i < tok.size(); i++) {
    diff |= static_cast<uint8_t>(tok[i] ^ token_[i]);
  }
  return diff == 0;
}

static esp_err_t handle_info(httpd_req_t *req) {
  auto *self = static_cast<Lr4Stage1Component *>(req->user_ctx);
  if (!self->check_token(req)) {
    httpd_resp_send_err(req, HTTPD_403_FORBIDDEN, "forbidden");
    return ESP_OK;
  }

  esp_chip_info_t chip{};
  esp_chip_info(&chip);

  uint32_t flash_size = 0;
  uint32_t flash_phys = 0;
  uint32_t flash_id = 0;
  esp_flash_get_size(nullptr, &flash_size);
  esp_flash_get_physical_size(nullptr, &flash_phys);
  esp_flash_read_id(nullptr, &flash_id);

  const esp_partition_t *running = esp_ota_get_running_partition();
  const esp_partition_t *next_ota = esp_ota_get_next_update_partition(nullptr);
  const esp_app_desc_t *desc = esp_app_get_description();

  esp_ota_img_states_t run_state = ESP_OTA_IMG_UNDEFINED;
  esp_ota_img_states_t next_state = ESP_OTA_IMG_UNDEFINED;
  if (running) esp_ota_get_state_partition(running, &run_state);
  if (next_ota) esp_ota_get_state_partition(next_ota, &next_state);

  std::string body;
  body.reserve(2048);
  char buf[256];
  snprintf(buf, sizeof(buf),
           "{\"app_version\":\"%s\",\"idf_version\":\"%s\",\"free_heap\":%lu,"
           "\"chip_model\":%d,\"chip_rev\":%u,\"cores\":%u,"
           "\"flash_size\":%lu,\"flash_physical_size\":%lu,\"flash_id\":\"0x%06lx\",",
           desc ? desc->version : "", desc ? desc->idf_ver : "",
           static_cast<unsigned long>(esp_get_free_heap_size()),
           static_cast<int>(chip.model), static_cast<unsigned>(chip.revision),
           static_cast<unsigned>(chip.cores),
           static_cast<unsigned long>(flash_size),
           static_cast<unsigned long>(flash_phys),
           static_cast<unsigned long>(flash_id));
  body += buf;

  if (running) {
    snprintf(buf, sizeof(buf),
             "\"running\":{\"label\":\"%s\",\"type\":%d,\"subtype\":%d,\"address\":%lu,\"size\":%lu,\"state\":%d},",
             running->label, running->type, running->subtype,
             static_cast<unsigned long>(running->address),
             static_cast<unsigned long>(running->size),
             static_cast<int>(run_state));
    body += buf;
  }
  if (next_ota) {
    snprintf(buf, sizeof(buf),
             "\"next_ota\":{\"label\":\"%s\",\"type\":%d,\"subtype\":%d,\"address\":%lu,\"size\":%lu,\"state\":%d},",
             next_ota->label, next_ota->type, next_ota->subtype,
             static_cast<unsigned long>(next_ota->address),
             static_cast<unsigned long>(next_ota->size),
             static_cast<int>(next_state));
    body += buf;
  }

  body += "\"partitions\":[";
  bool first = true;
  esp_partition_iterator_t it =
      esp_partition_find(ESP_PARTITION_TYPE_ANY, ESP_PARTITION_SUBTYPE_ANY, nullptr);
  while (it != nullptr) {
    const esp_partition_t *p = esp_partition_get(it);
    if (p) {
      if (!first) body += ",";
      first = false;
      snprintf(buf, sizeof(buf),
               "{\"label\":\"%s\",\"type\":%d,\"subtype\":%d,\"address\":%lu,\"size\":%lu}",
               p->label, p->type, p->subtype,
               static_cast<unsigned long>(p->address),
               static_cast<unsigned long>(p->size));
      body += buf;
    }
    it = esp_partition_next(it);
  }
  body += "]}\n";

  httpd_resp_set_type(req, "application/json");
  httpd_resp_send(req, body.c_str(), body.size());
  return ESP_OK;
}

static esp_err_t handle_flash_read(httpd_req_t *req) {
  auto *self = static_cast<Lr4Stage1Component *>(req->user_ctx);
  if (!self->check_token(req)) {
    httpd_resp_send_err(req, HTTPD_403_FORBIDDEN, "forbidden");
    return ESP_OK;
  }

  uint32_t flash_size = 0;
  esp_flash_get_size(nullptr, &flash_size);

  uint32_t offset = 0;
  uint32_t length = flash_size;
  std::string s_off, s_len;
  if (query_param(req, "offset", s_off)) {
    offset = static_cast<uint32_t>(strtoul(s_off.c_str(), nullptr, 0));
  }
  if (query_param(req, "length", s_len)) {
    length = static_cast<uint32_t>(strtoul(s_len.c_str(), nullptr, 0));
  }
  if (offset > flash_size || length == 0 || length > flash_size - offset) {
    httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "range out of bounds");
    return ESP_OK;
  }

  httpd_resp_set_type(req, "application/octet-stream");
  char len_hdr[32];
  snprintf(len_hdr, sizeof(len_hdr), "%lu", static_cast<unsigned long>(length));
  httpd_resp_set_hdr(req, "X-Flash-Length", len_hdr);

  static constexpr size_t CHUNK = 4096;
  std::vector<uint8_t> buf(CHUNK);
  uint32_t sent = 0;
  while (sent < length) {
    uint32_t n = (length - sent > CHUNK) ? CHUNK : (length - sent);
    esp_err_t err = esp_flash_read(nullptr, buf.data(), offset + sent, n);
    if (err != ESP_OK) {
      ESP_LOGE(TAG, "esp_flash_read failed at 0x%lx: %d", static_cast<unsigned long>(offset + sent), err);
      httpd_resp_send_chunk(req, nullptr, 0);
      return ESP_FAIL;
    }
    if (httpd_resp_send_chunk(req, reinterpret_cast<const char *>(buf.data()), n) != ESP_OK) {
      return ESP_FAIL;
    }
    sent += n;
    if ((sent & 0xFFFF) == 0) {
      vTaskDelay(1);
    }
  }
  httpd_resp_send_chunk(req, nullptr, 0);
  return ESP_OK;
}

static void delayed_restart_task(void *) {
  vTaskDelay(pdMS_TO_TICKS(500));
  esp_restart();
}

static esp_err_t handle_boot_stock(httpd_req_t *req) {
  auto *self = static_cast<Lr4Stage1Component *>(req->user_ctx);
  if (!self->check_token(req)) {
    httpd_resp_send_err(req, HTTPD_403_FORBIDDEN, "forbidden");
    return ESP_OK;
  }

  const esp_partition_t *next_ota = esp_ota_get_next_update_partition(nullptr);
  if (!next_ota) {
    httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "no other ota slot");
    return ESP_OK;
  }
  esp_err_t err = esp_ota_set_boot_partition(next_ota);
  if (err != ESP_OK) {
    httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "set_boot_partition failed");
    return ESP_OK;
  }
  char body[128];
  snprintf(body, sizeof(body), "{\"rebooting_to\":\"%s\",\"address\":%lu}\n",
           next_ota->label, static_cast<unsigned long>(next_ota->address));
  httpd_resp_set_type(req, "application/json");
  httpd_resp_send(req, body, strlen(body));
  xTaskCreate(delayed_restart_task, "boot_stock", 2048, nullptr, 5, nullptr);
  return ESP_OK;
}

void Lr4Stage1Component::ensure_token_() {
  if (token_.size() >= 16) return;
  uint8_t raw[16];
  esp_fill_random(raw, sizeof(raw));
  char hex[33];
  for (size_t i = 0; i < sizeof(raw); i++) {
    snprintf(hex + (i * 2), 3, "%02x", raw[i]);
  }
  hex[32] = '\0';
  token_.assign(hex, 32);
}

void Lr4Stage1Component::setup() {
  ensure_token_();
  if (token_sensor_ != nullptr) {
    token_sensor_->publish_state(token_);
  }
}

void Lr4Stage1Component::loop() {
  if (started_) return;
  if (wifi::global_wifi_component != nullptr && wifi::global_wifi_component->is_connected()) {
    start_server_();
  }
}

void Lr4Stage1Component::start_server_() {
  ensure_token_();
  if (token_sensor_ != nullptr) {
    token_sensor_->publish_state(token_);
  }
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = port_;
  cfg.ctrl_port = 32769;
  cfg.stack_size = 6144;
  cfg.max_uri_handlers = 6;
  cfg.recv_wait_timeout = 10;
  cfg.send_wait_timeout = 30;
  esp_err_t err = httpd_start(&server_, &cfg);
  if (err != ESP_OK) {
    ESP_LOGE(TAG, "httpd_start failed: %d", err);
    return;
  }

  httpd_uri_t u_info = {"/info", HTTP_GET, handle_info, this};
  httpd_uri_t u_flash = {"/flash.bin", HTTP_GET, handle_flash_read, this};
  httpd_uri_t u_stock = {"/boot-stock", HTTP_POST, handle_boot_stock, this};
  httpd_register_uri_handler(server_, &u_info);
  httpd_register_uri_handler(server_, &u_flash);
  httpd_register_uri_handler(server_, &u_stock);
  started_ = true;
  ESP_LOGI(TAG, "Stage 1 backup server started on port %u", port_);
}

}  // namespace lr4_stage1
}  // namespace esphome
