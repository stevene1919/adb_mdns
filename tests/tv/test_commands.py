"""Unit tests for Layer 1 TV shell command builders."""

from __future__ import annotations

import shlex
import shutil
import subprocess

import pytest

from custom_components.adb_mdns.tv.commands import (
    CMD_POLL_STATUS,
    bluetooth_device_slice_cmd,
    build_health_command,
    build_status_poll_command,
    input_text,
    learn_sendevent_cmd,
    q,
    search,
    settings_put,
    strip_adb_shell_prefix,
    volume_adjust,
    volume_set,
)
from custom_components.adb_mdns.tv.parser import parse_bluetooth


def test_shell_commands_generation() -> None:
    """Test safe shell quoting, command generation, and prefix stripping."""
    assert q("netflix's") == shlex.quote("netflix's")
    assert search("Stranger Things", "youtube") == (
        "am start -a android.intent.action.VIEW -d "
        "'https://www.youtube.com/results?search_query=Stranger+Things' -p com.google.android.youtube.tv 2>&1"
    )
    assert search("weather", "global") == "am start -a android.search.action.GLOBAL_SEARCH --es query weather 2>&1"
    assert input_text("Hello World!") == "input text 'Hello%sWorld!'"
    assert settings_put("global", "window_animation_scale", 0) == "settings put global window_animation_scale 0"
    assert volume_set(15) == "cmd media_session volume --stream 3 --set 15 2>/dev/null"
    assert volume_adjust("raise") == "cmd media_session volume --stream 3 --adj raise 2>/dev/null"
    assert "dumpsys power 2>&1 | awk" in CMD_POLL_STATUS
    assert "dumpsys window windows | grep -m1 -E 'mCurrentFocus|mFocusedApp|imeLayeringTarget" in CMD_POLL_STATUS
    assert "dumpsys audio | awk" in CMD_POLL_STATUS
    assert "##AUDIO_STATE" in CMD_POLL_STATUS
    assert "releasing player piid:" in CMD_POLL_STATUS
    assert "stat -f -c '%a %b %S' /data" in build_health_command(include_inputs=True)
    assert "content://com.android.tv.settings.accessories.sliceprovider/device/04:00:6E:D1:CF:17" in (
        bluetooth_device_slice_cmd("04:00:6E:D1:CF:17", "Steven's Pixel Buds Pro 2")
    )
    assert strip_adb_shell_prefix("adb shell dumpsys power") == "dumpsys power"
    assert strip_adb_shell_prefix("ADB SHELL  echo 1") == "echo 1"
    assert strip_adb_shell_prefix("echo 1") == "echo 1"
    assert "sleep 1 " in learn_sendevent_cmd(0)
    assert "sleep 30 " in learn_sendevent_cmd(99)


def test_build_status_poll_command() -> None:
    """Verify build_status_poll_command includes TVIN only for TV panels."""
    cmd_tv = build_status_poll_command(is_tv=True)
    cmd_dongle = build_status_poll_command(is_tv=False)
    assert "##TVIN" in cmd_tv
    assert "##TVIN" not in cmd_dongle
    assert "##POWER" in cmd_dongle
    assert "##IME" in cmd_dongle


def test_health_command_single_pass_bounded_bluetooth() -> None:
    """Verify build_health_command runs dumpsys bluetooth_manager once with bounded awk."""
    cmd = build_health_command(include_inputs=True)
    assert cmd.count("dumpsys bluetooth_manager") == 1
    assert "dumpsys bluetooth_manager 2>/dev/null | awk" in cmd

    sh_bin = shutil.which("sh")
    awk_bin = shutil.which("awk")
    if not sh_bin or not awk_bin:
        pytest.skip("sh/awk not available in test environment")

    bt_section = cmd.split("echo '##BT'; ", 1)[1].split("; echo '##BTIN'", 1)[0]
    awk_cmd = f"{awk_bin} " + bt_section.split(" | awk ", 1)[1]
    unbonded_lines = "".join(
        f"    XX:XX:XX:XX:{i:02X}:00 last_active_time=0 {{profile connection policy(A2DP=-1|HID_HOST=-1)}}\n"
        for i in range(300)
    )
    sample_dump = (
        "  enabled: true\n"
        "  Bonded devices:\n"
        "    11:22:33:44:55:66 [  LE  ] SHIELD Remote\n"
        "    AA:BB:CC:DD:EE:FF [ DUAL ] Steven's Pixel Buds Pro 2\n"
        "\n"
        + unbonded_lines
        + "    XX:XX:XX:XX:55:66 last_active_time=4 {profile connection policy(A2DP=-1|HID_HOST=100), custom metadata(big=blob)}\n"
        + "    XX:XX:XX:XX:EE:FF last_active_time=0 {profile connection policy(A2DP=100|HEADSET=100|HID_HOST=100), custom metadata(big=blob)}\n"
        + "  === A2dpStateMachine for XX:XX:XX:XX:EE:FF ===\n"
        + "    mConnectionState: CONNECTED\n"
        + "  mActiveDevice: XX:XX:XX:XX:EE:FF\n"
        + "    XX:XX:XX:XX:55:66 : 2\n"
    )
    proc = subprocess.run([sh_bin, "-c", awk_cmd], input=sample_dump, text=True, capture_output=True, check=True)
    assert len(proc.stdout) < 1024
    assert "big=blob" not in proc.stdout

    parsed = parse_bluetooth(proc.stdout, "")
    assert parsed is not None
    assert parsed["enabled"] is True
    by_addr = {d["address"]: d for d in parsed["devices"]}
    assert by_addr["11:22:33:44:55:66"]["type"] == "input"
    assert by_addr["AA:BB:CC:DD:EE:FF"]["type"] == "audio"
    assert by_addr["AA:BB:CC:DD:EE:FF"]["connected"] is True
