"""Coverage tests for core/client.py, services_target.py, and remote.py."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from cryptography.hazmat.primitives.asymmetric import rsa
from homeassistant.exceptions import ServiceValidationError

from custom_components.adb_mdns.const import (
    ATTR_APP,
    ATTR_APP_ID,
    CONF_KEY_DELAY,
    CONF_KEY_REPEAT,
    DOMAIN,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.core.client import AndroidTvAdbClient
from custom_components.adb_mdns.core.exceptions import (
    AdbAuthError,
    AdbConnectionError,
    AdbTimeoutError,
)
from custom_components.adb_mdns.core.protocol import (
    AUTH,
    CNXN,
    OKAY,
    STLS,
    AdbMessage,
    encode_packet,
)
from custom_components.adb_mdns.core.stream import _AdbStream
from custom_components.adb_mdns.remote import AndroidTvAdbRemote
from custom_components.adb_mdns.services_target import (
    _as_id_set,
    _async_target_entry_ids_from_registries,
    _extract_coordinator,
    _get_target_coordinators,
    _resolve_service_targets,
    _validate_launch_app_data,
    parse_key_sequence,
)


def _make_client() -> AndroidTvAdbClient:
    return AndroidTvAdbClient("192.168.50.10", 33617, MagicMock(spec=rsa.RSAPrivateKey))


@pytest.mark.asyncio
async def test_client_connect_post_tls_branches_and_last_heard() -> None:
    """Test post-TLS timeout resend, AUTH rejection, and unexpected command."""
    client = _make_client()
    assert client.last_heard == 0.0

    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.start_tls = AsyncMock()
    mock_writer.wait_closed = AsyncMock()
    mock_reader = AsyncMock()
    mock_reader.readexactly = AsyncMock(side_effect=asyncio.CancelledError())

    # 1. Post-TLS timeout triggers CNXN resend and succeeds
    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
        patch.object(client, "_build_ssl_context", return_value=MagicMock()),
        patch.object(client, "_send_packet", new_callable=AsyncMock) as mock_send,
        patch.object(
            client,
            "_read_direct_packet",
            side_effect=[
                AdbMessage(STLS, 1, 0, b""),
                AdbTimeoutError("wait"),
                AdbMessage(CNXN, 1, 65536, b""),
            ],
        ),
    ):
        await client.connect()
        assert client.is_connected
        assert mock_send.await_count == 3
    await client.disconnect()

    # 2. Post-TLS AUTH raises AdbAuthError
    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
        patch.object(client, "_build_ssl_context", return_value=MagicMock()),
        patch.object(client, "_send_packet", new_callable=AsyncMock),
        patch.object(
            client,
            "_read_direct_packet",
            side_effect=[AdbMessage(STLS, 1, 0, b""), AdbMessage(AUTH, 0, 0, b"")],
        ),
        pytest.raises(AdbAuthError),
    ):
        await client.connect()

    # 3. Post-TLS non-CNXN raises AdbConnectionError
    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
        patch.object(client, "_build_ssl_context", return_value=MagicMock()),
        patch.object(client, "_send_packet", new_callable=AsyncMock),
        patch.object(
            client,
            "_read_direct_packet",
            side_effect=[AdbMessage(STLS, 1, 0, b""), AdbMessage(OKAY, 0, 0, b"")],
        ),
        pytest.raises(AdbConnectionError, match="Expected CNXN"),
    ):
        await client.connect()


@pytest.mark.asyncio
async def test_client_packets_streams_and_reader_loop_edges() -> None:
    """Test _send_packet, _read_direct_packet, _open_service_stream, _read_stream, and alive."""
    client = _make_client()

    # _send_packet when writer is None
    with pytest.raises(AdbConnectionError, match="Writer is closed"):
        await client._send_packet(CNXN, 1, 0, b"")

    # _send_packet with writer
    mock_writer = MagicMock()
    mock_writer.drain = AsyncMock()
    mock_writer.wait_closed = AsyncMock()
    mock_writer.is_closing.return_value = False
    client._writer = mock_writer
    await client._send_packet(CNXN, 1, 0, b"hi")
    mock_writer.write.assert_called_once()
    mock_writer.drain.assert_awaited_once()

    # _disconnect_locked closes active streams
    active_stream = _AdbStream(local_id=9)
    client._streams[9] = active_stream
    await client.disconnect()
    assert active_stream.done.is_set()
    assert isinstance(active_stream.error, AdbConnectionError)

    # _read_direct_packet edge cases
    with pytest.raises(AdbConnectionError, match="Reader is closed"):
        await client._read_direct_packet()

    pkt = encode_packet(CNXN, 1, 2, b"abc")
    mock_reader = AsyncMock()
    mock_reader.readexactly = AsyncMock(side_effect=[pkt[:24], pkt[24:]])
    client._reader = mock_reader
    msg = await client._read_direct_packet(timeout=1.0)
    assert msg.data == b"abc"
    assert client.last_heard > 0

    mock_reader.readexactly = AsyncMock(side_effect=TimeoutError())
    with pytest.raises(AdbTimeoutError):
        await client._read_direct_packet(timeout=1.0)

    mock_reader.readexactly = AsyncMock(side_effect=RuntimeError("boom"))
    with pytest.raises(AdbConnectionError, match="Error reading direct packet"):
        await client._read_direct_packet(timeout=1.0)

    # _open_service_stream auto-connect, happy path, and timeout cleanup
    client._connected = False
    client._writer = None
    with (
        patch.object(client, "connect", new_callable=AsyncMock) as mock_conn,
        patch.object(client, "_send_packet", new_callable=AsyncMock),
        pytest.raises(AdbTimeoutError),
    ):
        await client._open_service_stream("shell:echo 1", timeout=0.01)
    mock_conn.assert_awaited_once()
    assert client._streams == {}

    client._connected = True
    client._writer = mock_writer

    async def mark_opened(*_args):
        for s in client._streams.values():
            s.remote_id = 77
            s.opened.set()

    with patch.object(client, "_send_packet", side_effect=mark_opened):
        stream = await client._open_service_stream("shell:echo 1", timeout=1.0)
    assert stream.remote_id == 77

    # _read_stream expired deadline and stream.done on timeout
    with pytest.raises(AdbTimeoutError):
        await client._read_stream(stream, timeout=0.0)

    stream2 = _AdbStream(local_id=5)
    stream2.remote_id = 88
    client._streams[5] = stream2

    async def fail_send(*_args):
        raise OSError("broken")

    with (
        patch.object(client, "_send_packet", side_effect=fail_send),
        pytest.raises(AdbTimeoutError),
    ):
        await client._read_stream(stream2, timeout=0.01)

    # _reader_loop unknown OKAY -> CLSE (swallowing send error) + known OKAY
    unknown_okay = encode_packet(OKAY, 55, 999, b"")
    known_stream = _AdbStream(local_id=10)
    client._streams[10] = known_stream
    known_okay = encode_packet(OKAY, 77, 10, b"")
    client._connected = True
    client._reader = AsyncMock()
    client._reader.readexactly = AsyncMock(side_effect=[unknown_okay[:24], known_okay[:24], asyncio.CancelledError()])
    with patch.object(client, "_send_packet", side_effect=OSError("send fail")):
        await client._reader_loop()
    assert known_stream.remote_id == 77
    assert known_stream.opened.is_set()

    # alive() returns False on shell error
    client._connected = True
    client._writer = mock_writer
    with patch.object(client, "shell", side_effect=RuntimeError("err")):
        assert await client.alive() is False


def test_services_target_helpers_and_resolution() -> None:
    """Test _extract_coordinator, _as_id_set, registry lookup, and target selectors."""
    mock_coord = MagicMock(spec=AndroidTvAdbCoordinator)
    mock_coord.host = "192.168.50.10"
    mock_coord.device_properties = {"mac": "AA:BB:CC:DD:EE:FF"}

    assert _extract_coordinator(SimpleNamespace(runtime_data={"coordinator": mock_coord})) is mock_coord
    assert _extract_coordinator(SimpleNamespace(runtime_data=SimpleNamespace(coordinator=mock_coord))) is mock_coord
    assert _extract_coordinator(SimpleNamespace(runtime_data=SimpleNamespace(coordinator="bad"))) is None
    assert _extract_coordinator(SimpleNamespace(runtime_data=None)) is None

    assert _as_id_set(None) == set()
    assert _as_id_set("area_1") == {"area_1"}
    assert _as_id_set(["a", "b"]) == {"a", "b"}

    assert parse_key_sequence(123) == []

    with pytest.raises(vol.Invalid):
        _validate_launch_app_data({})
    assert _validate_launch_app_data({ATTR_APP_ID: "com.test"}) == {ATTR_APP_ID: "com.test"}
    assert _validate_launch_app_data({ATTR_APP: "Netflix"}) == {ATTR_APP: "Netflix"}

    # Registry resolution for area, floor, and label
    mock_ar = SimpleNamespace(areas={"a1": SimpleNamespace(id="a1", floor_id="f1")})
    mock_er = SimpleNamespace(
        entities={
            "media_player.tv": SimpleNamespace(area_id="a1", labels=[], config_entry_id="e1"),
        },
        async_get=MagicMock(return_value=SimpleNamespace(config_entry_id="e1")),
    )
    mock_dr = SimpleNamespace(
        devices={
            "dev1": SimpleNamespace(area_id=None, labels=["tv_lbl"], config_entries={"e2"}),
        },
        async_get=MagicMock(return_value=SimpleNamespace(config_entries={"e2"})),
    )

    with (
        patch("homeassistant.helpers.area_registry.async_get", return_value=mock_ar, create=True),
        patch("homeassistant.helpers.entity_registry.async_get", return_value=mock_er, create=True),
        patch("homeassistant.helpers.device_registry.async_get", return_value=mock_dr, create=True),
    ):
        hass = MagicMock()
        hass.data = {DOMAIN: {"e1": mock_coord}}
        hass.config_entries.async_loaded_entries.return_value = []
        hass.config_entries.async_entries.return_value = []

        ids = _async_target_entry_ids_from_registries(hass, {"floor_id": "f1", "label_id": "tv_lbl"})
        assert ids == {"e1", "e2"}

        # hass.data fallback with entry_id & mac_address
        call_mac = SimpleNamespace(data={"entry_id": "e1", "mac": "aa:bb:cc:dd:ee:ff"})
        assert _get_target_coordinators(hass, call_mac) == [mock_coord]  # type: ignore[arg-type]

        call_mac_miss = SimpleNamespace(data={"mac": "00:00:00:00:00:00"})
        assert _get_target_coordinators(hass, call_mac_miss) == []  # type: ignore[arg-type]

        # entity_id string & device_id string
        call_ent = SimpleNamespace(data={"entity_id": "media_player.tv"})
        assert _get_target_coordinators(hass, call_ent) == [mock_coord]  # type: ignore[arg-type]

        # registry_ids_given with unresolved device_id
        mock_dr.async_get = MagicMock(return_value=None)
        call_missing_dev = SimpleNamespace(data={"device_id": "missing_dev"})
        with pytest.raises(ServiceValidationError):
            _resolve_service_targets(hass, call_missing_dev)  # type: ignore[arg-type]

        # Empty hass.data returns []
        hass.data = {}
        assert _get_target_coordinators(hass, SimpleNamespace(data={})) == []  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_remote_edge_cases() -> None:
    """Test AndroidTvAdbRemote.is_on, raw ADB commands, and unknown single-token validation."""
    coord = MagicMock(spec=AndroidTvAdbCoordinator)
    coord.data = None
    coord.async_send_key = AsyncMock()
    coord.async_run_command = AsyncMock(return_value="")
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {}
    entry.options = {CONF_KEY_REPEAT: "bad", CONF_KEY_DELAY: "bad"}

    remote = AndroidTvAdbRemote(coord, entry)
    assert remote.is_on is False

    with patch("custom_components.adb_mdns.remote.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(ServiceValidationError):
            await remote.async_send_command(["UNKNOWN_XYZ"], num_repeats="bad", delay_secs="bad")
        await remote.async_send_command(["HOME", "input keyevent 3"], num_repeats=1, delay_secs=0)
    coord.async_send_key.assert_awaited_once()
    coord.async_run_command.assert_awaited_once_with("input keyevent 3")
