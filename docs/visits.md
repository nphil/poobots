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
2. Answer what that choice needs, and whether to keep a picture of each visit.
3. With a camera: say where the box is in the picture, in percent from the left and top, and
   how wide and tall. The form shows the cut. Change the numbers to see it again, and save it
   unchanged to finish.

## Telling the cats apart

While a cat is in the box the chosen way looks, at most 15 times, until one cat is two looks
ahead. An answer that arrives after the cat left does not count.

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
   going off, and not coming back within 30 seconds.
2. A name given by a person or an automation wins.
3. Else what was seen or heard during the visit: the cat that is two ahead, or the only one.
4. Else the weight.
5. Else it stays unclear.

A cat's usual weight is the median of its last 9 believable weights from visits named by
something other than the scale, so one odd weight can never swap two cats. Until there are
three, the weight from the cat's settings counts.

Robot states that are `unavailable` or `unknown` are never a visit. After a restart nothing is
counted twice, and a visit that ended while Home Assistant was away is caught up. When a clean
ends (not one that stopped early), the earlier visits are marked as cleaned.

A new litter box starts with up to 14 days from the recorder, named by weight only (only robots
with `Last Visit`).

## Entities, event and action

Each cat is a device with:

| Entity | Meaning |
|---|---|
| Last litter box visit | When the cat last left the box. |
| Litter box visits today | Starts again at local midnight. |
| Weight | The last believable weight. It is measured in lb; the entity's settings can show kg. |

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

Pictures stay in Home Assistant, in `.storage/poobots/visits/`: at most 640 pixels, only the
area you chose, deleted after 14 days (also with their litter box). Only signed-in users can
open them. A cloud AI entity, if you choose one, receives the pictures it is asked about. The
diary keeps 400 days. Diagnostics and the support report contain counts, never names or
pictures. Removing the integration deletes diary and pictures.

## For developers

| File (`custom_components/poobots/`) | Does |
|---|---|
| `diary.py` | Owns the visits, stores them, feeds subscribers, sensors and events, imports history. |
| `watcher.py` | One per box: turns the robot's entities into visits and decides the name. |
| `recognition.py` | One small class per way of telling, all with the same interface. |
| `visits.py` | The visit, cat and box records; usual weight and the weight rule. |
| `roles.py` | Which robot entity is which, by translation key, original name or id ending. |
| `pictures.py` | Camera snapshot, crop, keep, prune, serve. |
| `media_source.py` | Hands the picture being looked at to the AI entity, from memory. |
| `subentry_flows.py` | The cat and litter box forms. |
| `event.py` | The Visit event. |

Storage is one document, `.storage/poobots.diary`:
`{box id: {since, visits: [[at, seconds, weight, cat, by, cleaned, picture]]}}`. A document
that cannot be read is logged and left as it is; nothing is written over it.

Pictures are served at `/api/poobots/visit/{box}/{visit}` (the caller signs the path).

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
 inside: {since, cat: id|null}|null}
{type: "visit", visit: Visit}     // new or changed, also when it gets cleaned
{type: "gone", id}                // it was nobody
{type: "inside", inside}

Visit = {id, at, seconds, weight, cat: id|null|"nobody", by, cleaned: ms|null, picture: bool}
```

`all` is sent again when a usual weight changes. To correct a visit:

```text
{type: "poobots/visit/name", visit: <Visit id>, cat: cat id|null|"nobody", device_id?}
```

The field is `visit`, because `id` in a websocket message is the message's own number. Errors:
`not_set_up`, `unknown_cat`, `no_visit`.
