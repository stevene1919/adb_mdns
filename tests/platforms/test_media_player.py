"""Unit tests for AndroidTvAdbMediaPlayer platform, sources, browse, and sound modes."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from types import MappingProxyType
from unittest.mock import AsyncMock, call, patch

import pytest
from homeassistant.components.media_player import MediaPlayerState, MediaType

from custom_components.adb_mdns.const import (
    CONF_APPS,
    CONF_EXCLUDE_UNNAMED_APPS,
    CONF_HEALTH_INTERVAL,
    CONF_INCLUDE_APPS_IN_SOURCES,
    CONF_KEY_DELAY,
    CONF_KEY_REPEAT,
    CONF_SCAN_INTERVAL,
    CONF_SCREENCAP_INTERVAL,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.media_player import (
    PARALLEL_UPDATES as MP_PARALLEL_UPDATES,
    AndroidTvAdbMediaPlayer,
)
from custom_components.adb_mdns.remote import AndroidTvAdbRemote
from custom_components.adb_mdns.tv import TvInput
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_media_player_sources_and_browse_media() -> None:
    """Test media player source list filtering and browse media."""
    coord, entry, _ = build_mock_coordinator(options={CONF_INCLUDE_APPS_IN_SOURCES: False})
    coord.inputs = [TvInput(id="HW1", kind="hdmi", port=1, device="", label="HDMI 1")]
    coord.installed_apps = ["com.netflix.ninja", "com.unknown.foo"]

    mp = AndroidTvAdbMediaPlayer(coord, entry)
    assert mp.source_list == ["HDMI 1"]

    entry.options = MappingProxyType({CONF_INCLUDE_APPS_IN_SOURCES: True})
    assert "HDMI 1" in mp.source_list and "Netflix" in mp.source_list

    browse = await mp.async_browse_media()
    assert browse.children is not None and len(browse.children) == 1
    assert browse.children[0].title == "Netflix"
    assert browse.children[0].media_content_id == "com.netflix.ninja"
    assert browse.children[0].thumbnail is not None and "brands.home-assistant.io" in browse.children[0].thumbnail


@pytest.mark.anyio
async def test_custom_app_overrides_and_channel_tuning() -> None:
    """Test custom package overrides and numeric/URL channel tuning."""
    coord, entry, _ = build_mock_coordinator(
        options={CONF_INCLUDE_APPS_IN_SOURCES: True, CONF_APPS: {"com.unknown.foo": "My Custom Player"}}
    )
    coord.inputs = []
    coord.installed_apps = ["com.unknown.foo"]
    coord.data = {"state": "idle", "is_on": True, "current_app": "com.unknown.foo"}

    mp = AndroidTvAdbMediaPlayer(coord, entry)
    assert mp.source_list == ["My Custom Player"]
    assert mp.source == "My Custom Player"
    browse = await mp.async_browse_media()
    assert browse.children is not None and browse.children[0].title == "My Custom Player"

    coord.async_send_key = AsyncMock()  # type: ignore[method-assign]
    coord.async_launch_app = AsyncMock()  # type: ignore[method-assign]
    await mp.async_play_media(MediaType.CHANNEL, "102")
    assert coord.async_send_key.call_args_list == [call(8), call(7), call(9)]

    coord.async_send_key.reset_mock()
    await mp.async_play_media("channel", "5")
    assert coord.async_send_key.call_args_list == [call(12)]

    coord.async_send_key.reset_mock()
    await mp.async_play_media(MediaType.CHANNEL, "https://live.stream/test.m3u8")
    coord.async_launch_app.assert_awaited_once_with("", url="https://live.stream/test.m3u8")


@pytest.mark.anyio
async def test_media_player_properties_and_sound_mode() -> None:
    """Test MediaPlayer properties (empty/populated), sound_mode, and controls settling delay."""
    assert MP_PARALLEL_UPDATES == 1
    coord, entry, _ = build_mock_coordinator()
    coord.data = None
    mp = AndroidTvAdbMediaPlayer(coord, entry)
    assert mp.volume_level is None and mp.is_volume_muted is None and mp.app_id is None
    assert mp.media_title is None and mp.media_artist is None and mp.media_album_name is None
    assert mp.media_position is None and mp.media_position_updated_at is None and mp.media_image_hash is None
    assert mp.sound_mode == "HDMI"

    now = datetime.now()
    coord.device_properties = {"model": "Chromecast", "manufacturer": "Google", "hdmi_device_type": "4"}
    coord.data = {
        "state": MediaPlayerState.PLAYING,
        "is_on": True,
        "volume_level": 0.4,
        "is_volume_muted": False,
        "current_app": "com.netflix.ninja",
        "app_name": "Netflix",
        "media_title": "Movie",
        "media_artist": "Director",
        "media_album": "Season 1",
        "media_position": 120,
        "media_position_updated_at": now,
        "screencap_hash": "abc123",
        "audio_output": "HDMI",
        "bluetooth_devices": [
            {"address": "DC:2C:26:07:19:0D", "name": "Sofabaton 3B91", "connected": True, "type": "input"},
            {"address": "AC:3E:B1:95:BD:A5", "name": "Steven's Pixel Buds Pro 2", "connected": False, "type": "audio"},
            {"address": "04:00:6E:D1:CF:17", "name": "Steven's Pixel Buds Pro 2", "connected": False, "type": "audio"},
        ],
    }
    assert mp.volume_level == 0.4 and mp.is_volume_muted is False and mp.app_id == "com.netflix.ninja"
    assert mp.media_title == "Movie" and mp.media_artist == "Director" and mp.media_album_name == "Season 1"
    assert mp.media_position == 120 and mp.media_position_updated_at == now and mp.media_image_hash == "abc123"
    assert mp.sound_mode_list == [
        "HDMI",
        "Steven's Pixel Buds Pro 2 (BD:A5)",
        "Steven's Pixel Buds Pro 2 (CF:17)",
    ]

    coord.data["bluetooth_devices"][2]["connected"] = True
    assert mp.sound_mode == "Steven's Pixel Buds Pro 2 (CF:17)"
    coord.async_disconnect_bluetooth = AsyncMock()  # type: ignore[method-assign]
    coord.async_connect_bluetooth = AsyncMock()  # type: ignore[method-assign]
    await mp.async_select_sound_mode("HDMI")
    coord.async_disconnect_bluetooth.assert_awaited_once_with("04:00:6E:D1:CF:17")
    await mp.async_select_sound_mode("Steven's Pixel Buds Pro 2 (CF:17)")
    coord.async_connect_bluetooth.assert_awaited_once_with("Steven's Pixel Buds Pro 2 (CF:17)")

    coord.data["state"] = "off"
    assert mp.media_image_hash is None

    coord.async_send_key = AsyncMock()  # type: ignore[method-assign]
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    with patch("custom_components.adb_mdns.media_player.controls.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        await mp.async_media_pause()
        coord.async_send_key.assert_awaited_once()
        mock_sleep.assert_awaited_once_with(0.3)
        coord.async_request_refresh.assert_awaited_once()


@pytest.mark.anyio
async def test_mapping_proxy_options_honored_across_coordinator_remote_and_media_player() -> None:
    """Real HA ConfigEntry.options is a MappingProxyType; all options must be honored."""
    proxy_opts = {
        CONF_SCAN_INTERVAL: 1,
        CONF_HEALTH_INTERVAL: 120,
        CONF_SCREENCAP_INTERVAL: 0,
        CONF_KEY_REPEAT: 3,
        CONF_KEY_DELAY: 0.0,
        CONF_APPS: {"com.custom.app": "Custom App"},
        CONF_EXCLUDE_UNNAMED_APPS: False,
    }
    coord, entry, client = build_mock_coordinator(options=proxy_opts)
    coord = AndroidTvAdbCoordinator(coord.hass, entry, client)
    coord.device_properties = {"model": "Chromecast", "sw_version": "14"}
    coord.installed_apps = ["com.custom.app", "com.unnamed.pkg"]
    coord._last_health_time = time.time()
    coord._last_installed_apps_time = time.time()

    assert coord.update_interval == timedelta(seconds=1)
    client.shell = AsyncMock(return_value="##POWER\nmWakefulness=Awake\n##ACT\n##AUDIO\n##UPTIME\n1.0 0.0\n")
    await coord._async_update_data()
    assert client.exec_raw.await_count == 0

    coord.async_send_key = AsyncMock()  # type: ignore[method-assign]
    await AndroidTvAdbRemote(coord, entry).async_send_command(["home"])
    assert coord.async_send_key.await_count == 3

    browse = await AndroidTvAdbMediaPlayer(coord, entry).async_browse_media()
    titles = [c.title for c in browse.children or []]
    assert "Custom App" in titles and "com.unnamed.pkg" in titles
