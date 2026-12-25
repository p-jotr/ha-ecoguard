"""Async client for the EcoGuard Curves API."""

from __future__ import annotations

import logging
import time
from typing import Any

import aiohttp

from .const import BASE_URL, SUPPORTED_UTILS

_LOGGER = logging.getLogger(__name__)

# API units -> (HA unit, factor to that unit)
UNITS: dict[str, tuple[str, float]] = {
    "kwh": ("kWh", 1.0),
    "mwh": ("kWh", 1000.0),
    "wh": ("kWh", 0.001),
    "m3": ("m³", 1.0),
    "l": ("m³", 0.001),
}


class EcoGuardError(Exception):
    """API unreachable or returned something unexpected."""


class EcoGuardAuthError(EcoGuardError):
    """Credentials rejected."""


class EcoGuardApi:
    """Token-based client. One instance per config entry or flow."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        domain: str,
        *,
        unproven_domain: bool = False,
    ) -> None:
        self._s = session
        self._user = username
        self._pw = password
        self._domain = domain
        # During setup the domain is unverified, and EcoGuard answers an unknown
        # domain with HTTP 500. For a working entry a 500 is just an outage.
        self._unproven_domain = unproven_domain
        self._token: str | None = None
        self._expires = 0.0

    async def _auth(self) -> None:
        data = {"grant_type": "password", "username": self._user, "password": self._pw, "domain": self._domain}
        try:
            async with self._s.post(f"{BASE_URL}/token", data=data, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status in (400, 401) or (r.status == 500 and self._unproven_domain):
                    raise EcoGuardAuthError(f"login rejected (HTTP {r.status})")
                if r.status != 200:
                    raise EcoGuardError(f"login failed (HTTP {r.status})")
                j = await r.json(content_type=None)
            self._token = str(j["access_token"])
            self._expires = time.time() + int(j.get("expires_in", 3600)) - 120
        except EcoGuardError:
            raise
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as err:
            raise EcoGuardError(f"login failed: {type(err).__name__}") from err

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a JSON resource, logging in or refreshing the token when needed."""
        for attempt in (1, 2):
            if not self._token or time.time() > self._expires:
                await self._auth()
            headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
            try:
                async with self._s.get(
                    f"{BASE_URL}{path}", params=params, headers=headers, timeout=aiohttp.ClientTimeout(total=60)
                ) as r:
                    if r.status == 401 and attempt == 1:
                        self._token = None
                        continue
                    if r.status != 200:
                        _LOGGER.debug("GET %s -> %s: %s", path, r.status, (await r.text())[:300])
                        raise EcoGuardError(f"GET {path} failed (HTTP {r.status})")
                    return await r.json(content_type=None)
            except EcoGuardError:
                raise
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise EcoGuardError(f"GET {path} failed: {type(err).__name__}") from err
        raise EcoGuardError(f"GET {path} failed (HTTP 401 after new login)")

    async def user(self) -> dict[str, Any]:
        j = await self.get("/api/users/self")
        if not isinstance(j, dict) or "NodeID" not in j:
            raise EcoGuardError("unexpected user payload")
        return j

    async def meters(self, domain_code: str) -> list[dict[str, Any]]:
        """Mounted meters with a supported utility: one entry per (measuring point, utility)."""
        inst = await self.get(f"/api/{domain_code}/installations") or []
        points = await self.get(f"/api/{domain_code}/measuringpoints") or []
        try:
            names = {mp["ID"]: mp.get("Name") for mp in points}
            found: list[dict[str, Any]] = []
            seen: set[str] = set()
            for i in inst:
                if i.get("To"):  # device unmounted
                    continue
                mp = int(i["MeasuringPointID"])
                utils = [reg.get("UtilityCode") for reg in i.get("Registers") or []]
                for util in dict.fromkeys(u for u in utils if u):
                    if util not in SUPPORTED_UTILS:
                        _LOGGER.debug("Skipping unsupported utility %s on measuring point %s", util, mp)
                        continue
                    # several devices on one point share its data: list the point once
                    if (key := meter_key(mp, util)) in seen:
                        continue
                    seen.add(key)
                    found.append({"id": mp, "utility": util, "node": i.get("NodeID"),
                                  "name": names.get(mp) or util, "serial": i.get("ExternalKey"),
                                  "type": i.get("DeviceTypeDisplay")})
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise EcoGuardError(f"unexpected installations payload: {err}") from err
        # Points with several utilities get a suffix in their ids; single ones keep the plain id.
        per_point: dict[int, int] = {}
        for m in found:
            per_point[m["id"]] = per_point.get(m["id"], 0) + 1
        for m in found:
            m["key"] = meter_key(m["id"], m["utility"])
            m["suffix"] = f"_{m['utility'].lower()}" if per_point[m["id"]] > 1 else ""
        return sorted(found, key=lambda m: (m["id"], m["utility"]))

    async def series(
        self, domain_code: str, mp_id: int, utl: str, start: int, end: int
    ) -> tuple[float, list[tuple[int, float | None]]]:
        """Hourly consumption. Returns (factor to HA unit, [(hour start, value or None)])."""
        j = await self.get(f"/api/{domain_code}/data", {
            "measuringpointid": mp_id, "from": start, "to": end, "interval": "H",
            "grouping": "measuringpoint", "utl": f"{utl}[con]",
        })
        if not j:
            return 1.0, []
        try:
            for res in j[0].get("Result", []):
                if res.get("Utl") == utl and res.get("Func") == "con":
                    unit = str(res.get("Unit") or "").lower()
                    if unit not in UNITS:
                        raise EcoGuardError(f"unsupported unit {unit!r} for {utl}")
                    return UNITS[unit][1], [(int(v["Time"]), v["Value"]) for v in res.get("Values", [])]
        except (KeyError, TypeError, ValueError, IndexError, AttributeError) as err:
            raise EcoGuardError(f"unexpected data payload: {err}") from err
        return 1.0, []


def meter_key(mp_id: int, utility: str) -> str:
    return f"{mp_id}_{utility.lower()}"
