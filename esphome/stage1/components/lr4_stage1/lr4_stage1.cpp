// Stage 1 is a guest in a stock robot's flash. Until the integration has stored a verified
// backup it must change nothing that cannot be undone by a reboot:
//  * it never confirms itself, so any reset, crash or power cut boots stock again;
//  * it refuses OTA, which would overwrite the only copy of the stock firmware;
//  * it never erases NVS, where the stock firmware keeps the robot's identity.
// The linker's --wrap option (see __init__.py) routes ESPHome's own calls through here.

#include "lr4_stage1.h"

#include <cstdint>
#include <cstring>
#include <memory>
#include <new>

#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "esphome/components/wifi/wifi_component.h"

#include "esp_app_desc.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_heap_caps.h"
#include "esp_image_format.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "esp_random.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

extern "C" {
esp_err_t __real_esp_ota_mark_app_valid_cancel_rollback(void);
esp_err_t __real_esp_ota_resume(const esp_partition_t *partition, const size_t erase_size,
                                const size_t image_offset, esp_ota_handle_t *out_handle);
}

namespace esphome::lr4_stage1 {

static const char *const TAG = "lr4_stage1";
static constexpr size_t FLASH_CHUNK = 4096;
static constexpr size_t MAX_TOKEN = 64;

static std::atomic<bool> s_unlocked{false};

static bool running_state_is(esp_ota_img_states_t wanted) {
  esp_ota_img_states_t state = ESP_OTA_IMG_UNDEFINED;
  return esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK && state == wanted;
}

bool ota_unlocked() { return s_unlocked.load() || running_state_is(ESP_OTA_IMG_VALID); }

static bool query_param(httpd_req_t *req, const char *key, char *out, size_t size) {
  char query[192];
  // A longer query is truncated and reported as an error.
  if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK)
    return false;
  return httpd_query_key_value(query, key, out, size) == ESP_OK;
}

// Decimal digits only; strtoul would accept signs, spaces and trailing junk.
static bool parse_u32(const char *text, uint32_t *out) {
  uint64_t value = 0;
  if (*text == '\0')
    return false;
  for (; *text != '\0'; text++) {
    if (*text < '0' || *text > '9')
      return false;
    value = value * 10 + static_cast<uint64_t>(*text - '0');
    if (value > UINT32_MAX)
      return false;
  }
  *out = static_cast<uint32_t>(value);
  return true;
}

bool Lr4Stage1Component::check_token(httpd_req_t *req) const {
  char given[MAX_TOKEN + 2] = {};
  if (!query_param(req, "token", given, sizeof(given)))
    return false;
  if (token_.empty() || strlen(given) != token_.size())
    return false;
  uint8_t diff = 0;
  for (size_t i = 0; i < token_.size(); i++) {
    diff |= static_cast<uint8_t>(given[i] ^ token_[i]);
  }
  return diff == 0;
}

static Lr4Stage1Component *authorized(httpd_req_t *req) {
  auto *self = static_cast<Lr4Stage1Component *>(req->user_ctx);
  if (!self->check_token(req)) {
    httpd_resp_send_err(req, HTTPD_403_FORBIDDEN, "forbidden");
    return nullptr;
  }
  return self;
}

static esp_err_t send_json(httpd_req_t *req, const char *body) {
  httpd_resp_set_type(req, "application/json");
  return httpd_resp_sendstr(req, body);
}

