<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/logo.svg" />
    <img alt="Poobots — Local Litter-Robot 4 Control" src="assets/logo.svg" width="680" />
  </picture>
</p>

<p align="center">
  <a href="https://github.com/nphil/poobots/releases"><img src="https://img.shields.io/github/v/release/nphil/poobots?color=22C55E&label=release" alt="Release" /></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2026.12%2B-41BDF5?logo=homeassistant&logoColor=white" alt="Home Assistant 2026.12+" />
  <img src="https://img.shields.io/badge/IoT%20Class-local__push-22C55E" alt="IoT Class local_push" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9" alt="MIT License" /></a>
</p>

Local control of the **Whisker Litter-Robot 4** in Home Assistant: no Whisker cloud, no extra MQTT broker, no screwdriver. One integration gives you Bluetooth pairing, an animated card, an optional wireless upgrade to open ESPHome firmware, and support reports with every private detail removed.

## Two ways to run the robot

| | Stock firmware | Poobots ESPHome firmware |
|---|---|---|
| **What changes** | Only where the robot connects: to Home Assistant instead of the cloud | The Wi-Fi module's software. The mainboard, which runs all cat-safety stops, is never touched |
| **Set up** | Pair over Bluetooth from Home Assistant, through your existing Bluetooth proxies | Wireless, guided, after a verified backup of the original firmware. `LR4S` serials on `ESP 1.4.4` only |
| **You get** | Status, levels, weights, cycles, lights, sleep, lock | All of that plus everything below |
| **Going back** | Hold **Connect** and set it up in the Whisker app | Restore the backup |

## What the ESPHome firmware adds

- **Every visit gets cleaned.** The robot itself forgets a cat that comes in while the globe is already on its way back, and everything in a power cut. The firmware then starts a cycle.
- **Missed cleaning alarm.** If a cat visits and the box is not cleaned in time, whatever the reason, `Cleaning Overdue` turns on.
- **Real visits.** One visit per cat with time, length and weight, even if the cat steps out and back in, weighs exactly the same twice, or comes while Home Assistant is down. A cat that only peeks in, or fresh litter, is no visit.
- **Tried out on a pretend robot.** Every change lives through months of simulated cats, power cuts, outages and lost messages before it reaches a real one.
- **An honest hopper.** Reads the robot's own fill gauge and says when the LitterHopper needs litter, without flapping on every noisy reading.
- **Drawer forecast.** Cycles and days until full, and the three heights at which the lasers see the waste. The highest one is what the robot goes by.
- **Cycle health.** Length, result and motor effort of every clean cycle. The integration remembers them and every fault for 60 days and warns when the same fault keeps coming back, also one the robot gets over by itself in two seconds; the card shows since when, and what helps.
- **Hidden hardware.** The USB-A port under the top cover, manual litter dispensing, scale zeroing, separate panel brightness for bright and dark rooms, live scale and globe position.
- **Safe commands.** Anything that moves litter or zeroes the scale is refused unless the robot is ready and no cat is near.
- **Smart cat detection, automatic cleaning on or off, sleep hours, a Bluetooth proxy** (optional).

## The card

`custom:poobot-card` is added to your dashboards by the integration. It finds the robot by itself:

```yaml
type: custom:poobot-card
```

The robot in the picture is yours: its globe turns exactly as the real one does, the litter leans and runs through the sieve, and the clumps drop into the drawer. Below it one line says what the robot is doing, and the one button that makes sense right now. Tap a level to empty the drawer or add litter, tap a cat to see how it has been using the box, open the camera in the robot's place, and find every setting behind the gear. See [docs/card.md](docs/card.md).

## Your cats, by name

Add your cats and, if you have one, a camera that sees the robot under **Settings > Devices & services > Poobots**. From then on every visit has a name, also with cats of the same weight:

