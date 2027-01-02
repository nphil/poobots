// Lives through weeks of cats, lost messages, restarts, power cuts and Home Assistant outages with the
// real firmware component, and checks what an owner relies on. Built and run by
// tests/test_firmware_logic.py and many_lives.py.
//
//   sim <days> <lives> [trouble per mille] [first seed] [v]
//
// "Trouble" is how many messages between the two processors get lost, come late or carry the answer to
// another question. The pretend mainboard follows recordings of a real LR4S: it reports a cat after
// five seconds of weight, a cycle takes 138 s and pauses while a cat is inside, goes on 15 s after it
// left, and is not repeated for a cat that came too late. It weighs no cat that came in mid-cycle. After
// the cycle that finds the drawer full it cleans twice more and then ignores every cat until Reset.

#include "poobot_lr4.h"

#include <algorithm>
#include <cstdlib>
#include <memory>
#include <random>
#include <set>

using namespace esphome;
using namespace esphome::poobot_lr4;

namespace sim {
uint64_t now_ms, booted_ms;
uint32_t spent_ms;
bool time_known, home_connected, restart_wanted, verbose;
}  // namespace sim

static constexpr uint64_t SEC = 1000, MIN = 60 * SEC, HOUR = 60 * MIN, DAY = 24 * HOUR;
static constexpr uint64_t STEP = 50, NEVER = UINT64_MAX;

static std::mt19937 rng;
static uint32_t pick(uint32_t from, uint32_t to) { return from + rng() % (to - from + 1); }
static bool chance(uint32_t per_mille) { return rng() % 1000 < per_mille; }
static uint64_t soon(uint32_t from_s, uint32_t to_s) { return sim::now_ms + pick(from_s * 20, to_s * 20) * STEP; }

static uint32_t trouble;  // per mille
static int violations;
static double worst_globe;  // degrees
static struct {
  uint64_t visits, others, finished, told, counted, cycles, extra, alarms, needless_alarms, own_restarts, resets, stops;
} total;

static void say(const char *indent, const char *what) {
  const uint64_t s = sim::now_ms / SEC;
  std::printf("%sday %llu %02llu:%02llu:%02llu  %s\n", indent, (unsigned long long) (s / 86400),
              (unsigned long long) (s / 3600 % 24), (unsigned long long) (s / 60 % 60), (unsigned long long) (s % 60), what);
}
static void note(const char *what) {
  if (sim::verbose)
    say("    ", what);
}
static void violation(const char *what) {
  violations++;
  say("  ", what);
}
void sim::on_log(char level, const char *line) {
  if (strncmp(line, "Cat visit:", 10) == 0)
    total.finished++;
  if (level != 'D' && level != 'C')
    note(line);
}

// ---------------------------------------------------------------------------
// The mainboard
// ---------------------------------------------------------------------------

struct Waste {
  uint64_t left;    // when that cat left
  bool unnoticed;  // the module was not running, so it cannot know
};

struct Board {
  litter_robot4::LitterRobot4Component *esp{nullptr};
  const switch_::Switch *auto_cycle{nullptr};

  // What is really there.
  bool at_entrance{false}, on_scale{false};
  float cat_lb{0};
  bool still{false};       // litter, not a cat
  bool recognised{true};  // whether the robot takes what is on the scale for a cat
  bool touched_entrance{false}, said_cat{false};
  uint64_t near_since{NEVER}, near_ended{NEVER};
  std::vector<Waste> waste;  // still in the globe

  // How this one behaves where recordings leave a doubt.
  bool curtain_is_enough{false}, tells_again_after_reset{false}, cleans_at_power_up{false};

  uint16_t status{ROBOT_READY}, count{1000}, delay_min{7}, sub{1}, phase{1}, mask{0}, times[14]{};
  bool curtain{false}, weight{false}, sleeping{false}, used_asleep{false}, paused{false};
  bool broken{false}, curtain_stuck{false};
  uint64_t clear_since{0}, weight_since{0}, curtain_since{0}, phase_ends{0}, turn_ends{0}, stopped_at{0}, heartbeat{0}, powered_up{0};
  double globe{0};  // degrees, as in GlobeTracker
  uint64_t too_hard{NEVER};  // when the motor has to pull too hard
  uint64_t last_visit{0}, own_clean{0}, owner_said_no{0}, hopper_ends{0};
  bool owner_wants_cycle{false};  // the next start command is upstream's button, not ours
  int own_cleans{0};  // started by the module since that visit
  uint32_t dumped{0}, room{pick(28, 46)}, since_full{0};  // what is in the drawer, and what the robot thinks
  // What rests on the scale without a cat, and where it was last zeroed, in counts of its converter.
  static constexpr uint16_t LB_PER_COUNT = 1953;  // times 100000
  uint16_t load{1200}, zero{1200};
  bool zeroing{false};
  uint32_t zeroings{0};
  uint64_t zeroed_at{0}, lies_still_since{0}, zeroes_at{5 * MIN};
  uint64_t stopped_until{0};

