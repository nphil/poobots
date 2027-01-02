#pragma once

// Just enough of ESPHome, and of the upstream litter_robot4 driver, to run poobot_lr4.cpp on a PC.
// Every "esphome/..." include of the component resolves to this file.

#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <functional>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace sim {
extern uint64_t now_ms;    // the world's time
extern uint32_t spent_ms;  // and what the module has spent of it: every look at the clock is a little later
extern uint64_t booted_ms;  // when the module last started
extern bool time_known, home_connected, restart_wanted;
extern bool verbose;
void on_log(char level, const char *line);
inline uint32_t epoch() { return 1797000000 + now_ms / 1000; }
inline void log(char level, const char *format, ...) {
  char line[256];
  va_list args;
  va_start(args, format);
  vsnprintf(line, sizeof(line), format, args);
  va_end(args);
  on_log(level, line);
}
}  // namespace sim

#define ESP_LOGE(tag, ...) sim::log('E', __VA_ARGS__)
#define ESP_LOGW(tag, ...) sim::log('W', __VA_ARGS__)
#define ESP_LOGI(tag, ...) sim::log('I', __VA_ARGS__)
#define ESP_LOGD(tag, ...) sim::log('D', __VA_ARGS__)
#define ESP_LOGCONFIG(tag, ...) sim::log('C', __VA_ARGS__)
#define YESNO(b) ((b) ? "YES" : "NO")

namespace esphome {

inline uint32_t millis() {
  if (sim::spent_ms < 40)
    sim::spent_ms++;
  return static_cast<uint32_t>(sim::now_ms - sim::booted_ms + sim::spent_ms);
}
template<typename T> T clamp(T v, T lo, T hi) { return v < lo ? lo : v > hi ? hi : v; }
inline uint32_t fnv1_hash(const char *s) {
  uint32_t h = 2166136261UL;
  for (; *s != 0; s++)
    h = (h * 16777619UL) ^ static_cast<uint8_t>(*s);
  return h;
}
namespace setup_priority {
inline constexpr float DATA = 600.0f;
}

struct ESPTime {
  uint8_t second{0}, minute{0}, hour{0}, day_of_week{1}, day_of_month{1}, month{1};
  uint16_t year{2026};
  time_t timestamp{0};
  bool is_valid() const { return this->timestamp > 0; }
  static int32_t timezone_offset() { return -18000; }
};

template<typename T> class Parented {
 public:
  void set_parent(T *parent) { this->parent_ = parent; }

 protected:
  T *parent_{nullptr};
};

class Component {
 public:
  virtual ~Component() = default;
  virtual void setup() {}
  virtual void loop() {}
  virtual void dump_config() {}
  virtual void on_shutdown() {}
  virtual float get_setup_priority() const { return 0; }
  void run_timeouts() {
    for (size_t i = 0; i < this->timeouts_.size();) {
      if (sim::now_ms < this->timeouts_[i].first) {
        i++;
        continue;
      }
      auto run = this->timeouts_[i].second;
      this->timeouts_.erase(this->timeouts_.begin() + i);
      run();
    }
  }

