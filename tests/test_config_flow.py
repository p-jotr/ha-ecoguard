"""Setup, reauth and options flows."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.ecoguard.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .common import (
    CODE, COST_SID, ELEC, HW, OCCUPATION, PASSWORD, USERNAME, FakeEcoGuard, installation, make_entry, read_stats,
    setup_entry, state,
)

CREDENTIALS = {"username": USERNAME, "password": PASSWORD, "domain_code": CODE}


async def start(hass: HomeAssistant, **changes: str) -> dict[str, Any]:
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "user"
    return await submit(hass, flow, {**CREDENTIALS, **changes})


async def submit(hass: HomeAssistant, flow: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


def options_of(flow: dict[str, Any]) -> list[dict[str, str]]:
    return flow["data_schema"].schema["meters"].config["options"]


def suggested(flow: dict[str, Any], field: str) -> Any:
    key = next(k for k in flow["data_schema"].schema if k == field)
    return (key.description or {}).get("suggested_value")


async def test_full_flow(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    flow = await start(hass)
    assert flow["step_id"] == "meters"
    assert options_of(flow) == [
        {"value": "101_elec", "label": "Elenergi · Electricity · 12345678"},
        {"value": "292_hw", "label": "Varmvatten · Hot water · 70011223"}]
    assert suggested(flow, "meters") == ["101_elec", "292_hw"]

    done = await submit(hass, flow, {"meters": ["101_elec"], "elec_prices": "2026-01-01=1,5"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["title"] == f"EcoGuard {USERNAME}"
    assert done["data"] == {**CREDENTIALS, "node_id": 900, "occupation_date": OCCUPATION, "object_number": USERNAME}
    assert done["options"] == {"meters": ["101_elec"], "elec_prices": "2026-01-01=1,5",
                               "meter_info": {"101_elec": ELEC, "292_hw": HW}}
    entry = done["result"]
    assert entry.unique_id == "brfexample_900"
    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, ELEC, "today") == "6.5"
    assert state(hass, HW, "today") is None


async def test_input_is_normalised(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    """Spaces in the domain are dropped and the server's spelling of it is stored."""
    flow = await start(hass, username=f" {USERNAME} ", domain_code="brf example")
    assert flow["step_id"] == "meters"
    assert api.token_forms[0]["domain"] == "brfexample"
    done = await submit(hass, flow, {"meters": ["101_elec"]})
    assert done["data"]["domain_code"] == CODE
    assert done["data"]["username"] == USERNAME


@pytest.mark.parametrize(("setup", "error"), [
    ({"password": "changed"}, "invalid_auth"),
    ({"token_status": 500}, "invalid_auth"),
    ({"token_status": 503}, "cannot_connect"),
    ({"meters_status": 502}, "cannot_connect"),
    ({"user": {"NodeID": "900", "Domains": [{"Code": "A"}, {"Code": "B"}]}}, "domain_not_found"),
    ({"user": {"NodeID": "not a number"}}, "unknown"),
])
async def test_errors_then_recovery(
    hass: HomeAssistant, api: FakeEcoGuard, setup: dict[str, Any], error: str
) -> None:
    good = {k: getattr(api, k) for k in setup}
    for k, v in setup.items():
        setattr(api, k, v)
    flow = await start(hass)
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "user"
    assert flow["errors"] == {"base": error}
    assert suggested(flow, "username") == USERNAME
    assert suggested(flow, "password") is None

    for k, v in good.items():
        setattr(api, k, v)
    assert (await submit(hass, flow, CREDENTIALS))["step_id"] == "meters"


