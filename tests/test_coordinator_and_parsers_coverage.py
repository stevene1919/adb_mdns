"""Coverage tests for coordinator mixins, TV parsers, apps, and media_player."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.exceptions import HomeAssistantError

from custom_components.adb_mdns.const import CONF_HOST, CONF_PORT, CONF_SERIALNO
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.diagnostics import async_get_config_entry_diagnostics
from custom_components.adb_mdns.entity import AndroidTvAdbEntity, normalize_mac
from custom_components.adb_mdns.media_player import AndroidTvAdbMediaPlayer
from custom_components.adb_mdns.tv.apps import app_icon, app_name, resolve_app
from custom_components.adb_mdns.tv.parser.inputs import (
    TvInput,
    input_fallback_key,
    parse_active_hdmi,
    parse_tv_inputs,
)
from custom_components.adb_mdns.tv.parser.power import parse_keyboard_proto, parse_wakefulness
from custom_components.adb_mdns.tv.parser.system import (
    _match_bt_device,
    cpu_percent,
    parse_bluetooth,
    parse_cpu_times,
    parse_float_setting,
    parse_meminfo,
    parse_storage,
    parse_thermal,
)


def _make_coord() -> tuple[AndroidTvAdbCoordinator, MagicMock, MagicMock]:
    hass = MagicMock()
    hass.loop = MagicMock()
    hass.async_create_task = lambda coro: asyncio.create_task(coro)
    entry = MagicMock()
    entry.entry_id = "entry_cov"
    entry.title = "Living TV"
    entry.unique_id = "SER123"
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617, CONF_SERIALNO: "SER123"}
    entry.options = {}
    client = MagicMock()
    client.host = "192.168.50.10"
    client.port = 33617
    client.is_connected = True
    client.connect = AsyncMock()
    client.disconnect = AsyncMock()
    client.shell = AsyncMock(return_value="")
    client.exec_raw = AsyncMock(return_value=b"")
    del entry.async_create_background_task
    coord = AndroidTvAdbCoordinator(hass, entry, client)
    return coord, entry, client


@pytest.mark.asyncio
async def test_lifecycle_setup_background_and_unload() -> None:
    """Test lifecycle setup, initial background load, scheduling, health, and unload."""
    coord, entry, client = _make_coord()

    # _async_initial_background_load happy path & exception
    client.is_connected = False

    async def set_connected(*_args, **_kwargs):
        client.is_connected = True

    client.connect = AsyncMock(side_effect=set_connected)
    with (
        patch.object(coord, "async_fetch_device_properties", new_callable=AsyncMock) as mock_props,
        patch.object(coord, "async_refresh_installed_apps", new_callable=AsyncMock) as mock_apps,
        patch.object(coord, "_async_update_health", new_callable=AsyncMock) as mock_health,
        patch.object(coord, "async_request_refresh", new_callable=AsyncMock) as mock_refresh,
    ):
        await coord._async_initial_background_load()
    mock_props.assert_awaited_once()
    mock_apps.assert_awaited_once()
    mock_health.assert_awaited_once()
    mock_refresh.assert_awaited_once()

    client.connect = AsyncMock(side_effect=RuntimeError("offline"))
    await coord._async_initial_background_load()

    # _spawn_background_task with non-Task closes coroutine
    coord.entry = SimpleNamespace(title="Living TV")
    coord.hass.async_create_task = MagicMock(return_value="not_a_task")
    coro = asyncio.sleep(0)
    assert coord._spawn_background_task(coro, "t") is None

    # async_setup with port <= 0, awaitable aiozc, and browser callback
    coord.entry = entry
    coord.hass.async_create_task = lambda c: asyncio.create_task(c)
    client.port = 0
    client.is_connected = False
    client.connect = AsyncMock()
    mock_browser = MagicMock()
    mock_browser.async_cancel = AsyncMock(side_effect=RuntimeError("cancel err"))
    mock_aiozc = SimpleNamespace(zeroconf=MagicMock())

    async def fake_get_aiozc(_hass):
        return mock_aiozc

    with (
        patch.object(coord, "async_discover_port", new_callable=AsyncMock, return_value=41234),
        patch.object(coord, "_async_initial_background_load", new_callable=AsyncMock),
        patch(
            "custom_components.adb_mdns.coordinator.lifecycle.zeroconf.async_get_async_zeroconf",
            fake_get_aiozc,
            create=True,
        ),
        patch(
            "custom_components.adb_mdns.coordinator.lifecycle.AsyncServiceBrowser",
            return_value=mock_browser,
        ) as mock_browser_cls,
    ):
        await coord.async_setup()
        # Invoke service_updated handler
        handler = mock_browser_cls.call_args.kwargs["handlers"][0]
        handler(service_type="_adb-tls-connect._tcp.local.", name="adb-SER123._adb-tls-connect._tcp.local.")
        coord.hass.loop.call_soon_threadsafe.assert_called_once()
        await coord.async_unload()

    # async_setup with connect error and zeroconf error
    client.port = 33617
    client.connect = AsyncMock(side_effect=RuntimeError("fail"))
    with patch(
        "custom_components.adb_mdns.coordinator.lifecycle.zeroconf.async_get_async_zeroconf",
        side_effect=RuntimeError("zc fail"),
        create=True,
    ):
        await coord.async_setup()

    # _merge_cached_telemetry with storage_info & bluetooth_info
    coord.storage_info = (1024 * 1024 * 500, 1024 * 1024 * 1000)
    coord.bluetooth_info = {"enabled": True, "devices": [{"name": "Buds", "address": "11:22:33:44:55:66"}]}
    merged = coord._merge_cached_telemetry({})
    assert merged["storage_available_mb"] == 500.0
    assert len(merged["bluetooth_devices"]) == 1

    # Single-flight schedule guards & valid PNG screencap
    running_task = MagicMock()
    running_task.done.return_value = False
    coord._health_task = running_task
    coord._apps_task = running_task
    coord._screencap_task = running_task
    coord.async_schedule_health_update()
    coord.async_schedule_installed_apps_refresh()
    coord.async_schedule_screencap()

    coord._health_task = None
    coord._apps_task = None
    coord._screencap_task = None
    coord.data = {"state": MediaPlayerState.IDLE}
    with (
        patch.object(coord, "_async_update_health", new_callable=AsyncMock),
        patch.object(coord, "async_refresh_installed_apps", new_callable=AsyncMock),
        patch.object(coord, "async_screencap", new_callable=AsyncMock, return_value=b"\x89PNG\r\n\x1a\n123"),
        patch.object(coord, "async_set_updated_data") as mock_upd,
    ):
        coord.async_schedule_health_update()
        coord.async_schedule_installed_apps_refresh()
        coord.async_schedule_screencap()
        await asyncio.gather(coord._health_task, coord._apps_task, coord._screencap_task)
    assert mock_upd.call_count >= 2

    # Screencap exception caught
    coord._screencap_task = None
    with patch.object(coord, "async_screencap", side_effect=RuntimeError("drm")):
        coord.async_schedule_screencap()
        await coord._screencap_task

    # _async_update_health with INPUTS and exception
    client.shell = AsyncMock(return_value="##INPUTS\nTvInputInfo{id=com.test/.Hdmi/HW1}\n")
    await coord._async_update_health()
    client.shell = AsyncMock(side_effect=RuntimeError("shell err"))
    await coord._async_update_health()


@pytest.mark.asyncio
async def test_bluetooth_discovery_and_actions_mixins() -> None:
    """Test Bluetooth resolution/commands, discovery edge cases, and actions."""
    coord, entry, client = _make_coord()

    # Bluetooth resolution via coord.data
    coord.bluetooth_info = None
    coord.data = {
        "bluetooth_devices": [
            {"name": "Sony WH", "address": "AA:BB:CC:DD:EE:FF", "type": "audio", "connected": True},
            {"name": "Remote", "address": "11:22:33:44:55:66", "type": "input", "connected": False},
        ]
    }
    assert coord._resolve_bluetooth_device("") is None
    assert coord._resolve_bluetooth_device("Sony WH (EE:FF)")["address"] == "AA:BB:CC:DD:EE:FF"
    assert coord._resolve_bluetooth_device("Remote")["type"] == "input"
    assert coord._resolve_bluetooth_device("99:88:77:66:55:44")["address"] == "99:88:77:66:55:44"
    assert coord._resolve_bluetooth_device("Unknown") is None

    with (
        patch("custom_components.adb_mdns.coordinator.bluetooth.asyncio.sleep", new_callable=AsyncMock),
        patch.object(coord, "async_request_refresh", new_callable=AsyncMock),
    ):
        # pair_bluetooth fallback
        client.shell = AsyncMock(side_effect=["Error: Activity not started", "ok"])
        await coord.async_pair_bluetooth()
        assert client.shell.await_count == 2

        # connect missing device
        await coord.async_connect_bluetooth("Missing")

        # disconnect audio, input, and missing
        client.shell = AsyncMock(return_value="ok")
        await coord.async_disconnect_bluetooth("Sony WH")
        await coord.async_disconnect_bluetooth("Remote")
        await coord.async_disconnect_bluetooth("Missing")

    # Discovery edge cases
    async def awaitable_none(_hass):
        return None

    with patch(
        "custom_components.adb_mdns.coordinator.discovery.zeroconf.async_get_async_zeroconf",
        awaitable_none,
        create=True,
    ):
        assert await coord.async_discover_port(timeout=0.05) == 0

    with patch(
        "custom_components.adb_mdns.coordinator.discovery.zeroconf.async_get_async_zeroconf",
        side_effect=RuntimeError("err"),
        create=True,
    ):
        assert await coord.async_discover_port(timeout=0.05) == 0

    # _check_service IP match & serial backfill
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617}
    coord.device_properties = {}
    aiozc = MagicMock()
    aiozc.async_get_service_info = AsyncMock(
        return_value=SimpleNamespace(parsed_addresses=lambda: ["192.168.50.10"], port=44444)
    )
    ev = asyncio.Event()
    ports: list[int] = []
    await coord._check_service(
        aiozc, "_adb-tls-connect._tcp.local.", "adb-NEWSER._adb-tls-connect._tcp.local.", ports, ev
    )
    assert ports == [44444]

    aiozc.async_get_service_info = AsyncMock(side_effect=RuntimeError("err"))
    await coord._check_service(aiozc, "_adb-tls-connect._tcp.local.", "bad", ports, ev)

    # _handle_zeroconf_update IP match + port change disconnects
    aiozc.async_get_service_info = AsyncMock(
        return_value=SimpleNamespace(parsed_addresses=lambda: ["192.168.50.10"], port=45555)
    )
    await coord._handle_zeroconf_update(
        aiozc, "_adb-tls-connect._tcp.local.", "adb-NEWSER._adb-tls-connect._tcp.local."
    )
    client.disconnect.assert_awaited()

    aiozc.async_get_service_info = AsyncMock(side_effect=RuntimeError("err"))
    await coord._handle_zeroconf_update(aiozc, "_adb-tls-connect._tcp.local.", "bad")

    # _match_service_address prefers active host and non-link-local IPv4 over fe80::
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617, CONF_SERIALNO: "SER123"}
    coord.host = "192.168.50.10"
    coord.client.host = "192.168.50.10"
    coord.device_properties = {"serialno": "SER123"}
    assert coord._match_service_address(["fe80::1", "192.168.50.10"], "SER123") == "192.168.50.10"
    assert coord._match_service_address(["fe80::1", "192.168.50.99"], "SER123") == "192.168.50.99"
    assert coord._match_service_address(["fe80::1"], "SER123") is None

    # ServiceStateChange.Removed events are ignored without querying service info
    from zeroconf import ServiceStateChange

    aiozc_removed = MagicMock()
    aiozc_removed.zeroconf = MagicMock()
    aiozc_removed.async_get_service_info = AsyncMock()
    captured_handlers: list[object] = []

    class _CaptureBrowser:
        def __init__(self, _zc, _types, handlers):
            captured_handlers.extend(handlers)
            for h in handlers:
                h(
                    zeroconf=aiozc_removed.zeroconf,
                    service_type="_adb-tls-connect._tcp.local.",
                    name="adb-SER123._adb-tls-connect._tcp.local.",
                    state_change=ServiceStateChange.Removed,
                )

        async def async_cancel(self):
            pass

    with (
        patch(
            "custom_components.adb_mdns.coordinator.discovery.zeroconf.async_get_async_zeroconf",
            return_value=aiozc_removed,
            create=True,
        ),
        patch("custom_components.adb_mdns.coordinator.discovery.AsyncServiceBrowser", _CaptureBrowser),
    ):
        assert await coord.async_discover_port(timeout=0.05) == 0
    aiozc_removed.async_get_service_info.assert_not_called()

    # Actions edge cases
    coord.data = {"is_on": False, "state": MediaPlayerState.OFF}
    with (
        patch("custom_components.adb_mdns.coordinator.actions.asyncio.sleep", new_callable=AsyncMock),
        patch.object(coord, "async_request_refresh", new_callable=AsyncMock),
    ):
        await coord.async_power_on()
        assert coord.data["is_on"] is True
        await coord.async_power_off()
        assert coord.data["is_on"] is False

        # launch_app with url
        await coord.async_launch_app("YouTube", url="https://youtu.be/abc")

        # launch_app resolve raises generic Exception -> fallback monkey
        coord._launch_component_cache.clear()
        with patch.object(coord, "_async_shell", side_effect=[RuntimeError("fail"), "ok"]):
            await coord.async_launch_app("com.example.app")

        # launch_app resolve raises HomeAssistantError -> re-raised
        with (
            patch.object(coord, "_async_shell", side_effect=HomeAssistantError("auth")),
            pytest.raises(HomeAssistantError),
        ):
            await coord.async_launch_app("com.example.app")

        # select_input fallback to key on am_start_failed and invalid id
        coord.inputs = [
            TvInput(id="com.tv/.Hdmi/HW1", kind="hdmi", port=1, device="", label="HDMI 1", key=243),
            TvInput(id="bad id!", kind="av", port=0, device="", label="AV", key=247),
        ]
        with patch.object(coord, "_async_shell", return_value="Error: Activity not started"):
            await coord.async_select_input("HDMI 1")
            await coord.async_select_input("AV")


def test_parsers_and_apps_edge_cases() -> None:
    """Test inputs parser, system parser, and apps helpers."""
    assert parse_active_hdmi("ResourceClientProfile{hdmi_port=2}") == 2
    assert parse_active_hdmi("ResourceClientProfile{}") is None

    inp = TvInput(id="hw1", kind="hdmi", port=1, device="PS5", label="HDMI 1 · PS5")
    assert inp.as_dict()["device"] == "PS5"
    assert input_fallback_key("av", 1) == 247
    assert input_fallback_key("component", 1) == 249
    assert input_fallback_key("vga", 1) == 251
    assert input_fallback_key("other", 1) == 0

    assert parse_tv_inputs("no inputs here") == []
    with patch("custom_components.adb_mdns.tv.parser.inputs._parse_tv_inputs", side_effect=RuntimeError("err")):
        assert parse_tv_inputs("x") == []

    raw_inputs = (
        "TvInputHardwareInfo {id=1, type=9, cable_connection_status=1}\n"
        "TvInputHardwareInfo {id=2, type=3}\n"
        "TvInputHardwareInfo {id=3, type=6}\n"
        "TvInputHardwareInfo {id=4, type=7}\n"
        "TvInputHardwareInfo {id=5, type=8}\n"
        "TvInputHardwareInfo {bad}\n"
        "TvInputInfo{id=com.tv/.Hdmi/HW1}\n"
        "TvInputInfo{id=com.tv/.Hdmi/HW99}\n"
        "TvInputInfo{id=com.tv/.Hdmi2/HW98}\n"
        "TvInputInfo{id=com.tv/.Composite/HW2}\n"
        "TvInputInfo{id=com.tv/.Component/HW3}\n"
        "TvInputInfo{id=com.tv/.Vga/HW4}\n"
        "TvInputInfo{id=com.tv/.Other/HW5}\n"
        "TvInputInfo{id=com.tv/.DtvTuner}\n"
        "com.tv/.Extra/HW10: something\n"
        "#--tvr-inputs--\n"
        "display_name: null, logical_address: 1, port_id: 1\n"
        "display_name: TV, logical_address: 0, port_id: 1\n"
        "display_name: Orphan, port_id: 0, physical_address: 0x0000\n"
        "display_name: Apple TV, logical_address: 4, port_id: 1, physical_address: 0x1000\n"
        "display_name: Apple TV, logical_address: 4, port_id: 1, physical_address: 0x1000\n"
    )
    parsed_inputs = parse_tv_inputs(raw_inputs, with_cec=True)
    assert any(i.kind == "tuner" for i in parsed_inputs)
    assert any(i.label == "VGA" for i in parsed_inputs)

    # System parser edge cases
    assert parse_thermal("Thermal Status: 0\nTemperature{mValue=bad, mType=0, mName=cpu}\n", "") is not None
    hal_skip = "Temperature{mValue=30.0, mType=2, mName=batt}\nTemperature{mValue=200.0, mType=0, mName=hot}\n"
    zones = "badline\ncpu_zone badint\nzero_zone 0\nsoc 42500\nambient 31\n"
    th = parse_thermal(hal_skip, zones)
    assert th is not None
    assert th.temperatures["soc"] == 42.5
    assert th.temperatures["ambient"] == 31.0
    assert parse_thermal("", "") is None

    assert parse_meminfo("invalid") is None
    assert parse_storage("1 2") is None
    assert parse_cpu_times("cpu 1 2") is None
    assert cpu_percent(None, (10, 100)) is None
    assert cpu_percent((50, 100), (40, 100)) is None

    assert _match_bt_device({"AA:BB:CC:DD:EE:FF": {"name": "X"}}, "XX:XX:XX:XX:EE:FF") == {"name": "X"}
    assert _match_bt_device({}, "11:22:33:44:55:66") is None

    bt_out = (
        "enabled: true\n"
        "Bonded devices:\n"
        "  AA:BB:CC:DD:EE:FF Sony [BR/EDR]\n"
        "  XX:XX:XX:XX:XX:XX Masked\n"
        "  11:22:33:44:55:66 Gamepad\n"
        "AdapterProperties\n"
        "profile connection policy(AA:BB:CC:DD:EE:FF): A2DP=100\n"
        "profile connection policy(11:22:33:44:55:66): HID_HOST=100\n"
        "=== A2dpStateMachine for AA:BB:CC:DD:EE:FF\n"
        "  mConnectionState: CONNECTED\n"
        "mActiveDevice: AA:BB:CC:DD:EE:FF\n"
        "    11:22:33:44:55:66 : 2\n"
    )
    btin = "badline\nSony (aka X)|bluetoothAddress=AA:BB:CC:DD:EE:FF\nExtraKB|other\n"
    bt_parsed = parse_bluetooth(bt_out, btin)
    assert bt_parsed is not None
    assert bt_parsed["enabled"] is True
    assert len(bt_parsed["devices"]) == 3

    assert parse_float_setting(None, 1.0) == 1.0
    assert parse_float_setting("bad", 2.0) == 2.0
    assert parse_float_setting("3.5") == 3.5

    # Apps helpers
    assert app_name(None) is None
    assert app_icon(None) == "mdi:application"
    assert resolve_app("") is None
    assert resolve_app("com.custom.pkg", installed=["com.netflix.ninja"]) == "com.custom.pkg"
    assert resolve_app("Netf", installed=["com.netflix.ninja"]) == "com.netflix.ninja"
    assert resolve_app("Netflx", installed=["com.netflix.ninja"]) == "com.netflix.ninja"
    assert resolve_app("zzzzzz", installed=["com.netflix.ninja"]) is None


def test_media_player_properties_when_empty_and_populated() -> None:
    """Test AndroidTvAdbMediaPlayer properties for None and populated data."""
    coord, entry, _ = _make_coord()
    coord.data = None
    mp = AndroidTvAdbMediaPlayer(coord, entry)
    assert mp.volume_level is None
    assert mp.is_volume_muted is None
    assert mp.app_id is None
    assert mp.media_title is None
    assert mp.media_artist is None
    assert mp.media_album_name is None
    assert mp.media_position is None
    assert mp.media_position_updated_at is None
    assert mp.media_image_hash is None
    assert mp.sound_mode == "HDMI"

    now = datetime.now()
    coord.data = {
        "state": MediaPlayerState.PLAYING,
        "volume_level": 0.4,
        "is_volume_muted": False,
        "current_app": "com.netflix.ninja",
        "media_title": "Movie",
        "media_artist": "Director",
        "media_album": "Season 1",
        "media_position": 120,
        "media_position_updated_at": now,
        "screencap_hash": "abc123",
        "audio_output": "HDMI",
    }
    assert mp.volume_level == 0.4
    assert mp.is_volume_muted is False
    assert mp.app_id == "com.netflix.ninja"
    assert mp.media_title == "Movie"
    assert mp.media_artist == "Director"
    assert mp.media_album_name == "Season 1"
    assert mp.media_position == 120
    assert mp.media_position_updated_at == now
    assert mp.media_image_hash == "abc123"
    assert mp.sound_mode == "HDMI"


@pytest.mark.asyncio
async def test_power_parser_and_diagnostics_runtime_data_branches() -> None:
    """Test parse_wakefulness, parse_keyboard_proto, and diagnostics runtime_data forms."""
    assert parse_wakefulness("mWakefulness=Awake") == "Awake"
    assert parse_wakefulness("none") is None
    assert parse_keyboard_proto("   ") is None
    assert parse_keyboard_proto("mInputShown=true") is True

    coord, entry, _ = _make_coord()
    entry.runtime_data = {"coordinator": coord}
    diag1 = await async_get_config_entry_diagnostics(MagicMock(), entry)
    assert "coordinator" in diag1

    entry.runtime_data = SimpleNamespace(coordinator=coord)
    diag2 = await async_get_config_entry_diagnostics(MagicMock(), entry)
    assert "coordinator" in diag2


@pytest.mark.asyncio
async def test_normalize_mac_filtering_and_diagnostics_registries() -> None:
    """Test normalize_mac filters placeholder MACs and diagnostics includes registry snapshots."""
    assert normalize_mac("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("ff:ff:ff:ff:ff:ff") is None
    assert normalize_mac("02:00:00:00:00:00") is None
    assert normalize_mac("00:00:00:00:00:00") is None
    assert normalize_mac("invalid") is None
    assert normalize_mac(None) is None

    coord, entry, _ = _make_coord()
    coord.device_properties = {"mac": "02:00:00:00:00:00", "name": "TV"}
    ent = AndroidTvAdbEntity(coord, entry)
    assert "connections" not in ent.device_info

    mock_dev = SimpleNamespace(
        id="dev1",
        name="Living TV",
        manufacturer="Google",
        model="Chromecast",
        sw_version="14",
        connections={("mac", "aa:bb:cc:dd:ee:ff")},
        identifiers={("adb_mdns", "SER123")},
    )
    mock_entity_entry = SimpleNamespace(entity_id="media_player.living_tv", unique_id="SER123_media_player")
    mock_state = SimpleNamespace(as_dict=lambda: {"entity_id": "media_player.living_tv", "state": "on", "context": {}})

    hass = MagicMock()
    hass.states.get.return_value = mock_state

    with (
        patch("homeassistant.helpers.device_registry.async_get", return_value=MagicMock()),
        patch("homeassistant.helpers.device_registry.async_entries_for_config_entry", return_value=[mock_dev]),
        patch("homeassistant.helpers.entity_registry.async_get", return_value=MagicMock()),
        patch("homeassistant.helpers.entity_registry.async_entries_for_device", return_value=[mock_entity_entry]),
        patch(
            "homeassistant.components.diagnostics.device_entry_as_dict",
            return_value={"connections": ["x"]},
            create=True,
        ),
        patch(
            "homeassistant.components.diagnostics.entity_entry_as_dict",
            return_value={"entity_id": "media_player.living_tv", "unique_id": "secret"},
            create=True,
        ),
    ):
        diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "device" in diag
    assert "media_player.living_tv" in diag["device"]["entities"]
    assert diag["device"]["entities"]["media_player.living_tv"]["state"] == {"state": "on"}
