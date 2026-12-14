"""In-memory FakeAndroidTv simulator and FakeAdbClient for end-to-end journey tests."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from custom_components.adb_mdns.core.exceptions import AdbAuthError, AdbConnectionError, AdbTimeoutError


@dataclass
class FakeAndroidTv:
    """Stateful in-memory Android TV / Google TV simulator."""

    host: str = "192.168.50.10"
    port: int = 42000
    serialno: str = "18031HFDD3DFD9"
    model: str = "Chromecast"
    manufacturer: str = "Google"
    sw_version: str = "14"
    mac: str = "20:1f:3b:28:56:48"
    hdmi_device_type: str = "4"
    is_awake: bool = True
    current_app: str = "com.google.android.apps.tv.launcherx"
    playback_state: int = 0
    media_title: str = ""
    media_position_ms: int = 0
    volume: int = 10
    max_volume: int = 15
    muted: bool = False
    wake_lock_size: int = 0
    temperature_c: float = 44.5
    installed_apps: list[str] = field(
        default_factory=lambda: [
            "com.netflix.ninja",
            "com.google.android.youtube.tv",
            "com.plexapp.android",
        ]
    )
    bluetooth_devices: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"address": "DC:2C:26:07:19:0D", "name": "Sofabaton 3B91", "connected": True, "type": "input"},
            {"address": "04:00:6E:D1:CF:17", "name": "Pixel Buds Pro 2", "connected": False, "type": "audio"},
        ]
    )
    files: dict[str, bytes] = field(default_factory=dict)
    offline: bool = False
    reject_auth: bool = False
    timeout_remaining: int = 0
    shell_log: list[str] = field(default_factory=list)

    def render_properties(self) -> str:
        return (
            "##PROPS\n"
            f"NAME=Bedroom {self.model}\n"
            f"MFG={self.manufacturer}\n"
            f"MODEL={self.model}\n"
            f"VER={self.sw_version}\n"
            "SDK=34\n"
            f"SERIAL={self.serialno}\n"
            "BUILD=UTTC.241218.001\n"
            f"HDMI_TYPE={self.hdmi_device_type}\n"
            "##LINK\n"
            f"2: wlan0: <BROADCAST,MULTICAST,UP> link/ether {self.mac}\n"
            "##ADDR\n"
            f"2: wlan0    inet {self.host}/24\n"
            "##WIFI_MAC\n"
            f"wifi_sta_factory_mac_address={self.mac}\n"
        )

    def render_status_poll(self) -> str:
        wake = "Awake" if self.is_awake else "Asleep"
        muted = "true" if self.muted else "false"
        media_block = ""
        if self.playback_state > 0:
            media_block = (
                f"  package={self.current_app}\n"
                "  active=true\n"
                f"  state=PlaybackState {{state={self.playback_state}, position={self.media_position_ms}, "
                "speed=1.0, updated=100000, actions=517}\n"
                f"  metadata: size=2, description={self.media_title or 'Title'}, Artist\n"
            )
        return (
            f"##POWER\n  mWakefulness={wake}\nWake Locks: size={self.wake_lock_size}\n"
            f"##ACT\ntopResumedActivity: ActivityRecord{{1 u0 {self.current_app}/.Main}}\n"
            f"##MEDIA\n{media_block}"
            f"##AUDIO\n   Muted: {muted}\n   Max: {self.max_volume}\n   Devices: hdmi\n   hdmi: {self.volume}\n"
            "##IME\n"
            "##UPTIME\n105.0 1.0\n"
        )

    def render_health(self) -> str:
        bonded = "\n".join(f"    {d['address']} [ DUAL ] {d['name']}" for d in self.bluetooth_devices)
        policies = "\n".join(
            f"    XX:XX:XX:XX:{d['address'][-5:]} last_active_time=1 {{profile connection policy("
            f"{'A2DP=100' if d['type'] == 'audio' else 'HID_HOST=100'})}}"
            for d in self.bluetooth_devices
        )
        active = next(
            (
                f"  mActiveDevice: {d['address']}"
                for d in self.bluetooth_devices
                if d["type"] == "audio" and d["connected"]
            ),
            "  mActiveDevice: null",
        )
        return (
            "##MEM\nMemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n"
            "##DISK\n500000 1000000 4096\n"
            "##CPU\ncpu 100 10 20 870 0 0 0 0\n"
            f"##THERMAL\nThermal Status: 0\nTemperature{{mValue={self.temperature_c}, mType=13, mName=SoC}}\n"
            "##ZONES\n"
            "##PWR\nmLastGlobalWakeReason=POWER_BUTTON\n"
            f"##BT\n  enabled: true\n  Bonded devices:\n{bonded}\n\n{policies}\n{active}\n"
            "##BTIN\n"
            f"##RECENTS\n* Recent #1: Task{{1 #1 type=standard A={self.current_app}}}\n"
            "##SETTINGS\nwindow_animation_scale=1\nscreensaver_enabled=1\nhdmi_control_auto_device_off_enabled=0\n"
            "##INPUTS\n"
        )


class FakeAdbClient:
    """In-memory async ADB client backed by a FakeAndroidTv."""

    def __init__(self, tv: FakeAndroidTv) -> None:
        self.tv = tv
        self.host = tv.host
        self.port = tv.port
        self.is_connected = False
        self.last_heard = 0.0

    def update_port(self, port: int) -> None:
        self.port = port

    async def connect(self, timeout: float = 10.0) -> None:
        if self.tv.reject_auth:
            raise AdbAuthError("Device rejected connection: not paired with this key")
        if self.tv.offline or self.port != self.tv.port or self.host != self.tv.host:
            raise AdbConnectionError(f"Unreachable at {self.host}:{self.port}")
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False

    async def shell(self, command: str, timeout: float = 10.0) -> str:
        self.tv.shell_log.append(command)
        if self.tv.reject_auth:
            raise AdbAuthError("rejected")
        if self.tv.timeout_remaining > 0:
            self.tv.timeout_remaining -= 1
            raise AdbTimeoutError("timed out")
        if self.tv.offline:
            raise AdbConnectionError("offline")

        if "##PROPS" in command:
            return self.tv.render_properties()
        if "##POWER" in command and "##UPTIME" in command:
            return self.tv.render_status_poll()
        if "##MEM" in command and "##BT" in command:
            return self.tv.render_health()
        if "STREAM_MUSIC" in command:
            return f"   Muted: {'true' if self.tv.muted else 'false'}\n"
        if command.startswith("pm list packages"):
            return "\n".join(f"package:{p}" for p in self.tv.installed_apps)
        if command.startswith("input keyevent "):
            code = int(command.split()[-1])
            if code == 224:
                self.tv.is_awake = True
            elif code == 223:
                self.tv.is_awake = False
            elif code == 164:
                self.tv.muted = not self.tv.muted
            elif code == 24:
                self.tv.volume = min(self.tv.max_volume, self.tv.volume + 1)
            elif code == 25:
                self.tv.volume = max(0, self.tv.volume - 1)
            return ""
        if "resolve-activity" in command:
            m = re.search(r"LEANBACK_LAUNCHER\s+(\S+)", command)
            pkg = m.group(1).strip("'") if m else self.tv.current_app
            return f"{pkg}/.MainActivity\n"
        if command.startswith("am start -n "):
            comp = command[len("am start -n ") :].split()[0].strip("'")
            self.tv.current_app = comp.split("/")[0]
            return "Starting: Intent\n"
        if command.startswith("am force-stop "):
            self.tv.current_app = "com.google.android.apps.tv.launcherx"
            self.tv.playback_state = 0
            return ""
        if command.startswith("cmd media_session volume --stream 3 --set "):
            self.tv.volume = int(command.split("--set ")[1].split()[0])
            return ""
        if command.startswith("cmd media_session volume --stream 3 --get"):
            return f"volume is {self.tv.volume} in range [0..{self.tv.max_volume}]\n"
        return "ok\n"

    async def exec_raw(self, command: str, timeout: float = 12.0) -> bytes:
        return b""

    async def pull_bytes(self, device_path: str, timeout: float = 30.0) -> bytes:
        return self.tv.files[device_path]

    async def push_bytes(
        self, device_path: str, data: bytes, mode: int = 0o100644, mtime: int = 0, timeout: float = 30.0
    ) -> None:
        self.tv.files[device_path] = data
