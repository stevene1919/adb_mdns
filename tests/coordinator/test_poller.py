"""Unit tests for fast-tier coordinator polling, resilience, and state rules."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.adb_mdns.const import (
    CONF_HEALTH_INTERVAL,
    CONF_SCREENCAP_INTERVAL,
    CONF_STATE_DETECTION_RULES,
    DEFAULT_SCREENCAP_INTERVAL,
)
from custom_components.adb_mdns.core import AdbAuthError, AdbTimeoutError
from custom_components.adb_mdns.media_player import AndroidTvAdbMediaPlayer
from custom_components.adb_mdns.tv import ThermalState
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_poller_state_parsing_and_auth_error() -> None:
    """Test dumpsys fast-poll state parsing and ConfigEntryAuthFailed on AdbAuthError."""
    coord, _entry, client = build_mock_coordinator()
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()
    coord.installed_apps = ["com.netflix.ninja"]

    dumpsys_output = (
        "mWakefulness=Awake\n"
        "mCurrentFocus=Window{12345 u0 com.netflix.ninja/com.netflix.ninja.MainActivity}\n"
        "state=PlaybackState {state=3, position=0}\n"
        "- STREAM_MUSIC:\n   Muted: false\n   Max: 15\n   Devices: speaker\n   speaker (muted:false): 9\n"
    )
    client.shell = AsyncMock(return_value=dumpsys_output)
    data = await coord._async_update_data()
    assert data["state"] == MediaPlayerState.PLAYING
    assert data["current_app"] == "com.netflix.ninja"
    assert data["volume_level"] == 9 / 15.0

    client.is_connected = False
    client.connect = AsyncMock(side_effect=AdbAuthError("rejected"))
    with pytest.raises(ConfigEntryAuthFailed, match="pairing may have been revoked"):
        await coord._async_update_data()


@pytest.mark.anyio
async def test_fast_poll_schedules_slow_tasks_and_drm_screencap() -> None:
    """Test non-blocking background scheduling and DRM screencap timestamp stamping."""
    coord, _entry, client = build_mock_coordinator(options={CONF_HEALTH_INTERVAL: 60, CONF_SCREENCAP_INTERVAL: 30})
    coord.hass.loop = asyncio.get_running_loop()
    coord.hass.async_create_task = lambda c: asyncio.create_task(c)
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    coord._last_health_time = 0.0
    coord._last_screencap_time = 0.0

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
    await asyncio.wait_for(health_started.wait(), timeout=1.0)
    release_health.set()
    await coord.async_unload()

    # DRM screencap failure stamps _last_screencap_time and does not retry every poll
    coord2, _e2, client2 = build_mock_coordinator(options={CONF_SCREENCAP_INTERVAL: 30})
    coord2.hass.async_create_task = lambda c: asyncio.create_task(c)
    coord2.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    coord2._last_health_time = time.time()
    coord2._last_installed_apps_time = time.time()
    coord2.installed_apps = ["com.amazon.amazonvideo.livingroom"]
    coord2._last_app = "com.amazon.amazonvideo.livingroom"
    coord2._last_screencap_time = 0.0
    client2.shell = AsyncMock(
        return_value=fast_output.replace("com.google.android.youtube.tv", "com.amazon.amazonvideo.livingroom")
    )
    client2.exec_raw = AsyncMock(return_value=b"")

    await coord2._async_update_data()
    if coord2._screencap_task:
        await coord2._screencap_task
    assert client2.exec_raw.await_count == 1
    await coord2._async_update_data()
    assert client2.exec_raw.await_count == 1


@pytest.mark.anyio
async def test_consecutive_timeouts_off_telemetry_and_default_screencap() -> None:
    """Test 3 timeouts disconnect, OFF preserves telemetry, and default screencap=0 clears cache."""
    coord, entry, client = build_mock_coordinator()
    client.shell = AsyncMock(side_effect=AdbTimeoutError("timed out"))

    for _ in range(2):
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()
        assert client.disconnect.await_count == 0
    with pytest.raises(UpdateFailed):
        await coord._async_update_data()
    assert client.disconnect.await_count == 1
    assert coord._consecutive_timeouts == 0

    coord.thermal_state = ThermalState(status=0, temperatures={"SoC": 42.5})
    coord.mem_info = (2000, 1000)
    coord.cpu_load = 12.5
    client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Asleep\n")
    data = await coord._async_update_data()
    assert data["state"] == MediaPlayerState.OFF and data["temperature"] == 42.5 and data["memory_usage"] == 50.0
    coord.data = {**data, "media_session_state": 2}
    assert AndroidTvAdbMediaPlayer(coord, entry).extra_state_attributes["media_session_state"] == 2

    assert DEFAULT_SCREENCAP_INTERVAL == 0
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()
    coord.installed_apps = ["com.netflix.ninja"]
    coord._last_screencap_bytes = b"\x89PNGold"
    coord._last_screencap_hash = "oldhash"
    client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Awake\n##ACT\n##AUDIO\n##UPTIME\n1.0 0.0\n")
    data = await coord._async_update_data()
    assert data["screencap_bytes"] is None and data["screencap_hash"] is None


@pytest.mark.anyio
async def test_audio_state_fallback_transient_power_retry_and_custom_rules() -> None:
    """Test audio_state fallback, transient power retry, wake_lock_size, and state_detection_rules."""
    coord, _entry, client = build_mock_coordinator()
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()
    coord.installed_apps = ["com.custom.player", "com.netflix.ninja"]

    client.shell = AsyncMock(
        return_value=(
            "##POWER\nmWakefulness=Awake\n"
            "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.custom.player/.Main}\n"
            "##MEDIA\n##AUDIO\n   Max: 15\n"
            "##AUDIO_STATE\n  AudioPlaybackConfiguration piid:9 state:started usage=USAGE_MEDIA\n##UPTIME\n10.0 1.0\n"
        )
    )
    assert (await coord._async_update_data())["state"] == MediaPlayerState.PLAYING

    client.shell = AsyncMock(
        return_value=(
            "##POWER\nmWakefulness=Awake\n"
            "##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.google.android.tvlauncher/.Main}\n"
            "##MEDIA\n##AUDIO\n   Max: 15\n"
            "##AUDIO_STATE\n  AudioPlaybackConfiguration piid:9 state:started usage=USAGE_MEDIA\n##UPTIME\n11.0 1.0\n"
        )
    )
    assert (await coord._async_update_data())["state"] == MediaPlayerState.IDLE

    # Transient power dump retry
    coord._last_state = MediaPlayerState.OFF
    client.shell = AsyncMock(
        side_effect=["##POWER\nFailed to write while dumping service\n##ACT\n##AUDIO\n##UPTIME\n2.0 0.0\n", ""]
    )
    assert (await coord._async_update_data())["state"] == MediaPlayerState.OFF

    client.shell = AsyncMock(
        side_effect=[
            "##POWER\nFailed to write while dumping service\n##ACT\ntopResumedActivity: ActivityRecord{1 u0 com.netflix.ninja/.Main}\n##MEDIA\n##AUDIO\n##UPTIME\n3.0 0.0\n",
            "mWakefulness=Awake\n",
        ]
    )
    assert (await coord._async_update_data())["is_on"] is True

    # Custom state_detection_rules with wake_lock_size
    coord_rules, _e, client_r = build_mock_coordinator(
        options={
            CONF_STATE_DETECTION_RULES: {
                "com.plexapp.android": [{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "idle"]
            }
        }
    )
    coord_rules.device_properties = {"model": "Chromecast", "sw_version": "14"}
    client_r.shell = AsyncMock(
        return_value=(
            "##POWER\n  mWakefulness=Awake\nWake Locks: size=1\n"
            "##ACT\n  mResumedActivity: ActivityRecord{1 u0 com.plexapp.android/.Main t1}\n"
            "##MEDIA\n  package=com.plexapp.android\n  active=true\n"
            "  state=PlaybackState {state=3, position=1000, speed=1.0, updated=100, actions=0}\n"
            "##UPTIME\n100.0 0.0\n"
        )
    )
    data = await coord_rules._async_update_data()
    assert data["wake_lock_size"] == 1
    assert data["state"] == MediaPlayerState.PAUSED