- **Recognised where you want it.** By any AI model in Home Assistant that can look at pictures, for example a local one through Ollama; by [KibbleOS](https://github.com/nphil/kibble); by a sensor that already knows, such as Frigate's; or by an automation of yours. Without a camera the scale decides, when it can.
- **How each cat is doing.** Its week at a glance, compared with itself: as usual, more often, less often, or not for too long. How long it stays, and its weight over time.
- **When something is wrong.** A cat that goes again and again, or not for a day, turns on its own sensor for your phone and stands on the card. With cats that can be an emergency.
- **Entities for your own automations.** Last visit, visits today, weight and the warning for every cat, and an event for every visit.
- **See for yourself.** A picture and a short video of every visit, cut to the litter box, for 14 days, if you like.
- **Private.** Everything stays in Home Assistant.

[docs/visits.md](docs/visits.md) explains all of it.

## Install

1. In the Home Assistant **Marketplace** (or HACS), add the custom repository `https://github.com/nphil/poobots` as an **Integration**, download it and restart.
2. **Settings > Devices & services > Add integration > Poobots.** Choose how to get the certificate the stock robot insists on (**Quick setup** is one tap), or **ESPHome only** if the robot already runs ESPHome.
3. Stock firmware: open **Configure > Pair a Litter-Robot 4**, hold **Connect** on the robot for 3 seconds and follow the steps.
4. Optional: **Configure > Upgrade to ESPHome wirelessly**. It checks the robot, saves and verifies a full backup, and only then lets you continue. Read [docs/esphome-flashing.md](docs/esphome-flashing.md) first.

5. **Add your cats and a camera** (see above).

Example dashboards and automations (a message for each visit, alerts on your phone when a cat or the robot needs you) are in [examples/](examples/).

## Problems

Use **Copy report** in the card's settings, or **Configure > Copy a support report**, and paste it into a [new issue](https://github.com/nphil/poobots/issues/new?template=bug_report.yml). Serials, addresses, Wi-Fi names, keys and host names are removed before you see it.

| What you see | What to do |
|---|---|
| The card says **Offline** | Check the robot has power and Wi-Fi. Turn it off and on with its Power button. Do not hold **Connect**: that erases its Wi-Fi details |
| **Port 8883 is already in use** | Another MQTT broker listens there. Move it: stock robots cannot use another port |
| A repair about the dashboard card | Your dashboards are in YAML mode. Follow the repair to add the card yourself |
| The drawer shows 0% after **Done, it is empty** | Normal. The robot measures the drawer again during the next cycle |

## Known limits

- The wireless upgrade is allowed only on hardware it was proven on: `LR4S`, `ESP 1.4.4`, 8 MB flash.
- The robot cannot be told what colour to light its front bar; the mainboard owns it.
- After switching the robot off from Home Assistant on stock firmware, it must be switched on by hand.

## Documentation

| | |
|---|---|
| [docs/integration.md](docs/integration.md) | Settings, entities, actions, limits, troubleshooting, removal |
| [docs/visits.md](docs/visits.md) | Cats, the camera, recognising who it was, and what you can build on it |
| [docs/health.md](docs/health.md) | When a cat or the robot needs you: what counts as unusual, and the sensors for it |
| [docs/card.md](docs/card.md) | Card options and how it finds entities |
| [docs/firmware.md](docs/firmware.md) | What the ESPHome firmware does, every entity, building and updating |
| [docs/esphome-flashing.md](docs/esphome-flashing.md) | Wireless and wired installation, going back to stock |
| [docs/architecture.md](docs/architecture.md) | How the parts fit together |
| [docs/protocol.md](docs/protocol.md) | Bluetooth, MQTT and mainboard protocol |
| [docs/wireless-ota-re.md](docs/wireless-ota-re.md), [docs/stm32h563-re.md](docs/stm32h563-re.md) | Reverse engineering of the Wi-Fi module and the mainboard |

No Whisker firmware, keys or telemetry are in this repository.

## Credits & License

- **MIT License** — see [`LICENSE`](LICENSE).
- The built card contains [Lit](https://lit.dev) (BSD-3-Clause, Google LLC) and [`lucent-ha`](https://github.com/nphil/lucent-ha) (MIT, with parts derived from Music Assistant under Apache-2.0, see its [notices](https://github.com/nphil/lucent-ha/blob/main/THIRD_PARTY_NOTICES.md)). Its second file for live video contains [`@scrypted/client`](https://github.com/koush/scrypted) (ISC) and [`engine.io-client`](https://github.com/socketio/socket.io) (MIT).
- Core protocol reverse engineering, PKI tooling, BLE Protocomm library, and Home Assistant integration by [`SisyphusMD/whiskerless`](https://github.com/SisyphusMD/whiskerless) (MIT License, Copyright (c) 2026 Cody Bryant).
- Custom ESPHome LR4 firmware schema & entity conventions aligned with Joseph DiGiovanni's `esphome-litter-robot` ([Codeberg](https://codeberg.org/Joseph-DiGiovanni/esphome-litter-robot)) and the [`davidcoulson/esphome-litter-robot`](https://github.com/davidcoulson/esphome-litter-robot) fork.
