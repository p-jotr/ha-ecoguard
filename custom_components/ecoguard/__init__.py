"""EcoGuard Curves integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_change

from .const import DOMAIN
from .coordinator import EcoGuardCoordinator

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]


def _cleanup(hass: HomeAssistant, entry: ConfigEntry, coordinator: EcoGuardCoordinator) -> None:
    """Remove devices and entities of meters that were deselected."""
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    keep = {f"{coordinator.domain_code.lower()}_mp{m['id']}" for m in coordinator.meters}
    reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(reg, entry.entry_id):
        if not any(ent.unique_id.startswith(k + "_") for k in keep):
            reg.async_remove(ent.entity_id)
    dreg = dr.async_get(hass)
    for dev in list(dr.async_entries_for_config_entry(dreg, entry.entry_id)):
        if not any(i[0] == DOMAIN and i[1] in keep for i in dev.identifiers):
            _LOGGER.debug("Removing stale EcoGuard device %s", dev.name)
            dreg.async_remove_device(dev.id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = EcoGuardCoordinator(hass, entry)
    _cleanup(hass, entry, coordinator)
    await coordinator.async_setup()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    async def _tick(_now) -> None:
        await coordinator.async_request_refresh()

    # EcoGuard publishes each hour shortly after it ends: poll once an hour at :10
    entry.async_on_unload(async_track_time_change(hass, _tick, minute=10, second=0))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
