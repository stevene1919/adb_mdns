"""Tests for coordinator actions, discovery, lifecycle, registry, and unavailability logging."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.core import AdbConnectionError
from custom_components.adb_mdns.tv import RecentTask, TvInput


def _make_coord() -> tuple[AndroidTvAdbCoordinator, MagicMock, MagicMock]:
    hass = MagicMock()
    hass.loop = asyncio.get_running_loop()
    hass.async_create_task = lambda coro: asyncio.create_task(coro)
    entry = MagicMock()
    entry.entry_id = "coord_entry_1"
    entry.title = "Coord TV"
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617, "serialno": "SN1"}
    entry.options = {}
    entry.async_create_background_task = lambda _hass, coro, name=None: asyncio.create_task(coro, name=name)

    client = MagicMock()
    client.host = "192.168.50.10"
    client.port = 33617
    client.is_connected = True
    client.connect = AsyncMock()
    client.disconnect = AsyncMock()
    client.shell = AsyncMock(return_value="")
    client.exec_raw = AsyncMock(return_value=b"\x89PNGtest")

    coord = AndroidTvAdbCoordinator(hass, entry, client)
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    return coord, entry, client


@pytest.mark.anyio
async def test_coordinator_actions_coverage() -> None:
    """Test volume fallback, input selection, text/search, bluetooth, and maintenance actions."""
    coord, _entry, client = _make_coord()
    coord.max_volume = 15.0
    coord.inputs = [
        TvInput(id="HW1", kind="hdmi", port=1, device="", label="HDMI 1", key=243),
        TvInput(id="TUNER", kind="tuner", port=0, device="", label="Live TV", key=170),
    ]
    coord.open_app_tasks = [RecentTask(task_id=7, package="com.netflix.ninja")]
    coord.installed_apps = ["com.netflix.ninja"]
    coord.bluetooth_info = {
        "devices": [
            {"address": "AA:BB:CC:DD:EE:01", "name": "Buds", "type": "audio", "connected": False},
            {"address": "AA:BB:CC:DD:EE:02", "name": "Headphones", "type": "audio", "connected": True},
        ]
    }

    with patch("custom_components.adb_mdns.coordinator.actions.asyncio.sleep", new_callable=AsyncMock):
        # Volume with CEC fallback
        client.shell = AsyncMock(side_effect=["", "volume is 5 in range [0..15]", "", "", ""])
        await coord.async_set_volume_level(0.5)  # target abs=8 -> 3 key steps
        assert client.shell.await_count >= 4

        client.shell = AsyncMock(return_value="")
        await coord.async_mute_volume(True)
        await coord.async_stop_app("com.netflix.ninja")
        await coord.async_select_input("HDMI 1")
        await coord.async_select_input("Live TV")
        await coord.async_select_input("com.example.passthrough/HW2")
        await coord.async_send_text("hello", submit=True)
        await coord.async_search("cats", target="youtube")
        res = await coord.async_trim_caches()
        assert res == ""
        await coord.async_start_screensaver()
        await coord.async_set_setting("global", "animator_duration_scale", 0)
        assert coord.settings["animator_duration_scale"] == "0"
        await coord.async_run_command("home")
        await coord.async_run_command("uname -a")
        await coord.async_reboot()
        await coord.async_pair_bluetooth()
        await coord.async_connect_bluetooth("Buds")
        await coord.async_disconnect_bluetooth("Headphones")


@pytest.mark.anyio
async def test_coordinator_registry_and_health() -> None:
    """Test device properties, device registry update with new_identifiers, installed apps, and health poll."""
    coord, entry, client = _make_coord()
    props_out = (
        "##PROPS\nNAME=Living TV\nMFG=Google\nMODEL=Chromecast\nVER=14\nSDK=34\n"
        "SERIAL=SN_NEW\nBUILD=U1\nHDMI_TYPE=4\n"
        "##LINK\n2: wlan0: <BROADCAST> link/ether aa:bb:cc:dd:ee:ff\n"
        "##ADDR\n2: wlan0    inet 192.168.50.10/24\n"
    )
    client.shell = AsyncMock(return_value=props_out)
    mock_dev = MagicMock()
    mock_dev.id = "dev_1"
    mock_dev.name = "Old"
    mock_dev.manufacturer = "Old"
    mock_dev.model = "Old"
    mock_dev.sw_version = "12"
    mock_dev.serial_number = "OLD_SN"
    mock_dev.identifiers = {("adb_mdns", "coord_entry_1")}
    mock_dev.connections = set()
    mock_reg = MagicMock()

    with (
        patch("homeassistant.helpers.device_registry.async_get", return_value=mock_reg),
        patch("homeassistant.helpers.device_registry.async_entries_for_config_entry", return_value=[mock_dev]),
    ):
        props = await coord.async_fetch_device_properties()
        assert props["serialno"] == "SN_NEW"
        mock_reg.async_update_device.assert_called_once()
        kwargs = mock_reg.async_update_device.call_args[1]
        assert "new_identifiers" in kwargs
        assert ("adb_mdns", "SN_NEW") in kwargs["new_identifiers"]

    # Installed apps fallback when -3 returns empty
    client.shell = AsyncMock(side_effect=["", "package:com.google.android.youtube.tv\n"])
    apps = await coord.async_refresh_installed_apps()
    assert apps == ["com.google.android.youtube.tv"]

    # Health poll
    health_out = (
        "##MEM\nMemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n"
        "##DISK\n1000 2000 4096\n"
        "##CPU\ncpu 100 10 20 870 0 0 0 0\n"
        "##THERMAL\nThermal Status: 0\nTemperature{mValue=45.0, mType=13, mName=SoC}\n"
        "##ZONES\n"
        "##PWR\nmLastGlobalWakeReason=POWER_BUTTON\n"
        "##BT\nenabled: true\n"
        "##BTIN\n"
        "##RECENTS\n* Recent #1: Task{1 #1 type=standard A=com.netflix.ninja}\n"
        "##SETTINGS\nwindow_animation_scale=1\n"
        "##INPUTS\n"
    )
    client.shell = AsyncMock(return_value=health_out)
    await coord._async_update_health()
    assert coord.mem_info == (2048000, 1024000)
    assert coord.thermal_state is not None
    assert coord.thermal_state.max_temperature == 45.0
    assert coord.running_apps == ["com.netflix.ninja"]


@pytest.mark.anyio
async def test_coordinator_discovery_and_log_when_unavailable(caplog: pytest.LogCaptureFixture) -> None:
    """Test mDNS port discovery and deduplicated unavailable/recovery logging."""
    coord, _entry, client = _make_coord()

    aiozc = MagicMock()
    aiozc.zeroconf = MagicMock()
    aiozc.async_get_service_info = AsyncMock(
        return_value=SimpleNamespace(parsed_addresses=lambda: ["192.168.50.99"], port=43210)
    )

    class _FakeBrowser:
        def __init__(self, _zc, _types, handlers):
            for h in handlers:
                h(service_type="_adb-tls-connect._tcp.local.", name="adb-SN1-g7eYia._adb-tls-connect._tcp.local.")

        async def async_cancel(self):
            pass

    with (
        patch(
            "custom_components.adb_mdns.coordinator.discovery.zeroconf.async_get_async_zeroconf",
            return_value=aiozc,
            create=True,
        ),
        patch("custom_components.adb_mdns.coordinator.discovery.AsyncServiceBrowser", _FakeBrowser),
    ):
        port = await coord.async_discover_port(timeout=1.0)
        assert port == 43210
        assert coord.host == "192.168.50.99"

    # Log-when-unavailable deduplication
    client.is_connected = False
    client.connect = AsyncMock(side_effect=AdbConnectionError("refused"))
    coord.async_discover_port = AsyncMock(return_value=0)  # type: ignore[method-assign]

    with caplog.at_level(logging.DEBUG, logger="custom_components.adb_mdns"):
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "unavailable" in r.message]
        assert len(warnings) == 1

        # Recovery logs INFO once
        client.is_connected = True
        coord.device_properties = {"model": "Chromecast", "sw_version": "14"}
        client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Asleep\n")
        await coord._async_update_data()
        infos = [r for r in caplog.records if r.levelno == logging.INFO and "back online" in r.message]
        assert len(infos) == 1


@pytest.mark.anyio
async def test_health_poll_failure_and_recovery_logging(caplog: pytest.LogCaptureFixture) -> None:
    """Test _async_update_health logs first failure at WARNING, repeats at DEBUG, and recovery at INFO."""
    coord, _entry, client = _make_coord()
    client.shell = AsyncMock(side_effect=TimeoutError("timed out"))

    with caplog.at_level(logging.DEBUG, logger="custom_components.adb_mdns"):
        await coord._async_update_health()
        await coord._async_update_health()

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "Health poll failed" in r.message]
        debugs = [r for r in caplog.records if r.levelno == logging.DEBUG and "Health poll still failing" in r.message]
        assert len(warnings) == 1
        assert len(debugs) == 1

        client.shell = AsyncMock(return_value="##MEM\nMemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n")
        await coord._async_update_health()
        recoveries = [r for r in caplog.records if r.levelno == logging.INFO and "Health poll recovered" in r.message]
        assert len(recoveries) == 1

        # A later failure logs WARNING again
        client.shell = AsyncMock(side_effect=TimeoutError("timed out again"))
        await coord._async_update_health()
        warnings_after = [
            r for r in caplog.records if r.levelno == logging.WARNING and "Health poll failed" in r.message
        ]
        assert len(warnings_after) == 2
