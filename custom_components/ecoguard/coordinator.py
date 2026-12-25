"""Coordinator: polls EcoGuard (1 request per meter) and imports hourly statistics."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import hashlib
import logging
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
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter, VolumeConverter

from .api import EcoGuardApi, EcoGuardAuthError, EcoGuardError
from .const import (
    CONF_DOMAIN_CODE, CONF_METERS, CONF_OCCUPATION, CONF_PRICES, DOMAIN, ENERGY_UTILS, TZ, UTILITY_NAMES,
)
from .prices import parse_prices, price_at

_LOGGER = logging.getLogger(__name__)
HOUR = 3600
REIMPORT_HOURS = 48  # values for recent hours can be corrected upstream


@dataclass
class MeterData:
    today: float | None = None
    yesterday: float | None = None
    month: float | None = None
    cost_month: float | None = None
    last_hour: datetime | None = None


@dataclass
class EcoGuardData:
    meters: dict[int, MeterData] = field(default_factory=dict)


class EcoGuardCoordinator(DataUpdateCoordinator[EcoGuardData]):
    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry, update_interval=None)
        d = entry.data
        self.api = EcoGuardApi(async_get_clientsession(hass), d[CONF_USERNAME], d[CONF_PASSWORD], d[CONF_DOMAIN_CODE])
        self.domain_code = d[CONF_DOMAIN_CODE]
        self.occupation = int(d.get(CONF_OCCUPATION) or 0)
        self.tz = ZoneInfo(TZ)
        info = entry.options.get("meter_info", {})
        self.meters = [info[m] for m in entry.options.get(CONF_METERS, []) if m in info]
        self.prices_text = entry.options.get(CONF_PRICES, "") or ""
        self.prices = parse_prices(self.prices_text)
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._state: dict = {}
        self._rebuild_cost = False

    def stat_id(self, meter: dict, cost: bool = False) -> str:
        kind = f"{meter['utility'].lower()}_cost" if cost else meter["utility"].lower()
        return f"{DOMAIN}:{kind}_{self.domain_code.lower()}_mp{meter['id']}"

    def has_cost(self, meter: dict) -> bool:
        return meter["utility"] == "ELEC" and bool(self.prices)

    def _meta(self, meter: dict, cost: bool = False) -> StatisticMetaData:
        name = f"EcoGuard {meter['name']}"
        if cost:
            return StatisticMetaData(mean_type=StatisticMeanType.NONE, has_sum=True, name=f"{name} kostnad",
                                     source=DOMAIN, statistic_id=self.stat_id(meter, True),
                                     unit_class=None, unit_of_measurement="SEK")
        if meter["utility"] in ENERGY_UTILS:
            unit, cls = UnitOfEnergy.KILO_WATT_HOUR, EnergyConverter.UNIT_CLASS
        else:
            unit, cls = UnitOfVolume.CUBIC_METERS, VolumeConverter.UNIT_CLASS
        return StatisticMetaData(mean_type=StatisticMeanType.NONE, has_sum=True, name=name, source=DOMAIN,
                                 statistic_id=self.stat_id(meter), unit_class=cls, unit_of_measurement=unit)

    async def _base(self, sid: str) -> tuple[int | None, float]:
        """Import start and running sum before it; (None, 0) means rebuild from scratch."""
        rec = get_instance(self.hass)
        last = await rec.async_add_executor_job(get_last_statistics, self.hass, 1, sid, True, {"sum"})
        if not last:
            return None, 0.0
        start = int(last[sid][0]["start"]) + HOUR - REIMPORT_HOURS * HOUR
        prev = await rec.async_add_executor_job(
            statistics_during_period, self.hass, dt_util.utc_from_timestamp(start - HOUR),
            dt_util.utc_from_timestamp(start), {sid}, "hour", None, {"sum"})
        rows = prev.get(sid) or []
        if rows and rows[0].get("sum") is not None:
            return start, float(rows[0]["sum"])
        return None, 0.0

    async def async_setup(self) -> None:
        self._state = await self._store.async_load() or {}
        # remove cost statistics when prices were cleared, force a rebuild when they changed
        rec = get_instance(self.hass)
        rev = hashlib.sha1(self.prices_text.encode()).hexdigest()
        if self._state.get("price_rev") != rev:
            stale = [self.stat_id(m, True) for m in self.meters if m["utility"] == "ELEC"]
            if stale:
                # queued before any import below, so the recorder clears first
                rec.async_clear_statistics(stale)
            self._rebuild_cost = True
            self._state["price_rev"] = rev
            await self._store.async_save(self._state)

    async def _async_update_data(self) -> EcoGuardData:
        now = dt_util.now(self.tz)
        now_hour = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
        today = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        yday = int((now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)).timestamp())
        month = int(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp())
        first = self.occupation - self.occupation % HOUR if self.occupation else now_hour - 365 * 24 * HOUR
        out = EcoGuardData()
        try:
            for m in self.meters:
                imp, total = await self._base(self.stat_id(m))
                if imp is None:
                    imp, total = first, 0.0
                cost_imp, cost_total = imp, 0.0
                if self.has_cost(m):
                    cost_imp, cost_total = (None, 0.0) if self._rebuild_cost else await self._base(self.stat_id(m, True))
                    if cost_imp is None:
                        cost_imp, cost_total = first, 0.0
                fetch_from = min(imp, cost_imp, yday, month)
                raw = await self.api.series(self.domain_code, m["id"], m["utility"], "con", fetch_from, now_hour)
                vals = [(t, round(float(v), 4)) for t, v in raw if v is not None and fetch_from <= t < now_hour]
                stats, cstats = [], []
                for t, v in vals:
                    if t >= imp:
                        total += v
                        stats.append(StatisticData(start=dt_util.utc_from_timestamp(t), state=v, sum=total))
                    if self.has_cost(m) and t >= cost_imp:
                        p = price_at(self.prices, t, self.tz)
                        if p is not None:
                            c = round(v * p, 4)
                            cost_total += c
                            cstats.append(StatisticData(start=dt_util.utc_from_timestamp(t), state=c, sum=cost_total))
                if stats:
                    async_add_external_statistics(self.hass, self._meta(m), stats)
                if cstats:
                    async_add_external_statistics(self.hass, self._meta(m, True), cstats)
                md = MeterData(
                    today=round(sum(v for t, v in vals if t >= today), 4),
                    yesterday=round(sum(v for t, v in vals if yday <= t < today), 4),
                    month=round(sum(v for t, v in vals if t >= month), 4),
                    last_hour=dt_util.utc_from_timestamp(vals[-1][0] + HOUR) if vals else None,
                )
                if self.has_cost(m):
                    md.cost_month = round(sum(v * (price_at(self.prices, t, self.tz) or 0)
                                              for t, v in vals if t >= month), 2)
                out.meters[m["id"]] = md
            self._rebuild_cost = False
        except EcoGuardAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except EcoGuardError as err:
            raise UpdateFailed(str(err)) from err
        return out
