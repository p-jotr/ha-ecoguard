"""Constants for EcoGuard."""
DOMAIN = "ecoguard"
BASE_URL = "https://integration.ecoguard.se"
CONF_DOMAIN_CODE = "domain_code"
CONF_NODE_ID = "node_id"
CONF_OCCUPATION = "occupation_date"
CONF_METERS = "meters"          # options: list of measuring point ids (str)
CONF_PRICES = "elec_prices"     # options: "2025-01-01=1.5; 2026-01-01=2.5"
TZ = "Europe/Stockholm"

UTILITY_NAMES = {"ELEC": "El", "HW": "Varmvatten", "CW": "Kallvatten", "HEAT": "Värme", "COOL": "Kyla"}
ENERGY_UTILS = {"ELEC", "HEAT", "COOL"}
WATER_UTILS = {"HW", "CW"}
