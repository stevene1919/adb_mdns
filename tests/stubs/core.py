"""Mock stubs for Home Assistant core modules (core, const, config_entries, exceptions, util)."""

from __future__ import annotations

import sys
import types
from datetime import UTC, datetime
from enum import StrEnum
from unittest.mock import MagicMock

ha = sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))

# homeassistant.core
if "homeassistant.core" not in sys.modules:
    core = types.ModuleType("homeassistant.core")

    class SupportsResponse(StrEnum):
        NONE = "none"
        OPTIONAL = "optional"
        ONLY = "only"

    class CoreState(StrEnum):
        running = "RUNNING"

    class HomeAssistant:
        def __init__(self):
            self.config_entries = MagicMock()
            self.services = MagicMock()
            self.bus = MagicMock()
            self.data = {}
            self.loop = None
            self.state = CoreState.running

        def async_create_background_task(self, target, name=None):
            if hasattr(target, "close"):
                target.close()
            return None

        def async_create_task(self, target, name=None):
            if hasattr(target, "close"):
                target.close()
            return None

        def async_add_executor_job(self, target, *args):
            return None

    class ServiceCall:
        def __init__(self, hass=None, domain="", service="", data=None, target=None):
            self.hass = hass
            self.domain = domain
            self.service = service
            self.data = data or {}
            self.target = target or {}

    class Event:
        def __init__(self, event_type="", data=None):
            self.event_type = event_type
            self.data = data or {}

    def callback(func):
        return func

    core.Event = Event  # type: ignore[attr-defined]
    core.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    core.ServiceCall = ServiceCall  # type: ignore[attr-defined]
    core.SupportsResponse = SupportsResponse  # type: ignore[attr-defined]
    core.CoreState = CoreState  # type: ignore[attr-defined]
    core.callback = callback  # type: ignore[attr-defined]
    ha.core = core  # type: ignore[attr-defined]
    sys.modules["homeassistant.core"] = core

# homeassistant.const
if "homeassistant.const" not in sys.modules:
    const = types.ModuleType("homeassistant.const")

    class Platform(StrEnum):
        MEDIA_PLAYER = "media_player"
        REMOTE = "remote"
        SENSOR = "sensor"
        BINARY_SENSOR = "binary_sensor"
        BUTTON = "button"
        SWITCH = "switch"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    class UnitOfTemperature(StrEnum):
        CELSIUS = "°C"

    class UnitOfInformation(StrEnum):
        MEGABYTES = "MB"

    const.Platform = Platform  # type: ignore[attr-defined]
    const.EntityCategory = EntityCategory  # type: ignore[attr-defined]
    const.UnitOfTemperature = UnitOfTemperature  # type: ignore[attr-defined]
    const.UnitOfInformation = UnitOfInformation  # type: ignore[attr-defined]
    const.PERCENTAGE = "%"  # type: ignore[attr-defined]
    const.CONF_HOST = "host"  # type: ignore[attr-defined]
    const.CONF_PORT = "port"  # type: ignore[attr-defined]
    const.CONF_NAME = "name"  # type: ignore[attr-defined]
    const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"  # type: ignore[attr-defined]
    ha.const = const  # type: ignore[attr-defined]
    sys.modules["homeassistant.const"] = const

# homeassistant.data_entry_flow
if "homeassistant.data_entry_flow" not in sys.modules:
    deflow = types.ModuleType("homeassistant.data_entry_flow")

    class AbortFlow(Exception):
        def __init__(self, reason: str, description_placeholders=None):
            super().__init__(reason)
            self.reason = reason
            self.description_placeholders = description_placeholders

    deflow.FlowResult = dict  # type: ignore[attr-defined]
    deflow.AbortFlow = AbortFlow  # type: ignore[attr-defined]
    ha.data_entry_flow = deflow  # type: ignore[attr-defined]
    sys.modules["homeassistant.data_entry_flow"] = deflow

