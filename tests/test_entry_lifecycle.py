"""Tests for adb_mdns config entry lifecycle: setup, unload, multi-tenancy, and migrations."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant

from custom_components.adb_mdns import (
    DOMAIN,
    PLATFORMS,
    async_migrate_device_identifiers,
    async_migrate_entity_unique_ids,
    async_remove_config_entry_device,
    async_setup_entry,
    async_unload_entry,
    update_listener,
)
from custom_components.adb_mdns.const import (
    CONF_PRIVATE_KEY,
    CONF_SCAN_INTERVAL,
    CONF_SCREENCAP_INTERVAL,
    SERVICE_ADB_COMMAND,
    SERVICE_CONNECT_BLUETOOTH,
    SERVICE_DISCONNECT_BLUETOOTH,
    SERVICE_LAUNCH_APP,
    SERVICE_PAIR_BLUETOOTH,
    SERVICE_SEARCH,
    SERVICE_SEND_KEY,
    SERVICE_SEND_KEY_SEQUENCE,
    SERVICE_SEND_TEXT_INPUT,
    SERVICE_START_SCREENSAVER,
    SERVICE_STOP_APP,
    SERVICE_TRIM_CACHES,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator

ALL_SERVICES = {
    SERVICE_ADB_COMMAND,
    SERVICE_SEND_KEY,
    SERVICE_SEND_KEY_SEQUENCE,
    SERVICE_LAUNCH_APP,
    SERVICE_STOP_APP,
    SERVICE_SEND_TEXT_INPUT,
    SERVICE_SEARCH,
    SERVICE_TRIM_CACHES,
    SERVICE_START_SCREENSAVER,
    SERVICE_PAIR_BLUETOOTH,
    SERVICE_CONNECT_BLUETOOTH,
    SERVICE_DISCONNECT_BLUETOOTH,
}


class FakeServices:
    """Minimal stand-in for hass.services that records register/unregister calls."""

    def __init__(self) -> None:
        self.registered: dict[tuple[str, str], tuple[object, dict[str, object]]] = {}

    def has_service(self, domain: str, service: str) -> bool:
        return (domain, service) in self.registered

    def async_register(self, domain: str, service: str, handler: object, **kwargs: object) -> None:
        self.registered[(domain, service)] = (handler, kwargs)

    def async_remove(self, domain: str, service: str) -> None:
        self.registered.pop((domain, service), None)


def _build_mock_entry(
    entry_id: str = "entry_test_123",
    host: str = "192.168.50.10",
    port: int = 33617,
    serial: str = "SERIAL_TEST_123",
) -> MagicMock:
    """Construct a mock ConfigEntry for Android TV ADB."""
    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = entry_id
    entry.title = f"Living Room TV ({host})"
    entry.data = {
        CONF_HOST: host,
        CONF_PORT: port,
        CONF_PRIVATE_KEY: "MOCK_PEM_DATA",
        "serialno": serial,
    }
    entry.options = {}
    entry.runtime_data = None
    entry.add_update_listener = MagicMock()
    entry.async_on_unload = MagicMock()
    return entry


def _build_hass() -> MagicMock:
    """Construct a mock HomeAssistant instance with FakeServices and config_entries."""
    hass = MagicMock(spec=HomeAssistant)
    hass.data = {}
    hass.services = FakeServices()
    hass.bus = MagicMock()
    hass.bus.async_listen_once = MagicMock(return_value=MagicMock())
    hass.config_entries = MagicMock()
    hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=True)
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.config_entries.async_reload = AsyncMock()
    return hass


@pytest.mark.anyio
async def test_entry_setup_success() -> None:
    """Test full entry setup registering coordinator, platforms, services, and listeners."""
    hass = _build_hass()
    entry = _build_mock_entry()

    with (
        patch("custom_components.adb_mdns.load_private_key", return_value=MagicMock()),
        patch.object(AndroidTvAdbCoordinator, "async_setup", new_callable=AsyncMock) as mock_setup,
        patch.object(
            AndroidTvAdbCoordinator, "async_config_entry_first_refresh", new_callable=AsyncMock
        ) as mock_refresh,
        patch.object(AndroidTvAdbCoordinator, "async_update_device_registry") as mock_update_reg,
    ):
        result = await async_setup_entry(hass, entry)
        assert result is True

        # Verify coordinator initialization
        mock_setup.assert_awaited_once()
        mock_refresh.assert_awaited_once()
        mock_update_reg.assert_called_once()

        # Verify coordinator state storage
        assert isinstance(entry.runtime_data, AndroidTvAdbCoordinator)
        assert hass.data[DOMAIN][entry.entry_id] is entry.runtime_data

        # Verify platform forwarding
        hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(entry, PLATFORMS)

        # Verify services registration
        registered_services = {service for domain, service in hass.services.registered if domain == DOMAIN}
        assert registered_services == ALL_SERVICES

        # Verify update listener & EVENT_HOMEASSISTANT_STOP registration
        hass.bus.async_listen_once.assert_called_once()
        stop_event, stop_cb = hass.bus.async_listen_once.call_args[0]
        assert stop_event == EVENT_HOMEASSISTANT_STOP
        entry.add_update_listener.assert_called_once_with(update_listener)
        assert entry.async_on_unload.call_count == 3

        with patch.object(entry.runtime_data, "async_unload", new_callable=AsyncMock) as mock_stop_unload:
            await stop_cb(MagicMock())
            mock_stop_unload.assert_awaited_once()


@pytest.mark.anyio
async def test_entry_unload_success() -> None:
    """Test entry unload tears down coordinator, platforms, and services when last entry is removed."""
    hass = _build_hass()
    entry = _build_mock_entry()

    with (
        patch("custom_components.adb_mdns.load_private_key", return_value=MagicMock()),
        patch.object(AndroidTvAdbCoordinator, "async_setup", new_callable=AsyncMock),
        patch.object(AndroidTvAdbCoordinator, "async_config_entry_first_refresh", new_callable=AsyncMock),
        patch.object(AndroidTvAdbCoordinator, "async_unload", new_callable=AsyncMock) as mock_unload,
        patch.object(AndroidTvAdbCoordinator, "async_update_device_registry"),
    ):
        # 1. Setup entry
        await async_setup_entry(hass, entry)
        assert entry.entry_id in hass.data[DOMAIN]
        assert len(hass.services.registered) == len(ALL_SERVICES)

        # 2. Unload entry
        unload_result = await async_unload_entry(hass, entry)
        assert unload_result is True

        # Verify coordinator unloaded and platforms unloaded
        mock_unload.assert_awaited_once()
        hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, PLATFORMS)

        # Verify entry cleaned up from hass.data
        assert entry.entry_id not in hass.data[DOMAIN]
        assert hass.data[DOMAIN] == {}

        # Verify services unregistered since no entries remain
        registered_services = {service for domain, service in hass.services.registered if domain == DOMAIN}
        assert registered_services == set()


@pytest.mark.anyio
async def test_multi_entry_service_survival() -> None:
    """Test services survive unloading one entry if another entry is still registered (multi-tenancy)."""
    hass = _build_hass()
    entry1 = _build_mock_entry(entry_id="entry_bedroom", host="192.168.50.11")
    entry2 = _build_mock_entry(entry_id="entry_living_room", host="192.168.50.12")

    with (
        patch("custom_components.adb_mdns.load_private_key", return_value=MagicMock()),
        patch.object(AndroidTvAdbCoordinator, "async_setup", new_callable=AsyncMock),
        patch.object(AndroidTvAdbCoordinator, "async_config_entry_first_refresh", new_callable=AsyncMock),
        patch.object(AndroidTvAdbCoordinator, "async_unload", new_callable=AsyncMock),
        patch.object(AndroidTvAdbCoordinator, "async_update_device_registry"),
    ):
        # Setup both entries
        await async_setup_entry(hass, entry1)
        await async_setup_entry(hass, entry2)

        assert len(hass.data[DOMAIN]) == 2
        assert len(hass.services.registered) == len(ALL_SERVICES)

        # Unload entry1: services MUST still be registered because entry2 is active
        await async_unload_entry(hass, entry1)
        assert entry1.entry_id not in hass.data[DOMAIN]
        assert entry2.entry_id in hass.data[DOMAIN]
        assert len(hass.services.registered) == len(ALL_SERVICES)

        # Unload entry2: now that hass.data[DOMAIN] is empty, services MUST be unregistered
        await async_unload_entry(hass, entry2)
        assert hass.data[DOMAIN] == {}
        assert len(hass.services.registered) == 0


@pytest.mark.anyio
async def test_update_listener_applies_live_and_reloads_when_unloaded() -> None:
    """Options update applies live to active coordinator without reload, or reloads if unloaded."""
    from datetime import timedelta

    hass = _build_hass()
    entry = _build_mock_entry()
    entry.options = {CONF_SCAN_INTERVAL: 3, CONF_SCREENCAP_INTERVAL: 0}

    # 1. Active coordinator -> updates in-place with zero reload
    coord = AndroidTvAdbCoordinator(hass, entry, MagicMock())
    coord._last_screencap_bytes = b"\x89PNGold"
    coord._last_screencap_hash = "old"
    coord.data = {"screencap_bytes": b"\x89PNGold", "screencap_hash": "old"}
    coord.async_update_listeners = MagicMock()  # type: ignore[method-assign]
    entry.runtime_data = coord

    await update_listener(hass, entry)
    hass.config_entries.async_reload.assert_not_awaited()
    assert coord.update_interval == timedelta(seconds=3)
    assert coord._last_screencap_bytes is None
    assert coord._last_screencap_hash is None
    assert coord.data["screencap_bytes"] is None
    coord.async_update_listeners.assert_called_once()

    # 2. No coordinator -> falls back to async_reload
    entry.runtime_data = None
    hass.data[DOMAIN] = {}
    await update_listener(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)


@pytest.mark.anyio
async def test_entry_unload_fallback_without_runtime_data() -> None:
    """Test async_unload_entry falls back to hass.data[DOMAIN] when entry.runtime_data is missing."""
    hass = _build_hass()
    entry = _build_mock_entry()
    entry.runtime_data = None

    mock_coordinator = MagicMock(spec=AndroidTvAdbCoordinator)
    mock_coordinator.async_unload = AsyncMock()

    hass.data[DOMAIN] = {entry.entry_id: mock_coordinator}

    unload_ok = await async_unload_entry(hass, entry)
    assert unload_ok is True
    mock_coordinator.async_unload.assert_awaited_once()
    assert entry.entry_id not in hass.data[DOMAIN]


@pytest.mark.anyio
async def test_entry_unload_when_coordinator_is_none() -> None:
    """Test async_unload_entry handles missing coordinator cleanly without error."""
    hass = _build_hass()
    entry = _build_mock_entry()
    entry.runtime_data = None
    hass.data[DOMAIN] = {}

    unload_ok = await async_unload_entry(hass, entry)
    assert unload_ok is True


@pytest.mark.anyio
async def test_device_identifier_migration_with_entry_serial() -> None:
    """Test async_migrate_device_identifiers merges entry.entry_id and serialno from entry.data."""
    hass = MagicMock()
    entry = _build_mock_entry(entry_id="test_entry_id", serial="DEVICE_SN_999")

    mock_dev = MagicMock()
    mock_dev.id = "dev_id_1"
    mock_dev.serial_number = None
    mock_dev.identifiers = set()

    mock_dev_reg = MagicMock()
    mock_dev_reg.async_update_device = MagicMock()

    with (
        patch("homeassistant.helpers.device_registry.async_get", return_value=mock_dev_reg),
        patch("homeassistant.helpers.device_registry.async_entries_for_config_entry", return_value=[mock_dev]),
    ):
        async_migrate_device_identifiers(hass, entry)

        mock_dev_reg.async_update_device.assert_called_once_with(
            "dev_id_1",
            new_identifiers={(DOMAIN, "test_entry_id"), (DOMAIN, "DEVICE_SN_999")},
        )


@pytest.mark.anyio
async def test_device_identifier_migration_with_dev_serial() -> None:
    """Test async_migrate_device_identifiers merges serial from device when entry has no serial."""
    hass = MagicMock()
    entry = _build_mock_entry(entry_id="test_entry_id")
    entry.data.pop("serialno", None)

    mock_dev = MagicMock()
    mock_dev.id = "dev_id_2"
    mock_dev.serial_number = "FALLBACK_SN_123"
    mock_dev.identifiers = set()

    mock_dev_reg = MagicMock()
    mock_dev_reg.async_update_device = MagicMock()

    with (
        patch("homeassistant.helpers.device_registry.async_get", return_value=mock_dev_reg),
        patch("homeassistant.helpers.device_registry.async_entries_for_config_entry", return_value=[mock_dev]),
    ):
        async_migrate_device_identifiers(hass, entry)

        mock_dev_reg.async_update_device.assert_called_once_with(
            "dev_id_2",
            new_identifiers={(DOMAIN, "test_entry_id"), (DOMAIN, "FALLBACK_SN_123")},
        )


@pytest.mark.anyio
async def test_device_identifier_migration_without_serial() -> None:
    """Test async_migrate_device_identifiers without serial links only entry_id."""
    hass = MagicMock()
    entry = _build_mock_entry(entry_id="test_entry_id")
    entry.data.pop("serialno", None)

    mock_dev = MagicMock()
    mock_dev.id = "dev_id_3"
    mock_dev.serial_number = None
    mock_dev.identifiers = set()

    mock_dev_reg = MagicMock()
    mock_dev_reg.async_update_device = MagicMock()

    with (
        patch("homeassistant.helpers.device_registry.async_get", return_value=mock_dev_reg),
        patch("homeassistant.helpers.device_registry.async_entries_for_config_entry", return_value=[mock_dev]),
    ):
        async_migrate_device_identifiers(hass, entry)

        mock_dev_reg.async_update_device.assert_called_once_with(
            "dev_id_3",
            new_identifiers={(DOMAIN, "test_entry_id")},
        )


@pytest.mark.anyio
async def test_remove_config_entry_device_stale_and_active() -> None:
    """Allow removing stale devices while rejecting removal of the active device."""
    hass = _build_hass()
    entry = _build_mock_entry(entry_id="entry_1", serial="SER_1")

    active_dev = MagicMock()
    active_dev.identifiers = {(DOMAIN, "entry_1")}
    assert await async_remove_config_entry_device(hass, entry, active_dev) is False

    stale_dev = MagicMock()
    stale_dev.identifiers = {(DOMAIN, "old_deleted_entry")}
    assert await async_remove_config_entry_device(hass, entry, stale_dev) is True


@pytest.mark.anyio
async def test_migration_invalid_entry_id() -> None:
    """Test migration functions exit early if entry_id is not a string."""
    hass = MagicMock()
    entry = MagicMock()
    entry.entry_id = None

    # Neither function should raise or call registry functions
    await async_migrate_entity_unique_ids(hass, entry)
    async_migrate_device_identifiers(hass, entry)
