#include "poobot_lr4.h"

#include "esphome/components/api/api_server.h"
#include "esphome/components/network/util.h"
#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

#include <cinttypes>
#include <cstring>
#include <ctime>

namespace esphome::poobot_lr4 {

static const char *const TAG = "poobot_lr4";

static constexpr uint32_t TICK_MS = 250;
// Longer than the 100 ms answer timeout, so reads can never pile up and crowd out a button press.
static constexpr uint32_t POLL_SPACING_MS = 120;
static constexpr uint32_t FAST_SWEEP_MS = 1000;
static constexpr uint32_t SLOW_SWEEP_MS = 30000;
static constexpr uint32_t RESYNC_MS = 10UL * 60UL * 1000UL;
static constexpr uint32_t RESYNC_QUIET_MS = 5000;
static constexpr uint32_t IDLE_MS = 60000;
static constexpr uint32_t CLOCK_SYNC_MS = 24UL * 3600UL * 1000UL;
static constexpr uint32_t CLOCK_RETRY_MS = 60000;

// The mainboard is polled every 30 seconds, so three missed sweeps mean it stopped answering.
static constexpr uint32_t LINK_LOST_MS = 90000;
static constexpr uint32_t FIRST_WORD_MS = 10000;
// A status answer restarts the timers of Smart Cat Detection (10 s) and of Auto Cycle off (60 s),
// so the status is asked again right after a change, and otherwise only every few minutes.
static constexpr uint32_t STATUS_CONFIRM_MS = 3000;
static constexpr uint32_t STATUS_RECHECK_MS = 3UL * 60UL * 1000UL;
static constexpr uint32_t STATUS_DOUBT_MS = 5000;
static constexpr uint32_t HOPPER_RECHECK_MS = 30000;
static constexpr uint32_t COMMAND_TIMEOUT_MS = 3000;
static constexpr uint32_t COMMAND_PATIENCE_MS = 20000;
static constexpr uint32_t CLEAN_RETRY_MS = 60000;
static constexpr uint32_t SETTINGS_PATIENCE_MS = 5UL * 60UL * 1000UL;
static constexpr uint32_t COUNT_RETRY_MS = 10000;
static constexpr uint32_t GLOBE_MS = 1000;
static constexpr uint32_t INSIST_MS = 60000;
static constexpr uint32_t CONFIRM_SPACING_MS = 4000;  // Smart Cat Detection presses Reset after ten seconds
static constexpr uint32_t WAIT_SAVE_MS = 60000;
static constexpr uint32_t DAY_MS = 24UL * 3600UL * 1000UL;

// Home Assistant first restores its entities, then handles one visit at a time.
static constexpr uint32_t HOME_SETTLE_MS = 5000;
static constexpr uint32_t VISIT_SPACING_MS = 10000;
static constexpr uint32_t HEARD_MS = 160000;  // ESPHome drops a silent connection after 150 seconds

static constexpr uint8_t HOPPER_GAUGE_PHASE = 1;  // top four bits of a hopper message carrying the fill reading
static constexpr uint8_t MAX_ROBOT_STATUS = 0x30;
static constexpr uint8_t SLEEP_REGISTERS = 14;

// Read again right before moving litter, zeroing the scale or starting the globe.
static constexpr uint8_t COMMAND_CHECKS[] = {REG_ROBOT_STATUS, REG_CYCLE_PHASE,  REG_CYCLE_SUB_STATUS, REG_LIVE_WEIGHT,
                                             REG_SLEEPING,     REG_CURTAIN_LEFT, REG_CURTAIN_CENTER,   REG_CURTAIN_RIGHT};
static constexpr uint8_t ALL_ANSWERS = 0xFF;

static constexpr uint8_t SLOW_REGISTERS[] = {
    REG_SCALE_READY,  REG_PINCH,          REG_USB_POWER,     REG_USB_FAULT,      REG_CYCLES_SINCE_FULL,
    REG_HIGHEST_PILE, REG_LASER_DIRTY,    REG_MOTOR_RETRACT_FAULT, REG_CYCLE_PHASE, REG_CYCLE_SUB_STATUS,
    REG_SUPPLY_VOLTAGE, REG_AMBIENT_LIGHT, REG_BONNET_RAW,   REG_HALL,           REG_GLOBE_CURRENT,
    REG_HOPPER_CURRENT, REG_DRAWER_RAW,   REG_LIVE_WEIGHT,   REG_CURTAIN_LEFT,   REG_CURTAIN_CENTER,
    REG_CURTAIN_RIGHT, REG_DRAWER_CYCLES,
};
static constexpr uint8_t MOTION_REGISTERS[] = {REG_CYCLE_PHASE,   REG_CYCLE_SUB_STATUS, REG_HALL,
                                               REG_GLOBE_CURRENT, REG_HOPPER_CURRENT,   REG_LIVE_WEIGHT};
static constexpr uint8_t PRESENCE_REGISTERS[] = {REG_LIVE_WEIGHT, REG_CURTAIN_LEFT, REG_CURTAIN_CENTER, REG_CURTAIN_RIGHT};

static void format_utc(int64_t epoch, char *buf, size_t size) {
  const time_t t = epoch;
  struct tm parts {};
  gmtime_r(&t, &parts);
  strftime(buf, size, "%Y-%m-%dT%H:%M:%S+00:00", &parts);
}

static bool is_robot_status(uint16_t value) { return value != 0 && value <= MAX_ROBOT_STATUS; }

// Nonsense is no answer to a question that a command depends on.
static bool is_answer(uint8_t reg, uint16_t value) {
  switch (reg) {
    case REG_ROBOT_STATUS:
      return is_robot_status(value);
    case REG_CYCLE_PHASE:
    case REG_CYCLE_SUB_STATUS:
      return value != 0;
    case REG_SLEEPING:
      return value <= 1;
    default:
      return true;
  }
}

// How many questions and commands the driver has yet to send or get answered. It keeps that to itself, but a
// command must never wait behind anything else. Naming a protected member in an explicit instantiation is
// allowed, and stops compiling when it changes.
uint8_t waiting(const litter_robot4::LitterRobot4Component &driver);
template<auto MEMBER> struct DriverQueue {
  friend uint8_t waiting(const litter_robot4::LitterRobot4Component &driver) { return driver.*MEMBER; }
};
template struct DriverQueue<&litter_robot4::LitterRobot4Component::pending_count_>;

static uint8_t to_percent(float value) { return static_cast<uint8_t>(clamp(value, 0.0f, 100.0f) + 0.5f); }

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------

void PoobotLr4::set_reading_sensor(uint8_t reg, sensor::Sensor *sensor) {
  for (size_t i = 0; i < READING_COUNT; i++) {
    if (READINGS[i].reg == reg)
      this->readings_[i] = sensor;
  }
}

void PoobotLr4::setup() {
  for (float &value : this->sent_)
    value = NAN;

  this->visit_pref_ = global_preferences->make_preference<VisitRecord>(fnv1_hash("poobot_lr4_visit"));
  this->queue_pref_ = global_preferences->make_preference<VisitQueue>(fnv1_hash("poobot_lr4_visit_queue"));
  this->cycle_pref_ = global_preferences->make_preference<CycleRecord>(fnv1_hash("poobot_lr4_cycle"));
  this->cleaning_pref_ = global_preferences->make_preference<CleaningMemory>(fnv1_hash("poobot_lr4_cleaning"));
  this->hopper_pref_ = global_preferences->make_preference<HopperMemory>(fnv1_hash("poobot_lr4_hopper"));
  this->drawer_pref_ = global_preferences->make_preference<DrawerMemory>(fnv1_hash("poobot_lr4_drawer"));
  this->piles_pref_ = global_preferences->make_preference<PilesMemory>(fnv1_hash("poobot_lr4_piles"));
  const uint32_t now = millis();
  HopperMemory hopper{};
  if (this->hopper_pref_.load(&hopper))
    this->hopper_.restore(hopper);
  DrawerMemory drawer{};
  if (this->drawer_pref_.load(&drawer))
    this->drawer_.restore(drawer);
  PilesMemory piles{};
  if (this->piles_pref_.load(&piles)) {
    this->piles_.restore(piles);
    this->publish_piles_();
  }
  CleaningMemory cleaning{};
  if (this->cleaning_pref_.load(&cleaning))
    this->overdue_.restore(cleaning, now);
  if (this->queue_pref_.load(&this->visit_queue_))
    this->visit_queue_.on_start();
  if (this->visit_pref_.load(&this->last_visit_record_))
    this->publish_visit_();
  if (this->cycle_pref_.load(&this->last_cycle_record_))
    this->publish_cycle_();

  if (this->cleaning_overdue_ != nullptr)
    this->cleaning_overdue_->publish_initial_state(this->overdue_.overdue());
  if (this->needs_cleaning_ != nullptr)
    this->needs_cleaning_->publish_initial_state(this->overdue_.outstanding());
  if (this->hopper_empty_ != nullptr)
    this->hopper_empty_->publish_initial_state(this->hopper_.empty());
  if (auto *dispense = this->numbers_[static_cast<size_t>(NumberKind::DISPENSE_TIME)])
    dispense->publish_state(3);

  for (uint8_t reg : {static_cast<uint8_t>(REG_HOPPER), static_cast<uint8_t>(REG_PANEL_BRIGHTNESS),
                      static_cast<uint8_t>(litter_robot4::REG_CLEAN_CYCLE_DELAY),
                      static_cast<uint8_t>(litter_robot4::REG_CLEAN_CYCLE_COUNT),
                      static_cast<uint8_t>(REG_NIGHT_LIGHT_BRIGHTNESS), static_cast<uint8_t>(REG_SLEEP_DAY_MASK),
                      static_cast<uint8_t>(REG_PANEL_DIM_THRESHOLDS), static_cast<uint8_t>(REG_SLEEPING),
                      static_cast<uint8_t>(REG_ROBOT_STATUS), static_cast<uint8_t>(REG_DRAWER_LEVEL),
                      static_cast<uint8_t>(REG_DRAWER_FULL), static_cast<uint8_t>(REG_LITTER_DISTANCE)}) {
    this->parent_->add_poll_register(static_cast<litter_robot4::Register>(reg));
  }
  for (uint8_t i = 0; i < SLEEP_REGISTERS; i++)
    this->parent_->add_poll_register(static_cast<litter_robot4::Register>(REG_SLEEP_SUNDAY + i));
  this->parent_->add_on_register_update_callback(
      [this](litter_robot4::Register reg, uint16_t value) { this->on_register_(static_cast<uint8_t>(reg), value); });

  this->last_api_ = this->last_resync_ = this->last_visit_told_ = this->clear_since_ = now;
  // The first sweep follows the link-up poll instead of competing with it for the queue.
  this->last_slow_ = now - SLOW_SWEEP_MS + RESYNC_QUIET_MS;
}

void PoobotLr4::dump_config() {
  ESP_LOGCONFIG(TAG,
                "Poobot LR4:\n"
                "  Mainboard linked: %s\n"
                "  Hopper judged empty: %s",
                YESNO(this->linked_), YESNO(this->hopper_.empty()));
}

// Also runs before a restart by an update or by ESPHome itself.
void PoobotLr4::on_shutdown() {
  this->visit_queue_.on_shutdown(millis() / 1000);
  this->checkpoint_();
}

// Flash is normally written once a minute. A finished visit and its alarm must survive a power cut.
void PoobotLr4::checkpoint_() {
  this->queue_pref_.save(&this->visit_queue_);
  this->cleaning_pref_.save(&this->overdue_.freeze(millis()));
  global_preferences->sync();
}

void PoobotLr4::loop() {
  const uint32_t now = millis();
  this->poll_(now);
  if (now - this->last_tick_ >= TICK_MS) {
    this->last_tick_ = now;
    this->tick_(now);
  }
}

// ---------------------------------------------------------------------------
// Incoming registers
// ---------------------------------------------------------------------------

void PoobotLr4::on_register_(uint8_t reg, uint16_t value) {
  const uint32_t now = millis();
  if (!this->linked_ || now - this->last_frame_ >= LINK_LOST_MS) {
    // Whatever happened before this moment went unseen: start watching for cats afresh, and after a
    // silence ask for everything again.
    if (this->linked_)
      this->set_timeout("relink", 500, [this] { this->ask_everything_(); });
    this->linked_ = true;
    this->clear_since_ = now;
  }
  this->last_frame_ = now;

  if (const ReadingSpec *spec = find_reading(reg)) {
    float reading;
    if (!decode_reading(*spec, value, reading)) {
      ESP_LOGD(TAG, "Dropped impossible value 0x%04X for register 0x%02X", value, reg);
      return;
    }
    const size_t index = spec - READINGS;
    if (this->readings_[index] != nullptr && reading_changed(*spec, this->sent_[index], reading)) {
      this->sent_[index] = reading;
      this->readings_[index]->publish_state(reading);
    }
    if (reg == REG_LIVE_WEIGHT) {
      this->live_weight_ = reading;
      this->last_weight_ = now;
      if (this->visits_.on_live_weight(reading, now) && this->weight_detected_ != nullptr)
        this->weight_detected_->publish_state(false);
    } else if (reg == REG_HALL) {
      if (this->globe_.on_magnet(reading, now))
        this->read_(REG_HALL);
    } else if (reg >= REG_CURTAIN_LEFT && reg <= REG_CURTAIN_RIGHT) {
      this->entrance_[reg - REG_CURTAIN_LEFT] = reading;
      if (reg == REG_CURTAIN_RIGHT && this->visits_.on_entrance(entrance_free(this->entrance_), now) &&
          this->curtain_detected_ != nullptr)
        this->curtain_detected_->publish_state(false);
    }
  }
  for (size_t i = 0; i < sizeof(COMMAND_CHECKS); i++) {
    if (COMMAND_CHECKS[i] == reg && is_answer(reg, value))
      this->command_answers_ |= 1 << i;
  }
  if (reg >= REG_SLEEP_SUNDAY && reg < REG_SLEEP_SUNDAY + SLEEP_REGISTERS) {
    if (!this->sleep_plan_.on_time(reg - REG_SLEEP_SUNDAY, value))
      this->read_(reg);
    this->publish_sleep_();
    return;
  }
  if (reg >= litter_robot4::REG_TIME_DOW && reg <= litter_robot4::REG_TIME_YEAR) {
    const uint8_t index = reg - litter_robot4::REG_TIME_DOW;
    if (value == this->clock_sent_[index])
      this->clock_unanswered_ &= ~(1 << index);
    return;
  }

  switch (reg) {
    case REG_ROBOT_STATUS:
      this->on_robot_status_(value);
      break;
    case REG_DETECTION_EVENT:
      // Also "gone" from a sensor we thought was clear: then its "there" got lost a moment ago.
      this->clear_since_ = now;
      this->cycles_.on_cat(now);
      this->overdue_.on_activity(now);
      if (value == litter_robot4::DETECTION_EVENT_WEIGHT_DETECTED ||
          value == litter_robot4::DETECTION_EVENT_WEIGHT_CLEAR) {
        this->visits_.on_weight_sensor(value == litter_robot4::DETECTION_EVENT_WEIGHT_DETECTED, now);
      } else if (value == litter_robot4::DETECTION_EVENT_CURTAIN_DETECTED ||
                 value == litter_robot4::DETECTION_EVENT_CURTAIN_CLEAR) {
        this->visits_.on_curtain(value == litter_robot4::DETECTION_EVENT_CURTAIN_DETECTED, now);
      }
      if (this->visits_.present())
        this->cycles_.on_pause();
      break;
    case litter_robot4::REG_KEYPAD:
      if (value == litter_robot4::CMD_KEYPAD_RESET) {
        this->on_reset_(now);
        this->visits_.clear_presence(now);
        this->last_reset_ = now;
        this->was_reset_ = true;
      } else {
        this->attend_(now);
      }
      break;
    case REG_CAT_WEIGHT:
      this->visits_.on_cat_weight(static_cast<int16_t>(value) / 100.0f, now);
      break;
    case REG_CYCLE_PHASE:
      if (value == 0)
        break;  // not known, or nonsense: home is 1
      this->phase_ = value;
      this->cycles_.on_phase(value, now);
      this->globe_.on_phase(value, now);
      this->publish_globe_(now);
      break;
    case REG_CYCLE_SUB_STATUS:
      if (value == 0)
        break;
      this->sub_status_ = value;
      if (is_cycle_pause(value))
        this->cycles_.on_pause();
      this->globe_.on_sub_status(value, now);
      this->publish_globe_(now);
      break;
    case REG_GLOBE_CURRENT:
      this->cycles_.on_motor_current(value);
      this->globe_.on_motor_current(value, now);
      break;
    case REG_HOPPER:
      this->on_hopper_(value);
      break;
    case REG_LITTER_DISTANCE:
      if (this->hopper_.on_litter_distance(value, now)) {
        this->hopper_pref_.save(&this->hopper_.memory());
        this->publish_hopper_();
      }
      break;
    case REG_DRAWER_CYCLES:
      if (this->drawer_.on_cycles(value, this->epoch_()))
        this->drawer_pref_.save(&this->drawer_.memory());
      this->publish_drawer_();
      break;
    case REG_DRAWER_LEVEL:
      if (value <= 100)
        this->drawer_.on_level(value);
      this->publish_drawer_();
      break;
    case REG_DRAWER_FULL:
      this->drawer_.on_full(value != 0);
      this->publish_drawer_();
      break;
    case REG_WASTE_PILE:
      if (this->piles_.on_pile(value)) {
        this->piles_pref_.save(&this->piles_.memory());
        this->publish_piles_();
      }
      break;
    case REG_CYCLES_SINCE_FULL:
      if (!this->sure_since_full_.agree(value)) {
        this->read_(reg);
      } else if (this->drawer_.on_cycles_since_full(value, now)) {
        this->on_reset_(now);
      }
      break;
    case litter_robot4::REG_CLEAN_CYCLE_DELAY:
      if (value >= 3 && value <= 60) {
        this->cycle_delay_min_ = value;
        this->delay_known_ = true;
      }
      break;
    case litter_robot4::REG_CLEAN_CYCLE_COUNT:
      if (value == 0)
        break;  // nonsense: a robot that has never cleaned has nothing to count
      if (!this->sure_count_.agree(value)) {
        this->read_(reg);
        break;
      }
      if (this->clean_count_ != UNKNOWN && value > this->clean_count_)
        this->cycles_.on_counted();
      this->clean_count_ = value;
      if (this->overdue_.on_counter(value))
        this->cleaning_pref_.save(&this->overdue_.freeze(millis()));
      break;
    case REG_SLEEPING:
      if (!this->sure_sleeping_.agree(value)) {
        this->read_(reg);
      } else if (value <= 1) {
        this->sleeping_ = value != 0;
        this->sleeping_known_ = true;
      }
      break;
    case REG_TARE:  // also repeats our own command back, which comes to the same
      this->zero_.on_zeroing(now);
      break;
    case REG_SCALE_READY:
      this->zero_.on_ready(value == 1, now);
      if (this->scale_ready_ != nullptr)
        this->scale_ready_->publish_state(value != 0);
      break;
    case REG_SCALE_CALIBRATION:
      if (this->zero_.on_answer(value)) {
        ESP_LOGD(TAG, "Scale zeroed at %u", value);
        if (this->scale_zero_ != nullptr)
          this->scale_zero_->publish_state(this->zero_.grams());
      }
      break;
    case REG_USB_POWER:
      if (this->usb_power_ != nullptr)
        this->usb_power_->publish_state(value != 0);
      break;
    case REG_USB_FAULT:
      if (this->usb_fault_ != nullptr)
        this->usb_fault_->publish_state(value != 0);
      break;
    case REG_LASER_DIRTY:
      if (this->laser_dirty_ != nullptr)
        this->laser_dirty_->publish_state(value != 0);
      break;
    case REG_NIGHT_LIGHT_BRIGHTNESS:
      if (auto *number = this->numbers_[static_cast<size_t>(NumberKind::NIGHT_LIGHT)]; number != nullptr && value <= 100)
        number->publish_state(value);
      break;
    case REG_PANEL_BRIGHTNESS:
      this->panel_brightness_ = value;
      this->publish_numbers_();
      break;
    case REG_PANEL_DIM_THRESHOLDS:
      this->dim_thresholds_ = value;
      this->publish_numbers_();
      break;
    case REG_SLEEP_DAY_MASK:
      if (!this->sleep_plan_.on_mask(value))
        this->read_(reg);
      this->publish_sleep_();
      break;
    case REG_MAINBOARD_VERSION:
      if (this->version_asked_ != 0 && this->version_index_ < 4) {
        this->version_[this->version_index_++] = value;
        this->version_asked_ = 0;
        this->version_tries_ = 0;
        if (this->version_index_ == 4 && this->mainboard_ != nullptr) {
          char buf[32];
          snprintf(buf, sizeof(buf), "%u.%u.%u.%u", this->version_[0], this->version_[1], this->version_[2],
                   this->version_[3]);
          this->mainboard_->publish_state(buf);
        }
      }
      break;
    default:
      break;
  }
}

void PoobotLr4::on_robot_status_(uint16_t status) {
  if (!is_robot_status(status)) {
    this->confirm_status_ = true;  // the answer to another question, see READINGS: ask again
    return;
  }
  const uint32_t now = millis();
  this->cycles_.on_status(status, now);
  if (status == this->robot_status_)
    return;
  if (status == ROBOT_POWERING_ON) {
    this->clock_synced_ = false;
    this->clock_tries_ = 0;
  }
  // From "Cat detected" straight to Ready: the countdown was cancelled with Reset, also when the message
  // about the button got lost.
  const bool cancelled = this->robot_status_ == ROBOT_CAT_DETECTED && status == ROBOT_READY;
  if (status == ROBOT_CAT_DETECTED) {
    this->visits_.on_robot_report();
  } else if (cancelled) {
    this->on_reset_(now);
  } else if (is_attended(status)) {
    this->attend_(now);
  }
  this->robot_status_ = status;
  this->status_changed_ = now;
  this->confirm_status_ = true;
}

// Someone is at the robot. Whatever they decided holds for every cat that had left by then, also for one
// whose visit is not finished yet.
void PoobotLr4::attend_(uint32_t now) {
  this->unsaved_ |= this->overdue_.hands_off();
  this->attended_known_ = true;
  this->attended_at_ = now;
}

// Reset means "leave it alone". But after the drawer was emptied it means "go on", also when it is pressed
// again to zero the scale. Then the wait starts over for the visits that a robot with a full drawer ignored.
void PoobotLr4::on_reset_(uint32_t now) {
  if (!this->drawer_.just_emptied(now)) {
    this->attend_(now);
    return;
  }
  this->attended_known_ = false;
  this->overdue_.hold(now);
  this->unsaved_ = true;
}

void PoobotLr4::on_hopper_(uint16_t value) {
  const uint32_t now = millis();
  // Messages sent during a dispense are events, not the hopper's on/off setting.
  const bool event = (value >> 8) != 0;
  if (!event)
    this->hopper_word_ = value;
  if (value == litter_robot4::LITTER_HOPPER_DISABLED || value == litter_robot4::LITTER_HOPPER_NOT_CONNECTED) {
    if (this->hopper_.forget())
      this->hopper_pref_.save(&this->hopper_.memory());
  } else if ((value >> 8) == litter_robot4::LITTER_HOPPER_START_HIGH) {
    if (!this->hopper_.running())
      this->hopper_.on_run_start(now);
  } else if ((value >> 12) == HOPPER_GAUGE_PHASE) {
    if (this->hopper_.on_gauge(value & 0x0FFF))
      this->hopper_pref_.save(&this->hopper_.memory());
  } else {
    this->hopper_.on_run_end(now);
  }
  this->publish_hopper_();
}

// ---------------------------------------------------------------------------
// Periodic work
// ---------------------------------------------------------------------------

bool PoobotLr4::moving_() const {
  return this->cycles_.running() || this->phase_ > 1 || this->sub_status_ > 1 || this->hopper_.running();
}

bool PoobotLr4::idle_(uint32_t now) const {
  return this->robot_status_ == ROBOT_READY && now - this->status_changed_ >= IDLE_MS && !this->moving_() &&
         !this->visits_.active() && !this->hopper_.waiting(now) && !this->sleep_plan_.editing();
}

bool PoobotLr4::automatic_() const { return this->auto_cycle_ == nullptr || this->auto_cycle_->state; }

uint32_t PoobotLr4::epoch_() const {
  if (this->clock_ == nullptr)
    return 0;
  const auto now = this->clock_->now();
  return now.is_valid() ? static_cast<uint32_t>(now.timestamp) : 0;
}

void PoobotLr4::poll_(uint32_t now) {
  // Normally the mainboard speaks first. If it has nothing to say, ask.
  if ((!this->linked_ && now < FIRST_WORD_MS) || now - this->last_poll_ < POLL_SPACING_MS)
    return;
  if (this->command_ != Command::NONE)
    return;  // nothing may queue up in front of a command that was just found safe
  if (now - this->asked_everything_ < RESYNC_QUIET_MS)
    return;

  const bool moving = this->moving_();
  if (moving || this->visits_.active() || this->visits_.present()) {
    const uint8_t *registers = moving ? MOTION_REGISTERS : PRESENCE_REGISTERS;
    const size_t count = moving ? sizeof(MOTION_REGISTERS) : sizeof(PRESENCE_REGISTERS);
    if (now - this->last_fast_ >= FAST_SWEEP_MS) {
      this->last_fast_ = now;
      this->fast_index_ = 0;
    }
    if (this->fast_index_ < count) {
      this->last_poll_ = now;
      this->read_(registers[this->fast_index_++]);
      return;
    }
  }

  if (this->ask_scale_(now))
    return;

  if (this->slow_index_ < sizeof(SLOW_REGISTERS)) {
    if (this->slow_index_ == 0) {
      if (now - this->last_slow_ < SLOW_SWEEP_MS)
        return;
      this->last_slow_ = now;
    }
    this->last_poll_ = now;
    this->read_(SLOW_REGISTERS[this->slow_index_++]);
    return;
  }

  // Between sweeps, read the four parts of the mainboard version, one answer at a time.
  if (this->version_index_ < 4 && this->version_tries_ < 10) {
    if (this->version_asked_ == 0 || now - this->version_asked_ >= 1000) {
      this->last_poll_ = now;
      this->version_asked_ = now == 0 ? 1 : now;
      this->version_tries_++;
      this->read_(REG_MAINBOARD_VERSION, this->version_index_);
    }
    return;
  }
  this->slow_index_ = 0;
}

bool PoobotLr4::ask_scale_(uint32_t now) {
  switch (this->zero_.next(now)) {
    case ScaleZero::Ask::NOTHING:
      return false;
    case ScaleZero::Ask::READY:
      this->read_(REG_SCALE_READY);
      break;
    case ScaleZero::Ask::RANGE:
      this->read_(REG_SCALE_CALIBRATION, ScaleZero::RANGE_INDEX);
      break;
    case ScaleZero::Ask::POINT:
      this->read_(REG_SCALE_CALIBRATION, ScaleZero::POINT_INDEX);
      break;
  }
  this->last_poll_ = now;
  return true;
}

void PoobotLr4::tick_(uint32_t now) {
  this->check_link_(now);
  if (this->globe_.turning() && now - this->globe_told_ >= GLOBE_MS)
    this->publish_globe_(now);
  this->track_visits_(now);
  this->track_cleaning_(now);
  this->clean_forgotten_(now);
  this->run_command_(now);
  this->edit_sleep_(now);

  const bool client = api::global_api_server != nullptr && api::global_api_server->is_connected_with_state_subscription();
  if (client) {
    this->last_api_ = now;
    this->had_client_ = true;
  }
  if (!client || this->home_clients_ == 0) {
    this->home_since_ = now;
    this->visits_told_ = 0;
  }

  // Visits and cycles carry the real time, so they wait until Home Assistant has sent it.
  if (const uint32_t epoch = this->epoch_(); epoch != 0) {
    this->tell_visits_(now, epoch);
    if (this->has_pending_cycle_) {
      this->has_pending_cycle_ = false;
      const Cycle &cycle = this->finished_;
      this->last_cycle_record_ = {epoch - (now - this->finished_at_) / 1000, cycle.duration_s, cycle.peak_current_ma,
                                  cycle.result, cycle.timed};
      this->cycle_pref_.save(&this->last_cycle_record_);
      this->publish_cycle_();
    }
    this->sync_clock_(now);
  }

  // The mainboard announces changes once. Asking for everything again now and then repairs any
  // announcement lost to a busy moment, which would otherwise show a wrong state until a restart.
  if (now - this->last_resync_ >= RESYNC_MS && this->idle_(now) && this->command_ == Command::NONE &&
      (this->slow_index_ == 0 || this->slow_index_ >= sizeof(SLOW_REGISTERS))) {
    this->last_resync_ = now;
    this->ask_everything_();
  }

  // Both have an end of their own, so a sensor or a cycle that hangs cannot prevent this for ever.
  if (offline_restart_due(now - this->last_api_, this->had_client_) && !this->visits_.in_progress(now) &&
      !this->cycles_.in_progress(now)) {
    ESP_LOGW(TAG, "Home Assistant has not connected for a long time; restarting the Wi-Fi module");
    App.safe_reboot();
  }
}

void PoobotLr4::on_client(const char *name, bool connected) {
  if (strncmp(name, "Home Assistant", 14) != 0)
    return;
  if (connected) {
    this->home_clients_++;
    // It may be back before its old, broken connection has ended: what that one was told may be lost.
    this->visits_told_ = 0;
    this->home_since_ = millis();
  } else if (this->home_clients_ > 0) {
    this->home_clients_--;
  }
}

// One visit at a time, so an automation can handle each. They leave the queue together once Home Assistant
// must have heard them: a connection that broke silently is only noticed after two and a half minutes.
// Otherwise they are told again, with the same times.
void PoobotLr4::tell_visits_(uint32_t now, uint32_t epoch) {
  if (this->visit_queue_.count == 0)
    return;
  if (this->visit_queue_.date(epoch, now / 1000))
    this->checkpoint_();
  if (now - this->home_since_ < HOME_SETTLE_MS || now - this->last_visit_told_ < VISIT_SPACING_MS)
    return;
  if (this->visits_told_ < this->visit_queue_.count) {
    this->last_visit_told_ = now;
    this->last_visit_record_ = this->visit_queue_.records[this->visits_told_++];
    this->visit_pref_.save(&this->last_visit_record_);
    this->publish_visit_();
  } else if (now - this->last_visit_told_ >= HEARD_MS) {
    for (; this->visits_told_ > 0; this->visits_told_--)
      this->visit_queue_.pop();
    this->checkpoint_();
  }
}

// Keeps what we believe about the robot true when a message gets lost on the way.
void PoobotLr4::check_link_(uint32_t now) {
  const bool answering = this->linked_ && now - this->last_frame_ < LINK_LOST_MS;
  if (this->mainboard_link_ != nullptr && (answering || now >= LINK_LOST_MS) &&
      (!this->mainboard_link_->has_state() || this->mainboard_link_->state != answering)) {
    if (!answering)
      ESP_LOGE(TAG, "The robot's mainboard has stopped answering");
    this->mainboard_link_->publish_state(answering);
  }
  if (!answering)
    return;

  // The mainboard announces a change once, and repeats our own start command back even when it
  // refuses it. So every change is checked a moment later, and again while it lasts.
  if (this->command_ != Command::NONE)
    return;
  const uint32_t since_read = now - this->last_status_read_;
  const bool ready = this->robot_status_ == ROBOT_READY;
  const bool still = ready || this->robot_status_ == ROBOT_CAT_DETECTED || this->robot_status_ == ROBOT_CAT_ON_SCALE;
  const bool turning = this->phase_ >= 2 && this->phase_ <= 5;
  if ((this->confirm_status_ && now - this->status_changed_ >= STATUS_CONFIRM_MS) ||
      (!ready && since_read >= STATUS_RECHECK_MS) || (still && turning && since_read >= STATUS_DOUBT_MS)) {
    this->confirm_status_ = false;
    this->last_status_read_ = now;
    this->read_(REG_ROBOT_STATUS);
  }
  if (this->hopper_.run_is_stale(now) && now - this->last_hopper_read_ >= HOPPER_RECHECK_MS) {
    this->last_hopper_read_ = now;
    this->read_(REG_HOPPER);
  }
}

void PoobotLr4::track_visits_(uint32_t now) {
  const bool weighed = now - this->last_weight_ < 2 * SLOW_SWEEP_MS;
  const bool loaded = weighed && this->live_weight_ >= VisitTracker::MIN_WEIGHT_LB;
  const bool scale_empty = weighed && this->visits_.scale_empty();
  // Only while the robot is Ready. With "Cat detected" and both sensors off, Smart Cat Detection would
  // take a sensor that hangs for a false alarm and press Reset, again and again.
  if (this->visits_.presence_is_stale(now, this->robot_status_ == ROBOT_READY, scale_empty)) {
    ESP_LOGW(TAG, "A cat sensor stayed on while the robot is Ready; clearing it");
    this->visits_.expire_presence();
    if (this->weight_detected_ != nullptr)
      this->weight_detected_->publish_state(false);
    if (this->curtain_detected_ != nullptr)
      this->curtain_detected_->publish_state(false);
  }
  if (this->visits_.present() || loaded)
    this->clear_since_ = now;

  // Also true for an earlier visit that was never cleaned up, such as one while the robot slept, and when
  // the robot sees a cat again right after a Reset. It may know better than the sensors we hear of, and
  // Smart Cat Detection would press Reset for ever. Said again and again, because it forgets: when it is
  // switched off and on, or when a garbled status looks like a change.
  const bool insists = this->was_reset_ && this->status_changed_ - this->last_reset_ < INSIST_MS;
  if (this->robot_status_ == ROBOT_CAT_DETECTED && now - this->last_confirmed_ >= CONFIRM_SPACING_MS &&
      (this->visits_.confirmed() || this->overdue_.outstanding() || insists)) {
    this->last_confirmed_ = now;
    this->cat_confirmed_callback_.call();
  }
  if (this->overdue_.set_in_use(this->visits_.counts()))
    this->checkpoint_();

  Visit visit{};
  if (!this->visits_.tick(now, scale_empty, visit))
    return;
  ESP_LOGI(TAG, "Cat visit: %" PRIu32 " s, %.2f lb", visit.duration_s, visit.weight_lb);
  if (this->visit_queue_.count == VisitQueue::CAPACITY && this->visits_told_ > 0)
    this->visits_told_--;  // the oldest makes room
  const uint32_t epoch = this->epoch_();
  this->visit_queue_.push({static_cast<int64_t>(epoch != 0 ? epoch : now / 1000) - visit.ended_ago_s,
                           visit.duration_known ? visit.duration_s : 0, visit.weight_lb, epoch != 0});
  if (!std::isnan(visit.weight_lb))
    this->visit_callback_.call(visit.weight_lb, visit.duration_s);

  // The globe may have emptied after this cat already: the cycle stopped for it and went on, or the
  // visit was noticed late.
  const uint32_t left_ago = visit.ended_ago_s * 1000;
  if (!this->emptied_known_ || now - this->emptied_at_ > left_ago)
    this->overdue_.on_visit(now - left_ago, now);
  if (this->attended_known_ && now - this->attended_at_ <= left_ago)
    this->overdue_.hands_off();
  this->overdue_.set_in_use(false);
  this->checkpoint_();
}

void PoobotLr4::track_cleaning_(uint32_t now) {
  bool changed = this->unsaved_;
  this->unsaved_ = false;
  if (this->cycles_.running() && !this->was_running_)
    changed |= this->overdue_.recount();
  this->was_running_ = this->cycles_.running();

  if (this->cycles_.take_emptied(now, this->emptied_at_)) {
    this->emptied_known_ = true;
    changed |= this->overdue_.on_emptied(this->emptied_at_, now);
  }
  Cycle cycle{};
  if (this->cycles_.take_finished(cycle)) {
    this->finished_ = cycle;
    this->finished_at_ = now;
    this->has_pending_cycle_ = true;
    if (cycle.result == CycleResult::STOPPED) {
      changed |= this->overdue_.recount();
      changed |= this->overdue_.hands_off();  // a jam, or a person: not ours to try again
    } else if (cycle.emptied_seen) {
      this->emptied_known_ = true;
      this->emptied_at_ = cycle.emptied_at;
      changed |= this->overdue_.on_cleaned(cycle.emptied_at, now);
    }
    // Otherwise we were restarting while the globe emptied. Nobody knows whether the last cat came before
    // or after that, so its visit keeps waiting: one more cycle does no harm.
  } else if (this->cycles_.running() && !this->cycles_.in_progress(now)) {
    changed |= this->overdue_.raise(now);
  } else if (!this->automatic_()) {
    changed |= this->overdue_.hold(now);
  } else if (this->clean_count_ != UNKNOWN && this->idle_(now)) {
    changed |= this->overdue_.on_rest(this->clean_count_);
  }
  // Too long ago to compare times with.
  if (this->emptied_known_ && now - this->emptied_at_ > DAY_MS)
    this->emptied_known_ = false;
  if (this->attended_known_ && now - this->attended_at_ > DAY_MS)
    this->attended_known_ = false;

  if (this->overdue_.wants_counter() && !this->moving_() && this->command_ == Command::NONE &&
      now - this->last_count_read_ >= COUNT_RETRY_MS) {
    this->last_count_read_ = now;
    this->read_(litter_robot4::REG_CLEAN_CYCLE_COUNT);
  }
  // After a restart the wait goes on, but not before the robot has told how long it is and whether it sleeps.
  this->overdue_.set_delay(this->cycle_delay_min_ * 60000UL);
  if (((this->delay_known_ && this->sleeping_known_) || now >= SETTINGS_PATIENCE_MS) &&
      this->overdue_.tick(now, this->sleeping_, this->cycles_.in_progress(now)))
    changed = true;
  // "Cat detected" long after the last sign of one: something blocks the entrance, or a sensor hangs. The
  // robot then waits for ever, also if we missed the visit because the module was restarting.
  if (this->robot_status_ == ROBOT_CAT_DETECTED && this->automatic_() && !this->visits_.active() &&
      now - this->status_changed_ >= this->overdue_.allowed() &&
      this->visits_.quiet_for(now) >= this->overdue_.allowed() && this->overdue_.raise(now))
    changed = true;
  if (changed) {
    this->checkpoint_();
  } else if (this->overdue_.outstanding() && !this->overdue_.overdue() && now - this->last_wait_saved_ >= WAIT_SAVE_MS) {
    this->last_wait_saved_ = now;
    this->cleaning_pref_.save(&this->overdue_.freeze(now));
  }
  if (this->cleaning_overdue_ != nullptr && this->cleaning_overdue_->state != this->overdue_.overdue()) {
    if (this->overdue_.overdue())
      ESP_LOGW(TAG, "The box was used and not cleaned in time");
    this->cleaning_overdue_->publish_state(this->overdue_.overdue());
  }
  if (this->needs_cleaning_ != nullptr && this->needs_cleaning_->state != this->overdue_.outstanding())
    this->needs_cleaning_->publish_state(this->overdue_.outstanding());
}

// The box was used, and the robot, which would say "Cat detected" until it cleans, says Ready. It forgets a
// cat that comes in while the globe is on its way back (seen live, a visit of three minutes), one that
// came while Auto Cycle was off, and everything in a power cut. So start one cycle after the usual wait,
// with the same checks as every command. But when it stopped because its drawer is full, it is right.
void PoobotLr4::clean_forgotten_(uint32_t now) {
  if (this->command_ == Command::NONE && now - this->clean_tried_ >= CLEAN_RETRY_MS && this->should_clean_(now)) {
    this->clean_tried_ = now;
    this->request_command(Command::CLEAN);
    this->command_since_ = now;  // not a moment later than the time run_command_ compares it with
  }
}

// Asked again right before the globe starts, because a lot can happen while the mainboard answers.
bool PoobotLr4::should_clean_(uint32_t now) const {
  return this->overdue_.may_clean(now, this->cycle_delay_min_ * 60000UL) && this->automatic_() && this->delay_known_ &&
         this->sleeping_known_ && !this->sleeping_ && this->drawer_.has_room() && this->idle_(now) &&
         !this->visits_.assumed_clear();
}

// The mainboard clock drives the sleep schedule. It is set as soon as the time is known, once a day,
// after a power-up and when daylight saving time changes.
void PoobotLr4::sync_clock_(uint32_t now) {
  if (!this->linked_ || this->moving_() || this->command_ != Command::NONE)
    return;
  const int32_t offset = ESPTime::timezone_offset();
  if (this->clock_synced_) {
    if (offset == this->clock_offset_ && now - this->last_clock_sync_ < CLOCK_SYNC_MS)
      return;
    this->clock_synced_ = false;
    this->clock_tries_ = 0;
  }
  // The mainboard repeats every value it took. Until all seven came back, try again, ever less often.
  if (this->clock_tries_ > 0) {
    if (this->clock_unanswered_ == 0 && offset == this->clock_offset_) {
      ESP_LOGI(TAG, "The robot's clock is set");
      this->clock_synced_ = true;
      return;
    }
    if (now - this->last_clock_sync_ < this->clock_tries_ * CLOCK_RETRY_MS)
      return;
  }
  const auto time = this->clock_->now();
  // Hours, minutes and seconds are separate writes, so stay clear of a minute change.
  if (time.second < 2 || time.second > 55)
    return;
  this->clock_offset_ = offset;
  this->last_clock_sync_ = now;
  this->clock_unanswered_ = (1 << CLOCK_REGISTERS) - 1;
  if (this->clock_tries_ < 60)
    this->clock_tries_++;
  const uint16_t values[CLOCK_REGISTERS] = {static_cast<uint16_t>(time.day_of_week - 1),
                                            time.hour,
                                            time.minute,
                                            time.second,
                                            time.day_of_month,
                                            time.month,
                                            static_cast<uint16_t>(time.year % 100)};
  for (uint8_t i = 0; i < CLOCK_REGISTERS; i++) {
    this->clock_sent_[i] = values[i];
    this->write_(litter_robot4::REG_TIME_DOW + i, values[i]);
  }
}

// ---------------------------------------------------------------------------
// Publishing
// ---------------------------------------------------------------------------

// The time stamp goes last: automations trigger on it and can then read the other two.
void PoobotLr4::publish_visit_() {
  const VisitRecord record = this->last_visit_record_;
  if (!record.dated)
    return;
  if (this->visit_weight_ != nullptr)
    this->visit_weight_->publish_state(record.weight_lb);
  if (this->visit_duration_ != nullptr)
    this->visit_duration_->publish_state(record.duration_s == 0 ? NAN : record.duration_s);
  if (this->last_visit_ != nullptr) {
    char buf[32];
    format_utc(record.left, buf, sizeof(buf));
    this->last_visit_->publish_state(buf);
  }
}

void PoobotLr4::publish_cycle_() {
  const CycleRecord cycle = this->last_cycle_record_;
  if (this->cycle_duration_ != nullptr)
    this->cycle_duration_->publish_state(cycle.timed ? cycle.duration_s : NAN);
  if (this->cycle_peak_current_ != nullptr)
    this->cycle_peak_current_->publish_state(cycle.timed ? cycle.peak_current_ma : NAN);
  if (this->last_cycle_result_ != nullptr) {
    this->last_cycle_result_->publish_state(cycle.result == CycleResult::COMPLETED               ? "Completed"
                                            : cycle.result == CycleResult::COMPLETED_AFTER_PAUSE ? "Completed after pause"
                                                                                                 : "Stopped early");
  }
  if (this->last_cycle_ != nullptr) {
    char buf[32];
    format_utc(cycle.ended, buf, sizeof(buf));
    this->last_cycle_->publish_state(buf);
  }
}

void PoobotLr4::publish_hopper_() {
  if (this->hopper_empty_ != nullptr)
    this->hopper_empty_->publish_state(this->hopper_.empty());
  if (this->hopper_level_ != nullptr)
    this->hopper_level_->publish_state(this->hopper_.level());
  if (this->hopper_status_ == nullptr || this->hopper_word_ == UNKNOWN)
    return;
  const char *status = "Ready";
  if (this->hopper_word_ == litter_robot4::LITTER_HOPPER_DISABLED) {
    status = "Disabled";
  } else if (this->hopper_word_ == litter_robot4::LITTER_HOPPER_NOT_CONNECTED) {
    status = "Not connected";
  } else if (this->hopper_.running()) {
    status = "Running";
  } else if (this->hopper_.empty()) {
    status = "Needs refill";
  }
  this->hopper_status_->publish_state(status);
}

void PoobotLr4::publish_drawer_() {
  const auto publish = [](sensor::Sensor *sensor, float value) {
    if (sensor == nullptr || value == sensor->state || (std::isnan(value) && std::isnan(sensor->state)))
      return;
    sensor->publish_state(value);
  };
  publish(this->drawer_cycles_left_, this->drawer_.cycles_left());
  if (const uint32_t epoch = this->epoch_(); epoch != 0)
    publish(this->drawer_days_left_, this->drawer_.days_left(epoch));
}

void PoobotLr4::publish_piles_() {
  for (uint8_t i = 0; i < WastePiles::SPOTS; i++) {
    if (this->waste_piles_[i] != nullptr)
      this->waste_piles_[i]->publish_state(this->piles_.memory().percent[i]);
  }
}

void PoobotLr4::publish_globe_(uint32_t now) {
  if (this->globe_position_ == nullptr)
    return;
  const float position = std::round(this->globe_.position(now));
  if (std::isnan(position) || position == this->globe_position_->state)
    return;
  this->globe_told_ = now;
  this->globe_position_->publish_state(position);
}

void PoobotLr4::publish_numbers_() {
  const auto publish = [this](NumberKind kind, uint16_t value) {
    if (auto *number = this->numbers_[static_cast<size_t>(kind)]; number != nullptr && value <= 100)
      number->publish_state(value);
  };
  if (this->panel_brightness_ != UNKNOWN) {
    publish(NumberKind::PANEL_BRIGHT_ROOM, this->panel_brightness_ >> 8);
    publish(NumberKind::PANEL_DARK_ROOM, this->panel_brightness_ & 0xFF);
  }
  if (this->dim_thresholds_ != UNKNOWN) {
    publish(NumberKind::BRIGHTEN_ABOVE, this->dim_thresholds_ >> 8);
    publish(NumberKind::DIM_BELOW, this->dim_thresholds_ & 0xFF);
  }
}

// While a change is being carried out this shows the wish, so the switch does not flicker.
void PoobotLr4::publish_sleep_() {
  if (this->sleep_schedule_ != nullptr && this->sleep_plan_.on_known())
    this->sleep_schedule_->publish_state(this->sleep_plan_.on());
  if (this->sleep_time_ != nullptr && this->sleep_plan_.sleep() != UNKNOWN)
    static_cast<PoobotTime *>(this->sleep_time_)->show(this->sleep_plan_.sleep());
  if (this->wake_time_ != nullptr && this->sleep_plan_.wake() != UNKNOWN)
    static_cast<PoobotTime *>(this->wake_time_)->show(this->sleep_plan_.wake());
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

void PoobotLr4::write_(uint8_t reg, uint16_t value) {
  this->parent_->queue_register_write(static_cast<litter_robot4::Register>(reg), value);
}

void PoobotLr4::read_(uint8_t reg, uint16_t index) {
  this->parent_->queue_register_read(static_cast<litter_robot4::Register>(reg), index);
}

void PoobotLr4::write_usb_power(bool on) { this->write_(REG_USB_POWER, on ? 1 : 0); }

void PoobotLr4::write_sleep_schedule(bool on) {
  if (!this->sleep_plan_.set_on(on))
    ESP_LOGW(TAG, "The sleep schedule has not been read yet; try again in a moment");
  this->publish_sleep_();
}

void PoobotLr4::write_sleep_window(bool is_wake, uint16_t minutes) {
  if (!this->sleep_plan_.set_time(is_wake, minutes))
    ESP_LOGW(TAG, "Sleep time not changed: start and end must differ, or the robot would never clean");
  this->publish_sleep_();
}

void PoobotLr4::edit_sleep_(uint32_t now) {
  if (this->command_ != Command::NONE && this->command_checked_)
    return;  // nothing may queue up in front of a command that was just found safe
  switch (this->sleep_plan_.tick(now, this->idle_(now))) {
    case SleepPlan::Step::NONE:
      return;
    case SleepPlan::Step::WRITE_MASK:
      this->write_(REG_SLEEP_DAY_MASK, this->sleep_plan_.mask_to_write());
      return;
    case SleepPlan::Step::WRITE_TIMES:
      for (uint8_t i = 0; i < SLEEP_REGISTERS; i++)
        this->write_(REG_SLEEP_SUNDAY + i, i % 2 == 0 ? this->sleep_plan_.sleep() : this->sleep_plan_.wake());
      return;
    case SleepPlan::Step::DONE:
      this->publish_sleep_();
      return;
    case SleepPlan::Step::FAILED:
      // Its answers put the switch and the times back to what is really set.
      ESP_LOGE(TAG, "The mainboard did not take the sleep schedule");
      this->read_(REG_SLEEP_DAY_MASK);
      [[fallthrough]];
    case SleepPlan::Step::READ_TIMES:
      for (uint8_t i = 0; i < SLEEP_REGISTERS; i++)
        this->read_(REG_SLEEP_SUNDAY + i);
      return;
    case SleepPlan::Step::READ_MASK:
      this->read_(REG_SLEEP_DAY_MASK);
      return;
  }
}

void PoobotLr4::write_number(NumberKind kind, float value) {
  const uint8_t percent = to_percent(value);
  switch (kind) {
    case NumberKind::NIGHT_LIGHT:
      this->write_(REG_NIGHT_LIGHT_BRIGHTNESS, percent);
      break;
    case NumberKind::PANEL_BRIGHT_ROOM:
    case NumberKind::PANEL_DARK_ROOM: {
      if (this->panel_brightness_ == UNKNOWN)
        return;
      uint8_t bright = this->panel_brightness_ >> 8, dark = this->panel_brightness_ & 0xFF;
      (kind == NumberKind::PANEL_BRIGHT_ROOM ? bright : dark) = percent;
      this->write_(REG_PANEL_BRIGHTNESS, pack_bytes(bright, dark));
      break;
    }
    case NumberKind::DIM_BELOW:
    case NumberKind::BRIGHTEN_ABOVE: {
      if (this->dim_thresholds_ == UNKNOWN)
        return;
      uint8_t above = this->dim_thresholds_ >> 8, below = this->dim_thresholds_ & 0xFF;
      (kind == NumberKind::BRIGHTEN_ABOVE ? above : below) = percent == 0 ? 1 : percent;
      order_thresholds(above, below, kind == NumberKind::BRIGHTEN_ABOVE);
      this->write_(REG_PANEL_DIM_THRESHOLDS, pack_bytes(above, below));
      break;
    }
    case NumberKind::DISPENSE_TIME:
      if (auto *number = this->numbers_[static_cast<size_t>(kind)])
        number->publish_state(dispense_word(value) & 0xFF);
      break;
  }
}

void PoobotLr4::ask_everything_() {
  this->asked_everything_ = millis();
  this->parent_->request_poll();
}

void PoobotLr4::request_command(Command command) {
  this->command_ = command;
  this->command_since_ = millis();
  this->command_checked_ = false;
}

// Asks the mainboard how things stand right now, and acts only on its answers.
void PoobotLr4::run_command_(uint32_t now) {
  if (this->command_ == Command::NONE)
    return;
  const Command command = this->command_;
  const char *name = command == Command::TARE_SCALE   ? "Tare Scale"
                     : command == Command::CLEAN      ? "Cleaning a forgotten visit"
                                                      : "Dispense Litter";
  if (now - this->command_since_ >= COMMAND_PATIENCE_MS) {
    this->command_ = Command::NONE;
    ESP_LOGW(TAG, "%s refused: the robot did not answer every question about its state", name);
    return;
  }
  // The command must go out the moment it was found safe, so nothing else may be waiting then.
  const bool quiet = waiting(*this->parent_) == 0 && !this->sleep_plan_.editing();
  if (!this->command_checked_) {
    if (!quiet)
      return;
    this->command_checked_ = true;
    this->command_checked_at_ = now;
    this->command_answers_ = 0;
    for (float &distance : this->entrance_)
      distance = NAN;
    for (uint8_t reg : COMMAND_CHECKS)
      this->read_(reg);
    return;
  }
  if (this->command_answers_ != ALL_ANSWERS || !quiet) {
    if (this->command_answers_ == ALL_ANSWERS || now - this->command_checked_at_ >= COMMAND_TIMEOUT_MS)
      this->command_checked_ = false;  // something got in between, or lost: ask again
    return;
  }
  this->command_ = Command::NONE;
  if (this->moving_() || now - this->dispensed_at_ < this->dispenses_for_ ||
      (command == Command::CLEAN && !this->should_clean_(now)) ||
      !safe_to_act({this->robot_status_, this->visits_.present(), this->visits_.active(), now - this->clear_since_, true,
                    this->phase_, this->sub_status_, this->live_weight_, this->entrance_})) {
    ESP_LOGW(TAG, "%s refused: the robot must be Ready and empty, with no cat near for 30 seconds", name);
    return;
  }
  switch (command) {
    case Command::TARE_SCALE:
      this->write_(REG_TARE, 1);
      return;
    case Command::CLEAN:
      ESP_LOGI(TAG, "The box was used and the robot has forgotten it: cleaning");
      this->write_(REG_ROBOT_STATUS, litter_robot4::CMD_START_CLEAN);
      this->overdue_.on_attempt();
      this->checkpoint_();
      return;
    case Command::DISPENSE_LITTER: {
      if (this->hopper_word_ == UNKNOWN || this->hopper_word_ == litter_robot4::LITTER_HOPPER_DISABLED ||
          this->hopper_word_ == litter_robot4::LITTER_HOPPER_NOT_CONNECTED) {
        ESP_LOGW(TAG, "Dispense Litter refused: the hopper is off or missing");
        return;
      }
      const auto *number = this->numbers_[static_cast<size_t>(NumberKind::DISPENSE_TIME)];
      const uint16_t word = dispense_word(number != nullptr ? number->state : 3.0f);
      this->write_(REG_HOPPER, word);
      // The robot says when it starts and stops, but that may get lost.
      this->dispensed_at_ = now;
      this->dispenses_for_ = ((word & 0xFF) + 2) * 1000;
      return;
    }
    case Command::NONE:
      return;
  }
}

}  // namespace esphome::poobot_lr4
