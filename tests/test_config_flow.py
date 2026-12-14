"""Comprehensive tests for config_flow.py, options_flow.py, and flow_helpers.py."""

from __future__ import annotations

import ipaddress
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT

from custom_components.adb_mdns.config_flow import AndroidTvAdbConfigFlow
from custom_components.adb_mdns.const import (
    CONF_ENABLE_CEC_NAMES,
    CONF_ENABLE_WOL,
    CONF_EXCLUDE_UNNAMED_APPS,
    CONF_INCLUDE_APPS_IN_SOURCES,
    CONF_INCLUDE_LAUNCHER_IN_SOURCES,
    CONF_KEY_DELAY,
    CONF_KEY_REPEAT,
    CONF_PAIRING_PORT,
    CONF_PIN,
    CONF_PRIVATE_KEY,
    CONF_SERIALNO,
    CONF_TURN_OFF_COMMAND,
    CONF_TURN_ON_COMMAND,
    CONF_VOLUME_STEP_FALLBACK,
)
from custom_components.adb_mdns.flow_helpers import (
    async_discover_mdns_ports,
    parse_serial_from_mdns_name,
)
from custom_components.adb_mdns.options_flow import AndroidTvAdbOptionsFlowHandler


@pytest.mark.anyio
async def test_config_flow_pair_step_branches() -> None:
    """Test pair step form, missing port, pairing failure, success, ValueError, and Exception."""
    flow = AndroidTvAdbConfigFlow()
    flow.hass = MagicMock()
    flow.context = {}
    flow.host = "192.168.50.10"

    # Initial form without ports
    with patch.object(flow, "_async_discover_mdns_ports", new_callable=AsyncMock):
        res = await flow.async_step_pair()
        assert res["type"] == "form"
        assert res["step_id"] == "pair"

        # Missing pairing port
        res = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 0, CONF_PORT: 0})
        assert res["errors"] == {"base": "missing_pairing_port"}

        # Pairing rejected by device
        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "PEM")),
            patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=False),
        ):
            res = await flow.async_step_pair({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 33000})
            assert res["errors"] == {"base": "pairing_failed"}

        # ValueError during pairing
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

        # Unexpected connection exception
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

        # Successful pairing with serialno and deferred connect_port discovery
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
        assert res["type"] == "form"
        assert res["step_id"] == "reauth_confirm"

        # Invalid PIN & missing pairing port
        res = await flow.async_step_reauth_confirm({CONF_PIN: "123456", CONF_PAIRING_PORT: 0, CONF_PORT: 0})
        assert res["errors"] == {"base": "missing_pairing_port"}

        res = await flow.async_step_reauth_confirm({CONF_PIN: "12", CONF_PAIRING_PORT: 37000, CONF_PORT: 0})
        assert res["errors"] == {"base": "invalid_pin"}

        # Pairing failed
        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "NEW_PEM")),
            patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=False),
        ):
            res = await flow.async_step_reauth_confirm({CONF_PIN: "123456", CONF_PAIRING_PORT: 37000, CONF_PORT: 33000})
            assert res["errors"] == {"base": "pairing_failed"}

        # Exception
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

        # Success
        flow.connect_port = 44000
        with (
            patch("custom_components.adb_mdns.config_flow.generate_keypair", return_value=(MagicMock(), "NEW_PEM")),
            patch("custom_components.adb_mdns.config_flow.pair_device", new_callable=AsyncMock, return_value=True),
        ):
            res = await flow.async_step_reauth_confirm({CONF_PIN: "654321", CONF_PAIRING_PORT: 37000, CONF_PORT: 0})
            assert res["type"] == "abort"
            assert res["reason"] == "reauth_successful"
            hass.config_entries.async_update_entry.assert_called()
            hass.config_entries.async_reload.assert_awaited_once_with("reauth_entry_1")

    # Reconfigure unknown entry
    hass.config_entries.async_get_entry.return_value = None
    res = await flow.async_step_reconfigure()
    assert res["type"] == "abort"
    assert res["reason"] == "unknown_entry"

    # Reconfigure form and submit
    hass.config_entries.async_get_entry.return_value = entry
    res = await flow.async_step_reconfigure()
    assert res["type"] == "form"
    assert res["step_id"] == "reconfigure"

    res = await flow.async_step_reconfigure({CONF_HOST: "192.168.50.99", CONF_PORT: 45555})
    assert res["type"] == "abort"
    assert res["reason"] == "reconfigure_successful"


