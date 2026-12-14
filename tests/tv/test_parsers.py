"""Unit tests for Layer 1 TV dumpsys/shell parsers."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from custom_components.adb_mdns.tv.parser import (
    INPUT_SEPARATOR,
    cpu_percent,
    current_position,
    input_fallback_key,
    input_passthrough_uri,
    open_apps,
    parse_active_hdmi,
    parse_audio,
    parse_audio_playback_state,
    parse_awake,
    parse_bluetooth,
    parse_cpu_times,
    parse_device_properties,
    parse_float_setting,
    parse_foreground,
    parse_getevent_output,
    parse_keyboard_text,
    parse_kv,
    parse_media_sessions,
    parse_meminfo,
    parse_packages,
    parse_recents,
    parse_storage,
    parse_thermal,
    parse_tv_inputs,
    parse_volume_get,
    parse_wake_lock_size,
    pick_media_session,
    split_sections,
    valid_input_id,
)
from custom_components.adb_mdns.tv.parser.inputs import TvInput
from custom_components.adb_mdns.tv.parser.system import _match_bt_device


def test_split_sections_kv_and_packages() -> None:
    """Test section delimiter, key-value, and package list parsing."""
    sample = "##POWER\nmWakefulness=Awake\n##ACT\ntopResumedActivity=com.netflix.ninja/.MainActivity\n##EMPTY\n"
    sections = split_sections(sample)
    assert "POWER" in sections and "ACT" in sections and "EMPTY" in sections
    assert "mWakefulness=Awake" in sections["POWER"]

    kv = parse_kv("NAME=Living Room TV\nMFG=Sony\nMODEL=BRAVIA 4K\nBUILD=null\n")
    assert kv == {"NAME": "Living Room TV", "MFG": "Sony", "MODEL": "BRAVIA 4K", "BUILD": ""}
    assert parse_packages("package:com.netflix.ninja\npackage:com.google.android.youtube.tv\n") == [
        "com.google.android.youtube.tv",
        "com.netflix.ninja",
    ]
    assert parse_float_setting(None, 1.0) == 1.0
    assert parse_float_setting("bad", 2.0) == 2.0
    assert parse_float_setting("3.5") == 3.5


def test_parse_device_properties() -> None:
    """Test device property parsing and Android 14 Wi-Fi MAC fallback."""
    output = (
        "##PROPS\nNAME=Shield TV Pro\nMFG=NVIDIA\nMODEL=SHIELD Android TV\nVER=11\nSDK=30\n"
        "SERIAL=0420000000000000\nBUILD=P3431_9.1.1\n"
        "##LINK\n1: lo: <LOOPBACK> link/loopback 00:00:00:00:00:00\n"
        "2: eth0: <BROADCAST,MULTICAST> link/ether 00:04:4b:ea:01:23\n"
        "##ADDR\n2: eth0    inet 192.168.50.150/24\n"
    )
    props = parse_device_properties(output, host="192.168.50.150")
    assert props["mac"] == "00:04:4b:ea:01:23"
    assert props["interface"] == "eth0"

    output_a14 = (
        "##PROPS\nNAME=Sabrina\nMFG=Google\nMODEL=Chromecast\n##LINK\n##ADDR\n"
        "##WIFI_MAC\nwifi_sta_factory_mac_address=30:fd:38:ad:29:e4\n"
    )
    props_a14 = parse_device_properties(output_a14, host="192.168.50.10")
    assert props_a14["mac"] == "30:fd:38:ad:29:e4"
    assert props_a14["interface"] == "wlan0"


def test_parse_awake_foreground_wakelock_and_getevent() -> None:
    """Test power state, foreground activity, wake_lock_size, and getevent parsing."""
    assert parse_awake("mWakefulness=Awake\nDisplay Power: state=ON") is True
    assert parse_awake("mWakefulness=Asleep\nDisplay Power: state=OFF") is False
    assert parse_awake("Display Power: state=ON") is True
    assert parse_awake("Display Power: state=OFF") is False
    assert parse_awake("Failed to write while dumping service") is None
    assert parse_wake_lock_size("  mWakefulness=Awake\nWake Locks: size=2\n") == 2
    assert parse_wake_lock_size("  mWakefulness=Awake\n") is None
    assert parse_getevent_output("/dev/input/event1: 0001 0066 00000001\nignore\n") == (
        "sendevent /dev/input/event1 1 102 1"
    )

    assert parse_foreground("topResumedActivity: ActivityRecord{abcdef0 u0 com.disney.disneyplus/com.disney.Main}") == (
        "com.disney.disneyplus"
    )
    assert parse_foreground("mResumedActivity: ActivityRecord{12345 u0 com.plexapp.android/.Main}") == (
        "com.plexapp.android"
    )
    assert parse_foreground("", "mCurrentFocus=Window{54321 u0 org.videolan.vlc/.VideoPlayer}") == "org.videolan.vlc"
    assert parse_foreground("", "mFocusedApp=ActivityRecord{abc u0 com.netflix.ninja/.Main t12}") == "com.netflix.ninja"
    assert parse_foreground("", "imeLayeringTarget in display# 0 Window{f6b u0 org.xbmc.kodi/.Main}") == "org.xbmc.kodi"


def test_parse_media_sessions_and_pick_preference() -> None:
    """Test dumpsys media_session metadata, extrapolation, and foreground preference."""
    sample = (
        "  package=com.spotify.tv.android\n"
        "  active=true\n"
        "  state=PlaybackState {state=3, position=45000, speed=1.0, updated=100000, actions=517}\n"
        "  metadata: size=3, description=Bohemian Rhapsody, Queen, A Night at the Opera\n"
    )
    sessions = parse_media_sessions(sample)
    assert len(sessions) == 1
    assert sessions[0].title == "Bohemian Rhapsody"
    assert current_position(sessions[0], uptime_ms=105000) == pytest.approx(50.0, 0.1)
    assert pick_media_session(sessions, "com.spotify.tv.android") == sessions[0]

    sample_a14 = (
        "  package=org.xbmc.kodi\n"
        "  active=false\n"
        "  state=PlaybackState {state=STOPPED(1), position=0, speed=0.0, updated=2567275, actions=-1}\n"
    )
    assert pick_media_session(parse_media_sessions(sample_a14), "org.xbmc.kodi") is None

    two_same = (
        "  package=com.google.android.youtube.tv\n  active=true\n"
        "  state=PlaybackState {state=0, position=0, speed=0.0, updated=0, actions=0}\n"
        "  package=com.google.android.youtube.tv\n  active=true\n"
        "  state=PlaybackState {state=3, position=12000, speed=1.0, updated=100000, actions=517}\n"
        "  metadata: size=2, description=Cinema Test, Creator\n"
    )
    chosen = pick_media_session(parse_media_sessions(two_same), "com.google.android.youtube.tv")
    assert chosen is not None and chosen.state == 3 and chosen.title == "Cinema Test"


def test_parse_audio_and_playback_state() -> None:
    """Test dumpsys audio STREAM_MUSIC, ##AUDIO_STATE, and volume --get."""
    audio = parse_audio(
        "- STREAM_MUSIC:\n   Muted: false\n   Max: 25\n   Devices: hdmi_arc,speaker\n   (hdmi_arc): 18\n"
    )
    assert audio.max_volume == 25 and audio.muted is False and audio.volume == 18 and audio.output_name == "HDMI ARC"

    sample_hdmi = (
        "- STREAM_MUSIC:\n   Muted: false\n   Max: 25\n   streamVolume:14\n"
        "   Current: 2 (speaker): 25, 400 (hdmi): 14\n   Devices: hdmi(400)\n"
    )
    assert parse_audio(sample_hdmi).output_name == "HDMI"
    assert parse_audio("- STREAM_MUSIC:\n   Devices: speaker(2)\n").output_name == "TV Speaker"
    assert parse_audio("- STREAM_MUSIC:\n   Devices: bt_a2dp(80)\n").output_name == "Bluetooth"
    assert parse_volume_get("volume is 12 in range [0..25]") == (12, 0, 25)

    assert (
        parse_audio_playback_state(
            "  AudioPlaybackConfiguration piid:42 state:started usage=USAGE_MEDIA\n12-03 releasing player piid:1167\n"
        )
        == "playing"
    )
    assert (
        parse_audio_playback_state("  AudioPlaybackConfiguration piid:42 state:paused usage=USAGE_GAME\n") == "paused"
    )
    assert (
        parse_audio_playback_state(
            "  AudioPlaybackConfiguration piid:87 state:started usage=USAGE_ASSISTANCE_SONIFICATION"
        )
        is None
    )
    assert parse_audio_playback_state("player piid:1087 event:started") == "playing"
    assert parse_audio_playback_state("player piid:1087 state:paused") == "paused"
    assert parse_audio_playback_state("player piid:1087 event:stopped") == "idle"
    assert parse_audio_playback_state("") is None


