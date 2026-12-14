"""Unit tests for ADB pairing helpers and TLS 1.3 + SPAKE2 pairing flow."""

from __future__ import annotations

import struct
from unittest.mock import MagicMock, patch

import OpenSSL
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from custom_components.adb_mdns.core.crypto import generate_keypair
from custom_components.adb_mdns.core.pairing import (
    CLIENT_NAME,
    HKDF_INFO,
    MAX_PAYLOAD,
    MSG_PEER_INFO,
    MSG_SPAKE,
    PEER_INFO_SIZE,
    SERVER_NAME,
    _sync_pair,
    hkdf_adb,
    packet,
    pair_device,
    ssl_handshake,
    ssl_read_exact,
    ssl_read_packet,
    ssl_sendall,
)
from custom_components.adb_mdns.core.spake2 import Spake2


def test_ssl_handshake_retries_and_timeout() -> None:
    """Test ssl_handshake handles WantRead/WantWrite retries and timeout."""
    conn = MagicMock()
    conn.do_handshake.side_effect = [
        OpenSSL.SSL.WantReadError(),
        OpenSSL.SSL.WantWriteError(),
        None,
    ]
    with patch("custom_components.adb_mdns.core.pairing.select.select") as mock_select:
        ssl_handshake(conn, timeout=2.0)
    assert conn.do_handshake.call_count == 3
    assert mock_select.call_count == 2

    conn_timeout = MagicMock()
    with (
        patch("custom_components.adb_mdns.core.pairing.time.time", side_effect=[100.0, 105.0]),
        pytest.raises(TimeoutError, match="TLS handshake timed out"),
    ):
        ssl_handshake(conn_timeout, timeout=1.0)


def test_ssl_sendall_retries_and_timeout() -> None:
    """Test ssl_sendall handles partial sends, WantRead/WantWrite, and timeout."""
    conn = MagicMock()
    conn.send.side_effect = [
        OpenSSL.SSL.WantReadError(),
        2,
        OpenSSL.SSL.WantWriteError(),
        3,
    ]
    with patch("custom_components.adb_mdns.core.pairing.select.select") as mock_select:
        ssl_sendall(conn, b"hello", timeout=2.0)
    assert conn.send.call_count == 4
    assert mock_select.call_count == 2

    conn_timeout = MagicMock()
    with (
        patch("custom_components.adb_mdns.core.pairing.time.time", side_effect=[100.0, 105.0]),
        pytest.raises(TimeoutError, match="TLS send timed out"),
    ):
        ssl_sendall(conn_timeout, b"hello", timeout=1.0)


def test_ssl_read_exact_retries_eof_and_timeout() -> None:
    """Test ssl_read_exact handles chunked reads, retries, EOF, and timeout."""
    conn = MagicMock()
    conn.recv.side_effect = [
        OpenSSL.SSL.WantReadError(),
        b"ab",
        OpenSSL.SSL.WantWriteError(),
        b"cde",
    ]
    with patch("custom_components.adb_mdns.core.pairing.select.select") as mock_select:
        assert ssl_read_exact(conn, 5, timeout=2.0) == b"abcde"
    assert mock_select.call_count == 2

    conn_eof = MagicMock()
    conn_eof.recv.return_value = b""
    with pytest.raises(ConnectionResetError, match="Connection closed"):
        ssl_read_exact(conn_eof, 4, timeout=2.0)

    conn_timeout = MagicMock()
    with (
        patch("custom_components.adb_mdns.core.pairing.time.time", side_effect=[100.0, 105.0]),
        pytest.raises(TimeoutError, match="TLS read timed out"),
    ):
        ssl_read_exact(conn_timeout, 4, timeout=1.0)


def test_ssl_read_packet_validation_and_hkdf() -> None:
    """Test ssl_read_packet validation and hkdf_adb / packet helpers."""
    assert len(hkdf_adb(b"secret", b"info", 16)) == 16
    with pytest.raises(ValueError):
        hkdf_adb(b"secret", b"info", 64)
    assert packet(0, b"abc") == b"\x01\x00\x00\x00\x00\x03abc"

    conn = MagicMock()
    conn.recv.side_effect = [struct.pack(">BBI", 1, MSG_SPAKE, 3), b"xyz"]
    assert ssl_read_packet(conn, MSG_SPAKE, timeout=2.0) == b"xyz"

    conn_bad_ver = MagicMock()
    conn_bad_ver.recv.return_value = struct.pack(">BBI", 2, MSG_SPAKE, 3)
    with pytest.raises(ValueError, match="Unexpected packet version"):
        ssl_read_packet(conn_bad_ver, MSG_SPAKE, timeout=2.0)

    conn_bad_type = MagicMock()
    conn_bad_type.recv.return_value = struct.pack(">BBI", 1, MSG_PEER_INFO, 3)
    with pytest.raises(ValueError, match="Expected packet type"):
        ssl_read_packet(conn_bad_type, MSG_SPAKE, timeout=2.0)

    conn_too_big = MagicMock()
    conn_too_big.recv.return_value = struct.pack(">BBI", 1, MSG_SPAKE, MAX_PAYLOAD + 1)
    with pytest.raises(ValueError, match="exceeds limit"):
        ssl_read_packet(conn_too_big, MSG_SPAKE, timeout=2.0)


