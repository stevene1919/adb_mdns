"""Unit tests for diagnostics redaction and device/entity registry snapshots."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.adb_mdns.const import CONF_HOST
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.diagnostics import async_get_config_entry_diagnostics
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_diagnostics_redaction_and_runtime_data_forms() -> None:
    """Test diagnostics redacts private keys/serials/MACs and handles runtime_data variants."""
    hass = MagicMock()
    entry = MagicMock()
    entry.data = {
        CONF_HOST: "192.168.50.10",
        "private_key": "-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----",
        "serialno": "SECRET_SERIAL",
        "mac": "11:22:33:44:55:66",
    }
    entry.options = {}
    client = MagicMock(is_connected=True, port=33617, last_heard=12345.0)
    coord = AndroidTvAdbCoordinator(hass, entry, client)
    coord.device_properties = {"name": "Test TV", "serialno": "SECRET_SERIAL", "mac": "11:22:33:44:55:66"}
    coord.data = {"state": "playing", "screencap_bytes": b"LARGE_PNG_BLOB"}
    entry.runtime_data = coord

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["private_key"] == "**REDACTED**"
    assert diag["coordinator"]["device_properties"]["serialno"] == "**REDACTED**"
    assert diag["coordinator"]["device_properties"]["mac"] == "**REDACTED**"
    assert "screencap_bytes" not in diag["coordinator"]["data"]

    coord2, entry2, _ = build_mock_coordinator()
    entry2.runtime_data = {"coordinator": coord2}
    assert "coordinator" in await async_get_config_entry_diagnostics(MagicMock(), entry2)

    entry2.runtime_data = SimpleNamespace(coordinator=coord2)
    assert "coordinator" in await async_get_config_entry_diagnostics(MagicMock(), entry2)


@pytest.mark.anyio
async def test_diagnostics_registry_snapshot() -> None:
    """Test diagnostics includes redacted device and entity registry snapshots."""
    coord, entry, _ = build_mock_coordinator()
    mock_dev = SimpleNamespace(
        id="dev1",
        name="Living TV",
        manufacturer="Google",
        model="Chromecast",
        sw_version="14",
        connections={("mac", "aa:bb:cc:dd:ee:ff")},
        identifiers={("adb_mdns", "SER123")},
    )
    mock_entity_entry = SimpleNamespace(entity_id="media_player.living_tv", unique_id="SER123_media_player")
    mock_state = SimpleNamespace(as_dict=lambda: {"entity_id": "media_player.living_tv", "state": "on", "context": {}})

    hass = MagicMock()
    hass.states.get.return_value = mock_state

    with (
        patch("homeassistant.helpers.device_registry.async_get", return_value=MagicMock()),
        patch("homeassistant.helpers.device_registry.async_entries_for_config_entry", return_value=[mock_dev]),
        patch("homeassistant.helpers.entity_registry.async_get", return_value=MagicMock()),
        patch("homeassistant.helpers.entity_registry.async_entries_for_device", return_value=[mock_entity_entry]),
        patch(
            "homeassistant.components.diagnostics.device_entry_as_dict",
            return_value={"connections": ["x"]},
            create=True,
        ),
        patch(
            "homeassistant.components.diagnostics.entity_entry_as_dict",
            return_value={"entity_id": "media_player.living_tv", "unique_id": "secret"},
            create=True,
        ),
    ):
        diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "device" in diag
    assert diag["device"]["entities"]["media_player.living_tv"]["state"] == {"state": "on"}
