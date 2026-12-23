#pragma once

#include <atomic>
#include <string>

#include "esphome/core/component.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esp_http_server.h"

namespace esphome::lr4_stage1 {

/// True once the stock flash backup has been confirmed (POST /unlock-ota).
bool ota_unlocked();

class Lr4Stage1Component : public Component {
 public:
  void set_port(uint16_t port) { port_ = port; }
  void set_token(const std::string &token) { token_ = token; }
  void set_token_sensor(text_sensor::TextSensor *sensor) { token_sensor_ = sensor; }
  void set_no_connect_rollback(uint32_t ms) { no_connect_rollback_ms_ = ms; }
  float get_setup_priority() const override { return setup_priority::AFTER_WIFI; }
  void setup() override;
  void loop() override;
  void dump_config() override;

  bool check_token(httpd_req_t *req) const;
  void request_reboot();

 private:
  void start_server_();

  uint16_t port_{8099};
  std::string token_;
  text_sensor::TextSensor *token_sensor_{nullptr};
  httpd_handle_t server_{nullptr};
  uint32_t no_connect_rollback_ms_{0};
  uint32_t last_start_attempt_ms_{0};
  std::atomic<uint32_t> reboot_requested_ms_{0};
};

}  // namespace esphome::lr4_stage1
