# The card (`custom:poobot-card`)

One file, `www/poobot-card.js`, built from `card/` and copied byte for byte to `dist/` and `custom_components/poobots/www/`. The integration serves it at `/poobots_static/poobot-card.js?v=<version>` and registers it as a dashboard resource. A second file beside it, `poobot-scrypted.js`, plays the live video of Scrypted cameras; the card loads it only when such a camera is opened.

## Options

All optional, and all but `prefix`, `preset` and `entities` are in the dashboard editor.

| Option | Default | Use |
|---|---|---|
| `device_id` | found automatically | Which robot, when you have several |
| `name` | the device's name | Title on the card |
| `shell` | `white` | `black` for a black robot |
| `camera` | the integration's | A camera that sees the robot, for the live view |
| `cats` | the integration's | Only for a robot whose cats are not set up in the integration (see below): a list of `name`, `weight` (an entity with that cat's usual weight), `picture` (an image, person or camera entity, or an address) and `color` |
| `links` | none | Your own places at the end of the first settings page: a list of `name`, `detail` and `path`, a pop-up of the dashboard (`#my-alerts`) or a path in Home Assistant |
| `settings_hash` | none | The gear opens your own pop-up (for example `#my-settings`) instead of the built-in settings |
| `prefix` | none | Find entities by the start of their id, for setups without a device |
| `preset` | from the integration | Force `esphome`, `whiskerless` (also the Poobots local integration) or `litterrobot` (cloud) |
| `entities` | none | Replace single entities, for example `catWeight: sensor.my_weight` |

```yaml
type: custom:poobot-card
```

## Cats, visits and the camera

They come from the integration, where cats and cameras are set up once for everybody ([visits.md](visits.md)). It keeps the diary of visits and tells the card about each one as it happens (websocket `poobots/diary`), already with the cat's name.

Without that setup the card still shows a week of visits: it reads the recorder's history and goes by weight, with the cats named in its own `cats` option. If something else in your home already recognises them, give each cat a `visits` entity whose state is the time of that cat's latest visit; from the first record on only the records count. In this mode a name cannot be corrected, there are no pictures and no cleans, and nothing is compared with what is usual.

## How it finds entities

Each thing the card shows is a *role* with a list of entity id endings (`src/core/roles.ts`). An entity counts for the **longest** ending it matches, so `button.x_factory_reset` can never be used as Reset. Everything is optional: a control appears when its entity exists.

With `device_id` or `prefix` the card shows that robot or none; it never falls back to another one. A `name` that matches the start of a robot's entity ids picks that robot, as before 0.4.0. Otherwise the first robot found is used, except when there are several and the name fits none.

## What it shows

