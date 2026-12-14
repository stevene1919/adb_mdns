"""ADB ``sync:`` file transfer protocol (pull/push) over TLS 1.3 streams."""

from __future__ import annotations

import asyncio
import struct
import time
from typing import TYPE_CHECKING

from .exceptions import AdbConnectionError, AdbError, AdbTimeoutError
from .stream import _AdbStream

if TYPE_CHECKING:
    from .client import AndroidTvAdbClient

SYNC_DATA_MAX = 65536
_HEADER_FMT = "<4sI"
_HEADER_SIZE = 8


class _SyncReader:
    """Buffered exact-byte reader over an ``_AdbStream`` with a total deadline."""

    def __init__(self, stream: _AdbStream, timeout: float) -> None:
        self._stream = stream
        self._buf = bytearray()
        self._deadline = asyncio.get_running_loop().time() + timeout

    async def read_exact(self, size: int) -> bytes:
        """Read exactly ``size`` bytes from the sync stream."""
        while len(self._buf) < size:
            remaining = self._deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise AdbTimeoutError("Timed out during ADB sync transfer")
            try:
                chunk = await asyncio.wait_for(self._stream.queue.get(), timeout=remaining)
            except TimeoutError as err:
                raise AdbTimeoutError("Timed out waiting for ADB sync data") from err
            if chunk is None:
                if self._stream.error is not None:
                    raise self._stream.error
                raise AdbConnectionError("ADB sync stream closed unexpectedly")
            self._buf.extend(chunk)
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    async def read_packet_header(self) -> tuple[bytes, int]:
        """Read an 8-byte sync response header ``(tag, length)``."""
        raw = await self.read_exact(_HEADER_SIZE)
        tag, length = struct.unpack(_HEADER_FMT, raw)
        return tag, length


async def _best_effort_quit(client: AndroidTvAdbClient, stream: _AdbStream) -> None:
    """Send sync QUIT frame before closing the stream."""
    try:
        if not stream.done.is_set() and stream.remote_id is not None:
            await client._write_stream(stream, struct.pack(_HEADER_FMT, b"QUIT", 0), timeout=2.0)
    except Exception:
        pass
    await client._close_stream(stream)


async def async_pull_bytes(client: AndroidTvAdbClient, device_path: str, timeout: float = 30.0) -> bytes:
    """Pull a file from ``device_path`` on the device using ADB ``sync:``."""
    if not device_path or not device_path.strip():
        raise AdbError("Device path must not be empty")

    stream = await client._open_service_stream("sync:", timeout=min(timeout, 12.0))
    reader = _SyncReader(stream, timeout=timeout)
    try:
        path_b = device_path.encode("utf-8")
        await client._write_stream(stream, struct.pack(_HEADER_FMT, b"RECV", len(path_b)) + path_b, timeout=timeout)
        output = bytearray()
        while True:
            tag, length = await reader.read_packet_header()
            if tag == b"DATA":
                if length > 0:
                    output.extend(await reader.read_exact(length))
            elif tag == b"DONE":
                return bytes(output)
            elif tag == b"FAIL":
                msg = (await reader.read_exact(length)).decode("utf-8", errors="replace") if length > 0 else ""
                raise AdbError(f"ADB pull failed for {device_path}: {msg or 'unknown error'}")
            else:
                raise AdbError(f"Unexpected sync response: {tag!r}")
    finally:
        await _best_effort_quit(client, stream)


async def async_push_bytes(
    client: AndroidTvAdbClient,
    device_path: str,
    data: bytes,
    mode: int = 0o100644,
    mtime: int = 0,
    timeout: float = 30.0,
) -> None:
    """Push ``data`` bytes to ``device_path`` on the device using ADB ``sync:``."""
    if not device_path or not device_path.strip():
        raise AdbError("Device path must not be empty")

    stream = await client._open_service_stream("sync:", timeout=min(timeout, 12.0))
    reader = _SyncReader(stream, timeout=timeout)
    try:
        spec = f"{device_path},{int(mode)}".encode()
        await client._write_stream(stream, struct.pack(_HEADER_FMT, b"SEND", len(spec)) + spec, timeout=timeout)
        for offset in range(0, len(data), SYNC_DATA_MAX):
            chunk = data[offset : offset + SYNC_DATA_MAX]
            await client._write_stream(
                stream,
                struct.pack(_HEADER_FMT, b"DATA", len(chunk)) + chunk,
                timeout=timeout,
            )
        stamp = int(mtime) if mtime else int(time.time())
        await client._write_stream(stream, struct.pack(_HEADER_FMT, b"DONE", stamp), timeout=timeout)

        tag, length = await reader.read_packet_header()
        if tag == b"OKAY":
            return
        if tag == b"FAIL":
            msg = (await reader.read_exact(length)).decode("utf-8", errors="replace") if length > 0 else ""
            raise AdbError(f"ADB push failed for {device_path}: {msg or 'unknown error'}")
        raise AdbError(f"Unexpected sync response: {tag!r}")
    finally:
        await _best_effort_quit(client, stream)


__all__ = ["SYNC_DATA_MAX", "async_pull_bytes", "async_push_bytes"]
