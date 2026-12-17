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
| `ToFx` | `0x92` / `0x52` | Default VL53L0X boot address before reassignment |
| `ToF1` | `0x52` (7-bit `0x29`) | Curtain Laser 1 (ST VL53L0X) |
| `ToF2` | `0x54` (7-bit `0x2A`) | Curtain Laser 2 (ST VL53L0X) |
| `ToF3` | `0x56` (7-bit `0x2B`) | Curtain Laser 3 (ST VL53L0X) |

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
| **`0x0C`** | **R/W** | `0x08007C00` / `0x08007BE0` | **LitterHopper Enable & Hidden Manual Dispense:** `0x0000`/`0x0001` = disable/enable; **`0x01XX`** (`bit 8 = 1`, `XX = 1..255`) triggers a **manual LitterHopper dispense run** of `XX * 100` ticks! |
| **`0x2C`** | **R/W** | `0x08002C58` / `0x08002C6C` | **Ambient Light Auto-Dim Thresholds:** `(high_pct << 8) \| low_pct` (range `1–100`, defaults `40%` / `70%`, saved persistently in EEPROM slots `7` & `8`) |
| **`0x38`** | **R/W** | `0x0800E3C0` / `0x0800E3CC` | **Hidden 5 V / 1 A USB-A Port Power Switch** (`0` = OFF, `1` = ON, saved persistently in EEPROM slot `0x16` and echoed back!) |
| **`0x39`** | **R** | `0x0800E430` | **USB-A Port Over-Current Fault Flag** (`0` = OK) |
| **`0x41`–`0x4C`** | **R** | `0x08004D98`–`0x08004E04` | Complete 12-register DFI / Waste Drawer telemetry block (`0x42`=drawer cycles, `0x43`=fill %, `0x44`=full flag, `0x45`=cycles since full, plus internal DFI state bytes) |
| **`0x55`** | **R** | `0x08009FD9` | Undocumented ADC `ch[6]` (`0–220` scale) |
| **`0x5E` / `0x64`** | **R** | `0x08009478` | Globe Motor **current metrics** (`× 100.0f` — centiamps / `0.01 A`) |
| **`0x9A`–`0x9C`** | **R** | `0x08005078` | 3× **signed 16-bit** individual DFI / waste-drawer zone readings |

### Full Active Register Index
- **Readable (`0x08009BBC`):** `0x04`, `0x06`, `0x07`, `0x0C`, `0x0E`–`0x2C`, `0x2E`–`0x3B`, `0x3D`–`0x5A`, `0x5E`, `0x64`, `0x69`, `0x73`–`0x7B`, `0x7E`–`0x7F`, `0x9A`–`0x9C`.
- **Writable (`0x0800A130`):** `0x01`, `0x03`, `0x08`, `0x0C`, `0x0E`–`0x19`, `0x1D`–`0x2D`, `0x30`–`0x34`, `0x38`.

---

## 5. Globe Motion Profiles (`SRAM 0x200004A8`)

An 18-entry `0x24`-byte table at `0x0801E2C8`–`0x0801E568` (paired with the 18-state cycle sub-machine at `0x0800DD44` and 24-state robot status machine at `0x0800C078`) defines per-step motor speed/PWM, timeout, and over-current limits (`500.0f` / `250.0f` / `13.0f` thresholds) used by `RobotTask` to detect globe jams, over-torque, and pinch events independently of the ESP32.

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

