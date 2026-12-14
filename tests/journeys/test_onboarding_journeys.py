"""End-to-end onboarding user journey tests using FakeAndroidTv."""

from __future__ import annotations

import ipaddress
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState

from custom_components.adb_mdns import async_setup_entry, async_unload_entry
from custom_components.adb_mdns.config_flow import AndroidTvAdbConfigFlow
from custom_components.adb_mdns.const import CONF_HOST, CONF_PAIRING_PORT, CONF_PIN, CONF_PORT, CONF_SERIALNO
from custom_components.adb_mdns.core import generate_keypair
from tests.conftest import build_mock_entry, build_mock_hass
from tests.journeys.fake_tv import FakeAdbClient, FakeAndroidTv
from tests.journeys.fake_tv_harness import bind_tv_entities


@pytest.mark.anyio
async def test_zeroconf_pair_and_first_setup_journey() -> None:
    """User discovers Chromecast via mDNS, pairs with 6-digit PIN, and entities populate."""
    tv = FakeAndroidTv()
    try:
        from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
    except ImportError:
        from homeassistant.components.zeroconf import ZeroconfServiceInfo

    flow = AndroidTvAdbConfigFlow()
    flow.hass = build_mock_hass()
    flow.context = {}

    ip = ipaddress.IPv4Address(tv.host)
    discovery = ZeroconfServiceInfo(
        ip_address=ip,
        ip_addresses=[ip],
        port=37111,
        hostname="Android.local.",
        type="_adb-tls-pairing._tcp.local.",
        name=f"adb-{tv.serialno}-abc123._adb-tls-pairing._tcp.local.",
        properties={},
    )
    with (
        patch.object(flow, "_async_current_entries", return_value=[]),
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(flow, "_async_discover_mdns_ports", new_callable=AsyncMock),
    ):
        step_pair = await flow.async_step_zeroconf(discovery)
        assert step_pair["step_id"] == "pair"

    key, pem = generate_keypair()
    flow.connect_port = tv.port
    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(key, pem)),
        patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=True),
    ):
        created = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 37111, CONF_PORT: tv.port})
        assert created["type"] == "create_entry"

    # Now run real async_setup_entry wired to FakeAdbClient
    hass = build_mock_hass()
    entry = build_mock_entry(
        entry_id="onboard_1",
        host=created["data"][CONF_HOST],
        port=created["data"][CONF_PORT],
        serial=created["data"][CONF_SERIALNO],
    )
    entry.state = ConfigEntryState.SETUP_IN_PROGRESS
    fake_client = FakeAdbClient(tv)
    with (
        patch("custom_components.adb_mdns.load_private_key", return_value=key),
        patch("custom_components.adb_mdns.AndroidTvAdbClient", return_value=fake_client),
        patch(
            "custom_components.adb_mdns.coordinator.lifecycle.zeroconf.async_get_async_zeroconf",
            return_value=None,
            create=True,
        ),
    ):
        assert await async_setup_entry(hass, entry) is True
        coord = entry.runtime_data
        if coord._initial_load_task:
            await coord._initial_load_task
        coord.data = await coord._async_update_data()

        entities = bind_tv_entities(entry, coord)
        assert entities.adb_connected.is_on is True
        assert entities.in_use.is_on is True
        assert entities.bluetooth_devices.native_value == 2
        assert entities.temperature.native_value == 44.5
        assert entities.ui_animations.is_on is True

        assert await async_unload_entry(hass, entry) is True
