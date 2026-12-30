# Health: unusual visits and faults that keep coming back

The integration watches two things itself, so the card, automations and phones all see the same.
Set up cats and litter boxes first: [visits.md](visits.md).

## A cat's day is unusual

Looked at per cat, over all litter boxes, after every change of a visit and every five minutes.
Visits nobody has a name for never raise an alarm.

**Goes often** (`reason: often`): a visit is at least the 5th within 3 hours; or the 24 hours up
to it hold at least twice the typical day, and at least 5 more than it. The typical day is the
median of the earlier 24-hour windows (up to 28) with at most one unclear visit, and counts once
there are three. The alarm lasts until 24 hours after the last such visit. It is level 2 once 10
visits fell within 3 hours.

**Stays away** (`reason: absent`): no visit for 24 hours, and for longer than the cat ever did
(a fifth more than the longest time between two visits in the 35 days before; ten such times must
be known). Not while somebody unknown was in a box since. Level 2 from 36 hours.

Staying away counts only while the robots could see the cat. Every five minutes the integration
notes that each box's status is known and not off or offline. After more than 30 minutes without
that (power cut, robot away, Home Assistant down) the count starts again when it is back.

**Usual** is what the card shows next to a cat: on nine days out of ten it was between these many
visits a day. It takes five comparable days.

## A fault keeps coming back

A fault belongs to the clean during which it began (up to 15 seconds before the clean counts
too; 10 minutes when the clean's length is unknown). The same kind in 3 of the last 5 cleans
begins it; 5 cleans in a row without it end it. Only the kind with the most cleans is told.
Level 2: it happened twice or more in one clean, or a clean with it stopped early.

The fault is read from the robot's `Fault` sensor, else its `Globe motor fault`, else
`litterrobot`'s status code. Cleans and faults are kept for 60 days; up to 14 days are taken
over from the recorder once.

## Entities

Both are problem sensors, on while there is something to say, and never unavailable.

**Unusual litter box visits**, one on each cat:

| Attribute | Value |
|---|---|
| `reason` | `often` or `absent`, empty while off. |
| `visits`, `hours` | The most visits in that many hours (`often`); 0 and 24 (`absent`). |
| `level` | 1 or 2. |
| `since` | When it began; for `absent` the last visit. |
| `usual` | What is usual a day, like "4 to 6"; empty until known. |

**Recurring fault**, one on each robot's device:

| Attribute | Value |
|---|---|
| `fault` | The kind, such as "Pinch detected". |
| `cleans`, `of` | It happened in this many of this many cleans since it began. |
| `tries` | The most times in one clean. |
| `level` | 1 or 2. |
| `since` | End of the first clean with it. |

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.luna_unusual_litter_box_visits
    to: "on"
actions:
  - action: notify.notify
    data:
      message: >-
        Luna: {{ trigger.to_state.attributes.visits }} visits
        in {{ trigger.to_state.attributes.hours }} hours
```

[`examples/alerts.yaml`](../examples/alerts.yaml) does this for cats and robot together: it remembers across restarts what it
told, and speaks up again only when it gets much worse (`level` 2).
