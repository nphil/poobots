# Litter-Robot 4 (`LR4S`) STM32H563 Mainboard Firmware Analysis

Complete read-only reverse-engineering findings from our double-verified dump of the **`LR4S` STM32H563** mainboard microcontroller (`1024 KB` flash, build `May 20 2026 11:20:30`, firmware `10535.2560.4.4` / `2927.A00.4.4`, compiled with `gnu-tools-for-stm32 14.3.rel1`).

> [!IMPORTANT]
> All analysis was performed using **strictly read-only** ST AN3155 bootloader commands (`0x00`, `0x02`, `0x11`). **Never** erase, unprotect, or flash modified firmware onto the STM32 mainboard — it enforces all physical cat-safety interlocks (anti-pinch, weight/curtain pause, motor over-current cutoffs).

---

## 1. Zero-Disassembly Read-Only Dump Method

Using the ESP32 → STM32 wiring uncovered from stock `ESP 1.4.4` (`0x400dedb4` & `0x400e1d0c`):

| Signal | ESP32 Pin | Function |
|---|---|---|
| `UART1 TX / RX` | `GPIO19` / `GPIO5` | Normal runtime: `256000 8N1`; AN3155 bootloader: `115200 8E1` |
| STM32 Reset Driver | `GPIO16` | Active-HIGH (`1` holds STM32 `NRST` low; `0` releases reset) |
| STM32 `BOOT0` | `GPIO26` | `1` = ST System Memory ROM bootloader; `0` = normal flash boot |

### Verified Probe Results
- **ST AN2606 Chip ID (`0x02 0xFD`):** `0x0484` (**STM32H563 / STM32H573**, ARM Cortex-M33, 640 KB SRAM)
- **Bootloader Version (`0x00 0xFF`):** `0x40` (supported commands: `00 01 02 11 21 31 44 50 63 73`)
- **Flash Size (`0x08FFF80C`):** `1024 KB` (`1 MiB`)
- **Readout Protection:** **Open** — standard read-only `Read Memory (0x11 0xEE)` succeeded directly over UART1 at `7.8 KB/s`.
- **Flash Layout Verified:**
  - `0x08000000`–`0x0801E884` (`122.1 KB`): Complete application image (double-read SHA-256 verified bit-for-bit identical)
  - `0x0801E885`–`0x080FDFFF`: Erased (`0xFF`)
  - `0x080FE000`–`0x080FFFFF` (`8 KB`, final Bank 2 sector): Non-volatile settings, calibration, and odometers (`7,900` active bytes)

> [!NOTE]
> **Hardware Rollback Pitfall During Dumping:** When the STM32 exits bootloader and resets normally (`GPIO16=1 → GPIO26=0 → GPIO16=0`), the STM32 briefly power-cycles the ESP32 rail on startup. If a freshly OTA-flashed ESP32 dumper image has been running for `< 60 s` (`ESP_OTA_IMG_PENDING_VERIFY`), that power cycle triggers ESP32's automatic hardware rollback to the previous OTA slot. Wait `> 65 s` after flashing (or stream the dump before exiting bootloader).

---

## 2. STM32H563 Software & Hardware Architecture

- **RTOS:** FreeRTOS (`SVCall` `0x08019711`, `PendSV` `0x080196A1`, `SysTick` `0x08017E51`) running four application tasks:
  - `RobotTask` (core cycle state machine, motor control, safety interlocks)
  - `LaserConnection` (curtain & drawer ToF sensor polling)
  - `UsbDevNetwork` (STM32 Virtual COM Port CDC interface on `USB_DRD_FS`, IRQ 74)
  - `defaultTask`
- **Memory Map (`Reset_Handler` `0x0800FC71`):**
  - `.text` + `.rodata`: `0x08000000`–`0x0801DE20`
  - `.data` initializers: `0x0801DE20`–`0x0801E884` → copied to SRAM `0x20000000`–`0x20000A64`
  - `.bss`: SRAM `0x20000A80`–`0x2000AD48` (~`41.7 KB`)
  - `main()`: `0x0800EF54`
- **No Separate Laserboard MCU on `LR4S`:** Unlike older `LR4C` units (which used a secondary PIC on the Laserboard), the `LR4S` STM32H563 drives the entire **`I2C1`** bus directly (`0x0801E1C0`, SRAM `0x200003A0`):

