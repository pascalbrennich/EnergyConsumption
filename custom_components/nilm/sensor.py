"""Sensors: total, unassigned and power/energy per named appliance."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import NilmConfigEntry
from .const import DOMAIN, VERSION, signal_new_appliance, signal_update
from .coordinator import NilmCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: NilmConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coord = entry.runtime_data
    async_add_entities([TotalPowerSensor(coord), ResidualPowerSensor(coord)])
    added: set[str] = set()

    @callback
    def add_appliance(appliance_id: str) -> None:
        if appliance_id in added or appliance_id not in coord.engine.appliances:
            return
        added.add(appliance_id)
        async_add_entities(
            [AppliancePowerSensor(coord, appliance_id), ApplianceEnergySensor(coord, appliance_id)]
        )

    for app in coord.engine.named():
        add_appliance(app.id)
    entry.async_on_unload(
        async_dispatcher_connect(hass, signal_new_appliance(entry.entry_id), add_appliance)
    )


class _NilmSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coord: NilmCoordinator) -> None:
        self.coord = coord
        self._last_written: Any = None
        self._last_write_ts = 0.0

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_update(self.coord.entry.entry_id), self._on_update
            )
        )

    @property
    def available(self) -> bool:
        return self.coord.available

    def _now(self) -> float:
        return self.coord.engine.now

    def _should_write(self, value: Any) -> bool:
        return value != self._last_written

    @callback
    def _on_update(self) -> None:
        value = self.native_value
        if not self._should_write(value) and self.available == self._attr_available_cache:
            return
        self._last_written = value
        self._last_write_ts = self._now()
        self._attr_available_cache = self.available
        self.async_write_ha_state()

    _attr_available_cache = True


class _HubSensor(_NilmSensor):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: NilmCoordinator) -> None:
        super().__init__(coord)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coord.entry.entry_id)},
            name="NILM Geräteerkennung",
            manufacturer="ha-nilm",
            sw_version=VERSION,
        )

    def _should_write(self, value: Any) -> bool:
        # throttle: the source updates every second
        if self._last_written is None:
            return True
        return abs(value - self._last_written) >= 10 or self._now() - self._last_write_ts >= 30


class TotalPowerSensor(_HubSensor):
    _attr_translation_key = "total_power"

    def __init__(self, coord: NilmCoordinator) -> None:
        super().__init__(coord)
        self._attr_unique_id = f"{coord.entry.entry_id}_total_power"

    @property
    def native_value(self) -> float:
        return round(self.coord.engine.total)


class ResidualPowerSensor(_HubSensor):
    _attr_translation_key = "residual_power"

    def __init__(self, coord: NilmCoordinator) -> None:
        super().__init__(coord)
        self._attr_unique_id = f"{coord.entry.entry_id}_residual_power"

    @property
    def native_value(self) -> float:
        return round(self.coord.engine.residual)


def _signature_label(app) -> str:
    watts = sorted((round(c.centroid) for c in app.components), reverse=True)
    if len(watts) == 1:
        return f"Signatur ~{watts[0]} W"
    return f"{len(watts)} Stufen: " + " / ".join(f"{w}" for w in watts) + " W"


class _ApplianceSensor(_NilmSensor):
    def __init__(self, coord: NilmCoordinator, appliance_id: str) -> None:
        super().__init__(coord)
        self.appliance_id = appliance_id
        app = coord.engine.appliances[appliance_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{coord.entry.entry_id}_{appliance_id}")},
            name=app.name,
            manufacturer="ha-nilm",
            model=_signature_label(app) if app.count else "Wird angelernt",
            via_device=(DOMAIN, coord.entry.entry_id),
        )

    @property
    def available(self) -> bool:
        return self.coord.available and self.appliance_id in self.coord.engine.appliances


class AppliancePowerSensor(_ApplianceSensor):
    _attr_translation_key = "appliance_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coord: NilmCoordinator, appliance_id: str) -> None:
        super().__init__(coord, appliance_id)
        self._attr_unique_id = f"{coord.entry.entry_id}_{appliance_id}_power"

    @property
    def native_value(self) -> float | None:
        if self.appliance_id not in self.coord.engine.appliances:
            return None
        return round(self.coord.engine.appliance_power(self.appliance_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        eng = self.coord.engine
        app = eng.appliances.get(self.appliance_id)
        if app is None:
            return {}
        attrs: dict[str, Any] = {
            "signature_w": round(app.centroid),
            "stages_w": sorted((round(c.centroid) for c in app.components), reverse=True),
            "detections": app.count,
            "running": eng.is_running(app.id),
            "typical_runtime_min": round(app.avg_duration / 60, 1) if app.avg_duration else None,
        }
        if app.plug_entity:
            attrs["training_plug"] = app.plug_entity
            attrs.update(eng.accuracy(app))
        return attrs

    def _should_write(self, value: Any) -> bool:
        app = self.coord.engine.appliances.get(self.appliance_id)
        count = app.count if app else None
        changed = value != self._last_written or count != getattr(self, "_last_count", None)
        self._last_count = count
        return changed


class ApplianceEnergySensor(_ApplianceSensor):
    _attr_translation_key = "appliance_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2

    def __init__(self, coord: NilmCoordinator, appliance_id: str) -> None:
        super().__init__(coord, appliance_id)
        self._attr_unique_id = f"{coord.entry.entry_id}_{appliance_id}_energy"

    @property
    def native_value(self) -> float | None:
        app = self.coord.engine.appliances.get(self.appliance_id)
        return round(app.energy_kwh, 3) if app else None

    def _should_write(self, value: Any) -> bool:
        if self._last_written is None or value is None:
            return value != self._last_written
        return value - self._last_written >= 0.001 and (
            self._now() - self._last_write_ts >= 30
            or not self.coord.engine.is_running(self.appliance_id)
        )
