"""Setup, scheduling, cleanup and migration."""

from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from custom_components.ecoguard.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .common import (
    COST_SID, ELEC, ELEC_SID, HW, TZ, FakeEcoGuard, advance, make_entry, read_stats, setup_entry, state,
)

NEXT_POLL = datetime(2026, 12, 16, 14, 15, tzinfo=TZ)  # safely after the hh:10-hh:14 slot


async def test_setup_and_unload(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    entry = make_entry()
    assert await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert len(api.data_calls()) == 2  # one request per meter, backfill included

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    await advance(hass, freezer, NEXT_POLL)
    assert len(api.data_calls()) == 2


async def test_polls_once_per_hour_in_its_slot(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    assert await setup_entry(hass, make_entry(ELEC))
    await advance(hass, freezer, datetime(2026, 12, 16, 14, 9, 59, tzinfo=TZ))
    assert len(api.data_calls()) == 1
    await advance(hass, freezer, NEXT_POLL)
    assert len(api.data_calls()) == 2
    assert state(hass, ELEC, "today") == "7.0"
    await advance(hass, freezer, datetime(2026, 12, 16, 15, 9, 59, tzinfo=TZ))
    assert len(api.data_calls()) == 2


async def test_polling_can_be_disabled(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    entry = make_entry(ELEC)
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, pref_disable_polling=True)
    assert await setup_entry(hass, entry)
    await advance(hass, freezer, NEXT_POLL)
    assert len(api.data_calls()) == 1


async def test_setup_retried_when_api_is_down(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.token_status = 500
    entry = make_entry()
    assert not await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.config_entries.flow.async_progress()


async def test_wrong_password_starts_reauth(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.password = "changed"
    entry = make_entry()
    assert not await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert [f["context"]["source"] for f in hass.config_entries.flow.async_progress()] == ["reauth"]


async def test_password_change_while_running_starts_reauth(
    hass: HomeAssistant, api: FakeEcoGuard, freezer: Any
) -> None:
    api.expires_in = 600  # so that the next poll has to log in again
    assert await setup_entry(hass, make_entry())
    api.password = "changed"
    await advance(hass, freezer, NEXT_POLL)
    assert [f["context"]["source"] for f in hass.config_entries.flow.async_progress()] == ["reauth"]


async def test_failed_poll_is_retried(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    assert await setup_entry(hass, make_entry(ELEC))
    api.data_status[101] = 503
    await advance(hass, freezer, NEXT_POLL)
    assert len(api.data_calls()) == 2
    assert state(hass, ELEC, "today") == "unavailable"
    await advance(hass, freezer, timedelta(seconds=290))
    assert len(api.data_calls()) == 2
    api.data_status.clear()
    await advance(hass, freezer, timedelta(seconds=15))
    assert len(api.data_calls()) == 3
    assert state(hass, ELEC, "today") == "7.0"
    await advance(hass, freezer, timedelta(minutes=20))  # success: no further retries
    assert len(api.data_calls()) == 3


async def test_retry_is_cancelled_on_unload(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    entry = make_entry(ELEC)
    assert await setup_entry(hass, entry)
    api.data_status[101] = 503
    await advance(hass, freezer, NEXT_POLL)
    await hass.config_entries.async_unload(entry.entry_id)
    await advance(hass, freezer, timedelta(minutes=10))
    assert len(api.data_calls()) == 2


async def test_deselected_meter_is_removed(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry(prices="2026-01-01=2")
    assert await setup_entry(hass, entry)
    ents, devs = er.async_get(hass), dr.async_get(hass)
    assert len(er.async_entries_for_config_entry(ents, entry.entry_id)) == 9
    assert len(dr.async_entries_for_config_entry(devs, entry.entry_id)) == 2

    hass.config_entries.async_update_entry(entry, options={**entry.options, "meters": ["292_hw"]})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert {e.unique_id for e in er.async_entries_for_config_entry(ents, entry.entry_id)} == {
        f"brfexample_mp292_{k}" for k in ("today", "yesterday", "month", "last_reading")}
    assert [d.identifiers for d in dr.async_entries_for_config_entry(devs, entry.entry_id)] == [
        {(DOMAIN, "brfexample_mp292")}]
    assert await read_stats(hass, ELEC_SID)  # history stays


async def test_remove_entry(hass: HomeAssistant, api: FakeEcoGuard, hass_storage: dict[str, Any]) -> None:
    entry = make_entry(ELEC)
    assert await setup_entry(hass, entry)
    assert f"{DOMAIN}.{entry.entry_id}" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.{entry.entry_id}" not in hass_storage
    assert await read_stats(hass, ELEC_SID)


@pytest.mark.parametrize("price_changed", [False, True])
async def test_migration_from_v0_2(
    hass: HomeAssistant, api: FakeEcoGuard, hass_storage: dict[str, Any], price_changed: bool
) -> None:
    """Same ids after the upgrade, and cost is only rebuilt when the price differs."""
    prices = "2026-01-01=2"
    assert await setup_entry(hass, first := make_entry(prices=prices))
    before = await read_stats(hass, COST_SID)
    await hass.config_entries.async_remove(first.entry_id)
    await hass.async_block_till_done()

    entry = make_entry(prices=prices)
    old = [{k: v for k, v in m.items() if k not in ("key", "suffix")} for m in (ELEC, HW)]
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, minor_version=2, options={
        "meters": ["101", "292"], "elec_prices": prices, "meter_info": {str(m["id"]): m for m in old}})
    rev = hashlib.sha1((prices + ("0" if price_changed else "")).encode()).hexdigest()
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}.{entry.entry_id}", "data": {"price_rev": rev}}
    calls = len(api.data_calls())
    assert await setup_entry(hass, entry)

    assert entry.minor_version == 3
    assert entry.options["meters"] == ["101_elec", "292_hw"]
    assert entry.options["meter_info"] == {"101_elec": ELEC, "292_hw": HW}
    assert state(hass, ELEC, "today") == "6.5"
    fetched_from = int(api.data_calls()[calls]["from"])
    assert (fetched_from == before[0]["start"]) is price_changed
    assert await read_stats(hass, COST_SID) == before


async def test_newer_entry_version_is_refused(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, version=2)
    assert not await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


def test_translations_have_the_same_keys() -> None:
    def keys(node: Any, path: str = "") -> set[str]:
        if not isinstance(node, dict):
            return {path}
        return {k for name, child in node.items() for k in keys(child, f"{path}/{name}")}

    folder = Path(__file__).parent.parent / "custom_components/ecoguard/translations"
    en, sv = (json.loads((folder / f"{lang}.json").read_text()) for lang in ("en", "sv"))
    assert keys(en) == keys(sv)
