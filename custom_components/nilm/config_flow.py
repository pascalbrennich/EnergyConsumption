"""Config and options flow."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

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
)

_POWER = selector.EntitySelectorConfig(domain="sensor", device_class="power")
_POWER_MULTI = selector.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)


def _num(minimum: float, maximum: float, step: float, unit: str | None = None):
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def _tuning_schema(current: dict[str, Any]) -> dict:
    return {
        vol.Optional(CONF_ADD, default=current.get(CONF_ADD, [])): selector.EntitySelector(_POWER_MULTI),
        vol.Optional(CONF_SUBTRACT, default=current.get(CONF_SUBTRACT, [])): selector.EntitySelector(_POWER_MULTI),
        vol.Required(CONF_SAMPLE_INTERVAL, default=current[CONF_SAMPLE_INTERVAL]): _num(1, 10, 1, "s"),
        vol.Required(CONF_MIN_DELTA, default=current[CONF_MIN_DELTA]): _num(20, 1000, 5, "W"),
        vol.Required(CONF_STABLE_SAMPLES, default=current[CONF_STABLE_SAMPLES]): _num(2, 10, 1),
        vol.Required(CONF_MIN_OCCURRENCES, default=current[CONF_MIN_OCCURRENCES]): _num(1, 20, 1),
        vol.Required(CONF_TOLERANCE, default=current[CONF_TOLERANCE]): _num(2, 25, 1, "%"),
        vol.Required(CONF_MATCH_WINDOW, default=current[CONF_MATCH_WINDOW]): _num(2, 60, 1, "s"),
    }


class NilmConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up NILM with the house power sensor."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            source = user_input.pop(CONF_SOURCE)
            return self.async_create_entry(
                title="NILM Geräteerkennung",
                data={CONF_SOURCE: source},
                options={**DEFAULTS, **user_input},
            )
        schema = vol.Schema(
            {vol.Required(CONF_SOURCE): selector.EntitySelector(_POWER), **_tuning_schema(DEFAULTS)}
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return NilmOptionsFlow()


class NilmOptionsFlow(OptionsFlow):
    """Adjust detection parameters."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**DEFAULTS, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=vol.Schema(_tuning_schema(current)))