| I2C Device Name | 8-Bit Address | Purpose |
|---|---|---|
| `Display` | `0x3E` | Front control panel LED driver |
| `EEProm` | `0xD8` | Board EEPROM / identification |
| `IO EXP` | `0xA0` | I/O expander (toggles individual ToF `XSHUT` pins during boot addressing) |
| `ToFx` | `0x92` / `0x52` | Default ST laser boot address before reassignment |
| `ToF1` | `0x52` (7-bit `0x29`) | Curtain Laser 1 (ST VL53L1X family) |
| `ToF2` | `0x54` (7-bit `0x2A`) | Curtain Laser 2 (ST VL53L1X family) |
| `ToF3` | `0x56` (7-bit `0x2B`) | Curtain Laser 3 (ST VL53L1X family) |

The lasers are of the VL53L1X family, not VL53L0X: the code sets their region of interest (chip registers `0x007F` and `0x0080`, optical centre `0x013E`), which the VL53L0X does not have.

*(This explains why legacy Laserboard version register `0x7E` returns `0.0.0.0` on `LR4S`.)*

---

## 3. Exact ADC Channel Scaling Table (`SRAM 0x2000017C`)

Decoded directly from `0x0801DF9C` (11 hardware channels, `0x24`-byte descriptors, 12-bit ADC `4095.0f`, `3.3f` VREF) and the `0x50`–`0x57` UART read handlers (`0x08009FAB`–`0x08009FE5`):

| ADC Ch | UART Reg | Full-Scale Multiplier | Exact Formula & Physical Unit |
|---|---|---|---|
| `ch[0]` | `0x54` | `1000.0` | **Globe Motor Current (`mA`, `0–1000 mA`)** |
| `ch[1]` | `0x57` | `80.0` × `lbs_per_bit` × `10` | **Live Scale Weight (decipounds, `val / 10` lb)** |
| `ch[2]` | `0x50` | `24.71` × `10` | **DC Supply Rail Voltage (decivolts, `val / 10` V; `0–24.71 V`)** |
| `ch[3]` | `0x52` | `100.0` | **Bonnet Sensor (`0–100%`)** |
| `ch[4]` | `0x51` | `100.0` | **Ambient Light Sensor (`0–100%`)** |
| `ch[5]` | `0x53` | `100.0` | **Hall-Effect Globe Position Sensor (`0–100%`)** |
| `ch[6]` | `0x55` | `220.0` | **Secondary Analog Channel (`0–220`, undocumented in `ESP 1.4.4`)** |
| `ch[7]` | `0x56` | `100.0` | **Raw Drawer / Pinch Optical Sensor (`0–100%`)** |
| `ch[8..9]` | *(internal)* | `3.3` | Raw `0–3.3 V` ADC rails |
| `ch[10]` | *(internal)* | `13.2` | Secondary `13.2` full-scale channel (`ADC2`) |

---

## 4. Complete STM32H563 UART Register Map (`0x08009BBC` Read / `0x0800A130` Write)

The STM32H563 implements **83 active READ registers** (4-byte jump tables at `0x08009DD0` for `0x04`–`0x1C` and `0x08009BE8` for `0x2B`–`0x9C`, plus `0x1D`–`0x2A`) and **26 active WRITE registers** (`0x0800A14C` for `0x01`–`0x19` and `0x0800A1FC` for `0x2B`–`0x38`, plus `0x1D`–`0x2A`).

### Major New Discoveries & Corrections vs. Prior Community Docs

