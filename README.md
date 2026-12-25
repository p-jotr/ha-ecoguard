# EcoGuard Curves for Home Assistant

Brings apartment meter data from [EcoGuard Curves](https://integration.ecoguard.se/) into Home Assistant: electricity, hot water and any other meters your housing association (BRF) has installed through EcoGuard.

Unofficial. Not affiliated with EcoGuard AB.

## Features

- **Hourly history for the Energy dashboard.** Consumption is imported as long-term statistics hour by hour, backfilled to the day you moved in, so the Energy dashboard shows the right hour, not the hour the data arrived.
- **One device per meter**, with sensors for today, yesterday, this month and the time of the last reading.
- **Pick your meters.** Every active meter on your account is listed; choose one or several.
- **Your own electricity price.** EcoGuard's built-in price often doesn't match what the BRF charges, so you enter the price per period yourself. Changing it rebuilds the whole cost history.
- **Light on the API.** One request per meter per hour (at :10, just after EcoGuard publishes the hour). The first import is also one request per meter.

## Installation

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=p-jotr&repository=ha-ecoguard&category=integration)

Or in Home Assistant: **Settings → Marketplace → Add from link**, paste `https://github.com/p-jotr/ha-ecoguard`, type *Integration*. Then restart Home Assistant.

Manual: copy `custom_components/ecoguard` into your `config/custom_components/` and restart.
<!-- ha-marketplace:exclude-end -->

## Setup

**Settings → Devices & services → Add integration → EcoGuard Curves**

| Field | What to enter |
|---|---|
| Username | Your EcoGuard login, usually the object number (e.g. `123-4-5678`) |
| Password | Your EcoGuard password |
| Domain | Your association's domain code, as on the EcoGuard login page, **without spaces** (e.g. `BRFExample`) |

Next, choose the meters to import and optionally enter an electricity price.

### Electricity price

Price periods as `date=kr/kWh`, separated by semicolons. Each price applies from its date until the next one:

```
2025-01-01=1.5; 2026-01-01=2.5
```

Leave empty to skip cost. Change it later under **Configure**.

## Energy dashboard

**Settings → Dashboards → Energy**

- *Electricity grid → Add consumption*: pick **EcoGuard Elenergi** (the statistic, not a sensor). Under cost, choose *Use an entity tracking the total costs* → **EcoGuard Elenergi kostnad**.
- *Water consumption*: pick **EcoGuard Varmvatten** (and cold water if you have it).

Meter names come from EcoGuard and are usually Swedish.

## Sensors

Per meter:

| Sensor | Unit |
|---|---|
| Today | kWh / L |
| Yesterday | kWh / L |
| This month | kWh / L |
| Cost this month | SEK (electricity, only with a price set) |
| Last reading | timestamp |

Data is about an hour behind real time: EcoGuard publishes each hour once it has ended.

## Supported utilities

Electricity (`ELEC`), hot water (`HW`), cold water (`CW`), heating (`HEAT`) and cooling (`COOL`). Only electricity and hot water have been tested against a real account. Please open an issue with what you see if you have other meter types.

## Troubleshooting

- *Wrong username, password or domain*: the API answers the same way for all three. Check that the domain has no spaces.
- Debug logging:

  ```yaml
  logger:
    logs:
      custom_components.ecoguard: debug
  ```

## License

MIT
