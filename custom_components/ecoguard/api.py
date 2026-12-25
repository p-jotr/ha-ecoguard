"""Minimal async client for the EcoGuard Curves API."""
from __future__ import annotations

import time
from typing import Any

import aiohttp

from .const import BASE_URL


class EcoGuardAuthError(Exception):
    """Invalid credentials."""


class EcoGuardError(Exception):
    """Other API error."""


class EcoGuardApi:
    def __init__(self, session: aiohttp.ClientSession, username: str, password: str, domain: str) -> None:
        self._s = session
        self._user = username
        self._pw = password
        self._domain = domain
        self._token: str | None = None
        self._expires = 0.0

    async def _auth(self) -> None:
        data = {"grant_type": "password", "username": self._user, "password": self._pw, "domain": self._domain}
        async with self._s.post(f"{BASE_URL}/token", data=data, timeout=aiohttp.ClientTimeout(total=30)) as r:
            if r.status in (400, 401, 500):
                # The API answers 500 for an unknown domain and 400 for wrong password
                raise EcoGuardAuthError(f"auth failed ({r.status})")
            if r.status != 200:
                raise EcoGuardError(f"token http {r.status}")
            j = await r.json(content_type=None)
        self._token = j["access_token"]
        self._expires = time.time() + int(j.get("expires_in", 3600)) - 120

    async def get(self, path: str, params: dict[str, Any] | None = None, _retry: bool = True) -> Any:
        if not self._token or time.time() > self._expires:
            await self._auth()
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        try:
            async with self._s.get(f"{BASE_URL}{path}", params=params, headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=60)) as r:
                if r.status == 401 and _retry:
                    self._token = None
                    return await self.get(path, params, False)
                if r.status != 200:
                    raise EcoGuardError(f"GET {path} http {r.status}: {(await r.text())[:200]}")
                return await r.json(content_type=None)
        except aiohttp.ClientError as err:
            raise EcoGuardError(str(err)) from err

    async def user(self) -> dict:
        return await self.get("/api/users/self")

    async def meters(self, domain_code: str) -> list[dict[str, Any]]:
        """All measuring points the user can see, with utility type (2 requests)."""
        inst = await self.get(f"/api/{domain_code}/installations")
        names = {mp["ID"]: mp["Name"] for mp in await self.get(f"/api/{domain_code}/measuringpoints") or []}
        out: dict[int, dict[str, Any]] = {}
        for i in inst or []:
            if i.get("To"):  # unmounted device
                continue
            mp = i["MeasuringPointID"]
            for reg in i.get("Registers") or []:
                out[mp] = {"id": mp, "utility": reg["UtilityCode"], "node": i.get("NodeID"),
                           "name": names.get(mp, reg["UtilityCode"]), "serial": i.get("ExternalKey"),
                           "type": i.get("DeviceTypeDisplay")}
        return sorted(out.values(), key=lambda m: m["id"])

    async def series(self, domain_code: str, mp_id: int, utl: str, func: str,
                     start: int, end: int, interval: str = "H") -> list[tuple[int, float | None]]:
        j = await self.get(f"/api/{domain_code}/data", {
            "measuringpointid": mp_id, "from": start, "to": end, "interval": interval,
            "grouping": "measuringpoint", "utl": f"{utl}[{func}]",
        })
        if not j:
            return []
        for res in j[0].get("Result", []):
            if res.get("Utl") == utl and res.get("Func") == func:
                return [(v["Time"], v["Value"]) for v in res.get("Values", [])]
        return []
