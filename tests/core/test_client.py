"""Unit tests for AndroidTvAdbClient connection, stream multiplexing, and flow control."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from custom_components.adb_mdns.core.client import AndroidTvAdbClient
from custom_components.adb_mdns.core.exceptions import AdbAuthError, AdbConnectionError, AdbTimeoutError
from custom_components.adb_mdns.core.protocol import AUTH, CLSE, CNXN, OKAY, STLS, WRTE, AdbMessage, encode_packet
from custom_components.adb_mdns.core.stream import _AdbStream


@pytest.fixture
def adb_client() -> AndroidTvAdbClient:
    """Return an AndroidTvAdbClient instance."""
    return AndroidTvAdbClient(host="192.168.50.10", port=33617, key=MagicMock(spec=rsa.RSAPrivateKey))


def test_adb_stream_close() -> None:
    """Test _AdbStream.close sets done/write_ready events and injects None sentinel."""
    stream = _AdbStream(local_id=1)
    assert not stream.done.is_set()
    assert stream.queue.empty()

    stream.close()
    assert stream.done.is_set()
    assert stream.write_ready.is_set()
    assert stream.queue.get_nowait() is None

    stream.close()
    assert stream.queue.empty()


@pytest.mark.anyio
async def test_read_stream_finishes_instantly_on_sentinel(adb_client: AndroidTvAdbClient) -> None:
    """Test _read_stream finishes immediately when sentinel None arrives."""
    stream = _AdbStream(local_id=1)
    stream.remote_id = 100
    adb_client._streams[1] = stream

    await stream.queue.put(b"Linux localhost 5.10.0\n")
    stream.close()

    result = await asyncio.wait_for(adb_client._read_stream(stream, timeout=10.0), timeout=1.0)
    assert result == b"Linux localhost 5.10.0\n"
    assert 1 not in adb_client._streams


@pytest.mark.anyio
async def test_read_stream_timeout_and_reader_loop(adb_client: AndroidTvAdbClient) -> None:
    """Test _read_stream timeout sends CLSE, and _reader_loop routes WRTE/CLSE."""
    stream = _AdbStream(local_id=1)
    stream.remote_id = 100
    adb_client._streams[1] = stream

    with patch.object(adb_client, "_send_packet", new_callable=AsyncMock) as mock_send:
        with pytest.raises(AdbTimeoutError):
            await adb_client._read_stream(stream, timeout=0.05)
        mock_send.assert_awaited_once_with(CLSE, 1, 100, b"")
        assert 1 not in adb_client._streams
        assert stream.done.is_set()

    stream2 = _AdbStream(local_id=1)
    stream2.remote_id = 42
    adb_client._streams[1] = stream2
    adb_client._connected = True
    wrte_pkt = encode_packet(WRTE, 42, 1, b"hello")
    clse_pkt = encode_packet(CLSE, 42, 1, b"")

    mock_reader = AsyncMock()
    mock_reader.readexactly = AsyncMock(
        side_effect=[wrte_pkt[:24], wrte_pkt[24:], clse_pkt[:24], b"", asyncio.CancelledError()]
    )
    adb_client._reader = mock_reader

    with patch.object(adb_client, "_send_packet", new_callable=AsyncMock) as mock_send:
        try:
            await adb_client._reader_loop()
        except asyncio.CancelledError:
            pass
        assert mock_send.await_count == 2
        mock_send.assert_any_await(OKAY, 1, 42, b"")
        mock_send.assert_any_await(CLSE, 1, 42, b"")
        assert await stream2.queue.get() == b"hello"
        assert await stream2.queue.get() is None


@pytest.mark.anyio
async def test_connect_concurrency_and_tls_enforcement(adb_client: AndroidTvAdbClient) -> None:
    """Test connect() lock serialization, plaintext refusal, and post-TLS branches."""
    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.start_tls = AsyncMock()
    mock_writer.wait_closed = AsyncMock()
    mock_reader = AsyncMock()

    async def slow_read(_n: int) -> bytes:
        await asyncio.sleep(10)
        return b""

    mock_reader.readexactly = slow_read
    real_connect_count = 0

    async def fake_open_conn(_host: str, _port: int) -> tuple[AsyncMock, MagicMock]:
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
            side_effect=[AdbMessage(STLS, 1, 0, b""), AdbMessage(CNXN, 0x01000001, 4096, b"")],
        ),
    ):
        await asyncio.gather(
            asyncio.create_task(adb_client.connect()),
            asyncio.create_task(adb_client.connect()),
            asyncio.create_task(adb_client.connect()),
        )
        assert real_connect_count == 1
        assert adb_client.is_connected
    await adb_client.disconnect()

    mock_writer2 = MagicMock()
    mock_writer2.is_closing.return_value = False
    mock_writer2.start_tls = AsyncMock()
    mock_writer2.wait_closed = AsyncMock()
    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer2)),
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
    mock_writer2.start_tls.assert_not_awaited()


@pytest.mark.anyio
async def test_connect_post_tls_and_auth_branches(adb_client: AndroidTvAdbClient) -> None:
    """Test post-TLS timeout resend, AUTH rejection, OSError connect, and shell/exec_raw."""
    mock_writer = MagicMock()
    mock_writer.is_closing.return_value = False
    mock_writer.start_tls = AsyncMock()
    mock_writer.wait_closed = AsyncMock()
    mock_reader = AsyncMock()
    mock_reader.readexactly = AsyncMock(side_effect=asyncio.CancelledError())

    adb_client.update_port(33618)
    assert adb_client.port == 33618
    assert await adb_client.alive() is False

    with (
        patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
        patch.object(adb_client, "_build_ssl_context", return_value=MagicMock()),
        patch.object(adb_client, "_send_packet", new_callable=AsyncMock) as mock_send,
        patch.object(
            adb_client,
            "_read_direct_packet",
            side_effect=[AdbMessage(STLS, 1, 0, b""), AdbTimeoutError("wait"), AdbMessage(CNXN, 1, 65536, b"")],
        ),
    ):
        await adb_client.connect()
        assert mock_send.await_count == 3
        with (
            patch.object(adb_client, "_open_service_stream", new_callable=AsyncMock),
            patch.object(adb_client, "_read_stream", new_callable=AsyncMock, return_value=b"1\n"),
        ):
            assert await adb_client.alive() is True
            assert await adb_client.shell("echo 1") == "1\n"
            assert await adb_client.exec_raw("screencap -p") == b"1\n"
    await adb_client.disconnect()

    for direct_side_effect, exc_cls in (
        ([AdbMessage(AUTH, 0, 0, b"")], AdbAuthError),
        ([AdbMessage(STLS, 1, 0, b""), AdbMessage(AUTH, 0, 0, b"")], AdbAuthError),
        ([AdbMessage(STLS, 1, 0, b""), AdbMessage(OKAY, 0, 0, b"")], AdbConnectionError),
    ):
        with (
            patch.object(asyncio, "open_connection", return_value=(mock_reader, mock_writer)),
            patch.object(adb_client, "_build_ssl_context", return_value=MagicMock()),
            patch.object(adb_client, "_send_packet", new_callable=AsyncMock),
            patch.object(adb_client, "_read_direct_packet", side_effect=direct_side_effect),
            pytest.raises(exc_cls),
        ):
            await adb_client.connect()

    with (
        patch.object(asyncio, "open_connection", side_effect=OSError("refused")),
        pytest.raises(AdbConnectionError),
    ):
        await adb_client.connect()


@pytest.mark.anyio
async def test_read_stream_disconnect_deadline_and_write_close_stream(adb_client: AndroidTvAdbClient) -> None:
    """Test unexpected disconnect, total deadline, _write_stream flow control, and _close_stream."""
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

    stream_trickle = _AdbStream(local_id=2)
    stream_trickle.remote_id = 100
    adb_client._streams[2] = stream_trickle

    async def trickle_chunks() -> None:
        for _ in range(10):
            await asyncio.sleep(0.03)
            if stream_trickle.done.is_set():
                return
            await stream_trickle.queue.put(b"x")

    trickler = asyncio.create_task(trickle_chunks())
    with patch.object(adb_client, "_send_packet", new_callable=AsyncMock) as mock_send:
        with pytest.raises(AdbTimeoutError):
            await adb_client._read_stream(stream_trickle, timeout=0.08)
        mock_send.assert_awaited_once_with(CLSE, 2, 100, b"")
    await trickler

    # _write_stream validation, multi-chunk OKAY flow control, timeout, and _close_stream
    not_open = _AdbStream(local_id=3)
    with pytest.raises(AdbConnectionError, match="not open"):
        await adb_client._write_stream(not_open, b"abc")

    adb_client._max_payload = 4
    w_stream = _AdbStream(local_id=4)
    w_stream.remote_id = 55
    adb_client._streams[4] = w_stream

    async def ack_write(*_args: object) -> None:
        w_stream.write_ready.set()

    with patch.object(adb_client, "_send_packet", side_effect=ack_write) as mock_send:
        await adb_client._write_stream(w_stream, b"123456", timeout=1.0)
        assert mock_send.await_count == 2

    with (
        patch.object(adb_client, "_send_packet", new_callable=AsyncMock),
        pytest.raises(AdbTimeoutError, match="write acknowledgment"),
    ):
        await adb_client._write_stream(w_stream, b"12", timeout=0.01)

    w_stream.error = AdbConnectionError("peer err")
    with pytest.raises(AdbConnectionError, match="peer err"):
        await adb_client._write_stream(w_stream, b"12")

    w_stream.error = None
    w_stream.close()
    with pytest.raises(AdbConnectionError, match="closed during write"):
        await adb_client._write_stream(w_stream, b"12")

    c_stream = _AdbStream(local_id=5)
    c_stream.remote_id = 66
    adb_client._streams[5] = c_stream
    with patch.object(adb_client, "_send_packet", side_effect=OSError("closed")):
        await adb_client._close_stream(c_stream)
    assert c_stream.done.is_set()
    assert 5 not in adb_client._streams


@pytest.mark.anyio
async def test_client_packets_and_reader_loop_edges(adb_client: AndroidTvAdbClient) -> None:
    """Test _send_packet, _read_direct_packet, _open_service_stream, and _reader_loop OKAY edges."""
    with pytest.raises(AdbConnectionError, match="Writer is closed"):
        await adb_client._send_packet(CNXN, 1, 0, b"")

    mock_writer = MagicMock()
    mock_writer.drain = AsyncMock()
    mock_writer.wait_closed = AsyncMock()
    mock_writer.is_closing.return_value = False
    adb_client._writer = mock_writer
    await adb_client._send_packet(CNXN, 1, 0, b"hi")
    mock_writer.write.assert_called_once()

    active_stream = _AdbStream(local_id=9)
    adb_client._streams[9] = active_stream
    await adb_client.disconnect()
    assert isinstance(active_stream.error, AdbConnectionError)

    with pytest.raises(AdbConnectionError, match="Reader is closed"):
        await adb_client._read_direct_packet()

    pkt = encode_packet(CNXN, 1, 2, b"abc")
    mock_reader = AsyncMock()
    mock_reader.readexactly = AsyncMock(side_effect=[pkt[:24], pkt[24:]])
    adb_client._reader = mock_reader
    assert (await adb_client._read_direct_packet(timeout=1.0)).data == b"abc"
    assert adb_client.last_heard > 0

    mock_reader.readexactly = AsyncMock(side_effect=TimeoutError())
    with pytest.raises(AdbTimeoutError):
        await adb_client._read_direct_packet(timeout=1.0)

    mock_reader.readexactly = AsyncMock(side_effect=RuntimeError("boom"))
    with pytest.raises(AdbConnectionError, match="Error reading direct packet"):
        await adb_client._read_direct_packet(timeout=1.0)

    adb_client._connected = False
    adb_client._writer = None
    with (
        patch.object(adb_client, "connect", new_callable=AsyncMock) as mock_conn,
        patch.object(adb_client, "_send_packet", new_callable=AsyncMock),
        pytest.raises(AdbTimeoutError),
    ):
        await adb_client._open_service_stream("shell:echo 1", timeout=0.01)
    mock_conn.assert_awaited_once()

    unknown_okay = encode_packet(OKAY, 55, 999, b"")
    known_stream = _AdbStream(local_id=10)
    adb_client._streams[10] = known_stream
    known_okay = encode_packet(OKAY, 77, 10, b"")
    adb_client._connected = True
    adb_client._reader = AsyncMock()
    adb_client._reader.readexactly = AsyncMock(
        side_effect=[unknown_okay[:24], known_okay[:24], asyncio.CancelledError()]
    )
    with patch.object(adb_client, "_send_packet", side_effect=OSError("send fail")):
        await adb_client._reader_loop()
    assert known_stream.remote_id == 77
    assert known_stream.write_ready.is_set()
