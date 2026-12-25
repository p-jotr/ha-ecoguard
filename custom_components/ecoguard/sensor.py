"""EcoGuard sensors: one device per meter."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EcoGuardConfigEntry
from .const import DOMAIN, ENERGY_UTILS, UTILITY_LABELS
from .coordinator import SENSOR_KEYS, EcoGuardCoordinator

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: EcoGuardConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coord = entry.runtime_data
    ents: list[EGSensor] = []
    for m in coord.meters:
        ents.extend(EGSensor(coord, m, key) for key in SENSOR_KEYS)
        if coord.has_cost(m):
            ents.append(EGSensor(coord, m, "cost_month"))
    async_add_entities(ents)


class EGSensor(CoordinatorEntity[EcoGuardCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord: EcoGuardCoordinator, meter: dict[str, Any], key: str) -> None:
        super().__init__(coord)
        self.meter, self.key = meter, key
        base = coord.uid_base(meter)
        self._litres = meter["utility"] not in ENERGY_UTILS
        self._attr_translation_key = key
        self._attr_unique_id = f"{base}_{key}"
        label = UTILITY_LABELS.get(meter["utility"], meter["utility"])
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, base)},
            name=f"EcoGuard {coord.display_name(meter)}",
            manufacturer="EcoGuard",
            model=f"{meter['type']} ({label})" if meter.get("type") else label,
            serial_number=str(meter["serial"]) if meter.get("serial") else None,
        )
        if key == "last_reading":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        elif key == "cost_month":
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = "SEK"
            self._attr_suggested_display_precision = 0
        elif self._litres:
            self._attr_device_class = SensorDeviceClass.WATER
            self._attr_native_unit_of_measurement = UnitOfVolume.LITERS
            self._attr_suggested_display_precision = 0
        else:
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_suggested_display_precision = 1

    @property
    def available(self) -> bool:
        return super().available and self.meter["key"] in self.coordinator.data.meters

    @property
    def native_value(self):
        md = self.coordinator.data.meters.get(self.meter["key"])
        if md is None:
            return None
        if self.key == "last_reading":
            return md.last_hour
        v = getattr(md, self.key)
        if v is not None and self._litres and self.key != "cost_month":
            return round(v * 1000)
        return v
