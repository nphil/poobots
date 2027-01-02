#pragma once

#include "poobot_logic.h"

#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/components/button/button.h"
#include "esphome/components/datetime/time_entity.h"
#include "esphome/components/litter_robot4/litter_robot4.h"
#include "esphome/components/number/number.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/switch/switch.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/components/time/real_time_clock.h"
#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/helpers.h"
#include "esphome/core/preferences.h"

namespace esphome::poobot_lr4 {

inline constexpr size_t READING_COUNT = sizeof(READINGS) / sizeof(READINGS[0]);

enum class NumberKind : uint8_t { NIGHT_LIGHT, PANEL_BRIGHT_ROOM, PANEL_DARK_ROOM, DIM_BELOW, BRIGHTEN_ABOVE, DISPENSE_TIME };

enum class Command : uint8_t { NONE, TARE_SCALE, DISPENSE_LITTER, CLEAN };

class PoobotLr4 final : public Component, public Parented<litter_robot4::LitterRobot4Component> {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  void on_shutdown() override;
  float get_setup_priority() const override { return setup_priority::DATA; }

  void set_time(time::RealTimeClock *clock) { this->clock_ = clock; }
  void set_auto_cycle(switch_::Switch *auto_cycle) { this->auto_cycle_ = auto_cycle; }
  void set_weight_detected(binary_sensor::BinarySensor *sensor) { this->weight_detected_ = sensor; }
  void set_curtain_detected(binary_sensor::BinarySensor *sensor) { this->curtain_detected_ = sensor; }

  void set_reading_sensor(uint8_t reg, sensor::Sensor *sensor);
  void set_visit_duration(sensor::Sensor *sensor) { this->visit_duration_ = sensor; }
  void set_visit_weight(sensor::Sensor *sensor) { this->visit_weight_ = sensor; }
  void set_cycle_duration(sensor::Sensor *sensor) { this->cycle_duration_ = sensor; }
  void set_cycle_peak_current(sensor::Sensor *sensor) { this->cycle_peak_current_ = sensor; }
  void set_drawer_cycles_left(sensor::Sensor *sensor) { this->drawer_cycles_left_ = sensor; }
  void set_hopper_level(sensor::Sensor *sensor) { this->hopper_level_ = sensor; }
  void set_globe_position(sensor::Sensor *sensor) { this->globe_position_ = sensor; }
  void set_waste_pile(uint8_t spot, sensor::Sensor *sensor) { this->waste_piles_[spot] = sensor; }
  void set_drawer_days_left(sensor::Sensor *sensor) { this->drawer_days_left_ = sensor; }
  void set_scale_zero(sensor::Sensor *sensor) { this->scale_zero_ = sensor; }

  void set_scale_ready(binary_sensor::BinarySensor *sensor) { this->scale_ready_ = sensor; }
  void set_usb_fault(binary_sensor::BinarySensor *sensor) { this->usb_fault_ = sensor; }
  void set_laser_dirty(binary_sensor::BinarySensor *sensor) { this->laser_dirty_ = sensor; }
  void set_hopper_empty(binary_sensor::BinarySensor *sensor) { this->hopper_empty_ = sensor; }
  void set_cleaning_overdue(binary_sensor::BinarySensor *sensor) { this->cleaning_overdue_ = sensor; }
  void set_needs_cleaning(binary_sensor::BinarySensor *sensor) { this->needs_cleaning_ = sensor; }
  void set_mainboard_link(binary_sensor::BinarySensor *sensor) { this->mainboard_link_ = sensor; }

  void set_hopper_status(text_sensor::TextSensor *sensor) { this->hopper_status_ = sensor; }
  void set_last_visit(text_sensor::TextSensor *sensor) { this->last_visit_ = sensor; }
  void set_last_cycle(text_sensor::TextSensor *sensor) { this->last_cycle_ = sensor; }
  void set_last_cycle_result(text_sensor::TextSensor *sensor) { this->last_cycle_result_ = sensor; }
  void set_mainboard(text_sensor::TextSensor *sensor) { this->mainboard_ = sensor; }

  void set_usb_power_switch(switch_::Switch *sw) { this->usb_power_ = sw; }
  void set_sleep_switch(switch_::Switch *sw) { this->sleep_schedule_ = sw; }
  void set_number(NumberKind kind, number::Number *number) { this->numbers_[static_cast<size_t>(kind)] = number; }
  void set_sleep_time(datetime::TimeEntity *time) { this->sleep_time_ = time; }
  void set_wake_time(datetime::TimeEntity *time) { this->wake_time_ = time; }

