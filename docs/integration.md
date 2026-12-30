# The Poobots integration

## Supported devices

| Robot | Stock firmware | ESPHome firmware |
|---|---|---|
| Litter-Robot 4, serial `LR4S...` | Yes, tested on `ESP 1.4.4` | Yes, wireless or wired |
| Litter-Robot 4, serial `LR4C...` | Should work, same protocol | Wired only, with the upstream project's guide |
| LitterHopper | Yes | Yes |
| Litter-Robot 3, Litter-Robot 5 | No | No |

## What it is for

- Keep the litter box working when the internet or Whisker's cloud is down.
- Know when the drawer is full, the litter is low or the hopper is empty, and act on it in automations.
- Follow each cat's visits and weight, with the name of who it was ([visits.md](visits.md), [`examples/cat_visits.yaml`](../examples/cat_visits.yaml)).
- Get told when something is wrong ([`examples/alerts.yaml`](../examples/alerts.yaml)).

## Setup settings

| Setting | What to choose |
|---|---|
| Certificate and domain mode | **Quick setup** requests a certificate through `poobots.15ch.uk`; the private key never leaves Home Assistant. **Your own domain** uses AWS Certificate Manager. **Bring your own** takes a certificate that chains to Amazon Root CA 1. **ESPHome only** needs none and opens no port |
| Local MQTT port | Leave 8883. Stock robots cannot use another |
| Temporary HTTPS port | Open only during a wireless upgrade |
| Broker hostname, ACME directory, EAB key ID and HMAC key | Only for your own domain; shown by AWS |
| Certificate and key (PEM) | Only for your own certificate |

After Quick setup or your own domain, add one DNS record on your router that points the shown name to Home Assistant. The robot looks up that name.

**Reconfigure** on the integration changes any of these later.

## Configure menu

| Item | What it does |
|---|---|
| Pair a Litter-Robot 4 over Bluetooth | Finds a robot in pairing mode, asks for its serial and your 2.4 GHz Wi-Fi, and points it at Home Assistant |
| Upgrade to ESPHome wirelessly | The guided upgrade with safety checks and a verified backup |
| Copy a support report | Text with private details removed, for a GitHub issue |
| Certificate status and renewal | Expiry and a button to renew now |

## Cats and litter boxes

**Add cat** and **Add litter box** on the integration's page set up who lives here, which camera sees the box and how the cats are told apart. They work in every mode and add entities for each cat and an event for each visit: [visits.md](visits.md). Each cat also gets the problem sensor **Unusual litter box visits** and each robot **Recurring fault**: [health.md](health.md).

## Entities (stock firmware)

Status, waste drawer level, litter level, last cat weight, clean cycles, hopper level and status; drawer full, cat detected, bonnet removed, motor fault, sleeping, laser dirty, hopper connected and empty; buttons for clean cycle, reset and empty cycle; switches for control lock, sleep mode, hopper and USB port; night light mode and brightness; panel brightness for bright and dark rooms; clean cycle wait time. Technical ones start disabled.

With the ESPHome firmware the entities come from the ESPHome integration instead: see [firmware.md](firmware.md).

## Actions

| Action | Fields | Use |
|---|---|---|
| `poobots.refresh_state` | `serial` (optional) | Ask one robot, or all, for its full state now. Fails with a clear message when a robot is offline |
| `poobots.renew_certificate` | none | Renew the server certificate now. Not for certificates you added by hand |
| `poobots.generate_support_report` | `note`, `device_id` (both optional) | Returns the redacted report. Give the ESPHome device to include its health |
| `poobots.name_visit` | `cat`, `visit` and `device_id` (both optional) | Says which cat a visit was, for example from an automation of yours |

## How data is updated

The robot pushes changes as they happen; nothing is polled. After a dropped connection, entities stay available for 90 seconds while it reconnects, then turn unavailable. The certificate is checked every 12 hours and renewed on its own.

## Limits

- One Poobots entry serves all robots in the home.
- The robot must reach Home Assistant on port 8883 under the certificate's name; a guest or IoT network needs a rule for that.
- Pairing needs a Bluetooth adapter or proxy with active connections near the robot.
- A robot switched off from Home Assistant on stock firmware must be switched on by hand.

## Troubleshooting

| What you see | What to do |
|---|---|
| Setup keeps retrying: port in use | Another MQTT broker listens on 8883. Move that one |
| Robot not found while pairing | Hold **Connect** 3 seconds until it blinks yellow, stand a proxy close, search again |
| Wi-Fi password rejected | The robot tried and your access point said no. Mind capitals; it must be the 2.4 GHz network |
| Paired, but unavailable | The robot cannot resolve or reach the broker name. Check the DNS record from the robot's network |
| Repair: certificate authority damaged | Restore the two named files from a Home Assistant backup. Poobots will not make a new one, because paired robots would stop connecting |
| Anything else | Copy a support report into a [new issue](https://github.com/nphil/poobots/issues/new?template=bug_report.yml) |

## Remove it

1. To give a stock robot back to the Whisker app: hold **Connect** 3 seconds and set it up there. ESPHome robots: see [esphome-flashing.md](esphome-flashing.md).
2. **Settings > Devices & services > Poobots > Delete**, then remove the download in the Marketplace and restart. This also takes the card away.
3. Home Assistant keeps `.storage/poobots.certs`, `.storage/poobots.certs_identity` and any firmware backups in `.storage/poobots/`. Paired robots depend on the first two and your way back to stock on the last, so they are never deleted for you. The diary of visits and its pictures are deleted.