  void tell(uint8_t reg, uint16_t value) {
    if (this->esp == nullptr)
      return;
    if (chance(trouble)) {
      char text[64];
      snprintf(text, sizeof(text), "(lost: register %02X = %04X)", reg, value);
      note(text);
      return;
    }
    this->esp->announce(reg, value);
  }
  void set_status(uint16_t value) {
    this->status = value;
    this->said_cat = this->said_cat || value == ROBOT_CAT_DETECTED;
    this->tell(REG_ROBOT_STATUS, value);
  }
  void set_sub(uint16_t value) {
    this->sub = value;
    this->tell(REG_CYCLE_SUB_STATUS, value);
  }
  void set_phase(uint16_t value) {
    // As recorded. When litter is added in between, the globe waits longer.
    static constexpr uint64_t TURNS[] = {0, 0, 52600, 5400, 54300, 7600}, RESTS[] = {0, 0, 2000, 0, 2100, 1900};
    this->phase = value;
    this->turn_ends = sim::now_ms + TURNS[value];
    this->phase_ends = this->turn_ends + RESTS[value] + (value == 4 && chance(300) ? 12 * SEC : 0);
    if (value == 3)
      this->waste.clear();
    this->too_hard = (value == 2 || value == 4) && chance(60) ? sim::now_ms + pick(3, 45) * SEC : NEVER;
    this->tell(REG_CYCLE_PHASE, value);
    if (value == 3 && ++this->dumped >= this->room) {
      this->since_full = this->dumped - this->room + 1;
      this->tell(REG_DRAWER_FULL, 1);
      this->tell(REG_CYCLES_SINCE_FULL, this->since_full);
      if (this->since_full == 3) {
        total.stops++;
        note("robot: stops, the drawer is full");
      }
    }
  }
  bool stopped() const { return this->since_full > 2; }
  // It waits until nothing has moved on the scale for a second, however long that takes.
  void zero_scale(uint16_t why) {
    this->zeroing = true;
    this->lies_still_since = sim::now_ms;
    this->zeroes_at = sim::now_ms + 5 * MIN;
    this->tell(REG_TARE, why);
  }
  void weigh_cat() {
    this->said_cat = true;
    this->tell(REG_CAT_WEIGHT, static_cast<uint16_t>(this->cat_lb * 100));
  }
  void start_cycle(uint16_t kind = ROBOT_CLEAN_CYCLE) {
    note("robot: cycle starts");
    total.cycles++;
    this->paused = false;
    this->count++;
    this->set_status(kind);
    this->zero_scale(1);
    this->tell(litter_robot4::REG_CLEAN_CYCLE_COUNT, this->count);
    this->set_sub(3);
    this->set_phase(2);
  }

  bool detects() const { return this->curtain || this->weight; }
  bool turning() const { return this->status == ROBOT_CLEAN_CYCLE || this->status == ROBOT_POWER_UP_CYCLE; }

  void step() {
    const uint64_t now = sim::now_ms;
    if (!this->at_entrance && !this->on_scale) {
      if (this->near_since != NEVER)
        this->near_ended = now;
      this->near_since = NEVER;
    } else if (this->near_since == NEVER) {
      this->near_since = now;
    }
    if (this->status == ROBOT_POWERING_ON) {
      if (now < this->powered_up)
        return;
      if (this->cleans_at_power_up && !this->at_entrance && !this->on_scale) {
        this->start_cycle(ROBOT_POWER_UP_CYCLE);
      } else if (!this->cleans_at_power_up) {
        this->set_status(ROBOT_READY);
      }
    }
    if (this->status == ROBOT_READY && !this->sleeping && now >= this->zeroes_at)
      this->zero_scale(2);
    if (this->at_entrance || this->on_scale)
      this->lies_still_since = now;
    if (this->zeroing && now - this->lies_still_since >= 1200) {
      this->zeroing = false;
      this->zero = this->load;
      this->zeroed_at = now;
      this->zeroings++;
    }
    if (this->hopper_ends != 0 && now >= this->hopper_ends) {
      this->hopper_ends = 0;
      this->tell(REG_HOPPER, 0x1000 | 90);
      this->tell(REG_HOPPER, 0x2065);
    }
    if (now >= this->heartbeat) {
      this->heartbeat = now + 5 * SEC;
      this->tell(0x30, 0x63);
    }

    const bool curtain_now = this->at_entrance || this->curtain_stuck;
    if (curtain_now != this->curtain) {
      this->curtain = curtain_now;
      this->curtain_since = now;
      this->tell(REG_DETECTION_EVENT, curtain_now ? 0x11 : 0x10);
    }
    if (this->on_scale != this->weight) {
      this->weight = this->on_scale;
      if (!this->weight && !this->turning() && !this->still && this->recognised && now - this->weight_since >= 10 * SEC)
        this->weigh_cat();
      this->weight_since = now;
      this->tell(REG_DETECTION_EVENT, this->weight ? 0x21 : 0x20);
    }
    if (this->detects())
      this->clear_since = now;
    if (this->stopped())
      this->stopped_until = now;

    const uint32_t minute = (sim::epoch() - 18000) / 60 % 1440;
    const bool asleep = this->mask != 0 && (this->times[0] > this->times[1]
                                                ? minute >= this->times[0] || minute < this->times[1]
                                                : minute >= this->times[0] && minute < this->times[1]);
    if (asleep != this->sleeping && this->status == ROBOT_READY) {
      this->sleeping = asleep;
      this->tell(REG_SLEEPING, asleep);
      if (!asleep && this->used_asleep && !this->stopped()) {
        this->clear_since = now;
        this->set_status(ROBOT_CAT_DETECTED);
      }
      this->used_asleep = false;
    }

    if (this->status == ROBOT_READY && this->stopped()) {
      // Whoever comes now, it does not care.
    } else if (this->status == ROBOT_READY) {
      if ((this->weight && this->recognised && now - this->weight_since >= 5 * SEC) ||
          (this->curtain_is_enough && this->curtain && now - this->curtain_since >= 5 * SEC)) {
        if (this->sleeping) {
          this->used_asleep = true;
        } else {
          this->set_status(ROBOT_CAT_DETECTED);
        }
      }
    } else if (this->status == ROBOT_CAT_DETECTED) {
      if (now - this->clear_since >= this->delay_min * MIN) {
        if (this->broken) {
          this->set_status(ROBOT_READY);
        } else {
          this->start_cycle();
        }
      }
    } else if (this->turning()) {
      if (this->detects() && !this->paused && !this->gives_way()) {
        this->paused = true;
        this->stopped_at = now;
        this->set_sub(4);
      } else if (this->paused && now - this->clear_since >= 15 * SEC) {
        this->paused = false;
        if (this->too_hard != NEVER)
          this->too_hard += now - this->stopped_at;
        this->phase_ends += now - this->stopped_at;
        this->turn_ends += now - this->stopped_at;
        this->set_sub(now < this->turn_ends ? 3 : 12);
      } else if (!this->paused && now >= this->too_hard) {
        this->give_way_(now - this->too_hard);
      } else if (!this->paused && now >= this->phase_ends) {
        this->next_phase_();
      } else if (!this->paused && now >= this->turn_ends && this->sub == 3) {
        this->set_sub(12);
      }
      if (this->turning() && this->sub == 3)
        this->globe += GlobeTracker::direction(this->phase) * (this->gives_way() ? -3.54 : 3.54) * STEP / 1000;
    }
  }
  bool gives_way() const { return sim::now_ms >= this->too_hard; }
  // Over-torque, as recorded: back for 4.4 seconds, then the message, two seconds of rest, and on again.
  void give_way_(uint64_t since) {
    if (since == 4400) {
      this->tell(0x35, 4);
      this->set_sub(11);
    } else if (since >= 6400) {
      this->too_hard = NEVER;
      this->phase_ends += 6400 + 4400;
      this->turn_ends += 6400 + 4400;
      this->tell(0x35, 0);
      this->set_sub(3);
    }
  }
  uint16_t motor_() const {
    if (this->sub != 3)
      return 0;
    if (this->gives_way())
      return pick(79, 142);
    return this->too_hard != NEVER && this->too_hard - sim::now_ms < 1100 ? pick(420, 502) : pick(240, 360);
  }
  // The sensor for the globe's two magnets. The real one sees each for a second, seldom for two.
  uint16_t magnet() const {
    if (std::abs(this->globe + 180) < 1.9)
      return pick(62, 78);
    return this->phase == 1 ? 21 : std::abs(this->globe + 6) < 1.9 ? pick(25, 39) : 49;
  }

