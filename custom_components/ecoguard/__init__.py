"""EcoGuard Curves integration."""

from __future__ import annotations

import hashlib
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .api import meter_key
from .const import CONF_METER_INFO, CONF_METERS, DOMAIN, POLL_MINUTE, TZ
from .coordinator import EcoGuardCoordinator, store_for

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]

type EcoGuardConfigEntry = ConfigEntry[EcoGuardCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: EcoGuardConfigEntry) -> bool:
    tz = await dt_util.async_get_time_zone(TZ)
    coordinator = EcoGuardCoordinator(hass, entry, tz)
    await coordinator.async_setup()
    _remove_stale(hass, entry, coordinator)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    # Spread installations over hh:10-hh:14 so they don't all hit EcoGuard at once.
    offset = int(hashlib.sha256(entry.entry_id.encode()).hexdigest(), 16) % 300

    async def _tick(_now) -> None:
        if not entry.pref_disable_polling:
            await coordinator.async_poll(scheduled=True)

    entry.async_on_unload(async_track_time_change(
        hass, _tick, minute=POLL_MINUTE + offset // 60, second=offset % 60))
    entry.async_on_unload(coordinator.async_cancel_retry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EcoGuardConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: EcoGuardConfigEntry) -> None:
    """Drop the small state file. Long-term statistics are kept, like for core integrations."""
    await store_for(hass, entry.entry_id).async_remove()


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.version > 1:
        return False
    if entry.minor_version < 3:
        # v0.2 keyed meters by measuring point id only; now by (point, utility)
        info = {}
        for m in entry.options.get(CONF_METER_INFO, {}).values():
            key = meter_key(m["id"], m["utility"])
            info[key] = {**m, "key": key, "suffix": ""}
        old = entry.options.get(CONF_METER_INFO, {})
        selected = [meter_key(old[k]["id"], old[k]["utility"]) for k in entry.options.get(CONF_METERS, []) if k in old]
        hass.config_entries.async_update_entry(
            entry, minor_version=3,
            options={**entry.options, CONF_METERS: selected, CONF_METER_INFO: info})
    return True


def _remove_stale(hass: HomeAssistant, entry: ConfigEntry, coordinator: EcoGuardCoordinator) -> None:
    """Remove entities and devices this entry no longer provides (deselected meters, cost)."""
    keep_entities = coordinator.expected_unique_ids()
    keep_devices = {coordinator.uid_base(m) for m in coordinator.meters}
    reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(reg, entry.entry_id):
        if ent.unique_id not in keep_entities:
            reg.async_remove(ent.entity_id)
    dreg = dr.async_get(hass)
    for dev in dr.async_entries_for_config_entry(dreg, entry.entry_id):
        if not any(i[0] == DOMAIN and i[1] in keep_devices for i in dev.identifiers):
            _LOGGER.debug("Removing EcoGuard device %s", dev.name)
            dreg.async_remove_device(dev.id)
