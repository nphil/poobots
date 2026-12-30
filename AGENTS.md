# AGENTS.md: `nphil/poobots`

Home Assistant integration (`custom_components/poobots`), animated card (`custom:poobot-card`) and ESPHome firmware for the Whisker Litter-Robot 4. Start with `README.md`, then `docs/architecture.md`.

## STRICT PUBLIC REPOSITORY PRIVACY RULE

This repo is **public on GitHub** (`https://github.com/nphil/poobots`).
**NEVER commit or push:**
- Real robot serial numbers (`LR4S...`), LAN IPs (`192.168.*`), MAC/BSSID addresses, or personal domains/hostnames
- Wi-Fi SSIDs/passwords, ESPHome API keys, OTA/AP passwords, TLS private keys/certs, or HA tokens
- Real person, phone, or pet names

Run a `git grep` check before every commit and push. Keep live device configs, secrets, and raw firmware dumps in private local directories outside this repository.

## Layout

| Path | What |
|---|---|
| `custom_components/poobots/` | The integration. `hub.py` owns everything; `protocol.py` + `mqtt_server.py` stock firmware over local MQTT; `certs.py` + `acme.py` certificates; `ble_provisioning.py` pairing; `ota_manager.py` wireless upgrade; `support_report.py` redaction. The visits: `watcher.py` turns the robot's entities into visits and looks who is inside (`recognition.py`, one class per way of telling), `diary.py` keeps them and tells the card, `visits.py` what a weight can tell, `habits.py` when a cat's day is unusual, `cleans.py` the robot's cleans and the fault that keeps coming back, `videos.py` records and cuts each visit with ffmpeg, `pictures.py`, `subentry_flows.py` setting up cats and litter boxes. See `docs/visits.md` and `docs/health.md`. No PyPI requirements |
| `card/` | The card: TypeScript on Lit and the [`lucent-ha`](https://github.com/nphil/lucent-ha) toolkit. `src/core/` is pure logic with tests, `src/ui/` the screen, `dev/` a pretend robot and the test page. See `docs/card.md` |
| `www/` | The built card, and `poobot-scrypted.js`, which it loads for a Scrypted camera's live video. Committed because they are what people install. Byte-identical copies in `dist/` and `custom_components/poobots/www/`. Never edit them: change `card/` and run `npm run build` there |
| `esphome/components/poobot_lr4/` | Our firmware component. Decisions live in `poobot_logic.h` (plain C++, tested on a PC) |
| `esphome/stage2/`, `esphome/stage1/` | Firmware packages, and the backup bootstrap for wireless installs. See `docs/firmware.md` |
| `tests/` | `pytest`; `tests/firmware/` for the firmware's decisions, and `sim/`, a pretend robot that lives through months of cats and trouble with the real component |
| `examples/` | One dashboard, messages about the cats' visits, alerts |
| `docs/` | How it works now. `*-re.md` are the reverse-engineering references |

## Test

```bash
coverage run -m pytest && coverage report          # integration, examples, and the firmware logic (needs g++ and ffmpeg)
mypy && ruff check custom_components tests
cd card && npm ci && npm run typecheck && npm test && npm run check   # check: the built card is up to date
esphome compile tests/firmware/poobot-ci.yaml      # ESPHome 2026.12+
```

`.github/workflows/ci.yml` runs the same checks and shows what to install. Settings are in `pyproject.toml`. Use `coverage run`, not `pytest --cov`: the plugin starts too early for Home Assistant's own imports.

## Release

1. Set one version everywhere: `manifest.json`, `card/package.json` (then `npm install --package-lock-only && npm run build` in `card/`), `poobots_version` and the example `ref:` in `esphome/stage2/poobot-base.yaml`. A test fails when they differ.
2. Commit, tag `vX.Y.Z`, push, `gh release create`. The firmware packages fetch `poobot_lr4` from that tag, so tag before building the images.
3. Build `poobot-improv.yaml` and Stage 1 Improv, attach the images, `SHA256SUMS.txt` and `poobot-improv-manifest.json`. If nothing but the version changed under `esphome/`, attach the six files of the last release as they are: robots check the manifest of the latest release, and nobody should install the same firmware twice.
4. Update the integration through the Home Assistant Marketplace and restart Home Assistant.

## Safety rules

- Never send STM32 bootloader erase, write or unprotect commands (`0x44`, `0x31`, `0x73`, `0x92`), or the macros `0xA3`, `0xA4`, `0xAC`, `0xAD`. The mainboard holds every cat-safety stop.
- Anything that moves litter or zeroes the scale must go through `safe_to_act()` in the firmware, and be locked in the card. One exception: with weight on the scale that did not come in through the entrance (`canZero`), a person may hold the button to say that nobody is inside, and the card presses Reset. Never make that a plain tap or automatic.
- `Smart Cat Detection` presses Reset by design; never add another automatic button press without a test for "cat still inside". The cycles we start ourselves (`clean_forgotten_`) go through the same checks as a command. Whatever counts as a visit must also reach it through `on_cat_confirmed`, or that visit is never cleaned.
- Read the robot's status rarely (see `STATUS_RECHECK_MS`): each answer restarts upstream's 10 and 60 second timers.
- Stage 1 must stay unable to confirm itself, to take an update or to erase settings before the backup is verified.
- Which cat it was is decided in one place, `watcher.py`, while the cat is inside, and told to everybody. Never let the card or an automation work it out again from history: that raced the answer and showed "not sure who". What a person said is never overridden. The same goes for what is unusual about a cat (`habits.py`) and a fault that keeps coming back (`cleans.py`): the card shows it, the two problem sensors carry it to automations, nobody judges a second time.
- An unknown status or reading is unknown. Never treat it as Ready. One message, or one reading, never decides anything important: any of them can be lost or garbled.
- After a change in `esphome/components/poobot_lr4/`, run `python tests/firmware/sim/many_lives.py 200 1`, not only the few lives in the test suite. It found what three careful reviews did not.
