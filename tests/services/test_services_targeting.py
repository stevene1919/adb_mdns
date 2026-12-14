"""Unit tests for service target resolution, ambiguity guards, and validators."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.adb_mdns.const import ATTR_APP, ATTR_APP_ID, CONF_HOST, DOMAIN
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.services_target import (
    _as_id_set,
    _async_target_entry_ids_from_registries,
    _extract_coordinator,
    _get_target_coordinators,
    _resolve_service_targets,
    _validate_launch_app_data,
    parse_key_sequence,
)


def test_parse_key_sequence() -> None:
    """Test key sequence string / list splitting."""
    assert parse_key_sequence("HOME, DOWN, SELECT") == ["HOME", "DOWN", "SELECT"]
    assert parse_key_sequence(["HOME", "BACK"]) == ["HOME", "BACK"]
    assert parse_key_sequence("") == []


def test_services_target_helpers_and_resolution() -> None:
    """Test _extract_coordinator, _as_id_set, registry lookup, and target selectors."""
    mock_coord = MagicMock(spec=AndroidTvAdbCoordinator)
    mock_coord.host = "192.168.50.10"
    mock_coord.device_properties = {"mac": "aa:bb:cc:dd:ee:ff"}
    mock_coord.entry = SimpleNamespace(entry_id="e1", title="TV 1", data={"mac": "aa:bb:cc:dd:ee:ff"})

    assert _extract_coordinator(SimpleNamespace(runtime_data=mock_coord)) is mock_coord
    assert _extract_coordinator(SimpleNamespace(runtime_data=SimpleNamespace(coordinator=mock_coord))) is mock_coord
    assert _extract_coordinator(SimpleNamespace(runtime_data={"coordinator": mock_coord})) is mock_coord
    assert _extract_coordinator(object()) is None

    assert _as_id_set(None) == set()
    assert _as_id_set("a") == {"a"}
    assert _as_id_set(["a", "b"]) == {"a", "b"}

    with pytest.raises(vol.Invalid):
        _validate_launch_app_data({})
    assert _validate_launch_app_data({ATTR_APP: "Netflix"}) == {ATTR_APP: "Netflix"}
    assert _validate_launch_app_data({ATTR_APP_ID: "com.netflix.ninja"}) == {ATTR_APP_ID: "com.netflix.ninja"}

    mock_ar = SimpleNamespace(
        areas={"a1": SimpleNamespace(id="a1", floor_id="f1")},
        async_entries_for_floor=lambda _reg, _fid: [SimpleNamespace(id="a1")],
    )
    mock_er = SimpleNamespace(
        entities={
            "media_player.tv": SimpleNamespace(
                entity_id="media_player.tv", config_entry_id="e1", area_id="a1", device_id="d1", labels=set()
            )
        },
        async_get=MagicMock(return_value=SimpleNamespace(config_entry_id="e1")),
        async_entries_for_area=lambda _reg, _aid: [],
        async_entries_for_device=lambda _reg, _did: [],
    )
    mock_dr = SimpleNamespace(
        devices={"d2": SimpleNamespace(id="d2", config_entries={"e2"}, area_id=None, labels={"tv_lbl"})},
        async_entries_for_area=lambda _reg, _aid: [],
        async_entries_for_label=lambda _reg, _lid: [
            SimpleNamespace(id="d2", config_entries={"e2"}, area_id=None, labels={"tv_lbl"})
        ],
        async_get=MagicMock(return_value=SimpleNamespace(config_entries={"e2"})),
    )

    with (
        patch("homeassistant.helpers.area_registry.async_get", return_value=mock_ar, create=True),
        patch("homeassistant.helpers.entity_registry.async_get", return_value=mock_er, create=True),
        patch("homeassistant.helpers.device_registry.async_get", return_value=mock_dr, create=True),
    ):
        hass = MagicMock()
        hass.data = {DOMAIN: {"e1": mock_coord}}
        hass.config_entries.async_loaded_entries.return_value = []
        hass.config_entries.async_entries.return_value = []

        ids = _async_target_entry_ids_from_registries(hass, {"floor_id": "f1", "label_id": "tv_lbl"})
        assert ids == {"e1", "e2"}

        assert _get_target_coordinators(hass, SimpleNamespace(data={"entry_id": "e1", "mac": "aa:bb:cc:dd:ee:ff"})) == [
            mock_coord
        ]  # type: ignore[arg-type]
        assert _get_target_coordinators(hass, SimpleNamespace(data={"mac": "00:00:00:00:00:00"})) == []  # type: ignore[arg-type]
        assert _get_target_coordinators(hass, SimpleNamespace(data={"entity_id": "media_player.tv"})) == [mock_coord]  # type: ignore[arg-type]

        mock_dr.async_get = MagicMock(return_value=None)
        with pytest.raises(ServiceValidationError):
            _resolve_service_targets(hass, SimpleNamespace(data={"device_id": "missing_dev"}))  # type: ignore[arg-type]

        hass.data = {}
        assert _get_target_coordinators(hass, SimpleNamespace(data={})) == []  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_service_targeting_and_ambiguity_guards() -> None:
    """Test target resolution by IP/entity and ambiguity guard when multiple TVs exist."""
    hass = MagicMock(spec=HomeAssistant)
    hass.data = {DOMAIN: {}}

    entry1 = MagicMock()
    entry1.entry_id = "tv1"
    entry1.data = {CONF_HOST: "192.168.50.10"}
    coord1 = AndroidTvAdbCoordinator(hass, entry1, MagicMock(is_connected=True, port=33617))
    coord1.host = "192.168.50.10"
    entry1.runtime_data = coord1

    entry2 = MagicMock()
    entry2.entry_id = "tv2"
    entry2.data = {CONF_HOST: "192.168.50.20"}
    coord2 = AndroidTvAdbCoordinator(hass, entry2, MagicMock(is_connected=True, port=33618))
    coord2.host = "192.168.50.20"
    entry2.runtime_data = coord2

    hass.config_entries.async_loaded_entries = MagicMock(return_value=[entry1, entry2])

    with pytest.raises(ServiceValidationError) as exc:
        _resolve_service_targets(hass, MagicMock(data={}))
    assert "Multiple Android TVs are configured" in str(exc.value)

    assert _resolve_service_targets(hass, MagicMock(data={"ip_address": "192.168.50.10"})) == [coord1]
    assert _resolve_service_targets(hass, MagicMock(data={"target": "all"})) == [coord1, coord2]
