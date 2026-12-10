"""Extra unit tests for services, target resolution, WoL, crypto, pairing, and client."""

from __future__ import annotations

import asyncio
import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import ServiceCall
from homeassistant.exceptions import ServiceValidationError

from custom_components.adb_mdns.const import (
    ATTR_APP,
    ATTR_COMMAND,
    ATTR_DELAY_SECS,
    ATTR_DEVICE,
    ATTR_KEY,
    ATTR_KEY_SEQUENCE,
    ATTR_NUM_REPEATS,
    ATTR_QUERY,
    ATTR_SUBMIT,
    ATTR_TARGET,
    ATTR_TEXT,
    DOMAIN,
    SERVICE_ADB_COMMAND,
    SERVICE_CONNECT_BLUETOOTH,
    SERVICE_DISCONNECT_BLUETOOTH,
    SERVICE_LAUNCH_APP,
    SERVICE_PAIR_BLUETOOTH,
    SERVICE_SEARCH,
    SERVICE_SEND_KEY,
    SERVICE_SEND_KEY_SEQUENCE,
    SERVICE_SEND_TEXT_INPUT,
    SERVICE_START_SCREENSAVER,
    SERVICE_STOP_APP,
    SERVICE_TRIM_CACHES,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.core.client import AndroidTvAdbClient
from custom_components.adb_mdns.core.crypto import build_client_ssl_context, generate_keypair, generate_self_signed_cert
from custom_components.adb_mdns.core.exceptions import AdbAuthError, AdbConnectionError
from custom_components.adb_mdns.core.pairing import hkdf_adb, packet
from custom_components.adb_mdns.core.protocol import AUTH, CNXN, STLS, AdbMessage
from custom_components.adb_mdns.core.wol import async_send_magic_packet
from custom_components.adb_mdns.services import async_setup_services, async_unload_services
from custom_components.adb_mdns.services_target import _resolve_service_targets


@pytest.mark.anyio
async def test_all_services_dispatch_and_target_resolution() -> None:
    """Test all 12 service handlers and target resolution (all, single, ambiguous, missing)."""
    registered: dict[str, object] = {}

    hass = MagicMock()
    hass.data = {}
    hass.services = MagicMock()
    hass.services.has_service = lambda dom, srv: f"{dom}.{srv}" in registered
    hass.services.async_register = lambda dom, srv, handler, **kw: registered.__setitem__(f"{dom}.{srv}", handler)
    hass.services.async_remove = lambda dom, srv: registered.pop(f"{dom}.{srv}", None)

    coord = MagicMock(spec=AndroidTvAdbCoordinator)
    coord.host = "192.168.50.10"
    coord.entry = SimpleNamespace(entry_id="e1", title="TV 1")
    coord.async_run_command = AsyncMock(return_value="ok")
    coord.async_send_key = AsyncMock()
    coord.async_launch_app = AsyncMock()
    coord.async_stop_app = AsyncMock()
    coord.async_send_text = AsyncMock()
    coord.async_search = AsyncMock()
    coord.async_trim_caches = AsyncMock(return_value="trimmed")
    coord.async_start_screensaver = AsyncMock()
    coord.async_pair_bluetooth = AsyncMock()
    coord.async_connect_bluetooth = AsyncMock()
    coord.async_disconnect_bluetooth = AsyncMock()

    entry = SimpleNamespace(entry_id="e1", title="TV 1", runtime_data=coord)
    hass.config_entries = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[entry])
    hass.data[DOMAIN] = {"e1": coord}

    async_setup_services(hass)
    assert len(registered) == 12

    # Test single-device implicit target across all services
    res = await registered[f"{DOMAIN}.{SERVICE_ADB_COMMAND}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_ADB_COMMAND, {ATTR_COMMAND: "echo hi"})
    )
    assert res == {"response": {"192.168.50.10": "ok"}}

    await registered[f"{DOMAIN}.{SERVICE_SEND_KEY}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_SEND_KEY, {ATTR_KEY: "HOME", ATTR_NUM_REPEATS: 1, ATTR_DELAY_SECS: 0.0})
    )
    with patch("custom_components.adb_mdns.services.asyncio.sleep", new_callable=AsyncMock):
        await registered[f"{DOMAIN}.{SERVICE_SEND_KEY_SEQUENCE}"](  # type: ignore[operator]
            ServiceCall(
                hass,
                DOMAIN,
                SERVICE_SEND_KEY_SEQUENCE,
                {ATTR_KEY_SEQUENCE: ["HOME", "BACK"], ATTR_NUM_REPEATS: 1, ATTR_DELAY_SECS: 0.0},
            )
        )
    await registered[f"{DOMAIN}.{SERVICE_LAUNCH_APP}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_LAUNCH_APP, {ATTR_APP: "netflix"})
    )
    await registered[f"{DOMAIN}.{SERVICE_STOP_APP}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_STOP_APP, {ATTR_APP: "netflix"})
    )
    await registered[f"{DOMAIN}.{SERVICE_SEND_TEXT_INPUT}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_SEND_TEXT_INPUT, {ATTR_TEXT: "hello", ATTR_SUBMIT: False})
    )
    await registered[f"{DOMAIN}.{SERVICE_SEARCH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_SEARCH, {ATTR_QUERY: "cats", ATTR_TARGET: "global"})
    )
    trim_res = await registered[f"{DOMAIN}.{SERVICE_TRIM_CACHES}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_TRIM_CACHES, {})
    )
    assert trim_res is not None
    await registered[f"{DOMAIN}.{SERVICE_START_SCREENSAVER}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_START_SCREENSAVER, {})
    )
    await registered[f"{DOMAIN}.{SERVICE_PAIR_BLUETOOTH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_PAIR_BLUETOOTH, {})
    )
    await registered[f"{DOMAIN}.{SERVICE_CONNECT_BLUETOOTH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_CONNECT_BLUETOOTH, {ATTR_DEVICE: "Buds"})
    )
    await registered[f"{DOMAIN}.{SERVICE_DISCONNECT_BLUETOOTH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_DISCONNECT_BLUETOOTH, {ATTR_DEVICE: "Buds"})
    )

    # Ambiguous target with 2 devices raises ServiceValidationError; 'all' returns both
    coord2 = MagicMock(spec=AndroidTvAdbCoordinator)
    coord2.host = "192.168.50.11"
    coord2.entry = SimpleNamespace(entry_id="e2", title="TV 2")
    entry2 = SimpleNamespace(entry_id="e2", title="TV 2", runtime_data=coord2)
    hass.config_entries.async_entries = MagicMock(return_value=[entry, entry2])

    with pytest.raises(ServiceValidationError):
        _resolve_service_targets(hass, ServiceCall(hass, DOMAIN, SERVICE_SEND_KEY, {}))
    assert len(_resolve_service_targets(hass, ServiceCall(hass, DOMAIN, SERVICE_SEND_KEY, {"target": "all"}))) == 2

    async_unload_services(hass)
    assert len(registered) == 0


