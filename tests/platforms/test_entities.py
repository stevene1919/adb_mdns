"""Unit tests for binary_sensor, button, switch, sensor, and entity base platforms."""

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
from custom_components.adb_mdns.entity import AndroidTvAdbEntity, get_entity_unique_id_prefix, normalize_mac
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
from custom_components.adb_mdns.tv import TvInput
from tests.conftest import build_mock_coordinator, build_mock_entry, build_mock_hass


def _make_setup() -> tuple[MagicMock, MagicMock, AndroidTvAdbCoordinator]:
    hass = build_mock_hass()
    entry = build_mock_entry(entry_id="plat_entry_1", data_extra={CONF_NAME: "Living TV"})
    coord, entry, client = build_mock_coordinator(hass, entry)
    client._max_payload = 262144
    client.last_heard = 1234.5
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
    return hass, entry, coord


@pytest.mark.anyio
async def test_binary_sensor_button_and_switch_platforms() -> None:
    """Test setup, properties, availability, and actions on binary_sensor, button, and switch."""
    hass, entry, coord = _make_setup()

    bs_entities: list = []
    await setup_binary_sensor(hass, entry, bs_entities.extend)
    assert len(bs_entities) == 3
    conn, in_use, kbd = bs_entities
    assert isinstance(conn, AndroidTvAdbConnectedBinarySensor) and conn.is_on is True
    assert conn.extra_state_attributes["port"] == 33617
    assert isinstance(in_use, AndroidTvAdbInUseBinarySensor) and in_use.extra_state_attributes["hdmi_input"] == "HDMI 1"
    assert isinstance(kbd, AndroidTvAdbKeyboardBinarySensor) and kbd.is_on is True

    coord.last_update_success = False
    assert conn.available is True and in_use.available is False and kbd.available is False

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

    coord.async_set_setting = AsyncMock()  # type: ignore[method-assign]
    sw_entities: list = []
    await setup_switch(hass, entry, sw_entities.extend)
    assert len(sw_entities) == 4
    anim, ss, cec, dbg = sw_entities
    assert isinstance(anim, AndroidTvAdbUiAnimationsSwitch) and anim.is_on is True
    await anim.async_turn_off()
    await anim.async_turn_on()
    assert isinstance(ss, AndroidTvAdbScreensaverSwitch) and ss.is_on is True
    await ss.async_turn_off()
    await ss.async_turn_on()
    assert isinstance(cec, AndroidTvAdbHdmiCecAutoOffSwitch) and cec.is_on is False
    await cec.async_turn_on()
    await cec.async_turn_off()
    assert isinstance(dbg, AndroidTvAdbDebugLoggingSwitch) and dbg.entity_registry_enabled_default is False
    await dbg.async_turn_on()
    assert dbg.is_on is True
    await dbg.async_turn_off()
    assert dbg.is_on is False
    coord.last_update_success = False
    assert dbg.available is True and anim.available is False


@pytest.mark.anyio
async def test_sensor_media_player_and_remote_setup() -> None:
    """Test all sensor entities, media_player controls/image, and remote setup."""
    hass, entry, coord = _make_setup()
    sensors: list = []
    await setup_sensor(hass, entry, sensors.extend)
    assert len(sensors) == 13

    by_type = {type(s): s for s in sensors}
    assert by_type[AndroidTvAdbCurrentAppSensor].native_value == "Netflix"
    assert by_type[AndroidTvAdbHdmiInputSensor].native_value == "HDMI 1"
    assert by_type[AndroidTvAdbAudioOutputSensor].native_value == "HDMI"
    sess = by_type[AndroidTvAdbSessionStatusSensor]
    assert sess.native_value == "Active" and sess.extra_state_attributes["tls_port"] == 33617

    coord.last_update_success = False
    assert sess.available is True and by_type[AndroidTvAdbCurrentAppSensor].available is False
    coord.last_update_success = True
    for s in sensors:
        _ = s.native_value, s.extra_state_attributes, s.device_info

    mp_list: list = []
    await setup_mp(hass, entry, mp_list.extend)
    mp: AndroidTvAdbMediaPlayer = mp_list[0]
    assert await mp.async_get_media_image() == (b"\x89PNGdata", "image/png")
    coord.data["screencap_bytes"] = None
    assert await mp.async_get_media_image() == (None, None)

    for meth in (
        "async_power_on",
        "async_power_off",
        "async_send_key",
        "async_set_volume_level",
        "async_mute_volume",
        "async_request_refresh",
        "async_disconnect_bluetooth",
        "async_connect_bluetooth",
        "async_stop_app",
        "async_select_input",
        "async_launch_app",
    ):
        setattr(coord, meth, AsyncMock())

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


@pytest.mark.anyio
async def test_is_tv_panel_hdmi_gating_mac_and_unique_id_prefix() -> None:
    """Test is_tv_panel HDMI sensor gating, normalize_mac, and unique_id prefix."""
    assert normalize_mac("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("ff:ff:ff:ff:ff:ff") is None
    assert normalize_mac("02:00:00:00:00:00") is None
    assert normalize_mac("00:00:00:00:00:00") is None
    assert normalize_mac("invalid") is None and normalize_mac(None) is None

    coord_cc, entry_cc, _ = build_mock_coordinator()
    coord_cc.device_properties = {"model": "Chromecast", "manufacturer": "Google", "hdmi_device_type": "4"}
    assert coord_cc.is_tv_panel is False
    cc_sensors: list = []
    await setup_sensor(coord_cc.hass, entry_cc, cc_sensors.extend)
    assert not any(isinstance(s, AndroidTvAdbHdmiInputSensor) for s in cc_sensors)

    coord_tv, entry_tv, _ = build_mock_coordinator()
    coord_tv.device_properties = {
        "model": "BRAVIA 4K VH2",
        "manufacturer": "Sony",
        "hdmi_device_type": "0",
        "mac": "02:00:00:00:00:00",
    }
    coord_tv.inputs = [TvInput(id="HW1", kind="hdmi", port=1, device="", label="HDMI 1", key=243)]
    assert coord_tv.is_tv_panel is True
    assert "connections" not in AndroidTvAdbEntity(coord_tv, entry_tv).device_info
    tv_sensors: list = []
    await setup_sensor(coord_tv.hass, entry_tv, tv_sensors.extend)
    assert any(isinstance(s, AndroidTvAdbHdmiInputSensor) for s in tv_sensors)

    mock_entry_with_id = MagicMock(entry_id="entry_uuid_123")
    assert get_entity_unique_id_prefix(mock_entry_with_id) == "entry_uuid_123"
    mock_entry_legacy = MagicMock(entry_id=MagicMock(), data={CONF_HOST: "192.168.50.10", CONF_PORT: 33617})
    assert get_entity_unique_id_prefix(mock_entry_legacy) == "192.168.50.10"
