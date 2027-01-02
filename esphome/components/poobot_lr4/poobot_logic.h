#pragma once

// Decision logic for the Poobots Litter-Robot 4 firmware.
//
// Pure C++ with no ESPHome dependency, so every rule here is unit-tested on a PC
// (tests/firmware/test_poobot_logic.cpp). Times are millis() values and wrap safely.

#include <cmath>
#include <cstddef>
#include <cstdint>

namespace esphome::poobot_lr4 {

// ---------------------------------------------------------------------------
// Registers
// ---------------------------------------------------------------------------

enum Reg : uint8_t {
  REG_TARE = 0x03,
  REG_SCALE_READY = 0x04,
  REG_CAT_WEIGHT = 0x09,
  REG_HOPPER = 0x0C,
  REG_PANEL_BRIGHTNESS = 0x0E,
  REG_NIGHT_LIGHT_BRIGHTNESS = 0x19,
  REG_SLEEP_DAY_MASK = 0x1D,
  REG_SLEEP_SUNDAY = 0x1E,  // sleep and wake minutes alternate, Sunday to Saturday (0x1E..0x2B)
  REG_PANEL_DIM_THRESHOLDS = 0x2C,
  REG_SLEEPING = 0x32,
  REG_ROBOT_STATUS = 0x34,
  REG_PINCH = 0x36,
  REG_DETECTION_EVENT = 0x37,
  REG_USB_POWER = 0x38,
  REG_USB_FAULT = 0x39,
  REG_DRAWER_CYCLES = 0x42,
  REG_DRAWER_LEVEL = 0x43,
  REG_DRAWER_FULL = 0x44,
  REG_CYCLES_SINCE_FULL = 0x45,
  REG_LITTER_DISTANCE = 0x47,
  REG_HIGHEST_PILE = 0x49,
  REG_LASER_DIRTY = 0x4C,
  REG_MOTOR_RETRACT_FAULT = 0x4D,
  REG_CYCLE_PHASE = 0x4E,
  REG_CYCLE_SUB_STATUS = 0x4F,
  REG_SUPPLY_VOLTAGE = 0x50,
  REG_AMBIENT_LIGHT = 0x51,
  REG_BONNET_RAW = 0x52,
  REG_HALL = 0x53,
  REG_GLOBE_CURRENT = 0x54,
  REG_HOPPER_CURRENT = 0x55,
  REG_DRAWER_RAW = 0x56,
  REG_LIVE_WEIGHT = 0x57,
  REG_CURTAIN_LEFT = 0x58,
  REG_CURTAIN_CENTER = 0x59,
  REG_CURTAIN_RIGHT = 0x5A,
  REG_WASTE_PILE = 0x67,
  REG_SCALE_CALIBRATION = 0x76,  // indexed, see ScaleZero
  REG_MAINBOARD_VERSION = 0x7F,
};

enum RobotStatus : uint16_t {
  ROBOT_OFF = 0x01,
  ROBOT_POWERING_ON = 0x02,
  ROBOT_POWERING_OFF = 0x03,
  ROBOT_READY = 0x04,
  ROBOT_BONNET_REMOVED = 0x05,
  ROBOT_CAT_DETECTED = 0x07,
  ROBOT_CLEAN_CYCLE = 0x0A,
  ROBOT_EMPTYING = 0x0B,
  ROBOT_POWER_UP_CYCLE = 0x0D,
  ROBOT_CAT_ON_SCALE = 0x19,
};

// A person is at the robot: the bonnet is off, it was switched off or on, or it empties itself on request.
inline bool is_attended(uint16_t status) {
  return status != ROBOT_READY && status != ROBOT_CAT_DETECTED && status != ROBOT_CAT_ON_SCALE &&
         status != ROBOT_CLEAN_CYCLE && status != ROBOT_POWER_UP_CYCLE;
}

// A reading taken from the mainboard: how to scale it and which raw values are physically possible.
// The mainboard occasionally answers a read with another register's value (seen live: 0x2065, a
// hopper word, in the cycle sub-status register), so anything outside the range is dropped.
struct ReadingSpec {
  uint8_t reg;
  float scale;
  int32_t min;
  int32_t max;
  float min_change;  // smallest change worth sending to Home Assistant
};

inline constexpr ReadingSpec READINGS[] = {
    {REG_PINCH, 1.0f, 0, 255, 0.0f},
    {REG_DRAWER_CYCLES, 1.0f, 0, 5000, 0.0f},
    {REG_CYCLES_SINCE_FULL, 1.0f, 0, 255, 0.0f},
    {REG_HIGHEST_PILE, 100.0f / 140.0f, 0, 255, 0.0f},  // millimetres; above 140 the drawer counts as full
    {REG_MOTOR_RETRACT_FAULT, 1.0f, 0, 255, 0.0f},
    {REG_CYCLE_PHASE, 1.0f, 0, 31, 0.0f},
    {REG_CYCLE_SUB_STATUS, 1.0f, 0, 255, 0.0f},
    {REG_SUPPLY_VOLTAGE, 0.1f, 0, 250, 0.2f},
    {REG_AMBIENT_LIGHT, 1.0f, 0, 100, 5.0f},
    {REG_BONNET_RAW, 1.0f, 0, 100, 3.0f},
    {REG_HALL, 1.0f, 0, 100, 1.0f},
    {REG_GLOBE_CURRENT, 1.0f, 0, 1000, 10.0f},
    {REG_HOPPER_CURRENT, 1.0f, 0, 1000, 10.0f},
    {REG_DRAWER_RAW, 1.0f, 0, 100, 3.0f},
    {REG_LIVE_WEIGHT, 0.1f, -300, 600, 0.3f},
    {REG_CURTAIN_LEFT, 1.0f, 0, 8200, 15.0f},
    {REG_CURTAIN_CENTER, 1.0f, 0, 8200, 15.0f},
    {REG_CURTAIN_RIGHT, 1.0f, 0, 8200, 15.0f},
};

inline const ReadingSpec *find_reading(uint8_t reg) {
  for (const auto &spec : READINGS) {
    if (spec.reg == reg)
      return &spec;
  }
  return nullptr;
}

// For numbers that something important hangs on: one is only believed when it comes twice in a row.
class Twice {
 public:
  // Returns false when the mainboard has to be asked again.
  bool agree(uint16_t value) {
    const bool same = this->known_ && value == this->last_;
    this->known_ = true;
    this->last_ = value;
    return same;
  }

 protected:
  bool known_{false};
  uint16_t last_{0};
};

// Converts a raw register word to a reading. Returns false for impossible values.
inline bool decode_reading(const ReadingSpec &spec, uint16_t raw, float &out) {
  const int32_t value = spec.min < 0 ? static_cast<int16_t>(raw) : static_cast<int32_t>(raw);
  if (value < spec.min || value > spec.max)
    return false;
  out = static_cast<float>(value) * spec.scale;
  return true;
}

// Whether a new reading differs enough from the last one sent. Zero is always sent exactly, so a
// motor current that stops never lingers at a small value.
inline bool reading_changed(const ReadingSpec &spec, float last_sent, float value) {
  if (std::isnan(last_sent))
    return true;
  if (value == last_sent)
    return false;
  if (value == 0.0f)
    return true;
  // What is left on an empty scale is what a cat left behind, so there every step counts.
  if (spec.reg == REG_LIVE_WEIGHT && std::fabs(value) < 1.0f)
    return true;
  return std::fabs(value - last_sent) + 1e-4f >= spec.min_change;
}

// ---------------------------------------------------------------------------
// Cat visits
// ---------------------------------------------------------------------------

struct Visit {
  uint32_t duration_s;
  bool duration_known;
  float weight_lb;       // NAN when the scale gave no usable reading
  uint32_t ended_ago_s;  // how long before finalising the cat left
};

// Turns raw weight and curtain events into one visit per cat. A cat that steps out and straight
// back in is one visit; a hand through the curtain or a bump on the step is none.
class VisitTracker {
 public:
  static constexpr uint32_t SETTLE_MS = 30000;
  static constexpr uint32_t STALE_MS = 45UL * 60UL * 1000UL;
  static constexpr uint32_t STALE_EMPTY_MS = 5UL * 60UL * 1000UL;
  static constexpr uint32_t STUCK_MS = 15UL * 60UL * 1000UL;
  static constexpr uint32_t MAX_VISIT_MS = 60UL * 60UL * 1000UL;
  static constexpr uint32_t STEADY_MS = 1500;
  static constexpr uint32_t MIN_STAY_MS = 15000;
  static constexpr uint8_t PROOF = 10;  // readings in a row, one per second, that outweigh a lost message
  static constexpr float MIN_WEIGHT_LB = 1.5f;  // paws on the step
  static constexpr float MIN_CAT_LB = 3.0f;     // never seen without a cat inside, where noise ends at 2.2
  static constexpr float MAX_WEIGHT_LB = 40.0f;

