"""Tests for coordinator fast-poll isolation, screencap backoff, timeouts, and options."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from types import MappingProxyType
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.adb_mdns.const import (
    CONF_APPS,
    CONF_ENABLE_WOL,
    CONF_EXCLUDE_UNNAMED_APPS,
    CONF_HEALTH_INTERVAL,
    CONF_KEY_DELAY,
    CONF_KEY_REPEAT,
    CONF_MAC,
    CONF_SCAN_INTERVAL,
    CONF_SCREENCAP_INTERVAL,
    DEFAULT_SCREENCAP_INTERVAL,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.core import AdbAuthError, AdbConnectionError, AdbTimeoutError
from custom_components.adb_mdns.media_player import AndroidTvAdbMediaPlayer
from custom_components.adb_mdns.options_flow import AndroidTvAdbOptionsFlowHandler
from custom_components.adb_mdns.remote import AndroidTvAdbRemote
from custom_components.adb_mdns.tv import ThermalState


def _make_coord(options: dict | None = None) -> tuple[AndroidTvAdbCoordinator, MagicMock, MagicMock]:
    hass = MagicMock()
    hass.async_create_task = lambda coro: asyncio.create_task(coro)
    entry = MagicMock()
    entry.entry_id = "entry_resilience"
    entry.title = "Test TV"
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617}
    entry.options = options or {}
    entry.async_create_background_task = lambda _hass, coro, name=None: asyncio.create_task(coro, name=name)

    client = MagicMock()
    client.is_connected = True
    client.port = 33617
    client.disconnect = AsyncMock()
    client.exec_raw = AsyncMock(return_value=b"")

    coord = AndroidTvAdbCoordinator(hass, entry, client)
    coord.device_properties = {"model": "Chromecast", "sw_version": "14"}
    coord.async_set_updated_data = MagicMock()
    return coord, entry, client


@pytest.mark.anyio
async def test_fast_poll_schedules_slow_tasks_in_background() -> None:
    """Fast poll returns immediately without awaiting health, apps, or screencap inline."""
    coord, _entry, client = _make_coord({CONF_HEALTH_INTERVAL: 60, CONF_SCREENCAP_INTERVAL: 30})
    coord._last_health_time = 0.0
    coord._last_screencap_time = 0.0
    coord.installed_apps = []

    fast_output = (
        "##POWER\nmWakefulness=Awake\n"
        "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.google.android.youtube.tv/.Main}\n"
        "##MEDIA\n  package=com.google.android.youtube.tv\n  active=true\n"
        "  state=PlaybackState {state=3, position=5000, speed=1.0, updated=1000}\n"
        "##AUDIO\n   Muted: false\n   Max: 15\n   Devices: hdmi\n   hdmi: 10\n"
        "##UPTIME\n10.0 1.0\n"
    )
    client.shell = AsyncMock(return_value=fast_output)

    health_started = asyncio.Event()
    release_health = asyncio.Event()

    async def slow_health() -> None:
        health_started.set()
        await release_health.wait()

    coord._async_update_health = slow_health  # type: ignore[method-assign]
    coord.async_refresh_installed_apps = AsyncMock(return_value=["com.google.android.youtube.tv"])  # type: ignore[method-assign]

    data = await asyncio.wait_for(coord._async_update_data(), timeout=1.0)
    assert data["state"] == MediaPlayerState.PLAYING
    assert data["media_session_state"] == 3

    await asyncio.wait_for(health_started.wait(), timeout=1.0)
    release_health.set()
    await coord.async_unload()


@pytest.mark.anyio
async def test_drm_screencap_failure_stamps_time_and_does_not_retry_every_poll() -> None:
    """Failed/empty DRM screencap stamps _last_screencap_time and does not re-trigger on next poll."""
    coord, _entry, client = _make_coord({CONF_SCREENCAP_INTERVAL: 30})
    coord._last_health_time = time.time()
    coord.installed_apps = ["com.amazon.amazonvideo.livingroom"]
    coord._last_installed_apps_time = time.time()
    coord._last_app = "com.amazon.amazonvideo.livingroom"
    coord._last_screencap_time = 0.0

    fast_output = (
        "##POWER\nmWakefulness=Awake\n"
        "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.amazon.amazonvideo.livingroom/.Main}\n"
        "##MEDIA\n  package=com.amazon.amazonvideo.livingroom\n  active=true\n"
        "  state=PlaybackState {state=3, position=0}\n"
        "##AUDIO\n   Muted: false\n   Max: 15\n##UPTIME\n10.0 1.0\n"
    )
    client.shell = AsyncMock(return_value=fast_output)
    client.exec_raw = AsyncMock(return_value=b"")  # FLAG_SECURE empty capture

    await coord._async_update_data()
    if coord._screencap_task:
        await coord._screencap_task
    assert client.exec_raw.await_count == 1
    assert coord._last_screencap_time > 0

    # Second poll for same app within screencap_interval must NOT re-trigger screencap
    await coord._async_update_data()
    if coord._screencap_task:
        await coord._screencap_task
    assert client.exec_raw.await_count == 1


@pytest.mark.anyio
async def test_consecutive_timeouts_disconnect_stale_client() -> None:
    """Three consecutive AdbTimeoutError polls disconnect the client for fresh mDNS reconnect."""
    coord, _entry, client = _make_coord()
    client.shell = AsyncMock(side_effect=AdbTimeoutError("timed out"))

    for _ in range(2):
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()
        assert client.disconnect.await_count == 0

    with pytest.raises(UpdateFailed):
        await coord._async_update_data()
    assert client.disconnect.await_count == 1
    assert coord._consecutive_timeouts == 0


@pytest.mark.anyio
async def test_off_state_preserves_cached_diagnostic_telemetry() -> None:
    """When TV is asleep (OFF), cached health telemetry is preserved instead of cleared."""
    coord, entry, client = _make_coord()
    coord.thermal_state = ThermalState(status=0, temperatures={"SoC": 42.5})
    coord.mem_info = (2000, 1000)
    coord.cpu_load = 12.5
    client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Asleep\n")

    data = await coord._async_update_data()
    assert data["state"] == MediaPlayerState.OFF
    assert data["is_on"] is False
    assert data["temperature"] == 42.5
    assert data["memory_usage"] == 50.0
    assert data["cpu_load"] == 12.5

    coord.data = {**data, "media_session_state": 2}
    mp = AndroidTvAdbMediaPlayer(coord, entry)
    assert mp.extra_state_attributes["media_session_state"] == 2


@pytest.mark.anyio
async def test_options_flow_allows_one_second_scan_interval() -> None:
    """Options flow polling step accepts scan_interval=1s."""
    entry = MagicMock()
    entry.options = {}
    handler = AndroidTvAdbOptionsFlowHandler(entry)
    result = await handler.async_step_polling(
        {CONF_SCAN_INTERVAL: 1, CONF_HEALTH_INTERVAL: 60, CONF_SCREENCAP_INTERVAL: 0}
    )
    assert result["type"] == "create_entry"
    assert result["data"][CONF_SCAN_INTERVAL] == 1


@pytest.mark.anyio
async def test_media_controls_wait_briefly_before_refresh() -> None:
    """Media controls pause briefly before requesting refresh so Android state settles."""
    coord, entry, _client = _make_coord()
    coord.async_send_key = AsyncMock()
    coord.async_request_refresh = AsyncMock()
    mp = AndroidTvAdbMediaPlayer(coord, entry)

    with patch("custom_components.adb_mdns.media_player.controls.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        await mp.async_media_pause()
        coord.async_send_key.assert_awaited_once()
        mock_sleep.assert_awaited_once_with(0.3)
        coord.async_request_refresh.assert_awaited_once()


@pytest.mark.anyio
async def test_mapping_proxy_options_honored_across_coordinator_remote_and_media_player() -> None:
    """Real HA ConfigEntry.options is a MappingProxyType; all options must be honored."""
    proxy_opts = MappingProxyType(
        {
            CONF_SCAN_INTERVAL: 1,
            CONF_HEALTH_INTERVAL: 120,
            CONF_SCREENCAP_INTERVAL: 0,
            CONF_KEY_REPEAT: 3,
            CONF_KEY_DELAY: 0.0,
            CONF_APPS: {"com.custom.app": "Custom App"},
            CONF_EXCLUDE_UNNAMED_APPS: False,
        }
    )
    coord, entry, client = _make_coord()
    entry.options = proxy_opts
    coord = AndroidTvAdbCoordinator(coord.hass, entry, client)
    coord.device_properties = {"model": "Chromecast", "sw_version": "14"}
    coord.installed_apps = ["com.custom.app", "com.unnamed.pkg"]
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()

    # 1. Coordinator scan_interval must be 1s, not default 10s
    assert coord.update_interval == timedelta(seconds=1)

    # 2. screencap_interval=0 must skip screencap
    client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Awake\n##ACT\n##AUDIO\n##UPTIME\n1.0 0.0\n")
    await coord._async_update_data()
    assert client.exec_raw.await_count == 0

    # 3. Remote key_repeat=3 must send key 3 times
    coord.async_send_key = AsyncMock()  # type: ignore[method-assign]
    remote = AndroidTvAdbRemote(coord, entry)
    await remote.async_send_command(["home"])
    assert coord.async_send_key.await_count == 3

    # 4. MediaPlayer browse_media must honor custom apps and exclude_unnamed=False
    mp = AndroidTvAdbMediaPlayer(coord, entry)
    browse = await mp.async_browse_media()
    titles = [c.title for c in browse.children or []]
    assert "Custom App" in titles
    assert "com.unnamed.pkg" in titles


@pytest.mark.anyio
async def test_default_screencap_disabled_and_clears_cached_image() -> None:
    """DEFAULT_SCREENCAP_INTERVAL is 0 (disabled) and clears any cached screencap."""
    assert DEFAULT_SCREENCAP_INTERVAL == 0
    coord, _entry, client = _make_coord()
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()
    coord.installed_apps = ["com.netflix.ninja"]
    coord._last_screencap_bytes = b"\x89PNGold"
    coord._last_screencap_hash = "oldhash"

    client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Awake\n##ACT\n##AUDIO\n##UPTIME\n1.0 0.0\n")
    data = await coord._async_update_data()

    assert client.exec_raw.await_count == 0
    assert coord._last_screencap_bytes is None
    assert coord._last_screencap_hash is None
    assert data["screencap_bytes"] is None
    assert data["screencap_hash"] is None


@pytest.mark.anyio
async def test_audio_state_fallback_and_precedence() -> None:
    """audio_state drives PLAYING/PAUSED when MediaSession is missing, except on launcher or active MediaSession."""
    coord, _entry, client = _make_coord()
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()
    coord.installed_apps = ["com.custom.player"]

    # 1. Non-launcher app with no MediaSession + AUDIO_STATE started -> PLAYING
    client.shell = AsyncMock(
        return_value=(
            "##POWER\nmWakefulness=Awake\n"
            "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.custom.player/.Main}\n"
            "##MEDIA\n"
            "##AUDIO\n   Max: 15\n"
            "##AUDIO_STATE\n"
            "  AudioPlaybackConfiguration piid:9 state:started attr:AudioAttributes: usage=USAGE_MEDIA\n"
            "##UPTIME\n10.0 1.0\n"
        )
    )
    data = await coord._async_update_data()
    assert data["state"] == MediaPlayerState.PLAYING
    assert data["audio_state"] == "playing"

    # 2. Non-launcher app with no MediaSession + AUDIO_STATE paused -> PAUSED
    client.shell = AsyncMock(
        return_value=(
            "##POWER\nmWakefulness=Awake\n"
            "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.custom.player/.Main}\n"
            "##MEDIA\n"
            "##AUDIO\n   Max: 15\n"
            "##AUDIO_STATE\n12-03 10:00:00:000 player piid:9 event:paused\n"
            "##UPTIME\n11.0 1.0\n"
        )
    )
    data = await coord._async_update_data()
    assert data["state"] == MediaPlayerState.PAUSED
    assert data["audio_state"] == "paused"

    # 3. Active MediaSession PAUSED is NOT overridden by AUDIO_STATE started
    client.shell = AsyncMock(
        return_value=(
            "##POWER\nmWakefulness=Awake\n"
            "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.custom.player/.Main}\n"
            "##MEDIA\n  package=com.custom.player\n  active=true\n"
            "  state=PlaybackState {state=2, position=1000}\n"
            "##AUDIO\n   Max: 15\n"
            "##AUDIO_STATE\n"
            "  AudioPlaybackConfiguration piid:9 state:started attr:AudioAttributes: usage=USAGE_MEDIA\n"
            "##UPTIME\n12.0 1.0\n"
        )
    )
    data = await coord._async_update_data()
    assert data["state"] == MediaPlayerState.PAUSED

    # 4. Launcher foreground stays IDLE even when AUDIO_STATE reports started
    client.shell = AsyncMock(
        return_value=(
            "##POWER\nmWakefulness=Awake\n"
            "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.google.android.tvlauncher/.Main}\n"
            "##MEDIA\n"
            "##AUDIO\n   Max: 15\n"
            "##AUDIO_STATE\n"
            "  AudioPlaybackConfiguration piid:9 state:started attr:AudioAttributes: usage=USAGE_MEDIA\n"
            "##UPTIME\n13.0 1.0\n"
        )
    )
    data = await coord._async_update_data()
    assert data["state"] == MediaPlayerState.IDLE


@pytest.mark.anyio
async def test_transient_power_dump_failure_retries_once() -> None:
    """Transient 'Failed to write while dumping service' triggers one CMD_POWER_CHECK retry."""
    coord, _entry, client = _make_coord()
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()
    coord.installed_apps = ["com.netflix.ninja"]

    # Case 1: Retry succeeds and recovers Asleep -> OFF
    client.shell = AsyncMock(
        side_effect=[
            "##POWER\nFailed to write while dumping service\n##ACT\n##AUDIO\n##UPTIME\n1.0 0.0\n",
            "mWakefulness=Asleep\n",
        ]
    )
    data = await coord._async_update_data()
    assert client.shell.await_count == 2
    assert data["state"] == MediaPlayerState.OFF
    assert data["is_on"] is False

    # Case 2: Retry also returns empty while _last_state == OFF -> stays OFF (no false ON flip)
    coord._last_state = MediaPlayerState.OFF
    client.shell = AsyncMock(
        side_effect=[
            "##POWER\nFailed to write while dumping service\n##ACT\n##AUDIO\n##UPTIME\n2.0 0.0\n",
            "",
        ]
    )
    data = await coord._async_update_data()
    assert client.shell.await_count == 2
    assert data["state"] == MediaPlayerState.OFF
    assert data["is_on"] is False

    # Case 3: Retry recovers Awake -> ON
    client.shell = AsyncMock(
        side_effect=[
            (
                "##POWER\nFailed to write while dumping service\n"
                "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.netflix.ninja/.Main}\n"
                "##MEDIA\n##AUDIO\n##UPTIME\n3.0 0.0\n"
            ),
            "mWakefulness=Awake\n",
        ]
    )
    data = await coord._async_update_data()
    assert client.shell.await_count == 2
    assert data["is_on"] is True
    assert data["state"] == MediaPlayerState.IDLE


@pytest.mark.anyio
async def test_action_error_handling_and_wol_resilience() -> None:
    """Action shell errors disconnect, trigger reauth on AdbAuthError, and tolerate offline ADB after WoL."""
    coord, entry, client = _make_coord()
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

    # 1. AdbTimeoutError / AdbConnectionError -> disconnect + translated HomeAssistantError
    client.shell = AsyncMock(side_effect=AdbTimeoutError("timed out"))
    with pytest.raises(HomeAssistantError) as err_info:
        await coord.async_send_key(3)
    assert err_info.value.translation_key == "command_failed"
    client.disconnect.assert_awaited_once()

    client.disconnect.reset_mock()
    client.shell = AsyncMock(side_effect=AdbConnectionError("broken pipe"))
    with pytest.raises(HomeAssistantError) as err_info:
        await coord.async_mute_volume(True)
    assert err_info.value.translation_key == "command_failed"
    client.disconnect.assert_awaited_once()

    # 2. AdbAuthError -> starts reauth flow + translated HomeAssistantError
    entry.async_start_reauth = MagicMock()
    client.shell = AsyncMock(side_effect=AdbAuthError("rejected"))
    with pytest.raises(HomeAssistantError) as auth_err:
        await coord.async_send_key(3)
    assert auth_err.value.translation_key == "auth_failed"
    entry.async_start_reauth.assert_called_once_with(coord.hass)

    # 3. async_power_on with WoL enabled + MAC tolerates offline ADB during wake
    entry.options = {CONF_ENABLE_WOL: True}
    entry.data = {**entry.data, CONF_MAC: "aa:bb:cc:dd:ee:ff"}
    client.shell = AsyncMock(side_effect=AdbConnectionError("still sleeping"))
    with patch("custom_components.adb_mdns.coordinator.actions.async_send_magic_packet", new_callable=AsyncMock) as wol:
        await coord.async_power_on()
        wol.assert_awaited_once_with("aa:bb:cc:dd:ee:ff")
        coord.async_request_refresh.assert_awaited_once()

    # 4. async_power_on without WoL raises HomeAssistantError
    entry.options = {CONF_ENABLE_WOL: False}
    with pytest.raises(HomeAssistantError):
        await coord.async_power_on()
