"""Action and control mixin for AndroidTvAdbCoordinator."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from typing import Any

from homeassistant.components.media_player import MediaPlayerState
from homeassistant.exceptions import HomeAssistantError

from ..const import (
    CONF_APPS,
    CONF_ENABLE_WOL,
    CONF_MAC,
    CONF_TURN_OFF_COMMAND,
    CONF_TURN_ON_COMMAND,
    CONF_VOLUME_STEP_FALLBACK,
    DEFAULT_ENABLE_WOL,
    DEFAULT_VOLUME_STEP_FALLBACK,
    DOMAIN,
    KEY_VOLUME_MUTE,
    get_entry_option,
)
from ..core import AdbAuthError, AdbConnectionError, AdbError, AdbTimeoutError, async_send_magic_packet
from ..tv import (
    CMD_AUDIO_MUTED,
    CMD_START_SCREENSAVER,
    CMD_TRIM_CACHES,
    CMD_VOLUME_GET,
    KEY_SLEEP,
    KEY_WAKEUP,
    TvInput,
    am_start_failed,
    app_name,
    close_task,
    force_stop,
    input_passthrough_uri,
    input_text,
    is_launcher,
    monkey_launch,
    parse_audio,
    parse_volume_get,
    resolve_app,
    resolve_key,
    resolve_launch_activity,
    search,
    settings_put,
    start_component,
    strip_adb_shell_prefix,
    valid_input_id,
    view_uri,
    volume_set,
)

_LOGGER = logging.getLogger(__name__)


class CoordinatorActionsMixin:
    """Mixin implementing command and control actions on Android TV."""

    async def _async_shell(self: Any, command: str, *, timeout: float = 5.0) -> str:
        """Execute an ADB shell command with disconnect recovery and HA error translation."""
        try:
            return str(await self.client.shell(command, timeout=timeout))
        except AdbAuthError as err:
            if hasattr(self.entry, "async_start_reauth"):
                self.entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                f"ADB authentication rejected by {self.host}",
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"host": str(self.host)},
            ) from err
        except (AdbConnectionError, AdbTimeoutError, AdbError) as err:
            if hasattr(self.client, "disconnect"):
                await self.client.disconnect()
            raise HomeAssistantError(
                f"Failed to send ADB command to {self.host}: {err}",
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"host": str(self.host), "error": str(err)},
            ) from err

    async def async_send_key(self: Any, keycode: int) -> None:
        """Send an input keyevent code to the TV."""
        await self._async_shell(f"input keyevent {keycode}", timeout=4.0)

    async def async_power_on(self: Any) -> None:
        """Wake up the TV using KEY_WAKEUP, custom command, and optional Wake-on-LAN."""
        if self.data:
            self.data["is_on"] = True
            self.data["state"] = MediaPlayerState.IDLE
            self.async_set_updated_data(self.data)
        wol_sent = False
        if self.entry.options.get(CONF_ENABLE_WOL, DEFAULT_ENABLE_WOL):
            mac = self.device_properties.get("mac") or self.entry.data.get(CONF_MAC)
            if mac:
                await async_send_magic_packet(mac)
                wol_sent = True

        turn_on_cmd = self.entry.options.get(CONF_TURN_ON_COMMAND)
        try:
            if turn_on_cmd:
                await self._async_shell(turn_on_cmd, timeout=5.0)
            else:
                await self.async_send_key(KEY_WAKEUP)
        except HomeAssistantError:
            if not wol_sent:
                raise
            _LOGGER.debug(
                "Wake-on-LAN sent to %s; ADB wake command skipped while network stack wakes up",
                self.host,
            )
        await asyncio.sleep(0.5)
        await self.async_request_refresh()

    async def async_power_off(self: Any) -> None:
        """Put the TV to sleep using KEY_SLEEP or custom command."""
        if self.data:
            self.data["is_on"] = False
            self.data["state"] = MediaPlayerState.OFF
            self.async_set_updated_data(self.data)

        turn_off_cmd = self.entry.options.get(CONF_TURN_OFF_COMMAND)
        if turn_off_cmd:
            await self._async_shell(turn_off_cmd, timeout=5.0)
        else:
            await self.async_send_key(KEY_SLEEP)
        await asyncio.sleep(0.5)
        await self.async_request_refresh()

    async def async_set_volume_level(self: Any, volume: float) -> None:
        """Set relative volume level (0.0 to 1.0) with HDMI-CEC fallback."""
        abs_vol = round(volume * self.max_volume)
        cmd = volume_set(abs_vol)
        await self._async_shell(cmd, timeout=4.0)

        # Fallback check for TVs ignoring media_session volume --set
        if self.entry.options.get(CONF_VOLUME_STEP_FALLBACK, DEFAULT_VOLUME_STEP_FALLBACK):
            try:
                check_out = await self._async_shell(CMD_VOLUME_GET, timeout=2.5)
                vol_info = parse_volume_get(check_out)
                if vol_info and vol_info[0] != abs_vol:
                    delta = abs_vol - vol_info[0]
                    key = 24 if delta > 0 else 25  # VOLUME_UP / VOLUME_DOWN
                    for _ in range(abs(delta)):
                        await self.async_send_key(key)
                        await asyncio.sleep(0.05)
            except Exception as err:
                _LOGGER.debug("Volume fallback check failed on %s: %s", self.host, err)

        await self.async_request_refresh()

    async def async_mute_volume(self: Any, mute: bool) -> None:
        """Idempotently set volume mute state by checking live audio state first."""
        out = await self._async_shell(CMD_AUDIO_MUTED, timeout=3.0)
        live_muted = parse_audio(out).muted
        if live_muted is None:
            live_muted = self.audio_state.muted
        if live_muted is not None and live_muted == mute:
            return

        await self.async_send_key(KEY_VOLUME_MUTE)
        self.audio_state.muted = mute
        if self.data is not None:
            self.data["is_volume_muted"] = mute
        await self.async_request_refresh()

    async def async_launch_app(self: Any, package_or_name: str, url: str | None = None) -> None:
        """Launch an app package or deep link on the TV."""
        raw_apps = get_entry_option(self.entry, CONF_APPS, {})
        custom_apps = dict(raw_apps) if isinstance(raw_apps, Mapping) else {}
        pkg = resolve_app(package_or_name, self.installed_apps, custom_apps) or package_or_name

        # Optimistic update for immediate UI feedback
        if self.data:
            self.data["current_app"] = pkg
            self.data["app_name"] = app_name(pkg, custom_apps)
            self.data["state"] = MediaPlayerState.PLAYING if not is_launcher(pkg) else MediaPlayerState.IDLE
            self.async_set_updated_data(self.data)

        if url:
            cmd = view_uri(url, package=pkg)
            await self._async_shell(cmd, timeout=5.0)
        else:
            launched = False
            cached = self._launch_component_cache.get(pkg)
            if cached:
                res = await self._async_shell(start_component(cached), timeout=5.0)
                if not am_start_failed(res):
                    launched = True

            if not launched:
                try:
                    resolve_cmd = resolve_launch_activity(pkg)
                    out = await self._async_shell(resolve_cmd, timeout=4.0)
                    components = [line.strip() for line in out.splitlines() if "/" in line.strip()]
                    if components:
                        comp = components[0]
                        launch_cmd = start_component(comp)
                        res = await self._async_shell(launch_cmd, timeout=5.0)
                        if not am_start_failed(res):
                            self._launch_component_cache[pkg] = comp
                            launched = True
                except HomeAssistantError:
                    raise
                except Exception:
                    pass

            if not launched:
                # Fallback to monkey
                await self._async_shell(monkey_launch(pkg), timeout=5.0)

        await asyncio.sleep(0.5)
        await self.async_request_refresh()

    async def async_stop_app(self: Any, package_or_name: str) -> None:
        """Force-stop an app package and remove its recents stack."""
        pkg = resolve_app(package_or_name, self.installed_apps) or package_or_name
        # Find matching task in recents if present
        for task in self.open_app_tasks:
            if task.package == pkg:
                await self._async_shell(close_task(task.task_id), timeout=3.0)
        await self._async_shell(force_stop(pkg), timeout=4.0)
        await asyncio.sleep(0.5)
        await self.async_request_refresh()

    async def async_select_input(self: Any, input_id_or_label: str) -> None:
        """Select a hardware input via passthrough URI or keycode fallback."""
        target_input: TvInput | None = None
        for inp in self.inputs:
            if inp.id == input_id_or_label or inp.label.lower() == input_id_or_label.lower():
                target_input = inp
                break

        if target_input:
            if target_input.kind == "tuner":
                await self.async_send_key(170)  # KEY_TV
            elif valid_input_id(target_input.id):
                uri = input_passthrough_uri(target_input.id)
                res = await self._async_shell(view_uri(uri), timeout=5.0)
                if am_start_failed(res) and target_input.key > 0:
                    await self.async_send_key(target_input.key)
            elif target_input.key > 0:
                await self.async_send_key(target_input.key)
        else:
            # Fallback to key alias or direct URI
            if valid_input_id(input_id_or_label):
                uri = input_passthrough_uri(input_id_or_label)
                await self._async_shell(view_uri(uri), timeout=5.0)

        await asyncio.sleep(0.8)
        await self.async_request_refresh()

    async def async_send_text(self: Any, text: str, submit: bool = False) -> None:
        """Type text into focused TV text field and optionally hit enter."""
        cmd = input_text(text)
        await self._async_shell(cmd, timeout=5.0)
        if submit:
            await asyncio.sleep(0.1)
            await self.async_send_key(66)  # KEY_ENTER

    async def async_search(self: Any, query: str, target: str = "global") -> None:
        """Search Android TV globally or on YouTube."""
        cmd = search(query, target)
        await self._async_shell(cmd, timeout=5.0)

    async def async_trim_caches(self: Any) -> str:
        """Trim app caches to reclaim storage."""
        out = await self._async_shell(CMD_TRIM_CACHES, timeout=12.0)
        await self.async_request_refresh()
        return str(out.strip())

    async def async_start_screensaver(self: Any) -> None:
        """Trigger daydream screensaver."""
        await self._async_shell(CMD_START_SCREENSAVER, timeout=5.0)

    async def async_set_setting(self: Any, namespace: str, key: str, value: Any) -> None:
        """Update an Android global/secure/system setting."""
        cmd = settings_put(namespace, key, value)
        await self._async_shell(cmd, timeout=4.0)
        self.settings[key] = str(value)
        await self.async_request_refresh()

    async def async_run_command(self: Any, command: str) -> str:
        """Run an arbitrary ADB command, named key, or GET_PROPERTIES diagnostic."""
        cleaned = strip_adb_shell_prefix(command)
        if cleaned == "GET_PROPERTIES":
            cur = self.data or {}
            payload = {
                "current_app": cur.get("current_app"),
                "state": str(cur.get("state")) if cur.get("state") is not None else None,
                "media_session_state": cur.get("media_session_state"),
                "audio_state": cur.get("audio_state"),
                "hdmi_input": cur.get("hdmi_input"),
                "volume_level": cur.get("volume_level"),
                "is_volume_muted": cur.get("is_volume_muted"),
                "wake_lock_size": cur.get("wake_lock_size"),
                "wake_locks": cur.get("wake_locks", []),
                "device_properties": dict(self.device_properties),
            }
            res = json.dumps(payload, indent=2, default=str)
        elif (code := resolve_key(cleaned)) is not None:
            await self.async_send_key(code)
            res = f"Sent keyevent {code} ({cleaned})"
        else:
            res = await self._async_shell(cleaned, timeout=12.0)

        self.last_adb_response = res.strip() if res else None
        if self.data is not None:
            self.async_set_updated_data({**self.data, "adb_response": self.last_adb_response})
        return res

    async def async_reboot(self: Any) -> None:
        """Reboot the Android TV."""
        _LOGGER.info("Sending reboot command to Android TV %s", self.host)
        await self._async_shell("reboot", timeout=5.0)

    async def async_screencap(self: Any) -> bytes:
        """Take a PNG screen capture using exec: service to prevent CRLF corruption."""
        return bytes(await self.client.exec_raw("screencap -p", timeout=10.0))