static esp_err_t handle_info(httpd_req_t *req) {
  if (authorized(req) == nullptr)
    return ESP_OK;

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

  std::string body;
  body.reserve(2048);
  char buf[256];
  snprintf(buf, sizeof(buf),
           "{\"app_version\":\"%s\",\"idf_version\":\"%s\",\"free_heap\":%lu,"
           "\"chip_model\":%d,\"chip_rev\":%u,\"cores\":%u,\"ota_locked\":%s,"
           "\"flash_size\":%lu,\"flash_physical_size\":%lu,\"flash_id\":\"0x%06lx\",",
           desc->version, desc->idf_ver, static_cast<unsigned long>(esp_get_free_heap_size()),
           static_cast<int>(chip.model), static_cast<unsigned>(chip.revision), static_cast<unsigned>(chip.cores),
           ota_unlocked() ? "false" : "true", static_cast<unsigned long>(flash_size),
           static_cast<unsigned long>(flash_phys), static_cast<unsigned long>(flash_id));
  body += buf;

  const struct {
    const char *key;
    const esp_partition_t *part;
  } slots[] = {{"running", running}, {"next_ota", next_ota}};
  for (const auto &slot : slots) {
    if (slot.part == nullptr)
      continue;
    esp_ota_img_states_t state = ESP_OTA_IMG_UNDEFINED;
    esp_ota_get_state_partition(slot.part, &state);
    snprintf(buf, sizeof(buf),
             "\"%s\":{\"label\":\"%s\",\"type\":%d,\"subtype\":%d,\"address\":%lu,\"size\":%lu,\"state\":%d},",
             slot.key, slot.part->label, slot.part->type, slot.part->subtype,
             static_cast<unsigned long>(slot.part->address), static_cast<unsigned long>(slot.part->size),
             static_cast<int>(state));
    body += buf;
  }

  body += "\"partitions\":[";
  bool first = true;
  for (esp_partition_iterator_t it = esp_partition_find(ESP_PARTITION_TYPE_ANY, ESP_PARTITION_SUBTYPE_ANY, nullptr);
       it != nullptr; it = esp_partition_next(it)) {
    const esp_partition_t *p = esp_partition_get(it);
    snprintf(buf, sizeof(buf), "%s{\"label\":\"%s\",\"type\":%d,\"subtype\":%d,\"address\":%lu,\"size\":%lu}",
             first ? "" : ",", p->label, p->type, p->subtype, static_cast<unsigned long>(p->address),
             static_cast<unsigned long>(p->size));
    body += buf;
    first = false;
  }
  body += "]}\n";

  return send_json(req, body.c_str());
}

static esp_err_t handle_flash_read(httpd_req_t *req) {
  if (authorized(req) == nullptr)
    return ESP_OK;

  uint32_t flash_size = 0;
  if (esp_flash_get_size(nullptr, &flash_size) != ESP_OK || flash_size == 0) {
    return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "flash size unknown");
  }

  uint32_t offset = 0;
  uint32_t length = flash_size;
  char value[16];
  bool bad = false;
  if (query_param(req, "offset", value, sizeof(value)))
    bad = !parse_u32(value, &offset);
  if (query_param(req, "length", value, sizeof(value)))
    bad = bad || !parse_u32(value, &length);
  if (bad || offset > flash_size || length == 0 || length > flash_size - offset) {
    return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "range out of bounds");
  }

  std::unique_ptr<uint8_t[]> buf(new (std::nothrow) uint8_t[FLASH_CHUNK]);
  if (buf == nullptr) {
    return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "out of memory");
  }

  httpd_resp_set_type(req, "application/octet-stream");
  uint32_t sent = 0;
  while (sent < length) {
    const uint32_t n = (length - sent > FLASH_CHUNK) ? FLASH_CHUNK : (length - sent);
    esp_err_t err = esp_flash_read(nullptr, buf.get(), offset + sent, n);
    if (err != ESP_OK) {
      ESP_LOGE(TAG, "Flash read failed at 0x%lx: %s", static_cast<unsigned long>(offset + sent), esp_err_to_name(err));
      // No closing chunk: the server drops the socket and the client sees a broken transfer.
      return ESP_FAIL;
    }
    if (httpd_resp_send_chunk(req, reinterpret_cast<const char *>(buf.get()), n) != ESP_OK) {
      return ESP_FAIL;
    }
    sent += n;
    if ((sent & 0xFFFF) == 0) {
      vTaskDelay(1);
    }
  }
  return httpd_resp_send_chunk(req, nullptr, 0);
}

