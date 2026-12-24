# La Poste Parcel Tracker

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/ha-parcel-integrations/ha-laposte.svg)](https://github.com/ha-parcel-integrations/ha-laposte/releases)
[![Downloads](https://img.shields.io/github/downloads/ha-parcel-integrations/ha-laposte/total.svg)](https://github.com/ha-parcel-integrations/ha-laposte/releases)
[![Marketplace](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://hacs.xyz)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
<!-- ha-marketplace:exclude-end -->

> 📦 Part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/), a family of package-tracking integrations for Home Assistant that all publish the same parcel format, statuses and events, so they plug into cross-carrier automations and the optional [Parcel Aggregator](https://github.com/ha-parcel-integrations/ha-parcel-aggregator). Browse the other carriers on the website.
>
> 💬 Questions or feedback? Join the discussion on the [Home Assistant community](https://community.home-assistant.io/t/packages-postnl-dhl-nl-dpd-and-gls-parcel-integration/112433/).

A custom Home Assistant integration for [La Poste](https://www.laposte.fr/),
Colissimo and Chronopost parcels, and tracked letters (domestic and
international). No account or API key is needed: enter the tracking code
yourself, as on La Poste's consumer tracking page.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Options](#options)
- [Removal](#removal)
- [Sensors](#sensors)
- [Parcel status reference](#parcel-status-reference)
- [Events](#events)
- [Services](#services)
- [Examples](#examples)
- [Debugging](#debugging)
- [Troubleshooting](#troubleshooting)
- [Related integrations](#related-integrations)
- [Disclaimer](#disclaimer)
- [Contributing](#contributing)
- [License](#license)

## Features

- Track any number of La Poste parcels by tracking code — no account needed
- Per-parcel sensor with canonical status, carrier status text and tracking deep-link
- Summary sensors: incoming parcels, next delivery, recently delivered parcels
- Read-only **Deliveries** calendar with the expected delivery windows
- `laposte.track_parcel` / `laposte.untrack_parcel` services, so a dashboard button can add a parcel
- Events + device triggers for no-code automations (parcel registered, status changed, delivered, delivery time changed)
- Opt-in per-parcel status history
- Manual refresh button and a diagnostic last-update sensor

## Requirements

- A La Poste parcel and its tracking code (from the shipping
  confirmation email or the missed-delivery card) — no account needed

<!-- ha-marketplace:exclude-start -->
## Installation

### Marketplace (recommended)

1. Open the Marketplace and search for **La Poste**
2. Install it
3. Restart Home Assistant if it asks you to

Or click the button below to open it directly in the Marketplace:

[![Open your Home Assistant instance and open a repository inside the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ha-parcel-integrations&repository=ha-laposte&category=integration)

### Manual

Copy `custom_components/laposte` into your `config/custom_components/` folder and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=laposte)

Or set it up by hand: add the integration via **Settings → Devices & Services → Add Integration → La Poste**. There is nothing to fill in: the hub is created immediately (La Poste tracking needs no account).

Then add parcels via the integration's **Configure** dialog, the [`laposte.track_parcel`](#services) service, or a [dashboard button](examples/dashboards/add_parcel_card.yaml). The tracking code is on your shipping confirmation email or the missed-delivery card.

## Options

Open **Configure** on the integration entry:

| Section | Option | Default | Description |
|---|---|---|---|
| Parcels | Add / remove | — | Manage the tracked tracking codes. Changes apply immediately, no restart. |
| Delivered parcels | Filter by / amount | last 7 days | How long delivered parcels stay visible on the delivered sensor. |
| Parcel history | Include status history | off | Adds a `history` attribute per parcel with each status update. |

Polling isn't one of these settings: the integration polls on a dynamic,
status-driven schedule with nothing to configure.

## Dynamic polling

Polling isn't a setting here — the integration adjusts its own cadence to
what your tracked parcels are actually doing:

- **Quiet hours** — no polling between 00:00–06:00 local time, aside from one
  catch-up check at each end of that window (around midnight and around 6
  AM), so an overnight update is never missed.
- **Hot (every 15 minutes)** — while any tracked parcel is out for delivery
  today, starting an hour before its delivery window opens (or immediately if
  no window is known yet — La Poste gives a window for Colissimo parcels
  only, and not always).
- **Normal (every 45 minutes)** — for anything else still on its way.
- **Fully paused** — once every tracked parcel has been delivered, or nothing
  is tracked at all, polling stops until you add a parcel back (adding one
  always triggers an immediate check, regardless of the pause).
- A small, fixed per-hub offset is added on top, so not every La Poste hub
  out there polls at exactly the same second.

## Removal

Standard HA removal applies: **Settings → Devices & Services → La Poste → ⋮ → Delete**. Nothing is stored on La Poste's side.

## Sensors

| Entity | Description |
|---|---|
| `sensor.laposte_incoming_parcels` | Number of active tracked parcels, full list under the `parcels` attribute |
| `sensor.laposte_parcel_<code>` | One per tracked parcel; state is the canonical status, attributes carry the full normalised parcel |
| `sensor.laposte_next_delivery` | Earliest expected delivery moment across all active parcels |
| `sensor.laposte_en_route_to_pickup_point` | Incoming parcels on their way to a pickup point that have not arrived yet |
| `sensor.laposte_awaiting_pickup` | Incoming parcels that are ready to collect at a pickup point |
| `sensor.laposte_delivered_parcels` | Recently delivered parcels (see the retention option) |
| `calendar.laposte_deliveries` | Read-only calendar of expected deliveries, no extra API calls |
| `sensor.laposte_last_successful_update` | Diagnostic: when La Poste was last polled successfully |

A delivered parcel moves from its per-parcel sensor to the delivered sensor automatically.

A **Deliveries** calendar entity is also created, showing expected delivery windows for active parcels — read-only, no extra API calls.

A **Refresh** button entity forces an immediate poll, without waiting for the next scheduled interval.

## Parcel status reference

The `status` field is the carrier-agnostic enum shared by the whole integration family:

| Status | Meaning |
|---|---|
| `registered` | Announced by the sender (Colissimo) |
| `in_transit` | In the sorting or customs network |
| `out_for_delivery` | With the courier today |
| `at_pickup_point` | Waiting at a pickup point (Colissimo), or Chronopost route to / availability at one |
| `delivered` | Delivered |
| `returning` | Going back to the sender |
| `problem` | La Poste reports an exception |
| `unknown` | Not yet scanned, or no scan carries a status we have mapped yet |

The carrier's own human-readable text is always available as `raw_status`.

## Events

The integration fires these on the event bus (also available as device triggers on the La Poste device):

| Event | When |
|---|---|
| `laposte_parcel_registered` | A new parcel appears in the active list |
| `laposte_parcel_status_changed` | A parcel's canonical status changes (`old_status` / `new_status` in the payload), except the final hop to delivered |
| `laposte_parcel_delivered` | A parcel is delivered |
| `laposte_parcel_delivery_time_changed` | The expected delivery window changes |

Every payload is the full normalised parcel plus the hub's `device_id`. Events are suppressed on the first refresh after start-up.

## Services

| Service | Fields | Description |
|---|---|---|
| `laposte.track_parcel` | `tracking_code`, `contents` (optional) | Start tracking a parcel |
| `laposte.untrack_parcel` | `tracking_code` | Stop tracking a parcel |
| `laposte.update_contents` | `tracking_code`, `contents` | Set, replace or clear (empty text) a note on what is in a parcel |

The `contents` text is stored locally, never sent to La Poste, and fills the parcel's `contents` field; it titles the parcel's calendar event and shows on the next-delivery sensor.

## Examples

Ready-to-paste automations and dashboard snippets live in [`examples/`](examples/), including tracking a new parcel straight from a dashboard.

### Community Lovelace cards

Third-party cards that work with this integration's sensors:

- [jonisnet/ha-parcel-card](https://github.com/jonisnet/ha-parcel-card)
- [klaptafel/ha-package-tracker-card](https://github.com/klaptafel/ha-package-tracker-card)

## Debugging

```yaml
logger:
  logs:
    custom_components.laposte: debug
```

## Troubleshooting

- **A parcel shows `unknown`** — La Poste has not scanned it yet (their API answers `not_found` until the first scan), or the code is wrong. It will pick up automatically once scanned.
- **A status logs "Unrecognised La Poste status"** — please [open an issue](https://github.com/ha-parcel-integrations/ha-laposte/issues/new?template=unrecognised_status.yml) with the logged line so the mapping can be extended.

## Related integrations

This integration is part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/) — a family of
parcel-carrier integrations that all publish the same canonical parcel format,
statuses and events.

- [**Parcel Aggregator**](https://github.com/ha-parcel-integrations/ha-parcel-aggregator) rolls every installed carrier
  up into one set of sensors.
- Browse [the organisation](https://ha-parcel-integrations.github.io/) for the current list of supported carriers.

## Disclaimer

This is an independent, community-built project. It is not affiliated with, endorsed by, sponsored by, or supported by La Poste, Home Assistant, or any other third party referenced in this project. Please don't contact La Poste for support with this integration.

All third-party trademarks, trade names, product names, logos, and other brand assets are the property of their respective owners. References to them are solely to identify the relevant carrier or service and do not imply affiliation, sponsorship, or endorsement. Nothing in this project grants or implies any licence or right to use third-party brand assets.

This integration may rely on public, unofficial, or undocumented carrier interfaces, accessed with your own account or API key where required. These may change or be withdrawn without notice and may be subject to La Poste's terms. Data is sent only to La Poste's own services or those of its group; this project operates no servers of its own. You are responsible for ensuring that your use complies with applicable law and those terms. Use is at your own risk; see the [licence](LICENSE) for warranty limitations.

This integration uses the same public tracking endpoint as the La Poste consumer website.

## Contributing

Pull requests and issues are welcome. Please open an issue before
submitting a large change.

## License

[MIT](LICENSE)