@pytest.mark.anyio
async def test_config_flow_zeroconf_edge_cases() -> None:
    """Test zeroconf discovery missing host and unchanged existing entry aborts."""
    try:
        from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
    except ImportError:
        from homeassistant.components.zeroconf import ZeroconfServiceInfo

    flow = AndroidTvAdbConfigFlow()
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entry_for_domain_unique_id.return_value = None
    flow.context = {}

    # Empty host
    bad_info = ZeroconfServiceInfo(
        ip_address="",  # type: ignore[arg-type]
        ip_addresses=[],
        port=40000,
        hostname="",
        type="_adb-tls-connect._tcp.local.",
        name="adb-123._adb-tls-connect._tcp.local.",
        properties={},
    )
    res = await flow.async_step_zeroconf(bad_info)
    assert res["type"] == "abort"
    assert res["reason"] == "cannot_connect"

    # Existing entry with matching IP and port
    ip = ipaddress.IPv4Address("192.168.50.10")
    existing_entry = MagicMock()
    existing_entry.unique_id = "SER999"
    existing_entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 40000, CONF_SERIALNO: "SER999"}
    good_info = ZeroconfServiceInfo(
        ip_address=ip,
        ip_addresses=[ip],
        port=40000,
        hostname="tv.local.",
        type="_adb-tls-connect._tcp.local.",
        name="adb-SER999-abc._adb-tls-connect._tcp.local.",
        properties={},
    )
    with patch.object(flow, "_async_current_entries", return_value=[existing_entry]):
        res = await flow.async_step_zeroconf(good_info)
        assert res["type"] == "abort"
        assert res["reason"] == "already_configured"


