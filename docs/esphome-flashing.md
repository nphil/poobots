# Flashing Custom ESPHome Firmware (`esphome-litter-robot`)

Phase 2 replaces the Litter-Robot 4's stock ESP32 firmware with open-source **ESPHome** firmware ([Joseph DiGiovanni's `esphome-litter-robot`](https://codeberg.org/Joseph-DiGiovanni/esphome-litter-robot) or the [`davidcoulson/esphome-litter-robot`](https://github.com/davidcoulson/esphome-litter-robot) fork).

The ESP32 still talks over UART to the factory PIC/STM32 mainboard, so physical cat-safety interlocks (anti-pinch, weight/curtain cutoffs, motor limits) remain enforced by the mainboard. Because `custom:poobot-card` and the dashboard examples already support `preset: esphome`, migrating after flashing is a drop-in swap.

## Two Flashing Paths

- **Option A — Zero-Disassembly Wireless OTA (Recommended if already on local MQTT / `whiskerless`):**
  No screwdriver, no soldering, no `ESP-Prog-2`, and still captures a **double-verified 8 MiB stock flash backup** before flashing full ESPHome. Uses the stock firmware's local AWS IoT Jobs HTTPS OTA path + a minimal Stage 1 flash-dumper image.
  👉 See [**`docs/wireless-ota-re.md`**](wireless-ota-re.md) for the complete reverse-engineering findings, partition map, dead ends, and step-by-step wireless workflow.
- **Option B — Wired Serial Flashing (`ESP-Prog-2`):**
  Use the wired procedure below if you prefer direct USB-UART access, are recovering a bricked ESP32, or are opening the chassis anyway to add an I2C WasteSense sensor (`BME688`/`SGP41`).

> [!NOTE]
> **Hidden USB-A port:** The USB-A port under the top bezel is **5 V / 1 A (5 W max) power-only** with no data lines wired to the ESP32 — it cannot be used for serial flashing.

> [!CAUTION]
> Opening the chassis and erasing flash can void warranty and carry hardware risk if wired or powered improperly. **Always verify a double SHA-256 stock flash backup before erasing.**

---

## 1. Mainboard Revision Check (`LR4C` vs. `LR4S`)

Check your serial prefix and current firmware **before** ordering parts or opening the unit:

- **Firmware prerequisites before leaving stock ESP:**
  - `LR4C*`: Update stock firmware via the Whisker app to at least `1175.5021.292` (July 2024+) so the **LitterHopper** accessory is supported.
  - `LR4S*`: Verify PIC/ToF firmware is already current (e.g., `ESP: 1.4.4 / PIC: ...`). Once ESPHome replaces the ESP32 firmware, Whisker mainboard updates stop unless you restore the backup.
- **Note on reverting temporarily from `whiskerless`:** If any mainboard firmware update is needed before flashing ESPHome, hold **Connect** 3s → onboard once in the official Whisker app → run updates → re-verify backup.

---

## 2. Bill of Materials

### Core Flashing Kit
- **Espressif `ESP-Prog-2`** development/programmer board + USB-C cable (includes 6-pin 1.27 mm ribbon cable)
- **Fine fiberglass scratch brush** (or clean razor blade) to gently clear conformal coating off the `J3` programming pads
- **Phillips-head screwdriver**

### Serial-Specific Header / Clip
- **For `LR4S*` boards (recommended solderless option):**
  - **2.54 mm (0.1") single-row 5-pin pogo/test clip** (solderless), *or* a 5-pin 2.54 mm header + female-to-female jumper wires
- **For `LR4C*` boards:**
  - **1.27 mm (0.05") 2×3 6-pin surface-mount header** + fine-tip soldering iron (pin 1 = pink ribbon wire; 3.3V pad isn't wired on `LR4C`)

### Optional Hardware Add-Ons (Supported Out of the Box)
- **WasteSense odor classification (poop vs. pee):** Bosch **BME688** breakout + optional Sensirion **SGP41** (daisy-chained via STEMMA QT / Qwiic onto the shared `GPIO13`/`GPIO14` I2C bus on `J5` + 3.3V/GND on `J7`)
- **Per-cat identification even when weights match:** Any lightweight **BLE iBeacon / collar tag** (`davidcoulson/esphome-litter-robot` `cat_tracker` tracks tag RSSI inside the globe during a visit)

---

## 3. Critical Power & Wiring Safety (`J3` + `VPROG`)

1. Power off the Litter-Robot 4, unplug wall power, remove bonnet and globe, and expose the mainboard following Whisker's laser-board replacement teardown guide.
2. Gently remove conformal coating from **`J3`** (next to the ESP32 module; 6 SMD pads on `LR4C`, 5 through-hole pads on `LR4S`). Avoid nicking adjacent traces.
3. **Choose ONE power source — NEVER tie two supplies together:**
   - **Recommended (powered by Litter-Robot):** Re-seat the mainboard, plug the robot's power cable in, and **REMOVE the `VPROG` jumper (do NOT connect 3.3V)** on `ESP-Prog-2`.
   - **Bench-only (outside the robot):** Remove the board completely, set `ESP-Prog-2` `VPROG` to `3.3V`, and wire to the square 3.3V pad on `J7`. Double-check polarity before plugging USB-C in.

---

## 4. Mandatory Double-Read Stock Backup (`esptool`)

Identify your serial port (`/dev/ttyACM*` on Linux, `/dev/cu.usbserial-*` on macOS, `COM*` on Windows) and confirm chip communication:

```bash
esptool --port /dev/ttyACM0 flash-id
```

Read the **entire** flash twice and verify the SHA-256 checksums match **byte-for-byte** before touching `erase_flash`:

```bash
esptool --port /dev/ttyACM0 --baud 921600 read_flash 0x0 ALL lr4_stock_backup_1.bin
esptool --port /dev/ttyACM0 --baud 921600 read_flash 0x0 ALL lr4_stock_backup_2.bin
sha256sum lr4_stock_backup_1.bin lr4_stock_backup_2.bin
```

If hashes differ (or you see corrupt packets), drop baud rate to `--baud 460800` or `--baud 115200` and repeat until both reads match. Store `lr4_stock_backup_1.bin` **offline and privately** — it contains your factory AWS device key and Wi-Fi credentials.

---

## 5. Flash Custom ESPHome Firmware

1. Obtain the **factory `.bin`** (`firmware.factory.bin`, **never** `.ota` for an initial USB flash):
   - Precompiled from the [`esphome-litter-robot` releases](https://codeberg.org/Joseph-DiGiovanni/esphome-litter-robot/releases?q=LR4%2F), *or*
   - Compiled directly in Home Assistant ESPHome Device Builder (**Install → Manual download → Factory format**) using `litter-robot4.yaml` (or `litter-robot4-waste-sense.yaml`).
2. Erase and write from offset `0x0`:

```bash
esptool --port /dev/ttyACM0 --baud 921600 erase_flash
esptool --port /dev/ttyACM0 --baud 921600 write_flash 0x0 firmware.factory.bin
```

3. Unplug `ESP-Prog-2`, insulate/remove solderless clip, reassemble globe & bonnet, and power on.

### Restoring Stock Firmware Anytime

```bash
esptool --port /dev/ttyACM0 --baud 921600 write_flash 0x0 lr4_stock_backup_1.bin
```

---

## 6. Post-Flash Home Assistant Setup & Drop-In Migration

1. Join the robot's initial captive portal hotspot (`litter-robot4-XXXXXX`) and configure your Wi-Fi network.
2. **Adopt** the auto-discovered node in **ESPHome Device Builder**, then immediately secure its API Noise key, OTA password, AP fallback password, and web UI password via `secrets.yaml` (never leave the shared default password exposed on your LAN).
3. Enable desired ESPHome packages in the adopted YAML:
   - `packages/litter-robot4/hopper.yaml` (LitterHopper)
   - `packages/litter-robot4/smart-detection.yaml` (weight + curtain dual confirmation)
   - `packages/litter-robot4/auto-cycle.yaml` (pause automatic post-visit cycling)
   - `packages/litter-robot4/maintenance.yaml` (`Days Until Drawer Full`, `Filter Due`, `Needs Attention`)
   - `packages/litter-robot4/waste-sense.yaml` + `cat_tracker` (if WasteSense / BLE collar tags added)
4. **Update your Dashboard & Notifications cleanly (zero card rewrite):**
   - Switch `custom:poobot-card` in your HA dashboard from `preset: whiskerless` to `preset: esphome` with the new ESPHome `device_id` (see [`examples/dashboard-esphome.yaml`](../examples/dashboard-esphome.yaml)).
   - Point any cat-attribution helpers/notifications from `whiskerless` events to the native ESPHome `cat_tracker` / alert entities, then run an orphaned-statistics audit after removing the retired `whiskerless` config entry.