  // Reset on the robot, or from Home Assistant: forget the cat, and believe that the drawer was emptied.
  void press_reset() {
    this->tell(litter_robot4::REG_KEYPAD, litter_robot4::CMD_KEYPAD_RESET);
    if (this->since_full > 0) {
      this->since_full = 0;
      this->tell(REG_DRAWER_FULL, 0);
      this->tell(REG_CYCLES_SINCE_FULL, 0);
    }
    if (this->status == ROBOT_CAT_DETECTED)
      this->set_status(ROBOT_READY);
    if (this->tells_again_after_reset)
      this->curtain = this->weight = false;
  }

  void lose_power() {
    this->status = ROBOT_POWERING_ON;
    this->sub = this->phase = 1;
    this->globe = 0;
    this->powered_up = sim::now_ms + 8 * SEC;
    this->curtain = this->weight = this->sleeping = this->used_asleep = this->paused = this->zeroing = false;
  }

  // Returns after how many ms the answer comes, or -1. A lost question never arrives; a lost answer did.
  int answer(const litter_robot4::Operation &op, uint16_t &value) {
    if (this->status == ROBOT_POWERING_ON || chance(trouble))
      return -1;
    if (op.write) {
      this->write_(op.reg, op.value);
      value = op.value;
    } else {
      value = op.reg == REG_SCALE_CALIBRATION ? this->calibration_(op.value) : this->read_(op.reg);
      if (chance(trouble)) {
        const uint16_t right = value;
        value = this->read_(chance(500) ? op.reg - 1 : static_cast<uint8_t>(pick(0x01, 0x5A)));
        char text[64];
        snprintf(text, sizeof(text), "(garbled: register %02X = %04X instead of %04X)", op.reg, value, right);
        if (value != right)
          note(text);
      }
    }
    return chance(trouble) ? -1 : chance(trouble) ? 150 : 50;
  }

 protected:
  void next_phase_() {
    if (this->phase == 5) {
      this->globe = 0;
      this->set_sub(1);
      this->set_phase(1);
      this->zero_scale(1);
      this->set_status(ROBOT_READY);
      return;
    }
    this->set_sub(3);
    this->set_phase(this->phase + 1);
  }

  // A command that moves something may only arrive while no cat is, or just was, near. One that steps
  // in while the command is on its way, within half a second, cannot be helped.
  void check_nobody_(const char *what) {
    const uint64_t since = this->near_since == NEVER ? 0 : sim::now_ms - this->near_since;
    const uint64_t ago = this->near_ended == NEVER ? NEVER : sim::now_ms - this->near_ended;
    if (since <= 500 && ago >= 25 * SEC)
      return;
    char text[128];
    snprintf(text, sizeof(text), "(near for %llu ms, last one left %lld ms ago)", (unsigned long long) since, (long long) ago);
    note(text);
    violation(what);
  }

  void write_(uint8_t reg, uint16_t value) {
    if ((reg == REG_TARE || reg == REG_HOPPER) && (this->turning() || sim::now_ms < this->hopper_ends))
      violation(reg == REG_TARE ? "the scale was zeroed while something moved" : "litter was dispensed while something moved");
    if (reg == REG_ROBOT_STATUS && value == litter_robot4::CMD_START_CLEAN && this->owner_wants_cycle) {
      this->owner_wants_cycle = false;
      if (this->status == ROBOT_READY && !this->detects() && !this->broken)
        this->start_cycle();
    } else if (reg == REG_ROBOT_STATUS && value == litter_robot4::CMD_START_CLEAN) {
      if (this->owner_said_no > this->last_visit)
        violation("the globe was started although the owner had pressed Reset after the last visit");
      this->check_nobody_("the globe was started with a cat near");
      if (this->stopped())
        violation("the globe was started although the robot had stopped for its full drawer");
      if (this->auto_cycle != nullptr && !this->auto_cycle->state)
        violation("the globe was started with Auto Cycle off");
      if (this->sleeping)
        violation("the globe was started during the sleep hours");
      // Once more is fine: the first command may have got lost, or the module restarted in the middle of it.
      // And once after Auto Cycle was off.
      this->own_cleans = this->last_visit > this->own_clean ? 1 : this->own_cleans + 1;
      this->own_clean = sim::now_ms;
      if (this->own_cleans > 3)
        violation("the globe was started again and again without a new visit");
      total.extra++;
      if (this->status == ROBOT_READY && !this->detects() && !this->broken)
        this->start_cycle();
    } else if (reg == REG_TARE) {
      this->check_nobody_("the scale was zeroed with a cat near");
      if (this->status == ROBOT_READY)
        this->zero_scale(3);
    } else if (reg == REG_HOPPER) {
      this->check_nobody_("litter was dispensed with a cat near");
      this->hopper_ends = sim::now_ms + (value & 0xFF) * SEC;
    } else if (reg == REG_SLEEP_DAY_MASK) {
      this->mask = value;
    } else if (reg >= REG_SLEEP_SUNDAY && reg < REG_SLEEP_SUNDAY + 14) {
      this->times[reg - REG_SLEEP_SUNDAY] = value;
    }
    for (int day = 0; day < 7; day++) {
      if ((this->mask >> day & 1) != 0 && this->times[day * 2] == this->times[day * 2 + 1])
        violation("a sleep day that never ends was switched on");
    }
  }

