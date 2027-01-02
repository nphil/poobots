// Host tests for the firmware's decision logic. Built and run by tests/test_firmware_logic.py.

#include "../../esphome/components/poobot_lr4/poobot_logic.h"

#include <cstdio>
#include <vector>

using namespace esphome::poobot_lr4;

static int failures = 0;
#define CHECK(condition) \
  do { \
    if (!(condition)) { \
      std::printf("%s:%d: %s\n", __FILE__, __LINE__, #condition); \
      failures++; \
    } \
  } while (0)

static constexpr uint32_t SEC = 1000;
static constexpr uint32_t MIN = 60 * SEC;

static bool finish(VisitTracker &tracker, uint32_t from, uint32_t to, Visit &visit) {
  for (uint32_t t = from; t != to; t += 250) {
    if (tracker.tick(t, true, visit))
      return true;
  }
  return false;
}

static void readings() {
  float out;
  // Seen live: a hopper word (0x2065) returned for the cycle sub-status register.
  CHECK(!decode_reading(*find_reading(REG_CYCLE_SUB_STATUS), 0x2065, out));
  CHECK(decode_reading(*find_reading(REG_CYCLE_SUB_STATUS), 12, out) && out == 12);
  CHECK(decode_reading(*find_reading(REG_LIVE_WEIGHT), 0xFFF1, out) && std::fabs(out + 1.5f) < 0.001f);
  CHECK(decode_reading(*find_reading(REG_SUPPLY_VOLTAGE), 147, out) && std::fabs(out - 14.7f) < 0.001f);
  CHECK(!decode_reading(*find_reading(REG_HALL), 101, out));
  CHECK(find_reading(REG_ROBOT_STATUS) == nullptr);

  const auto &current = *find_reading(REG_GLOBE_CURRENT);
  CHECK(reading_changed(current, NAN, 5));
  CHECK(!reading_changed(current, 300, 305));
  CHECK(reading_changed(current, 300, 310));
  // One garbled answer decides nothing; the same twice does.
  Twice count;
  CHECK(!count.agree(1263) && count.agree(1263) && count.agree(1263));
  CHECK(!count.agree(150) && !count.agree(1263) && count.agree(1263));
  CHECK(reading_changed(current, 4, 0));  // stopping is always reported
  // Of a cat three tenths of a pound are enough, of what it leaves behind every step counts.
  const auto &scale = *find_reading(REG_LIVE_WEIGHT);
  CHECK(!reading_changed(scale, 8.0f, 8.1f) && reading_changed(scale, 8.0f, 8.3f));
  CHECK(reading_changed(scale, 0.1f, 0.2f) && reading_changed(scale, 0.2f, 0.0f) && !reading_changed(scale, 0.1f, 0.1f));
  CHECK(!reading_changed(current, 0, 0));
}

static void visits() {
  Visit visit{};
  // The real visit of 47 s: curtain flickers while the cat is inside.
  VisitTracker tracker;
  uint32_t t = 0xFFFFF000;  // also proves millis() overflow is harmless
  const uint32_t start = t;
  tracker.on_curtain(true, t);
  tracker.on_weight_sensor(true, t += 3 * SEC);
  tracker.on_curtain(false, t += 7 * SEC);
  tracker.on_curtain(true, t += 15 * SEC);
  tracker.on_curtain(false, t += 25 * SEC);
  tracker.on_cat_weight(7.79f, t);
  tracker.on_weight_sensor(false, t);
  CHECK(!tracker.tick(t + 29 * SEC, true, visit));
  CHECK(finish(tracker, t, t + 31 * SEC, visit));
  CHECK(visit.duration_s == (t - start) / 1000 && visit.duration_known);
  CHECK(std::fabs(visit.weight_lb - 7.79f) < 0.001f);
  CHECK(!tracker.tick(t + 60 * SEC, true, visit));  // reported once

  // Stepping out and back in within 30 s is one visit, and the heaviest reading wins.
  VisitTracker twice;
  twice.on_weight_sensor(true, 1 * SEC);
  twice.on_curtain(true, 1 * SEC);
  twice.on_cat_weight(5.1f, 4 * SEC);
  twice.on_weight_sensor(false, 5 * SEC);
  twice.on_curtain(false, 5 * SEC);
  CHECK(!finish(twice, 5 * SEC, 32 * SEC, visit));
  twice.on_weight_sensor(true, 33 * SEC);
  twice.on_cat_weight(7.9f, 40 * SEC);
  twice.on_cat_weight(7.2f, 41 * SEC);
  twice.on_weight_sensor(false, 41 * SEC);
  CHECK(finish(twice, 41 * SEC, 80 * SEC, visit));
  CHECK(visit.duration_s == 40 && std::fabs(visit.weight_lb - 7.9f) < 0.001f);

  // One sensor alone is a hand or a bump, not a cat.
  VisitTracker bump;
  bump.on_curtain(true, 1 * SEC);
  bump.on_curtain(false, 3 * SEC);
  CHECK(!finish(bump, 3 * SEC, 60 * SEC, visit));
  CHECK(!bump.active());

  // A weight with no enter or leave events still counts, with an unknown duration.
  VisitTracker missed;
  missed.on_cat_weight(8.3f, 10 * SEC);
  CHECK(finish(missed, 10 * SEC, 50 * SEC, visit));
  CHECK(!visit.duration_known);

  // Noise from the scale is no cat.
  VisitTracker noise;
  noise.on_cat_weight(-1.5f, 1 * SEC);
  noise.on_cat_weight(NAN, 1 * SEC);
  CHECK(!noise.active());

  // A repeated "left" event, or Reset after the cat has gone, does not lengthen the visit.
  VisitTracker repeated;
  repeated.on_weight_sensor(true, 0);
  repeated.on_curtain(true, 0);
  repeated.on_weight_sensor(false, 40 * SEC);
  repeated.on_curtain(false, 40 * SEC);
  repeated.on_curtain(false, 50 * SEC);
  repeated.clear_presence(60 * SEC);
  CHECK(repeated.tick(70 * SEC, true, visit) && visit.duration_s == 40);

  // Sensors that saw the cat one after the other are proof as well. Seen live: upstream's Smart Cat
  // Detection took this for a false alarm and cancelled the cleaning.
  VisitTracker sequential;
  sequential.on_curtain(true, 0);
  sequential.on_curtain(false, 2 * SEC);
  CHECK(!sequential.confirmed());
  sequential.on_weight_sensor(true, 3 * SEC);
  CHECK(sequential.confirmed());

  // Seen live: a cat hops in and out within eight seconds. The robot ignores that, so it is no visit.
  const auto hop = [&](uint32_t stays, bool robot_reports) {
    VisitTracker cat;
    cat.on_weight_sensor(true, 0);
    cat.on_curtain(true, 0);
    cat.on_live_weight(3.7f, 1 * SEC);
    cat.on_live_weight(3.7f, 3 * SEC);
    cat.on_curtain(false, 4 * SEC);
    if (robot_reports)
      cat.on_robot_report();
    cat.on_weight_sensor(false, stays);
    return finish(cat, stays, stays + 40 * SEC, visit);
  };
  CHECK(!hop(8 * SEC, false) && hop(8 * SEC, true) && hop(28 * SEC, false));
  // Seen live: 7.5 lb for a quarter of an hour, and nobody came through the entrance: fresh litter.
  VisitTracker litter;
  litter.on_weight_sensor(true, 0);
  for (uint32_t second = 1; second < 885; second++)
    litter.on_live_weight(7.5f, second * SEC);
  CHECK(!litter.confirmed());
  litter.on_weight_sensor(false, 885 * SEC);
  CHECK(!finish(litter, 885 * SEC, 930 * SEC, visit) && !litter.active());

  // Messages get lost. Two heavy readings in a row are a cat, one is a bump, and as long as the scale
  // carries it the visit goes on.
  VisitTracker unheard;
  unheard.on_curtain(true, 0);
  unheard.on_live_weight(7.8f, 1 * SEC);
  unheard.on_live_weight(0.0f, 2 * SEC);
  CHECK(!unheard.confirmed());
  unheard.on_live_weight(7.6f, 3 * SEC);
  unheard.on_live_weight(5.1f, 5 * SEC);
  unheard.on_curtain(false, 5 * SEC);
  CHECK(unheard.confirmed() && !unheard.tick(80 * SEC, false, visit));
  unheard.on_live_weight(6.8f, 90 * SEC);
  unheard.on_live_weight(0.1f, 91 * SEC);
  CHECK(!unheard.tick(95 * SEC, true, visit) && unheard.tick(110 * SEC, true, visit) && visit.duration_s == 80);
  // A sensor claims a cat, but ten readings in a row show nobody: its "left" got lost. One is not enough.
  VisitTracker proven;
  proven.on_weight_sensor(true, 0);
  proven.on_curtain(true, 0);
  int corrected = 0;
  for (uint32_t second = 1; second < 30; second++) {
    corrected += proven.on_live_weight(second < 10 ? 7.8f : 0.0f, second * SEC);
    corrected += 100 * proven.on_entrance(second >= 10 && second != 15, second * SEC);
    CHECK(proven.present() == (second < 25));
  }
  CHECK(corrected == 101 && !proven.assumed_clear());

  // A sensor that hangs while the robot insists on a cat: the visit has to end, or no alarm would ever
  // come, but the sensor stays on. A cat asleep in there keeps the visit going.
  VisitTracker hung;
  hung.on_weight_sensor(true, 0);
  hung.on_curtain(true, 0);
  hung.on_weight_sensor(false, 60 * SEC);
  CHECK(!hung.tick(60 * SEC + VisitTracker::STUCK_MS, false, visit));
  CHECK(!hung.tick(60 * SEC + VisitTracker::STUCK_MS - 1, true, visit));
  CHECK(hung.tick(60 * SEC + VisitTracker::STUCK_MS, true, visit) && hung.present() && !hung.active());
  CHECK(!visit.duration_known && visit.ended_ago_s == 15 * 60);
  // The next cat is still noticed, by its weight alone, also when the sensor recovers right after it.
  hung.on_weight_sensor(true, 40 * MIN);
  hung.on_weight_sensor(false, 41 * MIN);
  VisitTracker recovers = hung;
  CHECK(hung.tick(41 * MIN + VisitTracker::STUCK_MS, true, visit));
  recovers.on_curtain(false, 44 * MIN);
  CHECK(recovers.tick(45 * MIN, true, visit));

  // A lost "left" event while the robot is Ready: sooner when the scale is empty, and never while a cat
  // may sleep in there or the robot itself sees one.
  VisitTracker stale;
  stale.on_weight_sensor(true, 0);
  stale.on_curtain(true, 10 * SEC);
  stale.on_cat_weight(7.8f, 10 * SEC);
  const uint32_t heard = 10 * SEC;
  CHECK(!stale.presence_is_stale(heard + 3 * VisitTracker::STALE_MS, false, true));
  CHECK(!stale.presence_is_stale(heard + VisitTracker::STALE_MS - 1, true, false));
  CHECK(stale.presence_is_stale(heard + VisitTracker::STALE_MS, true, false));
  CHECK(stale.presence_is_stale(heard + VisitTracker::STALE_EMPTY_MS, true, true));
  // It ends at the last thing we heard, claims no duration, and proves nothing about the entrance.
  stale.expire_presence();
  CHECK(!stale.present() && stale.tick(50 * MIN, true, visit));
  CHECK(!visit.duration_known && visit.ended_ago_s == 50 * 60 - 10);
  CHECK(stale.assumed_clear());
  stale.on_weight_sensor(false, 51 * MIN);
  CHECK(stale.assumed_clear());  // the curtain has not spoken yet
  stale.on_curtain(false, 51 * MIN);
  CHECK(!stale.assumed_clear() && !stale.active());
  // Reset only makes the robot forget; whoever is there is announced again.
  VisitTracker pressed;
  pressed.on_curtain(true, 0);
  pressed.clear_presence(5 * SEC);
  CHECK(!pressed.present() && pressed.assumed_clear());
}

static void visit_queue() {
  const uint32_t now = 1797000000;
  const auto early = [](int64_t seconds, uint32_t duration) { return VisitRecord{seconds, duration, 8.1f, false}; };
  VisitQueue queue{};
  queue.push(early(500, 40));                  // 500 s after the start, time unknown
  queue.push({now - 100, 30, 11.9f, true});  // time known
  CHECK(queue.date(now, 1500));
  CHECK(queue.count == 2 && queue.records[0].left == now - 1000 && queue.records[1].left == now - 100);
  CHECK(!queue.date(now + 60, 1560));  // dates are only filled in once
  CHECK(queue.records[0].left == now - 1000);
  queue.pop();
  CHECK(queue.count == 1 && queue.records[0].duration_s == 30);

  // Two restarts before the time is known. The visits keep their distance, or Home Assistant would
  // take them for one.
  VisitQueue away{};
  away.push(early(400, 1));
  away.push(early(1000, 2));
  away.on_shutdown(1800);
  away.on_start();
  away.push(early(50, 3));
  away.on_shutdown(600);
  away.on_start();
  away.date(now, 100);
  const int64_t start = now - 100;
  CHECK(away.records[0].left == start - 600 - 1400 && away.records[1].left == start - 600 - 800);
  CHECK(away.records[2].left == start - 550);

  // A crash: nobody counted back, but the order and the distance stay.
  VisitQueue crash{};
  crash.push(early(400, 1));
  crash.push(early(1000, 2));
  crash.push({now - 5000, 3, 8.0f, true});
  crash.on_start();
  crash.date(now, 100);
  CHECK(crash.records[1].left == start && crash.records[0].left == start - 600);
  CHECK(crash.records[2].left == now - 5000);

  VisitQueue full{};
  constexpr uint32_t MAX = VisitQueue::CAPACITY;
  for (uint32_t i = 0; i < MAX + 3; i++)
    full.push({now + i, i, 8.0f, true});
  CHECK(full.count == MAX && full.records[0].left == now + 3 && full.records[MAX - 1].left == now + MAX + 2);
  for (uint32_t i = 0; i < MAX + 1; i++)
    full.pop();
  CHECK(full.count == 0);
  full.count = 200;  // damaged flash
  full.on_start();
  CHECK(full.count == 0);
}

// The globe's own report of a clean cycle that starts at `start`, up to and including `last`.
static void turn(CycleTracker &tracker, uint32_t start, uint8_t last = 5) {
  const uint32_t begins[] = {0, 0, 0, 55 * SEC, 61 * SEC, 128 * SEC};
  for (uint8_t phase = 2; phase <= last; phase++)
    tracker.on_phase(phase, start + begins[phase]);
}

static void cycles() {
  Cycle cycle{};
  uint32_t at = 0;
  CycleTracker tracker;
  tracker.on_status(ROBOT_READY, 0);
  tracker.on_phase(1, 0);
  tracker.on_motor_current(900);  // before the cycle: ignored
  tracker.on_status(ROBOT_CLEAN_CYCLE, 1 * SEC);
  tracker.on_counted();
  turn(tracker, 1 * SEC);
  tracker.on_motor_current(323);
  tracker.on_status(ROBOT_CLEAN_CYCLE, 130 * SEC);  // a repeated report does not restart the timing
  tracker.on_motor_current(280);
  tracker.on_phase(1, 141 * SEC);
  tracker.on_status(ROBOT_READY, 141 * SEC);
  CHECK(tracker.take_finished(cycle));
  CHECK(cycle.duration_s == 140 && cycle.peak_current_ma == 323 && cycle.result == CycleResult::COMPLETED);
  CHECK(cycle.emptied_at == 56 * SEC && cycle.emptied_seen);
  CHECK(!tracker.take_finished(cycle));

  // The mainboard repeats our start command even when it refuses it. Nothing moved: no cycle, however
  // long it takes until we hear "Ready" again.
  tracker.on_status(ROBOT_CLEAN_CYCLE, 150 * SEC);
  tracker.on_phase(1, 151 * SEC);
  tracker.on_status(ROBOT_READY, 335 * SEC);
  CHECK(!tracker.take_finished(cycle) && !tracker.running());

  // The bonnet comes off after five seconds: a failed cycle, not none.
  tracker.on_status(ROBOT_CLEAN_CYCLE, 400 * SEC);
  tracker.on_counted();
  tracker.on_status(ROBOT_BONNET_REMOVED, 405 * SEC);
  CHECK(tracker.take_finished(cycle) && cycle.result == CycleResult::STOPPED);
  // Broken off before the globe had turned over: nothing was cleaned, although the robot says Ready.
  tracker.on_status(ROBOT_CLEAN_CYCLE, 500 * SEC);
  turn(tracker, 500 * SEC, 2);
  tracker.on_phase(1, 580 * SEC);
  tracker.on_status(ROBOT_READY, 580 * SEC);
  CHECK(tracker.take_finished(cycle) && cycle.result == CycleResult::STOPPED);

  // A cat came in. Resumed with the Cycle button the globe starts over: its last emptying counts. But not
  // for one garbled answer, or an old emptying would look new and clean up after a later cat.
  tracker.on_status(ROBOT_CLEAN_CYCLE, 1000 * SEC);
  turn(tracker, 1000 * SEC, 4);
  tracker.on_pause();
  tracker.on_phase(2, 1100 * SEC);
  tracker.on_phase(4, 1101 * SEC);
  tracker.on_phase(2, 1150 * SEC);
  tracker.on_phase(4, 1151 * SEC);
  CHECK(tracker.take_emptied(1190 * SEC, at) && at == 1055 * SEC && !tracker.take_emptied(1195 * SEC, at));
  tracker.on_phase(2, 1199 * SEC);
  turn(tracker, 1200 * SEC);
  tracker.on_status(ROBOT_READY, 1340 * SEC);
  CHECK(tracker.take_finished(cycle) && cycle.result == CycleResult::COMPLETED_AFTER_PAUSE);
  CHECK(cycle.emptied_at == 1255 * SEC);

  // A cycle that hangs is not "in progress" for ever. One that waits for cats coming and going is.
  tracker.on_status(ROBOT_CLEAN_CYCLE, 2000 * SEC);
  tracker.on_phase(2, 2000 * SEC);
  CHECK(tracker.in_progress(2500 * SEC) && !tracker.in_progress(2600 * SEC) && tracker.running());
  tracker.on_cat(2400 * SEC);
  CHECK(tracker.in_progress(2900 * SEC) && !tracker.in_progress(3000 * SEC));
  tracker.on_phase(3, 3000 * SEC);
  CHECK(tracker.in_progress(3500 * SEC));
  tracker.on_phase(0, 3500 * SEC);  // a garbled answer and back again is no progress
  tracker.on_phase(3, 3501 * SEC);
  CHECK(!tracker.in_progress(3600 * SEC));

  // The emptying is reported once, and not for one garbled answer.
  CycleTracker emptying;
  emptying.on_phase(1, 0);
  emptying.on_phase(3, 10 * SEC);
  emptying.on_phase(1, 11 * SEC);
  CHECK(!emptying.take_emptied(20 * SEC, at));
  emptying.on_status(ROBOT_CLEAN_CYCLE, 100 * SEC);
  turn(emptying, 100 * SEC, 3);
  CHECK(!emptying.take_emptied(156 * SEC, at) && emptying.take_emptied(158 * SEC, at) && at == 155 * SEC);
  emptying.on_phase(0, 159 * SEC);
  emptying.on_phase(4, 160 * SEC);
  CHECK(!emptying.take_emptied(170 * SEC, at));

  // The Wi-Fi module restarted while the globe was on its way back: a finished cycle, but whether the
  // last cat came before or after it had emptied is not known.
  CycleTracker joined;
  joined.on_status(ROBOT_CLEAN_CYCLE, 0);
  joined.on_phase(4, 1 * SEC);
  joined.on_status(ROBOT_READY, 30 * SEC);
  CHECK(joined.take_finished(cycle) && !cycle.timed && cycle.result == CycleResult::COMPLETED && !cycle.emptied_seen);
  CycleTracker paused;  // the same while it waits, tipped over, for a cat to leave
  paused.on_status(ROBOT_CLEAN_CYCLE, 0);
  paused.on_phase(3, 1 * SEC);
  paused.on_phase(4, 20 * SEC);
  CHECK(!paused.take_emptied(30 * SEC, at));

  // The start was announced late: what the globe did in the meantime counts.
  CycleTracker late;
  late.on_status(ROBOT_CAT_DETECTED, 0);
  late.on_phase(1, 0);
  turn(late, 10 * SEC, 3);
  late.on_status(ROBOT_CLEAN_CYCLE, 70 * SEC);
  late.on_phase(4, 71 * SEC);
  late.on_status(ROBOT_READY, 150 * SEC);
  CHECK(late.take_finished(cycle) && cycle.result == CycleResult::COMPLETED);
  CHECK(cycle.emptied_seen && cycle.emptied_at == 65 * SEC);

  // A mainboard that never reports the globe's progress: the counter and the time must do.
  CycleTracker silent;
  silent.on_status(ROBOT_READY, 0);
  silent.on_status(ROBOT_CLEAN_CYCLE, 10 * SEC);
  silent.on_counted();
  silent.on_status(ROBOT_READY, 150 * SEC);
  CHECK(silent.take_finished(cycle) && cycle.result == CycleResult::COMPLETED);

  CHECK(is_cycle_pause(4) && is_cycle_pause(100));
  CHECK(!is_cycle_pause(3) && !is_cycle_pause(12) && !is_cycle_pause(15));
}

static void overdue() {
  const uint32_t start = 0xFFFFFFFF - 5 * MIN;  // proves millis() overflow is harmless here too
  OverdueWatch watch;
  watch.set_delay(7 * MIN);
  CHECK(!watch.tick(start, false, false) && !watch.outstanding());  // no visit, no alarm
  watch.on_visit(start, start);
  CHECK(watch.outstanding());
  CHECK(!watch.tick(start + 16 * MIN, false, false));
  CHECK(watch.tick(start + 17 * MIN, false, false) && watch.overdue());
  // Another visit does not silence it. Emptying the globe does.
  watch.on_visit(start + 18 * MIN, start + 18 * MIN);
  CHECK(watch.overdue());
  CHECK(watch.on_cleaned(start + 20 * MIN, start + 21 * MIN) && !watch.outstanding() && !watch.clear());

  // Not even a module that keeps restarting starts the wait over.
  OverdueWatch before;
  before.set_delay(7 * MIN);
  before.on_visit(0, 0);
  before.on_visit(4 * MIN, 4 * MIN);
  before.hands_off();
  CleaningMemory memory = before.freeze(12 * MIN);
  CHECK(memory.waited_s == 8 * 60 && memory.open_s == 12 * 60);
  OverdueWatch after;
  after.set_delay(7 * MIN);
  after.restore(memory, 3 * SEC);
  CHECK(!after.may_clean(60 * MIN, 7 * MIN));
  CHECK(!after.tick(3 * SEC + 8 * MIN, false, false) && after.tick(3 * SEC + 9 * MIN, false, false));
  // A module that restarts while a cat that counts is inside has not seen it leave, but the box was used.
  OverdueWatch inside;
  CHECK(inside.set_in_use(true) && !inside.set_in_use(true));
  OverdueWatch rebooted;
  rebooted.set_delay(7 * MIN);
  rebooted.restore(inside.freeze(5 * MIN), 2 * SEC);
  CHECK(rebooted.outstanding() && rebooted.may_clean(2 * SEC + 7 * MIN, 7 * MIN) && rebooted.set_in_use(true));
  CHECK(!inside.outstanding() && !inside.set_in_use(false));
  // Someone pressed Reset after that cat had left, and then the module restarted.
  inside.set_in_use(true);
  CHECK(inside.hands_off() && !inside.hands_off());
  rebooted.restore(inside.freeze(5 * MIN), 2 * SEC);
  CHECK(rebooted.outstanding() && !rebooted.may_clean(60 * MIN, 7 * MIN));
  memory = after.freeze(12 * MIN);
  OverdueWatch again;
  again.restore(memory, 0);
  CHECK(again.overdue());

  // The counter only speaks for a cycle that came after the visit. The first answer is the baseline,
  // even when an earlier increase had gone unnoticed.
  OverdueWatch counter;
  counter.on_visit(0, 0);
  CHECK(!counter.on_rest(1263) && counter.outstanding());
  CHECK(counter.on_counter(1263) && !counter.on_rest(1263) && counter.outstanding());
  // The second visit came after that cycle had started: only one more increase speaks for it.
  counter.on_visit(5 * MIN, 5 * MIN);
  CHECK(!counter.on_rest(1264) && counter.on_counter(1264) && !counter.on_rest(1264) && counter.outstanding());
  counter.on_visit(6 * MIN, 6 * MIN);
  CHECK(counter.on_counter(1263));
  // A cycle that a power cut or a jam ended raised the counter too, and must not pass for a clean one.
  CHECK(!counter.on_counter(1264) && counter.recount() && counter.wants_counter() && !counter.recount());
  CHECK(counter.on_counter(1264) && !counter.wants_counter());
  CHECK(!counter.on_rest(1264) && counter.outstanding());
  CHECK(counter.on_counter(3) && !counter.on_rest(3));  // the counter was reset
  CHECK(counter.on_rest(4) && !counter.outstanding());  // a cycle ran while we were restarting

  // A cat that came in after the globe had emptied still waits. The visits before it are done.
  OverdueWatch behind;
  behind.set_delay(7 * MIN);
  behind.on_visit(0, 30 * SEC);
  behind.on_visit(10 * MIN, 10 * MIN + 30 * SEC);
  CHECK(!behind.on_emptied(8 * MIN, 11 * MIN) && behind.on_cleaned(8 * MIN, 11 * MIN) && behind.outstanding());
  OverdueWatch decided;  // someone pressed a button before the cycle had come home
  decided.on_visit(10 * MIN, 10 * MIN + 30 * SEC);
  decided.hands_off();
  CHECK(decided.on_cleaned(8 * MIN, 11 * MIN) && decided.outstanding() && !decided.may_clean(60 * MIN, 7 * MIN));
  // The robot has forgotten that one. We may clean up after the usual wait, and once more in case the
  // command got lost, unless a person steps in.
  CHECK(!behind.may_clean(17 * MIN - 1, 7 * MIN) && behind.may_clean(17 * MIN, 7 * MIN));
  OverdueWatch lost = behind;
  lost.on_attempt();
  CHECK(lost.may_clean(18 * MIN, 7 * MIN));
  lost.on_attempt();
  CHECK(!lost.may_clean(19 * MIN, 7 * MIN));
  behind.hands_off();
  CHECK(!behind.may_clean(18 * MIN, 7 * MIN));
  CHECK(!behind.tick(26 * MIN, false, false) && behind.tick(27 * MIN, false, false));
  // The box is clean as soon as the globe has emptied after the last cat, whatever happens next.
  CHECK(behind.on_emptied(28 * MIN, 28 * MIN) && !behind.outstanding() && !behind.on_emptied(28 * MIN, 29 * MIN));

  // Auto Cycle is off: no alarm, and an old one is silenced, but the visit is not forgotten.
  OverdueWatch manual;
  manual.set_delay(7 * MIN);
  manual.on_visit(0, 0);
  CHECK(manual.tick(17 * MIN, false, false) && manual.hold(18 * MIN) && !manual.overdue() && manual.outstanding());
  for (uint32_t m = 19; m <= 300; m++)
    CHECK(!manual.hold(m * MIN) && !manual.tick(m * MIN, false, false) && !manual.may_clean(m * MIN, 7 * MIN));
  CHECK(!manual.may_clean(306 * MIN, 7 * MIN) && manual.may_clean(307 * MIN, 7 * MIN));
  CHECK(!manual.tick(316 * MIN, false, false) && manual.tick(317 * MIN, false, false));

  // A cat that only peeks in, or hops in and out, makes the robot start its countdown over.
  OverdueWatch peeking;
  peeking.set_delay(7 * MIN);
  peeking.on_activity(0);
  CHECK(!peeking.outstanding());
  peeking.on_visit(0, 0);
  peeking.on_activity(6 * MIN);
  CHECK(!peeking.tick(22 * MIN, false, false) && !peeking.may_clean(12 * MIN, 7 * MIN));
  peeking.on_activity(50 * MIN);  // but not for ever
  CHECK(peeking.tick(50 * MIN, false, false));

  // Cats taking turns restart the robot's countdown, but cannot hide a dead robot for long.
  OverdueWatch turns;
  turns.set_delay(7 * MIN);
  uint32_t alarm = 0;
  for (uint32_t t = 0; t < 300 * MIN && alarm == 0; t += MIN) {
    if (t % (15 * MIN) == 0)
      turns.on_visit(t, t);
    if (turns.tick(t, false, false))
      alarm = t;
  }
  CHECK(alarm > 45 * MIN && alarm <= 62 * MIN);

  // Asleep: the clock starts when the robot wakes up.
  OverdueWatch night;
  night.set_delay(7 * MIN);
  night.on_visit(0, 0);
  for (uint32_t t = 0; t <= 480 * MIN; t += MIN)
    CHECK(!night.tick(t, true, false));
  CHECK(!night.tick(490 * MIN, false, false) && night.tick(497 * MIN, false, false));

  // The alarm waits for a cycle in progress, but not for ever, and a failing one does not buy more time.
  OverdueWatch failing;
  failing.set_delay(7 * MIN);
  failing.on_visit(0, 0);
  for (uint32_t t = 7 * MIN; t < 20 * MIN; t += MIN)
    CHECK(!failing.tick(t, false, true));
  OverdueWatch endless = failing;
  CHECK(!endless.tick(31 * MIN, false, true) && endless.tick(32 * MIN, false, true));
  failing.recount();
  CHECK(failing.tick(20 * MIN, false, false));

  // A robot that is stuck needs a look even when nobody had been in the box.
  OverdueWatch hanging;
  CHECK(hanging.raise(5 * MIN) && hanging.overdue() && !hanging.raise(6 * MIN));
}

struct Run {
  int gain;
  int gauge;  // 0 = this mainboard sends none
};

static std::vector<bool> verdicts(const std::vector<Run> &runs) {
  HopperMonitor hopper;
  std::vector<bool> out;
  uint32_t now = 0;
  uint16_t distance = 455;
  hopper.on_litter_distance(distance, now);
  for (const Run &run : runs) {
    now += 60 * MIN;
    distance = 455;
    hopper.on_litter_distance(distance, now);
    hopper.on_run_start(now);
    if (run.gauge != 0)
      hopper.on_gauge(run.gauge);
    hopper.on_run_end(now += 20 * SEC);
    hopper.on_litter_distance(distance - run.gain, now += 23 * SEC);
    out.push_back(hopper.empty());
  }
  return out;
}

static int changes(const std::vector<bool> &values) {
  int count = 0;
  for (size_t i = 1; i < values.size(); i++)
    count += values[i] != values[i - 1];
  return count;
}

static void hopper() {
  // Six days of real dispenses: stocked, then empty for two days, then refilled before run 20.
  // The previous rule raised seven separate alarms over the same data.
  const std::vector<int> gains = {2, 4, 4, 1, 2, -1, -1, 1, -1, 0, 1, -2, 3, -5, -1, 1, -1, 1, 1, -1, 6};
  const std::vector<int> gauges = {85, 85, 81, 81, 80, 71, 73, 64, 68, 64, 70, 68, 70, 62, 63, 67, 67, 68, 70, 87, 87};
  std::vector<Run> with_gauge, bed_only;
  for (size_t i = 0; i < gains.size(); i++) {
    with_gauge.push_back({gains[i], gauges[i]});
    bed_only.push_back({gains[i], 0});
  }
  const auto gauge = verdicts(with_gauge);
  CHECK(!gauge[4] && gauge[6] && gauge[18] && !gauge[20]);
  CHECK(changes(gauge) == 2);
  const auto bed = verdicts(bed_only);
  CHECK(!bed[4] && bed[7] && bed[18] && !bed[20]);
  CHECK(changes(bed) == 2);

  HopperMonitor monitor;
  CHECK(std::isnan(monitor.level()) && std::isnan(monitor.gauge()));
  CHECK(!monitor.on_gauge(5));  // not a fill reading
  monitor.on_gauge(97);
  CHECK(monitor.level() == 100);
  monitor.on_gauge(72);
  monitor.on_gauge(72);
  CHECK(monitor.level() == 0 && monitor.empty());
  // Survives a restart, and lifting the hopper off starts afresh.
  HopperMonitor restored;
  restored.restore(monitor.memory());
  CHECK(restored.empty());
  CHECK(restored.forget() && !restored.empty() && !restored.forget());

  // An old "full" reading must not hide an empty hopper once the readings stop coming.
  HopperMonitor silent;
  std::vector<Run> runs = {{4, 90}, {4, 90}, {0, 0}, {0, 0}, {1, 0}, {0, 0}, {0, 0}, {0, 0}};
  uint32_t now = 0;
  for (const Run &run : runs) {
    now += 60 * MIN;
    silent.on_litter_distance(455, now);
    silent.on_run_start(now);
    if (run.gauge != 0)
      silent.on_gauge(run.gauge);
    silent.on_run_end(now += 20 * SEC);
    silent.on_litter_distance(455 - run.gain, now += 23 * SEC);
  }
  CHECK(silent.empty() && std::isnan(silent.level()));

  // Three poor dispenses are not enough: the fourth may still bring litter.
  CHECK(!verdicts({{0, 0}, {0, 0}, {1, 0}})[2]);
  CHECK(!verdicts({{0, 0}, {0, 0}, {1, 0}, {6, 0}})[3]);

  // The "stopped" message got lost: ask again, and do not judge the bed by that dispense.
  HopperMonitor lost;
  lost.on_litter_distance(455, 0);
  lost.on_run_start(1 * SEC);
  CHECK(!lost.run_is_stale(30 * SEC) && lost.run_is_stale(62 * SEC));
  lost.on_run_end(3 * MIN);
  CHECK(!lost.running() && !lost.waiting(3 * MIN));

  // A bed reading that arrives long after the dispense belongs to something else.
  HopperMonitor late;
  late.on_litter_distance(455, 0);
  late.on_run_start(1 * SEC);
  late.on_run_end(21 * SEC);
  CHECK(late.waiting(22 * SEC));
  CHECK(!late.on_litter_distance(400, 10 * MIN));
  CHECK(late.memory().count == 0);
}

static void drawer() {
  const uint32_t day = 86400, t0 = 1797000000;
  WasteDrawer drawer;
  CHECK(!drawer.on_cycles(47, 0));  // time not known yet
  CHECK(drawer.on_cycles(47, t0));
  // Reset pressed without emptying: zero for a moment, then the old count returns.
  CHECK(!drawer.on_cycles(0, t0 + 60));
  CHECK(drawer.on_cycles(48, t0 + 600));
  CHECK(drawer.memory().base_epoch == t0);
  // Really emptied.
  drawer.on_cycles(0, t0 + day);
  CHECK(drawer.on_cycles(1, t0 + day + 60));
  CHECK(drawer.memory().base_epoch == t0 + day + 60 && drawer.memory().base_cycles == 0);
  drawer.on_level(6);
  CHECK(std::isnan(drawer.cycles_left()));  // too early to tell
  for (uint16_t c = 2; c <= 29; c++)
    drawer.on_cycles(c, t0 + day + c * 3600);
  drawer.on_level(60);
  CHECK(drawer.cycles_left() == 11);
  // 29 cycles in 4 days is 7.25 a day, so 11 cycles are 1.5 days.
  CHECK(std::fabs(drawer.days_left(t0 + 5 * day + 60) - 1.5f) < 0.01f);
  CHECK(std::isnan(drawer.days_left(t0 + day + 3600)));  // under a day of history
  drawer.on_level(95);
  CHECK(drawer.cycles_left() == 0);
  drawer.on_level(60);
  drawer.on_full(true);
  CHECK(drawer.cycles_left() == 0 && drawer.days_left(t0 + 5 * day) == 0);

  // Whether the robot still cleans. After a restart nobody knows until it has told.
  CHECK(!drawer.has_room());
  CHECK(!drawer.on_cycles_since_full(1, 10) && drawer.has_room());
  CHECK(!drawer.on_cycles_since_full(2, 20) && drawer.has_room());
  CHECK(!drawer.on_cycles_since_full(3, 30) && !drawer.has_room());
  CHECK(!drawer.just_emptied(40));
  CHECK(drawer.on_cycles_since_full(0, 50) && drawer.has_room());
  // Reset is pressed again for the scale, and the robot goes on telling that there is room.
  CHECK(!drawer.on_cycles_since_full(0, 30000) && drawer.just_emptied(60000));
  CHECK(!drawer.just_emptied(50 + WasteDrawer::EMPTYING_MS));
  CHECK(!drawer.on_cycles_since_full(0, 400000) && !drawer.just_emptied(50));  // the clock starts over some day
  // Reset without emptying it: the next cycle finds it full again, and the robot stops again.
  CHECK(!drawer.on_cycles_since_full(4, 500000) && !drawer.has_room());
  // The first thing heard after a restart is no news.
  WasteDrawer restarted;
  CHECK(!restarted.on_cycles_since_full(0, 10) && restarted.has_room() && !restarted.just_emptied(20));
}

static bool safe_with(void (*change)(Surroundings &)) {
  static const float free[] = {423, 453, 406};
  Surroundings around{ROBOT_READY, false, false, 60 * SEC, true, 1, 1, 0.2f, free};
  change(around);
  return safe_to_act(around);
}

static void commands() {
  CHECK(safe_with([](Surroundings &) {}));
  CHECK(!safe_with([](Surroundings &a) { a.robot_status = ROBOT_CLEAN_CYCLE; }));
  CHECK(!safe_with([](Surroundings &a) { a.robot_status = ROBOT_CAT_DETECTED; }));
  CHECK(!safe_with([](Surroundings &a) { a.robot_status = 0; }));  // not known yet
  CHECK(!safe_with([](Surroundings &a) { a.cat_present = true; }));
  CHECK(!safe_with([](Surroundings &a) { a.visit_active = true; }));
  CHECK(!safe_with([](Surroundings &a) { a.clear_for_ms = 29 * SEC; }));  // also right after a restart
  // The start of a cycle, or a cat, whose announcement was lost.
  CHECK(!safe_with([](Surroundings &a) { a.phase = 3; }));
  CHECK(!safe_with([](Surroundings &a) { a.phase = 0; }) && !safe_with([](Surroundings &a) { a.sub_status = 0; }));
  CHECK(!safe_with([](Surroundings &a) { a.sub_status = SUB_STATUS_CAT_PAUSE; }));
  CHECK(!safe_with([](Surroundings &a) { a.live_weight_lb = 1.6f; }));  // a kitten
  CHECK(!safe_with([](Surroundings &a) { a.live_weight_lb = NAN; }));
  CHECK(!safe_with([](Surroundings &a) { a.just_confirmed = false; }));

  // Measured: 423, 453 and 406 mm with nobody there, and 326 mm with a cat in the opening.
  const auto free = [](float left, float center, float right) {
    const float mm[] = {left, center, right};
    return entrance_free(mm);
  };
  CHECK(free(423, 453, 406) && free(392, 402, 364));
  CHECK(!free(326, 453, 406) && !free(423, 167, 406) && !free(423, 453, 46));
  CHECK(!free(8163, 453, 406) && !free(NAN, 453, 406));  // no echo is no proof
  static const float silent[] = {423, NAN, 406};
  CHECK(!safe_with([](Surroundings &a) { a.entrance_mm = silent; }));
  CHECK(is_attended(ROBOT_BONNET_REMOVED) && is_attended(ROBOT_POWERING_ON) && is_attended(ROBOT_EMPTYING));
  CHECK(!is_attended(ROBOT_READY) && !is_attended(ROBOT_CAT_DETECTED) && !is_attended(ROBOT_CLEAN_CYCLE));

  CHECK(dispense_word(3) == 0x0103 && dispense_word(0) == 0x0101);
  CHECK(dispense_word(200) == 0x0114 && dispense_word(NAN) == 0x0101);
  CHECK(pack_bytes(100, 40) == 0x6428);

  // 22:00 to 22:00 would put the robot to sleep for good.
  CHECK(!sleep_window_valid(0, 0) && !sleep_window_valid(1320, 1320));
  CHECK(sleep_window_valid(1320, 420) && !sleep_window_valid(1440, 420) && !sleep_window_valid(100, 0xFFFF));

  uint8_t above = 70, below = 80;
  order_thresholds(above, below, false);
  CHECK(below == 80 && above == 85);
  above = 30, below = 40;
  order_thresholds(above, below, true);
  CHECK(above == 30 && below == 25);
  above = 2, below = 40;
  order_thresholds(above, below, true);
  CHECK(above == 6 && below == 1);
  above = 70, below = 100;
  order_thresholds(above, below, false);
  CHECK(below == 95 && above == 100);
}

// A mainboard that stores what it is sent, except the messages told to get lost, and that repeats
// every value it is sent whether it stored it or not.
struct SleepBoard {
  uint16_t times[14], mask;
  int lose{-1}, lose_until{-1};  // the messages, counting from 0, that never arrive
  int messages{0};
  int deaf{0};  // so many times in a row it repeats the times it is sent, but neither stores nor tells them
  bool deaf_now{false}, ever_endless{false};

  void set(uint16_t sleep, uint16_t wake, uint16_t days) {
    for (int i = 0; i < 14; i++)
      this->times[i] = i % 2 == 0 ? sleep : wake;
    this->mask = days;
  }
  bool lost() {
    const int n = this->messages++;
    return n >= this->lose && n <= (this->lose_until < 0 ? this->lose : this->lose_until);
  }
  void write(uint16_t &target, uint16_t value) {
    if (!this->lost())
      target = value;
    for (int day = 0; day < 7; day++)
      this->ever_endless |= (this->mask >> day & 1) != 0 && this->times[day * 2] == this->times[day * 2 + 1];
  }
  // Answers, and answers again when the plan wants to be sure.
  void tell_time(SleepPlan &plan, uint8_t i) {
    while (!this->deaf_now && !this->lost() && !plan.on_time(i, this->times[i])) {
    }
  }
  void tell_mask(SleepPlan &plan) {
    while (!this->lost() && !plan.on_mask(this->mask)) {
    }
  }
  void report(SleepPlan &plan) {
    for (uint8_t i = 0; i < 14; i++)
      this->tell_time(plan, i);
    this->tell_mask(plan);
  }
  // Runs the plan until it rests and returns its last word.
  SleepPlan::Step run(SleepPlan &plan, uint32_t &now, bool resting = false) {
    using Step = SleepPlan::Step;
    Step last = Step::NONE;
    for (int i = 0; i < 1200; i++, now += 250) {
      const Step step = plan.tick(now, resting);
      if (step == Step::WRITE_MASK) {
        this->write(this->mask, plan.mask_to_write());
        if (!plan.on_mask(plan.mask_to_write()))
          this->tell_mask(plan);
      } else if (step == Step::WRITE_TIMES) {
        this->deaf_now = this->deaf-- > 0;
        for (uint8_t t = 0; t < 14; t++) {
          const uint16_t value = t % 2 == 0 ? plan.sleep() : plan.wake();
          if (!this->deaf_now)
            this->write(this->times[t], value);
          if (!plan.on_time(t, value))
            this->tell_time(plan, t);
        }
      } else if (step == Step::READ_MASK) {
        this->tell_mask(plan);
      } else if (step == Step::READ_TIMES) {
        for (uint8_t t = 0; t < 14; t++)
          this->tell_time(plan, t);
      }
      if (step != Step::NONE)
        last = step;
    }
    return last;
  }
};

static void sleep_schedule() {
  using Step = SleepPlan::Step;
  uint32_t now = 0xFFFFF000;
  SleepBoard board;
  SleepPlan plan;
  CHECK(!plan.set_on(true) && !plan.set_time(true, 60));  // nothing is known yet

  board.set(0, 0, 0);
  board.report(plan);
  CHECK(!plan.on() && plan.set_on(true) && plan.on());  // 0:00 to 0:00 becomes 22:00 to 7:00
  CHECK(board.run(plan, now) == Step::DONE && board.mask == 0x7F);
  CHECK(board.times[12] == 1320 && board.times[13] == 420 && !board.ever_endless);

  // Both ends to 9:00 before the first answer: the second is refused, the first carried out.
  CHECK(plan.set_time(false, 540) && !plan.set_time(true, 540));
  CHECK(board.run(plan, now) == Step::DONE && board.times[0] == 540 && board.times[1] == 420);

  // Weekend times set by another app are replaced on every day at once.
  board.times[0] = 100, board.times[13] = 555;
  board.report(plan);
  CHECK(plan.set_time(true, 430));
  CHECK(board.run(plan, now) == Step::DONE);
  for (int day = 0; day < 7; day++)
    CHECK(board.times[day * 2] == 100 && board.times[day * 2 + 1] == 430);
  CHECK(!board.ever_endless);

  // Any single message may get lost. Monday used to wake up at the hour everyone now falls asleep:
  // with the schedule still on, that day would never end.
  for (int lost = 0; lost < 34; lost++) {
    board.set(1320, 420, 0x7F);
    board.times[3] = 540;
    board.lose = board.lose_until = -1;
    board.report(plan);
    board.messages = 0, board.lose = lost;
    CHECK(plan.set_time(false, 540));
    CHECK(board.run(plan, now) == Step::DONE && board.mask == 0x7F && !board.ever_endless);
    for (int day = 0; day < 7; day++)
      CHECK(board.times[day * 2] == 540 && board.times[day * 2 + 1] == 420);
  }

  // The times arrive nowhere and cannot be read back, but are repeated all the same: not good enough.
  board.set(1320, 420, 0x7F);
  board.lose = board.lose_until = -1;
  board.report(plan);
  board.deaf = 1;
  CHECK(plan.set_time(false, 540));
  CHECK(board.run(plan, now) == Step::DONE && board.times[0] == 540 && board.times[12] == 540);

  // The mainboard repeats what it is sent but stores nothing. Give up, and claim nothing.
  board.set(1320, 420, 0x7F);
  board.lose = -1;
  board.report(plan);
  board.messages = 0, board.lose = 0, board.lose_until = 1000000;
  CHECK(plan.set_time(false, 480));
  CHECK(board.run(plan, now) == Step::FAILED && !plan.editing() && !plan.on_known() && !board.ever_endless);
  board.lose = board.lose_until = -1;  // it answers again: show what is really set, not what we wished
  board.report(plan);
  CHECK(plan.on() && plan.sleep() == 1320);

  // Switching off always works: before anything is known, and while a change is still under way.
  SleepPlan fresh;
  board.set(1320, 420, 0x7F);
  board.lose = board.lose_until = -1;
  CHECK(fresh.set_on(false) && board.run(fresh, now) == Step::DONE && board.mask == 0 && board.times[0] == 1320);
  board.set(1320, 420, 0);
  board.report(plan);
  CHECK(plan.set_on(true));
  for (int i = 0; i < 24; i++, now += 250) {  // some way into the change, nothing is known of the times
    if (plan.tick(now, false) == Step::READ_MASK)
      board.tell_mask(plan);
  }
  CHECK(plan.set_time(true, 430) && plan.set_on(false) && !plan.on());
  CHECK(board.run(plan, now) == Step::DONE && board.mask == 0 && board.times[1] == 430);

  // One garbled answer must not end up in the schedule when the owner changes the other half.
  board.set(1320, 420, 0x7F);
  board.report(plan);
  CHECK(!plan.on_time(0, 0) && !plan.on_mask(0) && plan.sleep() == 1320 && plan.on());
  CHECK(!plan.on_time(3, 1320) && plan.tick(now, true) == Step::NONE);  // nor switch off a day that is fine
  CHECK(plan.set_time(true, 390) && board.run(plan, now) == Step::DONE);
  CHECK(board.times[0] == 1320 && board.times[1] == 390 && board.mask == 0x7F);

  // Another app switched on a Wednesday that never ends: only that day is switched off again.
  board.set(1320, 420, 0x3F);
  board.times[6] = board.times[7] = 480;
  board.report(plan);
  CHECK(plan.tick(now, false) == Step::NONE);  // never in the middle of something else
  board.messages = 0, board.lose = 0;            // the first attempt fails
  CHECK(board.run(plan, now, true) == Step::DONE && board.mask == (0x3F & ~(1 << 3)));
  CHECK(plan.on() && plan.sleep() == 1320 && board.times[6] == 480);
}

// Three cycles recorded on a real robot, in seconds: when the motor stopped and went on, and when the magnet at
// the waste position and the one at home were read.
static void globe() {
  struct Recording {
    double turned, back, waste, waste_again, phase4, home, level, settle, done;
  };
  constexpr Recording CYCLES[] = {{52.4, 54.7, 51.0, 56.4, 59.8, 105.0, 114.4, 116.5, 124.1},
                                  {52.7, 54.7, 51.1, 57.0, 60.1, 105.8, 114.6, 116.6, 124.2},
                                  {52.6, 54.6, 50.8, 56.3, 60.0, 104.9, 114.1, 116.1, 123.7}};
  const auto ms = [](double seconds) { return static_cast<uint32_t>(100000 + seconds * 1000); };
  for (const auto &c : CYCLES) {
    GlobeTracker globe;
    CHECK(std::isnan(globe.position(ms(-9))));
    globe.on_sub_status(1, ms(-8));
    globe.on_phase(1, ms(-8));
    CHECK(globe.position(ms(-1)) == 0 && !globe.turning());
    globe.on_sub_status(3, ms(0));
    globe.on_phase(2, ms(0));
    globe.on_magnet(30, ms(0.2));
    CHECK(std::fabs(globe.position(ms(10)) + 35.4f) < 0.1f);
    globe.on_magnet(49, ms(20));
    // At the magnets it is where it should be without any help, so nothing jumps.
    CHECK(std::fabs(globe.position(ms(c.waste)) + 180) < 4);
    globe.on_magnet(70, ms(c.waste));
    globe.on_sub_status(12, ms(c.turned));
    const float over = globe.position(ms(c.turned));
    CHECK(over < -180 && over > -192 && globe.position(ms(c.back)) == over);
    globe.on_sub_status(3, ms(c.back));
    globe.on_phase(3, ms(c.back));
    CHECK(std::fabs(globe.position(ms(c.waste_again)) + 180) < 4);
    globe.on_magnet(72, ms(c.waste_again));
    globe.on_phase(4, ms(c.phase4));
    CHECK(std::fabs(globe.position(ms(c.home)) + 6) < 5);
    globe.on_magnet(33, ms(c.home));
    globe.on_sub_status(12, ms(c.level));
    CHECK(globe.position(ms(c.level)) > 20 && globe.position(ms(c.level)) < 32);
    globe.on_sub_status(3, ms(c.settle));
    globe.on_phase(5, ms(c.settle));
    globe.on_sub_status(12, ms(c.done));
    CHECK(std::fabs(globe.position(ms(c.done))) < 4);
    globe.on_sub_status(1, ms(c.done + 2));
    globe.on_phase(1, ms(c.done + 2));
    CHECK(globe.position(ms(c.done + 3)) == 0);
  }

  // A cat stops it, for as long as it likes.
  GlobeTracker globe;
  globe.on_sub_status(1, 0);
  globe.on_phase(1, 0);
  globe.on_sub_status(3, 1000);
  globe.on_phase(2, 1000);
  globe.on_sub_status(4, 11000);
  CHECK(std::fabs(globe.position(600000) + 35.4f) < 0.1f && !globe.turning());
  globe.on_sub_status(3, 600000);
  CHECK(std::fabs(globe.position(610000) + 70.8f) < 0.1f);
  // Another register's value in the middle of nowhere is not the magnet, so it is asked again.
  CHECK(globe.on_magnet(78, 610000));
  CHECK(globe.on_magnet(20, 610000));
  CHECK(!globe.on_magnet(49, 610000));
  CHECK(std::fabs(globe.position(610000) + 70.8f) < 0.1f);
  // Seen twice in a row it is: we were the ones who had lost our way.
  CHECK(globe.on_magnet(28, 611000));
  CHECK(globe.position(611000) < -70);
  CHECK(!globe.on_magnet(28, 611200));
  CHECK(globe.position(611200) == GlobeTracker::HOME_MAGNET);
  // Emptying goes the other way round.
  GlobeTracker emptying;
  emptying.on_sub_status(1, 0);
  emptying.on_phase(1, 0);
  emptying.on_phase(6, 0);
  emptying.on_sub_status(3, 0);
  CHECK(std::fabs(emptying.position(30000) - 106.2f) < 0.1f);
  emptying.on_phase(7, 30000);
  CHECK(std::fabs(emptying.position(50000) - 35.4f) < 0.1f);
  // Over-torque, twice recorded: seconds from the start to the last reading near the limit, the first after it, the
  // message, and going on, and how long it then still turned to -186.
  constexpr double STUCK[][5] = {{5.4, 6.5, 9.65, 11.65, 51.7}, {5.4, 6.4, 10.4, 12.2, 51.9}};
  for (const auto &[high, low, told, on, rest] : STUCK) {
    for (const bool noticed : {true, false}) {
      GlobeTracker stuck;
      stuck.on_sub_status(1, ms(-8));
      stuck.on_phase(1, ms(-8));
      stuck.on_sub_status(3, ms(0));
      stuck.on_phase(2, ms(0));
      stuck.on_motor_current(300, ms(high - 1));
      if (noticed) {
        stuck.on_motor_current(480, ms(high));
        CHECK(std::fabs(stuck.position(ms(high)) + high * 3.54) < 0.1);
        stuck.on_motor_current(83, ms(low));
        const float turned = stuck.position(ms(low));
        stuck.on_sub_status(3, ms(low + 0.5));  // it is asked every second
        CHECK(stuck.position(ms(low + 1)) > turned);  // on its way back, before the robot says so
        CHECK(!stuck.on_magnet(28, ms(told - 0.2)));
        CHECK(stuck.position(ms(told)) > -14);
      }
      stuck.on_sub_status(11, ms(told));
      stuck.on_sub_status(3, ms(told + 0.1));  // an older answer
      stuck.on_sub_status(11, ms(told + 0.3));
      const float start = stuck.position(ms(on));
      CHECK(std::fabs(start - (-186 + rest * 3.54)) < 4 && !stuck.turning());
      stuck.on_sub_status(3, ms(on));
      CHECK(std::fabs(stuck.position(ms(on + rest)) + 186) < 4);
    }
  }
  // A cat steps in while it turns back.
  GlobeTracker both;
  both.on_sub_status(1, 0);
  both.on_phase(1, 0);
  both.on_sub_status(3, 0);
  both.on_phase(2, 0);
  both.on_motor_current(480, 10000);
  both.on_motor_current(90, 11000);
  both.on_sub_status(4, 12000);
  CHECK(std::fabs(both.position(90000) + 28.3f) < 0.1f);
  // A strange reading without the message changes nothing for long.
  GlobeTracker fine;
  fine.on_sub_status(1, 0);
  fine.on_phase(1, 0);
  fine.on_sub_status(3, 0);
  fine.on_phase(2, 0);
  fine.on_motor_current(718, 10000);
  fine.on_motor_current(0, 11000);
  CHECK(fine.position(12000) > -30);
  CHECK(std::fabs(fine.position(20000) + 70.8f) < 0.1f);
  // Restarted in the middle of a cycle: unknown until the first magnet.
  GlobeTracker restarted;
  restarted.on_phase(4, 0);
  restarted.on_sub_status(3, 0);
  CHECK(std::isnan(restarted.position(5000)));
  CHECK(restarted.on_magnet(28, 19800) && std::isnan(restarted.position(19800)));
  CHECK(!restarted.on_magnet(28, 20000));
  CHECK(std::fabs(restarted.position(22000) - 1.08f) < 0.01f);
}

static void piles() {
  WastePiles piles;
  CHECK(!piles.on_pile(0x0146) && !piles.on_pile(0x0263));
  CHECK(piles.on_pile(0x0347));
  CHECK(piles.memory().percent[0] == 70 && piles.memory().percent[1] == 99 && piles.memory().percent[2] == 71);
  // Lost ones: the old three stay, because half a measurement is none.
  CHECK(!piles.on_pile(0x0110) && !piles.on_pile(0x0311));
  CHECK(!piles.on_pile(0x0212) && !piles.on_pile(0x0313));
  CHECK(piles.memory().percent[0] == 70 && piles.memory().percent[2] == 71);
  CHECK(!piles.on_pile(0x0000) && !piles.on_pile(0x0410) && !piles.on_pile(0x01FF));
  CHECK(!piles.on_pile(0x0101) && !piles.on_pile(0x0202) && piles.on_pile(0x0303));
  CHECK(piles.memory().percent[2] == 3);
}

// The mainboard as ScaleZero meets it: says that it zeroes, takes a moment, and answers one question at a time.
struct Scale {
  uint16_t factor{1953}, point{1200}, next_point{1200};
  uint32_t busy_until{0};
  int asked{0};

  void zero(ScaleZero &zero, uint32_t now, uint16_t to, uint32_t takes = 1200) {
    zero.on_zeroing(now);
    this->next_point = to;
    this->busy_until = now + takes;
  }
  // Runs for a while and returns how often there was something to tell.
  int run(ScaleZero &zero, uint32_t &now, uint32_t ms, int garble = -1) {
    int told = 0;
    for (const uint32_t end = now + ms; now != end; now += 50) {
      if (now >= this->busy_until)
        this->point = this->next_point;
      const ScaleZero::Ask ask = zero.next(now);
      if (ask == ScaleZero::Ask::NOTHING)
        continue;
      const bool spoiled = garble >= 0 && this->asked++ % 3 == garble;
      if (ask == ScaleZero::Ask::READY)
        zero.on_ready(now >= this->busy_until, now);
      else if (zero.on_answer(spoiled ? 90 : ask == ScaleZero::Ask::FACTOR ? this->factor : this->point))
        told++;
    }
    return told;
  }
};

static void scale_zero() {
  ScaleZero zero;
  Scale scale;
  uint32_t t = 0xFFFFF000;  // also proves that the clock may wrap
  CHECK(scale.run(zero, t, 10 * SEC) == 1);  // where it stands after a start
  CHECK(std::fabs(zero.grams() - 1200 * 8.8587f) < 1.0f);
  const float before = zero.grams();
  CHECK(scale.run(zero, t, 10 * MIN) == 0);  // nothing happened, nothing to tell

  // A cat left 44 g: five counts more at the next zero.
  scale.zero(zero, t, 1205);
  CHECK(scale.run(zero, t, 6 * SEC) == 1);
  CHECK(std::fabs(zero.grams() - before - 44.3f) < 0.1f);
  // Zeroed again at the same place: that is a measurement too, told once.
  scale.zero(zero, t, 1205);
  CHECK(scale.run(zero, t, 5 * MIN) == 1);

  // While a cat sits on it the mainboard waits, and the old zero must not pass for the new one.
  scale.zero(zero, t, 1210, 40 * SEC);
  CHECK(scale.run(zero, t, 39 * SEC) == 0);
  CHECK(scale.run(zero, t, 5 * SEC) == 1);

  // The message got lost: noticed within a minute or so.
  scale.point = scale.next_point = 1216;
  CHECK(scale.run(zero, t, 65 * SEC) == 1);

  // One answer in three belongs to another question and never gets through.
  for (int garble = 0; garble < 3; garble++) {
    ScaleZero other;
    Scale noisy;
    noisy.run(other, t, 30 * SEC, garble);
    for (uint16_t to = 1201; to < 1230; to++) {
      noisy.zero(other, t, to);
      CHECK(noisy.run(other, t, 20 * SEC, garble) == 1);
      CHECK(std::fabs(other.grams() - to * 8.8587f) < 1.0f);
    }
  }

  // A mainboard that does not know the question is asked once a minute, no more.
  ScaleZero unknown;
  int asked = 0;
  for (const uint32_t end = t + 60 * MIN; t != end; t += 50) {
    if (unknown.next(t) != ScaleZero::Ask::NOTHING) {
      asked++;
      CHECK(!unknown.on_answer(0));
    }
  }
  CHECK(asked < 95);
}

static void recovery() {
  CHECK(!offline_restart_due(29 * MIN, true) && offline_restart_due(30 * MIN, true));
  // The first restart did not help: Home Assistant itself is down, so do not keep restarting.
  CHECK(!offline_restart_due(179 * MIN, false) && offline_restart_due(180 * MIN, false));
  // What postpones a restart ends by itself: a visit after an hour, a cycle after ten minutes.
  VisitTracker visit;
  visit.on_weight_sensor(true, 0);
  CHECK(visit.in_progress(59 * MIN) && !visit.in_progress(60 * MIN));
}

int main() {
  readings();
  visits();
  visit_queue();
  cycles();
  overdue();
  hopper();
  drawer();
  globe();
  piles();
  scale_zero();
  commands();
  sleep_schedule();
  recovery();
  std::printf(failures == 0 ? "ok\n" : "%d checks failed\n", failures);
  return failures == 0 ? 0 : 1;
}
