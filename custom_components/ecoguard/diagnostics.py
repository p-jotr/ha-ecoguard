"""Diagnostics download, with credentials and identifiers redacted."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import EcoGuardConfigEntry
from .const import CONF_NODE_ID, CONF_OCCUPATION

REDACT = {CONF_PASSWORD, CONF_USERNAME, CONF_NODE_ID, CONF_OCCUPATION, "object_number", "serial", "node"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: EcoGuardConfigEntry) -> dict[str, Any]:
    coord = entry.runtime_data
    return {
        "entry": {"data": async_redact_data(dict(entry.data), REDACT),
                  "options": async_redact_data(dict(entry.options), REDACT)},
        "last_update_success": coord.last_update_success,
        "meters": {k: asdict(v) for k, v in (coord.data.meters if coord.data else {}).items()},
        "statistic_ids": sorted({coord.stat_id(m) for m in coord.meters}
                                | {coord.stat_id(m, True) for m in coord.meters if coord.has_cost(m)}),
    }