async def test_picks_matching_domain_of_several(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.user["Domains"] = [{"Code": "Other"}, {"Code": CODE}]
    flow = await start(hass)
    assert (await submit(hass, flow, {"meters": ["292_hw"]}))["data"]["domain_code"] == CODE


async def test_same_account_twice(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    make_entry().add_to_hass(hass)
    flow = await start(hass)
    assert flow["type"] is FlowResultType.ABORT
    assert flow["reason"] == "already_configured"


async def test_no_meters(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.installations = []
    flow = await start(hass)
    assert flow["type"] is FlowResultType.ABORT
    assert flow["reason"] == "no_meters"


async def test_meter_step_validation(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    flow = await start(hass)
    flow = await submit(hass, flow, {"meters": []})
    assert flow["errors"] == {"meters": "no_meter_selected"}
    flow = await submit(hass, flow, {"meters": ["292_hw"], "elec_prices": "1.5"})
    assert flow["errors"] == {"elec_prices": "bad_prices"}
    assert suggested(flow, "meters") == ["292_hw"]
    assert suggested(flow, "elec_prices") == "1.5"
    assert (await submit(hass, flow, {"meters": ["292_hw"]}))["type"] is FlowResultType.CREATE_ENTRY


async def test_reauth(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry()
    assert await setup_entry(hass, entry)
    api.password = "new-password"
    flow = await entry.start_reauth_flow(hass)
    assert flow["step_id"] == "reauth_confirm"
    assert flow["description_placeholders"]["username"] == USERNAME

    flow = await submit(hass, flow, {"password": "still wrong"})
    assert flow["errors"] == {"base": "invalid_auth"}
    api.token_status = 500  # the domain is known to be right, so this is an outage
    flow = await submit(hass, flow, {"password": "new-password"})
    assert flow["errors"] == {"base": "cannot_connect"}
    api.token_status = None
    flow = await submit(hass, flow, {"password": "new-password"})
    assert flow["type"] is FlowResultType.ABORT
    assert flow["reason"] == "reauth_successful"
    assert entry.data["password"] == "new-password"
    assert entry.state is ConfigEntryState.LOADED


async def options(hass: HomeAssistant, entry: Any, data: dict[str, Any] | None = None) -> dict[str, Any]:
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    return flow if data is None else await submit_options(hass, flow, data)


async def submit_options(hass: HomeAssistant, flow: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    result = await hass.config_entries.options.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_options_change_meters_and_price(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry(selected=["292_hw"])
    assert await setup_entry(hass, entry)
    flow = await options(hass, entry)
    assert flow["step_id"] == "init"
    assert suggested(flow, "meters") == ["292_hw"]
    flow = await submit_options(hass, flow, {"meters": []})
    assert flow["errors"] == {"meters": "no_meter_selected"}
    flow = await submit_options(hass, flow, {"meters": ["101_elec"], "elec_prices": "x"})
    assert flow["errors"] == {"elec_prices": "bad_prices"}
    flow = await submit_options(hass, flow, {"meters": ["101_elec"], "elec_prices": "2026-01-01=2"})
    assert flow["type"] is FlowResultType.CREATE_ENTRY

    # reloaded with the new selection
    assert state(hass, HW, "today") is None
    assert state(hass, ELEC, "today") == "6.5"
    assert state(hass, ELEC, "cost_month") is not None
    assert await read_stats(hass, COST_SID)

    # an emptied price field is absent from the submitted data
    await options(hass, entry, {"meters": ["101_elec"]})
    assert entry.options["elec_prices"] == ""
    assert state(hass, ELEC, "cost_month") is None


async def test_options_offer_new_and_vanished_meters(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry(HW)
    assert await setup_entry(hass, entry)
    api.installations = [installation(ELEC)]
    flow = await options(hass, entry)
    assert options_of(flow) == [
        {"value": "101_elec", "label": "Elenergi · Electricity · 12345678"},
        {"value": "292_hw", "label": "Varmvatten · Hot water · 70011223 (no longer reported)"}]
    await submit_options(hass, flow, {"meters": ["101_elec", "292_hw"]})
    assert entry.options["meters"] == ["101_elec", "292_hw"]
    assert set(entry.options["meter_info"]) == {"101_elec", "292_hw"}


async def test_options_work_while_api_is_down(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    entry = make_entry()
    assert await setup_entry(hass, entry)
    api.meters_status = 503
    flow = await options(hass, entry)
    assert [o["value"] for o in options_of(flow)] == ["101_elec", "292_hw"]
    flow = await submit_options(hass, flow, {"meters": ["101_elec"]})
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["meters"] == ["101_elec"]
