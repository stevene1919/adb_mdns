"""Extra ADB services (``learn_sendevent``, ``download``, ``upload``)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import config_validation as cv

from .const import (
    ATTR_DEVICE_PATH,
    ATTR_LOCAL_PATH,
    ATTR_TIMEOUT,
    DOMAIN,
    SERVICE_DOWNLOAD,
    SERVICE_LEARN_SENDEVENT,
    SERVICE_UPLOAD,
)
from .services_target import _resolve_service_targets, _target_selector_fields

EXTRA_SERVICES: tuple[str, ...] = (
    SERVICE_LEARN_SENDEVENT,
    SERVICE_DOWNLOAD,
    SERVICE_UPLOAD,
)


def async_setup_extra_services(hass: HomeAssistant) -> None:
    """Register ``learn_sendevent``, ``download``, and ``upload`` services."""
    schema_learn = vol.Schema(
        {
            vol.Optional(ATTR_TIMEOUT, default=8): vol.All(vol.Coerce(int), vol.Range(min=1, max=30)),
            **_target_selector_fields(),
        }
    )

    async def handle_learn_sendevent(call: ServiceCall) -> dict[str, Any]:
        timeout_s = int(call.data[ATTR_TIMEOUT])
        targets = _resolve_service_targets(hass, call)
        responses: dict[str, str] = {}
        for coord in targets:
            responses[coord.host] = await coord.async_learn_sendevent(timeout_s=timeout_s)
        return {"response": responses}

    hass.services.async_register(
        DOMAIN,
        SERVICE_LEARN_SENDEVENT,
        handle_learn_sendevent,
        schema=schema_learn,
        supports_response=SupportsResponse.OPTIONAL,
    )

    schema_transfer = vol.Schema(
        {
            vol.Required(ATTR_DEVICE_PATH): cv.string,
            vol.Required(ATTR_LOCAL_PATH): cv.string,
            **_target_selector_fields(),
        }
    )

    async def handle_download(call: ServiceCall) -> dict[str, Any]:
        device_path = call.data[ATTR_DEVICE_PATH]
        local_path = call.data[ATTR_LOCAL_PATH]
        targets = _resolve_service_targets(hass, call)
        transferred: dict[str, int] = {}
        for coord in targets:
            transferred[coord.host] = await coord.async_download_file(device_path, local_path)
        return {"bytes": transferred}

    hass.services.async_register(
        DOMAIN,
        SERVICE_DOWNLOAD,
        handle_download,
        schema=schema_transfer,
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def handle_upload(call: ServiceCall) -> dict[str, Any]:
        device_path = call.data[ATTR_DEVICE_PATH]
        local_path = call.data[ATTR_LOCAL_PATH]
        targets = _resolve_service_targets(hass, call)
        transferred: dict[str, int] = {}
        for coord in targets:
            transferred[coord.host] = await coord.async_upload_file(local_path, device_path)
        return {"bytes": transferred}

    hass.services.async_register(
        DOMAIN,
        SERVICE_UPLOAD,
        handle_upload,
        schema=schema_transfer,
        supports_response=SupportsResponse.OPTIONAL,
    )