  void on_weight_sensor(bool detected, uint32_t now) {
    this->assumed_weight_ = false;
    this->light_ = 0;
    const bool touched = detected || this->weight_;
    this->on_sensor_(this->weight_, this->saw_weight_, detected, now);
    if (touched)
      this->on_scale_(now);
  }
  void on_curtain(bool detected, uint32_t now) {
    this->assumed_curtain_ = false;
    this->free_ = 0;
    this->on_sensor_(this->curtain_, this->saw_curtain_, detected, now);
  }

  void on_cat_weight(float pounds, uint32_t now) {
    if (std::isnan(pounds) || pounds < MIN_WEIGHT_LB || pounds > MAX_WEIGHT_LB)
      return;
    if (!this->active_) {
      // The mainboard weighed a cat whose enter and leave events never reached us.
      this->start_(now);
      this->last_clear_ = now;
      this->duration_known_ = false;
    }
    // A cat stepping in or out reads light, so the heaviest reading is the real weight.
    if (std::isnan(this->pounds_) || pounds > this->pounds_)
      this->pounds_ = pounds;
  }

  // The scale itself, read every second during a visit. Two heavy readings in a row are a cat, whichever
  // announcement got lost. The mainboard also keeps the weight of a cat that came in during a cycle to
  // itself. Returns true when the weight sensor still claimed a cat and the scale proves it wrong.
  bool on_live_weight(float pounds, uint32_t now) {
    if (pounds < MIN_CAT_LB || pounds > MAX_WEIGHT_LB) {
      this->heavy_ = false;
    } else if (!this->heavy_) {
      this->heavy_ = true;
      this->heavy_since_ = now;
    } else if (this->active_ && now - this->heavy_since_ >= STEADY_MS) {
      this->saw_load_ = true;
      this->on_scale_(now);
    }
    if (!proven_(this->light_, pounds < MIN_WEIGHT_LB) || !this->weight_)
      return false;
    this->on_weight_sensor(false, now);
    return true;
  }

  // The same for the three lasers across the entrance.
  bool on_entrance(bool free, uint32_t now) {
    if (!proven_(this->free_, free) || !this->curtain_)
      return false;
    this->on_curtain(false, now);
    return true;
  }

  // The robot itself starts to report a cat.
  void on_robot_report() { this->robot_agrees_ = this->robot_agrees_ || this->active_; }

  // Enough evidence that this is a cat: a weight the mainboard measured, or something heavy that came in
  // through the entrance. Fresh litter is just as heavy.
  bool confirmed() const {
    return this->active_ &&
           (!std::isnan(this->pounds_) || (this->saw_curtain_ && (this->saw_weight_ || this->saw_load_)));
  }

  // A cat that hops in and out again within seconds leaves nothing behind. The robot ignores it too, so it
  // is no visit, and nobody has to wait for a clean cycle.
  bool counts() const {
    const bool stayed = this->touched_ && this->last_on_scale_ - this->first_on_scale_ >= MIN_STAY_MS;
    return this->confirmed() && (stayed || this->robot_agrees_ || !std::isnan(this->pounds_));
  }

  // Returns true once per finished visit.
  bool tick(uint32_t now, bool scale_empty, Visit &out) {
    if (!this->active_)
      return false;
    if (this->present()) {
      // A sensor that hangs, or whose "left" event got lost, must not keep the visit open: the robot may
      // never clean then, and only a finished visit can raise the alarm. The sensor itself stays on.
      if (now - this->last_event_ < (scale_empty ? STUCK_MS : MAX_VISIT_MS))
        return false;
      this->last_clear_ = this->last_event_;
      this->duration_known_ = false;
    } else if (this->heavy_ && !scale_empty && now - this->last_event_ < MAX_VISIT_MS) {
      // Its arrival on the scale got lost, but there it is.
      this->last_clear_ = now;
      return false;
    } else if (now - this->last_clear_ < SETTLE_MS) {
      return false;
    }
    const bool real = this->counts();
    out.duration_s = (this->last_clear_ - this->first_seen_) / 1000;
    out.duration_known = this->duration_known_;
    out.weight_lb = this->pounds_;
    out.ended_ago_s = (now - this->last_clear_) / 1000;
    this->reset_();
    return real;
  }

  // True when a sensor still claims a cat that the robot itself, being Ready, no longer sees: its "left"
  // event was lost. An empty scale settles it in minutes. With weight on the scale it takes far longer
  // than any visit, because a sleeping robot says Ready with a cat inside.
  bool presence_is_stale(uint32_t now, bool robot_ready, bool scale_empty) const {
    return robot_ready && this->present() && now - this->last_event_ >= (scale_empty ? STALE_EMPTY_MS : STALE_MS);
  }

  // The cat left at some unknown moment after the last thing we heard.
  void expire_presence() {
    this->assume_clear_(this->last_event_);
    this->duration_known_ = false;
  }

  // Someone pressed Reset: the mainboard drops its detection and will announce a cat that is still there again.
  void clear_presence(uint32_t now) {
    if (this->present())
      this->assume_clear_(now);
  }

  bool scale_empty() const { return this->light_ == PROOF; }

  // A sensor was only assumed to be clear and has not said so itself since.
  bool assumed_clear() const { return this->assumed_weight_ || this->assumed_curtain_; }

  bool present() const { return this->weight_ || this->curtain_; }
  uint32_t quiet_for(uint32_t now) const { return now - this->last_event_; }
  bool active() const { return this->active_; }
  // Longer than any visit, so a sensor that hangs cannot postpone a restart for ever.
  bool in_progress(uint32_t now) const { return this->active_ && now - this->first_seen_ < MAX_VISIT_MS; }

 protected:
  static bool proven_(uint8_t &count, bool nobody) {
    count = !nobody ? 0 : count < PROOF ? count + 1 : PROOF;
    return count == PROOF;
  }

  void on_scale_(uint32_t now) {
    if (!this->touched_)
      this->first_on_scale_ = now;
    this->touched_ = true;
    this->last_on_scale_ = now;
  }

  void on_sensor_(bool &state, bool &seen, bool detected, uint32_t now) {
    const bool was_present = this->present();
    state = detected;
    if (detected) {
      if (!this->active_)
        this->start_(now);
      seen = true;
      this->last_event_ = now;
    } else if (was_present) {
      this->last_event_ = now;
      // A repeated "left" event changes nothing: only the moment the box became empty counts.
      if (!this->present())
        this->last_clear_ = now;
    }
  }

  void assume_clear_(uint32_t left) {
    this->assumed_weight_ = this->assumed_weight_ || this->weight_;
    this->assumed_curtain_ = this->assumed_curtain_ || this->curtain_;
    this->weight_ = this->curtain_ = false;
    this->last_event_ = this->last_clear_ = left;
  }

  void start_(uint32_t now) {
    this->reset_();
    this->active_ = true;
    this->saw_curtain_ = this->curtain_ || this->assumed_curtain_;  // a sensor that hangs cannot tell
    this->first_seen_ = now;
    this->last_event_ = now;
  }

  void reset_() {
    this->active_ = false;
    this->saw_weight_ = this->saw_curtain_ = this->saw_load_ = this->touched_ = this->robot_agrees_ = false;
    this->duration_known_ = true;
    this->pounds_ = NAN;
  }

