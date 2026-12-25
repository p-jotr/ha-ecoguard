"""A fake EcoGuard backend and helpers shared by the tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import re
from typing import Any
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.recorder.common import async_wait_recording_done
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker, AiohttpClientMockResponse

from custom_components.ecoguard.const import BASE_URL, DOMAIN
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

TZ = ZoneInfo("Europe/Stockholm")
HOUR = 3600
CODE = "BRFExample"
USERNAME = "123-4-5678"
PASSWORD = "secret-password"

ELEC_SID = "ecoguard:elec_brfexample_mp101"
COST_SID = "ecoguard:elec_cost_brfexample_mp101"
HW_SID = "ecoguard:hw_brfexample_mp292"

ELEC = {"id": 101, "utility": "ELEC", "node": 900, "name": "Elenergi", "serial": "12345678",
        "type": "Electric", "key": "101_elec", "suffix": ""}
HW = {"id": 292, "utility": "HW", "node": 900, "name": "Varmvatten", "serial": "70011223",
      "type": "Water", "key": "292_hw", "suffix": ""}


def ts(*args: int) -> int:
    """Unix time of a Stockholm wall clock time."""
    return int(datetime(*args, tzinfo=TZ).timestamp())


# Default clock: Wednesday 2026-12-16 13:20 in Stockholm. Moved in on 28 November.
NOW = datetime(2026, 12, 16, 13, 20, tzinfo=TZ)
OCCUPATION = ts(2026, 11, 28)


def installation(meter: dict[str, Any], *utils: str, **extra: Any) -> dict[str, Any]:
    return {
        "Registers": [{"Register": n, "UtilityCode": u} for n, u in enumerate(utils or (meter["utility"],))],
        "DeviceTypeDisplay": meter["type"], "ExternalKey": meter["serial"], "NodeID": meter["node"],
        "MeasuringPointID": meter["id"], "To": None, **extra,
    }


class FakeEcoGuard:
    """Answers like the EcoGuard API. Tests mutate its attributes."""

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self.mocker = mocker
        self.password = PASSWORD
        self.token_status: int | None = None  # overrides the normal /token answer
        self.expires_in = 3600
        self.user: Any = {"ObjectNumber": USERNAME, "NodeID": "900", "Domains": [{"Code": CODE}],
                          "OccupationDate": OCCUPATION}
        self.installations: Any = [installation(ELEC), installation(HW)]
        self.points: Any = [{"ID": 101, "Name": "Elenergi"}, {"ID": 292, "Name": "Varmvatten"}]
        self.meters_status = 200
        self.units = {"ELEC": "kwh", "HW": "m3", "CW": "m3", "HEAT": "kwh"}
        # (measuring point, utility) -> value for the hour starting at a unix time
        self.value: dict[tuple[int, str], Callable[[int], float | None]] = {
            (101, "ELEC"): lambda _t: 0.5,
            (292, "HW"): lambda _t: 0.01,
        }
        self.overrides: dict[tuple[int, str], dict[int, float | None]] = {}
        self.published_until: int | None = None  # hours from here on are not in the answer
        self.data_status: dict[int, int] = {}  # measuring point -> HTTP status
        self.data_exc: Exception | None = None
        self.reject_tokens = 0  # answer this many GETs with 401
        self.tokens = 0
        self.token_forms: list[dict[str, str]] = []
        self.headers_seen: list[str] = []
        mocker.post(f"{BASE_URL}/token", side_effect=self._token)
        mocker.get(re.compile(re.escape(BASE_URL) + "/api/"), side_effect=self._get)

    def _reply(self, method: str, url: Any, status: int = 200, json: Any = None,
               exc: Exception | None = None) -> AiohttpClientMockResponse:
        if json is None:
            return AiohttpClientMockResponse(method, url, status=status, text="null" if status == 200 else "error",
                                             exc=exc)
        return AiohttpClientMockResponse(method, url, status=status, json=json, exc=exc)

    async def _token(self, method: str, url: Any, data: dict[str, str]) -> AiohttpClientMockResponse:
        self.token_forms.append(dict(data))
        if self.token_status is not None:
            return self._reply(method, url, self.token_status)
        if data["domain"].lower() != CODE.lower():
            return self._reply(method, url, 500)
        if data["password"] != self.password:
            return self._reply(method, url, 400)
        self.tokens += 1
        return self._reply(method, url, json={"access_token": f"token-{self.tokens}", "expires_in": self.expires_in})

    async def _get(self, method: str, url: Any, _data: Any) -> AiohttpClientMockResponse:
        self.headers_seen.append(self.mocker.mock_calls[-1][3]["Authorization"])
        if self.reject_tokens:
            self.reject_tokens -= 1
            return self._reply(method, url, 401)
        path = url.path
        if path == "/api/users/self":
            return self._reply(method, url, json=self.user)
        if path in (f"/api/{CODE}/installations", f"/api/{CODE}/measuringpoints"):
            if self.meters_status != 200:
                return self._reply(method, url, self.meters_status)
            return self._reply(method, url, json=self.installations if "installations" in path else self.points)
        assert path == f"/api/{CODE}/data", path
        return self._series(method, url)

    def _series(self, method: str, url: Any) -> AiohttpClientMockResponse:
        q = {k: v[0] for k, v in parse_qs(url.query_string).items()}
        assert q["interval"] == "H"
        assert q["grouping"] == "measuringpoint"
        mp, util = int(q["measuringpointid"]), q["utl"].removesuffix("[con]")
        assert q["utl"] == f"{util}[con]"
        if self.data_exc:
            return self._reply(method, url, exc=self.data_exc)
        if status := self.data_status.get(mp):
            return self._reply(method, url, status)
        start, end = int(q["from"]), int(q["to"])
        if self.published_until is not None:
            end = min(end, self.published_until)
        fixed = self.overrides.get((mp, util), {})
        values = [{"Time": t, "Value": fixed[t] if t in fixed else self.value[mp, util](t)}
                  for t in range(start, end, HOUR)]
        return self._reply(method, url, json=[
            {"ID": mp, "Result": [{"Utl": util, "Func": "con", "Unit": self.units[util], "Values": values}]}])

    def data_calls(self) -> list[dict[str, int | str]]:
        """Query of every /data request so far."""
        return [dict(c[1].query) for c in self.mocker.mock_calls if c[1].path.endswith("/data")]


def make_entry(*meters: dict[str, Any], prices: str = "", selected: list[str] | None = None,
               **data: Any) -> MockConfigEntry:
    meters = meters or (ELEC, HW)
    return MockConfigEntry(
        domain=DOMAIN, title=f"EcoGuard {USERNAME}", unique_id="brfexample_900", version=1, minor_version=3,
        data={"username": USERNAME, "password": PASSWORD, "domain_code": CODE, "node_id": 900,
              "occupation_date": OCCUPATION, "object_number": USERNAME, **data},
        options={"meters": selected if selected is not None else [m["key"] for m in meters],
                 "elec_prices": prices, "meter_info": {m["key"]: m for m in meters}})


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    if entry.entry_id not in {e.entry_id for e in hass.config_entries.async_entries(DOMAIN)}:
        entry.add_to_hass(hass)
    ok = await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return ok


async def advance(hass: HomeAssistant, freezer: Any, to: datetime | timedelta) -> None:
    """Move the clock and run whatever is due by then."""
    if isinstance(to, timedelta):
        freezer.tick(to)
    else:
        freezer.move_to(to)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def read_stats(hass: HomeAssistant, sid: str) -> list[dict[str, Any]]:
    """All hourly rows of a statistic: [{start, state, sum}]."""
    await async_wait_recording_done(hass)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, dt_util.utc_from_timestamp(0), None, {sid}, "hour", None, {"state", "sum"})
    return rows.get(sid, [])


def assert_continuous(rows: list[dict[str, Any]], start: int, end: int) -> None:
    """One row per hour in [start, end), and every sum is the previous one plus the hour's value."""
    assert [int(r["start"]) for r in rows] == list(range(start, end, HOUR))
    total = 0.0
    for r in rows:
        total += r["state"]
        assert abs(r["sum"] - total) < 0.01, f"sum jumps at {datetime.fromtimestamp(r['start'], TZ)}"
        total = r["sum"]


def state(hass: HomeAssistant, meter: dict[str, Any], key: str) -> str | None:
    """State of a meter's sensor, found by unique id."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"brfexample_mp{meter['id']}{meter['suffix']}_{key}")
    if entity_id is None:
        return None
    st = hass.states.get(entity_id)
    return st.state if st else None
