"""Bluetooth accessory pairing and connection mixin for AndroidTvAdbCoordinator."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..const import KEY_BACK, KEY_DPAD_CENTER, KEY_DPAD_DOWN, KEY_DPAD_UP
from ..tv import (
    CMD_BLUETOOTH_SETTINGS,
    CMD_PAIR_BLUETOOTH,
    am_start_failed,
    bluetooth_device_slice_cmd,
)

_LOGGER = logging.getLogger(__name__)


class CoordinatorBluetoothMixin:
    """Mixin implementing Bluetooth device resolution and TV slice UI control."""

    def _resolve_bluetooth_device(self: Any, target: str, *, prefer_connected: bool = False) -> dict[str, Any] | None:
        """Resolve a paired Bluetooth device by MAC address, formatted label, or name."""
        devices: list[dict[str, Any]] = []
        if self.bluetooth_info and isinstance(self.bluetooth_info.get("devices"), list):
            devices = self.bluetooth_info["devices"]
        elif self.data and isinstance(self.data.get("bluetooth_devices"), list):
            devices = self.data["bluetooth_devices"]

        cleaned = target.strip()
        if not cleaned:
            return None
        upper = cleaned.upper()
        lower = cleaned.lower()

        # 1. Exact MAC match or "Name (MAC)" / "Name (XX:XX)" suffix match
        for dev in devices:
            addr = str(dev.get("address", "")).upper()
            name = str(dev.get("name", ""))
            short_mac = addr[-5:] if len(addr) >= 5 else addr
            if (
                addr == upper
                or lower == f"{name} ({addr})".lower()
                or lower == f"{name} ({short_mac})".lower()
                or (len(upper) >= 5 and upper.endswith((f"({addr})", f"({short_mac})")))
            ):
                return dev

        # 2. Match by device friendly name (case-insensitive)
        matches = [d for d in devices if str(d.get("name", "")).lower() == lower]
        if not matches:
            matches = [d for d in devices if lower in str(d.get("name", "")).lower()]
        if matches:
            if prefer_connected:
                connected_matches = [d for d in matches if d.get("connected")]
                if connected_matches:
                    return connected_matches[-1]
            audio_matches = [d for d in matches if d.get("type") == "audio"]
            if audio_matches:
                return audio_matches[-1]
            return matches[-1]

        # 3. Raw MAC address fallback even if not yet cached in bluetooth_info
        if len(upper) == 17 and upper.count(":") == 5:
            return {"address": upper, "name": "", "type": "audio", "connected": False}

        return None

    async def async_pair_bluetooth(self: Any) -> None:
        """Open the Android TV Bluetooth accessory pairing screen."""
        res = await self._async_shell(CMD_PAIR_BLUETOOTH, timeout=5.0)
        if am_start_failed(res):
            await self._async_shell(CMD_BLUETOOTH_SETTINGS, timeout=5.0)

    async def async_connect_bluetooth(self: Any, target: str) -> None:
        """Connect a paired Bluetooth audio/accessory device via the Android TV slice UI."""
        dev = self._resolve_bluetooth_device(target, prefer_connected=False)
        if not dev:
            _LOGGER.warning("Bluetooth device '%s' not found in paired devices on %s", target, self.host)
            return

        address = str(dev.get("address", "")).upper()
        name = str(dev.get("name", ""))
        cmd = bluetooth_device_slice_cmd(address, name)
        await self._async_shell(cmd, timeout=5.0)
        await asyncio.sleep(0.8)
        # Row 0 on a disconnected device slice is "Connect" -> opens Yes/No dialog with "Yes" focused
        await self.async_send_key(KEY_DPAD_CENTER)
        await asyncio.sleep(0.5)
        await self.async_send_key(KEY_DPAD_CENTER)
        await asyncio.sleep(0.5)
        await self.async_send_key(KEY_BACK)
        await asyncio.sleep(0.8)
        await self._async_update_health()
        await self.async_request_refresh()

    async def async_disconnect_bluetooth(self: Any, target: str) -> None:
        """Disconnect a connected Bluetooth device via the Android TV slice UI."""
        dev = self._resolve_bluetooth_device(target, prefer_connected=True)
        if not dev:
            _LOGGER.warning("Bluetooth device '%s' not found in paired devices on %s", target, self.host)
            return

        address = str(dev.get("address", "")).upper()
        name = str(dev.get("name", ""))
        cmd = bluetooth_device_slice_cmd(address, name)
        await self._async_shell(cmd, timeout=5.0)
        await asyncio.sleep(0.8)
        # Connected audio devices have Row 0 = "Use for audio" toggle and Row 1 = "Disconnect"
        if dev.get("type", "audio") == "audio":
            await self.async_send_key(KEY_DPAD_DOWN)
            await asyncio.sleep(0.25)
        # Activate "Disconnect" -> opens Yes/No confirmation dialog with "No" (index 1) focused
        await self.async_send_key(KEY_DPAD_CENTER)
        await asyncio.sleep(0.5)
        await self.async_send_key(KEY_DPAD_UP)
        await asyncio.sleep(0.2)
        await self.async_send_key(KEY_DPAD_CENTER)
        await asyncio.sleep(0.5)
        await self.async_send_key(KEY_BACK)
        await asyncio.sleep(0.8)
        await self._async_update_health()
        await self.async_request_refresh()
