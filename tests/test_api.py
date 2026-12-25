"""The HTTP client."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import aiohttp
import pytest

from custom_components.ecoguard.api import EcoGuardApi, EcoGuardAuthError, EcoGuardError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .common import CODE, ELEC, HOUR, HW, PASSWORD, USERNAME, FakeEcoGuard, installation, ts


def client(hass: HomeAssistant, password: str = PASSWORD, domain: str = CODE, **kw: Any) -> EcoGuardApi:
    return EcoGuardApi(async_get_clientsession(hass), USERNAME, password, domain, **kw)


async def test_login_form_and_token_reuse(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    c = client(hass)
    assert (await c.user())["NodeID"] == "900"
    await c.user()
    assert api.token_forms == [
        {"grant_type": "password", "username": USERNAME, "password": PASSWORD, "domain": CODE}]
    assert api.headers_seen == ["Bearer token-1", "Bearer token-1"]


async def test_token_renewed_before_it_expires(hass: HomeAssistant, api: FakeEcoGuard, freezer: Any) -> None:
    c = client(hass)
    await c.user()
    freezer.tick(timedelta(seconds=3600 - 60))
    await c.user()
    assert api.headers_seen == ["Bearer token-1", "Bearer token-2"]


async def test_rejected_token_logs_in_again_once(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    c = client(hass)
    api.reject_tokens = 1
    await c.user()
    assert api.headers_seen == ["Bearer token-1", "Bearer token-2"]
    api.reject_tokens = 5
    with pytest.raises(EcoGuardError) as err:
        await c.user()
    assert not isinstance(err.value, EcoGuardAuthError)
    assert api.reject_tokens == 3  # two attempts, no endless loop


async def test_wrong_password(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    with pytest.raises(EcoGuardAuthError):
        await client(hass, password="nope").user()


async def test_http_500_means_bad_domain_only_while_unproven(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    with pytest.raises(EcoGuardAuthError):
        await client(hass, domain="Nowhere", unproven_domain=True).user()
    with pytest.raises(EcoGuardError) as err:
        await client(hass, domain="Nowhere").user()
    assert not isinstance(err.value, EcoGuardAuthError)


@pytest.mark.parametrize("exc", [aiohttp.ClientConnectionError(), TimeoutError()])
async def test_network_errors(hass: HomeAssistant, api: FakeEcoGuard, exc: Exception) -> None:
    api.data_exc = exc
    with pytest.raises(EcoGuardError):
        await client(hass).series(CODE, 101, "ELEC", 0, HOUR)


async def test_unexpected_payloads(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    c = client(hass)
    api.user = ["not", "a", "dict"]
    with pytest.raises(EcoGuardError):
        await c.user()
    api.installations = [{"Registers": [{"UtilityCode": "ELEC"}]}]  # no MeasuringPointID
    with pytest.raises(EcoGuardError):
        await c.meters(CODE)


async def test_meters(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.installations = [
        installation(HW),
        installation(ELEC),
        installation({**ELEC, "id": 300, "serial": "old"}, To=1700000000),  # unmounted
        installation({**ELEC, "id": 301}, "TEMP"),  # unsupported
        installation({**ELEC, "id": 302, "serial": None}, "HEAT"),  # no name
    ]
    assert await client(hass).meters(CODE) == [
        ELEC, HW,
        {**ELEC, "id": 302, "serial": None, "utility": "HEAT", "name": "HEAT", "key": "302_heat"},
    ]


async def test_point_with_two_utilities(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.installations = [installation(ELEC, "HEAT", "CW")]
    meters = await client(hass).meters(CODE)
    assert [(m["key"], m["suffix"]) for m in meters] == [("101_cw", "_cw"), ("101_heat", "_heat")]


async def test_one_entry_per_point_and_utility(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    """Two mounted devices on one point share the point's data, so they are one meter."""
    api.installations = [installation(ELEC), installation({**ELEC, "serial": "50059999"})]
    meters = await client(hass).meters(CODE)
    assert [(m["key"], m["suffix"]) for m in meters] == [("101_elec", "")]


@pytest.mark.parametrize(("unit", "factor"), [
    ("kwh", 1.0), ("kWh", 1.0), ("MWh", 1000.0), ("Wh", 0.001), ("m3", 1.0), ("l", 0.001)])
async def test_series_units(hass: HomeAssistant, api: FakeEcoGuard, unit: str, factor: float) -> None:
    api.units["ELEC"] = unit
    t = ts(2026, 12, 1)
    api.overrides[101, "ELEC"] = {t + HOUR: None}
    assert await client(hass).series(CODE, 101, "ELEC", t, t + 2 * HOUR) == (factor, [(t, 0.5), (t + HOUR, None)])


async def test_series_unknown_unit(hass: HomeAssistant, api: FakeEcoGuard) -> None:
    api.units["ELEC"] = "furlong"
    with pytest.raises(EcoGuardError, match="furlong"):
        await client(hass).series(CODE, 101, "ELEC", 0, HOUR)
