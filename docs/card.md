# The card (`custom:poobot-card`)

One dependency-free file, `www/poobot-card.js`, copied byte for byte to `dist/` and `custom_components/poobots/www/`. The integration serves it at `/poobots_static/poobot-card.js?v=<version>` and registers it as a dashboard resource.

## Options

| Option | Default | Use |
|---|---|---|
| `device_id` | found automatically | Which robot, when you have several |
| `name` | the device's name | Title on the card |
| `settings_hash` | none | Open your own pop-up (for example `#my-settings`) instead of the built-in settings |
| `prefix` | none | Find entities by the start of their id, for setups without a device |
| `preset` | from the integration | Force `esphome`, `whiskerless` (also the Poobots local integration) or `litterrobot` (cloud) |
| `entities` | none | Replace single entities, for example `catWeight: sensor.my_weight` |

## How it finds entities

Each thing the card shows is a *role* with a list of entity id endings (`ROLE_CANDIDATES`). An entity counts for the **longest** ending it matches, so `button.x_factory_reset` can never be used as Reset. Everything is optional: a control appears when its entity exists.

With `device_id` or `prefix` the card shows that robot or none; it never falls back to another one. A `name` that matches the start of a robot's entity ids picks that robot, as before 0.4.0. Otherwise the first robot found is used, except when there are several and the name fits none.

## What it shows

- `describeRobot()` turns entity states into one view: status, countdown, drawer, litter, hopper, alerts, last visit. A status the card does not know is shown as it is, never as Ready. A robot whose mainboard went silent is **Not responding**.
- `describeButtons()` decides what the two big buttons say and whether they work.
- The globe follows the robot's reported cycle phase at its measured speed (3.4 degrees a second); the position magnet corrects drift. Without phase data a simple animation plays.
- Alerts appear only when there is something to do or know.
- **Clean now** works when the robot is resting, and turns into **Turn on** or **Carry on** when that is what is needed. **Drawer emptied** presses Reset, which makes the robot measure the drawer again; after a fault the same button reads **Reset**. With the cloud integration it is always **Reset** and asks first, because there it may start a cycle.

## What it never does

- Offer a command, turning the robot on included, while the scale **or** the entrance sensor sees something, or while either is unknown.
- Believe **Ready** when the globe reports that it turns.
- Say **Ready for a new filter** before the globe is parked (phase 15).
- Claim success. A button says **Requested**; whether the robot obeyed shows in its status.

Buttons that move litter or zero the scale ask once more. The firmware checks the same rules again before it acts.

The card redraws only when one of its own entities changes, plus once a second during a countdown.

## Work on it

```bash
node --test tests/card/card.test.mjs
python3 -m http.server 8973     # then open /tests/card/preview.html
```

The preview shows every robot state without a robot: `?state=cleaning&settings=1&theme=light&width=375`. After an edit, copy the file to `dist/` and `custom_components/poobots/www/`.
