"""Mock stubs for Home Assistant component platforms."""

from __future__ import annotations

import sys
import types
from enum import StrEnum
from unittest.mock import MagicMock

ha = sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))
components = sys.modules.setdefault("homeassistant.components", types.ModuleType("homeassistant.components"))
ha.components = components  # type: ignore[attr-defined]

# media_player
if "homeassistant.components.media_player" not in sys.modules:
    mp = types.ModuleType("homeassistant.components.media_player")

    class MediaPlayerEntity:
        pass

    class MediaPlayerDeviceClass(StrEnum):
        TV = "tv"

    class MediaPlayerState(StrEnum):
        OFF = "off"
        ON = "on"
        PLAYING = "playing"
        PAUSED = "paused"
        BUFFERING = "buffering"
        IDLE = "idle"

    class MediaType(StrEnum):
        APP = "app"
        CHANNEL = "channel"
        URL = "url"

    class MediaClass(StrEnum):
        APP = "app"
        DIRECTORY = "directory"

    class MediaPlayerEntityFeature:
        TURN_ON = 1
        TURN_OFF = 2
        VOLUME_STEP = 4
        VOLUME_SET = 8
        VOLUME_MUTE = 16
        PLAY = 32
        PAUSE = 64
        STOP = 128
        NEXT_TRACK = 256
        PREVIOUS_TRACK = 512
        SELECT_SOURCE = 1024
        SELECT_SOUND_MODE = 2048
        PLAY_MEDIA = 4096
        BROWSE_MEDIA = 8192

    mp.MediaPlayerEntity = MediaPlayerEntity  # type: ignore[attr-defined]
    mp.MediaPlayerDeviceClass = MediaPlayerDeviceClass  # type: ignore[attr-defined]
    mp.MediaPlayerState = MediaPlayerState  # type: ignore[attr-defined]
    mp.MediaPlayerEntityFeature = MediaPlayerEntityFeature  # type: ignore[attr-defined]
    mp.MediaType = MediaType  # type: ignore[attr-defined]
    mp.MediaClass = MediaClass  # type: ignore[attr-defined]
    components.media_player = mp  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.media_player"] = mp

    bm = types.ModuleType("homeassistant.components.media_player.browse_media")

    class BrowseMedia:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    bm.BrowseMedia = BrowseMedia  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.media_player.browse_media"] = bm

# remote
if "homeassistant.components.remote" not in sys.modules:
    rem = types.ModuleType("homeassistant.components.remote")

    class RemoteEntity:
        pass

    rem.RemoteEntity = RemoteEntity  # type: ignore[attr-defined]
    components.remote = rem  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.remote"] = rem

# sensor
if "homeassistant.components.sensor" not in sys.modules:
    sen = types.ModuleType("homeassistant.components.sensor")

    class SensorEntity:
        pass

    class SensorDeviceClass(StrEnum):
        TEMPERATURE = "temperature"
        DATA_SIZE = "data_size"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"

    sen.SensorEntity = SensorEntity  # type: ignore[attr-defined]
    sen.SensorDeviceClass = SensorDeviceClass  # type: ignore[attr-defined]
    sen.SensorStateClass = SensorStateClass  # type: ignore[attr-defined]
    components.sensor = sen  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.sensor"] = sen

# binary_sensor
if "homeassistant.components.binary_sensor" not in sys.modules:
    bsen = types.ModuleType("homeassistant.components.binary_sensor")

    class BinarySensorEntity:
        pass

    class BinarySensorDeviceClass(StrEnum):
        CONNECTIVITY = "connectivity"
        RUNNING = "running"

    bsen.BinarySensorEntity = BinarySensorEntity  # type: ignore[attr-defined]
    bsen.BinarySensorDeviceClass = BinarySensorDeviceClass  # type: ignore[attr-defined]
    components.binary_sensor = bsen  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.binary_sensor"] = bsen

# button
if "homeassistant.components.button" not in sys.modules:
    btn = types.ModuleType("homeassistant.components.button")

    class ButtonEntity:
        pass

    class ButtonDeviceClass(StrEnum):
        RESTART = "restart"

    btn.ButtonEntity = ButtonEntity  # type: ignore[attr-defined]
    btn.ButtonDeviceClass = ButtonDeviceClass  # type: ignore[attr-defined]
    components.button = btn  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.button"] = btn

# switch
if "homeassistant.components.switch" not in sys.modules:
    sw = types.ModuleType("homeassistant.components.switch")

    class SwitchEntity:
        pass

    sw.SwitchEntity = SwitchEntity  # type: ignore[attr-defined]
    components.switch = sw  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.switch"] = sw

# diagnostics
if "homeassistant.components.diagnostics" not in sys.modules:
    diag = types.ModuleType("homeassistant.components.diagnostics")
    diag.async_redact_data = lambda data, to_redact: {  # type: ignore[attr-defined]
        k: ("**REDACTED**" if k in to_redact else v) for k, v in data.items()
    }
    components.diagnostics = diag  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.diagnostics"] = diag

# zeroconf
if "homeassistant.components.zeroconf" not in sys.modules:
    zc = types.ModuleType("homeassistant.components.zeroconf")
    zc.async_get_async_zeroconf = lambda hass: MagicMock(zeroconf=None)  # type: ignore[attr-defined]
    components.zeroconf = zc  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.zeroconf"] = zc

# repairs
if "homeassistant.components.repairs" not in sys.modules:
    rep = types.ModuleType("homeassistant.components.repairs")

    class RepairsFlow:
        pass

    rep.RepairsFlow = RepairsFlow  # type: ignore[attr-defined]
    components.repairs = rep  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.repairs"] = rep
