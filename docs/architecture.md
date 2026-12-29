# How the parts fit together

## Inside the robot

The Litter-Robot 4 has two processors:

- **Mainboard** (PIC on older units, STM32H563 on `LR4S`): motors, scale, entrance and drawer lasers, buttons, lights, and every cat-safety stop. Nothing in this project ever writes its firmware.
- **ESP32**: Wi-Fi, Bluetooth and the link to the outside. It exchanges 7-byte register messages with the mainboard over a serial line. Stock firmware passes them to Whisker's cloud over MQTT; the Poobots firmware turns them into Home Assistant entities.

## Two modes, one integration

```mermaid
flowchart LR
    subgraph Robot
        MB[Mainboard] <-->|registers| ESP[ESP32]
    end
    ESP <-->|stock firmware: MQTT over TLS, port 8883| Hub[Poobots integration]
    ESP <-->|Poobots firmware: ESPHome API| EH[ESPHome integration]
    Hub --> Card[Poobot card]
    EH --> Card
    Hub -.->|serves the card, support reports| Card
```

**Stock firmware.** The integration contains its own small MQTT broker (`mqtt_server.py`), so no Mosquitto is needed.

- The robot accepts only a server certificate that chains to Amazon Root CA 1, and only port 8883. `certs.py` and `acme.py` obtain one through the relay, AWS or by hand, check the chain by signature against the pinned root, and renew it.
- Each robot gets its own client certificate from a private 25-year device CA kept in Home Assistant's storage, with a mirror copy (`poobots.certs_identity`). Losing that CA would orphan paired robots, so a damaged one stops setup instead of being replaced.
- `ble_provisioning.py` pairs over Bluetooth through Home Assistant's own adapters and proxies: Wi-Fi details, broker name, certificates.
- `protocol.py` decodes state and builds commands. Writes go through an allowlist of registers and value ranges; the opcodes that could touch firmware (`0xA3`, `0xA4`, `0xAC`, `0xAD`) are always refused.

**ESPHome firmware.** Entities come from Home Assistant's ESPHome integration. Poobots, set up as **ESPHome only**, serves the card and support reports and opens no port. See [firmware.md](firmware.md).

## The wireless upgrade

`ota_manager.py` moves an `LR4S` on stock `ESP 1.4.4` to ESPHome in resumable steps: check the robot and that it is idle with no cat, send the Stage 1 bootstrap over the stock update channel, audit the flash, read all 8 MB twice and compare, and only then unlock Stage 2. The original firmware stays in the other slot until Stage 2 is written. Background: [wireless-ota-re.md](wireless-ota-re.md).

## Which cat was it, and alerts

The robot reports weights, not cats, and its scale is off by up to a pound when a cat leans on the rim. So the integration looks while the cat is inside, in the way its owner chose, and keeps a diary:

```mermaid
flowchart LR
    Robot[The robot's entities] --> W[watcher.py: visits, and who is inside]
    See[KibbleOS, an AI entity or a sensor] --> W
    W --> D[diary.py: stored visits]
    D -->|websocket, as it happens| Card[Poobot card]
    D --> E[Entities of each cat, and the Visit event]
    Card -->|a corrected name| D
    A[Your automation: poobots.name_visit] --> D
```

This is decided in one place, once, and told to everybody. The card never works it out from the recorder's history when there is a diary: history lags behind by some seconds, and an answer read too early would stay on the screen. Details: [visits.md](visits.md). [`examples/alerts.yaml`](../examples/alerts.yaml) covers the alerts worth a phone notification.

## Pairing without the integration

`scripts/provision_via_proxy.py` pairs a stock robot from a command line through one ESPHome Bluetooth proxy, for use with [`whiskerless`](https://github.com/SisyphusMD/whiskerless) and your own broker. A proxy serves one scanner at a time, so disable its entry in Home Assistant while the script runs and enable it again right after.