@pytest.mark.anyio
async def test_core_wol_crypto_pairing_and_client_paths() -> None:
    """Test WoL, SSL context creation, pairing helpers, and client connect/shell/alive."""
    # WoL invalid & valid MAC
    await async_send_magic_packet("invalid")
    with patch("custom_components.adb_mdns.core.wol.socket.socket") as mock_sock:
        await async_send_magic_packet("AA:BB:CC:DD:EE:FF")
        mock_sock.return_value.__enter__.return_value.sendto.assert_called_once()

    # Crypto cert & SSLContext
    key, _pem = generate_keypair()
    cert = generate_self_signed_cert(key)
    assert cert is not None
    ctx = build_client_ssl_context(key)
    assert ctx is not None
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3

    # Pairing helpers
    assert len(hkdf_adb(b"secret", b"info", 16)) == 16
    with pytest.raises(ValueError):
        hkdf_adb(b"secret", b"info", 64)
    pkt = packet(0, b"abc")
    assert pkt == b"\x01\x00\x00\x00\x00\x03abc"

    # Client update_port, alive, shell, exec_raw, AUTH rejection
    client = AndroidTvAdbClient("192.168.50.10", 33617, key)
    client.update_port(33618)
    assert client.port == 33618
    assert await client.alive() is False

    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.start_tls = AsyncMock()
    mock_writer.drain = AsyncMock()
    mock_reader = AsyncMock()
    mock_reader.readexactly = AsyncMock(side_effect=asyncio.CancelledError())

    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
        patch.object(client, "_send_packet", new_callable=AsyncMock),
        patch.object(client, "_read_direct_packet", return_value=AdbMessage(AUTH, 0, 0, b"")),
        pytest.raises(AdbAuthError),
    ):
        await client.connect()

    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
        patch.object(client, "_send_packet", new_callable=AsyncMock),
        patch.object(
            client,
            "_read_direct_packet",
            side_effect=[AdbMessage(STLS, 1, 0, b""), AdbMessage(CNXN, 1, 65536, b"")],
        ),
    ):
        await client.connect()
        assert client.is_connected
        with (
            patch.object(client, "_open_service_stream", new_callable=AsyncMock),
            patch.object(client, "_read_stream", new_callable=AsyncMock, return_value=b"1\n"),
        ):
            assert await client.alive() is True
            assert await client.shell("echo 1") == "1\n"
            assert await client.exec_raw("screencap -p") == b"1\n"
        await client.disconnect()

    with (
        patch.object(asyncio, "open_connection", side_effect=OSError("refused")),
        pytest.raises(AdbConnectionError),
    ):
        await client.connect()
