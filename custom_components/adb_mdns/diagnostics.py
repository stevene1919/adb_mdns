"""Diagnostics support for Android TV ADB."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_PIN, CONF_PRIVATE_KEY
from .coordinator import AndroidTvAdbCoordinator

TO_REDACT = {
    CONF_PRIVATE_KEY,
    CONF_PIN,
    "serialno",
    "serial_number",
    "mac",
    "address",
    "unique_id",
}
TO_REDACT_DEV = {"connections", "identifiers"}


def _collect_registry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any] | None:
    """Collect redacted HA device and entity registry snapshots when available."""
    try:
        from homeassistant.components import diagnostics as ha_diag
        from homeassistant.helpers import device_registry as dr, entity_registry as er

        if not hasattr(dr, "async_get") or not hasattr(dr, "async_entries_for_config_entry"):
            return None

        dev_reg = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
        if not devices:
            return None
        hass_device = devices[0]

        device_entry_as_dict = getattr(ha_diag, "device_entry_as_dict", None)
        dev_dict: dict[str, Any] = (
            device_entry_as_dict(hass_device)
            if callable(device_entry_as_dict)
            else {
                "name": getattr(hass_device, "name", None),
                "manufacturer": getattr(hass_device, "manufacturer", None),
                "model": getattr(hass_device, "model", None),
                "sw_version": getattr(hass_device, "sw_version", None),
            }
        )
        result: dict[str, Any] = {
            **async_redact_data(dev_dict, TO_REDACT_DEV),
            "entities": {},
        }

        if hasattr(er, "async_get") and hasattr(er, "async_entries_for_device"):
            ent_reg = er.async_get(hass)
            entity_entry_as_dict = getattr(ha_diag, "entity_entry_as_dict", None)
            for entity_entry in er.async_entries_for_device(
                ent_reg, device_id=hass_device.id, include_disabled_entities=True
            ):
                state = hass.states.get(entity_entry.entity_id) if hasattr(hass, "states") else None
                state_dict: dict[str, Any] | None = None
                if state and hasattr(state, "as_dict"):
                    state_dict = dict(state.as_dict())
                    state_dict.pop("entity_id", None)
                    state_dict.pop("context", None)

                ent_dict: dict[str, Any] = (
                    entity_entry_as_dict(entity_entry)
                    if callable(entity_entry_as_dict)
                    else {"unique_id": getattr(entity_entry, "unique_id", None)}
                )
                ent_dict.pop("entity_id", None)
                result["entities"][entity_entry.entity_id] = {
                    **async_redact_data(ent_dict, TO_REDACT),
                    "state": state_dict,
                }
        return result
    except Exception:
        return None


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime_data = getattr(entry, "runtime_data", None)
    coord: AndroidTvAdbCoordinator | None = None
    if isinstance(runtime_data, AndroidTvAdbCoordinator):
        coord = runtime_data
    elif isinstance(runtime_data, dict):
        coord = runtime_data.get("coordinator")
    elif hasattr(runtime_data, "coordinator"):
        coord = getattr(runtime_data, "coordinator")

    diag: dict[str, Any] = {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
    }

    if coord:
        diag["coordinator"] = {
            "is_connected": coord.is_connected,
            "port": coord.client.port,
            "device_properties": async_redact_data(coord.device_properties, TO_REDACT),
            "installed_apps_count": len(coord.installed_apps),
            "running_apps": coord.running_apps,
            "keyboard_active": coord.keyboard_active,
            "inputs_count": len(coord.inputs),
            "settings": coord.settings,
            "data": async_redact_data(
                {k: v for k, v in (coord.data or {}).items() if k != "screencap_bytes"},
                TO_REDACT,
            ),
        }

    if device_diag := _collect_registry_diagnostics(hass, entry):
        diag["device"] = device_diag

    return diag