def test_parse_keyboard_inputs_and_system_health() -> None:
    """Test keyboard, TV/CEC inputs, recents, thermal, meminfo, storage, CPU, and Bluetooth."""
    assert parse_keyboard_text("mInputShown=true\ninputType=0x11 fieldId=123") is True
    assert parse_keyboard_text("mInputShown=false\ninputType=0x0 fieldId=0") is False
    assert parse_active_hdmi("ResourceClientProfile{hdmi_port=2}") == 2
    assert parse_active_hdmi("ResourceClientProfile{}") is None
    assert TvInput(id="hw1", kind="hdmi", port=1, device="PS5", label="HDMI 1 · PS5").as_dict()["device"] == "PS5"
    assert (input_fallback_key("av", 1), input_fallback_key("component", 1), input_fallback_key("vga", 1)) == (
        247,
        249,
        251,
    )
    assert input_fallback_key("other", 1) == 0

    with patch("custom_components.adb_mdns.tv.parser.inputs._parse_tv_inputs", side_effect=RuntimeError("err")):
        assert parse_tv_inputs("x") == []
    raw_inputs = (
        "TvInputHardwareInfo {id=1, type=9, cable_connection_status=1}\n"
        "TvInputHardwareInfo {id=2, type=3}\nTvInputHardwareInfo {id=3, type=6}\n"
        "TvInputHardwareInfo {id=4, type=7}\nTvInputHardwareInfo {id=5, type=8}\n"
        "TvInputInfo{id=com.tv/.Hdmi/HW1}\nTvInputInfo{id=com.tv/.Composite/HW2}\n"
        "TvInputInfo{id=com.tv/.Component/HW3}\nTvInputInfo{id=com.tv/.Vga/HW4}\n"
        "TvInputInfo{id=com.tv/.Other/HW5}\nTvInputInfo{id=com.tv/.DtvTuner}\n"
        f"{INPUT_SEPARATOR}\n"
        "display_name: Apple TV, logical_address: 4, port_id: 1, physical_address: 0x1000\n"
    )
    parsed_inputs = parse_tv_inputs(raw_inputs, with_cec=True)
    assert any(i.kind == "tuner" for i in parsed_inputs)
    assert any(i.label == "VGA" for i in parsed_inputs)
    assert valid_input_id("com.tv/.Hdmi/HW1") is True
    assert input_passthrough_uri("com.tv/.Hdmi/HW1") == "content://android.media.tv/passthrough/com.tv%2F.Hdmi%2FHW1"

    tasks = parse_recents(
        "* Recent #1: Task{123 #1 type=standard A=com.netflix.ninja}\n"
        "   mActivityComponent=com.netflix.ninja/.Main\n   mRootProcess=ProcessRecord{789}\n"
        "* Recent #2: Task{124 #2 type=home A=com.google.android.tvlauncher}\n"
    )
    assert open_apps(tasks) == ["com.netflix.ninja"]
    assert parse_meminfo("MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n") == (2048000, 1024000)
    assert parse_meminfo("invalid") is None
    assert parse_storage("500000 1000000 4096") == (500000 * 4096, 1000000 * 4096)
    assert parse_storage("1 2") is None
    assert cpu_percent(parse_cpu_times("cpu 100 20 50 830 0 0 0 0"), parse_cpu_times("cpu 150 25 75 850 0 0 0 0")) == (
        pytest.approx(80.0, 0.5)
    )
    assert cpu_percent(None, (10, 100)) is None and cpu_percent((50, 100), (40, 100)) is None
    assert parse_cpu_times("cpu 1 2") is None

    th = parse_thermal("Temperature{mValue=30.0, mType=2, mName=batt}\n", "bad\nsoc 42500\nambient 31\n")
    assert th is not None and th.temperatures["soc"] == 42.5 and th.temperatures["ambient"] == 31.0
    assert parse_thermal("", "") is None

    assert _match_bt_device({"AA:BB:CC:DD:EE:FF": {"name": "X"}}, "XX:XX:XX:XX:EE:FF") == {"name": "X"}
    assert _match_bt_device({}, "11:22:33:44:55:66") is None
    bt_parsed = parse_bluetooth(
        "enabled: true\nBonded devices:\n  AA:BB:CC:DD:EE:FF Sony [BR/EDR]\n  XX:XX:XX:XX:XX:XX Masked\n"
        "profile connection policy(AA:BB:CC:DD:EE:FF): A2DP=100\n"
        "=== A2dpStateMachine for AA:BB:CC:DD:EE:FF\n  mConnectionState: CONNECTED\n",
        "badline\nExtraKB|other\n",
    )
    assert bt_parsed is not None and bt_parsed["enabled"] is True and len(bt_parsed["devices"]) == 2