  bool weight_{false}, curtain_{false}, assumed_weight_{false}, assumed_curtain_{false};
  bool active_{false}, saw_weight_{false}, saw_curtain_{false}, saw_load_{false}, touched_{false}, robot_agrees_{false};
  bool duration_known_{true}, heavy_{false};
  uint8_t light_{0}, free_{0};
  uint32_t first_seen_{0}, last_clear_{0}, last_event_{0}, heavy_since_{0}, first_on_scale_{0}, last_on_scale_{0};
  float pounds_{NAN};
};

struct VisitRecord {
  int64_t left;         // when the cat left: a date, or seconds since the module started (negative: before that)
  uint32_t duration_s;  // 0 when unknown
  float weight_lb;
  bool dated;
} __attribute__((packed));

// Finished visits wait here until Home Assistant is there to hear about them, so an outage, or a
// restart during one, never loses a visit.
struct VisitQueue {
  static constexpr uint8_t CAPACITY = 32;
  uint8_t count;
  VisitRecord records[CAPACITY];  // oldest first

  // When full, the oldest goes: a long outage keeps the latest visits.
  void push(const VisitRecord &record) {
    if (this->count >= CAPACITY)
      this->pop();
    this->records[this->count++] = record;
  }

  void pop() {
    if (this->count == 0)
      return;
    for (uint8_t i = 1; i < this->count; i++)
      this->records[i - 1] = this->records[i];
    this->records[--this->count] = {};
  }

  // The module is about to restart: count undated visits back from that moment.
  void on_shutdown(uint32_t uptime_s) {
    for (auto &record : this->records) {
      if (!record.dated)
        record.left -= uptime_s;
    }
  }

  // The module started. After a crash nobody counted back, so the last undated visit is taken to
  // have ended just before; the time between visits stays right either way.
  void on_start() {
    if (this->count > CAPACITY)
      *this = {};
    int64_t latest = 0;
    for (uint8_t i = 0; i < this->count; i++) {
      if (!this->records[i].dated && this->records[i].left > latest)
        latest = this->records[i].left;
    }
    for (uint8_t i = 0; i < this->count; i++) {
      if (!this->records[i].dated)
        this->records[i].left -= latest;
    }
  }

  // The time is known: turn seconds since the start into dates. Returns true when there were any; they
  // must be saved before anyone hears them, or a crash would give the same visit another time.
  bool date(uint32_t epoch, uint32_t uptime_s) {
    bool changed = false;
    for (uint8_t i = 0; i < this->count; i++) {
      if (!this->records[i].dated) {
        this->records[i].left += static_cast<int64_t>(epoch) - uptime_s;
        this->records[i].dated = changed = true;
      }
    }
    return changed;
  }
} __attribute__((packed));

// ---------------------------------------------------------------------------
// Clean cycles
// ---------------------------------------------------------------------------

enum class CycleResult : uint8_t { COMPLETED, COMPLETED_AFTER_PAUSE, STOPPED };

struct Cycle {
  CycleResult result;
  bool timed;  // false when we joined a cycle already in progress
  uint32_t duration_s;
  float peak_current_ma;
  uint32_t emptied_at;  // millis() when the globe dropped its waste into the drawer, unless stopped
  bool emptied_seen;    // false when we only saw the globe on its way back
};

// The last cycle as Home Assistant shows it. Kept in flash, so an update does not turn it into "unknown".
struct CycleRecord {
  uint32_t ended;  // a date
  uint32_t duration_s;
  float peak_current_ma;
  CycleResult result;
  bool timed;
} __attribute__((packed));

inline bool is_cleaning(uint16_t status) { return status == ROBOT_CLEAN_CYCLE || status == ROBOT_POWER_UP_CYCLE; }

// Follows one clean cycle from start to finish so wear, jams and interruptions become visible.
//
// The status alone proves nothing: the mainboard repeats our own start command back even when it
// refuses it. What counts is the globe's own progress: 2 turning over, 3 waste dropped, 4 turning
// back, 5 settling, 1 home.
class CycleTracker {
 public:
  static constexpr uint32_t MAX_STANDSTILL_MS = 10UL * 60UL * 1000UL;
  static constexpr uint32_t SURE_MS = 3000;
  static constexpr uint32_t MIN_CLEAN_S = 60;  // only for mainboards that report no progress

  void on_status(uint16_t status, uint32_t now) {
    if (is_cleaning(status)) {
      if (!this->running_) {
        this->running_ = true;
        this->timed_ = this->status_known_;
        this->started_ = this->progress_ = now;
        this->peak_ = 0.0f;
        this->paused_ = this->counted_ = false;
        // The start may be announced late: what the globe did meanwhile still counts.
        if (this->phase_ < 2 || this->phase_ > 5)
          this->moved_ = this->emptied_ = false;
      }
    } else if (this->running_) {
      this->running_ = false;
      const uint32_t seconds = (now - this->started_) / 1000;
      if (!this->reports_phase_ && this->counted_ && seconds >= MIN_CLEAN_S) {
        this->emptied_ = true;
        this->emptied_seen_ = this->timed_;
        this->emptied_at_ = this->started_ + (now - this->started_) / 2;
      }
      this->finished_ = this->moved_ || this->counted_ || this->emptied_;
      this->last_.timed = this->timed_;
      this->last_.duration_s = seconds;
      this->last_.peak_current_ma = this->peak_;
      this->last_.emptied_at = this->emptied_at_;
      this->last_.emptied_seen = this->emptied_seen_;
      const bool home = status == ROBOT_READY || status == ROBOT_CAT_DETECTED || status == ROBOT_CAT_ON_SCALE;
      this->last_.result = !home || !this->emptied_ ? CycleResult::STOPPED
                           : this->paused_          ? CycleResult::COMPLETED_AFTER_PAUSE
                                                    : CycleResult::COMPLETED;
    }
    this->status_known_ = true;
  }

  void on_phase(uint8_t phase, uint32_t now) {
    this->reports_phase_ = true;
    // From the way back to turning over: the owner had it start over, or one answer was garbled. That would
    // make an old emptying look new, so the next reading, a second later, has to agree.
    const bool over_again = phase == 2 && this->phase_ >= 3 && this->phase_ <= 5;
    const bool sure = this->doubt_;
    this->doubt_ = over_again;
    if (phase == this->phase_ || (over_again && !sure))
      return;
    const uint8_t before = this->phase_;
    this->phase_ = phase;
    if (phase < 2 || phase > 5)
      return;
    this->moved_ = true;
    if (phase != this->reached_) {
      this->reached_ = phase;
      this->progress_ = now;
    }
    if (phase == 2) {
      // Also when resumed with the Cycle button: the globe starts over, and its last emptying counts.
      this->emptied_ = false;
    } else if (!this->emptied_) {
      this->emptied_ = this->news_ = true;
      this->emptied_seen_ = before == 1 || before == 2;  // not when we joined, or were told nonsense before
      this->emptied_at_ = now;
    }
  }

  // The robot's cycle counter goes up when a cycle starts.
  void on_counted() { this->counted_ = this->counted_ || this->running_; }

  void on_motor_current(float milliamps) {
    if (this->running_ && milliamps > this->peak_)
      this->peak_ = milliamps;
  }

  void on_pause() { this->paused_ = this->paused_ || this->running_; }
  // A cat comes or goes, so a pause is no wonder.
  void on_cat(uint32_t now) { this->progress_ = now; }

  // Returns true once per finished cycle.
  bool take_finished(Cycle &out) {
    if (!this->finished_)
      return false;
    this->finished_ = false;
    out = this->last_;
    return true;
  }

  // Returns true once, when the globe has dropped its waste and is on its way back. Not in the first
  // seconds, so that one garbled answer cannot pretend it.
  bool take_emptied(uint32_t now, uint32_t &at) {
    if (!this->news_ || !this->emptied_ || !this->emptied_seen_ || this->phase_ < 3 || this->phase_ > 5 ||
        now - this->emptied_at_ < SURE_MS)
      return false;
    this->news_ = false;
    at = this->emptied_at_;
    return true;
  }

  bool running() const { return this->running_; }
  // The globe moves on, or waits for a cat that shows signs of life. Otherwise it hangs.
  bool in_progress(uint32_t now) const { return this->running_ && now - this->progress_ < MAX_STANDSTILL_MS; }