def test_sync_pair_invalid_pin_and_happy_path() -> None:
    """Test _sync_pair rejects invalid PINs and completes full SPAKE2 + AES-GCM exchange."""
    key, _ = generate_keypair()

    with pytest.raises(ValueError, match="Pairing code must be 6 digits"):
        _sync_pair("192.168.50.10", 37111, "123", key)

    ekm = b"\xab" * 64
    pin = "123456"
    server_spake = Spake2(alice=False, my_name=SERVER_NAME, their_name=CLIENT_NAME)
    server_spake_msg = server_spake.generate(pin.encode("utf-8") + ekm)

    sent_frames: list[bytes] = []
    recv_queue = bytearray()

    def fake_send(data: bytes) -> int:
        sent_frames.append(data)
        version, msg_type, length = struct.unpack(">BBI", data[:6])
        assert version == 1
        payload = data[6 : 6 + length]
        if msg_type == MSG_SPAKE:
            shared = server_spake.process(payload)
            aes_key = hkdf_adb(shared, HKDF_INFO, 16)
            aesgcm = AESGCM(aes_key)
            nonce0 = struct.pack("<Q", 0) + b"\x00\x00\x00\x00"
            server_peer = aesgcm.encrypt(nonce0, b"\x00" * PEER_INFO_SIZE, None)
            recv_queue.extend(packet(MSG_SPAKE, server_spake_msg))
            recv_queue.extend(packet(MSG_PEER_INFO, server_peer))
        return len(data)

    def fake_recv(n: int) -> bytes:
        chunk = bytes(recv_queue[:n])
        del recv_queue[:n]
        return chunk

    mock_sock = MagicMock()
    mock_conn = MagicMock()
    mock_conn.export_keying_material.return_value = ekm
    mock_conn.send.side_effect = fake_send
    mock_conn.recv.side_effect = fake_recv

    with (
        patch("custom_components.adb_mdns.core.pairing.socket.socket", return_value=mock_sock),
        patch("custom_components.adb_mdns.core.pairing.OpenSSL.SSL.Context") as mock_ctx_cls,
        patch("custom_components.adb_mdns.core.pairing.OpenSSL.SSL.Connection", return_value=mock_conn),
    ):
        ok = _sync_pair("192.168.50.10", 37111, "123-456", key, timeout=2.0)

    assert ok is True
    mock_ctx_cls.return_value.set_min_proto_version.assert_called_once_with(OpenSSL.SSL.TLS1_3_VERSION)
    assert len(sent_frames) == 2
    mock_conn.close.assert_called_once()
    mock_sock.close.assert_called_once()


def test_sync_pair_ekm_failure_and_bad_pin_decrypt() -> None:
    """Test _sync_pair error handling on missing EKM and invalid server peer decryption."""
    key, _ = generate_keypair()

    mock_sock = MagicMock()
    mock_conn_ekm = MagicMock()
    mock_conn_ekm.export_keying_material.return_value = b""

    with (
        patch("custom_components.adb_mdns.core.pairing.socket.socket", return_value=mock_sock),
        patch("custom_components.adb_mdns.core.pairing.OpenSSL.SSL.Connection", return_value=mock_conn_ekm),
        pytest.raises(RuntimeError, match="export keying material"),
    ):
        _sync_pair("192.168.50.10", 37111, "123456", key, timeout=2.0)
    mock_conn_ekm.close.assert_called_once()
    mock_sock.close.assert_called_once()

    ekm = b"\xcd" * 64
    server_spake = Spake2(alice=False, my_name=SERVER_NAME, their_name=CLIENT_NAME)
    server_spake_msg = server_spake.generate(b"999999" + ekm)
    recv_queue = bytearray(packet(MSG_SPAKE, server_spake_msg) + packet(MSG_PEER_INFO, b"\x00" * 32))

    def fake_recv(n: int) -> bytes:
        chunk = bytes(recv_queue[:n])
        del recv_queue[:n]
        return chunk

    mock_conn_bad = MagicMock()
    mock_conn_bad.export_keying_material.return_value = ekm
    mock_conn_bad.send.side_effect = lambda d: len(d)
    mock_conn_bad.recv.side_effect = fake_recv

    with (
        patch("custom_components.adb_mdns.core.pairing.socket.socket", return_value=MagicMock()),
        patch("custom_components.adb_mdns.core.pairing.OpenSSL.SSL.Connection", return_value=mock_conn_bad),
        pytest.raises(ValueError, match="invalid pairing code"),
    ):
        _sync_pair("192.168.50.10", 37111, "123456", key, timeout=2.0)


@pytest.mark.anyio
async def test_pair_device_async_wrapper() -> None:
    """Test pair_device delegates to _sync_pair in the executor."""
    key, _ = generate_keypair()
    with patch("custom_components.adb_mdns.core.pairing._sync_pair", return_value=True) as mock_sync:
        res = await pair_device("192.168.50.10", 37111, "123456", key, timeout=5.0)
    assert res is True
    mock_sync.assert_called_once_with("192.168.50.10", 37111, "123456", key, 5.0)
