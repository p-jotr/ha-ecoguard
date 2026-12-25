"""Constants for EcoGuard Curves."""

from __future__ import annotations

DOMAIN = "ecoguard"
BASE_URL = "https://integration.ecoguard.se"

CONF_DOMAIN_CODE = "domain_code"
CONF_NODE_ID = "node_id"
CONF_OCCUPATION = "occupation_date"
CONF_METERS = "meters"  # options: selected meter keys
CONF_METER_INFO = "meter_info"  # options: key -> meter metadata
CONF_PRICES = "elec_prices"  # options: "2025-01-01=1.5; 2026-01-01=2.5"

# EcoGuard is a Swedish service; its API aligns hours and days to this zone.
TZ = "Europe/Stockholm"

ENERGY_UTILS = {"ELEC", "HEAT", "COOL"}
WATER_UTILS = {"HW", "CW"}
SUPPORTED_UTILS = ENERGY_UTILS | WATER_UTILS
UTILITY_LABELS = {
    "ELEC": "Electricity",
    "HW": "Hot water",
    "CW": "Cold water",
    "HEAT": "Heating",
    "COOL": "Cooling",
}

FALLBACK_HISTORY_DAYS = 365  # backfill when the account has no occupation date
POLL_MINUTE = 10  # EcoGuard publishes an hour a few minutes after it ends
RETRY_DELAYS = (300, 900, 1800)  # seconds, after a failed poll