@pytest.mark.anyio
async def test_options_flow_all_steps() -> None:
    """Test all OptionsFlow steps: init menu, sources, polling, controls."""
    entry = MagicMock()
    entry.options = {}
    handler = AndroidTvAdbConfigFlow.async_get_options_flow(entry)
    assert isinstance(handler, AndroidTvAdbOptionsFlowHandler)

    init_res = await handler.async_step_init()
    assert init_res["type"] == "menu"

    # Sources form & submit
    assert (await handler.async_step_sources())["step_id"] == "sources"
    res = await handler.async_step_sources(
        {
            CONF_INCLUDE_APPS_IN_SOURCES: False,
            CONF_EXCLUDE_UNNAMED_APPS: True,
            CONF_INCLUDE_LAUNCHER_IN_SOURCES: True,
            CONF_ENABLE_CEC_NAMES: False,
        }
    )
    assert res["type"] == "create_entry"
    assert res["data"][CONF_INCLUDE_APPS_IN_SOURCES] is False

    # Polling form
    assert (await handler.async_step_polling())["step_id"] == "polling"

    # Controls form & submit
    assert (await handler.async_step_controls())["step_id"] == "controls"
    res = await handler.async_step_controls(
        {
            CONF_ENABLE_WOL: False,
            CONF_VOLUME_STEP_FALLBACK: False,
            CONF_KEY_DELAY: 0.5,
            CONF_KEY_REPEAT: 2,
            CONF_TURN_ON_COMMAND: "input keyevent 224",
            CONF_TURN_OFF_COMMAND: "input keyevent 223",
        }
    )
    assert res["type"] == "create_entry"
    assert res["data"][CONF_KEY_REPEAT] == 2

    # Clearing turn_on_command / turn_off_command removes them cleanly
    entry.options = {CONF_TURN_ON_COMMAND: "old_on", CONF_TURN_OFF_COMMAND: "old_off"}
    res_clear = await handler.async_step_controls(
        {
            CONF_ENABLE_WOL: True,
            CONF_VOLUME_STEP_FALLBACK: True,
            CONF_KEY_DELAY: 0.2,
            CONF_KEY_REPEAT: 1,
            CONF_TURN_ON_COMMAND: "",
            CONF_TURN_OFF_COMMAND: "   ",
        }
    )
    assert CONF_TURN_ON_COMMAND not in res_clear["data"]
    assert CONF_TURN_OFF_COMMAND not in res_clear["data"]

    # Apps step: add, edit, delete
    entry.options = {}
    assert (await handler.async_step_apps())["step_id"] == "apps"
    assert (await handler.async_step_apps({"app_selection": "__new__"}))["step_id"] == "apps"
    res_app = await handler.async_step_apps({"app_id": "com.example.tv", "app_name": "Example TV"})
    assert res_app["type"] == "create_entry"
    assert res_app["data"]["apps"] == {"com.example.tv": "Example TV"}

    entry.options = {"apps": {"com.example.tv": "Example TV"}}
    assert (await handler.async_step_apps({"app_selection": "com.example.tv"}))["step_id"] == "apps"
    res_app_del = await handler.async_step_apps({"app_delete": True})
    assert "apps" not in res_app_del["data"]

    # Rules step: invalid error, add, edit, delete
    entry.options = {}
    assert (await handler.async_step_rules())["step_id"] == "rules"
    assert (await handler.async_step_rules({"rule_selection": "__new__"}))["step_id"] == "rules"
    res_bad = await handler.async_step_rules({"rule_id": "com.plexapp.android", "rule_values": ["not_a_state"]})
    assert res_bad["type"] == "form"
    assert res_bad["errors"] == {"base": "invalid_det_rules"}

    res_rule = await handler.async_step_rules(
        {
            "rule_id": "com.plexapp.android",
            "rule_values": '[{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "idle"]',
        }
    )
    assert res_rule["type"] == "create_entry"
    assert res_rule["data"]["state_detection_rules"]["com.plexapp.android"][0] == {
        "paused": {"media_session_state": 3, "wake_lock_size": 1}
    }

    entry.options = {"state_detection_rules": res_rule["data"]["state_detection_rules"]}
    assert (await handler.async_step_rules({"rule_selection": "com.plexapp.android"}))["step_id"] == "rules"
    res_rule_del = await handler.async_step_rules({"rule_delete": True})
    assert "state_detection_rules" not in res_rule_del["data"]


@pytest.mark.anyio
async def test_flow_helpers_discover_ports() -> None:
    """Test async_discover_mdns_ports empty host, missing zeroconf, and discovery callback."""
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
        def __init__(self, _zc, _types, handlers):
            for h in handlers:
                h(service_type="_adb-tls-pairing._tcp.local.", name="adb-1._adb-tls-pairing._tcp.local.")
                h(service_type="_adb-tls-connect._tcp.local.", name="adb-1._adb-tls-connect._tcp.local.")

        async def async_cancel(self):
            pass

    import asyncio

    loop = asyncio.get_running_loop()
    hass.loop = loop
    hass.async_create_task = lambda coro: asyncio.create_task(coro)

    with (
        patch(
            "custom_components.adb_mdns.flow_helpers.zeroconf.async_get_async_zeroconf",
            return_value=aiozc,
            create=True,
        ),
        patch("custom_components.adb_mdns.flow_helpers.AsyncServiceBrowser", _FakeBrowser),
    ):
        p_port, c_port = await async_discover_mdns_ports(hass, "192.168.50.10", timeout=1.0)
        assert p_port == 37111
        assert c_port == 42222
        assert parse_serial_from_mdns_name("adb-123456-g7eYia._adb-tls-connect._tcp.local.") == "123456"
