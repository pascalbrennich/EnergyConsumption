"""Glue between Home Assistant and the NILM engine."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ADD,
    CONF_MATCH_WINDOW,
    CONF_MIN_DELTA,
    CONF_MIN_OCCURRENCES,
    CONF_SAMPLE_INTERVAL,
    CONF_SOURCE,
    CONF_STABLE_SAMPLES,
    CONF_SUBTRACT,
    CONF_TOLERANCE,
    DEFAULTS,
    DOMAIN,
    SAVE_INTERVAL_MIN,
    STORAGE_VERSION,
    signal_new_appliance,
    signal_update,
)
from .engine import NilmEngine

_LOGGER = logging.getLogger(__name__)


class NilmCoordinator:
    """Samples the configured power sensors and drives the engine."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.config: dict[str, Any] = {**DEFAULTS, **entry.data, **entry.options}
        self.engine = NilmEngine(
            min_delta=float(self.config[CONF_MIN_DELTA]),
            stable_samples=int(self.config[CONF_STABLE_SAMPLES]),
            min_occurrences=int(self.config[CONF_MIN_OCCURRENCES]),
            match_window=float(self.config[CONF_MATCH_WINDOW]),
            rel_tol=float(self.config[CONF_TOLERANCE]) / 100,
        )
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._unsubs: list = []
        self.available = False

    # ------------------------------------------------------------ lifecycle
    async def async_load(self) -> None:
        data = await self._store.async_load()
        if data:
            self.engine.load(data)

    @callback
    def async_start(self) -> None:
        interval = timedelta(seconds=float(self.config[CONF_SAMPLE_INTERVAL]))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick, interval))
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._periodic_save, timedelta(minutes=SAVE_INTERVAL_MIN)
            )
        )

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self.engine.to_dict())

    @callback
    def _periodic_save(self, _now: datetime) -> None:
        self._store.async_delay_save(self.engine.to_dict, 10)

    @callback
    def _save_soon(self) -> None:
        self._store.async_delay_save(self.engine.to_dict, 2)

    # -------------------------------------------------------------- sampling
    @callback
    def _read_watts(self, entity_id: str) -> float | None:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        try:
            value = float(state.state)
        except ValueError:
            return None
        unit = state.attributes.get("unit_of_measurement")
        if unit == UnitOfPower.KILO_WATT:
            value *= 1000
        elif unit == UnitOfPower.MEGA_WATT:
            value *= 1_000_000
        return value

    @callback
    def _tick(self, now: datetime) -> None:
        total = self._read_watts(self.config[CONF_SOURCE])
        if total is None:
            if self.available:
                self.available = False
                async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))
            return
        for entity_id in self.config[CONF_ADD]:
            total += self._read_watts(entity_id) or 0.0
        for entity_id in self.config[CONF_SUBTRACT]:
            total -= self._read_watts(entity_id) or 0.0

        self.available = True
        ts = dt_util.utcnow().timestamp()
        # plugs are sampled on the same clock: Zigbee plugs only report on
        # change, so event-driven feeding would leave their detector hanging
        for app in list(self.engine.appliances.values()):
            if app.plug_entity:
                value = self._read_watts(app.plug_entity)
                if value is not None:
                    self.engine.process_plug(app.plug_entity, ts, value)
        created = self.engine.process(ts, total)
        if created:
            self._save_soon()
        async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))

    # ---------------------------------------------------------- user actions
    def _device_identifier(self, appliance_id: str) -> tuple[str, str]:
        return (DOMAIN, f"{self.entry.entry_id}_{appliance_id}")

    @callback
    def async_rename(self, appliance_id: str, name: str) -> None:
        app = self.engine.appliances[appliance_id]
        was_named = bool(app.name)
        app.name = name.strip()
        app.ignored = False
        if was_named:
            registry = dr.async_get(self.hass)
            device = registry.async_get_device(identifiers={self._device_identifier(appliance_id)})
            if device:
                registry.async_update_device(device.id, name=app.name)
        else:
            async_dispatcher_send(
                self.hass, signal_new_appliance(self.entry.entry_id), appliance_id
            )
        self._save_soon()

    @callback
    def async_set_ignored(self, appliance_id: str, ignored: bool) -> None:
        self.engine.appliances[appliance_id].ignored = ignored
        self._save_soon()

    @callback
    def async_merge(self, source_id: str, target_id: str) -> None:
        self._remove_device(source_id)
        self.engine.merge(source_id, target_id)
        self._save_soon()

    @callback
    def async_remove_component(self, appliance_id: str, component_id: str) -> bool:
        removed = self.engine.remove_component(appliance_id, component_id)
        if removed:
            self._save_soon()
        return removed

    @callback
    def async_delete(self, appliance_id: str) -> None:
        self._remove_device(appliance_id)
        self.engine.delete(appliance_id)
        self._save_soon()

    @callback
    def async_link_plug(
        self, plug_entity: str, appliance_id: str | None = None, name: str | None = None
    ) -> str:
        if appliance_id:
            self.engine.link_plug(appliance_id, plug_entity)
            app = self.engine.appliances[appliance_id]
            if not app.name:
                self.async_rename(appliance_id, name or plug_entity)
        else:
            app = self.engine.create_for_plug(name or plug_entity, plug_entity, dt_util.utcnow().timestamp())
            async_dispatcher_send(
                self.hass, signal_new_appliance(self.entry.entry_id), app.id
            )
        self._save_soon()
        return app.id

    @callback
    def async_unlink_plug(self, appliance_id: str) -> None:
        self.engine.link_plug(appliance_id, None)
        self._save_soon()

    @callback
    def _remove_device(self, appliance_id: str) -> None:
        registry = dr.async_get(self.hass)
        device = registry.async_get_device(identifiers={self._device_identifier(appliance_id)})
        if device:
            registry.async_remove_device(device.id)

    # ------------------------------------------------------------- UI state
    @callback
    def as_dict(self) -> dict[str, Any]:
        eng = self.engine
        apps = []
        for app in eng.appliances.values():
            if app.count == 0 and not app.name:
                continue
            apps.append(
                {
                    "id": app.id,
                    "name": app.name,
                    "ignored": app.ignored,
                    "signature_w": round(app.centroid),
                    "components": [
                        {"id": c.id, "w": round(c.centroid), "count": c.count}
                        for c in sorted(app.components, key=lambda c: -c.centroid)
                    ],
                    "count": app.count,
                    "avg_duration_s": app.avg_duration,
                    "first_seen": app.first_seen,
                    "last_seen": app.last_seen,
                    "power_w": round(eng.appliance_power(app.id)),
                    "running": eng.is_running(app.id),
                    "energy_kwh": round(app.energy_kwh, 3),
                    "plug_entity": app.plug_entity,
                    "plug_power_w": (
                        round(eng.plug_power[app.plug_entity])
                        if app.plug_entity in eng.plug_power
                        else None
                    ),
                    "accuracy": eng.accuracy(app) if app.plug_entity else None,
                }
            )
        history = list(eng.history)[::2]
        return {
            "available": self.available,
            "source": self.config[CONF_SOURCE],
            "total_w": round(eng.total),
            "residual_w": round(eng.residual),
            "unmatched_off": eng.unmatched_off,
            "min_occurrences": eng.min_occurrences,
            "appliances": apps,
            "events": list(eng.events)[-40:],
            "history": [[round(t), round(p)] for t, p in history],
        }
