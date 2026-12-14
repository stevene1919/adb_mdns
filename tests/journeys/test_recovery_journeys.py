"""End-to-end recovery journey tests using FakeAndroidTv."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from tests.journeys.fake_tv import FakeAndroidTv
from tests.journeys.fake_tv_harness import make_journey_stack


@pytest.mark.anyio
async def test_mdns_port_rotation_timeout_disconnect_and_reauth_recovery(caplog: pytest.LogCaptureFixture) -> None:
    """Test mDNS port rotation, 3-timeout disconnect + recovery logging, and reauth trigger."""
    tv = FakeAndroidTv(port=42000)
    _hass, _entry, coord, entities = make_journey_stack(tv)
    coord.async_set_updated_data = lambda d: setattr(coord, "data", d)  # type: ignore[method-assign]
    await coord.client.connect()
    coord.data = await coord._async_update_data()
    assert entities.adb_connected.is_on is True

    # 1. TV reboots onto new dynamic port 43111; mDNS update reconnects cleanly
    tv.port = 43111
    aiozc = MagicMock()
    aiozc.async_get_service_info = AsyncMock(
        return_value=SimpleNamespace(parsed_addresses=lambda: [tv.host], port=43111)
    )
    await coord._handle_zeroconf_update(
        aiozc, "_adb-tls-connect._tcp.local.", f"adb-{tv.serialno}-new._adb-tls-connect._tcp.local."
    )
    assert coord.client.port == 43111
    coord.data = await coord._async_update_data()
    assert entities.adb_connected.is_on is True

    # 2. Three consecutive timeouts disconnect stale client, then recovery logs INFO once
    tv.timeout_remaining = 3
    with caplog.at_level(logging.INFO, logger="custom_components.adb_mdns"):
        for _ in range(3):
            with pytest.raises(UpdateFailed):
                await coord._async_update_data()
        assert coord.is_connected is False

        coord.data = await coord._async_update_data()
        assert coord.is_connected is True
        assert any("back online" in r.message for r in caplog.records)

    # 3. Revoked ADB pairing raises ConfigEntryAuthFailed
    tv.reject_auth = True
    await coord.client.disconnect()
    with pytest.raises(ConfigEntryAuthFailed):
        await coord._async_update_data()
