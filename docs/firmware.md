# The Poobots ESPHome firmware

Runs on the robot's ESP32 Wi-Fi module and talks to the mainboard over its normal serial protocol. The mainboard keeps every safety stop (pinch, weight, entrance sensor, motor current) and is never reprogrammed.

## Parts

| Path | What it is |
|---|---|
| `esphome/stage2/poobot-base.yaml` | The whole robot, no secrets. Start here |
| `esphome/stage2/poobot-ble-proxy.yaml` | Optional Bluetooth proxy with memory and connection counters |
| `esphome/stage2/poobot-improv.yaml` | Ready-made image for people without ESPHome Device Builder |
| `esphome/components/poobot_lr4/` | Our component. All decisions are in `poobot_logic.h`, plain C++ that is tested on a PC |
| `esphome/stage1/` | The bootstrap that makes the verified backup during a wireless install |

The serial driver, smart cat detection, automatic cycle switch and cat tracker come from [`esphome-litter-robot`](https://codeberg.org/Joseph-DiGiovanni/esphome-litter-robot), pinned to `LR4/2026.11.0`.

## What `poobot_lr4` does

- **Readings.** Reads 22 hardware registers every 30 seconds, one at a time and slower than the answer timeout, so a button press never waits behind them. While the globe moves, or a cat is on the scale, the ones that matter are read every second. The mainboard sometimes answers with another register's value, so impossible values are dropped, and a number that something important hangs on (cycle counter, sleep hours, asleep or not, cycles since the drawer was full) must come twice in a row.
- **Visits.** A visit starts when a sensor sees a cat and ends 30 seconds after both are clear and the scale is empty. It counts when something heavy came in through the entrance and stayed for 15 seconds, when the robot itself reported a cat, or when the scale weighed it. A cat that hops in and out within seconds does not count, the robot ignores that too, and neither does fresh litter. The heaviest weight is kept. A cat that came in during a cycle has no weight: the mainboard keeps it to itself. `Last Visit` changes last, so automations can trigger on it and read the weight and length.
- **No visit gets lost.** Up to 32 finished visits wait in flash until Home Assistant is connected and are then reported one by one, ten seconds apart, each with its own time. They leave the queue when Home Assistant has stayed connected for another two and a half minutes, because a connection that broke silently is only noticed then; otherwise they are told again with the same times, which is why an automation should only act on a visit later than the last one it handled ([`examples/cat_visits.yaml`](../examples/cat_visits.yaml) does). A visit made before the module knew the time is dated from its uptime, also across restarts.
- **Real cats are always cleaned up after.** Upstream's Smart Cat Detection cancels a clean cycle unless both sensors saw the cat at the same moment. `on_cat_confirmed` tells it about every cat that counts as a visit, so the two can never disagree.
- **Cleans up after visits the robot forgot.** While the robot plans to clean, it says "Cat detected". When it says Ready although the box was used, it has forgotten the visit: a cat came in while the globe was already on its way back, the power failed, or Auto Cycle was off. The firmware then starts one cycle after the usual wait, and once more if that did not work. Only with Auto Cycle on, not while sleeping, with the same checks as every command, and never after someone pressed a button, cancelled the countdown with Reset, took off the bonnet or a cycle broke off.
- **Cycles.** Length, highest motor current and result: `Completed`, `Completed after pause` or `Stopped early`. A cycle counts as completed only when the globe reported that it emptied (phase 3). The status alone proves nothing: the mainboard repeats a start command back even when it refuses it.
- **Cleaning Overdue.** On when the box was not cleaned within the clean cycle delay plus 10 minutes after a visit. Also when the robot itself is stuck: the globe stands still in the middle of a cycle for 10 minutes without a cat coming or going, or the robot says "Cat detected" long after the last sign of one, as with something in the entrance. Whatever moves in the entrance restarts the wait, as it restarts the robot's own countdown, but for no more than 45 minutes. The wait goes on across restarts and pauses while the robot sleeps. The alarm ends as soon as the globe has emptied after the last cat left. With Auto Cycle off it stays silent, but the visit is remembered: switched on again, the robot cleans after the usual wait.
- **Needs Cleaning.** On from the end of a visit until the globe has emptied after it. It survives restarts, as do `Last Visit`, `Last Cycle` and their details, so an update never turns them into "unknown".
- **Globe Position.** Where the globe is, in degrees seen from the front: 0 at rest, below zero counterclockwise (cleaning, down to -186), above zero clockwise (emptying). Every step of the mainboard turns one way at a constant speed, and two magnets correct the sum. Sent once a second while it turns; unknown after a restart in the middle of a cycle until a magnet passes. When over-torque makes the globe turn back for four seconds, the position turns back too: the motor current gives it away before the mainboard says so. The card draws the globe from it. The table is in [`stm32h563-re.md`](stm32h563-re.md), section 5.
- **Hopper.** During each dispense the mainboard sends a fill reading: about 85 to 97 with litter, 72 or less when empty. Two readings are averaged. In between, or when the readings stop coming, the litter bed decides: four dispenses together must raise it. Lifting the hopper off starts afresh. `Hopper Level` is the averaged reading in percent. It says how sure the robot is that there is litter, not how full the hopper is: it stays high until the last one or two dispenses, then drops below 40%.
- **Drawer.** The level is the average of three piles, but the robot calls the drawer full when the highest one passes 140 mm. `Drawer Highest Pile` shows that one, full at 100%. `Waste Pile Left`, `Middle` and `Right` show all three, seen from the front. The mainboard tells them once, right after it has measured the drawer during a clean, so they are kept in flash and stay as they are when the drawer is emptied, until the next clean. The forecast sets the cycles since the drawer was emptied against its level and expects it full at 82%, seen at 74% and at 90%: one lump can end it sooner. Days need a day of history.
- **A full drawer** gets two more cycles after the one that found it full. Only cycles that measure a pile above the line count: when the heap sinks or is levelled, the robot still calls the drawer full, down to a level of 75%, but goes on cleaning. From then on the robot ignores every cat and keeps saying Ready. The firmware then does not clean either, because the drawer would overflow, but `Cleaning Overdue` tells about every used box. Reset, pressed once or twice after emptying the drawer, makes the robot go on, and the firmware cleans up what was ignored after the usual wait.
- **Clock.** Sets the robot's clock as soon as Home Assistant sends the time, then daily, after a power-up and when daylight saving changes, and repeats it until the mainboard has confirmed every part. The sleep schedule depends on it.
- **Sleep.** One schedule for every day. Equal start and end times mean "always asleep" to the mainboard: it would never clean again. So they are refused. A change first switches the schedule off, then writes and reads back all fourteen times, and only then switches it on again, which takes about 15 seconds. A day that never ends, set by another app, is switched off.
- **Refuses** Dispense Litter and Tare Scale unless the robot is Ready and still, the scale shows less than 1.5 lb, nothing has been on it or at the entrance for 30 seconds, and all three entrance lasers see the far side. It asks the mainboard for all of that first; no answer means no. The command then goes out at once: if anything else is waiting for the mainboard, it asks again. A cycle the firmware starts by itself passes the same checks.

## When something goes wrong

| What | What it does |
|---|---|
| A message from the mainboard got lost | Every status change is read again after 3 seconds, a status other than Ready every 3 minutes, everything every 10 idle minutes |
| "The cat left" got lost | The scale and the lasers are read every second during a visit. Ten readings in a row that show nobody count more than the lost message |
| The entrance sensor hangs | The visit ends 15 minutes after the last sign of a cat, so it counts and the alarm can come. While the robot is Ready, the sensor is cleared after 5 minutes |
| The robot says "Cat detected" again right after a Reset | It is believed, so Smart Cat Detection does not press Reset over and over |
| The Wi-Fi module restarts while a cat is inside, or just after | The box counts as used, so it is cleaned or the alarm comes |
| The power fails in the middle of a cycle | The robot's counter has already gone up, but only seeing the globe empty counts as clean |
| The mainboard stops answering for 90 seconds | `Mainboard Link` turns off, and the card stops showing the last known state as if it were true |
| Home Assistant or Wi-Fi is away | The robot keeps cleaning by itself. The Wi-Fi module restarts once after 30 minutes, then every 3 hours, never during a visit or a cycle |

A restart of the Wi-Fi module never touches the mainboard: cleaning, lights and safety stops go on.

## Entities most people never need

They exist but start disabled: raw sensors, addresses, counters, Factory Reset, Debug Mode, Safe Mode. Enable them on the device page.

## Build and update

In ESPHome Device Builder, a robot's configuration is only its name and secrets plus the packages; `poobot-base.yaml` starts with a complete example. Pin `ref:` to a release tag and change it to update.

From a checkout, `tests/firmware/poobot-ci.yaml` compiles everything with the local component. `tests/test_firmware_logic.py` tests the decisions, and lets the whole component live with a pretend robot (`tests/firmware/sim/`): months of cats, lost and garbled messages, power cuts, outages and hung sensors. It fails when a used box stays dirty without an alarm, when an alarm comes for nothing, when anything moves with a cat near, when Home Assistant does not hear of every visit exactly once, or when the globe is somewhere else than `Globe Position` says. The pretend robot follows recordings of a real one; keep it that way.

```bash
pytest tests/test_firmware_logic.py
esphome compile tests/firmware/poobot-ci.yaml
```

For more lives, or to follow one event by event:

```bash
python tests/firmware/sim/many_lives.py 200 1      # 200 robots for a month, 1 message in 1000 spoiled
```
