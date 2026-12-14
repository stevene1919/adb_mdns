"""Unit tests for AndroidTvAdbConfigFlow (user, pair, zeroconf, reauth, reconfigure)."""

from __future__ import annotations

import ipaddress
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT

from custom_components.adb_mdns.config_flow import AndroidTvAdbConfigFlow
from custom_components.adb_mdns.const import CONF_PAIRING_PORT, CONF_PIN, CONF_PRIVATE_KEY, CONF_SERIALNO


@pytest.mark.anyio
async def test_config_flow_user_step_branches() -> None:
    """Test user step initial form, empty host, IP:PORT parsing, and transition to pair."""
    flow = AndroidTvAdbConfigFlow()
    flow.hass = MagicMock()

    res_init = await flow.async_step_user()
    assert res_init["type"] == "form" and res_init["step_id"] == "user"

    res_empty = await flow.async_step_user({"host": "  "})
    assert res_empty["errors"] == {"host": "invalid_host"}

    with (
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock),
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(flow, "_async_discover_mdns_ports", new_callable=AsyncMock) as mock_discover,
    ):
        res_ip = await flow.async_step_user({"host": "192.168.50.10"})
        assert res_ip["step_id"] == "pair" and flow.host == "192.168.50.10"
        mock_discover.assert_called_once()

        res_port = await flow.async_step_user({"host": "192.168.50.10:42181"})
        assert res_port["step_id"] == "pair" and flow.pairing_port == 42181


@pytest.mark.anyio
async def test_config_flow_pair_step_branches() -> None:
    """Test pair step form, PIN/port validation, errors, and entry creation."""
    flow = AndroidTvAdbConfigFlow()
    flow.hass = MagicMock()
    flow.context = {}
    flow.host = "192.168.50.10"
    flow.pairing_port = 42181
    flow.connect_port = 33617

    res_pin = await flow.async_step_pair({"pin": "123", "pairing_port": 42181, "port": 33617})
    assert res_pin["errors"] == {"base": "invalid_pin"}

    with patch.object(flow, "_async_discover_mdns_ports", new_callable=AsyncMock):
        flow.pairing_port = 0
        flow.connect_port = 0
        res = await flow.async_step_pair()
        assert res["type"] == "form" and res["step_id"] == "pair"

        res = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 0, CONF_PORT: 0})
        assert res["errors"] == {"base": "missing_pairing_port"}

        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "PEM")),
            patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=False),
        ):
            res = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 33000})
            assert res["errors"] == {"base": "pairing_failed"}

        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "PEM")),
            patch(
                "custom_components.adb_mdns.config_flow.pair_device",
                new_callable=AsyncMock,
                side_effect=ValueError("bad pin"),
            ),
        ):
            res = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 33000})
            assert res["errors"] == {"base": "invalid_pin"}

        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "PEM")),
            patch(
                "custom_components.adb_mdns.config_flow.pair_device",
                new_callable=AsyncMock,
                side_effect=OSError("unreachable"),
            ),
        ):
            res = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 33000})
            assert res["errors"] == {"base": "cannot_connect"}

        flow.serialno = "SER123"
        flow.connect_port = 41111
        with (
            patch.object(flow, "async_set_unique_id", new_callable=AsyncMock) as mock_uid,
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "PEM_KEY")),
            patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=True),
        ):
            res = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 0})
            assert res["type"] == "create_entry"
            assert res["data"][CONF_PRIVATE_KEY] == "PEM_KEY"
            assert res["data"][CONF_SERIALNO] == "SER123"
            assert res["data"][CONF_PORT] == 41111
            mock_uid.assert_awaited_once_with("SER123", raise_on_progress=False)


