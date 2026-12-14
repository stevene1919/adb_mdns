"""Async ADB client supporting Android 11+ TLS 1.3 Wireless Debugging."""

from __future__ import annotations

import asyncio
import logging
import socket
import ssl
import time

from cryptography.hazmat.primitives.asymmetric import rsa

from .crypto import build_client_ssl_context
from .exceptions import (
    AdbAuthError,
    AdbConnectionError,
    AdbError,
    AdbTimeoutError,
)
from .protocol import (
    A_VERSION,
    AUTH,
    CLSE,
    CNXN,
    MAX_PAYLOAD,
    OKAY,
    OPEN,
    STLS,
    WRTE,
    AdbMessage,
    decode_header,
    encode_packet,
)
from .stream import _AdbStream

_LOGGER = logging.getLogger(__name__)


class AndroidTvAdbClient:
    """Async ADB Client for Android TV over TLS 1.3."""

    def __init__(self, host: str, port: int, key: rsa.RSAPrivateKey) -> None:
        self.host = host
        self.port = port
        self.key = key
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task | None = None
        self._streams: dict[int, _AdbStream] = {}
        self._next_stream_id = 1
        self._write_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()
        self._connected = False
        self._max_payload = MAX_PAYLOAD
        self._ssl_ctx: ssl.SSLContext | None = None
        self._last_heard: float = 0.0

    @property
    def is_connected(self) -> bool:
        return self._connected and self._writer is not None and not self._writer.is_closing()

    @property
    def last_heard(self) -> float:
        """Timestamp of last received packet from the device."""
        return self._last_heard

    def update_port(self, port: int) -> None:
        """Update the dynamic connect port discovered from mDNS."""
        if self.port != port:
            _LOGGER.info("Updating ADB connect port for %s from %s to %s", self.host, self.port, port)
            self.port = port

    def _build_ssl_context(self) -> ssl.SSLContext:
        """Build an SSLContext configured with our client certificate and private key."""
        return build_client_ssl_context(self.key)

    async def connect(self, timeout: float = 10.0) -> None:
        """Connect to the device, execute STLS upgrade and complete ADB handshake."""
        async with self._connect_lock:
            if self.is_connected:
                return

            await self._disconnect_locked()

            _LOGGER.debug("Connecting to %s:%s", self.host, self.port)
            try:
                connect_coro = asyncio.open_connection(self.host, self.port)
                self._reader, self._writer = await asyncio.wait_for(connect_coro, timeout=timeout)
            except Exception as err:
                raise AdbConnectionError(f"Failed to connect to {self.host}:{self.port}: {err}") from err

            try:
                if self._writer is not None:
                    sock = self._writer.get_extra_info("socket")
                    if sock is not None:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except (OSError, AttributeError):
                pass

            try:
                # 1. Send plain initial CNXN packet
                await self._send_packet(CNXN, A_VERSION, MAX_PAYLOAD, b"host::\x00")
                # 2. Expect mandatory STLS negotiation packet (refuse plaintext ADB)
                msg = await self._read_direct_packet(timeout=timeout)
                if msg.cmd == AUTH:
                    raise AdbAuthError("Device rejected connection: not paired with this key")
                if msg.cmd != STLS:
                    raise AdbConnectionError(f"Expected STLS negotiation, got {msg.cmd_name}; plaintext ADB is refused")

                _LOGGER.debug("Received STLS negotiation from %s:%s, upgrading to TLS 1.3", self.host, self.port)
                await self._send_packet(STLS, msg.arg0, 0, b"")
                if self._ssl_ctx is None:
                    loop = asyncio.get_running_loop()
                    self._ssl_ctx = await loop.run_in_executor(None, self._build_ssl_context)
                if self._writer is None:
                    raise AdbConnectionError("Writer is closed")
                await self._writer.start_tls(self._ssl_ctx)
                try:
                    msg = await self._read_direct_packet(timeout=4.0)
                except (TimeoutError, AdbTimeoutError):
                    _LOGGER.debug("Re-sending CNXN over active TLS channel")
                    await self._send_packet(CNXN, A_VERSION, MAX_PAYLOAD, b"host::\x00")
                    msg = await self._read_direct_packet(timeout=timeout)

                if msg.cmd == AUTH:
                    raise AdbAuthError("Device rejected connection: not paired with this key")
                if msg.cmd != CNXN:
                    raise AdbConnectionError(f"Expected CNXN response, got {msg.cmd_name}")

                self._max_payload = max(4096, min(msg.arg1, MAX_PAYLOAD))
                self._connected = True
                self._last_heard = time.time()
                _LOGGER.info(
                    "ADB connection established to %s:%s (max_payload=%s)", self.host, self.port, self._max_payload
                )
                self._reader_task = asyncio.create_task(self._reader_loop())

            except Exception:
                await self._disconnect_locked()
                raise

    async def disconnect(self) -> None:
        """Close connection and clean up active streams."""
        async with self._connect_lock:
            await self._disconnect_locked()

    async def _disconnect_locked(self) -> None:
        """Internal disconnect assuming self._connect_lock is held or during reader cleanup."""
        self._connected = False
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
        self._reader_task = None

        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
        self._reader = None
        self._writer = None

        for stream in list(self._streams.values()):
            stream.close(AdbConnectionError("ADB client disconnected"))
        self._streams.clear()

    async def _send_packet(self, cmd: int, arg0: int, arg1: int, data: bytes = b"") -> None:
        """Send an ADB packet safely under the write lock."""
        if self._writer is None:
            raise AdbConnectionError("Writer is closed")
        pkt = encode_packet(cmd, arg0, arg1, data)
        async with self._write_lock:
            self._writer.write(pkt)
            await self._writer.drain()

    async def _read_direct_packet(self, timeout: float = 10.0) -> AdbMessage:
        """Read a single packet directly from the stream before starting the pump."""
        if self._reader is None:
            raise AdbConnectionError("Reader is closed")
        try:
            header_bytes = await asyncio.wait_for(self._reader.readexactly(24), timeout=timeout)
            cmd, arg0, arg1, length = decode_header(header_bytes)
            payload = b""
            if length > 0:
                payload = await asyncio.wait_for(self._reader.readexactly(length), timeout=timeout)
            self._last_heard = time.time()
            return AdbMessage(cmd, arg0, arg1, payload)
        except TimeoutError as err:
            raise AdbTimeoutError("Timed out reading ADB packet") from err
        except Exception as err:
            raise AdbConnectionError(f"Error reading direct packet: {err}") from err

    async def _reader_loop(self) -> None:
        """Background pump reading ADB packets and routing them to streams."""
        disconnect_error: Exception | None = None
        try:
            while self._connected and self._reader is not None:
                header_bytes = await self._reader.readexactly(24)
                cmd, arg0, arg1, length = decode_header(header_bytes)
                payload = b""
                if length > 0:
                    payload = await self._reader.readexactly(length)

                self._last_heard = time.time()

                stream = self._streams.get(arg1)
                if not stream:
                    if cmd == OKAY and arg0 != 0:
                        # Remote stream opened for something we dropped; send CLSE
                        try:
                            await self._send_packet(CLSE, arg1, arg0, b"")
                        except Exception:
                            pass
                    continue

                if cmd == OKAY:
                    if stream.remote_id is None:
                        stream.remote_id = arg0
                        stream.opened.set()
                    stream.write_ready.set()
                elif cmd == WRTE:
                    await stream.queue.put(payload)
                    # Acknowledge data so the device keeps transmitting
                    if stream.remote_id is not None:
                        await self._send_packet(OKAY, stream.local_id, stream.remote_id, b"")
                elif cmd == CLSE:
                    stream.close()
                    if stream.remote_id is not None:
                        try:
                            await self._send_packet(CLSE, stream.local_id, stream.remote_id, b"")
                        except Exception:
                            pass
                    self._streams.pop(stream.local_id, None)

        except asyncio.CancelledError:
            pass
        except Exception as err:
            _LOGGER.debug("Reader loop ended for %s:%s: %s", self.host, self.port, err)
            disconnect_error = AdbConnectionError(f"ADB connection lost to {self.host}:{self.port}: {err}")
        finally:
            self._connected = False
            err_for_remaining = disconnect_error or AdbConnectionError(
                f"ADB connection closed for {self.host}:{self.port}"
            )
            for s in list(self._streams.values()):
                s.close(err_for_remaining)
            self._streams.clear()

    async def _open_service_stream(self, destination: str, timeout: float = 12.0) -> _AdbStream:
        """Open an ADB stream to a named service (e.g. 'shell:<cmd>' or 'exec:<cmd>')."""
        if not self.is_connected:
            await self.connect()

        local_id = self._next_stream_id
        self._next_stream_id = (self._next_stream_id % 0x7FFFFFFF) + 1

        stream = _AdbStream(local_id)
        self._streams[local_id] = stream

        try:
            payload = f"{destination}\x00".encode()
            await self._send_packet(OPEN, local_id, 0, payload)

            # Wait for stream to be accepted
            try:
                await asyncio.wait_for(stream.opened.wait(), timeout=timeout)
            except TimeoutError as err:
                raise AdbTimeoutError(f"Device did not open stream for service: {destination}") from err

            return stream
        except Exception:
            self._streams.pop(local_id, None)
            raise

    async def _read_stream(self, stream: _AdbStream, timeout: float = 12.0) -> bytes:
        """Accumulate output from an opened stream until CLSE or done."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        try:
            output = bytearray()
            while True:
                try:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise TimeoutError
                    chunk = await asyncio.wait_for(stream.queue.get(), timeout=remaining)
                    if chunk is None:
                        # End of stream (CLSE received or stream closed)
                        break
                    output.extend(chunk)
                except TimeoutError as err:
                    if stream.done.is_set():
                        break
                    if stream.remote_id is not None:
                        try:
                            await self._send_packet(CLSE, stream.local_id, stream.remote_id, b"")
                        except Exception:
                            pass
                    raise AdbTimeoutError("Timed out waiting for stream output") from err
            if stream.error is not None:
                raise stream.error
            return bytes(output)
        finally:
            stream.close()
            self._streams.pop(stream.local_id, None)

    async def _write_stream(self, stream: _AdbStream, data: bytes, timeout: float = 12.0) -> None:
        """Send data over an opened ADB stream, waiting for OKAY flow-control."""
        if stream.remote_id is None:
            raise AdbConnectionError("ADB stream is not open for writing")
        for offset in range(0, len(data), self._max_payload):
            if stream.error is not None:
                raise stream.error
            if stream.done.is_set():
                raise AdbConnectionError("ADB stream closed during write")
            chunk = data[offset : offset + self._max_payload]
            stream.write_ready.clear()
            await self._send_packet(WRTE, stream.local_id, stream.remote_id, chunk)
            try:
                await asyncio.wait_for(stream.write_ready.wait(), timeout=timeout)
            except TimeoutError as err:
                raise AdbTimeoutError("Timed out waiting for ADB stream write acknowledgment") from err
            if stream.error is not None:
                raise stream.error
            if stream.done.is_set():
                raise AdbConnectionError("ADB stream closed during write")

    async def _close_stream(self, stream: _AdbStream) -> None:
        """Send CLSE if open, mark stream closed, and unregister it."""
        if stream.remote_id is not None:
            try:
                await self._send_packet(CLSE, stream.local_id, stream.remote_id, b"")
            except Exception:
                pass
        stream.close()
        self._streams.pop(stream.local_id, None)

    async def exec_raw(self, command: str, timeout: float = 12.0) -> bytes:
        """Execute a binary command via exec: service (bypasses PTY CRLF mangling)."""
        stream = await self._open_service_stream(f"exec:{command}", timeout=timeout)
        return await self._read_stream(stream, timeout=timeout)

    async def shell_raw(self, command: str, timeout: float = 12.0) -> bytes:
        """Execute a shell command on the device and return raw binary output."""
        stream = await self._open_service_stream(f"shell:{command}", timeout=timeout)
        return await self._read_stream(stream, timeout=timeout)

    async def shell(self, command: str, timeout: float = 10.0) -> str:
        """Execute a shell command on the device and return decoded string output."""
        raw = await self.shell_raw(command, timeout=timeout)
        return raw.decode("utf-8", errors="replace")

    async def pull_bytes(self, device_path: str, timeout: float = 30.0) -> bytes:
        """Pull a file from the device via ADB ``sync:``."""
        from .sync import async_pull_bytes

        return await async_pull_bytes(self, device_path, timeout=timeout)

    async def push_bytes(
        self,
        device_path: str,
        data: bytes,
        mode: int = 0o100644,
        mtime: int = 0,
        timeout: float = 30.0,
    ) -> None:
        """Push bytes to a file on the device via ADB ``sync:``."""
        from .sync import async_push_bytes

        await async_push_bytes(self, device_path, data, mode=mode, mtime=mtime, timeout=timeout)

    async def alive(self, timeout: float = 3.0) -> bool:
        """Probe connection liveness with a lightweight shell ping."""
        if not self.is_connected:
            return False
        try:
            res = await self.shell("echo 1", timeout=timeout)
            return "1" in res
        except Exception:
            return False


__all__ = [
    "AdbAuthError",
    "AdbConnectionError",
    "AdbError",
    "AdbTimeoutError",
    "AndroidTvAdbClient",
]
