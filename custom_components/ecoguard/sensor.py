"""EcoGuard sensors: one device per meter."""
from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, ENERGY_UTILS, UTILITY_NAMES
from .coordinator import EcoGuardCoordinator


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    coord: EcoGuardCoordinator = entry.runtime_data
    ents = []
    for m in coord.meters:
        for key in ("today", "yesterday", "month", "last_reading"):
            ents.append(EGSensor(coord, m, key))
        if coord.has_cost(m):
            ents.append(EGSensor(coord, m, "cost_month"))
    async_add_entities(ents)


class EGSensor(CoordinatorEntity[EcoGuardCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord: EcoGuardCoordinator, meter: dict, key: str) -> None:
        super().__init__(coord)
        self.meter, self.key = meter, key
        energy = meter["utility"] in ENERGY_UTILS
        self._attr_translation_key = key
        self._attr_unique_id = f"{coord.domain_code.lower()}_mp{meter['id']}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{coord.domain_code.lower()}_mp{meter['id']}")},
            name=f"EcoGuard {meter['name']}", manufacturer="EcoGuard",
            model=f"{meter.get('type') or ''} ({UTILITY_NAMES.get(meter['utility'], meter['utility'])})".strip(),
            serial_number=meter.get("serial"), entry_type=DeviceEntryType.SERVICE)
        if key == "last_reading":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        elif key == "cost_month":
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = "SEK"
            self._attr_suggested_display_precision = 0
        elif energy:
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_suggested_display_precision = 1
        else:
            self._attr_device_class = SensorDeviceClass.WATER
            self._attr_native_unit_of_measurement = UnitOfVolume.LITERS
            self._attr_suggested_display_precision = 0
        self._litres = not energy

    @property
    def native_value(self):
        md = self.coordinator.data.meters.get(self.meter["id"])
        if md is None:
            return None
        if self.key == "last_reading":
            return md.last_hour
        v = getattr(md, self.key)
        if v is not None and self._litres and self.key != "cost_month":
            return round(v * 1000)
        return v