  // Noise as recorded: a cat that digs reads light, paws on the step and a turning globe a little.
  uint16_t scale_() const {
    if (this->on_scale)
      return static_cast<uint16_t>(this->cat_lb * (this->still ? 10 : pick(6, 10)));
    return this->at_entrance || this->turning() ? pick(0, 22) : pick(0, 1);
  }

  uint16_t calibration_(uint16_t index) const {
    return index == ScaleZero::POINT_INDEX ? this->zero : index == ScaleZero::FACTOR_INDEX ? LB_PER_COUNT : 0;
  }

  uint16_t read_(uint8_t reg) const {
    if (reg >= REG_SLEEP_SUNDAY && reg < REG_SLEEP_SUNDAY + 14)
      return this->times[reg - REG_SLEEP_SUNDAY];
    switch (reg) {
      case REG_ROBOT_STATUS: return this->status;
      case litter_robot4::REG_CLEAN_CYCLE_COUNT: return this->count;
      case litter_robot4::REG_CLEAN_CYCLE_DELAY: return this->delay_min;
      case REG_CYCLE_PHASE: return this->phase;
      case REG_CYCLE_SUB_STATUS: return this->sub;
      case REG_HALL: return this->magnet();
      case REG_GLOBE_CURRENT: return this->motor_();
      case REG_SLEEP_DAY_MASK: return this->mask;
      case REG_SLEEPING: return this->sleeping;
      case REG_DRAWER_FULL: return this->since_full > 0;
      case REG_CYCLES_SINCE_FULL: return this->since_full;
      case REG_LIVE_WEIGHT: return this->scale_();
      case REG_SCALE_READY: return !this->zeroing;
      case REG_CURTAIN_LEFT: return this->at_entrance ? 326 : 423;
      case REG_CURTAIN_CENTER: return this->at_entrance ? 300 : 453;
      case REG_CURTAIN_RIGHT: return this->curtain_stuck ? 120 : chance(10) ? 46 : 406;
      case REG_HOPPER: return 0x20;
      case REG_LITTER_DISTANCE: return 455;
      default: return 0;
    }
  }
};

// ---------------------------------------------------------------------------
// The cats
// ---------------------------------------------------------------------------

struct Cats {
  Board &board;
  enum { AWAY, ENTERING, INSIDE, LEAVING, PEEKING, REFILL } stage{AWAY};
  bool hops{false};  // in and out within seconds, which leaves nothing behind
  uint64_t next{HOUR}, act_at{0}, came_in{0};
  bool unnoticed{false}, arrived{false}, left{false};

  void step() {
    const uint64_t now = sim::now_ms;
    this->arrived = this->left = false;
    if (this->stage == AWAY) {
      if (now < this->next)
        return;
      this->arrived = true;
      this->unnoticed = false;
      this->board.said_cat = this->board.still = false;
      note("cat: arrives");
      this->board.at_entrance = true;
      if (chance(15) && !this->board.turning()) {  // fresh litter: heavy, still, not always through the entrance
        note("owner: adds litter");
        this->stage = REFILL;
        this->board.at_entrance = this->board.touched_entrance = chance(500);
        this->board.on_scale = this->board.still = true;
        this->board.recognised = chance(500);
        this->board.cat_lb = 7.5f;
        this->act_at = now + 885 * SEC;
        return;
      }
      this->stage = chance(150) ? PEEKING : ENTERING;
      this->act_at = this->stage == PEEKING ? soon(1, 150) : soon(1, 4);
      return;
    }
    if (now < this->act_at) {
      if (this->stage == REFILL)
        this->board.at_entrance = this->board.at_entrance && chance(999);
      else if (this->stage != ENTERING && this->stage != LEAVING && now % (7 * SEC) == 0)
        this->board.at_entrance = chance(400);  // a tail through the curtain
      return;
    }
    if (this->stage == ENTERING) {
      this->board.on_scale = true;
      this->board.cat_lb = chance(500) ? 7.8f : 11.4f;
      this->stage = INSIDE;
      this->came_in = now;
      this->hops = chance(120);
      this->board.recognised = !this->hops || chance(500);
      this->act_at = this->hops ? soon(1, 12) : soon(20, 240);
    } else if (this->stage == INSIDE) {
      this->board.at_entrance = true;
      this->board.on_scale = false;
      this->stage = LEAVING;
      this->act_at = soon(1, 3);
    } else {
      if (this->stage == REFILL) {
        note("robot: weighs itself anew");
        this->looks_used_(this->board.touched_entrance);
        this->board.on_scale = false;
        this->board.recognised = true;
      } else if (this->stage == LEAVING && this->hops) {
        this->looks_used_(this->board.said_cat);
        note("cat: hopped out again");
      } else if (this->stage == LEAVING) {
        total.visits++;
        this->left = true;
        this->board.waste.push_back({now, this->unnoticed});
        this->board.last_visit = now;
        this->board.load += pick(0, 12);
        note("cat: left the box");
      }
      this->board.at_entrance = false;
      this->stage = AWAY;
      // Often a second cat follows soon, right into the countdown or the cycle.
      this->next = chance(400) ? soon(40, 1100) : soon(3600, 25200);
    }
  }

 protected:
  // No cat used the box, but nobody can blame the module for believing so.
  void looks_used_(bool so) {
    if (!so && !this->board.curtain_stuck)
      return;
    note("(looks like a visit)");
    total.others++;
    this->board.waste.push_back({sim::now_ms, true});
    this->board.last_visit = sim::now_ms;
  }
};

// ---------------------------------------------------------------------------
// The Wi-Fi module: our component plus upstream's Smart Cat Detection and Auto Cycle
// ---------------------------------------------------------------------------

struct Module {
  Board &board;
  litter_robot4::LitterRobot4Component driver;
  time::RealTimeClock clock;
  binary_sensor::BinarySensor weight, curtain, sleeping, overdue, needs_cleaning, link;
  text_sensor::TextSensor last_visit;
  sensor::Sensor visit_weight, globe, scale_zero;
  const uint32_t zeroings_before;
  PoobotSwitch sleep_switch;
  PoobotLr4 poobot;

