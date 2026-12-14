"""mDNS discovery and port tracking mixin for AndroidTvAdbCoordinator."""

from __future__ import annotations

import asyncio
import inspect
import ipaddress
import logging
from typing import Any

from homeassistant.components import zeroconf
from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser

from ..const import CONF_HOST, CONF_PORT, CONF_SERIALNO
from ..flow_helpers import parse_serial_from_mdns_name

_LOGGER = logging.getLogger(__name__)

MDNS_CONNECT_TYPE = "_adb-tls-connect._tcp.local."


class CoordinatorDiscoveryMixin:
    """Mixin providing mDNS port discovery and active port tracking."""

    async def async_discover_port(self: Any, timeout: float = 2.5) -> int:
        """Discover the active TLS connect port via mDNS (_adb-tls-connect._tcp.local.)."""
        _LOGGER.debug("Attempting to auto-discover TLS connect port for %s", self.host)
        try:
            zc_mod: Any = zeroconf
            aiozc = zc_mod.async_get_async_zeroconf(self.hass)
            if inspect.isawaitable(aiozc):
                aiozc = await aiozc
            if not aiozc or not getattr(aiozc, "zeroconf", None):
                return 0

            discovered_event = asyncio.Event()
            found_port: list[int] = []

            def _schedule(s: str, n: str) -> None:
                self.hass.async_create_task(self._check_service(aiozc, s, n, found_port, discovered_event))

            def on_service_change(*args: Any, **kwargs: Any) -> None:
                state_change = kwargs.get("state_change") or (args[3] if len(args) > 3 else None)
                if state_change == ServiceStateChange.Removed:
                    return
                st = kwargs.get("service_type") or (args[1] if len(args) > 1 else "")
                nm = kwargs.get("name") or (args[2] if len(args) > 2 else "")
                if st and nm:
                    self.hass.loop.call_soon_threadsafe(_schedule, str(st), str(nm))

            browser = AsyncServiceBrowser(
                aiozc.zeroconf,
                [MDNS_CONNECT_TYPE],
                handlers=[on_service_change],
            )
            try:
                await asyncio.wait_for(discovered_event.wait(), timeout=timeout)
            except TimeoutError:
                pass
            finally:
                await browser.async_cancel()

            if found_port and found_port[0] > 0:
                _LOGGER.info("mDNS discovered active TLS connect port %s for %s", found_port[0], self.host)
                return found_port[0]
        except Exception as err:
            _LOGGER.debug("mDNS discovery failed for %s: %s", self.host, err)

        return 0

    def _match_service_address(self: Any, addresses: list[str], svc_serial: str | None) -> str | None:
        """Return matching host IP from mDNS addresses, preferring existing host or non-link-local IPv4."""
        if self.host in addresses:
            return str(self.host)

        my_serial = self.device_properties.get("serialno") or self.entry.data.get(CONF_SERIALNO)
        if not (my_serial and svc_serial and my_serial == svc_serial):
            return None

        ipv6_fallback: str | None = None
        for ip in addresses:
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.is_link_local or addr.is_loopback:
                continue
            if addr.version == 4:
                return ip
            if ipv6_fallback is None:
                ipv6_fallback = ip
        return ipv6_fallback

    async def _check_service(
        self: Any,
        aiozc: Any,
        service_type: str,
        name: str,
        found_port: list[int],
        event: asyncio.Event,
    ) -> None:
        """Inspect discovered service info to match host IP or hardware serial."""
        try:
            info = await aiozc.async_get_service_info(service_type, name, timeout=2000)
            if info and info.parsed_addresses():
                svc_serial = parse_serial_from_mdns_name(name)
                matched_ip = self._match_service_address(info.parsed_addresses(), svc_serial)
                if matched_ip is not None and info.port:
                    if matched_ip != self.host:
                        _LOGGER.info(
                            "mDNS discovered %s changed IP address from %s to %s",
                            self.entry.title,
                            self.host,
                            matched_ip,
                        )
                        self.host = matched_ip
                        self.client.host = matched_ip
                        new_data = {**self.entry.data, CONF_HOST: matched_ip}
                        if svc_serial and not self.entry.data.get(CONF_SERIALNO):
                            new_data[CONF_SERIALNO] = svc_serial
                        self.hass.config_entries.async_update_entry(self.entry, data=new_data)
                    found_port.append(info.port)
                    event.set()
        except Exception as err:
            _LOGGER.debug("Error checking service %s: %s", name, err)

    async def _handle_zeroconf_update(self: Any, aiozc: Any, service_type: str, name: str) -> None:
        """Handle incoming Zeroconf record update for dynamic IP/port tracking."""
        try:
            info = await aiozc.async_get_service_info(service_type, name, timeout=2000)
            if info and info.parsed_addresses():
                svc_serial = parse_serial_from_mdns_name(name)
                matched_ip = self._match_service_address(info.parsed_addresses(), svc_serial)

                if matched_ip is not None and info.port:
                    ip_changed = matched_ip != self.host
                    port_changed = self.client.port != info.port
                    if ip_changed or port_changed:
                        if ip_changed:
                            _LOGGER.info(
                                "mDNS updated IP address for %s from %s to %s",
                                self.entry.title,
                                self.host,
                                matched_ip,
                            )
                            self.host = matched_ip
                            self.client.host = matched_ip
                        if port_changed:
                            _LOGGER.info(
                                "mDNS updated TLS connect port for %s to %s",
                                self.host,
                                info.port,
                            )
                            self.client.update_port(info.port)

                        new_data = {**self.entry.data, CONF_HOST: matched_ip, CONF_PORT: info.port}
                        if svc_serial and not self.entry.data.get(CONF_SERIALNO):
                            new_data[CONF_SERIALNO] = svc_serial
                        self.hass.config_entries.async_update_entry(self.entry, data=new_data)
                        if svc_serial and self.entry.unique_id != svc_serial:
                            self.hass.config_entries.async_update_entry(self.entry, unique_id=svc_serial)
                        await self.client.disconnect()
                        await self.async_request_refresh()
        except Exception as err:
            _LOGGER.debug("Error processing zeroconf update: %s", err)