 protected:
  bool status_known_{false}, reports_phase_{false};
  bool running_{false}, timed_{false}, paused_{false}, counted_{false}, moved_{false}, emptied_{false}, emptied_seen_{false},
      news_{false}, finished_{false}, doubt_{false};
  uint8_t phase_{0}, reached_{0};
  uint32_t started_{0}, progress_{0}, emptied_at_{0};
  float peak_{0.0f};
  Cycle last_{};
};

enum class CleaningState : uint8_t { CLEAN, DUE, OVERDUE };

struct CleaningMemory {
  static constexpr uint16_t UNKNOWN = 0xFFFF;
  CleaningState state;
  uint16_t cycles_before;  // the robot's cycle counter when the cat had been, or after a cycle that failed
  uint16_t waited_s;       // how long the latest visit had been waiting when this was saved
  uint16_t open_s;         // and the first one since the box was clean
  bool hands_off;          // a person stepped in
  uint8_t attempts;        // cycles we started for it ourselves
  bool in_use;             // a visit that counts was still going on
} __attribute__((packed));

// Raises an alarm when a cat has used the box and the robot has not cleaned it in time. This is the
// one failure an owner must hear about, whatever its cause, so it survives a restart and only a
// cycle that really emptied the globe clears it. Each method that returns bool says whether the
// memory changed.
class OverdueWatch {
 public:
  static constexpr uint32_t GRACE_MS = 10UL * 60UL * 1000UL;
  static constexpr uint32_t MAX_CLEANING_MS = 15UL * 60UL * 1000UL;  // a cycle, with cats pausing it
  // Up to this long after the first visit: cats taking turns must not hide a robot that never cleans.
  static constexpr uint32_t MAX_EXTENSION_MS = 45UL * 60UL * 1000UL;

  void restore(const CleaningMemory &memory, uint32_t now) {
    this->memory_ = memory;
    this->since_ = this->last_left_ = now - memory.waited_s * 1000UL;
    this->first_ = now - memory.open_s * 1000UL;
    // Nobody saw that cat leave, but the box was used. What a person decided about it still holds.
    if (memory.in_use) {
      this->on_visit(now, now);
      this->memory_.hands_off = memory.hands_off;
    }
    this->memory_.in_use = false;
  }
  // The memory as it should be saved, so that not even a module that keeps restarting starts the wait over.
  const CleaningMemory &freeze(uint32_t now) {
    const auto seconds = [this, now](uint32_t since) -> uint16_t {
      const uint32_t passed = this->memory_.state == CleaningState::DUE ? (now - since) / 1000 : 0;
      return passed > 0xFFFF ? 0xFFFF : passed;
    };
    this->memory_.waited_s = seconds(this->since_);
    this->memory_.open_s = seconds(this->first_);
    return this->memory_;
  }
  const CleaningMemory &memory() const { return this->memory_; }

  void set_delay(uint32_t delay_ms) { this->allowed_ = delay_ms + GRACE_MS; }
  uint32_t allowed() const { return this->allowed_; }

  // The robot starts its countdown over with everything that moves in the entrance, so this wait does too.
  void on_activity(uint32_t now) {
    if (this->memory_.state == CleaningState::DUE && now - this->first_ < MAX_EXTENSION_MS)
      this->since_ = now;
  }

  // Returns true when this is new, and has to be saved: a restart must not forget that the box was used.
  bool set_in_use(bool in_use) {
    if (this->memory_.in_use == in_use)
      return false;
    this->memory_.in_use = in_use;
    return in_use;
  }

  // Only a cycle after the latest visit counts, so counting starts over.
  void on_visit(uint32_t left, uint32_t now) {
    this->last_left_ = left;
    if (this->memory_.state == CleaningState::CLEAN) {
      this->start_(now);
      return;
    }
    this->memory_.cycles_before = CleaningMemory::UNKNOWN;
    this->memory_.hands_off = false;
    this->memory_.attempts = 0;
    this->on_activity(now);
  }

  // From now on only the robot itself, or a person, cleans up after this visit. If nobody does, the alarm
  // tells.
  bool hands_off() {
    if ((!this->outstanding() && !this->memory_.in_use) || this->memory_.hands_off)
      return false;
    this->memory_.hands_off = true;
    return true;
  }
  void on_attempt() { this->memory_.attempts++; }

  // The usual wait is over, for the last cat as well as since the robot woke up or was allowed to clean.
  // A second attempt is for a start command that got lost.
  bool may_clean(uint32_t now, uint32_t delay_ms) const {
    return this->memory_.state == CleaningState::DUE && !this->memory_.hands_off && this->memory_.attempts < 2 &&
           now - this->last_left_ >= delay_ms && now - this->since_ >= delay_ms;
  }

  // The globe has dropped its waste. That cleans up after every cat that had left by then, whatever
  // becomes of the rest of the cycle.
  bool on_emptied(uint32_t emptied_at, uint32_t now) {
    return now - this->last_left_ >= now - emptied_at && this->clear();
  }

  // A cycle finished. A cat that came in after the globe had emptied still waits for a clean box, and what
  // a person decided about that visit still holds.
  bool on_cleaned(uint32_t emptied_at, uint32_t now) {
    if (this->memory_.state == CleaningState::CLEAN)
      return false;
    if (!this->on_emptied(emptied_at, now)) {
      this->memory_.state = CleaningState::DUE;
      this->memory_.cycles_before = CleaningMemory::UNKNOWN;
      this->first_ = this->since_ = this->last_left_;
    }
    return true;
  }

  // Automatic cleaning is switched off: nobody expects a clean box now, but the visit is not forgotten.
  // Switched on again, the wait starts over.
  bool hold(uint32_t now) {
    this->first_ = this->since_ = now;
    this->memory_.hands_off = false;
    if (this->memory_.state != CleaningState::OVERDUE)
      return false;
    this->memory_.state = CleaningState::DUE;
    return true;
  }

  bool clear() {
    if (this->memory_.state == CleaningState::CLEAN)
      return false;
    this->memory_ = {CleaningState::CLEAN, 0, 0, 0, false, 0, false};
    return true;
  }

  // The robot itself is stuck and needs a look, also when we know of no visit.
  bool raise(uint32_t now) {
    if (this->memory_.state == CleaningState::OVERDUE)
      return false;
    this->start_(now);
    this->memory_.state = CleaningState::OVERDUE;
    return true;
  }

  // A cycle starts, or was cut short. The robot counts it at the start, so its counter must not make a
  // cycle that a power cut or a jam ended pass for a clean one: seeing it empty the globe does that.
  bool recount() {
    if (!this->outstanding() || this->wants_counter())
      return false;
    this->memory_.cycles_before = CleaningMemory::UNKNOWN;
    return true;
  }

  // The robot answered with its counter, or announced it. The first value after a visit or a failed
  // cycle is where counting starts; so is one that is lower, because then it was reset.
  bool on_counter(uint16_t cycle_count) {
    if (this->memory_.state == CleaningState::CLEAN || cycle_count >= this->memory_.cycles_before)
      return false;
    this->memory_.cycles_before = cycle_count;
    return true;
  }

  // The robot rests and its counter is higher: a cycle ran that we never saw, for example while the
  // module was restarting.
  bool on_rest(uint16_t cycle_count) {
    return this->memory_.cycles_before != CleaningMemory::UNKNOWN && cycle_count > this->memory_.cycles_before &&
           this->clear();
  }

  // Asleep, the clock does not run. While the globe turns the alarm waits a little longer.
  bool tick(uint32_t now, bool asleep, bool cleaning) {
    if (this->memory_.state != CleaningState::DUE)
      return false;
    if (asleep) {
      this->first_ = this->since_ = now;
      return false;
    }
    if (now - this->since_ < this->allowed_ + (cleaning ? MAX_CLEANING_MS : 0))
      return false;
    this->memory_.state = CleaningState::OVERDUE;
    return true;
  }

  bool outstanding() const { return this->memory_.state != CleaningState::CLEAN; }
  // Ask the robot for its cycle counter until this is false.
  bool wants_counter() const { return this->outstanding() && this->memory_.cycles_before == CleaningMemory::UNKNOWN; }
  bool overdue() const { return this->memory_.state == CleaningState::OVERDUE; }

 protected:
  void start_(uint32_t since) {
    this->memory_ = {CleaningState::DUE, CleaningMemory::UNKNOWN, 0, 0, false, 0, false};
    this->first_ = this->since_ = since;
  }