 protected:
  void set_timeout(const char *, uint32_t ms, std::function<void()> run) {
    this->timeouts_.emplace_back(sim::now_ms + ms, std::move(run));
  }
  std::vector<std::pair<uint64_t, std::function<void()>>> timeouts_;
};

template<typename T> class LazyCallbackManager;
template<typename... Ts> class LazyCallbackManager<void(Ts...)> {
 public:
  template<typename F> void add(F &&f) { this->list_.emplace_back(std::forward<F>(f)); }
  void call(Ts... args) {
    for (auto &f : this->list_)
      f(args...);
  }

 protected:
  std::vector<std::function<void(Ts...)>> list_;
};

// Saves go to memory first; only sync(), once a minute or on demand, makes them survive a crash.
struct Preferences {
  std::map<uint32_t, std::vector<uint8_t>> pending, flash;
  int syncs{0};  // asked for by the component
  void flush() {
    for (auto &[key, data] : this->pending)
      this->flash[key] = data;
    this->pending.clear();
  }
  void sync() {
    this->flush();
    this->syncs++;
  }
  template<typename T> auto make_preference(uint32_t key);
};
inline Preferences preferences;
inline Preferences *global_preferences = &preferences;
struct ESPPreferenceObject {
  uint32_t key{0};
  template<typename T> bool save(const T *src) {
    const auto *bytes = reinterpret_cast<const uint8_t *>(src);
    preferences.pending[this->key] = std::vector<uint8_t>(bytes, bytes + sizeof(T));
    return true;
  }
  template<typename T> bool load(T *dest) {
    auto found = preferences.flash.find(this->key);
    if (found == preferences.flash.end() || found->second.size() != sizeof(T))
      return false;
    memcpy(static_cast<void *>(dest), found->second.data(), sizeof(T));
    return true;
  }
};
template<typename T> auto Preferences::make_preference(uint32_t key) { return ESPPreferenceObject{key}; }

struct Application {
  void safe_reboot() { sim::restart_wanted = true; }
};
inline Application App;

namespace api {
struct APIServer {
  bool is_connected_with_state_subscription() const { return sim::home_connected; }
};
inline APIServer server;
inline APIServer *global_api_server = &server;
}  // namespace api

namespace sensor {
struct Sensor {
  float state{NAN};
  uint32_t told{0};
  void publish_state(float value) {
    this->state = value;
    this->told++;
  }
};
}  // namespace sensor

namespace binary_sensor {
struct BinarySensor {
  bool state{false}, known{false};
  std::function<void()> on_state;
  bool has_state() const { return this->known; }
  void publish_initial_state(bool value) { this->state = value, this->known = true; }
  void publish_state(bool value) {
    const bool changed = !this->known || value != this->state;
    this->state = value, this->known = true;
    if (changed && this->on_state)
      this->on_state();
  }
};
}  // namespace binary_sensor

namespace text_sensor {
struct TextSensor {
  std::string state;
  std::function<void()> on_value;
  void publish_state(const std::string &value) {
    this->state = value;
    if (this->on_value)
      this->on_value();
  }
};
}  // namespace text_sensor

namespace switch_ {
class Switch {
 public:
  virtual ~Switch() = default;
  bool state{false};
  void publish_state(bool value) { this->state = value; }

 protected:
  virtual void write_state(bool) {}
};
}  // namespace switch_

namespace number {
class Number {
 public:
  virtual ~Number() = default;
  float state{NAN};
  void publish_state(float value) { this->state = value; }

 protected:
  virtual void control(float) {}
};
}  // namespace number

namespace datetime {
struct TimeCall {
  std::optional<uint8_t> get_hour() const { return {}; }
  std::optional<uint8_t> get_minute() const { return {}; }
};
class TimeEntity {
 public:
  virtual ~TimeEntity() = default;
  bool has_state() const { return this->known_; }
  void publish_state() { this->known_ = true; }

 protected:
  virtual void control(const TimeCall &) {}
  uint8_t hour_{0}, minute_{0}, second_{0};
  bool known_{false};
};
}  // namespace datetime

namespace button {
class Button {
 public:
  virtual ~Button() = default;

