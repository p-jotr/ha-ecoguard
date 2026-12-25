"""Sensor values and metadata."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from custom_components.ecoguard.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from .common import ELEC, HOUR, HW, TZ, FakeEcoGuard, advance, make_entry, setup_entry, state, ts


async def test_values(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    assert await setup_entry(hass, make_entry(prices="2026-01-01=2; 2026-12-16=4"))
    # 0.5 kWh and 10 L every hour; 15 whole days plus 13 hours this month
    assert state(hass, ELEC, "today") == "6.5"
    assert state(hass, ELEC, "yesterday") == "12.0"
    assert state(hass, ELEC, "month") == "186.5"
    assert float(state(hass, ELEC, "cost_month")) == 15 * 24 * 0.5 * 2 + 13 * 0.5 * 4
    assert state(hass, HW, "today") == "130"
    assert state(hass, HW, "yesterday") == "240"
    assert state(hass, HW, "month") == "3730"
    assert state(hass, HW, "cost_month") is None
    assert dt_util.parse_datetime(state(hass, ELEC, "last_reading")).timestamp() == ts(2026, 12, 16, 13)


async def test_metadata(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    assert await setup_entry(hass, make_entry(prices="2026-01-01=2"))
    ents = er.async_get(hass)

    def attrs(meter: dict[str, Any], key: str) -> tuple[Any, Any]:
        st = hass.states.get(ents.async_get_entity_id("sensor", DOMAIN, f"brfexample_mp{meter['id']}_{key}"))
        return st.attributes.get("device_class"), st.attributes.get("unit_of_measurement")

    assert attrs(ELEC, "month") == ("energy", "kWh")
    assert attrs(HW, "month") == ("water", "L")
    assert attrs(ELEC, "cost_month") == ("monetary", "SEK")
    assert attrs(ELEC, "last_reading") == ("timestamp", None)
    ent = ents.async_get(ents.async_get_entity_id("sensor", DOMAIN, "brfexample_mp101_today"))
    dev = dr.async_get(hass).async_get(ent.device_id)
    assert (dev.name, dev.manufacturer, dev.model, dev.serial_number) == (
        "EcoGuard Elenergi", "EcoGuard", "Electric (Electricity)", "12345678")
    assert hass.states.get(ent.entity_id).name == "EcoGuard Elenergi Today"


async def test_meters_with_the_same_name_are_told_apart(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    other = {**HW, "id": 293, "serial": "70011224", "key": "293_hw"}
    api.value[293, "HW"] = lambda _t: 0.02
    entry = make_entry(HW, other)
    assert await setup_entry(hass, entry)
    names = {d.name for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)}
    assert names == {"EcoGuard Varmvatten 70011223", "EcoGuard Varmvatten 70011224"}
    assert state(hass, other, "today") == "260"


async def test_two_utilities_on_one_point(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    heat = {**ELEC, "utility": "HEAT", "key": "101_heat", "suffix": "_heat"}
    cold = {**ELEC, "utility": "CW", "key": "101_cw", "suffix": "_cw"}
    api.value[101, "HEAT"] = lambda _t: 1.0
    api.value[101, "CW"] = lambda _t: 0.001
    assert await setup_entry(hass, make_entry(heat, cold))
    assert state(hass, heat, "today") == "13.0"
    assert state(hass, cold, "today") == "13"


async def test_one_failing_meter_does_not_affect_the_other(
    hass: HomeAssistant, api: FakeEcoGuard, freezer: Any, caplog: pytest.LogCaptureFixture
) -> None:
    assert await setup_entry(hass, make_entry())
    api.data_status[292] = 500
    for hour in (14, 15):
        await advance(hass, freezer, datetime(2026, 12, 16, hour, 15, tzinfo=TZ))
    assert state(hass, ELEC, "today") == "7.5"
    assert state(hass, HW, "today") == "unavailable"
    assert caplog.text.count("EcoGuard meter Varmvatten") == 1  # logged once, not hourly
    api.data_status.clear()
    await advance(hass, freezer, datetime(2026, 12, 16, 16, 15, tzinfo=TZ))
    assert state(hass, HW, "today") == "160"


async def test_unpublished_hours(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    """Hours the API does not have yet are unknown, not zero."""
    api.overrides[101, "ELEC"] = {t: None for t in range(ts(2026, 12, 16), ts(2026, 12, 16, 13), HOUR)}
    assert await setup_entry(hass, make_entry(ELEC))
    assert state(hass, ELEC, "today") == "unknown"
    assert state(hass, ELEC, "yesterday") == "12.0"
    assert dt_util.parse_datetime(state(hass, ELEC, "last_reading")).timestamp() == ts(2026, 12, 16)


@pytest.mark.parametrize(("now", "today", "yesterday", "month", "cost"), [
    # nothing of the new day (and month) has been published right after midnight
    (datetime(2026, 12, 1, 0, 5, tzinfo=TZ), 0.0, 12.0, 0.0, 0.0),
    (datetime(2026, 12, 1, 1, 15, tzinfo=TZ), 0.5, 12.0, 0.5, 1.0),
    (datetime(2027, 1, 1, 2, 15, tzinfo=TZ), 1.0, 12.0, 1.0, 2.0),
])
async def test_day_and_month_boundaries(
    hass: HomeAssistant, api: FakeEcoGuard, freezer: Any,
    now: datetime, today: float, yesterday: float, month: float, cost: float,
) -> None:
    freezer.move_to(now)
    assert await setup_entry(hass, make_entry(ELEC, prices="2026-01-01=2"))
    assert [float(state(hass, ELEC, k)) for k in ("today", "yesterday", "month", "cost_month")] == [
        today, yesterday, month, cost]


@pytest.mark.parametrize(("now", "day_hours", "month_hours"), [
    (datetime(2026, 3, 30, 0, 15, tzinfo=TZ), 23, 29 * 24 - 1),  # spring: 29 March has 23 hours
    (datetime(2026, 10, 26, 0, 15, tzinfo=TZ), 25, 25 * 24 + 1),  # autumn: 25 October has 25
])
async def test_daylight_saving(
    hass: HomeAssistant, api: FakeEcoGuard, freezer: Any, now: datetime, day_hours: int, month_hours: int
) -> None:
    freezer.move_to(now)
    api.value[101, "ELEC"] = lambda _t: 1.0
    assert await setup_entry(hass, make_entry(ELEC, occupation_date=ts(now.year, now.month - 1, 20)))
    assert float(state(hass, ELEC, "yesterday")) == day_hours
    assert float(state(hass, ELEC, "month")) == month_hours


async def test_price_that_has_not_started(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    assert await setup_entry(hass, make_entry(ELEC, prices="2027-01-01=2"))
    assert state(hass, ELEC, "cost_month") == "unknown"