  uint16_t status{0};
  bool cat_pending{false}, cat_confirmed{false}, seen_ready{false};
  uint64_t reset_at{0}, pending_ends{0}, cancel_at{0};

  Module(Board &b, switch_::Switch &auto_cycle) : board(b), zeroings_before(b.zeroings) {
    b.esp = &this->driver;
    b.auto_cycle = &auto_cycle;
    this->driver.board = [&b](const litter_robot4::Operation &op, uint16_t &value) { return b.answer(op, value); };
    this->weight.publish_initial_state(false);
    this->curtain.publish_initial_state(false);
    this->sleeping.publish_initial_state(false);
    this->driver.add_poll_register(static_cast<litter_robot4::Register>(REG_ROBOT_STATUS));
    this->driver.add_on_register_update_callback([this](litter_robot4::Register which, uint16_t value) {
      const uint8_t reg = which;
      if (reg == REG_DETECTION_EVENT) {
        if (value >> 4 == 1)
          this->curtain.publish_state(value & 1);
        if (value >> 4 == 2)
          this->weight.publish_state(value & 1);
      } else if (reg == litter_robot4::REG_KEYPAD && value == litter_robot4::CMD_KEYPAD_RESET) {
        this->curtain.publish_state(false);
        this->weight.publish_state(false);
      } else if (reg == REG_SLEEPING) {
        this->sleeping.publish_state(value != 0);
      } else if (reg == REG_ROBOT_STATUS) {
        this->status = value;
        this->seen_ready = this->seen_ready || value == ROBOT_READY;
        this->evaluate();
      }
    });
    this->weight.on_state = this->curtain.on_state = [this] { this->evaluate(); };
    this->sleeping.on_state = [this] {
      if (!this->sleeping.state && this->cat_pending && this->status != ROBOT_CAT_DETECTED)
        this->pending_ends = sim::now_ms + 10 * SEC;
    };

    this->poobot.set_parent(&this->driver);
    this->poobot.set_time(&this->clock);
    this->poobot.set_auto_cycle(&auto_cycle);
    this->poobot.set_weight_detected(&this->weight);
    this->poobot.set_curtain_detected(&this->curtain);
    this->poobot.set_cleaning_overdue(&this->overdue);
    this->poobot.set_needs_cleaning(&this->needs_cleaning);
    this->poobot.set_mainboard_link(&this->link);
    this->poobot.set_last_visit(&this->last_visit);
    this->poobot.set_visit_weight(&this->visit_weight);
    this->poobot.set_globe_position(&this->globe);
    this->poobot.set_scale_zero(&this->scale_zero);
    this->sleep_switch.set_parent(&this->poobot);
    this->poobot.set_sleep_switch(&this->sleep_switch);
    this->poobot.add_on_cat_confirmed_callback([this] {  // see esphome/stage2/poobot-base.yaml
      this->cat_pending = true;
      this->evaluate();
    });
    this->poobot.setup();
  }

  bool nobody() const { return !this->curtain.state && !this->weight.state; }

  // packages/litter-robot4/smart-detection.yaml and auto-cycle.yaml
  void evaluate() {
    const bool waiting = this->status == ROBOT_CAT_DETECTED && this->nobody();
    this->cancel_at = waiting && !this->board.auto_cycle->state && !this->sleeping.state ? sim::now_ms + MIN : 0;
    if (!this->seen_ready)
      return;
    const bool agreed = this->curtain.state && this->weight.state;
    if (this->status != ROBOT_CAT_DETECTED) {
      this->cat_confirmed = false;
      this->reset_at = 0;
      if (agreed) {
        this->cat_pending = true;
        this->pending_ends = sim::now_ms + 10 * SEC;
      }
      return;
    }
    if (agreed || this->cat_pending) {
      this->cat_confirmed = true;
      this->cat_pending = false;
      this->pending_ends = this->reset_at = 0;
    } else {
      this->reset_at = waiting && !this->cat_confirmed ? sim::now_ms + 10 * SEC : 0;
    }
  }

  void loop() {
    const uint64_t now = sim::now_ms;
    this->driver.loop();
    this->poobot.run_timeouts();
    this->poobot.loop();
    if (this->reset_at != 0 && now >= this->reset_at) {
      this->reset_at = 0;
      if (!this->cat_confirmed && this->nobody() && this->status == ROBOT_CAT_DETECTED) {
        note("smart detection: false alarm, Reset");
        total.resets++;
        for (const auto &waste : this->board.waste) {
          if (!waste.unnoticed && now - waste.left < 5 * MIN)
            violation("Smart Cat Detection cancelled the cleaning after a real visit");
        }
        this->board.press_reset();
      }
    }
    if (this->cancel_at != 0 && now >= this->cancel_at) {
      this->cancel_at = 0;
      this->board.press_reset();
    }
    if (this->pending_ends != 0 && now >= this->pending_ends) {
      this->pending_ends = 0;
      if (this->cat_pending && !this->sleeping.state)
        this->cat_pending = false;
    }
  }
};

// ---------------------------------------------------------------------------
// One life
// ---------------------------------------------------------------------------

struct Life {
  Board board;
  Cats cats{board};
  switch_::Switch auto_cycle;
  std::unique_ptr<Module> module;

  uint64_t home_changes{soon(5, 60)}, home_deaf{NEVER}, old_socket{NEVER}, module_back{0};
  bool comes_back{false};
  uint64_t crash{soon(20000, 340000)}, storm_ends{0}, power_cut{soon(300000, 1400000)};
  uint64_t button{HOUR}, owner{soon(40000, 200000)}, fault{soon(80000, 700000)}, switch_flips{soon(200000, 900000)};
  uint64_t empties{NEVER}, emptied{NEVER}, second_press{NEVER}, globe_known{0};
  uint32_t globe_off{0};  // seconds

  bool hurry{false};
  std::string heard;             // the state Home Assistant last saw
  std::set<std::string> stamps;  // every visit it was told
  std::string handled;           // like the example automation: only a later visit counts
  uint64_t dirty_awake{0}, hour_ends{HOUR}, resets_before{total.resets}, cycles_seen{total.cycles};
  uint16_t wish[2]{UINT16_MAX, UINT16_MAX};
  uint64_t smart_flips{0}, broken_until{0};
  bool alarm_before{false}, module_knew_{false};
  const decltype(total) before = total;

