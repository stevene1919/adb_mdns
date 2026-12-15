"""Unit tests for coordinator lifecycle, background tasks, registry, and health poll."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaPlayerState

from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_lifecycle_setup_background_and_unload() -> None:
    """Test lifecycle setup, initial background load, scheduling, health, and unload."""
    coord, entry, client = build_mock_coordinator()
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]

    client.is_connected = False

    async def set_connected(*_args: object, **_kwargs: object) -> None:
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
    assert coord._spawn_background_task(asyncio.sleep(0), "t") is None

    # async_setup with port <= 0, awaitable aiozc, and browser callback
    coord.entry = entry
    client.port = 0
    client.is_connected = False
    client.connect = AsyncMock()
    mock_browser = MagicMock()
    mock_browser.async_cancel = AsyncMock(side_effect=RuntimeError("cancel err"))
    mock_aiozc = SimpleNamespace(zeroconf=MagicMock())

    async def fake_get_aiozc(_hass: object) -> SimpleNamespace:
        return mock_aiozc

    with (
        patch.object(coord, "async_discover_port", new_callable=AsyncMock, return_value=41234),
        patch.object(coord, "_async_initial_background_load", new_callable=AsyncMock),
        patch(
            "custom_components.adb_mdns.coordinator.lifecycle.zeroconf.async_get_async_zeroconf",
            fake_get_aiozc,
            create=True,
        ),
        patch("custom_components.adb_mdns.coordinator.lifecycle.AsyncServiceBrowser", return_value=mock_browser) as cls,
    ):
        await coord.async_setup()
        handler = cls.call_args.kwargs["handlers"][0]
        handler(service_type="_adb-tls-connect._tcp.local.", name="adb-SER123._adb-tls-connect._tcp.local.")
        coord.hass.loop.call_soon_threadsafe.assert_called_once()
        coord.hass.async_create_task.call_args.args[0].close()
        await coord.async_unload()

    client.port = 33617
    client.connect = AsyncMock(side_effect=RuntimeError("fail"))
    with patch(
        "custom_components.adb_mdns.coordinator.lifecycle.zeroconf.async_get_async_zeroconf",
        side_effect=RuntimeError("zc fail"),
        create=True,
    ):
        await coord.async_setup()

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
        await asyncio.gather(coord._health_task, coord._apps_task, coord._screencap_task)  # type: ignore[arg-type]
    assert mock_upd.call_count >= 2

    coord._screencap_task = None
    with patch.object(coord, "async_screencap", side_effect=RuntimeError("drm")):
        coord.async_schedule_screencap()
        await coord._screencap_task  # type: ignore[misc]

    client.shell = AsyncMock(return_value="##INPUTS\nTvInputInfo{id=com.test/.Hdmi/HW1}\n")
    await coord._async_update_health()


@pytest.mark.anyio
async def test_coordinator_registry_and_health() -> None:
    """Test device properties, device registry enrichment, installed apps fallback, and health poll."""
    coord, _entry, client = build_mock_coordinator()
    props_out = (
        "##PROPS\nNAME=Living TV\nMFG=Google\nMODEL=Chromecast\nVER=14\nSDK=34\n"
        "SERIAL=SN_NEW\nBUILD=B1\nHDMI_TYPE=4\n"
        "##LINK\n2: wlan0: <UP> link/ether aa:bb:cc:dd:ee:ff\n"
        "##ADDR\n2: wlan0 inet 192.168.50.10/24\n"
    )
    client.shell = AsyncMock(return_value=props_out)
    mock_dev = MagicMock()
    mock_dev.id = "dev_1"
    mock_dev.name = "Old"
    mock_dev.manufacturer = "Old"
    mock_dev.model = "Old"
    mock_dev.sw_version = "12"
    mock_dev.serial_number = "OLD_SN"
    mock_dev.identifiers = {("adb_mdns", coord.entry.entry_id)}
    mock_dev.connections = set()
    mock_reg = MagicMock()

    with (
        patch("homeassistant.helpers.device_registry.async_get", return_value=mock_reg),
        patch("homeassistant.helpers.device_registry.async_entries_for_config_entry", return_value=[mock_dev]),
    ):
        props = await coord.async_fetch_device_properties()
        assert props["serialno"] == "SN_NEW"
        mock_reg.async_update_device.assert_called_once()
        assert ("adb_mdns", "SN_NEW") in mock_reg.async_update_device.call_args[1]["new_identifiers"]

    client.shell = AsyncMock(side_effect=["", "package:com.google.android.youtube.tv\n"])
    assert await coord.async_refresh_installed_apps() == ["com.google.android.youtube.tv"]

    health_out = (
        "##MEM\nMemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n"
        "##DISK\n1000 2000 4096\n##CPU\ncpu 100 10 20 870 0 0 0 0\n"
        "##THERMAL\nThermal Status: 0\nTemperature{mValue=45.0, mType=13, mName=SoC}\n"
        "##ZONES\n##PWR\nmLastGlobalWakeReason=POWER_BUTTON\n##BT\nenabled: true\n##BTIN\n"
        "##RECENTS\n* Recent #1: Task{1 #1 type=standard A=com.netflix.ninja}\n"
        "##SETTINGS\nwindow_animation_scale=1\n##INPUTS\n"
    )
    client.shell = AsyncMock(return_value=health_out)
    await coord._async_update_health()
    assert coord.mem_info == (2048000, 1024000)
    assert coord.thermal_state is not None and coord.thermal_state.max_temperature == 45.0
    assert coord.running_apps == ["com.netflix.ninja"]


@pytest.mark.anyio
async def test_health_poll_failure_and_recovery_logging(caplog: pytest.LogCaptureFixture) -> None:
    """Test _async_update_health logs first failure at WARNING, repeats at DEBUG, and recovery at INFO."""
    coord, _entry, client = build_mock_coordinator()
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

        client.shell = AsyncMock(side_effect=TimeoutError("timed out again"))
        await coord._async_update_health()
        warnings_after = [
            r for r in caplog.records if r.levelno == logging.WARNING and "Health poll failed" in r.message
        ]
        assert len(warnings_after) == 2
