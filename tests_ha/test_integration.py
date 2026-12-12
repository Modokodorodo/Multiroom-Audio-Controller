"""Load the integration in a real Home Assistant test instance against the SIMULATED ClearOne.

Run: pip install pytest-homeassistant-custom-component && python -m pytest tests_ha
"""
from __future__ import annotations

import asyncio
import pathlib
import sys
from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))
from test_device import FakeClearOne  # noqa: E402

DOMAIN = "clearone_multiroom"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    # The test instance loads custom integrations from its own testing_config; add this repository's.
    import custom_components

    repo = str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
    if repo not in list(custom_components.__path__):
        custom_components.__path__.append(repo)
    yield


async def _setup(hass: HomeAssistant, fake: FakeClearOne) -> MockConfigEntry:
    port = await fake.start()
    entry = MockConfigEntry(domain=DOMAIN, title="ClearOne test", unique_id="127.0.0.1_0",
                            data={"host": "127.0.0.1", "port": port, "username": "u", "password": "p", "device_id": "0"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    for _ in range(50):  # the device connects in the background
        await hass.async_block_till_done()
        if entry.runtime_data.status == "ready":
            break
        await asyncio.sleep(0.05)
    await hass.async_block_till_done()
    return entry


async def test_entities_panel_and_websocket(hass: HomeAssistant, hass_ws_client, socket_enabled) -> None:
    fake = FakeClearOne()
    entry = await _setup(hass, fake)
    try:
        assert entry.runtime_data.status == "ready"
        assert hass.states.get("number.toilet_volume").state == "-35.0"
        assert hass.states.get("switch.toilet_mute").state == "off"
        assert hass.states.get("switch.toilet_birds").state == "on"
        assert hass.states.get("switch.laundry_room_alexa").state == "off"
        assert hass.states.get("binary_sensor.toilet_playing").state == "on"
        assert hass.states.get("number.kitchen_extension_volume").attributes["max"] == -15.0
        # No input-gain or AGC entities: those are panel-only back-end settings.
        assert not [s for s in hass.states.async_entity_ids() if "agc" in s or "input" in s]

        await hass.services.async_call("number", "set_value", {"entity_id": "number.toilet_volume", "value": -40}, blocking=True)
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.laundry_room_alexa"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("number.toilet_volume").state == "-40.0"
        assert hass.states.get("switch.laundry_room_alexa").state == "on"
        assert "#D0 GAIN 1 O -40.0 A" in fake.received and "#D0 MTRX 4 M 3 O 3" in fake.received

        assert "multiroom" in hass.data["frontend_panels"]

        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
        assert (await ws.receive_json())["success"]
        event = (await ws.receive_json())["event"]
        assert [r["name"] for r in event["rooms"]] == ["Toilet", "Kitchen extension", "Laundry room", "Kitchen", "Dining room", "Terrace", "Living room"]
        assert hass.states.get("number.terrace_volume") is not None and hass.states.get("media_player.dining_room") is not None
        await ws.send_json({"id": 2, "type": f"{DOMAIN}/room", "room_id": "toilet", "gain_db": -10})
        while (msg := await ws.receive_json())["id"] != 2:
            pass
        assert not msg["success"] and "Volume must be" in msg["error"]["message"]
        await ws.send_json({"id": 3, "type": f"{DOMAIN}/cap", "room_id": "toilet", "max_db": -30})
        while (msg := await ws.receive_json())["id"] != 3:
            pass
        assert msg["success"] and entry.options["caps"]["toilet"] == -30
        await ws.send_json({"id": 4, "type": f"{DOMAIN}/input", "source_id": "birds", "agc": True})
        while (msg := await ws.receive_json())["id"] != 4:
            pass
        assert msg["success"] and "#D0 AGC 3 M 1" in fake.received

        assert await hass.config_entries.async_unload(entry.entry_id)
        assert "multiroom" not in hass.data["frontend_panels"]
    finally:
        await fake.stop()


async def test_config_flow_checks_login(hass: HomeAssistant, socket_enabled) -> None:
    fake = FakeClearOne()
    port = await fake.start()
    try:
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        assert result["type"] == "form"
        data = {"host": "127.0.0.1", "port": port, "username": "u", "password": "wrong", "device_id": "0"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
        assert result["errors"] == {"base": "invalid_auth"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {**data, "password": "p"})
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
        await hass.config_entries.async_unload(result["result"].entry_id)
    finally:
        await fake.stop()


async def test_room_speakers_stream_via_arylic(hass: HomeAssistant, socket_enabled) -> None:
    """Room speakers: state/metadata mirror the Arylic, volume maps to the room range, play routes Arylic in."""
    from homeassistant.const import EVENT_CALL_SERVICE

    fake = FakeClearOne()
    port = await fake.start()
    hass.states.async_set("media_player.arylic", "playing", {"media_title": "Song", "media_artist": "Band"})
    calls = []
    hass.bus.async_listen(EVENT_CALL_SERVICE, lambda e: calls.append(e.data) if e.data.get("service_data", {}).get("entity_id") == "media_player.arylic" else None)
    entry = MockConfigEntry(domain=DOMAIN, title="ClearOne test", unique_id="127.0.0.1_0",
                            data={"host": "127.0.0.1", "port": port, "username": "u", "password": "p", "device_id": "0"},
                            options={"arylic_entity": "media_player.arylic"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    for _ in range(50):
        await hass.async_block_till_done()
        if entry.runtime_data.status == "ready":
            break
        await asyncio.sleep(0.05)
    await hass.async_block_till_done()
    try:
        toilet = hass.states.get("media_player.toilet")
        assert toilet.state == "playing"
        assert toilet.attributes["media_title"] == "Song"
        assert toilet.attributes["volume_level"] == (-35 + 60) / (-25 + 60)  # -35 dB in -60..-25

        await hass.services.async_call("media_player", "volume_set", {"entity_id": "media_player.toilet", "volume_level": 0.5}, blocking=True)
        assert "#D0 GAIN 1 O -42.5 A" in fake.received  # -60 + 0.5 * 35

        await hass.services.async_call("media_player", "turn_off", {"entity_id": "media_player.laundry_room"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("media_player.laundry_room").state == "off"
        assert "#D0 MTRX A P 3 O 0" in fake.received

        await hass.services.async_call("media_player", "play_media", {"entity_id": "media_player.laundry_room",
            "media_content_type": "music", "media_content_id": "http://ma/stream.flac"}, blocking=True)
        await hass.async_block_till_done()
        assert "#D0 MTRX A P 3 O 1" in fake.received  # Arylic routed into the room first
        assert calls[-1]["service"] == "play_media"
        assert calls[-1]["service_data"]["media_content_id"] == "http://ma/stream.flac"

        for room in ("toilet", "kitchen_extension", "laundry_room"):
            await hass.services.async_call("media_player", "turn_off", {"entity_id": f"media_player.{room}"}, blocking=True)
        assert calls[-1]["service"] == "media_pause"  # nobody listening any more

        hass.states.async_set("media_player.arylic", "playing", {"volume_level": 0.4})  # e.g. lowered in the Spotify app
        await hass.async_block_till_done()
        assert calls[-1]["service"] == "volume_set" and calls[-1]["service_data"]["volume_level"] == 1.0
        n = len(calls)
        hass.states.async_set("media_player.arylic", "playing", {"volume_level": 0.3})
        await hass.async_block_till_done()
        assert len(calls) == n  # rate-limited: no second attempt within 30 s
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()


async def test_options_choose_arylic_and_keep_caps(hass: HomeAssistant, socket_enabled) -> None:
    fake = FakeClearOne()
    entry = await _setup(hass, fake)
    try:
        entry.runtime_data.set_cap("toilet", -30)
        hass.states.async_set("media_player.arylic", "idle")
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"arylic_entity": "media_player.arylic"})
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
        assert entry.options["caps"] == {"toilet": -30, "kitchen-ext": -15.0, "laundry": -20.0, "kitchen": -15.0, "dining-room": -15.0, "terrace": -15.0, "living-room": -15.0}
        assert entry.options["arylic_entity"] == "media_player.arylic"
        assert entry.options["idle_minutes"] == 20 and entry.options["auto_off"] is True  # defaults stored
        for _ in range(50):  # reloaded with the Arylic configured
            await hass.async_block_till_done()
            if entry.runtime_data and entry.runtime_data.status == "ready":
                break
            await asyncio.sleep(0.05)
        assert hass.states.get("media_player.toilet").attributes["supported_features"] & 512  # PLAY_MEDIA
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()



async def test_scenes_as_entities(hass: HomeAssistant, hass_ws_client, socket_enabled) -> None:
    fake = FakeClearOne()
    entry = await _setup(hass, fake)
    try:
        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": f"{DOMAIN}/scene_save", "name": "Downstairs music", "room_ids": ["kitchen-ext", "laundry"]})
        msg = await ws.receive_json()
        assert msg["success"], msg
        await hass.async_block_till_done()
        state = hass.states.get("scene.downstairs_music")
        assert state is not None and [r["name"] for r in state.attributes["rooms"]] == ["Kitchen extension", "Laundry room"]
        assert entry.options["scenes"][0]["name"] == "Downstairs music"

        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.laundry_room_alexa"}, blocking=True)
        await hass.services.async_call("scene", "turn_on", {"entity_id": "scene.downstairs_music"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("switch.laundry_room_alexa").state == "off"

        await ws.send_json({"id": 2, "type": f"{DOMAIN}/scene_delete", "scene_id": msg["result"]["scene_id"]})
        assert (await ws.receive_json())["success"]
        await hass.async_block_till_done()
        assert hass.states.get("scene.downstairs_music") is None
        assert entry.options["scenes"] == []
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()


async def test_power_switch_in_panel(hass: HomeAssistant, hass_ws_client, socket_enabled) -> None:
    """The configured power switch (stand-in: input_boolean) is shown and switched via the panel."""
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {"rack": {"name": "Rack power", "initial": True}}})
    fake = FakeClearOne()
    port = await fake.start()
    entry = MockConfigEntry(domain=DOMAIN, title="ClearOne test", unique_id="127.0.0.1_0",
                            data={"host": "127.0.0.1", "port": port, "username": "u", "password": "p", "device_id": "0"},
                            options={"power_entity": "input_boolean.rack"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
        assert (await ws.receive_json())["success"]
        event = (await ws.receive_json())["event"]
        assert event["power"] == {"entity": "input_boolean.rack", "name": "Rack power", "on": True}

        async def call(msg_id: int, on: bool) -> list:
            """Send a power command; return the panel events received until its result."""
            await ws.send_json({"id": msg_id, "type": f"{DOMAIN}/power", "on": on})
            events = []
            while True:
                msg = await ws.receive_json()
                if msg.get("type") == "event":
                    events.append(msg["event"])
                elif msg.get("id") == msg_id:
                    assert msg["success"], msg
                    return events

        events = await call(2, False)
        assert hass.states.get("input_boolean.rack").state == "off"
        await hass.async_block_till_done()
        while not any(e["power"]["on"] is False for e in events):  # the change is pushed to the panel
            events.append((await ws.receive_json())["event"])
        await call(3, True)
        assert hass.states.get("input_boolean.rack").state == "on"
        assert entry.runtime_data._fast_until > 0  # retries quickly while the ClearOne boots
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()


async def test_reconfigure_new_address_keeps_options(hass: HomeAssistant, socket_enabled) -> None:
    """The ClearOne moved: change host/port in place; password, caps, scenes and options stay."""
    old, new = FakeClearOne(), FakeClearOne()
    entry = await _setup(hass, old)
    new_port = await new.start()
    try:
        entry.runtime_data.save_scene("Evening", ["toilet"])
        hass.config_entries.async_update_entry(entry, options={**entry.options, "arylic_entity": "media_player.arylic"})
        await hass.async_block_till_done()
        options_before = dict(entry.options)

        result = await entry.start_reconfigure_flow(hass)
        assert result["type"] == "form" and result["step_id"] == "reconfigure"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {
            "host": "127.0.0.1", "port": new_port, "username": "u", "password": "wrong", "device_id": "0"})
        assert result["errors"] == {"base": "invalid_auth"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {
            "host": "127.0.0.1", "port": new_port, "username": "u", "device_id": "0"})  # password left empty
        assert result["type"] == "abort" and result["reason"] == "reconfigure_successful"
        for _ in range(50):
            await hass.async_block_till_done()
            if entry.runtime_data and entry.runtime_data.status == "ready" and entry.runtime_data.port == new_port:
                break
            await asyncio.sleep(0.05)
        assert entry.data["port"] == new_port and entry.data["password"] == "p"
        assert entry.options == options_before
        assert entry.runtime_data.port == new_port and entry.runtime_data.status == "ready"
        assert [s["name"] for s in entry.runtime_data.scenes] == ["Evening"]
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await old.stop()
        await new.stop()



async def test_pause_and_reconnect_from_panel(hass: HomeAssistant, hass_ws_client, socket_enabled) -> None:
    fake = FakeClearOne()
    entry = await _setup(hass, fake)
    try:
        ws = await hass_ws_client(hass)
        for i, action in enumerate(["pause", "resume", "reconnect"], start=1):
            await ws.send_json({"id": i, "type": f"{DOMAIN}/connection", "action": action})
            assert (await ws.receive_json())["success"]
            if action == "pause":
                await hass.async_block_till_done()
                assert entry.runtime_data.status == "paused"
                assert hass.states.get("number.toilet_volume").state == "unavailable"
            for _ in range(60):
                await hass.async_block_till_done()
                if action == "pause" or entry.runtime_data.status == "ready":
                    break
                await asyncio.sleep(0.05)
            if action != "pause":
                assert entry.runtime_data.status == "ready"
        await ws.send_json({"id": 9, "type": f"{DOMAIN}/connection", "action": "explode"})
        assert not (await ws.receive_json())["success"]
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()



async def _setup_auto(hass: HomeAssistant, fake: FakeClearOne, power_on: bool, **options) -> MockConfigEntry:
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {"rack": {"name": "Rack", "initial": power_on}}})
    port = await fake.start()
    entry = MockConfigEntry(domain=DOMAIN, title="ClearOne test", unique_id="127.0.0.1_0",
                            data={"host": "127.0.0.1", "port": port, "username": "u", "password": "p", "device_id": "0"},
                            options={"power_entity": "input_boolean.rack", **options})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    for _ in range(60):
        await hass.async_block_till_done()
        if entry.runtime_data.status == "ready":
            break
        await asyncio.sleep(0.05)
    return entry


async def test_auto_off_after_minutes_without_sound(hass: HomeAssistant, socket_enabled) -> None:
    """Birds plays all day but is ignored; Arylic goes quiet: switch off after the set minutes."""
    from homeassistant.util import dt as dt_util

    fake = FakeClearOne()
    entry = await _setup_auto(hass, fake, True, idle_minutes=10, ignored_sources=["birds"])
    try:
        device = entry.runtime_data
        auto = device.auto_power
        assert device.ignored_sources == {"birds"} and device.monitored_sources() == ["arylic"]
        fake.v.update({"LVL 1 M I": "-61.00", "LVL 2 M I": "-62.00"})  # Arylic paused: noise only
        await device.poll_presence()

        def idle_for(minutes: int, tick: bool = True) -> None:
            """Pretend the last activity (power-on and last sound) was this many minutes ago, then tick."""
            past = dt_util.utcnow() - timedelta(minutes=minutes)
            auto.on_since = past
            device.last_sound_at = past
            if tick:
                auto._tick()

        idle_for(9)
        await hass.async_block_till_done()
        assert hass.states.get("input_boolean.rack").state == "on"
        assert device.auto_off_info["state"] == "counting"
        assert hass.states.get("sensor.clearone_converge_pro_880t_automatic_switch_off").state != "unknown"
        idle_for(11)
        await hass.async_block_till_done()
        assert hass.states.get("input_boolean.rack").state == "off"

        # Sound on a monitored source resets the countdown.
        await hass.services.async_call("input_boolean", "turn_on", {"entity_id": "input_boolean.rack"}, blocking=True)
        idle_for(11, tick=False)
        fake.v["LVL 1 M I"] = "-20.00"
        await device.poll_presence()
        auto._tick()
        await hass.async_block_till_done()
        assert hass.states.get("input_boolean.rack").state == "on"

        # Turned off in the options: never switches off.
        hass.config_entries.async_update_entry(entry, options={**entry.options, "auto_off": False})
        await hass.async_block_till_done()
        idle_for(60)
        await hass.async_block_till_done()
        assert hass.states.get("input_boolean.rack").state == "on"
        assert device.auto_off_info["state"] == "disabled"
        assert hass.states.get("sensor.clearone_converge_pro_880t_automatic_switch_off").state == "unknown"
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await fake.stop()


async def test_auto_on_when_arylic_starts_playing(hass: HomeAssistant, socket_enabled) -> None:
    """System off, Arylic starts playing: pause it, switch on, wait for the ClearOne, resume."""
    from homeassistant.const import EVENT_CALL_SERVICE

    fake = FakeClearOne()
    hass.states.async_set("media_player.arylic", "idle")
    entry = await _setup_auto(hass, fake, False, arylic_entity="media_player.arylic")
    calls = []
    hass.bus.async_listen(EVENT_CALL_SERVICE, lambda e: calls.append(e.data["service"])
                          if e.data.get("service_data", {}).get("entity_id") == "media_player.arylic" else None)
    try:
        hass.states.async_set("media_player.arylic", "playing")
        for _ in range(60):
            await hass.async_block_till_done()
            if "media_play" in calls:
                break
            await asyncio.sleep(0.05)
        assert hass.states.get("input_boolean.rack").state == "on"
        assert calls[:1] == ["media_pause"] and "media_play" in calls
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await fake.stop()


async def test_settings_from_panel(hass: HomeAssistant, hass_ws_client, hass_read_only_access_token, socket_enabled) -> None:
    """The panel's Settings dialog: same storage as Configure, hidden rooms hide entities, admin only."""
    from homeassistant.helpers import entity_registry as er

    fake = FakeClearOne()
    entry = await _setup(hass, fake)
    try:
        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": f"{DOMAIN}/settings", "values": {
            "hidden_rooms": ["kitchen", "dining-room", "terrace"], "idle_minutes": 25, "auto_off": False,
            "sound_threshold_db": -50, "ignored_sources": ["birds"], "caps": {"toilet": -28}}})
        msg = await ws.receive_json()
        assert msg["success"], msg
        await hass.async_block_till_done()
        o = entry.options
        assert (o["hidden_rooms"], o["idle_minutes"], o["auto_off"], o["sound_threshold_db"], o["ignored_sources"]) == (
            ["kitchen", "dining-room", "terrace"], 25, False, -50.0, ["birds"])
        assert o["caps"]["toilet"] == -28
        device = entry.runtime_data
        assert device.sound_threshold_db == -50 and device.ignored_sources == {"birds"}
        assert [r["id"] for r in device.state()["rooms"] if r["hidden"]] == ["kitchen", "dining-room", "terrace"]
        registry = er.async_get(hass)
        assert registry.async_get("number.terrace_volume").hidden_by == er.RegistryEntryHider.INTEGRATION
        assert registry.async_get("media_player.kitchen").hidden_by == er.RegistryEntryHider.INTEGRATION
        assert registry.async_get("number.toilet_volume").hidden_by is None

        # Show them again.
        await ws.send_json({"id": 2, "type": f"{DOMAIN}/settings", "values": {"hidden_rooms": []}})
        assert (await ws.receive_json())["success"]
        await hass.async_block_till_done()
        assert registry.async_get("number.terrace_volume").hidden_by is None

        # Invalid values are refused with a readable message and change nothing.
        await ws.send_json({"id": 3, "type": f"{DOMAIN}/settings", "values": {"idle_minutes": 0}})
        msg = await ws.receive_json()
        assert not msg["success"] and "Minutes" in msg["error"]["message"]
        await ws.send_json({"id": 4, "type": f"{DOMAIN}/settings", "values": {"hidden_rooms": ["garage"]}})
        assert not (await ws.receive_json())["success"]
        assert entry.options["idle_minutes"] == 25

        # The subscribe event carries the settings and the admin flag.
        await ws.send_json({"id": 5, "type": f"{DOMAIN}/subscribe"})
        assert (await ws.receive_json())["success"]
        event = (await ws.receive_json())["event"]
        assert event["isAdmin"] is True and event["settings"]["idle_minutes"] == 25

        # Non-admin users can watch and use the rooms, but not change settings or caps.
        ro = await hass_ws_client(hass, hass_read_only_access_token)
        await ro.send_json({"id": 1, "type": f"{DOMAIN}/settings", "values": {"auto_off": True}})
        assert (await ro.receive_json())["error"]["code"] == "unauthorized"
        await ro.send_json({"id": 2, "type": f"{DOMAIN}/cap", "room_id": "toilet", "max_db": -20})
        assert (await ro.receive_json())["error"]["code"] == "unauthorized"
        assert entry.options["auto_off"] is False
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await fake.stop()


async def test_living_room_unit_power_and_stereo(hass: HomeAssistant, hass_ws_client, socket_enabled) -> None:
    """Second unit: its entities, its own power switch following the main one (power sync, switchable from
    the panel), and the room switched to its stereo outputs in the settings."""
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {
        "rack": {"name": "Rack", "initial": True}, "living": {"name": "Living rack", "initial": True}}})
    fake = FakeClearOne()
    port = await fake.start()
    entry = MockConfigEntry(domain=DOMAIN, title="ClearOne test", unique_id="127.0.0.1_0",
                            data={"host": "127.0.0.1", "port": port, "username": "u", "password": "p", "device_id": "0"},
                            options={"power_entity": "input_boolean.rack", "power2_entity": "input_boolean.living"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    for _ in range(60):
        await hass.async_block_till_done()
        if entry.runtime_data.status == "ready":
            break
        await asyncio.sleep(0.05)
    device = entry.runtime_data

    async def flip(entity: str, on: bool) -> None:
        await hass.services.async_call("input_boolean", "turn_on" if on else "turn_off", {"entity_id": entity}, blocking=True)
        await hass.async_block_till_done()
        await hass.async_block_till_done()

    try:
        assert hass.states.get("number.living_room_volume").state == "-20.0"
        assert hass.states.get("switch.living_room_turntable").state == "off"
        assert hass.states.get("switch.toilet_turntable").state == "off"
        assert hass.states.get("media_player.living_room") is not None
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.living_room_turntable"}, blocking=True)
        assert "#D1 MTRX 11 L 13 O 1" in fake.received and "#D1 MTRX 12 L 13 O 1" in fake.received
        assert hass.states.get("switch.toilet_radio").state == "off"

        # Source select: exactly one source; a mix has no current option.
        await hass.services.async_call("select", "select_option", {"entity_id": "select.living_room_source", "option": "Radio"}, blocking=True)
        await asyncio.sleep(0.25)
        select = hass.states.get("select.living_room_source")
        assert select.state == "Radio" and select.attributes["sources_on"] == ["Radio"]
        assert select.attributes["options"] == ["Arylic", "Birds", "Alexa", "Turntable", "Radio"]
        assert hass.states.get("switch.living_room_turntable").state == "off"
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.living_room_birds"}, blocking=True)
        await asyncio.sleep(0.25)
        select = hass.states.get("select.living_room_source")
        assert select.state == "unknown" and select.attributes["sources_on"] == ["Birds", "Radio"]

        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
        assert (await ws.receive_json())["success"]
        event = (await ws.receive_json())["event"]
        assert event["power2"] == {"entity": "input_boolean.living", "name": "Living rack", "on": True, "unit": "living"}
        assert event["powerSync"] is True and [u["online"] for u in event["units"]] == [True, True]

        # Power sync on (default): the second unit follows the main relay off and on.
        await flip("input_boolean.rack", False)
        assert hass.states.get("input_boolean.living").state == "off"
        assert device.unit_online["living"] is False
        assert hass.states.get("number.living_room_volume").state == "unavailable"
        assert hass.states.get("number.toilet_volume").state != "unavailable"  # (the fake main unit stays reachable)
        await flip("input_boolean.rack", True)
        assert hass.states.get("input_boolean.living").state == "on"

        # Switched off in the panel (any user): the second unit no longer follows.
        await ws.send_json({"id": 2, "type": f"{DOMAIN}/power_sync", "on": False})
        while (msg := await ws.receive_json()).get("id") != 2:
            pass
        assert msg["success"] and entry.options["power_sync"] is False
        await flip("input_boolean.rack", False)
        assert hass.states.get("input_boolean.living").state == "on"
        await flip("input_boolean.rack", True)

        # Its own power button.
        await ws.send_json({"id": 3, "type": f"{DOMAIN}/power", "on": False, "unit": "living"})
        while (msg := await ws.receive_json()).get("id") != 3:
            pass
        assert msg["success"] and hass.states.get("input_boolean.living").state == "off"
        await ws.send_json({"id": 4, "type": f"{DOMAIN}/power", "on": True, "unit": "living"})
        while (msg := await ws.receive_json()).get("id") != 4:
            pass
        assert msg["success"] and hass.states.get("input_boolean.living").state == "on"
        await device.refresh()
        await hass.async_block_till_done()
        assert hass.states.get("number.living_room_volume").state == "-20.0"

        # Stereo amplifier: outputs 1 (L) + 2 (R); applied live, without reloading.
        await ws.send_json({"id": 5, "type": f"{DOMAIN}/settings", "values": {"stereo_rooms": ["living-room"]}})
        while (msg := await ws.receive_json()).get("id") != 5:
            pass
        assert msg["success"], msg
        for _ in range(40):
            await hass.async_block_till_done()
            if device.room("living-room")["outputs"] == [1, 2] and "living-room" in device.room_state:
                break
            await asyncio.sleep(0.05)
        assert entry.runtime_data is device
        assert device.room("living-room")["stereo"] and device.room("living-room")["gainDb"] == -20.0
        await hass.services.async_call("number", "set_value", {"entity_id": "number.living_room_volume", "value": -30}, blocking=True)
        assert "#D1 GAIN 1 O -30.0 A" in fake.received and "#D1 GAIN 2 O -30.0 A" in fake.received
        await ws.send_json({"id": 6, "type": f"{DOMAIN}/settings", "values": {"stereo_rooms": ["toilet"]}})
        while (msg := await ws.receive_json()).get("id") != 6:
            pass
        assert not msg["success"]  # only rooms with stereo outputs
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await fake.stop()