// The other app slot, only if it holds a bootable image that is not ESPHome.
static const esp_partition_t *stock_partition(const char **why) {
  const esp_partition_t *other = esp_ota_get_next_update_partition(nullptr);
  if (other == nullptr || other == esp_ota_get_running_partition()) {
    *why = "there is no other app slot";
    return nullptr;
  }
  esp_app_desc_t desc{};
  if (esp_ota_get_partition_description(other, &desc) != ESP_OK) {
    *why = "the other slot holds no app";
    return nullptr;
  }
  if (strncmp(desc.project_name, esp_app_get_description()->project_name, sizeof(desc.project_name)) == 0 ||
      strncmp(desc.project_name, "poobot", 6) == 0) {
    *why = "the other slot holds ESPHome, not the stock firmware";
    return nullptr;
  }
  const esp_partition_pos_t pos = {other->address, other->size};
  esp_image_metadata_t meta{};
  if (esp_image_verify(ESP_IMAGE_VERIFY_SILENT, &pos, &meta) != ESP_OK) {
    *why = "the stock image is damaged";
    return nullptr;
  }
  return other;
}

static esp_err_t handle_boot_stock(httpd_req_t *req) {
  auto *self = authorized(req);
  if (self == nullptr)
    return ESP_OK;

  const char *why = "";
  const esp_partition_t *stock = stock_partition(&why);
  if (stock == nullptr) {
    ESP_LOGE(TAG, "Cannot return to stock: %s", why);
    httpd_resp_set_status(req, "409 Conflict");
    return httpd_resp_sendstr(req, why);
  }
  esp_err_t err = esp_ota_set_boot_partition(stock);
  if (err == ESP_OK) {
    // Confirm the stock slot so the bootloader cannot bounce back here.
    err = __real_esp_ota_mark_app_valid_cancel_rollback();
  }
  if (err != ESP_OK) {
    ESP_LOGE(TAG, "Selecting the stock slot failed: %s", esp_err_to_name(err));
    return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "could not select stock");
  }
  char body[96];
  snprintf(body, sizeof(body), "{\"rebooting_to\":\"%s\",\"address\":%lu}\n", stock->label,
           static_cast<unsigned long>(stock->address));
  send_json(req, body);
  self->request_reboot();
  return ESP_OK;
}

static esp_err_t handle_unlock_ota(httpd_req_t *req) {
  if (authorized(req) == nullptr)
    return ESP_OK;
  esp_err_t err = __real_esp_ota_mark_app_valid_cancel_rollback();
  // While rollback is still armed an OTA must not start: a power cut would boot a half-written slot.
  if (err != ESP_OK && running_state_is(ESP_OTA_IMG_PENDING_VERIFY)) {
    ESP_LOGE(TAG, "Could not confirm Stage 1: %s", esp_err_to_name(err));
    return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "could not confirm stage 1");
  }
  s_unlocked.store(true);
  ESP_LOGI(TAG, "Backup confirmed: OTA unlocked");
  return send_json(req, "{\"ota_unlocked\":true}\n");
}

void Lr4Stage1Component::setup() {
  if (token_.empty()) {
    // Wi-Fi is already started at this priority, so the hardware RNG is seeded by the radio.
    uint8_t raw[16];
    esp_fill_random(raw, sizeof(raw));
    char hex[33];
    for (size_t i = 0; i < sizeof(raw); i++) {
      snprintf(hex + (i * 2), 3, "%02x", raw[i]);
    }
    token_.assign(hex, 32);
  }
  if (token_sensor_ != nullptr) {
    token_sensor_->publish_state(token_);
  }
}

void Lr4Stage1Component::dump_config() {
  ESP_LOGCONFIG(TAG, "Stage 1 backup server:\n  Port: %u\n  OTA: %s", port_,
                ota_unlocked() ? "unlocked" : "locked until the backup is confirmed");
}

