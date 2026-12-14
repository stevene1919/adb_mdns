"""Fast-tier state update polling mixin for AndroidTvAdbCoordinator."""

from __future__ import annotations

import logging
import time
from typing import Any, cast

from homeassistant.components.media_player import MediaPlayerState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_HEALTH_INTERVAL,
    CONF_PORT,
    CONF_SCREENCAP_INTERVAL,
    CONF_STATE_DETECTION_RULES,
    DEFAULT_HEALTH_INTERVAL,
    DEFAULT_SCREENCAP_INTERVAL,
    get_entry_option,
)
from ..core import AdbAuthError, AdbConnectionError, AdbTimeoutError
from ..tv import (
    CMD_POWER_CHECK,
    PLAYBACK_BUFFERING,
    PLAYBACK_FAST_FORWARDING,
    PLAYBACK_NONE,
    PLAYBACK_PAUSED,
    PLAYBACK_PLAYING,
    PLAYBACK_REWINDING,
    PLAYBACK_STOPPED,
    app_name,
    build_status_poll_command,
    current_position,
    evaluate_state_detection_rules,
    is_launcher,
    parse_active_hdmi,
    parse_audio,
    parse_audio_playback_state,
    parse_awake,
    parse_foreground,
    parse_keyboard_text,
    parse_media_sessions,
    parse_uptime_ms,
    parse_wake_lock_size,
    pick_media_session,
    split_sections,
)

_LOGGER = logging.getLogger(__name__)