  explicit Life(uint32_t seed) {
    this->auto_cycle.publish_state(true);
    this->board.curtain_is_enough = seed % 2 == 0;
    this->board.tells_again_after_reset = seed % 4 < 2;
    this->board.cleans_at_power_up = seed % 5 != 0;
    if (seed % 3 == 0) {
      this->board.mask = 0x7F;
      for (int i = 0; i < 14; i++)
        this->board.times[i] = i % 2 == 0 ? 1320 : 420;
    }
    this->module = std::make_unique<Module>(this->board, this->auto_cycle);
  }

  void listen() {
    if (!sim::home_connected || sim::now_ms >= this->home_deaf || this->module->last_visit.state.empty() || this->module->last_visit.state == this->heard)
      return;
    this->heard = this->module->last_visit.state;
    note(("home assistant hears of the visit at " + this->heard).c_str());
    if (this->stamps.insert(this->heard).second)
      total.told++;
    if (this->heard > this->handled) {
      this->handled = this->heard;
      total.counted++;
    }
  }

  void stop_module(bool controlled) {
    note(controlled ? "module: restarts" : "module: crashes");
    // Twenty seconds with a sensor or the scale to go by are enough to know that the box is used.
    this->module_knew_ = this->cats.stage != Cats::AWAY && sim::now_ms - this->cats.came_in > 20 * SEC &&
                         sim::now_ms - sim::booted_ms > 25 * SEC;
    if (controlled) {
      this->module->poobot.on_shutdown();
      preferences.flush();
    } else {
      preferences.pending.clear();
    }
    this->board.esp = nullptr;
    this->module.reset();
    this->home_changes = sim::home_connected ? soon(8, 40) : std::max(this->home_changes, soon(8, 40));
    this->home_deaf = this->old_socket = NEVER;
    sim::time_known = sim::home_connected = sim::restart_wanted = false;
    this->module_back = soon(4, 9);
    // It cannot know about a cat that had only just stepped in.
    if (this->cats.stage != Cats::AWAY && !this->module_knew_)
      this->cats.unnoticed = true;
  }

  void home_assistant() {
    if (sim::now_ms >= this->old_socket) {
      this->old_socket = NEVER;
      this->module->poobot.on_client("Home Assistant 2026.12.2", false);
    }
    // Back before the module noticed that the old connection is dead.
    if (this->comes_back && sim::home_connected && sim::now_ms >= this->home_deaf &&
        sim::now_ms - this->home_deaf >= 15 * SEC && sim::now_ms < this->home_changes) {
      note("home assistant: connects again");
      this->module->poobot.on_client("Home Assistant 2026.12.2", true);
      this->old_socket = this->home_changes;
      this->heard.clear();
      this->home_changes = soon(1800, 180000);
      this->home_deaf = this->home_changes - pick(0, 150) * SEC;
      this->comes_back = chance(300);
    }
    if (sim::now_ms < this->home_changes)
      return;
    sim::home_connected = !sim::home_connected;
    note(sim::home_connected ? "home assistant: connected" : "home assistant: gone");
    this->module->poobot.on_client("Home Assistant 2026.12.2", sim::home_connected);
    if (sim::home_connected) {
      sim::time_known = true;
      this->heard.clear();
      this->home_changes = soon(1800, 180000);
      this->home_deaf = this->home_changes - pick(0, 150) * SEC;  // it broke long before anyone notices
      this->comes_back = chance(300);
      if (chance(100))
        this->crash = soon(0, 40);
    } else {
      this->home_changes = chance(700) ? soon(20, 200) : soon(300, 25000);
    }
  }

  // Refused, as it should be, when the night would have no end.
  void set_sleep(bool wake, uint16_t minutes) {
    const uint16_t other = this->wish[!wake] != UINT16_MAX ? this->wish[!wake] : this->board.times[!wake];
    if (this->board.mask != 0 && minutes != other)
      this->wish[wake] = minutes;
    this->module->poobot.write_sleep_window(wake, minutes);
  }

  // Buttons and settings in Home Assistant, now and then at the very moment a cat steps in.
  void press_something() {
    if (sim::now_ms < this->button)
      return;
    this->button = soon(300, 18000);
    auto &poobot = this->module->poobot;
    const bool again = this->hurry;
    this->hurry = false;
    switch (again ? 0 : pick(0, 3)) {
      case 0:
        poobot.request_command(Command::TARE_SCALE);
        if (chance(100) && this->board.status == ROBOT_READY && !this->board.detects()) {
          note("owner: Clean Cycle in Home Assistant");
          this->board.owner_wants_cycle = true;
          this->module->driver.queue_register_write(static_cast<litter_robot4::Register>(REG_ROBOT_STATUS),
                                                    litter_robot4::CMD_START_CLEAN);
        }
        break;
      case 1:
        poobot.request_command(Command::DISPENSE_LITTER);
        if (chance(300)) {  // and straight away another button
          this->button = soon(0, 3);
          this->hurry = true;
        }
        break;
      case 2: {
        const bool wake = chance(500);
        const uint16_t old = this->board.times[wake], minutes = pick(0, 47) * 30;
        this->set_sleep(wake, minutes);
        if (chance(500))
          this->set_sleep(!wake, old);
        break;
      }
      default:
        if (this->board.mask != 0)
          poobot.write_sleep_schedule(true);
        break;
    }
  }

  // The robot goes on, and whatever it ignored may wait as long as a fresh visit.
  void drawer_seen_to_() {
    this->emptied = sim::now_ms;
    this->dirty_awake = 0;
  }

