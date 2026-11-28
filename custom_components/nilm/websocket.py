"""WebSocket API used by the sidebar panel."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .coordinator import NilmCoordinator


def _coordinator(hass: HomeAssistant) -> NilmCoordinator | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    return None


def _guard(hass, connection, msg) -> NilmCoordinator | None:
    coord = _coordinator(hass)
    if coord is None:
        connection.send_error(msg["id"], "not_loaded", "NILM ist nicht eingerichtet")
        return None
    aid = msg.get("appliance_id")
    if aid and aid not in coord.engine.appliances:
        connection.send_error(msg["id"], "not_found", "Gerät nicht gefunden")
        return None
    return coord


@callback
def async_register(hass: HomeAssistant) -> None:
    for handler in (
        ws_state,
        ws_rename,
        ws_ignore,
        ws_merge,
        ws_delete,
        ws_remove_component,
        ws_link,
        ws_unlink,
    ):
        websocket_api.async_register_command(hass, handler)


@websocket_api.websocket_command({vol.Required("type"): "nilm/state"})
@websocket_api.require_admin
@callback
def ws_state(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        connection.send_result(msg["id"], coord.as_dict())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "nilm/rename",
        vol.Required("appliance_id"): str,
        vol.Required("name"): vol.All(str, vol.Length(min=1, max=60)),
    }
)
@websocket_api.require_admin
@callback
def ws_rename(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        coord.async_rename(msg["appliance_id"], msg["name"])
        connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "nilm/ignore",
        vol.Required("appliance_id"): str,
        vol.Required("ignored"): bool,
    }
)
@websocket_api.require_admin
@callback
def ws_ignore(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        coord.async_set_ignored(msg["appliance_id"], msg["ignored"])
        connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "nilm/merge",
        vol.Required("appliance_id"): str,
        vol.Required("target_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_merge(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        if msg["target_id"] not in coord.engine.appliances:
            connection.send_error(msg["id"], "not_found", "Ziel nicht gefunden")
            return
        coord.async_merge(msg["appliance_id"], msg["target_id"])
        connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): "nilm/delete", vol.Required("appliance_id"): str}
)
@websocket_api.require_admin
@callback
def ws_delete(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        coord.async_delete(msg["appliance_id"])
        connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "nilm/remove_component",
        vol.Required("appliance_id"): str,
        vol.Required("component_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_remove_component(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        if not coord.async_remove_component(msg["appliance_id"], msg["component_id"]):
            connection.send_error(msg["id"], "not_found", "Stufe nicht gefunden")
            return
        connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "nilm/link_plug",
        vol.Required("plug_entity"): str,
        vol.Optional("appliance_id"): str,
        vol.Optional("name"): vol.All(str, vol.Length(min=1, max=60)),
    }
)
@websocket_api.require_admin
@callback
def ws_link(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        if not msg.get("appliance_id") and not msg.get("name"):
            connection.send_error(msg["id"], "invalid", "Name oder Gerät angeben")
            return
        app_id = coord.async_link_plug(
            msg["plug_entity"], msg.get("appliance_id"), msg.get("name")
        )
        connection.send_result(msg["id"], {"appliance_id": app_id})


@websocket_api.websocket_command(
    {vol.Required("type"): "nilm/unlink_plug", vol.Required("appliance_id"): str}
)
@websocket_api.require_admin
@callback
def ws_unlink(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    if coord := _guard(hass, connection, msg):
        coord.async_unlink_plug(msg["appliance_id"])
        connection.send_result(msg["id"])