- **The robot.** Drawn from a photo of the real one. The globe follows `Globe Position`, which the firmware sends once a second; in between it turns at the real speed (3.54 degrees a second), and corrections glide. Without that sensor the measured timetable of a cycle stands in. The litter leans until it slides (28 degrees), runs through the sieve into the back chamber and out again; the last turn back levels it, as in reality. Clumps lie in the box while a visit is not cleaned up, ride on the sieve and fall through the port. The light bar has the colours of the real one. The LitterHopper stands behind the shoulder, as in photos of the real one, with litter, a last layer or nothing in its tank. It never shows how full it is, because nobody can know: the firmware's `Hopper Level` is how hard the feeder works. Without a hopper there is none in the picture. Nothing is drawn while nothing moves or the card is off screen.
- **The drawer in the picture** has the shape the robot measured (`Waste Pile Left`, `Middle`, `Right`). They are only used while their average fits the level; otherwise, and with other integrations, the level and the highest pile are drawn. "Nearly full" is a drawer the robot calls full although no pile is above the line any more: it goes on cleaning, and when levelling the heap is worth it the line says so.
- **One headline and one line** (`say()` in `src/core/words.ts`). "Clean and ready" only when the firmware knows it (`Needs Cleaning`). A status the card does not know is shown as it is, never as Ready. A robot whose mainboard went silent is **Not responding**. Over-torque that the robot gets over by itself is part of the clean ("Hard to turn, trying again"); after 30 seconds it is a fault.
- **One button that makes sense now** (`acts()`): Clean now, Carry on, Turn on, Reset, Done after a new filter, or Empty the drawer. It is bright only when nobody else is going to do it. While something runs, its place shows how far it is.
- **Levels.** Their notes sit beside them; what the hopper needs (low, empty, jammed, not connected) is a note of the litter, and there is none while all is well. A tap on the drawer shows it cut open, as the lasers measured it: three heights and the line at which the robot calls it full. The button there presses Reset until the robot has noticed, and once more to zero the scale. A tap on the litter opens the hopper.
- **The last 24 hours.** Every visit in its cat's colour, taller for a longer stay, hollow until it was cleaned up. Drag to look one up. A tap on a cat opens that cat's visits, "visits" opens everybody's. A cat that goes more or less often than usual, or has not been for long, gets a small warning. Until the diary has arrived the numbers stay blank instead of 0.
- **Visits** (`src/ui/visits.ts`). Tabs with the cats' faces; one plain sentence that compares each cat with itself, or everybody together until the cats are told apart well enough. What is usual, and what is too much, the integration decides ([health.md](health.md)), so card, sensors and phones never tell two stories; when it cannot wait, a second sentence says so; the week as a map, a line for each day (`src/ui/week.ts`), which stays where it is when another cat is chosen. Visits within minutes stand side by side around their middle, never after now, and what nobody knows stays blank or gets a "+"; the visits of the chosen day, each with the camera's picture, which plays the video of the visit (`src/ui/clip.ts`), and `?poobot-visit=<id>` in the page's address leads to one of them, for phone messages (`followLink`); and for one cat how long it usually stays and how its weight goes. A name is put right by tapping the right face, "No cat" takes the visit away and can be undone.
- **Cleans** (`src/ui/cleans.ts`), behind "Last clean" and "Globe motor" in the settings, and below the levels once the same fault keeps coming back. One plain sentence; what helps, for a globe that is hard to turn (the maker's own steps, a way to switch the robot off, and whether it always happens at the same moment); the same map of the week, taller where the motor had to pull harder; and the cleans of the chosen day with any other faults between them. The motor's effort is in percent of the 500 mA at which the robot takes the globe for stuck; an easy clean needs 65 to 80%.
- **The cat inside** is named as soon as it was recognised, and drawn in its own coat: the owner's words for it ("black", "grey tabby") choose the colours.
- **The camera** takes the drawn robot's place at the tap of a button, zoomed to the box, or the whole room. It streams only while it is on screen: straight from Scrypted (WebRTC) when the camera belongs to Scrypted, else with Home Assistant's own player, else as a picture a second. It is `lu-live` of the toolkit.
- **Settings** on four pages. Below the levels, short notes for what needs you and has no better place: first a cat that goes far too often or not at all, then a fault that keeps coming back, exactly when the integration's two problem sensors are on.
- **Something on the scale** is weight that did not come in through the entrance: the drawer that went back in, or fresh litter. A cat breaks the beam from 3 seconds before until 15 seconds after the scale feels it (48 recorded visits); after 20 seconds without that it is no longer called a cat. A beam can be missed, though, so the card never decides alone that the box is empty: holding the button says that nobody is inside, and only then Reset zeroes the scale.

## What it never does

- Offer a command, turning the robot on included, while the scale **or** the entrance sensor sees something, or while either is unknown. The one exception is the held button above.
- Believe **Ready** when the globe reports that it turns.
- Say **Ready for a new filter** before the globe is parked (phase 15).
- Claim success. Every press and every change is followed until the robot shows that it obeyed (`Ops` of the toolkit). If it does not within 8 seconds, the card says so and puts the old value back.
- Guess a cat. A visit whose cat is not clear asks "Who was it?" and shows the picture. An old one with nothing to look at only says "Not sure who".

Emptying the globe has to be held or confirmed. The firmware checks the same rules again before it acts.

## Work on it

```bash
cd card
npm ci
npm run dev         # the test page with a pretend robot, http://127.0.0.1:8770
npm test            # the logic: every state, the safety rules, motion, visits
npm run typecheck
npm run build       # writes the three copies
```

The test page takes `?state=stopped&theme=glass-dark&width=390&page=drawer`. `state=cycle&from=40` plays a recorded clean in real time, `refuse=1` lets the robot ignore commands, `shell=black` and `cats=0` change the card, `page=visits&cat=luna` opens a cat's tab, `odd=more|less|absent|often|gone|unsure|new|unnamed` changes the visits, `rough=once|again|worse|pinch|new` the cleans, `live=1` opens the camera, `film=broken` is a video that cannot be played, `diary=0` is a home without the integration's diary (there `history=20` keeps the history silent for 20 seconds, `never` for good). The pretend robot is `dev/robot.ts`; its numbers come from recordings.

`npm run shots -- --cdp <browser> --out <folder>` takes pictures of every state in four themes and reports text that overlaps, is cut off or leaves the card. Look at 320 and 390 px, at a wide card, in light and dark, flat and glass, before a release.

The design follows Lucent, the design language of the toolkit: one thing to press, colours only from the Home Assistant theme, sheets that never touch the browser's history, no listeners outside the card. `src/core/` knows nothing about the screen; keep it that way, it is what makes the safety rules testable.