  // What happens to the robot itself.
  void misfortune() {
    const uint64_t now = sim::now_ms;
    if (now >= this->fault) {  // a globe that will not turn, or an entrance sensor that hangs
      const bool healthy = !this->board.broken && !this->board.curtain_stuck;
      (chance(500) ? this->board.broken : this->board.curtain_stuck) = healthy;
      if (!healthy)
        this->board.broken = this->board.curtain_stuck = false;
      note(!healthy ? "robot: works again" : this->board.broken ? "robot: globe stuck" : "robot: entrance sensor hangs");
      this->fault = healthy ? soon(10000, 43000) : soon(170000, 1000000);
    }
    // Someone presses a button on the robot, but not while the drawer is being seen to.
    if (now >= this->owner && (this->emptied == NEVER || now - this->emptied > 6 * MIN)) {
      this->owner = soon(40000, 400000);
      if (this->board.status == ROBOT_READY && !this->board.detects() && chance(500)) {
        note("owner: Cycle");
        this->board.tell(litter_robot4::REG_KEYPAD, 0x0201);
        this->board.start_cycle();
      } else if (!this->board.turning()) {
        note("owner: Reset");
        // With a full drawer it means "go on".
        this->board.owner_said_no = this->board.since_full > 0 ? 0 : now;
        if (this->board.since_full > 0)
          this->drawer_seen_to_();
        this->board.press_reset();
      }
    }
    if (this->board.since_full == 0) {
      this->empties = NEVER;
    } else if (this->empties == NEVER) {
      this->empties = soon(1800, 90000);
    } else if (now >= this->empties && this->board.status == ROBOT_READY && !this->board.detects()) {
      const bool really = chance(850);
      note(really ? "owner: empties the drawer, Reset" : "owner: Reset, but the drawer is still full");
      if (really) {
        this->board.dumped = 0;
        this->board.room = pick(28, 46);
        this->board.load = pick(1150, 1250);
      }
      this->drawer_seen_to_();
      this->second_press = chance(600) ? soon(2, 60) : NEVER;  // that one is for the scale
      this->board.owner_said_no = 0;
      this->board.press_reset();
    }
    if (now >= this->second_press && !this->board.turning()) {
      note("owner: Reset again");
      this->second_press = NEVER;
      this->board.press_reset();
    }
    if (now >= this->switch_flips) {
      this->auto_cycle.publish_state(!this->auto_cycle.state);
      note(this->auto_cycle.state ? "owner: Auto Cycle on" : "owner: Auto Cycle off");
      this->switch_flips = this->auto_cycle.state ? soon(200000, 900000) : soon(300, 20000);
      this->board.owner_said_no = 0;  // switched on again, it may clean what it missed
    }
  }

  // The card shows the globe where the module says it is. It hears of it once a second.
  void check_globe() {
    if (!this->board.turning()) {
      this->globe_known = sim::booted_ms;
      return;
    }
    // A module that restarted in the middle of a cycle has to wait for a magnet first.
    if (this->globe_known != sim::booted_ms || sim::now_ms - sim::booted_ms < MIN || std::isnan(this->module->globe.state))
      return;
    const double off = std::abs(this->module->globe.state - this->board.globe);
    worst_globe = std::max(worst_globe, off);
    // An answer that crosses with news is wrong until the next one: a second in the wrong direction.
    this->globe_off = off > (trouble == 0 ? 17 : 25) ? this->globe_off + 1 : 0;
    if (this->globe_off > 3) {
      char text[96];
      std::snprintf(text, sizeof(text), "the globe is at %.0f degrees, not at %.0f", this->board.globe, this->module->globe.state);
      note(text);
      violation("the globe is somewhere else than the module says");
      this->globe_known = 0;
    }
  }

  // What a cat left behind is the difference of two zero points, so none may be wrong, and none may be missed.
  void check_scale() {
    const uint64_t now = sim::now_ms;
    if (this->board.zeroing || this->board.status == ROBOT_POWERING_ON || now - sim::booted_ms < 5 * MIN ||
        now - this->board.zeroed_at < (trouble == 0 ? 10 * SEC : 4 * MIN))
      return;
    const auto &told = this->module->scale_zero;
    if (!(std::abs(told.state - this->board.zero * Board::LB_PER_COUNT * 0.0045359237) < 0.5))
      violation("the module tells another zero point than the scale has");
    const uint32_t zeroings = this->board.zeroings - this->module->zeroings_before;
    if (trouble == 0 && (told.told < zeroings || told.told > zeroings + 1))
      violation("a zeroing of the scale was missed, or told twice");
  }

  void check() {
    const uint64_t now = sim::now_ms;
    this->check_scale();
    if (this->smart_flips != 0 && now >= this->smart_flips) {  // off and on again
      note("owner: Smart Cat Detection off and on");
      this->smart_flips = 0;
      this->module->cat_confirmed = this->module->cat_pending = false;
      this->module->evaluate();
    }
    // What it is all about: a used box is cleaned, or the owner hears about it.
    bool dirty = false, noticed = false;
    for (const auto &waste : this->board.waste) {
      dirty = true;
      noticed = noticed || (!waste.unnoticed && now - waste.left > MIN);
    }
    if (this->board.broken || this->board.curtain_stuck)
      this->broken_until = now;
    // While the entrance sensor hangs, the visit is not over yet.
    if (trouble == 0 && noticed && !this->module->needs_cleaning.state && now - this->broken_until > 20 * MIN)
      violation("the module calls a used box clean");
    const bool alarm = this->module->overdue.state;
    // The alarm rests while a robot that works again gets its chance, but never for long.
    this->dirty_awake =
        noticed && !alarm && !this->board.sleeping && this->auto_cycle.state ? this->dirty_awake + MIN : 0;
    if (this->dirty_awake > 90 * MIN) {
      violation("a used box stayed dirty without an alarm");
      this->dirty_awake = 0;
    }
    if (alarm && !this->alarm_before) {
      total.alarms++;
      note("ALARM");
      // A robot that is fine and has only forgotten a visit is cleaned long before that. After a jam that is
      // up to the owner.
      if (trouble == 0 && this->board.status == ROBOT_READY && !this->board.broken && !this->board.curtain_stuck &&
          this->board.owner_said_no <= this->board.last_visit && this->broken_until <= this->board.last_visit &&
          now - this->board.stopped_until > 15 * MIN && now - sim::booted_ms > 30 * MIN)
        violation("the alarm came although a cycle would have helped");
      // A module that restarted while the globe emptied cannot know. If the robot then stops for its full
      // drawer, no second cycle settles it, but the owner has to come anyway.
      const bool cannot_know = this->board.stopped() && now - sim::booted_ms < HOUR;
      if (!dirty && !cannot_know && !this->board.curtain_stuck && !this->board.broken && !this->board.still) {
        total.needless_alarms++;
        violation("an alarm about a box that is clean");
      }
    }
    this->alarm_before = alarm;
    if (now >= this->hour_ends) {
      this->hour_ends = now + HOUR;
      if (total.resets - this->resets_before > 12)
        violation("Reset was pressed over and over");
      this->resets_before = total.resets;
      if (preferences.syncs > 60)
        violation("the flash was written over and over");
      preferences.syncs = 0;
    }
    if (this->module->driver.dropped != 0) {
      violation("the message queue to the mainboard overflowed");
      this->module->driver.dropped = 0;
    }
  }