class CoordinatorPollerMixin:
    """Mixin implementing the fast-tier poll and coordinator state update."""

    _last_screencap_bytes: bytes | None
    _last_screencap_hash: str | None

    def _log_unavailable(self: Any, reason: str) -> None:
        """Log unavailability once at WARNING, then downgrade repeats to DEBUG."""
        if not self._unavailable_logged:
            _LOGGER.warning("Android TV %s is unavailable: %s", self.host, reason)
            self._unavailable_logged = True
        else:
            _LOGGER.debug("Android TV %s still unavailable: %s", self.host, reason)

    def _log_back_online(self: Any) -> None:
        """Log recovery once at INFO if the device was previously unavailable."""
        if self._unavailable_logged:
            _LOGGER.info("Android TV %s is back online", self.host)
            self._unavailable_logged = False

    async def _async_update_data(self: Any) -> dict[str, Any]:
        """Fetch current state of Android TV via fast ADB poll and periodic slow telemetry."""
        if not self.client.is_connected:
            if self.client.port <= 0:
                discovered = await self.async_discover_port()
                if discovered > 0:
                    self.client.update_port(discovered)
                    self.hass.config_entries.async_update_entry(
                        self.entry,
                        data={**self.entry.data, CONF_PORT: discovered},
                    )

            try:
                await self.client.connect(timeout=6.0)
            except AdbConnectionError as err:
                discovered = await self.async_discover_port()
                if discovered > 0 and discovered != self.client.port:
                    _LOGGER.info("Re-trying connection to %s on discovered TLS port %s", self.host, discovered)
                    self.client.update_port(discovered)
                    self.hass.config_entries.async_update_entry(
                        self.entry,
                        data={**self.entry.data, CONF_PORT: discovered},
                    )
                    try:
                        await self.client.connect(timeout=6.0)
                    except Exception as retry_err:
                        self._log_unavailable(f"unreachable at {self.host}:{discovered}")
                        raise UpdateFailed(f"Device offline or unreachable at {self.host}:{discovered}") from retry_err
                else:
                    self._log_unavailable(f"unreachable at {self.host}:{self.client.port}")
                    raise UpdateFailed(f"Device offline or unreachable at {self.host}:{self.client.port}") from err
            except AdbAuthError as err:
                raise ConfigEntryAuthFailed(
                    "Device rejected connection: pairing may have been revoked or expired"
                ) from err

        # Deferred device properties check (rate-limited to avoid repeating on every poll)
        if not self.device_properties.get("sw_version") or not self.device_properties.get("model"):
            now_props = time.time()
            if (now_props - self._last_props_attempt_time) >= 300.0:
                self._last_props_attempt_time = now_props
                await self.async_fetch_device_properties()

        data: dict[str, Any] = self._default_poll_data()

        try:
            poll_cmd = build_status_poll_command(is_tv=self.is_tv_panel)
            output = await self.client.shell(poll_cmd, timeout=7.5)
            sections = split_sections(output)

            # 1. Power / Wakefulness / Screen state
            pwr_str = sections.get("POWER", output)
            data["wake_lock_size"] = parse_wake_lock_size(pwr_str)
            is_awake = parse_awake(pwr_str)
            if is_awake is None:
                try:
                    retry_pwr = await self.client.shell(CMD_POWER_CHECK, timeout=3.0)
                    is_awake = parse_awake(retry_pwr)
                except Exception as retry_err:
                    _LOGGER.debug("Power check retry failed on %s: %s", self.host, retry_err)
            if is_awake is False or (is_awake is None and self._last_state == MediaPlayerState.OFF):
                data["is_on"] = False
                data["state"] = MediaPlayerState.OFF
                self._last_state = MediaPlayerState.OFF
                self._consecutive_timeouts = 0
                self._log_back_online()
                return cast(dict[str, Any], self._merge_cached_telemetry(data))

            data["is_on"] = True
            data["state"] = MediaPlayerState.IDLE

            # 2. Foreground Activity
            act_str = sections.get("ACT", output)
            win_str = sections.get("WIN", output)
            current_app = parse_foreground(act_str, win_str)
            if current_app:
                data["current_app"] = current_app
                data["app_name"] = app_name(current_app)

            # 3. MediaSession PlaybackState & Metadata
            media_str = sections.get("MEDIA", output)
            uptime_str = sections.get("UPTIME", "")
            uptime_ms = parse_uptime_ms(uptime_str)

            sessions = parse_media_sessions(media_str)
            chosen_session = pick_media_session(sessions, current_app)
            self.active_media_session = chosen_session

            if chosen_session:
                data["media_session_state"] = chosen_session.state
                if chosen_session.state in (PLAYBACK_PLAYING, PLAYBACK_FAST_FORWARDING, PLAYBACK_REWINDING):
                    data["state"] = MediaPlayerState.PLAYING
                elif chosen_session.state == PLAYBACK_PAUSED:
                    data["state"] = MediaPlayerState.PAUSED
                elif chosen_session.state == PLAYBACK_BUFFERING:
                    data["state"] = MediaPlayerState.BUFFERING
                elif chosen_session.state in (PLAYBACK_STOPPED, PLAYBACK_NONE):
                    data["state"] = MediaPlayerState.IDLE

                if chosen_session.state in (
                    PLAYBACK_PLAYING,
                    PLAYBACK_PAUSED,
                    PLAYBACK_BUFFERING,
                    PLAYBACK_FAST_FORWARDING,
                    PLAYBACK_REWINDING,
                ):
                    data["media_title"] = chosen_session.title
                    data["media_artist"] = chosen_session.artist
                    data["media_album"] = chosen_session.album
                    data["media_actions"] = chosen_session.actions

                    pos = current_position(chosen_session, uptime_ms)
                    if pos is not None:
                        data["media_position"] = round(pos)
                        data["media_position_updated_at"] = dt_util.utcnow()
                        self.media_position = data["media_position"]
                        self.media_position_updated_at = data["media_position_updated_at"]

            # Fallback to dumpsys audio playback state when MediaSession is idle/missing
            audio_playback = parse_audio_playback_state(sections.get("AUDIO_STATE", ""))
            data["audio_state"] = audio_playback

            raw_rules = get_entry_option(self.entry, CONF_STATE_DETECTION_RULES, None)
            custom_state = evaluate_state_detection_rules(
                raw_rules,
                current_app,
                media_session_state=data.get("media_session_state"),
                wake_lock_size=data.get("wake_lock_size"),
                audio_state=audio_playback,
            )
            if custom_state is not None:
                data["state"] = {
                    "off": MediaPlayerState.OFF,
                    "idle": MediaPlayerState.IDLE,
                    "standby": MediaPlayerState.IDLE,
                    "playing": MediaPlayerState.PLAYING,
                    "paused": MediaPlayerState.PAUSED,
                }[custom_state]
            else:
                if data["state"] == MediaPlayerState.IDLE and not is_launcher(current_app):
                    if audio_playback == "playing":
                        data["state"] = MediaPlayerState.PLAYING
                    elif audio_playback == "paused":
                        data["state"] = MediaPlayerState.PAUSED

                # Launcher is IDLE
                if is_launcher(current_app) and data["state"] != MediaPlayerState.PLAYING:
                    data["state"] = MediaPlayerState.IDLE

            # 4. Stream Music Volume & Mute
            audio_str = sections.get("AUDIO", output)
            self.audio_state = parse_audio(audio_str)
            if self.audio_state.max_volume:
                self.max_volume = float(self.audio_state.max_volume)
            if self.audio_state.muted is not None:
                data["is_volume_muted"] = self.audio_state.muted
            if self.audio_state.volume is not None:
                data["volume_level"] = min(1.0, max(0.0, self.audio_state.volume / self.max_volume))
            data["audio_output"] = self.audio_state.output_name

            # 5. Active HDMI Input
            tvin_str = sections.get("TVIN", "")
            hdmi_port = parse_active_hdmi(tvin_str)
            if hdmi_port is not None:
                data["hdmi_input"] = f"HDMI {hdmi_port}"

            # 6. Keyboard / Text field detection
            ime_str = sections.get("IME", "")
            data["keyboard_active"] = parse_keyboard_text(ime_str) if ime_str else False
            self.keyboard_active = data["keyboard_active"]

            now = time.time()
            # 7. Slow-tier Telemetry poll (scheduled in background so fast poll stays sub-second)
            raw_h = get_entry_option(self.entry, CONF_HEALTH_INTERVAL, DEFAULT_HEALTH_INTERVAL)
            try:
                health_interval = float(raw_h)
            except (ValueError, TypeError):
                health_interval = float(DEFAULT_HEALTH_INTERVAL)
            if (now - self._last_health_time) >= health_interval:
                self.async_schedule_health_update()

            self._merge_cached_telemetry(data)

            # 8. Installed apps refresh (every 10 minutes, background)
            if (not self.installed_apps or (now - self._last_installed_apps_time) >= 600.0) and data["is_on"]:
                self.async_schedule_installed_apps_refresh()

            # 9. Screencap (configured interval, 0 to disable, background)
            raw_sc = get_entry_option(self.entry, CONF_SCREENCAP_INTERVAL, DEFAULT_SCREENCAP_INTERVAL)
            try:
                screencap_interval = float(raw_sc)
            except (ValueError, TypeError):
                screencap_interval = float(DEFAULT_SCREENCAP_INTERVAL)
            if screencap_interval <= 0:
                self._last_screencap_bytes = None
                self._last_screencap_hash = None
                data["screencap_bytes"] = None
                data["screencap_hash"] = None
            elif data["is_on"]:
                app_changed = current_app != self._last_app
                time_due = (now - self._last_screencap_time) >= float(screencap_interval)
                if app_changed or time_due:
                    self.async_schedule_screencap()

            self._last_app = current_app
            self._last_state = data["state"]
            self._consecutive_timeouts = 0
            self._log_back_online()
            return data

        except AdbTimeoutError as err:
            self._consecutive_timeouts += 1
            self._log_unavailable(f"timeout polling status ({self._consecutive_timeouts} consecutive): {err}")
            if self._consecutive_timeouts >= 3:
                _LOGGER.warning(
                    "Disconnecting stale ADB session to %s after %d consecutive timeouts",
                    self.host,
                    self._consecutive_timeouts,
                )
                self._consecutive_timeouts = 0
                await self.client.disconnect()
            raise UpdateFailed(f"Timeout communicating with {self.host}") from err
        except Exception as err:
            self._log_unavailable(f"ADB polling failed: {err}")
            await self.client.disconnect()
            raise UpdateFailed(f"ADB polling failed: {err}") from err
