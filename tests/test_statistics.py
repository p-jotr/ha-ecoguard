"""Long-term statistics written to the recorder."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_add_external_statistics, list_statistic_ids
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .common import (
    COST_SID, ELEC, ELEC_SID, HOUR, HW, HW_SID, OCCUPATION, TZ, FakeEcoGuard, advance, assert_continuous,
    make_entry, read_stats, setup_entry, ts,
)

END = ts(2026, 12, 16, 13)  # first hour that is not complete at the default clock


async def metadata(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    rows = await get_instance(hass).async_add_executor_job(list_statistic_ids, hass)
    return {r["statistic_id"]: r for r in rows if r["source"] == "ecoguard"}


async def reload(hass: HomeAssistant, entry: Any, **options: Any) -> None:
    if options:
        hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_backfill(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.value[101, "ELEC"] = lambda t: 0.1 + (t // HOUR % 24) / 10
    assert await setup_entry(hass, make_entry(prices="2026-01-01=2"))
    elec = await read_stats(hass, ELEC_SID)
    assert_continuous(elec, OCCUPATION, END)
    assert elec[0]["state"] == elec[0]["sum"] == pytest.approx(0.1 + (OCCUPATION // HOUR % 24) / 10)
    assert_continuous(await read_stats(hass, HW_SID), OCCUPATION, END)
    cost = await read_stats(hass, COST_SID)
    assert_continuous(cost, OCCUPATION, END)
    assert cost[-1]["sum"] == pytest.approx(elec[-1]["sum"] * 2, abs=0.01)

    meta = await metadata(hass)
    assert {k: (m["name"], m["statistics_unit_of_measurement"], m["unit_class"], m["has_sum"])
            for k, m in meta.items()} == {
        ELEC_SID: ("EcoGuard Elenergi", "kWh", "energy", True),
        HW_SID: ("EcoGuard Varmvatten", "m³", "volume", True),
        COST_SID: ("EcoGuard Elenergi cost", "SEK", None, True)}


async def test_swedish_cost_name(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    hass.config.language = "sv"
    assert await setup_entry(hass, make_entry(ELEC, prices="2026-01-01=2"))
    await read_stats(hass, COST_SID)
    assert (await metadata(hass))[COST_SID]["name"] == "EcoGuard Elenergi kostnad"


async def test_without_occupation_date_a_year_is_imported(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    assert await setup_entry(hass, make_entry(HW, occupation_date=None))
    assert_continuous(await read_stats(hass, HW_SID), ts(2025, 12, 16), END)


@pytest.mark.parametrize(("unit", "expected"), [("mwh", 500.0), ("wh", 0.0005)])
async def test_units_are_converted(hass: HomeAssistant, api: FakeEcoGuard, unit: str, expected: float) -> None:
    api.units["ELEC"] = unit
    assert await setup_entry(hass, make_entry(ELEC))
    assert (await read_stats(hass, ELEC_SID))[0]["state"] == pytest.approx(expected)


async def test_missing_hour_is_zero_until_it_arrives(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    gap = ts(2026, 12, 16, 5)
    api.overrides[101, "ELEC"] = {gap: None}
    assert await setup_entry(hass, make_entry(ELEC, prices="2026-01-01=2"))
    rows = await read_stats(hass, ELEC_SID)
    assert_continuous(rows, OCCUPATION, END)
    assert next(r for r in rows if r["start"] == gap)["state"] == 0

    api.overrides[101, "ELEC"] = {gap: 3.0}
    await advance(hass, freezer, datetime(2026, 12, 16, 14, 15, tzinfo=TZ))
    for sid, factor in ((ELEC_SID, 1), (COST_SID, 2)):
        rows = await read_stats(hass, sid)
        assert_continuous(rows, OCCUPATION, END + HOUR)
        assert next(r for r in rows if r["start"] == gap)["state"] == 3.0 * factor
        assert rows[-1]["sum"] == pytest.approx(((len(rows) - 1) * 0.5 + 3.0) * factor)


@pytest.mark.parametrize("restart", [False, True])
async def test_corrections_never_double_count(
    hass: HomeAssistant, api: FakeEcoGuard, freezer: Any, restart: bool
) -> None:
    """A value from early this month changes upstream; with and without cached sums."""
    entry = make_entry(ELEC, prices="2026-01-01=2")
    assert await setup_entry(hass, entry)
    await read_stats(hass, ELEC_SID)
    api.overrides[101, "ELEC"] = {ts(2026, 12, 2, 8): 10.0}
    if restart:
        await reload(hass, entry)
        end = END
    else:
        await advance(hass, freezer, datetime(2026, 12, 16, 14, 15, tzinfo=TZ))
        end = END + HOUR
    assert int(api.data_calls()[-1]["from"]) == ts(2026, 12, 1)  # not the whole history
    for sid, factor in ((ELEC_SID, 1), (COST_SID, 2)):
        rows = await read_stats(hass, sid)
        assert_continuous(rows, OCCUPATION, end)
        assert rows[-1]["sum"] == pytest.approx(((len(rows) - 1) * 0.5 + 10.0) * factor)


async def test_many_polls_across_a_month_boundary(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    freezer.move_to(datetime(2026, 12, 31, 20, 20, tzinfo=TZ))
    assert await setup_entry(hass, make_entry(ELEC, prices="2026-01-01=2; 2027-01-01=3"))
    for day, hour in ((31, 21), (31, 22), (31, 23), (1, 0), (1, 1), (1, 2)):
        when = datetime(2026, 12, 31, hour, 15, tzinfo=TZ) if day == 31 else datetime(2027, 1, 1, hour, 15, tzinfo=TZ)
        await advance(hass, freezer, when)
    end = ts(2027, 1, 1, 2)
    elec, cost = await read_stats(hass, ELEC_SID), await read_stats(hass, COST_SID)
    assert_continuous(elec, OCCUPATION, end)
    assert_continuous(cost, OCCUPATION, end)
    assert [r["state"] for r in cost[-3:]] == [1.0, 1.5, 1.5]


async def test_catches_up_after_a_long_outage(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    entry = make_entry(ELEC, prices="2026-01-01=2")
    assert await setup_entry(hass, entry)
    await read_stats(hass, ELEC_SID)
    await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(datetime(2027, 2, 20, 9, 20, tzinfo=TZ))
    assert await setup_entry(hass, entry)
    for sid in (ELEC_SID, COST_SID):
        assert_continuous(await read_stats(hass, sid), OCCUPATION, ts(2027, 2, 20, 9))


@pytest.mark.parametrize("gap_days", [1, 40])
async def test_continues_history_with_a_gap(hass: HomeAssistant, api: FakeEcoGuard, gap_days: int) -> None:
    """v0.2 wrote no rows for missing hours, so the row just before the window can be absent."""
    window = ts(2026, 12, 1)
    first = window - 50 * 24 * HOUR
    old = [*range(first, window - gap_days * 24 * HOUR, HOUR), *range(window, END, HOUR)]
    async_add_external_statistics(hass, {
        "mean_type": StatisticMeanType.NONE, "has_sum": True, "name": "EcoGuard Elenergi", "source": "ecoguard",
        "statistic_id": ELEC_SID, "unit_class": "energy", "unit_of_measurement": "kWh",
    }, [{"start": dt_util.utc_from_timestamp(t), "state": 0.5, "sum": 0.5 * n} for n, t in enumerate(old, 1)])
    before = await read_stats(hass, ELEC_SID)
    assert await setup_entry(hass, make_entry(ELEC, occupation_date=first))
    assert int(api.data_calls()[-1]["from"]) == window
    assert await read_stats(hass, ELEC_SID) == before


async def test_late_readings_fill_the_gap(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    """The meter was silent for weeks, over a month boundary, and then delivers everything."""
    api.published_until = ts(2026, 12, 10)
    freezer.move_to(datetime(2026, 12, 31, 12, 20, tzinfo=TZ))
    assert await setup_entry(hass, make_entry(ELEC, prices="2026-01-01=2"))
    assert_continuous(await read_stats(hass, ELEC_SID), OCCUPATION, ts(2026, 12, 10))
    await advance(hass, freezer, datetime(2027, 1, 5, 12, 15, tzinfo=TZ))
    api.published_until = None
    await advance(hass, freezer, datetime(2027, 1, 5, 13, 15, tzinfo=TZ))
    for sid in (ELEC_SID, COST_SID):
        assert_continuous(await read_stats(hass, sid), OCCUPATION, ts(2027, 1, 5, 13))


async def test_daylight_saving(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    """Both 02:00 hours in October get a row and the price of their day."""
    freezer.move_to(datetime(2026, 10, 26, 8, 20, tzinfo=TZ))
    start = ts(2026, 10, 24)
    assert await setup_entry(hass, make_entry(ELEC, prices="2026-01-01=1; 2026-10-25=2; 2026-10-26=4",
                                              occupation_date=start))
    rows = await read_stats(hass, COST_SID)
    assert_continuous(rows, start, ts(2026, 10, 26, 8))
    assert [r["state"] for r in rows] == [0.5] * 24 + [1.0] * 25 + [2.0] * 8


async def test_cost_starts_with_the_first_price(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    assert await setup_entry(hass, make_entry(ELEC, prices="2026-12-05=2"))
    assert_continuous(await read_stats(hass, COST_SID), ts(2026, 12, 5), END)
    assert_continuous(await read_stats(hass, ELEC_SID), OCCUPATION, END)


async def test_price_change_rebuilds_cost_only(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry(ELEC, prices="2026-01-01=2")
    assert await setup_entry(hass, entry)
    before = await read_stats(hass, ELEC_SID)

    await reload(hass, entry, elec_prices="2026-12-01=3")
    cost = await read_stats(hass, COST_SID)
    assert_continuous(cost, ts(2026, 12, 1), END)  # rows under the old price are gone
    assert {r["state"] for r in cost} == {1.5}
    assert await read_stats(hass, ELEC_SID) == before

    await reload(hass, entry, elec_prices="")
    assert await read_stats(hass, COST_SID) == []
    assert await read_stats(hass, ELEC_SID) == before


async def test_rebuild_survives_a_failed_fetch(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    entry = make_entry(prices="2026-01-01=2")
    assert await setup_entry(hass, entry)
    await read_stats(hass, COST_SID)
    api.data_status[101] = 503
    await reload(hass, entry, elec_prices="2026-01-01=3")
    assert await read_stats(hass, COST_SID) == []
    api.data_status.clear()
    await advance(hass, freezer, datetime(2026, 12, 16, 14, 15, tzinfo=TZ))
    cost = await read_stats(hass, COST_SID)
    assert_continuous(cost, OCCUPATION, END + HOUR)
    assert {r["state"] for r in cost} == {1.5}


async def test_price_changed_while_meter_was_deselected(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry(prices="2026-01-01=2")
    assert await setup_entry(hass, entry)
    await read_stats(hass, COST_SID)
    await reload(hass, entry, meters=["292_hw"], elec_prices="2026-01-01=3")
    assert await read_stats(hass, COST_SID) == []
    await reload(hass, entry, meters=["101_elec", "292_hw"])
    cost = await read_stats(hass, COST_SID)
    assert_continuous(cost, OCCUPATION, END)
    assert {r["state"] for r in cost} == {1.5}
