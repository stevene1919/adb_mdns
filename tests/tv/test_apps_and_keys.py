"""Unit tests for Layer 1 TV app catalogue and keycode resolution."""

from __future__ import annotations

from custom_components.adb_mdns.tv.apps import (
    DEFAULT_APP_ICON,
    app_icon,
    app_name,
    app_thumbnail,
    is_launcher,
    resolve_app,
)
from custom_components.adb_mdns.tv.keys import resolve_key


def test_resolve_key() -> None:
    """Test resolution of key names, aliases, and numeric values."""
    assert resolve_key("HOME") == 3
    assert resolve_key("home") == 3
    assert resolve_key("Back") == 4
    assert resolve_key("POWER") == 26
    assert resolve_key("sleep") == 223
    assert resolve_key("wakeup") == 224
    assert resolve_key("SELECT") == 23
    assert resolve_key("center") == 23
    assert resolve_key("ok") == 23
    assert resolve_key("VOLUME_UP") == 24
    assert resolve_key("MUTE") == 164
    assert resolve_key("YOUTUBE") == 190
    assert resolve_key("NETFLIX") == 191
    assert resolve_key("PRIME") == 195
    assert resolve_key("ASSIST") == 219
    assert resolve_key("TV") == 170
    assert resolve_key("LIVE") == 170
    assert resolve_key("HDMI1") == 243
    assert resolve_key("hdmi_2") == 244
    assert resolve_key("KEYCODE_DPAD_CENTER") == 23
    assert resolve_key("5") == 5
    assert resolve_key(66) == 66
    assert resolve_key("unknown_key_xyz") is None
    assert resolve_key("") is None


def test_apps_catalogue_icons_and_thumbnails() -> None:
    """Test app name mapping, icons, launcher detection, fuzzy resolution, and thumbnails."""
    assert app_name("com.netflix.ninja") == "Netflix"
    assert app_name("com.google.android.youtube.tv") == "YouTube"
    assert app_name("unknown.app.package") == "unknown.app.package"
    assert app_name(None) is None

    assert app_icon("com.netflix.ninja") == "mdi:netflix"
    assert app_icon("com.google.android.youtube.tv") == "mdi:youtube"
    assert app_icon("com.google.android.tvlauncher") == "mdi:television-guide"
    assert app_icon("unknown.app") == DEFAULT_APP_ICON
    assert app_icon(None) == DEFAULT_APP_ICON

    assert is_launcher("com.google.android.tvlauncher") is True
    assert is_launcher("com.google.android.apps.tv.launcherx") is True
    assert is_launcher("com.netflix.ninja") is False

    assert resolve_app("") is None
    assert resolve_app("Netflix") == "com.netflix.ninja"
    assert resolve_app("youtube") == "com.google.android.youtube.tv"
    assert resolve_app("com.plexapp.android") == "com.plexapp.android"
    assert resolve_app("Plex", installed=["com.plexapp.android"]) == "com.plexapp.android"
    assert resolve_app("com.custom.pkg", installed=["com.netflix.ninja"]) == "com.custom.pkg"
    assert resolve_app("Netf", installed=["com.netflix.ninja"]) == "com.netflix.ninja"
    assert resolve_app("Netflx", installed=["com.netflix.ninja"]) == "com.netflix.ninja"
    assert resolve_app("zzzzzz", installed=["com.netflix.ninja"]) is None

    thumb = app_thumbnail("com.netflix.ninja")
    assert thumb == "https://brands.home-assistant.io/_/netflix/logo.png"
    assert app_thumbnail("com.example.unknown_app_without_thumb") is None
