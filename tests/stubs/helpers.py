"""Mock stubs for Home Assistant helper modules."""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass
from enum import StrEnum
from unittest.mock import MagicMock

ha = sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))
helpers = sys.modules.setdefault("homeassistant.helpers", types.ModuleType("homeassistant.helpers"))
ha.helpers = helpers  # type: ignore[attr-defined]

# entity
if "homeassistant.helpers.entity" not in sys.modules:
    ent = types.ModuleType("homeassistant.helpers.entity")

    class DeviceInfo(dict):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)

    class Entity:
        def async_write_ha_state(self):
            pass

    ent.DeviceInfo = DeviceInfo  # type: ignore[attr-defined]
    ent.Entity = Entity  # type: ignore[attr-defined]
    helpers.entity = ent  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.entity"] = ent

# entity_platform
if "homeassistant.helpers.entity_platform" not in sys.modules:
    ep = types.ModuleType("homeassistant.helpers.entity_platform")
    ep.AddEntitiesCallback = MagicMock  # type: ignore[attr-defined]
    helpers.entity_platform = ep  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.entity_platform"] = ep

# update_coordinator
if "homeassistant.helpers.update_coordinator" not in sys.modules:
    uc = types.ModuleType("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, logger, *, name, update_interval=None, config_entry=None):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.config_entry = config_entry
            self.data = None
            self.last_update_success = True
            self._listeners = []

        def async_set_updated_data(self, data):
            self.data = data

        def async_add_listener(self, update_callback):
            self._listeners.append(update_callback)
            return lambda: None

        async def async_request_refresh(self):
            pass

        async def async_config_entry_first_refresh(self):
            pass

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

        @property
        def available(self) -> bool:
            return bool(self.coordinator.last_update_success)

        def async_write_ha_state(self):
            pass

    uc.UpdateFailed = UpdateFailed  # type: ignore[attr-defined]
    uc.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    uc.CoordinatorEntity = CoordinatorEntity  # type: ignore[attr-defined]
    helpers.update_coordinator = uc  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.update_coordinator"] = uc

# config_validation
if "homeassistant.helpers.config_validation" not in sys.modules:
    cv = types.ModuleType("homeassistant.helpers.config_validation")
    cv.string = str  # type: ignore[attr-defined]
    cv.boolean = bool  # type: ignore[attr-defined]
    cv.positive_int = int  # type: ignore[attr-defined]
    cv.entity_id = str  # type: ignore[attr-defined]
    cv.entity_ids = lambda v: v if isinstance(v, list) else [v]  # type: ignore[attr-defined]
    cv.make_entity_service_schema = lambda s: s  # type: ignore[attr-defined]
    helpers.config_validation = cv  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.config_validation"] = cv

# device_registry
if "homeassistant.helpers.device_registry" not in sys.modules:
    dr = types.ModuleType("homeassistant.helpers.device_registry")
    dr.CONNECTION_NETWORK_MAC = "mac"  # type: ignore[attr-defined]
    dr.async_get = lambda hass: MagicMock()  # type: ignore[attr-defined]
    dr.async_entries_for_config_entry = lambda reg, entry_id: []  # type: ignore[attr-defined]
    helpers.device_registry = dr  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.device_registry"] = dr

# entity_registry
if "homeassistant.helpers.entity_registry" not in sys.modules:
    er = types.ModuleType("homeassistant.helpers.entity_registry")

    class RegistryEntry:
        pass

    er.RegistryEntry = RegistryEntry  # type: ignore[attr-defined]
    er.async_get = lambda hass: MagicMock()  # type: ignore[attr-defined]

    async def _async_migrate_entries(hass, entry_id, callback):
        pass

    er.async_migrate_entries = _async_migrate_entries  # type: ignore[attr-defined]
    helpers.entity_registry = er  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.entity_registry"] = er

# issue_registry
if "homeassistant.helpers.issue_registry" not in sys.modules:
    ir = types.ModuleType("homeassistant.helpers.issue_registry")

    class IssueSeverity(StrEnum):
        WARNING = "warning"
        ERROR = "error"

    ir.IssueSeverity = IssueSeverity  # type: ignore[attr-defined]
    ir.async_create_issue = MagicMock()  # type: ignore[attr-defined]
    ir.async_delete_issue = MagicMock()  # type: ignore[attr-defined]
    helpers.issue_registry = ir  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.issue_registry"] = ir

# service_info.zeroconf
if "homeassistant.helpers.service_info.zeroconf" not in sys.modules:
    si = sys.modules.setdefault(
        "homeassistant.helpers.service_info", types.ModuleType("homeassistant.helpers.service_info")
    )
    zc_info = types.ModuleType("homeassistant.helpers.service_info.zeroconf")

    @dataclass
    class ZeroconfServiceInfo:
        ip_address: object = None
        ip_addresses: list = None  # type: ignore[assignment]
        port: int | None = None
        hostname: str = ""
        type: str = ""
        name: str = ""
        properties: dict = None  # type: ignore[assignment]

    zc_info.ZeroconfServiceInfo = ZeroconfServiceInfo  # type: ignore[attr-defined]
    si.zeroconf = zc_info  # type: ignore[attr-defined]
    helpers.service_info = si  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.service_info.zeroconf"] = zc_info

# aiohttp_client
if "homeassistant.helpers.aiohttp_client" not in sys.modules:
    ac = types.ModuleType("homeassistant.helpers.aiohttp_client")
    ac.async_get_clientsession = lambda hass: MagicMock()  # type: ignore[attr-defined]
    helpers.aiohttp_client = ac  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.aiohttp_client"] = ac