# homeassistant.config_entries
if "homeassistant.config_entries" not in sys.modules:
    ce = types.ModuleType("homeassistant.config_entries")
    ce.SOURCE_REAUTH = "reauth"  # type: ignore[attr-defined]
    ce.SOURCE_RECONFIGURE = "reconfigure"  # type: ignore[attr-defined]
    ce.SOURCE_ZEROCONF = "zeroconf"  # type: ignore[attr-defined]
    ce.CONN_CLASS_LOCAL_POLL = "local_poll"  # type: ignore[attr-defined]

    class ConfigEntry:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, entry_id="test_entry", data=None, options=None, title="Test", unique_id=None):
            self.entry_id = entry_id
            self.data = data or {}
            self.options = options or {}
            self.title = title
            self.unique_id = unique_id
            self.runtime_data = None

        def async_on_unload(self, func):
            return func

        def add_update_listener(self, listener):
            return lambda: None

        def async_start_reauth(self, hass):
            pass

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs):
            pass

        def __init__(self):
            self.hass = None
            self.context = {}

        async def async_set_unique_id(self, unique_id=None):
            self._unique_id = unique_id

        def _abort_if_unique_id_configured(self, updates=None):
            pass

        def _async_current_entries(self):
            return []

        def async_show_form(self, *, step_id, data_schema=None, errors=None, description_placeholders=None):
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders,
            }

        def async_create_entry(self, *, title, data, options=None):
            return {"type": "create_entry", "title": title, "data": data, "options": options or {}}

        def async_abort(self, *, reason, description_placeholders=None):
            return {"type": "abort", "reason": reason, "description_placeholders": description_placeholders}

    class OptionsFlow:
        def async_show_menu(self, *, step_id, menu_options):
            return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

        def async_show_form(self, *, step_id, data_schema=None, errors=None):
            return {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors or {}}

        def async_create_entry(self, *, title, data):
            return {"type": "create_entry", "title": title, "data": data}

    ce.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    ce.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    ce.OptionsFlow = OptionsFlow  # type: ignore[attr-defined]
    ha.config_entries = ce  # type: ignore[attr-defined]
    sys.modules["homeassistant.config_entries"] = ce

# homeassistant.exceptions
if "homeassistant.exceptions" not in sys.modules:
    exc = types.ModuleType("homeassistant.exceptions")

    class HomeAssistantError(Exception):
        def __init__(
            self, message=None, *, translation_domain=None, translation_key=None, translation_placeholders=None
        ):
            super().__init__(message)
            self.message = message
            self.translation_domain = translation_domain
            self.translation_key = translation_key
            self.translation_placeholders = translation_placeholders

    class ConfigEntryNotReady(HomeAssistantError):
        pass

    class ConfigEntryAuthFailed(HomeAssistantError):
        pass

    class ServiceValidationError(HomeAssistantError):
        pass

    exc.HomeAssistantError = HomeAssistantError  # type: ignore[attr-defined]
    exc.ConfigEntryNotReady = ConfigEntryNotReady  # type: ignore[attr-defined]
    exc.ConfigEntryAuthFailed = ConfigEntryAuthFailed  # type: ignore[attr-defined]
    exc.ServiceValidationError = ServiceValidationError  # type: ignore[attr-defined]
    ha.exceptions = exc  # type: ignore[attr-defined]
    sys.modules["homeassistant.exceptions"] = exc

# homeassistant.util.dt
if "homeassistant.util" not in sys.modules:
    util = types.ModuleType("homeassistant.util")
    dt_mod = types.ModuleType("homeassistant.util.dt")
    dt_mod.utcnow = lambda: datetime.now(UTC)  # type: ignore[attr-defined]
    util.dt = dt_mod  # type: ignore[attr-defined]
    ha.util = util  # type: ignore[attr-defined]
    sys.modules["homeassistant.util"] = util
    sys.modules["homeassistant.util.dt"] = dt_mod
