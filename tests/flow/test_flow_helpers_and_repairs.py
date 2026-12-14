"""Unit tests for flow_helpers (mDNS discovery & serial parsing) and repairs."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.adb_mdns.flow_helpers import async_discover_mdns_ports, parse_serial_from_mdns_name
from custom_components.adb_mdns.repairs import async_create_fix_flow


@pytest.mark.anyio
async def test_flow_helpers_discover_ports_and_serial_parsing() -> None:
    """Test async_discover_mdns_ports and parse_serial_from_mdns_name."""
    assert parse_serial_from_mdns_name("adb-18031HFDD3DFD9-g7eYia._adb-tls-connect._tcp.local.") == "18031HFDD3DFD9"
    assert parse_serial_from_mdns_name("adb-18031HFDD3DFD9._adb-tls-pairing._tcp.local.") == "18031HFDD3DFD9"
    assert parse_serial_from_mdns_name("adb-emulator-5554-abc123._adb-tls-connect._tcp.local.") == "emulator-5554"
    assert parse_serial_from_mdns_name("unrelated-service._tcp.local.") is None
    assert parse_serial_from_mdns_name("") is None

    hass = MagicMock()
    assert await async_discover_mdns_ports(hass, "") == (0, 0)

    with patch(
        "custom_components.adb_mdns.flow_helpers.zeroconf.async_get_async_zeroconf", return_value=None, create=True
    ):
        assert await async_discover_mdns_ports(hass, "192.168.50.10", timeout=0.05) == (0, 0)

    aiozc = MagicMock()
    aiozc.zeroconf = MagicMock()
    aiozc.async_get_service_info = AsyncMock(
        side_effect=[
            SimpleNamespace(parsed_addresses=lambda: ["192.168.50.10"], port=37111),
            SimpleNamespace(parsed_addresses=lambda: ["192.168.50.10"], port=42222),
        ]
    )

    class _FakeBrowser:
        def __init__(self, _zc: object, _types: object, handlers: list[object]) -> None:
            for h in handlers:
                h(service_type="_adb-tls-pairing._tcp.local.", name="adb-1._adb-tls-pairing._tcp.local.")  # type: ignore[operator]
                h(service_type="_adb-tls-connect._tcp.local.", name="adb-1._adb-tls-connect._tcp.local.")  # type: ignore[operator]

        async def async_cancel(self) -> None:
            pass

    hass.loop = asyncio.get_running_loop()
    hass.async_create_task = lambda coro: asyncio.create_task(coro)

    with (
        patch(
            "custom_components.adb_mdns.flow_helpers.zeroconf.async_get_async_zeroconf",
            return_value=aiozc,
            create=True,
        ),
        patch("custom_components.adb_mdns.flow_helpers.AsyncServiceBrowser", _FakeBrowser),
    ):
        assert await async_discover_mdns_ports(hass, "192.168.50.10", timeout=1.0) == (37111, 42222)


@pytest.mark.anyio
async def test_repairs_flow() -> None:
    """Test repairs fix flow creation and confirmation step."""
    flow = await async_create_fix_flow(MagicMock(), "pairing_revoked", {"host": "192.168.50.10"})
    result = await flow.async_step_init()
    assert result["type"] == "form" and result["step_id"] == "confirm"
    assert (await flow.async_step_confirm({}))["type"] == "create_entry"
