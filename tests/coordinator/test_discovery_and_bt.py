"""Unit tests for coordinator mDNS discovery, IPv4/IPv6 matching, and Bluetooth control."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed
from zeroconf import ServiceStateChange

from custom_components.adb_mdns.const import CONF_HOST, CONF_PORT, CONF_SERIALNO
from custom_components.adb_mdns.core import AdbConnectionError
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_bluetooth_resolution_and_slice_controls() -> None:
    """Test Bluetooth device resolution, pair fallback, and slice connect/disconnect."""
    coord, _entry, client = build_mock_coordinator()
    coord.bluetooth_info = None
    coord.data = {
        "bluetooth_devices": [
            {"name": "Sony WH", "address": "AA:BB:CC:DD:EE:FF", "type": "audio", "connected": True},
            {"name": "Remote", "address": "11:22:33:44:55:66", "type": "input", "connected": False},
        ]
    }
    assert coord._resolve_bluetooth_device("") is None
    assert coord._resolve_bluetooth_device("Sony WH (EE:FF)")["address"] == "AA:BB:CC:DD:EE:FF"  # type: ignore[index]
    assert coord._resolve_bluetooth_device("Remote")["type"] == "input"  # type: ignore[index]
    assert coord._resolve_bluetooth_device("99:88:77:66:55:44")["address"] == "99:88:77:66:55:44"  # type: ignore[index]
    assert coord._resolve_bluetooth_device("Unknown") is None

    with (
        patch("custom_components.adb_mdns.coordinator.bluetooth.asyncio.sleep", new_callable=AsyncMock),
        patch.object(coord, "async_request_refresh", new_callable=AsyncMock),
    ):
        client.shell = AsyncMock(side_effect=["Error: Activity not started", "ok"])
        await coord.async_pair_bluetooth()
        assert client.shell.await_count == 2

        await coord.async_connect_bluetooth("Missing")
        client.shell = AsyncMock(return_value="ok")
        await coord.async_connect_bluetooth("Sony WH")
        await coord.async_disconnect_bluetooth("Sony WH")
        await coord.async_disconnect_bluetooth("Remote")
        await coord.async_disconnect_bluetooth("Missing")


@pytest.mark.anyio
async def test_discovery_port_ip_matching_and_removed_events() -> None:
    """Test mDNS discovery, _match_service_address IPv4 preference, and Removed filtering."""
    coord, entry, client = build_mock_coordinator()
    coord.hass.loop = asyncio.get_running_loop()
    coord.hass.async_create_task = lambda c: asyncio.create_task(c)
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

    async def awaitable_none(_hass: object) -> None:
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

    aiozc.async_get_service_info = AsyncMock(
        return_value=SimpleNamespace(parsed_addresses=lambda: ["192.168.50.10"], port=45555)
    )
    await coord._handle_zeroconf_update(
        aiozc, "_adb-tls-connect._tcp.local.", "adb-NEWSER._adb-tls-connect._tcp.local."
    )
    client.disconnect.assert_awaited()

    aiozc.async_get_service_info = AsyncMock(side_effect=RuntimeError("err"))
    await coord._handle_zeroconf_update(aiozc, "_adb-tls-connect._tcp.local.", "bad")

    # _match_service_address keeps active host and prefers non-link-local IPv4 over fe80::
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617, CONF_SERIALNO: "SER123"}
    coord.host = "192.168.50.10"
    coord.client.host = "192.168.50.10"
    coord.device_properties = {"serialno": "SER123"}
    assert coord._match_service_address(["fe80::1", "192.168.50.10"], "SER123") == "192.168.50.10"
    assert coord._match_service_address(["fe80::1", "192.168.50.99"], "SER123") == "192.168.50.99"
    assert coord._match_service_address(["fe80::1"], "SER123") is None

    # ServiceStateChange.Removed events are ignored without querying service info
    aiozc_removed = MagicMock()
    aiozc_removed.zeroconf = MagicMock()
    aiozc_removed.async_get_service_info = AsyncMock()

    class _CaptureBrowser:
        def __init__(self, _zc: object, _types: object, handlers: list[object]) -> None:
            for h in handlers:
                h(  # type: ignore[operator]
                    zeroconf=aiozc_removed.zeroconf,
                    service_type="_adb-tls-connect._tcp.local.",
                    name="adb-SER123._adb-tls-connect._tcp.local.",
                    state_change=ServiceStateChange.Removed,
                )

        async def async_cancel(self) -> None:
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


@pytest.mark.anyio
async def test_coordinator_discovery_and_log_when_unavailable(caplog: pytest.LogCaptureFixture) -> None:
    """Test mDNS port discovery, runtime IP update, and deduplicated unavailable/recovery logging."""
    coord, _entry, client = build_mock_coordinator()
    coord.hass.loop = asyncio.get_running_loop()
    coord.hass.async_create_task = lambda c: asyncio.create_task(c)
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

    aiozc = MagicMock()
    aiozc.zeroconf = MagicMock()
    aiozc.async_get_service_info = AsyncMock(
        return_value=SimpleNamespace(parsed_addresses=lambda: ["192.168.50.99"], port=43210)
    )

    class _FakeBrowser:
        def __init__(self, _zc: object, _types: object, handlers: list[object]) -> None:
            for h in handlers:
                h(  # type: ignore[operator]
                    service_type="_adb-tls-connect._tcp.local.",
                    name="adb-SERIAL_TEST_123-g7eYia._adb-tls-connect._tcp.local.",
                )

        async def async_cancel(self) -> None:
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

    # Runtime IP + port update via _handle_zeroconf_update
    aiozc2 = MagicMock()
    aiozc2.async_get_service_info = AsyncMock(
        return_value=SimpleNamespace(parsed_addresses=lambda: ["192.168.50.88"], port=45000)
    )
    await coord._handle_zeroconf_update(
        aiozc2,
        "_adb-tls-connect._tcp.local.",
        "adb-SERIAL_TEST_123-rAnDoM._adb-tls-connect._tcp.local.",
    )
    assert coord.host == "192.168.50.88"
    assert coord.client.host == "192.168.50.88"
    client.update_port.assert_called_with(45000)
    coord.async_request_refresh.assert_called_once()

    # Log-when-unavailable deduplication & recovery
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

        client.is_connected = True
        coord.device_properties = {"model": "Chromecast", "sw_version": "14"}
        client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Asleep\n")
        await coord._async_update_data()
        infos = [r for r in caplog.records if r.levelno == logging.INFO and "back online" in r.message]
        assert len(infos) == 1
