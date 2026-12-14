"""Unit tests for coordinator control actions, mute idempotency, and error handling."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.exceptions import HomeAssistantError

from custom_components.adb_mdns.const import CONF_ENABLE_WOL, CONF_MAC, KEY_VOLUME_MUTE
from custom_components.adb_mdns.core import AdbAuthError, AdbConnectionError, AdbTimeoutError
from custom_components.adb_mdns.tv import RecentTask, TvInput
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_coordinator_actions_coverage() -> None:
    """Test volume fallback, input selection, text/search, app launch, and maintenance actions."""
    coord, _entry, client = build_mock_coordinator()
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    coord.max_volume = 15.0
    coord.inputs = [
        TvInput(id="HW1", kind="hdmi", port=1, device="", label="HDMI 1", key=243),
        TvInput(id="TUNER", kind="tuner", port=0, device="", label="Live TV", key=170),
    ]
    coord.open_app_tasks = [RecentTask(task_id=7, package="com.netflix.ninja")]
    coord.installed_apps = ["com.netflix.ninja"]
    coord.data = {"is_on": False, "state": MediaPlayerState.OFF}

    with patch("custom_components.adb_mdns.coordinator.actions.asyncio.sleep", new_callable=AsyncMock):
        client.shell = AsyncMock(side_effect=["", "volume is 5 in range [0..15]", "", "", ""])
        await coord.async_set_volume_level(0.5)
        assert client.shell.await_count >= 4

        client.shell = AsyncMock(return_value="")
        await coord.async_stop_app("com.netflix.ninja")
        await coord.async_select_input("HDMI 1")
        await coord.async_select_input("Live TV")
        await coord.async_select_input("com.example.passthrough/HW2")
        await coord.async_send_text("hello", submit=True)
        await coord.async_search("cats", target="youtube")
        assert await coord.async_trim_caches() == ""
        await coord.async_start_screensaver()
        await coord.async_set_setting("global", "animator_duration_scale", 0)
        assert coord.settings["animator_duration_scale"] == "0"
        await coord.async_reboot()

        await coord.async_power_on()
        assert coord.data["is_on"] is True
        await coord.async_power_off()
        assert coord.data["is_on"] is False

        # launch_app caching, deep-link, fallback monkey, and HomeAssistantError re-raise
        coord._launch_component_cache.clear()
        client.shell = AsyncMock(
            side_effect=["com.netflix.ninja/.MainActivity", "Starting: Intent", "Starting: Intent", "Starting: Intent"]
        )
        await coord.async_launch_app("Netflix")
        assert coord._launch_component_cache["com.netflix.ninja"] == "com.netflix.ninja/.MainActivity"
        await coord.async_launch_app("Netflix")
        await coord.async_launch_app("YouTube", url="https://youtu.be/abc")

        coord._launch_component_cache.clear()
        with patch.object(coord, "_async_shell", side_effect=[RuntimeError("fail"), "ok"]):
            await coord.async_launch_app("com.example.app")
        with (
            patch.object(coord, "_async_shell", side_effect=HomeAssistantError("auth")),
            pytest.raises(HomeAssistantError),
        ):
            await coord.async_launch_app("com.example.app")

        coord.inputs = [
            TvInput(id="com.tv/.Hdmi/HW1", kind="hdmi", port=1, device="", label="HDMI 1", key=243),
            TvInput(id="bad id!", kind="av", port=0, device="", label="AV", key=247),
        ]
        with patch.object(coord, "_async_shell", return_value="Error: Activity not started"):
            await coord.async_select_input("HDMI 1")
            await coord.async_select_input("AV")


@pytest.mark.anyio
async def test_idempotent_mute_and_adb_command_parity() -> None:
    """Test live mute check + KEY_VOLUME_MUTE, adb shell prefix strip, and GET_PROPERTIES."""
    coord, _entry, client = build_mock_coordinator()
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    coord.data = {"adb_response": None, "current_app": "com.netflix.ninja", "state": MediaPlayerState.PLAYING}

    client.shell = AsyncMock(return_value="  Muted: true\n")
    await coord.async_mute_volume(True)
    assert client.shell.await_count == 1
    coord.async_request_refresh.assert_not_awaited()

    client.shell = AsyncMock(side_effect=["  Muted: false\n", ""])
    await coord.async_mute_volume(True)
    assert client.shell.await_args_list[1][0][0] == f"input keyevent {KEY_VOLUME_MUTE}"
    coord.async_request_refresh.assert_awaited_once()

    props_json = await coord.async_run_command("GET_PROPERTIES")
    assert json.loads(props_json)["current_app"] == "com.netflix.ninja"
    coord.async_set_updated_data.assert_called()

    client.shell = AsyncMock(return_value="ok\n")
    await coord.async_run_command("adb shell echo ok")
    assert client.shell.call_args[0][0] == "echo ok"
    assert coord.last_adb_response == "ok"


@pytest.mark.anyio
async def test_action_error_handling_and_wol_resilience() -> None:
    """Action shell errors disconnect, trigger reauth on AdbAuthError, and tolerate offline ADB after WoL."""
    coord, entry, client = build_mock_coordinator(options={CONF_ENABLE_WOL: True})
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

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

    entry.async_start_reauth = MagicMock()
    client.shell = AsyncMock(side_effect=AdbAuthError("rejected"))
    with pytest.raises(HomeAssistantError) as auth_err:
        await coord.async_send_key(3)
    assert auth_err.value.translation_key == "auth_failed"
    entry.async_start_reauth.assert_called_once_with(coord.hass)

    entry.data = {**entry.data, CONF_MAC: "aa:bb:cc:dd:ee:ff"}
    client.shell = AsyncMock(side_effect=AdbConnectionError("still sleeping"))
    with patch("custom_components.adb_mdns.coordinator.actions.async_send_magic_packet", new_callable=AsyncMock) as wol:
        await coord.async_power_on()
        wol.assert_awaited_once_with("aa:bb:cc:dd:ee:ff")
