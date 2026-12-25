"""Diagnostics download."""

from __future__ import annotations

import json

from custom_components.ecoguard.diagnostics import async_get_config_entry_diagnostics
from homeassistant.core import HomeAssistant
from homeassistant.helpers.json import json_dumps

from .common import COST_SID, ELEC_SID, HW_SID, PASSWORD, USERNAME, FakeEcoGuard, make_entry, setup_entry


async def test_diagnostics_are_redacted(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry(prices="2026-01-01=2")
    assert await setup_entry(hass, entry)
    text = json_dumps(await async_get_config_entry_diagnostics(hass, entry))
    for secret in (PASSWORD, USERNAME, "12345678", "70011223", "900"):
        assert secret not in text
    result = json.loads(text)
    assert result["last_update_success"] is True
    assert result["meters"]["101_elec"]["today"] == 6.5
    assert result["statistic_ids"] == sorted([COST_SID, ELEC_SID, HW_SID])
