# Visits: who used the litter box

The integration keeps a diary of every litter box visit and works out which cat it was, while
the cat is still in the box. The card shows the diary as it happens; automations get an event.

It works with every way of running Poobots (also ESPHome-only) and with any litter robot whose
entities say when a cat is inside or when a visit ended: the Poobots firmware, the local
Poobots and whiskerless integrations, and Home Assistant's `litterrobot`.

## Setting up

Both are added on the Poobots page under Settings, Devices & services. Changing or removing one
takes effect at once.

**Add cat**, once per cat:

| Field | What it is for |
|---|---|
| Name | Also the word a sensor or an automation uses. "nobody", "unknown", "none" and "unsure" are taken. |
| Picture, Color | Shown on the card. |
| Usual weight | In kg or lb, as Home Assistant is set. It adjusts itself as visits are recognised. |
| What the cat looks like | For an AI: "black, short hair". |
| Fur brightness at night | KibbleOS only, 0 (black) to 255 (white). Shown when KibbleOS is installed. |

**Add litter box**, once per robot:

1. Pick the litter robot, a camera that sees into the box (optional) and how to tell the cats
   apart.
2. Answer what that choice needs, and whether to keep a picture and a video of each visit.
   With videos, a camera whose video address Home Assistant does not know asks for it (see
   [Videos](#videos)).
3. With a camera: say where the box is in the picture, in percent from the left and top, and
   how wide and tall. The form shows the cut. Change the numbers to see it again, and save it
   unchanged to finish.

## Videos

Off by default, switched on per litter box. The card plays the video of a visit.

**Setup.** The integration asks Home Assistant for the camera's video stream. Some cameras do
not tell it (Scrypted's, for one); then the form asks for the address (rtsp, rtsps, rtmp,
http or https). For a Scrypted camera it is "RTSP Rebroadcast Url" in the camera's Streams
settings, with your server's address instead of localhost. The form goes on only when one
picture of the video can be decoded within 30 seconds. In the first minute after a restart Home
Assistant can be too busy for that: try again a little later.

**How it works.** When a cat steps in, ffmpeg starts copying the stream to a file, without
decoding it. It stops 35 seconds after the box is empty again (a cat back within 30 seconds is
the same visit). Then the visit's part is cut out: from up to 5 seconds before to 5 seconds
after, at most 10 minutes, only the area of the litter box, at most 960 pixels, 15 pictures a
second, no sound. How much there is from before the cat stepped in depends on the camera: many
camera servers send some older video first (Scrypted's gives 1 to 3 seconds), others none. That
is also why the end of the recording is the clock, and why nothing is cut while the recording
still grows. The card hears about the visit again when the video is there.
The recording is deleted 3 minutes after it stopped. Encoding runs one video at a time per
box, at low priority.

**When there is no video:** ffmpeg is missing or fails, the stream cannot be opened, less than
2 GB are free, the integration reloaded during the visit, or the visit was caught up after a
restart. It is one line in the log (never with the address, which may hold a password); the
support report counts the failures. Everything else about the visit is unaffected.

## Telling the cats apart

While a cat is in the box the chosen way looks, at most 15 times, until one cat is two looks
ahead. An answer that arrives after the cat left does not count.

A cat on top of the robot is on the scale as well, and from there the camera may take it for
another one. So with a `Curtain Detected` sensor (the lasers across the entrance) a look counts,
and its picture is kept, only between the first and the last time the entrance was blocked.
Looking also goes on until the cat is two looks ahead of everything that was seen since the visit
began, which helps robots without that sensor when the cat stepped off in between.

| Choice | Camera | Example |
|---|---|---|
| KibbleOS | needed | KibbleOS's `kibble.identify_cat` action compares the picture with what it has learned. It is also shown the empty box now and then, for the night. Answers under 70 % confidence do not count. |
| An AI entity | needed | Any `ai_task` entity that can look at pictures: a model on your own computer through the Ollama integration, or a cloud service. It gets the cut picture, the cats' descriptions and your hint, and picks a name, "none" or "unsure". |
| A sensor that knows the cat | optional | Frigate's sub label sensor, an RFID cat flap, anything. It counts when a cat's name appears in the sensor's state (for an event, in its attributes) while the cat is inside, or in the 10 seconds before. |
| Only the scale | optional | Two cats of 8 and 11 lb need nothing more. |

The scale also steps in whenever the chosen way has no answer. It names a cat only when the
weight is clear: over 4 lb, within 1.2 lb of that cat's usual weight and at least 0.4 lb nearer
than to any other cat. If one cat has no known weight, the scale names none, unless that cat is
the only one.

If the chosen way is missing, or fails three times in a row, a repair notice says so and the
scale carries on. The notice goes away with the next answer.

Any automation can also name a visit, with the action below. That and a correction on the card
are final: nothing automatic changes them.

## How a visit is named

1. A visit is written when the robot says it ended. With the Poobots firmware that is the
   `Last Visit` time, 30 to 45 seconds after the cat left. Robots without it: "cat inside"
   going off, and not coming back within 30 seconds. A cat that only looked in is no visit: see
   below.
2. A name given by a person or an automation wins.
3. Else what was seen or heard during the visit: the cat that is two ahead, or the only one.
4. Else the weight.
5. Else it stays unclear.

**Only looked in.** The robot also reports a cat that stands on its step with the head in the
globe. Robots with a `Curtain Detected` sensor (the lasers across the entrance) tell the
difference: in a week of visits compared with the camera, a cat that went in blocked the
entrance for 11 seconds or more in all, one that only looked in for 3 at most. Under 5 seconds it
is not counted, not shown and not announced. The diary keeps it as `nobody`, so a restart does
not bring it back. If the sensor was never blocked, or was not heard all the time, the robot's
word counts; so does a name given by a person or an automation.

A cat's usual weight is the median of its last 9 believable weights from visits named by
something other than the scale, so one odd weight can never swap two cats. Until there are
three, the weight from the cat's settings counts.

Robot states that are `unavailable` or `unknown` are never a visit. After a restart nothing is
counted twice, and a visit that ended while Home Assistant was away is caught up. When a clean
ends (not one that stopped early), the earlier visits are marked as cleaned.

A new litter box starts with up to 14 days from the recorder: visits, named by weight only (only
robots with `Last Visit`), cleans and faults. A diary written before cleans were kept takes over
cleans and faults the same way, once, and leaves its visits alone.

## Entities, event and action

Each cat is a device with:

| Entity | Meaning |
|---|---|
| Last litter box visit | When the cat last left the box. |
| Litter box visits today | Starts again at local midnight. |
| Weight | The last believable weight. It is measured in lb; the entity's settings can show kg. |
| Unusual litter box visits | The cat goes far more often, or not at all: [health.md](health.md). |

Each robot also gets **Recurring fault** on its own device.

Each litter box adds one `event` entity, **Visit**, to the robot's own device. It fires once per
finished visit, with event type `visit` and these attributes:

| Attribute | Value |
|---|---|
| `cat` | The cat's name, or empty when unclear. |
| `weight` | lb, or empty. |
| `duration` | Seconds, or empty. |
| `recognised_by` | `camera`, `entity`, `weight`, `automation` or empty. |
| `visit_id` | The diary's id of the visit. |
| `ended_at` | Date and time the cat left. |

```yaml
triggers:
  - trigger: state
    entity_id: event.poobot_visit
    not_from: unavailable
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.attributes.cat == 'Luna' }}"
```

**A link to a visit.** `?poobot-visit=<visit_id>` behind the address of the dashboard page with the
card opens that visit, with its picture and video. Put it into a phone message, and a tap leads
there: [`examples/cat_visits.yaml`](../examples/cat_visits.yaml).

**`poobots.name_visit`** says who a visit was:

| Field | Meaning |
|---|---|
| `cat` | A cat's name, `nobody` (it was no cat) or `unknown`. |
| `visit` | Optional: when that visit ended (within a minute). Left out: the cat inside now, else the latest visit. |
| `device_id` | The robot; only needed with several litter boxes. |

```yaml
action: poobots.name_visit
data:
  cat: Milo
```

## Privacy

Pictures and videos stay in Home Assistant's media folder, in `poobots/<box id>/` (usually
`/media/poobots/`), named by visit. Home Assistant's backups leave the media folder out unless
you include it. They show only the area you chose, are deleted after 14 days, with their
litter box and with the integration, and the card's addresses work for signed-in users only.
Anything that can browse the media folder itself (a file share, an add-on) can see them.
While a cat is in the box and for a few minutes after, the recording of the whole camera
picture lies there too. A file you put there under a visit's name (`<visit id>.jpg` or
`.mp4`) is shown after the next reload. A cloud AI entity, if you choose one, receives the pictures it is asked about. The
diary keeps 400 days. Diagnostics and the support report contain counts, never names or
pictures, nor the video address. Removing the integration deletes diary, pictures and videos.

## For developers

| File (`custom_components/poobots/`) | Does |
|---|---|
| `diary.py` | Owns visits, cleans and faults, stores them, feeds subscribers, entities and events, imports history. |
| `watcher.py` | One per box: turns the robot's entities into visits and decides the name. |
| `recognition.py` | One small class per way of telling, all with the same interface. |
| `visits.py` | The visit, cat and box records; usual weight and the weight rule. |
| `habits.py` | What is usual for a cat and when its visits are an alarm. Pure. |
| `cleans.py` | Clean and fault records, and which fault keeps coming back. |
| `roles.py` | Which robot entity is which, by translation key, original name or id ending. |
| `pictures.py` | Camera snapshot and crop; serves pictures and videos. |
| `shelf.py` | The files of visits: list, save, prune, delete. |
| `videos.py` | Records the camera's stream and cuts visits out of it with ffmpeg. |
| `media_source.py` | Hands the picture being looked at to the AI entity, from memory. |
| `subentry_flows.py` | The cat and litter box forms. |
| `event.py` | The Visit event. |
| `binary_sensor.py` | Unusual litter box visits and Recurring fault (and the stock robot's sensors). |

Storage is one document, `.storage/poobots.diary`:
`{box id: {since, visits: [[at, seconds, weight, cat, by, cleaned]], cleans: [[at, seconds, result,
peak]], faults: [[at, kind, seconds]], usable: [since, last]}}`. `usable` is how long the box has
been in sight. Whether a visit has a
picture or video is not stored: the files in the media folder say it. A document
that cannot be read is logged and left as it is; nothing is written over it.

Pictures are served at `/api/poobots/visit/{box}/{visit}`, videos (MP4, with range requests) at
`/api/poobots/video/{box}/{visit}`; the caller signs the path.

### Websocket

Open to every signed-in user. Times are milliseconds since 1970, weights lb.

```text
{type: "poobots/diary", device_id?}
```

subscribes to one litter box (the first one without `device_id`; error `not_set_up` when none
fits). The subscription survives reloads of the integration, which send a new `all`.

```text
{type: "all", box, device_id, recogniser: "kibble"|"ai_task"|"entity"|"weight",
 camera: {entity_id, area: {left, top, width, height}|null}|null,
 since: ms|null,            // nothing is known about the time before
 cats: [{id, name, color: "#rrggbb"|null, picture: entity_id|null, weight: usual lb|null,
         looks: string|null}],
 visits: [Visit],           // last 35 days, oldest first, without "nobody"
 weights: {cat id: [[ms of local midnight, median lb]]},   // up to 365 days
 inside: {since, cat: id|null}|null,
 habits, cleans, trouble, faults}          // as below
{type: "habits", habits}          // when they change
{type: "robot", cleans, trouble, faults}   // when a clean ended or a fault began or ended
{type: "visit", visit: Visit}     // new or changed, also when cleaned or its video is ready
{type: "gone", id}                // it was nobody
{type: "inside", inside}

Visit = {id, at, seconds, weight, cat: id|null|"nobody", by, cleaned: ms|null, picture: bool, video: bool}

habits = {cat id: Habit, "": Habit}        // over all boxes; "" is everybody, never an alarm
Habit = {usual: [low, high]|null, verdict: "usual"|"more"|"less"|"absent"|null,
         alarm: {reason: "often"|"absent", since: ms, level: 1|2, visits, hours}|null}
cleans = [{at: ms it ended, seconds|null, result: "Completed"|"Completed after pause"|
           "Stopped early"|null, peak: mA|null, faults: [kind, one per time]}]   // 35 days, oldest first
faults = [{at: ms it began, kind, seconds|null}]   // 35 days, also those outside cleans
trouble = {kind, since: ms, cleans, of, tries, stopped, spot: seconds into the clean|null,
           level: 1|2}|null
```

`all` is sent again when a usual weight changes. To correct a visit:

```text
{type: "poobots/visit/name", visit: <Visit id>, cat: cat id|null|"nobody", device_id?}
```

The field is `visit`, because `id` in a websocket message is the message's own number. Errors:
`not_set_up`, `unknown_cat`, `no_visit`.
