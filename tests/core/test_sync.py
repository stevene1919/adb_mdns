"""Unit tests for ADB sync: pull/push protocol."""

from __future__ import annotations

import struct
from unittest.mock import AsyncMock

import pytest

from custom_components.adb_mdns.core.client import AndroidTvAdbClient
from custom_components.adb_mdns.core.exceptions import AdbConnectionError, AdbError, AdbTimeoutError
from custom_components.adb_mdns.core.stream import _AdbStream
from tests.conftest import build_mock_client


def _make_open_stream(local_id: int = 1, remote_id: int = 9) -> _AdbStream:
    s = _AdbStream(local_id)
    s.remote_id = remote_id
    s.opened.set()
    s.write_ready.set()
    return s


@pytest.mark.anyio
async def test_sync_pull_happy_and_error_paths() -> None:
    """Test pull_bytes framing, empty path, FAIL, unexpected tag, EOF, and timeout."""
    from unittest.mock import MagicMock

    from cryptography.hazmat.primitives.asymmetric import rsa

    client = AndroidTvAdbClient("192.168.50.10", 33617, MagicMock(spec=rsa.RSAPrivateKey))

    with pytest.raises(AdbError, match="empty"):
        await client.pull_bytes("   ")

    # Happy path with 2 DATA chunks + DONE
    pull_stream = _make_open_stream(1, 9)
    pull_stream.queue.put_nowait(struct.pack("<4sI", b"DATA", 3) + b"abc")
    pull_stream.queue.put_nowait(struct.pack("<4sI", b"DATA", 2) + b"de" + struct.pack("<4sI", b"DONE", 0))
    client._open_service_stream = AsyncMock(return_value=pull_stream)  # type: ignore[method-assign]
    client._write_stream = AsyncMock()  # type: ignore[method-assign]
    client._close_stream = AsyncMock()  # type: ignore[method-assign]
    assert await client.pull_bytes("/sdcard/a.txt", timeout=5.0) == b"abcde"
    client._close_stream.assert_awaited_once_with(pull_stream)

    # FAIL frame
    fail_stream = _make_open_stream(2, 10)
    fail_stream.queue.put_nowait(struct.pack("<4sI", b"FAIL", 9) + b"not found")
    client._open_service_stream = AsyncMock(return_value=fail_stream)  # type: ignore[method-assign]
    with pytest.raises(AdbError, match="not found"):
        await client.pull_bytes("/sdcard/missing.txt", timeout=5.0)

    # Unexpected tag
    bad_tag_stream = _make_open_stream(3, 11)
    bad_tag_stream.queue.put_nowait(struct.pack("<4sI", b"NOPE", 0))
    client._open_service_stream = AsyncMock(return_value=bad_tag_stream)  # type: ignore[method-assign]
    with pytest.raises(AdbError, match="Unexpected sync response"):
        await client.pull_bytes("/sdcard/a.txt", timeout=5.0)

    # Unexpected EOF (with and without stream error)
    eof_stream = _make_open_stream(4, 12)
    eof_stream.close()
    client._open_service_stream = AsyncMock(return_value=eof_stream)  # type: ignore[method-assign]
    with pytest.raises(AdbConnectionError, match="closed unexpectedly"):
        await client.pull_bytes("/sdcard/a.txt", timeout=5.0)

    err_stream = _make_open_stream(5, 13)
    err_stream.close(AdbConnectionError("boom"))
    client._open_service_stream = AsyncMock(return_value=err_stream)  # type: ignore[method-assign]
    with pytest.raises(AdbConnectionError, match="boom"):
        await client.pull_bytes("/sdcard/a.txt", timeout=5.0)

    # Timeout waiting for data (and best-effort QUIT swallowing write error)
    timeout_stream = _make_open_stream(6, 14)
    client._open_service_stream = AsyncMock(return_value=timeout_stream)  # type: ignore[method-assign]
    client._write_stream = AsyncMock(side_effect=[None, RuntimeError("quit fail")])  # type: ignore[method-assign]
    with pytest.raises(AdbTimeoutError):
        await client.pull_bytes("/sdcard/a.txt", timeout=0.02)


@pytest.mark.anyio
async def test_sync_push_happy_and_error_paths() -> None:
    """Test push_bytes framing, empty path, OKAY, FAIL, and unexpected response."""
    from unittest.mock import MagicMock

    from cryptography.hazmat.primitives.asymmetric import rsa

    client = AndroidTvAdbClient("192.168.50.10", 33617, MagicMock(spec=rsa.RSAPrivateKey))
    assert build_mock_client().is_connected is True

    with pytest.raises(AdbError, match="empty"):
        await client.push_bytes("", b"x")

    push_stream = _make_open_stream(1, 11)
    push_stream.queue.put_nowait(struct.pack("<4sI", b"OKAY", 0))
    client._open_service_stream = AsyncMock(return_value=push_stream)  # type: ignore[method-assign]
    client._write_stream = AsyncMock()  # type: ignore[method-assign]
    client._close_stream = AsyncMock()  # type: ignore[method-assign]
    await client.push_bytes("/sdcard/out.txt", b"payload", mtime=1700000000, timeout=5.0)

    fail_stream = _make_open_stream(2, 12)
    fail_stream.queue.put_nowait(struct.pack("<4sI", b"FAIL", 6) + b"denied")
    client._open_service_stream = AsyncMock(return_value=fail_stream)  # type: ignore[method-assign]
    with pytest.raises(AdbError, match="denied"):
        await client.push_bytes("/sdcard/out.txt", b"payload", timeout=5.0)

    bad_stream = _make_open_stream(3, 13)
    bad_stream.queue.put_nowait(struct.pack("<4sI", b"WAIT", 0))
    client._open_service_stream = AsyncMock(return_value=bad_stream)  # type: ignore[method-assign]
    with pytest.raises(AdbError, match="Unexpected sync response"):
        await client.push_bytes("/sdcard/out.txt", b"payload", timeout=5.0)