| Register | Access | STM32 Handler | Verified Function |
|---|---|---|---|
| **`0x03`** | **W** | `0x0800D5B4` | **Manual Scale Tare / Re-Zero** (sets scale state = `3` when Ready) |
| **`0x04`** | **R** | `0x0800D5EC` | **Scale Ready & Tared Flag** *(Correction: NOT USB Power! Returns `1` when calibrated, stable, and tared)* |
| **`0x08`** | **W** | `0x0800D61C` | **Scale Sensitivity Mode** (`1`, `2`, or `3`) |
| **`0x0C`** | **R/W** | `0x08007C00` / `0x08007BE0` | **LitterHopper:** `0x0000`/`0x0001` = off/on; `0x0020` = on, `0x0030` = not connected. Writing **`0x01XX`** runs the auger for `XX` seconds (`0x0103` = 3 s). During every dispense the mainboard also sends events here: `0x01XX` started, **`0x1XXX` = fill gauge** (low 12 bits: about 85 to 97 stocked, 72 or less empty; it follows the auger motor's average current in `0x55`), `0x20XX` stopped |
| **`0x2C`** | **R/W** | `0x08002C58` / `0x08002C6C` | **Ambient Light Auto-Dim Thresholds:** `(high_pct << 8) \| low_pct` (range `1–100`, defaults `40%` / `70%`, saved persistently in EEPROM slots `7` & `8`) |
| **`0x38`** | **R/W** | `0x0800E3C0` / `0x0800E3CC` | **Hidden 5 V / 1 A USB-A Port Power Switch** (`0` = OFF, `1` = ON, saved persistently in EEPROM slot `0x16` and echoed back!) |
| **`0x39`** | **R** | `0x0800E430` | **USB-A Port Over-Current Fault Flag** (`0` = OK) |
| **`0x41`–`0x4C`** | **R** | `0x08004D98`–`0x08004E04` | Complete 12-register DFI / Waste Drawer block: `0x41`=reset pending, `0x42`=drawer cycles, `0x43`=fill % (average of three piles, `mm * 100 / 140`), `0x44`=drawer full, `0x45`=cycles since full (from `3` on the robot ignores cats), `0x46`=drawer cycles when it was first full, `0x47`=live litter distance (mm), **`0x48`/`0x49`/`0x4A`=average/highest/lowest of the three piles in mm** (for each spot see `0x67`), `0x4B`=was above 30% since it was emptied, **`0x4C`=dirty laser warning flag**. See section 7 |
| **`0x4E` / `0x4F`** | **R** | `0x0800B074` / `0x0800B068` | `robotCycleState` (quantized cycle step `0..21`) & `robotCycleStatus` |
| **`0x55`** | **R** | `0x08009FD9` | **Hopper Motor Current (`mA`)** — ADC `ch[6]` (`0–220 mA` scale; complements `0x54` Globe Motor Current) |
| **`0x5E` / `0x64`** | **R** | `0x08009478` | Globe Motor **current metrics** (`× 100.0f` — centiamps / `0.01 A`) |
| **`0x67`** | **event** | `0x08004F0A` | **The three waste piles, one by one**, sent after every measured cycle and not readable: `0x01PP`, `0x02PP`, `0x03PP`, `PP` = `mm * 100 / 140` (can exceed 100). Seen from the front `1` is the right, `2` the middle, `3` the left. Seen live: `47`, `95`, `91` with a fill of 77% |
| **`0x69`** | **R** | `0x080082F0` | Calibrated litter-bed ToF baseline (`401–499 mm`, saved in EEPROM slot `0x7E` as `mm - 400`) |
| **`0x77` / `0x78` / `0x7B`** | **R** | `0x0800E8E8` / `0x0800AEC8` / `0x0800CFB0` | `0x77`=board tag (`"ZZ"`), `0x78`=factory-default/first-boot RTC flag, `0x7B`=RTC config index (`0..13`) |
| **`0x9A`–`0x9C`** | **R** | `0x08005078` | 3× **signed 16-bit** factory/calibrated waste-drawer ToF zero offsets (`-70..+70 mm`, EEPROM slots `0x7B`–`0x7D`) |

**`0x4F` values:** `1` idle, `3` moving, `12`/`15` short planned pauses, `4` safety pause because a cat came in, `100` and up other interrupts.

**Impossible answers happen.** A read is sometimes answered with another register's value (seen live: `0x2065`, a hopper event, returned for `0x4F`). Always range-check readings.

**Reset (`0x01` = `0x0401`)** accepted while Ready zeroes the drawer registers (`0x42` to `0x46`) until the next cycle measures the drawer again. If it was not emptied, the old count comes back. With weight on the scale the first Reset only zeroes the scale and the next one the drawer (seen live). The scale also zeroes itself within half a minute while little is on it, so a drawer that is put back in counts as weight: `2.9 lb` after a change of the bag, with `Weight Detected` on and the status still Ready.

*(Note: `0x06` (`0x0800A91C`) is a deprecated stub returning `0`.)*

### Full Active Register Index
- **Readable (`0x08009BBC`):** `0x04`, `0x06`, `0x07`, `0x0C`, `0x0E`–`0x2C`, `0x2E`–`0x3B`, `0x3D`–`0x5A`, `0x5E`, `0x64`, `0x69`, `0x73`–`0x7B`, `0x7E`–`0x7F`, `0x9A`–`0x9C`.
- **Writable (`0x0800A130`):** `0x01`, `0x03`, `0x08`, `0x0C`, `0x0E`–`0x19`, `0x1D`–`0x2D`, `0x30`–`0x34`, `0x38`.

---

## 5. Globe Motion Profiles (`SRAM 0x200004A8`) & Verified Live Kinematics (`0x4E` / `0x4F` / `0x53` / `0x54`)

An 18-entry `0x24`-byte table at `0x0801E2C8`–`0x0801E568` (paired with the 18-state cycle sub-machine at `0x0800DD44` and 24-state robot status machine at `0x0800C078`) defines per-step motor speed/PWM, timeout, and over-current limits (`500.0f` / `250.0f` / `13.0f` thresholds) used by `RobotTask` to detect globe jams, over-torque, and pinch events independently of the ESP32.

**Live Clean-Cycle Kinematics (verified at 1 Hz over UART, `126 s` total, constant `3.54°/s` both ways):**
The STM32 automatically pushes `0x4E` (`Cycle Phase`) and `0x4F` (`Cycle Sub-Status`) on every transition (`sub_status = 3` motor running, `12` dwell pause, `1` idle, `>= 100` interrupt pause). Together with `0x53` (Hall sensor: Home magnet `21–33%`, mid-travel `48–50%`, Dump magnet `60–78%`) that is enough to know the globe's angle at any moment. `GlobeTracker` in `poobot_logic.h` does it, and the `Globe Position` sensor reports it. Degrees as seen from the front: `0°` at rest, negative is counterclockwise:

| `0x4E` Phase | `0x4F` Sub-Status | Duration | Physical Globe Angle | Hall Landmark (`0x53`) |
|---|---|---|---|---|
| `1` | `1` | Idle | `0°` (Home) | `21%` (Home magnet) |
| `2` | `3` | `52.6 s` | `0° → -186°` (Sifting to dump) | Leaves `21%` → `49%` → hits Dump `67–78%` at `t=51 s` (`-180°`) |
| `2` | `12` | `2.0 s` | Held at `-186°` (Dump pause, `0 mA`) | `48%` |
| `3` | `3` | `5.4 s` | `-186° → -167°` (Clearing dump) | Crosses Dump `60–76%` |
| `4` | `3` | `54.3 s` | `-167° → 0° → +25°` (Returning & leveling overshoot) | Crosses Home `25–33%` at `+45 s` (`-6°`; `waste_drawer_level` updates at `+6.8 s`) |
| `4` | `12` | `2.1 s` | Held at `+25°` (Leveling pause, `0 mA`) | `49%` |
| `5` | `3` → `12` | `7.6 s` | `+25° → 0°` (Settling home) | Locks Home `21%` |

**Which way each step turns** (from the profile table: `36` bytes a step from `0x0801E2C8 + 12`, and `0x0800B074`, which maps its `96` steps to the phases by dividing by five):

| Direction | `0x4E` phases, with the longest time the mainboard allows |
|---|---|
| Counterclockwise | `2` (61 s), `5` (8 s), `7` (46 s, back from emptying the globe), `8` (46 s), `9` (60 s), `12` (68 s, looking for home after a power-up), `14` (68 s, to the filter position), `16` (3 s), `18` (61 s) |
| Clockwise | `3` (8 s), `4` (60 s), `6` (46 s, emptying the globe), `10` (2 s), `15` (8 s), `17` (3 s), `19` (8 s), `20` (60 s), `21` (20 s) |
| None | `1`, `11`, `13` |

**Over-torque.** More than `500 mA` for a fifth of a second (table entry `500.0`, `20` ticks of 10 ms) makes the globe turn **back** for 4 s (`400` ticks, `0x080091D6`). Nothing announces that: phase and sub-status stay as they are, only the current drops from near the limit to about `80 mA`. Then come sub-status `11` and the fault, two seconds of rest, and it goes on. Recorded twice at about `-19°`; both times it had turned back to about `-3°`. Whisker documents three tries, then it returns home. A normal cycle peaks at `300` to `360 mA`.

---

## 6. Front Arch Light Bar & LED Control (`0x0800610C`–`0x08006338`)

- **Hardware:** All 5 front-arch RGB LED segments are driven directly by the STM32H563 over **`I2C1`** (`Display`, 8-bit address `0x3E`) through a 256-entry perceptual gamma lookup table (`0x0801D603`–`0x0801D6F9`).
- **Six Built-In Status Colors (`0x080062E0`):** Computed from the active bright/dim panel brightness (`0x0E`) via the gamma curve into 6 color presets: **Red** `[R,0,0]`, **Green** `[0,G,0]`, **Blue** `[0,0,B]`, **Yellow** `[R,G,0]`, **Purple** `[R,0,B]`, and **White** `[R,G,B]`.
- **Priority Bitmask (`0x0800610C`):** A 7-byte priority bitmask (`0x000`–`0x6FF`) arbitrates which status/fault pattern owns the light bar (ensuring safety faults always override normal Ready/Sleep states).
- **What the ESP32 Can Control Over UART:**
  - Bright-room & dark-room panel brightness (`0x0E`, 0–100% each)
  - Auto-dim ambient-light thresholds (`0x2C`, 1–100% high/low)
  - Globe interior night-light mode (`0x18`: Off/On/Auto) & brightness (`0x19`: 0–100%)
  - Connect-button Wi-Fi status LED (`0x33`: White / flashing Yellow / flashing Blue / solid Blue / flashing Red)
  - **No arbitrary RGB UART register exists** in the stock STM32 firmware — the 5-segment arch light bar is strictly owned by the STM32's internal status/fault priority engine.

---

## 7. Waste Drawer & Litter Math (`0x080052A8` & `0x0800837C`)

- **Waste piles (`0x43`, `0x48`–`0x4A`; `0x08005390`):** While the open globe passes over the drawer, the **middle** laser looks at three spots in turn (`0x080014E0`: a 4x4 region of interest around SPAD `0xC1`, `0xC7` and `0x3A`, about 10 degrees apart). The farthest distance seen at each spot gives its pile height, `675 mm - distance`, offset by the 3 signed zero-offsets (`0x9A`–`0x9C`, `-70..+70 mm`). `0x4A` is the lowest of them, `0x49` the highest and `0x48` the average, all in mm. `0x43` is the average in percent of the `140.0 mm` drawer height. Verified live over 47 cycles: `117` / `148` / `130` mm with a fill of `92%`.
- **Drawer full (`0x44`; `0x08004E58`):** Decided after every measured cycle. Set when the highest pile is **above 140 mm** or the fill reaches 100%, so one lump is enough: seen live at a fill of `90%` and of `74%`. Cleared when neither holds any more and the fill is below 75%. When the fill was above 30% (`0x4B`) and now is below 20%, the robot takes the drawer for emptied and starts counting anew, also without Reset.
- **Cycles since full (`0x45`):** Every cycle that measures a full drawer adds one, the first one included. From `2` on the light bar blinks (`0x08004FF0`). From `3` on the idle state no longer looks at the scale and the entrance (`0x0800C7E2`), and the catch-up after the sleep hours is skipped too (`0x0800C0F8`): **the status stays Ready, cats are ignored and nothing is cleaned until Reset.** Reset keeps the old numbers aside and brings them back when the next measurement still finds more than 20% (`0x08004E26`).
- **Nothing aims the waste.** The pile heights are only read by the registers above; the cycle uses the full flag and the counter alone, and always stops at the same angle.
- **Litter Bed Baseline (`0x69`):** Validated between `401 mm` and `499 mm` and persisted in EEPROM slot `0x7E` (`distance_mm - 400`).

---

## 8. Poop vs. Pee Detection (`WasteSense`) — Zero-Soldering USB-A Path

Existing LR4 sensors (scale weight, dwell time, 3× ToF lasers) cannot reliably distinguish feces from urine on their own because urine clumps often weigh as much as or more than feces and visit durations overlap. Real waste classification requires a **VOC gas sensor** (Bosch **BME688** running BSEC2, as used by `esphome-litter-robot`'s `WasteSense`, which flags feces when VOCs spike `>= 2×` over the adaptive idle baseline for 2 consecutive samples after a visit).

On `LR4S`, there are two hardware paths:

1. **Zero-Soldering Plug-and-Play Path (Recommended for `LR4S`):**
   - Plug a tiny USB-A **ESP32-C3 / S3** board (with Qwiic/STEMMA QT connector) + a **Bosch BME688** Qwiic/STEMMA QT breakout + short STEMMA QT cable straight into the LR4's **hidden 5 V / 1 A USB-A port** under the top bezel (power-controlled via UART register `0x38`).
   - Tuck the BME688 near the upper rim of the globe opening (no chassis teardown, no soldering onto `LR4S` conformal-coated pads).
   - Bonus: this tiny USB dongle can also serve as a dedicated **ESPHome `bluetooth_proxy`** right at the litter box so Poobot's onboard ESP32 keeps `power_save_mode: none` with zero Wi-Fi/BLE radio sharing.
2. **Direct Mainboard Solder Path (Native `litter-robot4-waste-sense.yaml`):**
   - Wire a Bosch **BME688** (`0x77`) directly to the onboard ESP32 `GPIO13`/`GPIO14` + `3.3V`/`GND`. *(Note: upstream `WasteSense Install.md` pad photos are for `LR4C` only; `LR4S` has a different PCB layout.)*


