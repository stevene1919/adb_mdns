"""Tests for all entity platforms: binary_sensor, button, switch, sensor, remote, media_player."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT

from custom_components.adb_mdns.binary_sensor import (
    AndroidTvAdbConnectedBinarySensor,
    AndroidTvAdbInUseBinarySensor,
    AndroidTvAdbKeyboardBinarySensor,
    async_setup_entry as setup_binary_sensor,
)
from custom_components.adb_mdns.button import async_setup_entry as setup_button
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.media_player import AndroidTvAdbMediaPlayer, async_setup_entry as setup_mp
from custom_components.adb_mdns.remote import AndroidTvAdbRemote, async_setup_entry as setup_remote
from custom_components.adb_mdns.sensor import (
    AndroidTvAdbAudioOutputSensor,
    AndroidTvAdbCurrentAppSensor,
    AndroidTvAdbHdmiInputSensor,
    AndroidTvAdbSessionStatusSensor,
    async_setup_entry as setup_sensor,
)
from custom_components.adb_mdns.switch import (
    AndroidTvAdbDebugLoggingSwitch,
    AndroidTvAdbHdmiCecAutoOffSwitch,
    AndroidTvAdbScreensaverSwitch,
    AndroidTvAdbUiAnimationsSwitch,
    async_setup_entry as setup_switch,
)


def _make_setup() -> tuple[MagicMock, MagicMock, AndroidTvAdbCoordinator]:
    hass = MagicMock()
    entry = MagicMock()
    entry.entry_id = "plat_entry_1"
    entry.title = "Living TV"
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 33617, CONF_NAME: "Living TV"}
    entry.options = {}

    client = MagicMock()
    client.is_connected = True
    client.port = 33617
    client._max_payload = 262144
    client.last_heard = 1234.5

    coord = AndroidTvAdbCoordinator(hass, entry, client)
    coord.device_properties = {
        "name": "Living TV",
        "manufacturer": "Google",
        "model": "BRAVIA 4K",
        "sw_version": "14",
        "serialno": "SN123",
        "mac": "AA:BB:CC:DD:EE:FF",
        "hdmi_device_type": "0",
    }
    coord.settings = {
        "window_animation_scale": "1",
        "screensaver_enabled": "1",
        "hdmi_control_auto_device_off_enabled": "0",
    }
    coord.data = {
        "state": MediaPlayerState.PLAYING,
        "is_on": True,
        "current_app": "com.netflix.ninja",
        "app_name": "Netflix",
        "hdmi_input": "HDMI 1",
        "audio_output": "HDMI",
        "volume_level": 0.5,
        "is_volume_muted": False,
        "media_title": "Movie",
        "media_artist": "Director",
        "media_album": "Season 1",
        "media_position": 120,
        "media_position_updated_at": datetime.now(UTC),
        "screencap_hash": "hash123",
        "screencap_bytes": b"\x89PNGdata",
        "keyboard_active": True,
        "temperature": 48.0,
        "thermal_status": 0,
        "memory_usage": 60.0,
        "memory_available_mb": 1024.0,
        "storage_available_mb": 4096.0,
        "cpu_load": 25.0,
        "open_apps_count": 3,
        "running_apps": ["com.netflix.ninja"],
        "bluetooth_devices": [{"name": "Buds", "address": "11:22:33:44:55:66", "connected": True, "type": "audio"}],
        "last_wake_reason": "POWER_BUTTON",
        "last_sleep_reason": "TIMEOUT",
        "wake_locks": [{"kind": "partial", "tag": "AudioMix"}],
        "media_session_state": 3,
    }
    entry.runtime_data = coord
    return hass, entry, coord


@pytest.mark.anyio
async def test_binary_sensor_button_and_switch_platforms() -> None:
    """Test setup, properties, availability, and actions on binary_sensor, button, and switch."""
    hass, entry, coord = _make_setup()

    bs_entities: list = []
    await setup_binary_sensor(hass, entry, bs_entities.extend)
    assert len(bs_entities) == 3
    conn, in_use, kbd = bs_entities
    assert isinstance(conn, AndroidTvAdbConnectedBinarySensor)
    assert conn.is_on is True
    assert conn.extra_state_attributes["port"] == 33617
    assert isinstance(in_use, AndroidTvAdbInUseBinarySensor)
    assert in_use.is_on is True
    assert in_use.extra_state_attributes["hdmi_input"] == "HDMI 1"
    assert isinstance(kbd, AndroidTvAdbKeyboardBinarySensor)
    assert kbd.is_on is True

    # Offline availability check: diagnostic stays True, operational goes False
    coord.last_update_success = False
    assert conn.available is True
    assert in_use.available is False
    assert kbd.available is False

    # Button platform
    coord.last_update_success = True
    coord.async_reboot = AsyncMock()  # type: ignore[method-assign]
    coord.async_trim_caches = AsyncMock(return_value="done")  # type: ignore[method-assign]
    coord.async_start_screensaver = AsyncMock()  # type: ignore[method-assign]
    coord.async_pair_bluetooth = AsyncMock()  # type: ignore[method-assign]

    btn_entities: list = []
    await setup_button(hass, entry, btn_entities.extend)
    assert len(btn_entities) == 4
    for btn in btn_entities:
        await btn.async_press()
    coord.async_reboot.assert_awaited_once()
    coord.async_trim_caches.assert_awaited_once()
    coord.async_start_screensaver.assert_awaited_once()
    coord.async_pair_bluetooth.assert_awaited_once()

    # Switch platform
    coord.async_set_setting = AsyncMock()  # type: ignore[method-assign]
    sw_entities: list = []
    await setup_switch(hass, entry, sw_entities.extend)
    assert len(sw_entities) == 4
    anim, ss, cec, dbg = sw_entities
    assert isinstance(anim, AndroidTvAdbUiAnimationsSwitch)
    assert anim.is_on is True
    await anim.async_turn_off()
    await anim.async_turn_on()
    assert isinstance(ss, AndroidTvAdbScreensaverSwitch)
    assert ss.is_on is True
    await ss.async_turn_off()
    await ss.async_turn_on()
    assert isinstance(cec, AndroidTvAdbHdmiCecAutoOffSwitch)
    assert cec.is_on is False
    await cec.async_turn_on()
    await cec.async_turn_off()
    assert isinstance(dbg, AndroidTvAdbDebugLoggingSwitch)
    coord.last_update_success = False
    assert dbg.available is True
    assert anim.available is False


@pytest.mark.anyio
async def test_sensor_and_diagnostic_sensors() -> None:
    """Test all sensor entities, values, attributes, and availability."""
    hass, entry, coord = _make_setup()
    sensors: list = []
    await setup_sensor(hass, entry, sensors.extend)
    assert len(sensors) == 13

    by_type = {type(s): s for s in sensors}
    cur = by_type[AndroidTvAdbCurrentAppSensor]
    assert cur.native_value == "Netflix"
    assert cur.icon == "mdi:netflix"
    assert cur.extra_state_attributes == {"package": "com.netflix.ninja"}

    hdmi = by_type[AndroidTvAdbHdmiInputSensor]
    assert hdmi.native_value == "HDMI 1"
    assert hdmi.available is True

    audio = by_type[AndroidTvAdbAudioOutputSensor]
    assert audio.native_value == "HDMI"

    sess = by_type[AndroidTvAdbSessionStatusSensor]
    assert sess.native_value == "Active"
    assert sess.extra_state_attributes["tls_port"] == 33617

    coord.last_update_success = False
    assert sess.available is True
    assert cur.available is False

    # Diagnostic sensors
    coord.last_update_success = True
    for s in sensors:
        _ = s.native_value
        _ = s.extra_state_attributes
        _ = s.device_info


@pytest.mark.anyio
async def test_media_player_and_remote_controls() -> None:
    """Test media_player properties, image, controls, and remote entity."""
    hass, entry, coord = _make_setup()
    mp_list: list = []
    await setup_mp(hass, entry, mp_list.extend)
    mp: AndroidTvAdbMediaPlayer = mp_list[0]

    assert mp.media_title == "Movie"
    assert mp.media_artist == "Director"
    assert mp.media_album_name == "Season 1"
    assert mp.media_position == 120
    assert mp.media_position_updated_at is not None
    assert mp.media_image_hash == "hash123"
    img, mime = await mp.async_get_media_image()
    assert img == b"\x89PNGdata"
    assert mime == "image/png"

    # Clearing screencap_bytes must immediately clear stale cached image
    coord.data["screencap_bytes"] = None
    assert await mp.async_get_media_image() == (None, None)

    coord.async_power_on = AsyncMock()  # type: ignore[method-assign]
    coord.async_power_off = AsyncMock()  # type: ignore[method-assign]
    coord.async_send_key = AsyncMock()  # type: ignore[method-assign]
    coord.async_set_volume_level = AsyncMock()  # type: ignore[method-assign]
    coord.async_mute_volume = AsyncMock()  # type: ignore[method-assign]
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coord.async_disconnect_bluetooth = AsyncMock()  # type: ignore[method-assign]
    coord.async_connect_bluetooth = AsyncMock()  # type: ignore[method-assign]
    coord.async_stop_app = AsyncMock()  # type: ignore[method-assign]
    coord.async_select_input = AsyncMock()  # type: ignore[method-assign]
    coord.async_launch_app = AsyncMock()  # type: ignore[method-assign]

    with patch("custom_components.adb_mdns.media_player.controls.asyncio.sleep", new_callable=AsyncMock):
        await mp.async_turn_on()
        await mp.async_turn_off()
        await mp.async_volume_up()
        await mp.async_volume_down()
        await mp.async_set_volume_level(0.3)
        await mp.async_mute_volume(True)
        await mp.async_media_play()
        await mp.async_media_pause()
        await mp.async_media_play_pause()
        await mp.async_media_stop()
        await mp.async_media_next_track()
        await mp.async_media_previous_track()
        await mp.async_select_sound_mode("HDMI")
        await mp.async_select_sound_mode("Buds")
        await mp.async_select_source("!Netflix")
        await mp.async_select_source("Netflix")
        await mp.async_play_media("app", "com.netflix.ninja")
        await mp.async_play_media("url", "https://example.com")

    rem_list: list = []
    await setup_remote(hass, entry, rem_list.extend)
    rem: AndroidTvAdbRemote = rem_list[0]
    assert rem.is_on is True
    await rem.async_turn_on()
    await rem.async_turn_off()
