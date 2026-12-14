"""End-to-end daily usage journey tests using FakeAndroidTv."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components.media_player import MediaPlayerState

from custom_components.adb_mdns.const import CONF_STATE_DETECTION_RULES
from tests.journeys.fake_tv import FakeAndroidTv
from tests.journeys.fake_tv_harness import make_journey_stack


@pytest.mark.anyio
async def test_daily_media_mute_rules_and_file_transfer_journey(tmp_path: Path) -> None:
    """User wakes TV, launches Netflix, mutes idempotently, uses Plex rules, and transfers files."""
    tv = FakeAndroidTv(is_awake=False, muted=False, volume=10)
    _hass, _entry, coord, entities = make_journey_stack(
        tv,
        options={
            CONF_STATE_DETECTION_RULES: {
                "com.plexapp.android": [{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "playing"]
            }
        },
    )
    coord.async_set_updated_data = lambda d: setattr(coord, "data", d)  # type: ignore[method-assign]
    coord.async_request_refresh = lambda: __import__("asyncio").sleep(0)  # type: ignore[method-assign]
    await coord.client.connect()
    await coord.async_fetch_device_properties()
    await coord.async_refresh_installed_apps()

    # 1. TV starts asleep -> OFF
    coord.data = await coord._async_update_data()
    assert entities.media_player.state == MediaPlayerState.OFF

    # 2. Wake TV and launch Netflix with playback
    await entities.media_player.async_turn_on()
    assert tv.is_awake is True
    await entities.media_player.async_select_source("Netflix")
    tv.playback_state = 3
    tv.media_title = "Stranger Things"
    coord.data = await coord._async_update_data()
    assert entities.media_player.state == MediaPlayerState.PLAYING
    assert entities.current_app.native_value == "Netflix"

    # 3. Idempotent mute: first mute toggles, second mute is a no-op
    await entities.media_player.async_mute_volume(True)
    assert tv.muted is True
    keyevents_before = [c for c in tv.shell_log if c == "input keyevent 164"]
    assert len(keyevents_before) == 1
    await entities.media_player.async_mute_volume(True)
    keyevents_after = [c for c in tv.shell_log if c == "input keyevent 164"]
    assert len(keyevents_after) == 1

    # 4. Custom state_detection_rules: Plex reporting state=3 with wake_lock_size=1 -> PAUSED
    tv.current_app = "com.plexapp.android"
    tv.playback_state = 3
    tv.wake_lock_size = 1
    coord.data = await coord._async_update_data()
    assert entities.media_player.state == MediaPlayerState.PAUSED

    # 5. GET_PROPERTIES & adb shell prefix stripping
    props = json.loads(await coord.async_run_command("GET_PROPERTIES"))
    assert props["current_app"] == "com.plexapp.android"
    assert await coord.async_run_command("adb shell echo hi") == "ok\n"

    # 6. Upload and download round-trip via FakeAndroidTv
    local_src = tmp_path / "config.json"
    local_dst = tmp_path / "downloaded.json"
    local_src.write_bytes(b'{"kodi": true}')
    assert await coord.async_upload_file(str(local_src), "/sdcard/config.json") == 14
    assert await coord.async_download_file("/sdcard/config.json", str(local_dst)) == 14
    assert local_dst.read_bytes() == b'{"kodi": true}'

    # 7. Sleep TV preserves cached health telemetry
    await coord._async_update_health()
    with patch("custom_components.adb_mdns.coordinator.actions.asyncio.sleep"):
        await entities.media_player.async_turn_off()
    coord.data = await coord._async_update_data()
    assert entities.media_player.state == MediaPlayerState.OFF
    assert entities.temperature.native_value == 44.5