  CleaningMemory memory_{CleaningState::CLEAN, 0, 0, 0, false, 0, false};
  uint32_t first_{0}, since_{0}, last_left_{0}, allowed_{7UL * 60UL * 1000UL + GRACE_MS};
};

// ---------------------------------------------------------------------------
// LitterHopper
// ---------------------------------------------------------------------------

struct HopperMemory {
  int8_t gains[4];  // litter bed rise in mm after the last dispenses, newest first
  uint8_t count;
  uint8_t gauge;           // latest fill reading, 0 when none was ever sent
  uint8_t previous_gauge;  // the one before it
  uint8_t silent_runs;     // dispenses in a row without a fill reading
  bool empty;
} __attribute__((packed));

// Decides whether the LitterHopper has run dry.
//
// During a dispense the mainboard sends its own fill reading, a measure of how hard the auger works:
// about 85 to 97 with litter in it, 72 or less turning in an empty hopper. When that reading is in
// between, or a mainboard never sends one, the litter bed decides: it should rise after a dispense.
// A single bed measurement wobbles by 1 to 2 mm, so the last four dispenses are judged together.
class HopperMonitor {
 public:
  // A dispense takes 20 seconds. A much longer one means its "stopped" message was lost.
  static constexpr uint32_t MIN_RUN_MS = 5000, MAX_RUN_MS = 60000;
  static constexpr uint32_t LEVEL_WAIT_MS = 5UL * 60UL * 1000UL;
  static constexpr uint16_t MIN_DISTANCE_MM = 300, MAX_DISTANCE_MM = 700;
  static constexpr uint16_t MIN_GAUGE = 30, MAX_GAUGE = 150;
  static constexpr float GAUGE_EMPTY = 72.0f, GAUGE_STOCKED = 80.0f, GAUGE_FULL = 92.0f;

  void restore(const HopperMemory &memory) {
    if (memory.count <= 4)
      this->memory_ = memory;
  }
  const HopperMemory &memory() const { return this->memory_; }

  // Returns true when the reading was usable and the memory should be saved.
  bool on_gauge(uint16_t value) {
    if (value < MIN_GAUGE || value > MAX_GAUGE)
      return false;
    this->memory_.previous_gauge = this->memory_.gauge;
    this->memory_.gauge = static_cast<uint8_t>(value);
    this->memory_.silent_runs = 0;
    this->gauge_seen_ = true;
    this->judge_();
    return true;
  }

  // Two readings averaged, because fresh litter lies unevenly on the auger. NAN when unknown.
  float gauge() const {
    if (this->memory_.gauge == 0)
      return NAN;
    if (this->memory_.previous_gauge == 0)
      return this->memory_.gauge;
    return (this->memory_.gauge + this->memory_.previous_gauge) / 2.0f;
  }

  // Rough fill in percent for display.
  float level() const {
    const float gauge = this->gauge();
    if (std::isnan(gauge))
      return NAN;
    const float percent = (gauge - GAUGE_EMPTY) / (GAUGE_FULL - GAUGE_EMPTY) * 100.0f;
    return std::round(percent < 0.0f ? 0.0f : percent > 100.0f ? 100.0f : percent);
  }

  void on_run_start(uint32_t now) {
    this->run_started_ = now;
    this->running_ = true;
    this->waiting_ = false;
    this->gauge_seen_ = false;
    this->before_mm_ = this->distance_mm_;
  }

  void on_run_end(uint32_t now) {
    if (!this->running_)
      return;
    this->running_ = false;
    const uint32_t ran = now - this->run_started_;
    this->waiting_ = this->before_mm_ != 0 && ran >= MIN_RUN_MS && ran <= MAX_RUN_MS;
    this->wait_since_ = now;
  }

  // The mainboard measures the bed at the end of a cycle. Returns true when the verdict or its
  // evidence changed and should be saved.
  bool on_litter_distance(uint16_t mm, uint32_t now) {
    if (mm < MIN_DISTANCE_MM || mm > MAX_DISTANCE_MM)
      return false;
    this->distance_mm_ = mm;
    if (!this->waiting_ || this->running_)
      return false;
    this->waiting_ = false;
    if (now - this->wait_since_ > LEVEL_WAIT_MS)
      return false;
    // An old fill reading must not outvote what the litter bed shows now.
    if (!this->gauge_seen_ && this->memory_.gauge != 0 && ++this->memory_.silent_runs >= 2)
      this->memory_.gauge = this->memory_.previous_gauge = this->memory_.silent_runs = 0;
    int gain = static_cast<int>(this->before_mm_) - static_cast<int>(mm);
    gain = gain > 8 ? 8 : gain < -8 ? -8 : gain;
    this->add_gain_(static_cast<int8_t>(gain));
    return true;
  }

  // Hopper lifted off, switched off or refilled by hand: start judging from scratch.
  bool forget() {
    const bool had = this->memory_.count != 0 || this->memory_.gauge != 0 || this->memory_.empty;
    this->memory_ = {};
    this->running_ = this->waiting_ = false;
    return had;
  }

  bool empty() const { return this->memory_.empty; }
  bool running() const { return this->running_; }
  bool run_is_stale(uint32_t now) const { return this->running_ && now - this->run_started_ > MAX_RUN_MS; }
  bool waiting(uint32_t now) const { return this->waiting_ && now - this->wait_since_ <= LEVEL_WAIT_MS; }

 protected:
  void add_gain_(int8_t gain) {
    for (size_t i = 3; i > 0; i--)
      this->memory_.gains[i] = this->memory_.gains[i - 1];
    this->memory_.gains[0] = gain;
    if (this->memory_.count < 4)
      this->memory_.count++;
    this->judge_();
  }

  void judge_() {
    const float gauge = this->gauge();
    if (gauge <= GAUGE_EMPTY) {
      this->memory_.empty = true;
      return;
    }
    if (gauge >= GAUGE_STOCKED) {
      this->memory_.empty = false;
      return;
    }
    if (this->memory_.count == 0)
      return;
    int sum = 0;
    for (size_t i = 0; i < this->memory_.count; i++)
      sum += this->memory_.gains[i];
    if (this->memory_.empty) {
      if (sum >= 4 || this->memory_.gains[0] >= 5)
        this->memory_.empty = false;
    } else if (this->memory_.count == 4 && sum <= 1) {
      this->memory_.empty = true;
    }
  }

  HopperMemory memory_{};
  bool running_{false}, waiting_{false}, gauge_seen_{false};
  uint32_t run_started_{0}, wait_since_{0};
  uint16_t distance_mm_{0}, before_mm_{0};
};

// ---------------------------------------------------------------------------
// Globe position
// ---------------------------------------------------------------------------

// Where the globe is, in degrees seen from the front: 0 at rest, below zero counterclockwise (cleaning), above
// zero clockwise (emptying). The mainboard does not tell. But every one of its steps turns one way, it says
// when the motor runs, the speed is constant, and one magnet passes the sensor at home and one where the
// waste drops. With that, recorded cycles end within two degrees of where they began.
//
// The one exception is over-torque. When the motor has to pull too hard, the mainboard turns the globe back
// for a good four seconds, stops, and only then says so. The current gives it away at once: it falls from
// near the limit of 500 mA to almost nothing, because now the litter helps.
class GlobeTracker {
 public:
  static constexpr float SPEED = 3.54f;           // degrees a second
  static constexpr float HOME_MAGNET = -6.0f;     // coming back from the waste position; it rests just past it
  static constexpr float WASTE_MAGNET = -180.0f;  // or 180, when it came the other way
  static constexpr float LATE = 6.0f;  // a magnet is read once a second, so this much says nothing
  static constexpr uint16_t OVER_TORQUE = 11;
  static constexpr float LOST = 32.0f;  // by turning back instead of on, as in two recordings
  static constexpr float STRUGGLES_MA = 400.0f, HELPED_MA = 150.0f;
  static constexpr uint32_t TURNS_BACK_MS = 6000;  // at most; when no over-torque follows, it was something else

  // -1 counterclockwise, 1 clockwise, 0 for steps in which nothing turns.
  static int direction(uint8_t phase) {
    constexpr uint32_t COUNTERCLOCKWISE = 1 << 2 | 1 << 5 | 1 << 7 | 1 << 8 | 1 << 9 | 1 << 12 | 1 << 14 | 1 << 16 | 1 << 18;
    constexpr uint32_t CLOCKWISE = 1 << 3 | 1 << 4 | 1 << 6 | 1 << 10 | 1 << 15 | 1 << 17 | 1 << 19 | 1 << 20 | 1 << 21;
    if (phase > 31)
      return 0;
    return (CLOCKWISE >> phase & 1) - (COUNTERCLOCKWISE >> phase & 1);
  }

