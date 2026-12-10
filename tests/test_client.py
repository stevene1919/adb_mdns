"""Unit tests for AndroidTvAdbClient stream multiplexing, concurrency and timeouts."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from custom_components.adb_mdns.core.client import AndroidTvAdbClient
from custom_components.adb_mdns.core.exceptions import AdbConnectionError, AdbTimeoutError
from custom_components.adb_mdns.core.protocol import CLSE, CNXN, OKAY, STLS, WRTE, AdbMessage, encode_packet
from custom_components.adb_mdns.core.stream import _AdbStream


@pytest.fixture
def mock_rsa_key():
    """Return a mock RSA private key."""
    return MagicMock(spec=rsa.RSAPrivateKey)


@pytest.fixture
def adb_client(mock_rsa_key):
    """Return an AndroidTvAdbClient instance."""
    return AndroidTvAdbClient(host="192.168.1.100", port=5555, key=mock_rsa_key)


def test_adb_stream_close():
    """Test _AdbStream.close sets done event and injects None sentinel."""
    stream = _AdbStream(local_id=1)
    assert not stream.done.is_set()
    assert stream.queue.empty()

    stream.close()
    assert stream.done.is_set()
    assert not stream.queue.empty()
    assert stream.queue.get_nowait() is None

    # Calling close again is idempotent
    stream.close()
    assert stream.queue.empty()


@pytest.mark.asyncio
async def test_read_stream_finishes_instantly_on_sentinel(adb_client):
    """Test _read_stream finishes immediately when sentinel None arrives without waiting for timeout."""
    stream = _AdbStream(local_id=1)
    stream.remote_id = 100
    adb_client._streams[1] = stream

    # Put a data chunk followed by None sentinel
    await stream.queue.put(b"Linux localhost 5.10.0\n")
    stream.close()

    # timeout=10.0, but should return immediately in milliseconds
    result = await asyncio.wait_for(adb_client._read_stream(stream, timeout=10.0), timeout=1.0)
    assert result == b"Linux localhost 5.10.0\n"
    assert 1 not in adb_client._streams


@pytest.mark.asyncio
async def test_read_stream_timeout_sends_clse(adb_client):
    """Test _read_stream sends CLSE to remote when timed out and cleans up."""
    stream = _AdbStream(local_id=1)
    stream.remote_id = 100
    adb_client._streams[1] = stream

    with patch.object(adb_client, "_send_packet", new_callable=AsyncMock) as mock_send:
        with pytest.raises(AdbTimeoutError):
            await adb_client._read_stream(stream, timeout=0.05)

        # Assert CLSE was sent to the TV for remote_id=100
        mock_send.assert_awaited_once_with(CLSE, 1, 100, b"")
        assert 1 not in adb_client._streams
        assert stream.done.is_set()


@pytest.mark.asyncio
async def test_reader_loop_handles_clse_and_closes_stream(adb_client):
    """Test that _reader_loop routes CLSE and closes stream."""
    stream = _AdbStream(local_id=1)
    stream.remote_id = 42
    adb_client._streams[1] = stream
    adb_client._connected = True

    # Mock reader stream with WRTE then CLSE
    wrte_pkt = encode_packet(WRTE, 42, 1, b"hello")
    clse_pkt = encode_packet(CLSE, 42, 1, b"")

    mock_reader = AsyncMock()
    # Feed wrte_pkt header, payload, clse_pkt header, payload, then EOF
    mock_reader.readexactly = AsyncMock(
        side_effect=[
            wrte_pkt[:24],
            wrte_pkt[24:],
            clse_pkt[:24],
            b"",
            asyncio.CancelledError(),
        ]
    )
    adb_client._reader = mock_reader

    with patch.object(adb_client, "_send_packet", new_callable=AsyncMock) as mock_send:
        try:
            await adb_client._reader_loop()
        except asyncio.CancelledError:
            pass

        # Should have acknowledged WRTE with OKAY, and acknowledged CLSE with CLSE
        assert mock_send.await_count == 2
        mock_send.assert_any_await(OKAY, 1, 42, b"")
        mock_send.assert_any_await(CLSE, 1, 42, b"")

        assert stream.done.is_set()
        assert not stream.queue.empty()
        item1 = await stream.queue.get()
        assert item1 == b"hello"
        item2 = await stream.queue.get()
        assert item2 is None


@pytest.mark.asyncio
async def test_connect_lock_serializes_concurrent_calls(adb_client):
    """Test that multiple concurrent connect() calls do not race or duplicate handshakes."""
    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.start_tls = AsyncMock()
    mock_reader = AsyncMock()

    # Async side effect for readexactly so reader loop stays alive awaiting data
    async def slow_read(n):
        await asyncio.sleep(10)
        return b""

    mock_reader.readexactly = slow_read

    real_connect_count = 0

    async def fake_open_conn(host, port):
        nonlocal real_connect_count
        real_connect_count += 1
        await asyncio.sleep(0.05)
        return mock_reader, mock_writer

    with (
        patch.object(asyncio, "open_connection", side_effect=fake_open_conn),
        patch.object(adb_client, "_build_ssl_context", return_value=MagicMock()),
        patch.object(adb_client, "_send_packet", new_callable=AsyncMock),
        patch.object(
            adb_client,
            "_read_direct_packet",
            side_effect=[
                AdbMessage(STLS, 1, 0, b""),
                AdbMessage(CNXN, 0x01000001, 4096, b""),
            ],
        ),
    ):
        # Launch 3 concurrent connect calls
        tasks = [
            asyncio.create_task(adb_client.connect()),
            asyncio.create_task(adb_client.connect()),
            asyncio.create_task(adb_client.connect()),
        ]
        await asyncio.gather(*tasks)

        # Only 1 connection was initiated; the other 2 saw is_connected=True under lock
        assert real_connect_count == 1
        assert adb_client.is_connected

    await adb_client.disconnect()


@pytest.mark.asyncio
async def test_connect_refuses_plaintext_cnxn_without_stls(adb_client):
    """Test connect() refuses a plaintext CNXN response when STLS is skipped."""
    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.start_tls = AsyncMock()
    mock_writer.wait_closed = AsyncMock()
    mock_reader = AsyncMock()

    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
        patch.object(adb_client, "_send_packet", new_callable=AsyncMock),
        patch.object(
            adb_client,
            "_read_direct_packet",
            new_callable=AsyncMock,
            return_value=AdbMessage(CNXN, 0x01000001, 4096, b""),
        ),
        pytest.raises(AdbConnectionError, match="STLS"),
    ):
        await adb_client.connect()

    mock_writer.start_tls.assert_not_awaited()
    assert not adb_client.is_connected


@pytest.mark.asyncio
async def test_read_stream_raises_on_unexpected_disconnect(adb_client):
    """Test _read_stream raises AdbConnectionError when _reader_loop drops mid-stream."""
    stream = _AdbStream(local_id=1)
    stream.remote_id = 42
    adb_client._streams[1] = stream
    adb_client._connected = True

    mock_reader = AsyncMock()
    mock_reader.readexactly = AsyncMock(side_effect=ConnectionResetError("peer reset"))
    adb_client._reader = mock_reader

    reader_task = asyncio.create_task(adb_client._reader_loop())
    with pytest.raises(AdbConnectionError):
        await adb_client._read_stream(stream, timeout=2.0)
    await reader_task
    assert 1 not in adb_client._streams


@pytest.mark.asyncio
async def test_read_stream_enforces_total_deadline(adb_client):
    """Test _read_stream enforces a total wall-clock deadline even when chunks trickle in."""
    stream = _AdbStream(local_id=1)
    stream.remote_id = 100
    adb_client._streams[1] = stream

    async def trickle_chunks() -> None:
        for _ in range(10):
            await asyncio.sleep(0.03)
            if stream.done.is_set():
                return
            await stream.queue.put(b"x")

    trickler = asyncio.create_task(trickle_chunks())
    with patch.object(adb_client, "_send_packet", new_callable=AsyncMock) as mock_send:
        with pytest.raises(AdbTimeoutError):
            await adb_client._read_stream(stream, timeout=0.08)
        mock_send.assert_awaited_once_with(CLSE, 1, 100, b"")
    await trickler
