"""Tests for HA Core androidtv parity features: sync transfer, mute, commands, rules, and services."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adb_mdns import async_setup
from custom_components.adb_mdns.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_STATE_DETECTION_RULES,
    DOMAIN,
    KEY_VOLUME_MUTE,
    SERVICE_DOWNLOAD,
    SERVICE_LEARN_SENDEVENT,
    SERVICE_UPLOAD,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.core import AdbAuthError, AdbError, AndroidTvAdbClient, generate_keypair
from custom_components.adb_mdns.core.stream import _AdbStream
from custom_components.adb_mdns.tv import (
    evaluate_state_detection_rules,
    parse_getevent_output,
    parse_wake_lock_size,
    strip_adb_shell_prefix,
    validate_state_detection_rules,
)
from tests.test_entry_lifecycle import _build_hass


def _make_coord(options: dict | None = None) -> tuple[AndroidTvAdbCoordinator, MagicMock, MagicMock]:
    hass = _build_hass()
    entry = MagicMock()
    entry.entry_id = "parity_entry"
    entry.title = "Parity TV"
    entry.data = {CONF_HOST: "192.168.50.10", CONF_PORT: 42000}
    entry.options = options or {}
    client = MagicMock()
    client.host = "192.168.50.10"
    client.port = 42000
    client.is_connected = True
    client.shell = AsyncMock(return_value="")
    client.disconnect = AsyncMock()
    client.pull_bytes = AsyncMock(return_value=b"hello")
    client.push_bytes = AsyncMock()
    coord = AndroidTvAdbCoordinator(hass, entry, client)
    coord.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    return coord, entry, client


@pytest.mark.anyio
async def test_sync_pull_and_push_protocol() -> None:
    """Test ADB sync: pull_bytes and push_bytes framing, errors, and cleanup."""
    key, _ = generate_keypair()
    client = AndroidTvAdbClient("192.168.50.10", 42000, key)

    with pytest.raises(AdbError):
        await client.pull_bytes("   ")
    with pytest.raises(AdbError):
        await client.push_bytes("", b"x")

    # Pull happy path (2 DATA chunks + DONE)
    pull_stream = _AdbStream(1)
    pull_stream.remote_id = 9
    pull_stream.opened.set()
    pull_stream.write_ready.set()
    pull_stream.queue.put_nowait(struct.pack("<4sI", b"DATA", 3) + b"abc")
    pull_stream.queue.put_nowait(struct.pack("<4sI", b"DATA", 2) + b"de" + struct.pack("<4sI", b"DONE", 0))

    client._open_service_stream = AsyncMock(return_value=pull_stream)  # type: ignore[method-assign]
    client._write_stream = AsyncMock()  # type: ignore[method-assign]
    client._close_stream = AsyncMock()  # type: ignore[method-assign]

    assert await client.pull_bytes("/sdcard/a.txt", timeout=5.0) == b"abcde"
    client._close_stream.assert_awaited_once_with(pull_stream)

    # Pull FAIL response raises AdbError
    fail_stream = _AdbStream(2)
    fail_stream.remote_id = 10
    fail_stream.opened.set()
    fail_stream.write_ready.set()
    fail_stream.queue.put_nowait(struct.pack("<4sI", b"FAIL", 9) + b"not found")
    client._open_service_stream = AsyncMock(return_value=fail_stream)  # type: ignore[method-assign]
    with pytest.raises(AdbError, match="not found"):
        await client.pull_bytes("/sdcard/missing.txt", timeout=5.0)

    # Push happy path (OKAY)
    push_stream = _AdbStream(3)
    push_stream.remote_id = 11
    push_stream.opened.set()
    push_stream.write_ready.set()
    push_stream.queue.put_nowait(struct.pack("<4sI", b"OKAY", 0))
    client._open_service_stream = AsyncMock(return_value=push_stream)  # type: ignore[method-assign]
    await client.push_bytes("/sdcard/out.txt", b"payload", mtime=1700000000, timeout=5.0)


def test_state_rules_validation_evaluation_and_power_parsers() -> None:
    """Test state_detection_rules validation/evaluation, wake_lock_size, and getevent parsing."""
    rules = validate_state_detection_rules([{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "playing"])
    assert len(rules) == 2

    with pytest.raises(ValueError):
        validate_state_detection_rules([])
    with pytest.raises(ValueError):
        validate_state_detection_rules(["invalid_state"])
    with pytest.raises(ValueError):
        validate_state_detection_rules([{"playing": {"wake_lock_size": True}}])

    rules_map = {
        "com.plexapp.android": [{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "playing"],
        "com.example.audio": ["audio_state"],
    }
    assert (
        evaluate_state_detection_rules(
            rules_map,
            "com.plexapp.android",
            media_session_state=3,
            wake_lock_size=1,
            audio_state=None,
        )
        == "paused"
    )
    assert (
        evaluate_state_detection_rules(
            rules_map,
            "com.example.audio",
            media_session_state=None,
            wake_lock_size=None,
            audio_state="playing",
        )
        == "playing"
    )
    # State rules edge cases
    assert (
        evaluate_state_detection_rules(None, "app", media_session_state=3, wake_lock_size=1, audio_state=None) is None
    )
    assert (
        evaluate_state_detection_rules(
            {"app": ["media_session_state"]}, "app", media_session_state=2, wake_lock_size=None, audio_state=None
        )
        == "paused"
    )
    assert (
        evaluate_state_detection_rules(
            {"app": ["media_session_state"]}, "app", media_session_state=3, wake_lock_size=None, audio_state=None
        )
        == "playing"
    )
    assert (
        evaluate_state_detection_rules(
            {"app": ["media_session_state"]}, "app", media_session_state=0, wake_lock_size=None, audio_state=None
        )
        == "idle"
    )
    assert (
        evaluate_state_detection_rules(
            {"app": [{"playing": {"audio_state": "playing"}}, "idle"]},
            "app",
            media_session_state=None,
            wake_lock_size=None,
            audio_state="paused",
        )
        == "idle"
    )

    assert parse_wake_lock_size("  mWakefulness=Awake\nWake Locks: size=2\n") == 2
    assert parse_wake_lock_size("  mWakefulness=Awake\n") is None
    assert strip_adb_shell_prefix("adb shell dumpsys power") == "dumpsys power"
    assert (
        parse_getevent_output("/dev/input/event1: 0001 0066 00000001\nignore me\n")
        == "sendevent /dev/input/event1 1 102 1"
    )


@pytest.mark.anyio
async def test_idempotent_mute_and_adb_command_parity() -> None:
    """Test live mute check + KEY_VOLUME_MUTE, adb shell prefix strip, and GET_PROPERTIES."""
    coord, _entry, client = _make_coord()
    coord.data = {"adb_response": None, "current_app": "com.netflix.ninja", "state": MediaPlayerState.PLAYING}

    # Already muted -> no keyevent sent
    client.shell = AsyncMock(return_value="  Muted: true\n")
    await coord.async_mute_volume(True)
    assert client.shell.await_count == 1
    coord.async_request_refresh.assert_not_awaited()

    # Unmuted -> sends KEY_VOLUME_MUTE
    client.shell = AsyncMock(side_effect=["  Muted: false\n", ""])
    await coord.async_mute_volume(True)
    assert client.shell.await_args_list[1][0][0] == f"input keyevent {KEY_VOLUME_MUTE}"
    coord.async_request_refresh.assert_awaited_once()

    # GET_PROPERTIES & adb shell prefix stripping push adb_response immediately
    props_json = await coord.async_run_command("GET_PROPERTIES")
    assert json.loads(props_json)["current_app"] == "com.netflix.ninja"
    coord.async_set_updated_data.assert_called()

    client.shell = AsyncMock(return_value="ok\n")
    await coord.async_run_command("adb shell echo ok")
    assert client.shell.call_args[0][0] == "echo ok"
    assert coord.last_adb_response == "ok"


@pytest.mark.anyio
async def test_poller_applies_custom_state_detection_rules() -> None:
    """Test poller parses wake_lock_size and applies CONF_STATE_DETECTION_RULES."""
    coord, _entry, client = _make_coord(
        {
            CONF_STATE_DETECTION_RULES: {
                "com.plexapp.android": [{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "idle"]
            }
        }
    )
    coord.device_properties = {"model": "Chromecast", "sw_version": "14"}
    client.shell = AsyncMock(
        return_value=(
            "##POWER\n  mWakefulness=Awake\nWake Locks: size=1\n"
            "##ACT\n  mResumedActivity: ActivityRecord{1 u0 com.plexapp.android/.Main t1}\n"
            "##MEDIA\n  package=com.plexapp.android\n  active=true\n"
            "  state=PlaybackState {state=3, position=1000, speed=1.0, updated=100, actions=0}\n"
            "##UPTIME\n100.0 0.0\n"
        )
    )
    data = await coord._async_update_data()
    assert data["wake_lock_size"] == 1
    assert data["state"] == MediaPlayerState.PAUSED


@pytest.mark.anyio
async def test_transfer_mixin_and_extra_services(tmp_path: Path) -> None:
    """Test learn_sendevent, download, upload, path allowlist, and service dispatch."""
    coord, _entry, client = _make_coord()
    coord.data = {"adb_response": None}
    coord.entry.runtime_data = coord
    coord.hass.config = MagicMock()
    coord.hass.config.is_allowed_path = MagicMock(return_value=True)
    coord.hass.data = {DOMAIN: {coord.entry.entry_id: coord}}
    coord.hass.config_entries.async_entries.return_value = [coord.entry]
    coord.hass.config_entries.async_loaded_entries.return_value = [coord.entry]

    # learn_sendevent
    client.shell = AsyncMock(return_value="/dev/input/event2: 0004 0004 0007004f\n")
    with patch("homeassistant.components.persistent_notification.async_create") as mock_pn:
        learned = await coord.async_learn_sendevent(timeout_s=2)
    assert learned == "sendevent /dev/input/event2 4 4 458831"
    mock_pn.assert_called_once()

    # download / upload happy paths
    dl_path = tmp_path / "dl.bin"
    assert await coord.async_download_file("/sdcard/dl.bin", str(dl_path)) == 5
    assert dl_path.read_bytes() == b"hello"
    assert await coord.async_upload_file(str(dl_path), "/sdcard/up.bin") == 5
    client.push_bytes.assert_awaited_once_with("/sdcard/up.bin", b"hello", timeout=30.0)

    # Disallowed path raises ServiceValidationError
    coord.hass.config.is_allowed_path = MagicMock(return_value=False)
    with pytest.raises(ServiceValidationError):
        await coord.async_download_file("/sdcard/dl.bin", "/etc/passwd")

    # ADB auth error translates to HomeAssistantError
    coord.hass.config.is_allowed_path = MagicMock(return_value=True)
    client.pull_bytes = AsyncMock(side_effect=AdbAuthError("denied"))
    with pytest.raises(HomeAssistantError):
        await coord.async_download_file("/sdcard/dl.bin", str(dl_path))

    # Extra services registered and callable
    await async_setup(coord.hass, {})
    for svc in (SERVICE_LEARN_SENDEVENT, SERVICE_DOWNLOAD, SERVICE_UPLOAD):
        assert coord.hass.services.has_service(DOMAIN, svc)
    handler_learn, _ = coord.hass.services.registered[(DOMAIN, SERVICE_LEARN_SENDEVENT)]
    res = await handler_learn(SimpleNamespace(data={"timeout": 2}))
    assert res == {"response": {"192.168.50.10": "sendevent /dev/input/event2 4 4 458831"}}
    handler_dl, _ = coord.hass.services.registered[(DOMAIN, SERVICE_DOWNLOAD)]
    client.pull_bytes = AsyncMock(return_value=b"hi")
    assert await handler_dl(SimpleNamespace(data={"device_path": "/a", "local_path": str(dl_path)})) == {
        "bytes": {"192.168.50.10": 2}
    }
    handler_ul, _ = coord.hass.services.registered[(DOMAIN, SERVICE_UPLOAD)]
    assert await handler_ul(SimpleNamespace(data={"device_path": "/b", "local_path": str(dl_path)})) == {
        "bytes": {"192.168.50.10": 2}
    }