 protected:
  virtual void press_action() {}
};
}  // namespace button

namespace time {
struct RealTimeClock {
  ESPTime now() const {
    ESPTime out;
    if (!sim::time_known)
      return out;
    out.timestamp = sim::epoch();
    const time_t local = out.timestamp + ESPTime::timezone_offset();
    struct tm parts {};
    gmtime_r(&local, &parts);
    out.second = parts.tm_sec, out.minute = parts.tm_min, out.hour = parts.tm_hour;
    out.day_of_week = parts.tm_wday + 1, out.day_of_month = parts.tm_mday, out.month = parts.tm_mon + 1;
    out.year = parts.tm_year + 1900;
    return out;
  }
};
}  // namespace time

// The upstream driver: one operation at a time, 100 ms for an answer, and one callback for
// announcements, answers and echoes alike.
namespace litter_robot4 {

enum Register : uint8_t {
  REG_KEYPAD = 0x01,
  REG_TIME_DOW = 0x0F,
  REG_TIME_YEAR = 0x15,
  REG_CLEAN_CYCLE_DELAY = 0x16,
  REG_CLEAN_CYCLE_COUNT = 0x3E,
};
enum : uint16_t {
  CMD_START_CLEAN = 0x000A,
  CMD_KEYPAD_RESET = 0x0401,
  DETECTION_EVENT_CURTAIN_CLEAR = 0x10,
  DETECTION_EVENT_CURTAIN_DETECTED = 0x11,
  DETECTION_EVENT_WEIGHT_CLEAR = 0x20,
  DETECTION_EVENT_WEIGHT_DETECTED = 0x21,
  LITTER_HOPPER_DISABLED = 0x0000,
  LITTER_HOPPER_NOT_CONNECTED = 0x0030,
  LITTER_HOPPER_START_HIGH = 0x01,
};

struct Operation {
  bool write;
  uint8_t reg;
  uint16_t value;
};

class LitterRobot4Component {
 public:
  static constexpr size_t MAX_PENDING = 64;
  // The mainboard's side: sets the value and returns after how many ms it answers, or -1 for never.
  std::function<int(const Operation &, uint16_t &)> board;

  void queue_register_read(Register reg, uint16_t value = 0) { this->push_({false, reg, value}); }
  void queue_register_write(Register reg, uint16_t value) { this->push_({true, reg, value}); }
  void add_poll_register(Register reg) {
    for (uint8_t known : this->poll_) {
      if (known == reg)
        return;
    }
    this->poll_.push_back(reg);
  }
  void request_poll() {
    for (uint8_t reg : this->poll_)
      this->push_({false, reg, 0});
  }
  template<typename F> void add_on_register_update_callback(F &&f) { this->callback_.add(std::forward<F>(f)); }

  void announce(uint8_t reg, uint16_t value) {
    this->wake_();
    this->callback_.call(static_cast<Register>(reg), value);
    if (!this->queue_.empty() && this->queue_.front().write && this->queue_.front().reg == reg)
      this->pop_();
  }

  void loop() {
    if (this->init_poll_ != 0 && sim::now_ms >= this->init_poll_) {
      this->init_poll_ = 0;
      this->request_poll();
    }
    // An answer is taken for the question at the head of the queue, also when it belongs to one that
    // was given up on.
    while (!this->answers_.empty() && this->answers_.front().first <= sim::now_ms) {
      const Operation answer = this->answers_.front().second;
      this->answers_.erase(this->answers_.begin());
      if (!answer.write && (this->queue_.empty() || this->queue_.front().write))
        continue;
      this->wake_();
      this->callback_.call(static_cast<Register>(answer.reg), answer.value);
      this->pop_();
    }
    while (!this->queue_.empty() && sim::now_ms - this->sent_ > 100)
      this->pop_();
  }

  size_t dropped{0};

 protected:
  void push_(const Operation &op) {
    if (this->queue_.size() >= MAX_PENDING) {
      this->dropped++;
      return;
    }
    this->queue_.push_back(op);
    this->pending_count_++;
    if (this->queue_.size() == 1)
      this->send_();
  }
  void send_() {
    this->sent_ = sim::now_ms;
    Operation answer = this->queue_.front();
    const int delay = this->board(this->queue_.front(), answer.value);
    if (delay >= 0)
      this->answers_.emplace_back(sim::now_ms + delay, answer);
  }
  void pop_() {
    if (this->queue_.empty())
      return;
    this->queue_.erase(this->queue_.begin());
    this->pending_count_--;
    if (!this->queue_.empty())
      this->send_();
  }
  void wake_() {
    if (!this->ready_) {
      this->ready_ = true;
      this->init_poll_ = sim::now_ms + 500;
    }
  }

  LazyCallbackManager<void(Register, uint16_t)> callback_;
  std::vector<Operation> queue_;
  std::vector<std::pair<uint64_t, Operation>> answers_;
  std::vector<uint8_t> poll_;
  uint64_t sent_{0}, init_poll_{0};
  uint8_t pending_count_{0};
  bool ready_{false};
};

}  // namespace litter_robot4
}  // namespace esphome
