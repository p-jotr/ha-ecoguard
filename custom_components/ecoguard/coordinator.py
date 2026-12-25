"""Polls EcoGuard (one request per meter) and imports hourly long-term statistics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import hashlib
import logging
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util, slugify
from homeassistant.util.unit_conversion import EnergyConverter, VolumeConverter

from .api import EcoGuardApi, EcoGuardAuthError, EcoGuardError
from .const import (
    CONF_DOMAIN_CODE,
    CONF_METER_INFO,
    CONF_METERS,
    CONF_OCCUPATION,
    CONF_PRICES,
    DOMAIN,
    ENERGY_UTILS,
    FALLBACK_HISTORY_DAYS,
    RETRY_DELAYS,
)
from .prices import parse_prices, price_at

_LOGGER = logging.getLogger(__name__)
HOUR = 3600
REIMPORT_HOURS = 48  # minimum trailing window that is re-imported on every poll
SUM_CACHE_DAYS = 62
SENSOR_KEYS = ("today", "yesterday", "month", "last_reading")


@dataclass
class MeterData:
    today: float | None = None
    yesterday: float | None = None
    month: float | None = None
    cost_month: float | None = None
    last_hour: datetime | None = None


@dataclass
class EcoGuardData:
    meters: dict[str, MeterData] = field(default_factory=dict)


def store_for(hass: HomeAssistant, entry_id: str) -> Store:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


def _rev(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16] if text else ""


class EcoGuardCoordinator(DataUpdateCoordinator[EcoGuardData]):
    """Polled on a fixed minute each hour (see __init__.py), with retries after failures."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, tz: ZoneInfo) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry, update_interval=None)
        d = entry.data
        self.api = EcoGuardApi(async_get_clientsession(hass), d[CONF_USERNAME], d[CONF_PASSWORD], d[CONF_DOMAIN_CODE])
        self.domain_code: str = d[CONF_DOMAIN_CODE]
        self.slug = slugify(self.domain_code)
        self.occupation = int(d.get(CONF_OCCUPATION) or 0)
        self.tz = tz
        info: dict[str, dict[str, Any]] = entry.options.get(CONF_METER_INFO, {})
        self.meter_info = info
        self.meters = [info[k] for k in entry.options.get(CONF_METERS, []) if k in info]
        self.prices_text: str = entry.options.get(CONF_PRICES, "") or ""
        self.prices = parse_prices(self.prices_text)
        self._store = store_for(hass, entry.entry_id)
        self._state: dict[str, Any] = {}
        self._rebuild: set[str] = set()
        # statistic id -> {hour start: running sum after that hour}; avoids re-reading
        # sums the recorder may not have committed yet
        self._sums: dict[str, dict[int, float]] = {}
        self._retry_unsub: Callable[[], None] | None = None
        self._retry_count = 0
        self._failing: set[str] = set()
        self.auth_failed = False
        if not self.occupation:
            _LOGGER.info("EcoGuard account has no occupation date; importing the last %s days",
                         FALLBACK_HISTORY_DAYS)

    # ---- naming -------------------------------------------------------------------

    def uid_base(self, meter: dict[str, Any]) -> str:
        return f"{self.slug}_mp{meter['id']}{meter.get('suffix', '')}"

    def stat_id(self, meter: dict[str, Any], cost: bool = False) -> str:
        kind = meter["utility"].lower() + ("_cost" if cost else "")
        return f"{DOMAIN}:{kind}_{self.slug}_mp{meter['id']}"

    def display_name(self, meter: dict[str, Any]) -> str:
        same = [m for m in self.meters if m["name"] == meter["name"]]
        if len(same) > 1 and meter.get("serial"):
            return f"{meter['name']} {meter['serial']}"
        return meter["name"]

    def has_cost(self, meter: dict[str, Any]) -> bool:
        return meter["utility"] == "ELEC" and bool(self.prices)

    def expected_unique_ids(self) -> set[str]:
        ids = set()
        for m in self.meters:
            keys = (*SENSOR_KEYS, "cost_month") if self.has_cost(m) else SENSOR_KEYS
            ids.update(f"{self.uid_base(m)}_{k}" for k in keys)
        return ids

    def _meta(self, meter: dict[str, Any], cost: bool = False) -> StatisticMetaData:
        name = f"EcoGuard {self.display_name(meter)}"
        if cost:
            suffix = "kostnad" if (self.hass.config.language or "").startswith("sv") else "cost"
            return StatisticMetaData(mean_type=StatisticMeanType.NONE, has_sum=True, name=f"{name} {suffix}",
                                     source=DOMAIN, statistic_id=self.stat_id(meter, True),
                                     unit_class=None, unit_of_measurement="SEK")
        if meter["utility"] in ENERGY_UTILS:
            unit, cls = UnitOfEnergy.KILO_WATT_HOUR, EnergyConverter.UNIT_CLASS
        else:
            unit, cls = UnitOfVolume.CUBIC_METERS, VolumeConverter.UNIT_CLASS
        return StatisticMetaData(mean_type=StatisticMeanType.NONE, has_sum=True, name=name, source=DOMAIN,
                                 statistic_id=self.stat_id(meter), unit_class=cls, unit_of_measurement=unit)

    # ---- setup, scheduling ----------------------------------------------------------

    async def async_setup(self) -> None:
        """Clear cost statistics whose prices changed, so they are rebuilt from scratch."""
        self._state = await self._store.async_load() or {}
        revs: dict[str, str] = self._state.setdefault("cost_rev", {})
        legacy = self._state.pop("price_rev", None)  # v0.2: one rev for all meters
        want = _rev(self.prices_text)
        selected = {m["key"] for m in self.meters}
        stale = []
        for meter in self.meter_info.values():
            if meter["utility"] != "ELEC":
                continue
            sid = self.stat_id(meter, True)
            if sid not in revs and legacy is not None:
                revs[sid] = want if legacy == hashlib.sha1(self.prices_text.encode()).hexdigest() else "?"  # noqa: S324
            if revs.get(sid) != want:
                stale.append(sid)
                revs[sid] = want
                if want and meter["key"] in selected:
                    self._rebuild.add(sid)
        if stale:
            # Queued before any import, and the recorder works its queue in order.
            get_instance(self.hass).async_clear_statistics(stale)
        await self._store.async_save(self._state)

    async def async_poll(self, scheduled: bool = False) -> None:
        """Refresh; schedules a retry when it fails. scheduled=True for the hourly tick."""
        if self.auth_failed:
            return  # don't keep sending a rejected password; reauth reloads the entry
        self.async_cancel_retry()
        if scheduled:
            self._retry_count = 0
        await self.async_refresh()
        if self.last_update_success or self.auth_failed:
            self._retry_count = 0
        elif self._retry_count < len(RETRY_DELAYS):
            delay = RETRY_DELAYS[self._retry_count]
            self._retry_count += 1
            self._retry_unsub = async_call_later(self.hass, delay, self._retry)

    async def _retry(self, _now: datetime) -> None:
        self._retry_unsub = None
        await self.async_poll()

    @callback
    def async_cancel_retry(self) -> None:
        if self._retry_unsub:
            self._retry_unsub()
            self._retry_unsub = None

    # ---- statistics helpers -----------------------------------------------------------

    async def _last_start(self, sid: str) -> int | None:
        if self._sums.get(sid):
            return max(self._sums[sid])
        last = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, sid, True, {"sum"})
        return int(last[sid][0]["start"]) if last else None

    async def _sum_before(self, sid: str, ts: int, first: int) -> float:
        """Running sum of the newest row that starts before ts (0 if there is none)."""
        cached = self._sums.get(sid, {})
        if ts - HOUR in cached:
            return cached[ts - HOUR]
        rec = get_instance(self.hass)
        for start in (ts - 31 * 24 * HOUR, min(first, ts) - HOUR):
            rows = (await rec.async_add_executor_job(
                statistics_during_period, self.hass, dt_util.utc_from_timestamp(start),
                dt_util.utc_from_timestamp(ts), {sid}, "hour", None, {"sum"})).get(sid) or []
            rows = [r for r in rows if r.get("sum") is not None]
            if rows:
                return float(max(rows, key=lambda r: r["start"])["sum"])
        return 0.0

    def _import(self, meta: StatisticMetaData, start: int, end: int, base: float,
                value: Callable[[int], float | None]) -> None:
        """Write hours start..end (inclusive). Hours without a value are written as 0."""
        sid = meta["statistic_id"]
        cache = {t: s for t, s in self._sums.get(sid, {}).items() if t < start}
        cache[start - HOUR] = base
        total = base
        stats: list[StatisticData] = []
        for t in range(start, end + 1, HOUR):
            v = value(t) or 0.0
            total = round(total + v, 4)
            cache[t] = total
            stats.append(StatisticData(start=dt_util.utc_from_timestamp(t), state=v, sum=total))
        horizon = end - SUM_CACHE_DAYS * 24 * HOUR
        self._sums[sid] = {t: s for t, s in cache.items() if t >= horizon}
        if stats:
            async_add_external_statistics(self.hass, meta, stats)

    def _window_start(self, last: int | None, first: int, window: int) -> int:
        if last is None:
            return first
        return max(first, min(window, last + HOUR - REIMPORT_HOURS * HOUR))

    # ---- update ---------------------------------------------------------------------

    async def _async_update_data(self) -> EcoGuardData:
        now = dt_util.now(self.tz)
        now_hour = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today = int(midnight.timestamp())
        yday = int((midnight - timedelta(days=1)).timestamp())
        month = int(midnight.replace(day=1).timestamp())
        if self.occupation:
            first = self.occupation - self.occupation % HOUR
        else:
            first = int((midnight - timedelta(days=FALLBACK_HISTORY_DAYS)).timestamp())
        window = min(month, yday)  # re-imported on every poll: catches late corrections

        out = EcoGuardData()
        failed: list[str] = []
        for m in self.meters:
            try:
                out.meters[m["key"]] = await self._update_meter(m, now_hour, today, yday, month, first, window)
                self._failing.discard(m["key"])
            except EcoGuardAuthError as err:
                self.auth_failed = True
                raise ConfigEntryAuthFailed(str(err)) from err
            except EcoGuardError as err:
                failed.append(m["key"])
                if m["key"] not in self._failing:
                    _LOGGER.warning("EcoGuard meter %s (%s) failed: %s", m["name"], m["key"], err)
                    self._failing.add(m["key"])
        if self.meters and len(failed) == len(self.meters):
            raise UpdateFailed(f"all {len(failed)} meters failed")
        return out

    async def _update_meter(self, m: dict[str, Any], now_hour: int, today: int, yday: int,
                            month: int, first: int, window: int) -> MeterData:
        sid = self.stat_id(m)
        imp = self._window_start(await self._last_start(sid), first, window)

        csid = self.stat_id(m, True)
        cost_from: int | None = None
        if self.has_cost(m):
            p0 = datetime.combine(self.prices[0][0], datetime.min.time(), self.tz)
            cfirst = max(first, int(p0.timestamp()))
            if cfirst < now_hour:
                last = None if csid in self._rebuild else await self._last_start(csid)
                cost_from = self._window_start(last, cfirst, window)

        fetch_from = min(imp, window, cost_from if cost_from is not None else imp)
        factor, raw = await self.api.series(self.domain_code, m["id"], m["utility"], fetch_from, now_hour)
        lo = max(fetch_from, first)  # nothing from before move-in, also not in "this month"
        vals = {t: round(float(v) * factor, 4) for t, v in raw if v is not None and lo <= t < now_hour}
        last_t = max(vals) if vals else None

        if last_t is not None and last_t >= imp:
            base = await self._sum_before(sid, imp, first)
            self._import(self._meta(m), imp, last_t, base, vals.get)
        if cost_from is not None and last_t is not None and last_t >= cost_from:
            cbase = 0.0 if csid in self._rebuild else await self._sum_before(csid, cost_from, first)

            def cost(t: int) -> float | None:
                p = price_at(self.prices, t, self.tz)
                v = vals.get(t)
                return None if p is None or v is None else round(v * p, 4)

            self._import(self._meta(m, True), cost_from, last_t, cbase, cost)
            self._rebuild.discard(csid)

        def period(start: int, end: int) -> float | None:
            hours = [v for t, v in vals.items() if start <= t < end]
            if hours:
                return round(sum(hours), 4)
            # nothing yet: fine early in the period, unknown once it should have data
            return 0.0 if now_hour - start <= 2 * HOUR and end > now_hour else None

        md = MeterData(
            today=period(today, now_hour + HOUR),
            yesterday=period(yday, today),
            month=period(month, now_hour + HOUR),
            last_hour=dt_util.utc_from_timestamp(last_t + HOUR) if last_t is not None else None,
        )
        if self.has_cost(m) and md.month is not None:
            priced = [(v, price_at(self.prices, t, self.tz)) for t, v in vals.items() if t >= month]
            if any(p is not None for _, p in priced) or not priced:
                md.cost_month = round(sum(v * p for v, p in priced if p is not None), 2)
        return md
