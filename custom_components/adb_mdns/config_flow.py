"""Config flow for the Android TV ADB integration."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback

if TYPE_CHECKING:
    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
else:
    try:
        from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
    except ImportError:  # Home Assistant < 2025.2
        from homeassistant.components.zeroconf import ZeroconfServiceInfo

from .const import (
    CONF_PAIRING_PORT,
    CONF_PIN,
    CONF_PRIVATE_KEY,
    CONF_SERIALNO,
    DEFAULT_NAME,
    DOMAIN,
)
from .core import (
    generate_keypair,
    pair_device,
)
from .flow_helpers import async_discover_mdns_ports, parse_serial_from_mdns_name
from .options_flow import AndroidTvAdbOptionsFlowHandler

_LOGGER = logging.getLogger(__name__)

MDNS_CONNECT_TYPE = "_adb-tls-connect._tcp.local."
MDNS_PAIRING_TYPE = "_adb-tls-pairing._tcp.local."


def _is_ip_address(value: str | None) -> bool:
    """Check if a string represents an IP address."""
    if not value:
        return False
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


class AndroidTvAdbConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Android TV ADB."""

    VERSION = 1

    def __init__(self) -> None:
        self.host: str | None = None
        self.connect_port: int = 0
        self.pairing_port: int = 0
        self.serialno: str | None = None
        self.device_name: str = DEFAULT_NAME
        self.manufacturer: str = "Google"
        self.model: str = "Android TV"
        self._reauth_entry: config_entries.ConfigEntry | None = None

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Create the options flow."""
        return AndroidTvAdbOptionsFlowHandler(config_entry)

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> config_entries.ConfigFlowResult:
        """Handle Zeroconf auto-discovery for Android TV ADB."""
        host = discovery_info.host
        port = discovery_info.port
        service_type = discovery_info.type or ""
        service_name = discovery_info.name or ""

        if not host:
            return self.async_abort(reason="cannot_connect")

        serial = parse_serial_from_mdns_name(service_name)
        _LOGGER.debug(
            "Discovered Zeroconf service: host=%s, port=%s, type=%s, name=%s, serial=%s",
            host,
            port,
            service_type,
            service_name,
            serial,
        )

        # Check existing entries for serial or IP match
        for entry in self._async_current_entries():
            entry_serial = entry.data.get(CONF_SERIALNO) or (
                entry.unique_id if entry.unique_id and not _is_ip_address(entry.unique_id) else None
            )
            entry_host = entry.data.get(CONF_HOST)

            match = bool((serial and entry_serial and serial == entry_serial) or (entry_host == host))

            if match:
                # Device is already configured - update host, port, or serial if changed
                new_data = dict(entry.data)
                needs_update = False

                if entry_host != host:
                    new_data[CONF_HOST] = host
                    needs_update = True
                    _LOGGER.info(
                        "Updating host IP for %s from %s to %s via Zeroconf",
                        entry.title,
                        entry_host,
                        host,
                    )

                if "connect" in service_type.lower() and port and entry.data.get(CONF_PORT) != port:
                    new_data[CONF_PORT] = port
                    needs_update = True
                    _LOGGER.info(
                        "Updating TLS connect port for %s from %s to %s via Zeroconf",
                        entry.title,
                        entry.data.get(CONF_PORT),
                        port,
                    )

                if serial and not entry.data.get(CONF_SERIALNO):
                    new_data[CONF_SERIALNO] = serial
                    needs_update = True

                if serial and entry.unique_id != serial:
                    self.hass.config_entries.async_update_entry(entry, unique_id=serial)

                if needs_update:
                    self.hass.config_entries.async_update_entry(entry, data=new_data)
                    self.hass.async_create_task(self.hass.config_entries.async_reload(entry.entry_id))

                return self.async_abort(reason="already_configured")

        # New device discovery:
        # Set unique_id based on serial if available, otherwise host
        unique_id = serial or host
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})

        self.host = host
        if serial:
            self.serialno = serial
        if "pairing" in service_type.lower() and port:
            self.pairing_port = port
        elif "connect" in service_type.lower() and port:
            self.connect_port = port

        self.context = {
            **self.context,
            "title_placeholders": {
                "name": f"Android TV ({serial or host})",
                "host": host,
            },
        }

        return await self.async_step_pair()

    async def _async_discover_mdns_ports(self, timeout: float = 3.0) -> None:
        """Query mDNS for both _adb-tls-connect and _adb-tls-pairing ports for self.host."""
        if not self.host or not getattr(self, "hass", None):
            return
        p_port, c_port = await async_discover_mdns_ports(self.hass, self.host, timeout=timeout)
        if p_port > 0:
            self.pairing_port = p_port
        if c_port > 0:
            self.connect_port = c_port

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Handle manual user setup (Step 1: IP Address)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_host = user_input[CONF_HOST].strip()
            # Support IP:PORT string (e.g. copying directly from Android TV pairing modal)
            if ":" in raw_host:
                parts = raw_host.split(":", 1)
                self.host = parts[0].strip()
                if parts[1].strip().isdigit():
                    self.pairing_port = int(parts[1].strip())
            else:
                self.host = raw_host

            if not self.host:
                errors[CONF_HOST] = "invalid_host"
            else:
                await self.async_set_unique_id(self.host)
                self._abort_if_unique_id_configured()
                return await self.async_step_pair()

        schema = vol.Schema({vol.Required(CONF_HOST): str})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> config_entries.ConfigFlowResult:
        """Handle reauth initiation."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        self.host = entry_data[CONF_HOST]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Confirm reauth with a fresh PIN."""
        errors: dict[str, str] = {}

        if user_input is None and (self.pairing_port <= 0 or self.connect_port <= 0):
            await self._async_discover_mdns_ports(timeout=2.5)

        if user_input is not None:
            pin = user_input[CONF_PIN].strip().replace(" ", "")
            pairing_port = user_input.get(CONF_PAIRING_PORT) or self.pairing_port
            connect_port = user_input.get(CONF_PORT) or self.connect_port

            if not pairing_port or not connect_port:
                await self._async_discover_mdns_ports(timeout=2.5)
                if not pairing_port:
                    pairing_port = self.pairing_port
                if not connect_port:
                    connect_port = self.connect_port

            if not pairing_port:
                errors["base"] = "missing_pairing_port"
            elif len(pin) != 6 or not pin.isdigit():
                errors["base"] = "invalid_pin"
            else:
                try:
                    loop = asyncio.get_running_loop()
                    key, pem = await loop.run_in_executor(None, generate_keypair)
                    success = await pair_device(
                        host=self.host or "",
                        port=pairing_port,
                        pin=pin,
                        key=key,
                        timeout=12.0,
                    )
                    if not success:
                        errors["base"] = "pairing_failed"
                        await self._async_discover_mdns_ports(timeout=2.0)
                    else:
                        if not connect_port:
                            await self._async_discover_mdns_ports(timeout=2.5)
                            connect_port = self.connect_port

                        if self._reauth_entry:
                            new_data = {
                                **self._reauth_entry.data,
                                CONF_PRIVATE_KEY: pem,
                            }
                            if connect_port:
                                new_data[CONF_PORT] = connect_port
                            self.hass.config_entries.async_update_entry(
                                self._reauth_entry,
                                data=new_data,
                            )
                            await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
                            return self.async_abort(reason="reauth_successful")
                except Exception as err:
                    _LOGGER.exception("Reauth pairing failed: %s", err)
                    errors["base"] = "cannot_connect"
                    await self._async_discover_mdns_ports(timeout=2.0)

        schema_fields = {
            vol.Required(CONF_PIN): str,
            vol.Required(CONF_PAIRING_PORT, default=self.pairing_port or 0): int,
            vol.Optional(CONF_PORT, default=self.connect_port or 0): int,
        }
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(schema_fields),
            errors=errors,
            description_placeholders={"host": self.host or ""},
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Handle reconfiguring the IP address or port."""
        reconfigure_entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if not reconfigure_entry:
            return self.async_abort(reason="unknown_entry")

        errors: dict[str, str] = {}
        if user_input is not None:
            new_host = user_input[CONF_HOST].strip()
            new_port = user_input.get(CONF_PORT, 0)
            self.hass.config_entries.async_update_entry(
                reconfigure_entry,
                data={**reconfigure_entry.data, CONF_HOST: new_host, CONF_PORT: new_port},
            )
            await self.hass.config_entries.async_reload(reconfigure_entry.entry_id)
            return self.async_abort(reason="reconfigure_successful")

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=reconfigure_entry.data.get(CONF_HOST, "")): str,
                vol.Optional(CONF_PORT, default=reconfigure_entry.data.get(CONF_PORT, 0)): int,
            }
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Handle 6-digit PIN pairing step (Step 2: PIN and Port confirmation)."""
        errors: dict[str, str] = {}

        if user_input is None:
            await self._async_discover_mdns_ports(timeout=3.0)

        if user_input is not None:
            pin = user_input[CONF_PIN].strip().replace(" ", "")
            pairing_port = user_input.get(CONF_PAIRING_PORT) or self.pairing_port
            connect_port = user_input.get(CONF_PORT) or self.connect_port

            if not pairing_port or not connect_port:
                await self._async_discover_mdns_ports(timeout=2.5)
                if not pairing_port:
                    pairing_port = self.pairing_port
                if not connect_port:
                    connect_port = self.connect_port

            if not pairing_port:
                errors["base"] = "missing_pairing_port"
            elif len(pin) != 6 or not pin.isdigit():
                errors["base"] = "invalid_pin"
            else:
                try:
                    loop = asyncio.get_running_loop()
                    key, pem = await loop.run_in_executor(None, generate_keypair)
                    success = await pair_device(
                        host=self.host or "",
                        port=pairing_port,
                        pin=pin,
                        key=key,
                        timeout=12.0,
                    )
                    if not success:
                        errors["base"] = "pairing_failed"
                        await self._async_discover_mdns_ports(timeout=2.0)
                    else:
                        if not connect_port:
                            await self._async_discover_mdns_ports(timeout=2.0)
                            connect_port = self.connect_port

                        title = f"Android TV ({self.host})"
                        if self.serialno:
                            await self.async_set_unique_id(self.serialno, raise_on_progress=False)
                        entry_data = {
                            CONF_HOST: self.host,
                            CONF_PORT: connect_port,
                            CONF_PRIVATE_KEY: pem,
                            CONF_NAME: title,
                        }
                        if self.serialno:
                            entry_data[CONF_SERIALNO] = self.serialno
                        return self.async_create_entry(
                            title=title,
                            data=entry_data,
                        )

                except ValueError as err:
                    _LOGGER.warning("Pairing validation error: %s", err)
                    errors["base"] = "invalid_pin"
                except Exception as err:
                    _LOGGER.exception("Pairing failed with %s: %s", type(err).__name__, err)
                    errors["base"] = "cannot_connect"
                    await self._async_discover_mdns_ports(timeout=2.0)

        schema_fields: dict[Any, Any] = {
            vol.Required(CONF_PIN): str,
        }
        if self.pairing_port > 0:
            schema_fields[vol.Required(CONF_PAIRING_PORT, default=self.pairing_port)] = int
        else:
            schema_fields[vol.Required(CONF_PAIRING_PORT)] = int

        if self.connect_port > 0:
            schema_fields[vol.Optional(CONF_PORT, default=self.connect_port)] = int
        else:
            schema_fields[vol.Optional(CONF_PORT, default=0)] = int

        return self.async_show_form(
            step_id="pair",
            data_schema=vol.Schema(schema_fields),
            errors=errors,
            description_placeholders={"host": self.host or ""},
        )
