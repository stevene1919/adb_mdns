"""Home Assistant entity harness helpers for end-to-end journey tests."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
from unittest.mock import MagicMock

from custom_components.adb_mdns.binary_sensor import (
    AndroidTvAdbConnectedBinarySensor,
    AndroidTvAdbInUseBinarySensor,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.media_player import AndroidTvAdbMediaPlayer
from custom_components.adb_mdns.remote import AndroidTvAdbRemote
from custom_components.adb_mdns.sensor import (
    AndroidTvAdbBluetoothDevicesSensor,
    AndroidTvAdbCurrentAppSensor,
)
from custom_components.adb_mdns.sensor.diagnostic import AndroidTvAdbTemperatureSensor
from custom_components.adb_mdns.switch import AndroidTvAdbUiAnimationsSwitch
from tests.conftest import build_mock_entry, build_mock_hass
from tests.journeys.fake_tv import FakeAdbClient, FakeAndroidTv


@dataclass
class BoundEntities:
    """Real Home Assistant entities wired to a live coordinator for journey testing."""

    media_player: AndroidTvAdbMediaPlayer
    remote: AndroidTvAdbRemote
    current_app: AndroidTvAdbCurrentAppSensor
    bluetooth_devices: AndroidTvAdbBluetoothDevicesSensor
    temperature: AndroidTvAdbTemperatureSensor
    adb_connected: AndroidTvAdbConnectedBinarySensor
    in_use: AndroidTvAdbInUseBinarySensor
    ui_animations: AndroidTvAdbUiAnimationsSwitch


def bind_tv_entities(entry: Any, coordinator: AndroidTvAdbCoordinator) -> BoundEntities:
    """Instantiate real HA entities backed by ``coordinator``."""
    return BoundEntities(
        media_player=AndroidTvAdbMediaPlayer(coordinator, entry),
        remote=AndroidTvAdbRemote(coordinator, entry),
        current_app=AndroidTvAdbCurrentAppSensor(coordinator, entry),
        bluetooth_devices=AndroidTvAdbBluetoothDevicesSensor(coordinator, entry),
        temperature=AndroidTvAdbTemperatureSensor(coordinator, entry),
        adb_connected=AndroidTvAdbConnectedBinarySensor(coordinator, entry),
        in_use=AndroidTvAdbInUseBinarySensor(coordinator, entry),
        ui_animations=AndroidTvAdbUiAnimationsSwitch(coordinator, entry),
    )


def make_journey_stack(
    tv: FakeAndroidTv,
    options: dict[str, Any] | None = None,
) -> tuple[MagicMock, MagicMock, AndroidTvAdbCoordinator, BoundEntities]:
    """Create a wired hass, entry, coordinator, and BoundEntities stack backed by FakeAndroidTv."""
    hass = build_mock_hass()
    hass.loop = asyncio.get_running_loop()
    hass.async_create_task = lambda coro: asyncio.create_task(coro)
    entry = build_mock_entry(
        entry_id="journey_entry_1",
        host=tv.host,
        port=tv.port,
        serial=tv.serialno,
        options=options,
    )
    entry.async_create_background_task = lambda _hass, coro, name=None: asyncio.create_task(coro, name=name)
    client = FakeAdbClient(tv)
    coord = AndroidTvAdbCoordinator(hass, entry, client)  # type: ignore[arg-type]
    entry.runtime_data = coord
    hass.data["adb_mdns"] = {entry.entry_id: coord}
    hass.config_entries.async_entries.return_value = [entry]
    hass.config_entries.async_loaded_entries.return_value = [entry]
    entities = bind_tv_entities(entry, coord)
    return hass, entry, coord, entities