  void on_phase(uint8_t phase, uint32_t now) {
    this->advance_(now);
    this->phase_ = phase;
    this->rest_();
  }
  void on_sub_status(uint16_t sub_status, uint32_t now) {
    this->advance_(now);
    if (sub_status == this->sub_status_)
      return;
    // An older answer can cross with the message, which then seems to come twice. It counts once.
    const bool again = this->over_torque_ && now - this->over_torque_at_ < TURNS_BACK_MS;
    if (this->turning() && sub_status == OVER_TORQUE && !again) {
      this->position_ -= direction(this->phase_) * LOST;
      this->over_torque_ = true;
      this->over_torque_at_ = now;
    } else if (this->turning()) {
      this->position_ = this->position(now);  // a cat stopped it on the way back, so it stays there
    }
    this->turning_back_ = false;
    this->sub_status_ = sub_status;
    this->rest_();
  }
  void on_motor_current(float milliamps, uint32_t now) {
    if (this->turning() && this->current_ >= STRUGGLES_MA && milliamps < HELPED_MA) {
      this->turning_back_ = true;
      this->turned_back_at_ = this->current_at_;
    }
    this->current_ = milliamps;
    this->current_at_ = now;
  }
  // Returns true to be read again at once: a single reading may be somebody else's answer, so two must agree
  // before the position gives way. A magnet stays in sight for about a second.
  bool on_magnet(float percent, uint32_t now) {
    this->advance_(now);
    if (this->turning_back_)
      return false;
    // It reads 48 to 50 between the magnets, 21 to 33 at home, and 60 to 78 where the waste drops.
    float magnet = NAN;
    if (this->turning() && percent >= 58.0f && percent <= 85.0f) {
      magnet = this->position_ > 0 ? -WASTE_MAGNET : WASTE_MAGNET;
    } else if (this->turning() && percent >= 15.0f && percent <= 40.0f) {
      magnet = HOME_MAGNET;
    }
    const bool confirmed = magnet == this->magnet_;
    this->magnet_ = magnet;
    if (std::isnan(magnet) || std::fabs(this->position_ - magnet) <= LATE)
      return false;
    if (confirmed)
      this->position_ = magnet;
    return !confirmed;
  }

  bool turning() const { return this->sub_status_ == 3 && direction(this->phase_) != 0; }
  // Unknown after a restart in the middle of a cycle, until a magnet passes.
  float position(uint32_t now) {
    this->advance_(now);
    const uint32_t back = now - this->turned_back_at_;
    this->turning_back_ = this->turning_back_ && back <= TURNS_BACK_MS;
    return this->turning_back_ ? this->position_ - direction(this->phase_) * SPEED * 2 * back / 1000.0f : this->position_;
  }

 protected:
  void advance_(uint32_t now) {
    if (this->turning())
      this->position_ += direction(this->phase_) * SPEED * (now - this->at_) / 1000.0f;
    this->at_ = now;
  }
  void rest_() {
    if (this->phase_ == 1 && this->sub_status_ == 1)
      this->position_ = 0.0f;
  }

  float position_{NAN};
  float magnet_{NAN};  // the last reading's, if it was at one
  float current_{0.0f};
  uint32_t at_{0}, current_at_{0}, turned_back_at_{0}, over_torque_at_{0};
  bool turning_back_{false}, over_torque_{false};
  uint16_t sub_status_{0};
  uint8_t phase_{0};
};

// ---------------------------------------------------------------------------
// Where the scale stands at zero
// ---------------------------------------------------------------------------

// The live weight comes cut down to tenths of a pound, more than most cats leave behind. But each time the
// mainboard zeroes its scale it keeps the converter's count of that moment, and tells it when asked. Two such
// zero points differ by what was added or taken away in between, in steps of about 9 g. The mainboard zeroes
// the scale by itself: every few minutes while it is Ready, when a clean begins and when it ends. We only read.
class ScaleZero {
 public:
  enum class Ask : uint8_t { NOTHING, READY, RANGE, POINT };
  // What REG_SCALE_CALIBRATION answers to these indexes.
  static constexpr uint16_t RANGE_INDEX = 1;   // what the whole range of the converter weighs, in whole pounds
  static constexpr uint16_t POINT_INDEX = 3;   // the converter's count when the scale was last zeroed
  // Index 4 would be pounds per count, but the mainboard forgets that one when it restarts.
  static constexpr uint16_t MAX_COUNT = 4095;  // twelve bits
  static constexpr uint16_t MIN_RANGE = 20, MAX_RANGE = 120;  // it refuses a calibration beyond that

  static constexpr uint32_t SETTLE_MS = 1500;  // the scale has to lie still for a second first
  static constexpr uint32_t REPEAT_MS = 1000;
  static constexpr uint32_t RECHECK_MS = 60000;  // in case the message that it zeroed got lost
  static constexpr uint32_t PATIENCE_MS = 10UL * 60UL * 1000UL;
  static constexpr uint8_t GIVE_UP = 30;  // then it is silent, or does not know the question: ask it seldom

  // The mainboard says that it begins to zero the scale.
  void on_zeroing(uint32_t now) {
    this->zeroing_ = true;
    this->done_ = false;
    this->since_ = now;
    this->misses_ = 0;
  }

  // What to ask the mainboard now. An answer does not say which index it belongs to, so only one question is
  // open at a time.
  Ask next(uint32_t now) {
    if (this->zeroing_ && now - this->since_ >= PATIENCE_MS)
      this->zeroing_ = false;
    const bool busy = this->range_ == 0 || this->point_ == 0 || this->zeroing_ || this->doubt_;
    const uint32_t wait = busy && this->misses_ < GIVE_UP ? REPEAT_MS : RECHECK_MS;
    if (this->asked_ != Ask::NOTHING && now - this->asked_at_ < wait)
      return Ask::NOTHING;
    const bool settling = this->zeroing_ && !this->done_;
    if (this->range_ != 0 && settling && now - this->since_ < SETTLE_MS)
      return Ask::NOTHING;
    this->asked_ = this->range_ == 0 ? Ask::RANGE : settling ? Ask::READY : Ask::POINT;
    this->asked_at_ = now;
    if (this->asked_ != Ask::READY && this->misses_ < GIVE_UP)
      this->misses_++;
    return this->asked_;
  }

  void on_ready(bool ready, uint32_t now) {
    if (this->zeroing_ && ready && now - this->since_ >= SETTLE_MS)
      this->done_ = true;
  }

  // An answer from REG_SCALE_CALIBRATION. Returns true when the scale was zeroed since the last time, also when
  // it stands where it stood before. Everything has to come twice, because answers get mixed up.
  bool on_answer(uint16_t value) {
    if (this->asked_ == Ask::RANGE) {
      if (value < MIN_RANGE || value > MAX_RANGE)
        return false;
      this->misses_ = 0;
      if (this->sure_range_.agree(value))
        this->range_ = value;
      return false;
    }
    if (this->asked_ != Ask::POINT || value == 0 || value > MAX_COUNT)
      return false;
    this->misses_ = 0;
    this->doubt_ = !this->sure_point_.agree(value);
    if (this->doubt_)
      return false;
    const bool news = this->done_ || value != this->point_;
    if (this->done_)
      this->zeroing_ = this->done_ = false;
    this->point_ = value;
    return news;
  }

  // Only differences between two of these mean something.
  float grams() const { return static_cast<float>(this->point_) * this->range_ * (453.59237f / MAX_COUNT); }

 protected:
  bool zeroing_{false}, done_{false}, doubt_{false};
  Ask asked_{Ask::NOTHING};
  uint8_t misses_{0};
  uint32_t since_{0}, asked_at_{0};
  uint16_t point_{0}, range_{0};
  Twice sure_point_, sure_range_;
};

// ---------------------------------------------------------------------------
// Waste drawer
// ---------------------------------------------------------------------------

struct PilesMemory {
  uint8_t percent[3];
} __attribute__((packed));

// How high the waste lies at the three spots that the middle laser looks at through the open globe, in percent
// of the height at which the drawer counts as full. The mainboard sends them once, right after it has measured
// the drawer, and nobody can ask for them again, so they are kept in flash.
class WastePiles {
 public:
  static constexpr uint8_t SPOTS = 3, HIGHEST = 182;  // 255 mm