  void write_usb_power(bool on);
  void write_sleep_schedule(bool on);
  void write_number(NumberKind kind, float value);
  // Applies one end of the sleep window to all seven days.
  void write_sleep_window(bool is_wake, uint16_t minutes);
  void request_command(Command command);
  // Tells apart Home Assistant from other API clients, such as someone watching the log.
  void on_client(const char *name, bool connected);

  // Called with (weight in lb, duration in s) for every visit the scale could weigh.
  template<typename F> void add_on_visit_callback(F &&callback) {
    this->visit_callback_.add(std::forward<F>(callback));
  }
  // Called once per visit when the robot reports a cat and there is proof that it is one.
  template<typename F> void add_on_cat_confirmed_callback(F &&callback) {
    this->cat_confirmed_callback_.add(std::forward<F>(callback));
  }

 protected:
  void on_register_(uint8_t reg, uint16_t value);
  void on_hopper_(uint16_t value);
  void on_robot_status_(uint16_t status);
  void tick_(uint32_t now);
  void track_visits_(uint32_t now);
  void track_cleaning_(uint32_t now);
  void clean_forgotten_(uint32_t now);
  bool should_clean_(uint32_t now) const;
  void tell_visits_(uint32_t now, uint32_t epoch);
  void checkpoint_();
  void check_link_(uint32_t now);
  void ask_everything_();
  void attend_(uint32_t now);
  void on_reset_(uint32_t now);
  void run_command_(uint32_t now);
  void edit_sleep_(uint32_t now);
  void poll_(uint32_t now);
  bool ask_scale_(uint32_t now);
  void sync_clock_(uint32_t now);
  void publish_visit_();
  void publish_cycle_();
  void publish_hopper_();
  void publish_drawer_();
  void publish_globe_(uint32_t now);
  void publish_piles_();
  void publish_numbers_();
  void publish_sleep_();
  void write_(uint8_t reg, uint16_t value);
  void read_(uint8_t reg, uint16_t index = 0);
  bool moving_() const;
  bool idle_(uint32_t now) const;
  bool automatic_() const;
  uint32_t epoch_() const;

  // Settings are only written back once the mainboard has told us their current value.
  static constexpr uint16_t UNKNOWN = 0xFFFF;
  static constexpr uint8_t CLOCK_REGISTERS = 7;

  time::RealTimeClock *clock_{nullptr};
  switch_::Switch *auto_cycle_{nullptr};
  binary_sensor::BinarySensor *weight_detected_{nullptr}, *curtain_detected_{nullptr};

  sensor::Sensor *readings_[READING_COUNT]{};
  float sent_[READING_COUNT];
  sensor::Sensor *visit_duration_{nullptr}, *visit_weight_{nullptr}, *cycle_duration_{nullptr},
      *cycle_peak_current_{nullptr}, *drawer_cycles_left_{nullptr}, *drawer_days_left_{nullptr},
      *globe_position_{nullptr}, *hopper_level_{nullptr}, *scale_zero_{nullptr}, *waste_piles_[WastePiles::SPOTS]{};
  binary_sensor::BinarySensor *scale_ready_{nullptr}, *usb_fault_{nullptr}, *laser_dirty_{nullptr},
      *hopper_empty_{nullptr}, *cleaning_overdue_{nullptr}, *needs_cleaning_{nullptr}, *mainboard_link_{nullptr};
  text_sensor::TextSensor *hopper_status_{nullptr}, *last_visit_{nullptr}, *last_cycle_{nullptr},
      *last_cycle_result_{nullptr}, *mainboard_{nullptr};
  switch_::Switch *usb_power_{nullptr}, *sleep_schedule_{nullptr};
  number::Number *numbers_[6]{};
  datetime::TimeEntity *sleep_time_{nullptr}, *wake_time_{nullptr};

