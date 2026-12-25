<div align="center">

<img src="custom_components/ecoguard/brand/icon@2x.png" alt="EcoGuard Curves" width="112">

# EcoGuard Curves for Home Assistant

**Hourly electricity and water usage from your housing association's EcoGuard meters, in the Energy dashboard.**

[![Release](https://img.shields.io/github/v/release/p-jotr/ha-ecoguard?style=flat-square)](https://github.com/p-jotr/ha-ecoguard/releases)
[![Validate](https://img.shields.io/github/actions/workflow/status/p-jotr/ha-ecoguard/validate.yml?branch=main&label=validate&style=flat-square)](https://github.com/p-jotr/ha-ecoguard/actions/workflows/validate.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.3%2B-18bcf2?style=flat-square&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Marketplace](https://img.shields.io/badge/Marketplace-custom%20repository-41bdf5?style=flat-square)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=p-jotr&repository=ha-ecoguard&category=integration)
[![License: MIT](https://img.shields.io/github/license/p-jotr/ha-ecoguard?style=flat-square)](LICENSE)

</div>

---

Many Swedish housing associations (BRF) bill each apartment's electricity and water through [EcoGuard](https://www.ecoguard.se/) meters. This integration reads them from the EcoGuard Curves API and brings them into Home Assistant hour by hour, with full history back to the day you moved in.

> [!NOTE]
> Unofficial and not affiliated with EcoGuard AB. You need a tenant login for EcoGuard Curves, the same one you use for your association's consumption portal.

## ✨ Features

- ⚡ **Built for the Energy dashboard.** Consumption is imported as hourly long-term statistics, so every hour lands where it belongs, not when the data arrived.
- 🕰️ **Full history on day one.** The first setup backfills every hour since you moved in (the last 365 days if EcoGuard has no move-in date for your account).
- 🔌 **One device per meter.** Electricity, hot water, cold water, heating and cooling. Pick the meters you want.
- 💰 **Your real electricity price.** EcoGuard's built-in price often doesn't match what the association charges, so you enter price periods yourself. Change them and the whole cost history is rebuilt.
- 🪶 **Light on the API.** One request per meter per hour, a few minutes after EcoGuard publishes the hour, with retries if EcoGuard is briefly down. The full backfill is also a single request per meter.
- 🩺 **Self-healing history.** The current month is re-imported on every poll, so hours EcoGuard publishes late or corrects still end up in the statistics.
- 🇸🇪 **English and Swedish** UI.

## 📦 Installation

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=p-jotr&repository=ha-ecoguard&category=integration)

**Marketplace (Home Assistant 2026.11+)**

1. **Settings → Marketplace → Add from link**
2. Paste `https://github.com/p-jotr/ha-ecoguard`, type **Integration**
3. Install, then restart Home Assistant

**HACS (Home Assistant 2026.10 and older):** HACS → ⋮ → *Custom repositories* → same URL, type *Integration*.

<details>
<summary>Manual installation</summary>

Copy `custom_components/ecoguard` from the [latest release](https://github.com/p-jotr/ha-ecoguard/releases/latest) into `config/custom_components/` and restart Home Assistant.

</details>
<!-- ha-marketplace:exclude-end -->

## ⚙️ Configuration

[![Open your Home Assistant instance and start setting up EcoGuard Curves.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ecoguard)

**Settings → Devices & services → Add integration → EcoGuard Curves**

| Field | What to enter |
|---|---|
| **Username** | Your EcoGuard login, usually your object number, e.g. `123-4-5678` |
| **Password** | Your EcoGuard password |
| **Domain** | Your association's domain code **without spaces**, e.g. `BRFExample` |

Next, choose which meters to import and, optionally, your electricity price. Both can be changed later under **Configure**.

### 💰 Electricity price

Price periods as `date=SEK/kWh`, separated by semicolons. Each price applies from its date until the next one:

```text
2025-01-01=1.5; 2026-01-01=2.5
```

Decimal commas (`1,5`) work too. Leave the field empty to skip cost tracking.

## 📊 Energy dashboard

**Settings → Dashboards → Energy**

| Section | Add |
|---|---|
| Electricity grid → consumption | **EcoGuard Elenergi** (the statistic, not a sensor) |
| ↳ cost | *Use an entity tracking the total costs* → **EcoGuard Elenergi kostnad** |
| Water consumption | **EcoGuard Varmvatten** (and cold water, if you have it) |

Meter names come from EcoGuard and are usually Swedish.

## 🧾 Entities

Each meter becomes a device with these sensors:

| Sensor | Unit | Notes |
|---|---|---|
| Today | kWh / L | Water is shown in litres; *unknown* if the meter hasn't reported for hours |
| Yesterday | kWh / L | |
| This month | kWh / L | |
| Cost this month | SEK | Electricity, only when a price is set |
| Last reading | timestamp | End of the latest hour EcoGuard has published |

And these long-term statistics, for the Energy dashboard and statistics cards:

| Statistic | Unit |
|---|---|
| `ecoguard:<utility>_<domain>_mp<meter id>` | kWh or m³ |
| `ecoguard:elec_cost_<domain>_mp<meter id>` | SEK |

> [!TIP]
> Data runs about an hour behind real time: EcoGuard publishes each hour once it has ended, and the integration fetches it between ten and fifteen past.

## 🔌 Supported meters

| Utility | Code | Status |
|---|---|---|
| Electricity | `ELEC` | ✅ Tested |
| Hot water | `HW` | ✅ Tested |
| Cold water | `CW` | 🧪 Untested |
| Heating | `HEAT` | 🧪 Untested |
| Cooling | `COOL` | 🧪 Untested |

Meters of other types are skipped. Have one of the untested or skipped meters? Please [open an issue](https://github.com/p-jotr/ha-ecoguard/issues) and say whether it works.

## 🛠️ Troubleshooting

<details>
<summary><b>"Wrong username, password or domain"</b></summary>

EcoGuard doesn't say which of the three is wrong, so the integration can't either. Check the domain code first: it's your association's code as EcoGuard spells it (spaces are removed for you). If EcoGuard itself is down you get *Could not reach EcoGuard* instead.

</details>

<details>
<summary><b>No data, or values stopped updating</b></summary>

Check **Last reading** on the meter's device. If it is hours old, EcoGuard hasn't received new readings from the meter yet; the integration fills in the gap once it has.

</details>

<details>
<summary><b>Diagnostics and debug logging</b></summary>

**Settings → Devices & services → EcoGuard Curves → ⋮ → Download diagnostics** gives a file to attach to an issue. Your login, object number and meter serials are removed from it.

For more detail, turn on debug logging:

```yaml
logger:
  logs:
    custom_components.ecoguard: debug
```

</details>

## 🤝 Contributing

Issues and pull requests are welcome. The `Validate` workflow runs the Marketplace (HACS) validation, hassfest and the test suite on every push.

## 📄 License

[MIT](LICENSE). EcoGuard is a trademark of EcoGuard AB; this project is not endorsed by them.