  void restore(const PilesMemory &memory) { this->memory_ = memory; }
  const PilesMemory &memory() const { return this->memory_; }

  // The high byte says which spot it is, counted from one. Returns true when all three have come.
  bool on_pile(uint16_t value) {
    const uint8_t spot = value >> 8, height = value & 0xFF;
    if (spot < 1 || spot > SPOTS || height > HIGHEST)
      return false;
    // One that got lost must not leave the height of an earlier measurement among the new ones.
    this->next_ = spot == 1 ? 1 : spot == this->next_ ? this->next_ : 0;
    if (this->next_ == 0)
      return false;
    this->coming_.percent[spot - 1] = height;
    if (this->next_++ < SPOTS)
      return false;
    this->next_ = 0;
    this->memory_ = this->coming_;
    return true;
  }

 protected:
  PilesMemory memory_{}, coming_{};
  uint8_t next_{0};
};

struct DrawerMemory {
  uint32_t base_epoch;  // when counting started, normally the last time the drawer was emptied
  uint16_t base_cycles;
  uint16_t last_cycles;
} __attribute__((packed));

// Knows whether the robot still cleans, and estimates how many cycles, and days, are left before it reports
// a full drawer. It does that when the highest of three piles passes 140 mm. The level is their average.
class WasteDrawer {
 public:
  static constexpr float FULL_PCT = 82.0f;  // seen at 74 and at 90, because one lump can end it any time
  // The robot cleans twice more after the cycle that found the drawer full. From then on it ignores every
  // cat and says Ready, until someone presses Reset.
  static constexpr uint16_t STOPS_AT = 3;
  static constexpr uint32_t EMPTYING_MS = 5UL * 60UL * 1000UL;
  static constexpr uint16_t MIN_CYCLES = 5;
  static constexpr uint32_t MIN_RATE_SECONDS = 24UL * 3600UL;

  void restore(const DrawerMemory &memory) { this->memory_ = memory; }
  const DrawerMemory &memory() const { return this->memory_; }

  // Returns true when the memory changed and should be saved.
  bool on_cycles(uint16_t cycles, uint32_t epoch) {
    this->cycles_ = cycles;
    // Pressing Reset zeroes the count until the next cycle measures the drawer. If it was not really
    // emptied the old count then comes back, so only a count that restarts from the bottom is real.
    const bool restarted = cycles >= 1 && cycles < this->memory_.last_cycles;
    if (epoch == 0 || cycles == 0)
      return false;
    if (this->memory_.base_epoch != 0 && !restarted) {
      if (cycles == this->memory_.last_cycles)
        return false;
      this->memory_.last_cycles = cycles;
      return true;
    }
    this->memory_ = {epoch, restarted ? static_cast<uint16_t>(0) : cycles, cycles};
    return true;
  }

  void on_level(float percent) { this->level_ = percent; }
  void on_full(bool full) { this->full_ = full; }

  // Returns true when the drawer was emptied, or somebody at least said so with Reset.
  bool on_cycles_since_full(uint16_t cycles, uint32_t now) {
    const bool emptied = this->since_full_known_ && this->since_full_ > 0 && cycles == 0;
    this->just_emptied_ = emptied || this->just_emptied(now);
    if (emptied)
      this->emptied_at_ = now;
    this->since_full_ = cycles;
    this->since_full_known_ = true;
    return emptied;
  }
  bool just_emptied(uint32_t now) const { return this->just_emptied_ && now - this->emptied_at_ < EMPTYING_MS; }
  // Until the robot has told, it may have stopped.
  bool has_room() const { return this->since_full_known_ && this->since_full_ < STOPS_AT; }

  float cycles_left() const {
    if (this->full_)
      return 0.0f;
    if (std::isnan(this->level_) || this->cycles_ < MIN_CYCLES || this->level_ < 5.0f)
      return NAN;
    const float left = this->cycles_ * (FULL_PCT - this->level_) / this->level_;
    return left < 0.0f ? 0.0f : std::round(left);
  }

  float days_left(uint32_t epoch) const {
    const float cycles = this->cycles_left();
    if (std::isnan(cycles) || cycles == 0.0f)
      return cycles;
    if (this->memory_.base_epoch == 0 || epoch < this->memory_.base_epoch + MIN_RATE_SECONDS ||
        this->cycles_ < this->memory_.base_cycles + 3)
      return NAN;
    const float days = (epoch - this->memory_.base_epoch) / 86400.0f;
    const float per_day = (this->cycles_ - this->memory_.base_cycles) / days;
    return std::round(cycles / per_day * 10.0f) / 10.0f;
  }

 protected:
  DrawerMemory memory_{};
  uint16_t cycles_{0}, since_full_{0};
  uint32_t emptied_at_{0};
  float level_{NAN};
  bool full_{false}, since_full_known_{false}, just_emptied_{false};
};

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

inline constexpr uint8_t SUB_STATUS_CAT_PAUSE = 4;  // the globe stopped because a cat came in

inline bool is_cycle_pause(uint8_t sub_status) { return sub_status == SUB_STATUS_CAT_PAUSE || sub_status >= 100; }

// The three lasers look across the entrance and see its far side: 383 mm or more in 16,000 readings with
// nobody there. Something in between is nearer, for at least one of them. No echo at all (over 8000), or no
// answer (NAN), proves nothing, so it does not count as free either.
inline constexpr float ENTRANCE_FREE_MM = 360.0f, ENTRANCE_FAR_MM = 1000.0f;

inline bool entrance_free(const float *distances_mm) {
  for (int i = 0; i < 3; i++) {
    if (!(distances_mm[i] >= ENTRANCE_FREE_MM && distances_mm[i] <= ENTRANCE_FAR_MM))
      return false;
  }
  return true;
}

// What the robot is doing, from several independent sources. One lost message must never be enough
// to make a moving robot, or one with a cat in it, look idle.
struct Surroundings {
  uint16_t robot_status;
  bool cat_present;
  bool visit_active;
  uint32_t clear_for_ms;  // since a sensor last saw a cat, or since we started listening
  bool just_confirmed;    // the mainboard answered for the values below after the command was given
  uint8_t phase, sub_status;
  float live_weight_lb;
  const float *entrance_mm;  // left, center, right
};

// Commands that turn the globe, move litter or re-zero the scale need it home, still and empty, and no cat near.
inline bool safe_to_act(const Surroundings &now) {
  return now.robot_status == ROBOT_READY && !now.cat_present && !now.visit_active && now.clear_for_ms >= 30000 &&
         now.just_confirmed && now.phase == 1 && now.sub_status == 1 && now.live_weight_lb < VisitTracker::MIN_WEIGHT_LB &&
         entrance_free(now.entrance_mm);
}

inline constexpr uint16_t MAX_DISPENSE_S = 20;

inline uint16_t dispense_word(float seconds) {
  uint16_t s = std::isnan(seconds) || seconds < 1.0f ? 1 : static_cast<uint16_t>(std::lround(seconds));
  if (s > MAX_DISPENSE_S)
    s = MAX_DISPENSE_S;
  return static_cast<uint16_t>(0x0100 | s);
}

// Two percentages share one register: bright room in the high byte, dark room in the low byte.
inline uint16_t pack_bytes(uint8_t high, uint8_t low) { return static_cast<uint16_t>((high << 8) | low); }

// Dim thresholds must keep a gap, or the panel would flicker between bright and dim.
inline void order_thresholds(uint8_t &brighten_above, uint8_t &dim_below, bool changed_brighten) {
  constexpr uint8_t GAP = 5;
  if (brighten_above >= dim_below + GAP)
    return;
  if (changed_brighten) {
    if (brighten_above < 1 + GAP)
      brighten_above = 1 + GAP;
    dim_below = brighten_above - GAP;
  } else {
    if (dim_below > 100 - GAP)
      dim_below = 100 - GAP;
    brighten_above = dim_below + GAP;
  }
}

// Equal sleep and wake times mean "always asleep" to the mainboard: it would never clean again.
inline bool sleep_window_valid(uint16_t sleep_minutes, uint16_t wake_minutes) {
  return sleep_minutes < 1440 && wake_minutes < 1440 && sleep_minutes != wake_minutes;
}

// One sleep window for every day of the week.
//
// The mainboard takes the start and end of each day as separate writes. Losing one of them could
// leave a day that never ends, and a robot that never cleans. So a change first switches the
// schedule off and checks that it is, then writes all fourteen times and checks them, and only then
// switches it on again. "Checks" means a separate question: the mainboard also repeats every value
// it is sent, which proves nothing about what it stored.
class SleepPlan {
 public:
  static constexpr uint16_t UNKNOWN = 0xFFFF;
  static constexpr uint8_t ALL_DAYS = 0x7F;
  static constexpr uint32_t ANSWER_MS = 2500;  // enough for fourteen writes or reads to be answered
  static constexpr uint8_t MAX_TRIES = 5;
  static constexpr uint16_t DEFAULT_SLEEP = 22 * 60, DEFAULT_WAKE = 7 * 60;