void Lr4Stage1Component::request_reboot() {
  const uint32_t now = millis();
  reboot_requested_ms_.store(now == 0 ? 1 : now);
}

void Lr4Stage1Component::loop() {
  const uint32_t now = millis();
  const uint32_t reboot_at = reboot_requested_ms_.load();
  if (reboot_at != 0 && now - reboot_at >= 500) {
    App.safe_reboot();
  }
  if (server_ != nullptr)
    return;
  if (wifi::global_wifi_component != nullptr && wifi::global_wifi_component->is_connected()) {
    if (last_start_attempt_ms_ == 0 || now - last_start_attempt_ms_ >= 5000) {
      last_start_attempt_ms_ = now == 0 ? 1 : now;
      start_server_();
    }
  } else if (no_connect_rollback_ms_ != 0 && now >= no_connect_rollback_ms_ &&
             running_state_is(ESP_OTA_IMG_PENDING_VERIFY)) {
    ESP_LOGW(TAG, "No Wi-Fi since boot: rebooting back into the stock firmware");
    no_connect_rollback_ms_ = 0;
    App.safe_reboot();
  }
}

void Lr4Stage1Component::start_server_() {
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = port_;
  cfg.ctrl_port = ESP_HTTPD_DEF_CTRL_PORT + 1;  // web_server and captive_portal use the default
  cfg.stack_size = 8192;
  cfg.max_uri_handlers = 4;
  cfg.max_open_sockets = 3;
  cfg.lru_purge_enable = true;
  cfg.recv_wait_timeout = 10;
  cfg.send_wait_timeout = 30;
  esp_err_t err = httpd_start(&server_, &cfg);
  if (err != ESP_OK) {
    ESP_LOGE(TAG, "httpd_start failed: %s", esp_err_to_name(err));
    server_ = nullptr;
    return;
  }

  const struct {
    const char *uri;
    httpd_method_t method;
    esp_err_t (*handler)(httpd_req_t *);
  } routes[] = {
      {"/info", HTTP_GET, handle_info},
      {"/flash.bin", HTTP_GET, handle_flash_read},
      {"/boot-stock", HTTP_POST, handle_boot_stock},
      {"/unlock-ota", HTTP_POST, handle_unlock_ota},
  };
  for (const auto &route : routes) {
    httpd_uri_t uri{};
    uri.uri = route.uri;
    uri.method = route.method;
    uri.handler = route.handler;
    uri.user_ctx = this;
    httpd_register_uri_handler(server_, &uri);
  }
  ESP_LOGI(TAG, "Stage 1 backup server started on port %u", port_);
}

}  // namespace esphome::lr4_stage1

// --- Link-time guards: ESPHome's safe_mode, OTA and preferences code arrives here. ---

extern "C" esp_err_t __wrap_esp_ota_mark_app_valid_cancel_rollback(void) {
  return esphome::lr4_stage1::ota_unlocked() ? __real_esp_ota_mark_app_valid_cancel_rollback() : ESP_OK;
}

extern "C" esp_err_t __wrap_esp_ota_resume(const esp_partition_t *partition, const size_t erase_size,
                                           const size_t image_offset, esp_ota_handle_t *out_handle) {
  if (!esphome::lr4_stage1::ota_unlocked()) {
    ESP_LOGW("lr4_stage1", "OTA refused: back up the stock firmware first");
    return ESP_ERR_OTA_ROLLBACK_INVALID_STATE;
  }
  return __real_esp_ota_resume(partition, erase_size, image_offset, out_handle);
}

extern "C" esp_err_t __wrap_nvs_flash_erase(void) { return ESP_ERR_NOT_SUPPORTED; }

extern "C" esp_err_t __wrap_nvs_flash_erase_partition(const char *) { return ESP_ERR_NOT_SUPPORTED; }