  // Everything but the cats' and the owner's behaviour. Returns false while the module is down.
  bool step() {
    sim::spent_ms = 0;
    this->cats.step();
    this->board.step();
    if (this->module == nullptr) {
      if (sim::now_ms < this->module_back)
        return false;
      sim::booted_ms = sim::now_ms;
      this->module = std::make_unique<Module>(this->board, this->auto_cycle);
    }
    this->home_assistant();
    this->module->loop();
    this->listen();
    if ((sim::now_ms - sim::booted_ms) % MIN == 0)
      preferences.flush();
    if (sim::now_ms % SEC == 0)
      this->check_globe();
    if (sim::now_ms % MIN == 0)
      this->check();
    return true;
  }

  void live(uint32_t days) {
    for (const uint64_t end = days * DAY; sim::now_ms < end; sim::now_ms += STEP) {
      if (!this->step())
        continue;
      // Bad timing is the point.
      if (this->cats.arrived && chance(250))
        this->button = soon(0, 3);
      if (this->cats.arrived && chance(20))
        this->crash = soon(0, 300);
      if (this->cats.left && chance(40))
        this->crash = soon(0, 900);
      if (this->cats.left && chance(30))
        this->owner = soon(1, 400);
      if (this->cats.left && chance(20))
        this->smart_flips = soon(1, 400);
      if (total.cycles != this->cycles_seen) {
        this->cycles_seen = total.cycles;
        if (chance(15))
          this->power_cut = soon(0, 140);
      }
      this->press_something();
      this->misfortune();

      if (sim::restart_wanted) {
        total.own_restarts++;
        if (sim::home_connected)
          violation("restarted although Home Assistant was connected");
        this->stop_module(true);
      } else if (sim::now_ms >= this->power_cut) {
        note("POWER CUT");
        this->power_cut = soon(300000, 1400000);
        this->stop_module(false);
        this->board.lose_power();
        this->home_changes = soon(60, 1800);
      } else if (sim::now_ms >= this->crash) {
        // Once in a while it keeps crashing for hours.
        if (sim::now_ms >= this->storm_ends && chance(100))
          this->storm_ends = soon(7200, 30000);
        this->crash = sim::now_ms < this->storm_ends ? soon(150, 600) : soon(20000, 340000);
        this->stop_module(sim::now_ms >= this->storm_ends && chance(500));
      }
    }
    this->settle();
  }

  // Everything must have arrived once things are quiet again.
  void settle() {
    note("-- quiet --");
    this->board.broken = this->board.curtain_stuck = false;
    if (sim::home_connected && sim::now_ms >= this->home_deaf)
      this->home_changes = sim::now_ms;  // that connection is dead, whatever comes next
    const uint64_t end = sim::now_ms + 40 * MIN;
    for (; sim::now_ms < end; sim::now_ms += STEP) {
      if (this->cats.stage == Cats::AWAY)
        this->cats.next = NEVER;
      if (!sim::home_connected)
        this->home_changes = std::min(this->home_changes, sim::now_ms + 20 * SEC);
      else
        this->home_changes = this->home_deaf = NEVER;
      this->step();
    }
    const auto complain = [](const char *format, uint64_t a, uint64_t b) {
      char text[96];
      std::snprintf(text, sizeof(text), format, (unsigned long long) a, (unsigned long long) b);
      violation(text);
    };
    const uint64_t finished = total.finished - this->before.finished, told = total.told - this->before.told;
    const uint64_t counted = total.counted - this->before.counted, visits = total.visits - this->before.visits;
    if (told != finished)
      complain("%llu visits finished, Home Assistant heard of %llu", finished, told);
    if (counted != told)
      complain("%llu visits told, %llu counted", told, counted);
    if (finished > visits + total.others - this->before.others)
      complain("%llu visits finished, only %llu happened", finished, visits);
    for (int i = 0; i < 2; i++) {
      if (this->board.mask != 0 && this->wish[i] != UINT16_MAX && this->board.times[i] != this->wish[i])
        complain("the sleep hours were not set: %llu instead of %llu", this->board.times[i], this->wish[i]);
    }
  }
};

int main(int argc, char **argv) {
  const uint32_t days = argc > 1 ? std::atoi(argv[1]) : 30, lives = argc > 2 ? std::atoi(argv[2]) : 3;
  trouble = argc > 3 ? std::atoi(argv[3]) : 5;
  const uint32_t first = argc > 4 ? std::atoi(argv[4]) : 1;
  sim::verbose = argc > 5;
  for (uint32_t seed = first; seed < first + lives; seed++) {
    const int before = violations;
    rng.seed(seed);
    sim::now_ms = sim::booted_ms = 0;
    sim::time_known = sim::home_connected = sim::restart_wanted = false;
    preferences = {};
    Life(seed).live(days);
    if (violations != before)
      std::printf("seed %u: %d violations\n", seed, violations - before);
  }
  std::printf("%u days, %llu visits, %llu others, %llu noticed, %llu told, %llu counted, %llu cycles, %llu extra, %llu alarms, "
              "%llu needless alarms, %llu resets, %llu own restarts, %llu stops, %.0f degrees off at worst, %d violations\n",
              days * lives, (unsigned long long) total.visits, (unsigned long long) total.others,
              (unsigned long long) total.finished,
              (unsigned long long) total.told, (unsigned long long) total.counted, (unsigned long long) total.cycles,
              (unsigned long long) total.extra, (unsigned long long) total.alarms,
              (unsigned long long) total.needless_alarms, (unsigned long long) total.resets,
              (unsigned long long) total.own_restarts, (unsigned long long) total.stops, worst_globe, violations);
  return violations == 0 ? 0 : 1;
}
