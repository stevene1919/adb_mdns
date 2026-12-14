"""Lifecycle, initial background loading, and periodic health poll mixin."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import time
from collections.abc import Coroutine
from typing import Any

from homeassistant.components import zeroconf
from homeassistant.components.media_player import MediaPlayerState
from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser

from ..const import (
    CONF_ENABLE_CEC_NAMES,
    CONF_PORT,
    DEFAULT_ENABLE_CEC_NAMES,
)
from ..tv import (
    build_health_command,
    cpu_percent,
    open_apps,
    parse_bluetooth,
    parse_cpu_times,
    parse_kv,
    parse_meminfo,
    parse_power_reasons,
    parse_recents,
    parse_storage,
    parse_thermal,
    parse_tv_inputs,
    split_sections,
)
from .discovery import MDNS_CONNECT_TYPE

_LOGGER = logging.getLogger(__name__)


class CoordinatorLifecycleMixin:
    """Mixin implementing setup, unload, initial background loading, and health poll."""

    _browser: AsyncServiceBrowser | None
    _last_cpu_times: tuple[int, int] | None
    _last_screencap_hash: str | None
    _health_failed_logged: bool

    async def _async_initial_background_load(self: Any) -> None:
        """Asynchronously load device properties, installed apps, and initial health telemetry in background."""
        try:
            if not self.client.is_connected:
                await self.client.connect(timeout=6.0)
            if self.client.is_connected:
                await self.async_fetch_device_properties()
                await self.async_refresh_installed_apps()
                await self._async_update_health()
                await self.async_request_refresh()
        except Exception as err:
            _LOGGER.debug("Background initial load deferred for %s: %s", self.host, err)

    async def async_setup(self: Any) -> None:
        """Set up dynamic mDNS listener to track changing TLS connect ports and load device info."""
        if self.client.port <= 0:
            discovered = await self.async_discover_port()
            if discovered > 0:
                self.client.update_port(discovered)
                self.hass.config_entries.async_update_entry(
                    self.entry,
                    data={**self.entry.data, CONF_PORT: discovered},
                )

        try:
            if not self.client.is_connected:
                await self.client.connect(timeout=6.0)
            # Avoid delaying initial setup: defer slow queries (pm list, meminfo, screencap) to background
            now = time.time()
            self._last_health_time = now
            self._last_screencap_time = now
            self._initial_load_task = self._spawn_background_task(
                self._async_initial_background_load(),
                f"{self.entry.title}_initial_load",
            )
        except Exception as err:
            _LOGGER.debug("Initial setup connection deferred: %s", err)

        try:
            zc_mod: Any = zeroconf
            aiozc = zc_mod.async_get_async_zeroconf(self.hass)
            if inspect.isawaitable(aiozc):
                aiozc = await aiozc
            if not aiozc or not getattr(aiozc, "zeroconf", None):
                return

            def _schedule(s: str, n: str) -> None:
                self.hass.async_create_task(self._handle_zeroconf_update(aiozc, s, n))

            def service_updated(*args: Any, **kwargs: Any) -> None:
                state_change = kwargs.get("state_change") or (args[3] if len(args) > 3 else None)
                if state_change == ServiceStateChange.Removed:
                    return
                st = kwargs.get("service_type") or (args[1] if len(args) > 1 else "")
                nm = kwargs.get("name") or (args[2] if len(args) > 2 else "")
                if st and nm:
                    self.hass.loop.call_soon_threadsafe(_schedule, str(st), str(nm))

            self._browser = AsyncServiceBrowser(
                aiozc.zeroconf,
                [MDNS_CONNECT_TYPE],
                handlers=[service_updated],
            )
            _LOGGER.debug("Dynamic mDNS tracker active for Android TV %s", self.host)
        except Exception as err:
            _LOGGER.debug("Could not attach zeroconf listener: %s", err)

    def _spawn_background_task(
        self: Any,
        coro: Coroutine[Any, Any, Any],
        name: str,
    ) -> asyncio.Task[Any] | None:
        """Spawn a tracked background task, closing unscheduled mock coroutines."""
        if hasattr(self.entry, "async_create_background_task"):
            task = self.entry.async_create_background_task(self.hass, coro, name=name)
        elif hasattr(self.hass, "async_create_task"):
            task = self.hass.async_create_task(coro)
        else:
            task = asyncio.create_task(coro, name=name)
        if isinstance(task, asyncio.Task):
            return task
        coro.close()
        return None

    async def async_unload(self: Any) -> None:
        """Cancel background tasks, browser, and disconnect client."""
        for attr in ("_initial_load_task", "_health_task", "_apps_task", "_screencap_task"):
            task = getattr(self, attr, None)
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            setattr(self, attr, None)

        if self._browser is not None:
            try:
                await self._browser.async_cancel()
            except Exception:
                pass
            self._browser = None
        await self.client.disconnect()

    def _default_poll_data(self: Any) -> dict[str, Any]:
        """Build the baseline fast-poll state dictionary."""
        data = dict.fromkeys(
            (
                "current_app",
                "app_name",
                "volume_level",
                "is_volume_muted",
                "hdmi_input",
                "media_title",
                "media_artist",
                "media_album",
                "media_position",
                "media_position_updated_at",
                "media_session_state",
                "audio_state",
                "audio_output",
                "temperature",
                "thermal_status",
                "memory_usage",
                "memory_available_mb",
                "storage_available_mb",
            )
        )
        data.update(
            {
                "state": MediaPlayerState.OFF,
                "is_on": False,
                "adb_response": self.last_adb_response,
                "running_apps": self.running_apps,
                "open_apps_count": len(self.running_apps),
                "keyboard_active": False,
                "screencap_bytes": self._last_screencap_bytes,
                "screencap_hash": self._last_screencap_hash,
                "media_actions": 0,
                "wake_lock_size": None,
                "cpu_load": self.cpu_load,
                "bluetooth_devices": [],
                "last_wake_reason": self.power_reasons.get("last_wake_reason"),
                "last_sleep_reason": self.power_reasons.get("last_sleep_reason"),
                "wake_locks": self.power_reasons.get("wake_locks", []),
                "settings": self.settings,
            }
        )
        return data

    def _merge_cached_telemetry(self: Any, data: dict[str, Any]) -> dict[str, Any]:
        """Populate data dict with cached slow-tier telemetry and screencap fields."""
        if self.thermal_state:
            data["temperature"] = self.thermal_state.max_temperature
            data["thermal_status"] = self.thermal_state.status
        if self.mem_info:
            total_kb, avail_kb = self.mem_info
            data["memory_available_mb"] = round(avail_kb / 1024, 1)
            if total_kb > 0:
                data["memory_usage"] = round(100.0 * (total_kb - avail_kb) / total_kb, 1)
        if self.storage_info:
            avail_bytes, _ = self.storage_info
            data["storage_available_mb"] = round(avail_bytes / (1024 * 1024), 1)
        data["cpu_load"] = self.cpu_load
        if self.bluetooth_info:
            data["bluetooth_devices"] = self.bluetooth_info.get("devices", [])
        data["running_apps"] = self.running_apps
        data["open_apps_count"] = len(self.running_apps)
        data["settings"] = self.settings
        data["last_wake_reason"] = self.power_reasons.get("last_wake_reason")
        data["last_sleep_reason"] = self.power_reasons.get("last_sleep_reason")
        data["wake_locks"] = self.power_reasons.get("wake_locks", [])
        data["screencap_bytes"] = self._last_screencap_bytes
        data["screencap_hash"] = self._last_screencap_hash
        return data

    def async_schedule_health_update(self: Any) -> None:
        """Schedule a single-flight background health telemetry poll."""
        if self._health_task and not self._health_task.done():
            return

        async def _runner() -> None:
            await self._async_update_health()
            if self.data is not None:
                self.async_set_updated_data(self._merge_cached_telemetry({**self.data}))

        self._health_task = self._spawn_background_task(_runner(), f"{self.entry.title}_health")

    def async_schedule_installed_apps_refresh(self: Any) -> None:
        """Schedule a single-flight background installed apps refresh."""
        if self._apps_task and not self._apps_task.done():
            return
        self._last_installed_apps_time = time.time()

        async def _runner() -> None:
            await self.async_refresh_installed_apps()

        self._apps_task = self._spawn_background_task(_runner(), f"{self.entry.title}_apps")

    def async_schedule_screencap(self: Any) -> None:
        """Schedule a single-flight background screencap without blocking fast polls."""
        if self._screencap_task and not self._screencap_task.done():
            return
        # Stamp attempt time immediately so DRM FLAG_SECURE failures do not retry every poll
        self._last_screencap_time = time.time()

        async def _runner() -> None:
            try:
                img_bytes = await self.async_screencap()
                if img_bytes and img_bytes.startswith(b"\x89PNG"):
                    self._last_screencap_bytes = img_bytes
                    self._last_screencap_hash = hashlib.sha256(img_bytes).hexdigest()[:16]
                    if self.data is not None:
                        self.async_set_updated_data(
                            {
                                **self.data,
                                "screencap_bytes": self._last_screencap_bytes,
                                "screencap_hash": self._last_screencap_hash,
                            }
                        )
            except Exception as err:
                _LOGGER.debug("Could not take screencap in background: %s", err)

        self._screencap_task = self._spawn_background_task(_runner(), f"{self.entry.title}_screencap")

    async def _async_update_health(self: Any) -> None:
        """Slow-tier telemetry and health poll."""
        enable_cec = self.entry.options.get(CONF_ENABLE_CEC_NAMES, DEFAULT_ENABLE_CEC_NAMES)
        cmd = build_health_command(include_inputs=True)
        try:
            out = await self.client.shell(cmd, timeout=9.0)
            sections = split_sections(out)

            # Memory
            if mem_str := sections.get("MEM"):
                self.mem_info = parse_meminfo(mem_str)

            # Disk / Storage
            if disk_str := sections.get("DISK"):
                self.storage_info = parse_storage(disk_str)

            # CPU times delta
            if cpu_str := sections.get("CPU"):
                cur_cpu = parse_cpu_times(cpu_str)
                if cur_cpu:
                    self.cpu_load = cpu_percent(self._last_cpu_times, cur_cpu)
                    self._last_cpu_times = cur_cpu

            # Thermal
            hal_str = sections.get("THERMAL", "")
            zones_str = sections.get("ZONES", "")
            self.thermal_state = parse_thermal(hal_str, zones_str)

            # Power reasons & wake locks
            if pwr_str := sections.get("PWR"):
                self.power_reasons = parse_power_reasons(pwr_str)

            # Bluetooth
            bt_str = sections.get("BT", "")
            btin_str = sections.get("BTIN", "")
            self.bluetooth_info = parse_bluetooth(bt_str, btin_str)

            # Recents
            if rec_str := sections.get("RECENTS"):
                self.open_app_tasks = parse_recents(rec_str)
                self.running_apps = open_apps(self.open_app_tasks)

            # Settings
            if set_str := sections.get("SETTINGS"):
                self.settings = parse_kv(set_str)

            # TV Inputs
            if inp_str := sections.get("INPUTS"):
                self.inputs = parse_tv_inputs(inp_str, with_cec=enable_cec)
        except Exception as err:
            if not self._health_failed_logged:
                self._health_failed_logged = True
                _LOGGER.warning(
                    "Health poll failed on %s: %s. Temperature, CPU load, memory, storage, "
                    "power reasons, Bluetooth, recents and settings will not update until it "
                    "succeeds",
                    self.host,
                    err,
                )
            else:
                _LOGGER.debug("Health poll still failing on %s: %s", self.host, err)
        else:
            if self._health_failed_logged:
                self._health_failed_logged = False
                _LOGGER.info("Health poll recovered on %s", self.host)
        finally:
            self._last_health_time = time.time()
