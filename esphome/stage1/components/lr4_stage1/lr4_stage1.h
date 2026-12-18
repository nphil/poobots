#pragma once
#include <string>
#include "esphome/core/component.h"
#include "esp_http_server.h"

namespace esphome {
namespace lr4_stage1 {

class Lr4Stage1Component : public Component {
 public:
  void set_port(uint16_t port) { port_ = port; }
  void set_token(const std::string &token) { token_ = token; }
  float get_setup_priority() const override { return setup_priority::AFTER_WIFI; }
  void loop() override;

  bool check_token(httpd_req_t *req) const;
  const std::string &token() const { return token_; }

 private:
  void start_server_();
  uint16_t port_{8099};
  std::string token_;
  httpd_handle_t server_{nullptr};
  bool started_{false};
};

}  // namespace lr4_stage1
}  // namespace esphome