  VisitTracker visits_;
  CycleTracker cycles_;
  OverdueWatch overdue_;
  HopperMonitor hopper_;
  WasteDrawer drawer_;
  WastePiles piles_;
  GlobeTracker globe_;
  ScaleZero zero_;
  SleepPlan sleep_plan_;
  ESPPreferenceObject visit_pref_, queue_pref_, cycle_pref_, cleaning_pref_, hopper_pref_, drawer_pref_,
      piles_pref_;
  VisitRecord last_visit_record_{0, 0, NAN, false};
  CycleRecord last_cycle_record_{};
  VisitQueue visit_queue_{};
  LazyCallbackManager<void(float, uint32_t)> visit_callback_;
  LazyCallbackManager<void()> cat_confirmed_callback_;

  Cycle finished_{};
  uint32_t finished_at_{0}, emptied_at_{0}, clean_tried_{0}, last_count_read_{0}, last_wait_saved_{0}, last_reset_{0},
      attended_at_{0}, last_confirmed_{0}, globe_told_{0};
  bool has_pending_cycle_{false}, emptied_known_{false}, attended_known_{false}, was_reset_{false}, was_running_{false},
      unsaved_{false};

  Twice sure_count_, sure_sleeping_, sure_since_full_;
  uint16_t robot_status_{0}, clean_count_{UNKNOWN}, hopper_word_{UNKNOWN}, cycle_delay_min_{7},
      panel_brightness_{UNKNOWN}, dim_thresholds_{UNKNOWN};
  uint8_t phase_{0}, sub_status_{0};
  float live_weight_{NAN}, entrance_[3]{NAN, NAN, NAN};
  bool sleeping_{false}, sleeping_known_{false}, delay_known_{false}, linked_{false}, confirm_status_{false};
  uint8_t visits_told_{0};  // of those waiting, since Home Assistant connected
  uint32_t status_changed_{0}, last_status_read_{0}, last_hopper_read_{0}, last_frame_{0}, last_weight_{0},
      clear_since_{0}, last_visit_told_{0};

  Command command_{Command::NONE};
  bool command_checked_{false};
  uint8_t command_answers_{0}, home_clients_{0};
  uint32_t command_since_{0}, command_checked_at_{0}, dispensed_at_{0}, dispenses_for_{0};

  uint32_t last_tick_{0}, last_poll_{0}, last_fast_{0}, last_slow_{0}, last_resync_{0}, last_api_{0},
      home_since_{0}, asked_everything_{0}, last_clock_sync_{0};
  uint8_t fast_index_{0xFF}, slow_index_{0};
  bool had_client_{false}, clock_synced_{false};
  int32_t clock_offset_{0};
  uint16_t clock_sent_[CLOCK_REGISTERS]{};
  uint8_t clock_unanswered_{0}, clock_tries_{0};

  uint16_t version_[4]{};
  uint8_t version_index_{0}, version_tries_{0};
  uint32_t version_asked_{0};
};

class PoobotSwitch final : public switch_::Switch, public Parented<PoobotLr4> {
 public:
  void set_sleep(bool sleep) { this->sleep_ = sleep; }

 protected:
  void write_state(bool state) override {
    if (this->sleep_) {
      this->parent_->write_sleep_schedule(state);
    } else {
      this->parent_->write_usb_power(state);
    }
  }
  bool sleep_{false};
};

class PoobotNumber final : public number::Number, public Parented<PoobotLr4> {
 public:
  void set_kind(NumberKind kind) { this->kind_ = kind; }

 protected:
  void control(float value) override { this->parent_->write_number(this->kind_, value); }
  NumberKind kind_{};
};

class PoobotTime final : public datetime::TimeEntity, public Parented<PoobotLr4> {
 public:
  void set_wake(bool wake) { this->wake_ = wake; }
  void show(uint16_t minutes) {
    if (this->has_state() && minutes == this->hour_ * 60 + this->minute_)
      return;
    this->hour_ = minutes / 60;
    this->minute_ = minutes % 60;
    this->second_ = 0;
    this->publish_state();
  }

 protected:
  void control(const datetime::TimeCall &call) override {
    this->parent_->write_sleep_window(this->wake_, call.get_hour().value_or(this->hour_) * 60 +
                                                       call.get_minute().value_or(this->minute_));
  }
  bool wake_{false};
};

class PoobotButton final : public button::Button, public Parented<PoobotLr4> {
 public:
  void set_dispense(bool dispense) { this->dispense_ = dispense; }

 protected:
  void press_action() override {
    this->parent_->request_command(this->dispense_ ? Command::DISPENSE_LITTER : Command::TARE_SCALE);
  }
  bool dispense_{false};
};

}  // namespace esphome::poobot_lr4