@pytest.mark.anyio
async def test_config_flow_reauth_and_reconfigure() -> None:
    """Test reauth and reconfigure flows end-to-end."""
    flow = AndroidTvAdbConfigFlow()
    hass = MagicMock()
    entry = MagicMock()
    entry.entry_id = "reauth_entry_1"
    entry.data = {CONF_HOST: "192.168.50.20", CONF_PORT: 33000, CONF_PRIVATE_KEY: "OLD_PEM"}
    hass.config_entries.async_get_entry.return_value = entry
    hass.config_entries.async_reload = AsyncMock()
    flow.hass = hass
    flow.context = {"entry_id": "reauth_entry_1"}

    with patch.object(flow, "_async_discover_mdns_ports", new_callable=AsyncMock):
        res = await flow.async_step_reauth({CONF_HOST: "192.168.50.20"})
        assert res["step_id"] == "reauth_confirm"

        assert (await flow.async_step_reauth_confirm({CONF_PIN: "123456", CONF_PAIRING_PORT: 0, CONF_PORT: 0}))[
            "errors"
        ] == {"base": "missing_pairing_port"}
        assert (await flow.async_step_reauth_confirm({CONF_PIN: "12", CONF_PAIRING_PORT: 37000, CONF_PORT: 0}))[
            "errors"
        ] == {"base": "invalid_pin"}

        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "NEW_PEM")),
            patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=False),
        ):
            res = await flow.async_step_reauth_confirm({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 33000})
            assert res["errors"] == {"base": "pairing_failed"}

        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "NEW_PEM")),
            patch(
                "custom_components.adb_mdns.config_flow.pair_device",
                new_callable=AsyncMock,
                side_effect=RuntimeError("boom"),
            ),
        ):
            res = await flow.async_step_reauth_confirm({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 33000})
            assert res["errors"] == {"base": "cannot_connect"}

        flow.connect_port = 44000
        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "NEW_PEM")),
            patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=True),
        ):
            res = await flow.async_step_reauth_confirm({CONF_PIN: "654321", CONF_PAIRING_PORT: 37000, CONF_PORT: 0})
            assert res["type"] == "abort" and res["reason"] == "reauth_successful"
            hass.config_entries.async_reload.assert_awaited_once_with("reauth_entry_1")

    hass.config_entries.async_get_entry.return_value = None
    assert (await flow.async_step_reconfigure())["reason"] == "unknown_entry"

    hass.config_entries.async_get_entry.return_value = entry
    assert (await flow.async_step_reconfigure())["step_id"] == "reconfigure"
    res = await flow.async_step_reconfigure({CONF_HOST: "192.168.50.99", CONF_PORT: 45555})
    assert res["reason"] == "reconfigure_successful"


@pytest.mark.anyio
async def test_config_flow_zeroconf_new_dhcp_and_edge_cases() -> None:
    """Test zeroconf discovery for new devices, DHCP IP updates, and edge cases."""
    try:
        from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
    except ImportError:
        from homeassistant.components.zeroconf import ZeroconfServiceInfo

    flow = AndroidTvAdbConfigFlow()
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = None
    flow.context = {}

    # 1. New device discovery
    ip = ipaddress.IPv4Address("192.168.50.15")
    new_info = ZeroconfServiceInfo(
        ip_address=ip,
        ip_addresses=[ip],
        port=41235,
        hostname="Android.local.",
        type="_adb-tls-pairing._tcp.local.",
        name="adb-18031HFDD3DFD9-aBcDeF._adb-tls-pairing._tcp.local.",
        properties={},
    )
    with (
        patch.object(flow, "_async_current_entries", return_value=[]),
        patch.object(flow, "async_set_unique_id", new_callable=AsyncMock) as mock_uid,
        patch.object(flow, "_abort_if_unique_id_configured"),
        patch.object(flow, "_async_discover_mdns_ports", new_callable=AsyncMock),
    ):
        res = await flow.async_step_zeroconf(new_info)
        assert res["step_id"] == "pair" and flow.serialno == "18031HFDD3DFD9"
        mock_uid.assert_called_with("18031HFDD3DFD9")

    # 2. Existing device DHCP update
    entry = MagicMock()
    entry.entry_id = "test_entry_456"
    entry.title = "Android TV"
    entry.unique_id = "18031HFDD3DFD9"
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617, "serialno": "18031HFDD3DFD9"}
    ip2 = ipaddress.IPv4Address("192.168.50.99")
    dhcp_info = ZeroconfServiceInfo(
        ip_address=ip2,
        ip_addresses=[ip2],
        port=39999,
        hostname="Android.local.",
        type="_adb-tls-connect._tcp.local.",
        name="adb-18031HFDD3DFD9-xYz123._adb-tls-connect._tcp.local.",
        properties={},
    )
    with patch.object(flow, "_async_current_entries", return_value=[entry]):
        res = await flow.async_step_zeroconf(dhcp_info)
        assert res["reason"] == "already_configured"
        assert flow.hass.config_entries.async_update_entry.call_args[1]["data"][CONF_HOST] == "192.168.50.99"

    # 3. Empty host & unchanged existing entry
    bad_info = ZeroconfServiceInfo(
        ip_address="",  # type: ignore[arg-type]
        ip_addresses=[],
        port=40000,
        hostname="",
        type="_adb-tls-connect._tcp.local.",
        name="adb-123._adb-tls-connect._tcp.local.",
        properties={},
    )
    assert (await flow.async_step_zeroconf(bad_info))["reason"] == "cannot_connect"

    existing = MagicMock()
    existing.unique_id = "SER999"
    existing.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 40000, CONF_SERIALNO: "SER999"}
    ip3 = ipaddress.IPv4Address("192.168.50.10")
    unchanged_info = ZeroconfServiceInfo(
        ip_address=ip3,
        ip_addresses=[ip3],
        port=40000,
        hostname="tv.local.",
        type="_adb-tls-connect._tcp.local.",
        name="adb-SER999-abc._adb-tls-connect._tcp.local.",
        properties={},
    )
    with patch.object(flow, "_async_current_entries", return_value=[existing]):
        assert (await flow.async_step_zeroconf(unchanged_info))["reason"] == "already_configured"
