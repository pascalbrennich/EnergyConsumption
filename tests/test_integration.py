"""End-to-end test inside a real Home Assistant instance."""
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.nilm.const import DOMAIN


async def _run(hass, freezer, seconds, power_fn, start, plug_fn=None):
    for s in range(seconds):
        now = start + timedelta(seconds=s)
        freezer.move_to(now)
        hass.states.async_set("sensor.house", str(power_fn(s)), {"unit_of_measurement": "W", "device_class": "power"})
        hass.states.async_set("sensor.inverter", "300", {"unit_of_measurement": "W", "device_class": "power"})
        if plug_fn:
            hass.states.async_set("sensor.plug", str(plug_fn(s)), {"unit_of_measurement": "W", "device_class": "power"})
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done()
    return start + timedelta(seconds=seconds)


async def _client(hass, hass_ws_client, user):
    from pytest_homeassistant_custom_component.common import CLIENT_ID

    refresh = await hass.auth.async_create_refresh_token(user, CLIENT_ID)
    return await hass_ws_client(hass, hass.auth.async_create_access_token(refresh))


def kettle_pattern(s):
    # grid power: base 450 W consumption minus 300 W inverter = 150 W grid
    cyc = s % 400
    return 150 + (2000 if 50 <= cyc < 230 else 0)


async def test_full_flow(hass: HomeAssistant, hass_ws_client, hass_admin_user, freezer):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "form"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"source_entity": "sensor.house", "add_entities": ["sensor.inverter"], "subtract_entities": [],
         "sample_interval": 1, "min_delta": 60, "stable_samples": 3, "min_occurrences": 3,
         "tolerance_percent": 8, "match_window": 10},
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    start = dt_util.utcnow()
    now = await _run(hass, freezer, 400 * 3 + 60, kettle_pattern, start)

    total = hass.states.get("sensor.nilm_gerateerkennung_total_power")
    assert total is not None, sorted(hass.states.async_entity_ids("sensor"))

    client = await _client(hass, hass_ws_client, hass_admin_user)
    await client.send_json({"id": 1, "type": "nilm/state"})
    msg = await client.receive_json()
    assert msg["success"], msg
    apps = msg["result"]["appliances"]
    kettle = max(apps, key=lambda a: a["count"])
    assert abs(kettle["signature_w"] - 2000) < 40 and kettle["count"] >= 3, apps
    assert abs(msg["result"]["total_w"] - 150 - 300) < 30 or msg["result"]["total_w"] > 2000

    await client.send_json({"id": 2, "type": "nilm/rename", "appliance_id": kettle["id"], "name": "Wasserkocher"})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()

    now = await _run(hass, freezer, 120, kettle_pattern, now)
    ent = er.async_get(hass)
    power_id = ent.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{kettle['id']}_power")
    energy_id = ent.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{kettle['id']}_energy")
    assert power_id and energy_id
    p = hass.states.get(power_id)
    assert float(p.state) > 1900, p
    assert float(hass.states.get(energy_id).state) > 0.2
    dev = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_{kettle['id']}")})
    assert dev.name == "Wasserkocher"

    # plug training: a new 900 W device on a plug
    hass.states.async_set("sensor.plug", "0.5", {"unit_of_measurement": "W", "device_class": "power"})
    client = await _client(hass, hass_ws_client, hass_admin_user)
    await client.send_json({"id": 3, "type": "nilm/link_plug", "plug_entity": "sensor.plug", "name": "Toaster"})
    res = await client.receive_json()
    assert res["success"], res
    toaster_id = res["result"]["appliance_id"]

    def with_toaster(s):
        return kettle_pattern(s) + (900 if (s % 300) in range(100, 160) else 0)

    def plug(s):
        return 900 if (s % 300) in range(100, 160) else 0.5

    now = await _run(hass, freezer, 900, with_toaster, now, plug)
    client = await _client(hass, hass_ws_client, hass_admin_user)
    await client.send_json({"id": 4, "type": "nilm/state"})
    st = (await client.receive_json())["result"]
    toaster = next(a for a in st["appliances"] if a["id"] == toaster_id)
    assert abs(toaster["signature_w"] - 900) < 40, toaster
    assert toaster["accuracy"]["recall"] >= 0.66, toaster
    assert ent.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{toaster_id}_power")

    # delete removes entities
    await client.send_json({"id": 5, "type": "nilm/delete", "appliance_id": kettle["id"]})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert ent.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{kettle['id']}_power") is None

    # reload keeps learned data
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await client.send_json({"id": 6, "type": "nilm/state"})
    st = (await client.receive_json())["result"]
    assert any(a["id"] == toaster_id and a["name"] == "Toaster" for a in st["appliances"])

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_options_flow(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, data={"source_entity": "sensor.house"}, options={})
    entry.add_to_hass(hass)
    hass.states.async_set("sensor.house", "200", {"unit_of_measurement": "W", "device_class": "power"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"add_entities": [], "subtract_entities": [], "sample_interval": 2, "min_delta": 40,
         "stable_samples": 3, "min_occurrences": 2, "tolerance_percent": 10, "match_window": 15},
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.runtime_data.engine.min_delta == 40
    assert await hass.config_entries.async_unload(entry.entry_id)