  enum class Step : uint8_t {
    NONE,
    WRITE_MASK,   // write mask_to_write()
    READ_MASK,
    WRITE_TIMES,  // write sleep() and wake() for every day
    READ_TIMES,
    DONE,
    FAILED,  // the schedule stays off, which is safe: the robot cleans at any hour
  };

  // index: start and end alternate from Sunday to Saturday. Both return false when the mainboard has to be
  // asked again. What they show is what the next change builds on, and equal times switch a day off.
  bool on_time(uint8_t index, uint16_t minutes) {
    if (!this->sure_time_[index].agree(minutes))
      return false;
    if (minutes < 1440)
      this->times_[index] = minutes;
    return true;
  }
  bool on_mask(uint16_t mask) {
    if (!this->sure_mask_.agree(mask))
      return false;
    this->mask_ = mask & ALL_DAYS;
    return true;
  }

  bool editing() const { return this->phase_ != Phase::IDLE; }
  bool known() const {
    return this->editing() || (this->mask_ != UNKNOWN && this->times_[0] != UNKNOWN && this->times_[1] != UNKNOWN);
  }

  bool on_known() const { return this->editing() || this->mask_ != UNKNOWN; }

  // What to show: the wish while it is being carried out, otherwise what the robot reports.
  bool on() const { return this->editing() ? this->want_on_ : this->mask_ != UNKNOWN && this->mask_ != 0; }
  uint16_t sleep() const { return this->editing() ? this->want_[0] : this->times_[0]; }
  uint16_t wake() const { return this->editing() ? this->want_[1] : this->times_[1]; }

  // Both return false when the wish cannot be granted. A new wish builds on one still being carried
  // out. Switching off always works, also before anything is known.
  bool set_on(bool on) {
    uint16_t sleep = this->sleep(), wake = this->wake();
    if (on && !this->known())
      return false;
    if (on && !sleep_window_valid(sleep, wake))
      sleep = DEFAULT_SLEEP, wake = DEFAULT_WAKE;
    this->start_(sleep, wake, on);
    return true;
  }
  bool set_time(bool is_wake, uint16_t minutes) {
    const uint16_t sleep = is_wake ? this->sleep() : minutes, wake = is_wake ? minutes : this->wake();
    if (!this->known() || !sleep_window_valid(sleep, wake))
      return false;
    this->start_(sleep, wake, this->on());
    return true;
  }

  uint8_t mask_to_write() const { return this->mask_to_write_; }

  // resting: also look for days that never end, set by anything else than us.
  Step tick(uint32_t now, bool resting) {
    if (this->phase_ == Phase::IDLE) {
      const uint8_t endless = resting ? this->endless_days_() : 0;
      if (endless == 0)
        return Step::NONE;
      this->want_[0] = this->times_[0], this->want_[1] = this->times_[1];
      this->mask_to_write_ = this->mask_ & ~endless;
      this->want_on_ = this->mask_to_write_ != 0;
      this->repairing_ = true;
      return this->enter_(Phase::ON_SENT, Step::WRITE_MASK, now);
    }
    if (this->phase_ != Phase::START && now - this->since_ < ANSWER_MS)
      return Step::NONE;
    switch (this->phase_) {
      case Phase::START:
        this->mask_to_write_ = 0;
        return this->enter_(Phase::OFF_SENT, Step::WRITE_MASK, now);
      case Phase::OFF_SENT:
        this->mask_ = UNKNOWN;
        return this->enter_(Phase::OFF_ASKED, Step::READ_MASK, now);
      case Phase::OFF_ASKED:
        if (this->mask_ != 0)
          return this->retry_(Phase::START);
        if (!sleep_window_valid(this->want_[0], this->want_[1]))
          return this->enter_(Phase::IDLE, Step::DONE, now);  // only switched off, the times are not ours
        return this->enter_(Phase::TIMES_SENT, Step::WRITE_TIMES, now);
      case Phase::TIMES_SENT:
        for (auto &time : this->times_)
          time = UNKNOWN;
        return this->enter_(Phase::TIMES_ASKED, Step::READ_TIMES, now);
      case Phase::TIMES_ASKED:
        for (uint8_t i = 0; i < 14; i++) {
          if (this->times_[i] != this->want_[i % 2])
            return this->retry_(Phase::START);
        }
        if (!this->want_on_)
          return this->enter_(Phase::IDLE, Step::DONE, now);
        this->mask_to_write_ = ALL_DAYS;
        return this->enter_(Phase::ON_SENT, Step::WRITE_MASK, now);
      case Phase::ON_SENT:
        this->mask_ = UNKNOWN;
        return this->enter_(Phase::ON_ASKED, Step::READ_MASK, now);
      case Phase::ON_ASKED:
        // A repair that failed is simply due again; it must not touch the days that were fine.
        if (this->mask_ == this->mask_to_write_ || this->repairing_)
          return this->enter_(Phase::IDLE, Step::DONE, now);
        return this->retry_(Phase::START);
      case Phase::IDLE:
        break;
    }
    return Step::NONE;
  }

 protected:
  enum class Phase : uint8_t { IDLE, START, OFF_SENT, OFF_ASKED, TIMES_SENT, TIMES_ASKED, ON_SENT, ON_ASKED };

  void start_(uint16_t sleep, uint16_t wake, bool on) {
    this->want_[0] = sleep, this->want_[1] = wake;
    this->want_on_ = on;
    this->repairing_ = false;
    this->tries_ = 0;
    this->phase_ = Phase::START;
  }

  Step enter_(Phase phase, Step step, uint32_t now) {
    this->phase_ = phase;
    this->since_ = now;
    return step;
  }

  Step retry_(Phase again) {
    if (++this->tries_ >= MAX_TRIES) {
      this->phase_ = Phase::IDLE;
      return Step::FAILED;
    }
    this->phase_ = again;
    return Step::NONE;
  }

  // The days (bit 0 = Sunday) that are switched on although their window would never end.
  uint8_t endless_days_() const {
    uint8_t days = 0;
    for (uint8_t day = 0; this->mask_ != UNKNOWN && day < 7; day++) {
      if ((this->mask_ >> day & 1) != 0 && this->times_[day * 2] != UNKNOWN &&
          this->times_[day * 2] == this->times_[day * 2 + 1])
        days |= 1 << day;
    }
    return days;
  }

  Twice sure_time_[14], sure_mask_;
  uint16_t times_[14] = {UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN,
                         UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN};
  uint16_t mask_{UNKNOWN}, want_[2]{UNKNOWN, UNKNOWN};
  uint8_t mask_to_write_{0};
  bool want_on_{false}, repairing_{false};
  Phase phase_{Phase::IDLE};
  uint8_t tries_{0};
  uint32_t since_{0};
};

// ---------------------------------------------------------------------------
// Recovery
// ---------------------------------------------------------------------------

// Whether to restart the Wi-Fi module because Home Assistant, or the whole network, has been away for
// long. Once early on, in case the module is at fault, then rarely: every restart forgets the time.
inline bool offline_restart_due(uint32_t offline_ms, bool had_client) {
  constexpr uint32_t MINUTE = 60UL * 1000UL;
  return offline_ms >= (had_client ? 30 * MINUTE : 180 * MINUTE);
}

}  // namespace esphome::poobot_lr4
