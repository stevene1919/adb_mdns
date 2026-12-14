"""Pytest fixtures, shared factories, and network isolation for ADB mDNS tests."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import MappingProxyType
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

# Ensure repository root is in Python path for test execution
repo_root = Path(__file__).parent.parent
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

# Install lightweight mock stubs when running without Home Assistant installed
from . import stubs  # noqa: F401


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    """Use asyncio backend for anyio tests."""
    return "asyncio"


@pytest.fixture(autouse=True)
def isolate_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent accidental real TCP connections during unit tests."""

    async def _blocked_open_connection(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("network isolated in tests")

    monkeypatch.setattr(asyncio, "open_connection", _blocked_open_connection)


class FakeServices:
    """Minimal stand-in for ``hass.services`` that records register/unregister calls."""

    def __init__(self) -> None:
        self.registered: dict[tuple[str, str], tuple[Any, dict[str, Any]]] = {}

    def has_service(self, domain: str, service: str) -> bool:
        return (domain, service) in self.registered

    def async_register(self, domain: str, service: str, handler: Any, **kwargs: Any) -> None:
        self.registered[(domain, service)] = (handler, kwargs)

    def async_remove(self, domain: str, service: str) -> None:
        self.registered.pop((domain, service), None)


def build_mock_hass() -> MagicMock:
    """Construct a mock HomeAssistant instance with FakeServices and config_entries."""
    from homeassistant.core import HomeAssistant

    hass = MagicMock(spec=HomeAssistant)
    hass.data = {}
    hass.loop = MagicMock()
    hass.loop.call_soon_threadsafe = MagicMock(side_effect=lambda fn, *args: fn(*args))
    hass.services = FakeServices()
    hass.bus = MagicMock()
    hass.bus.async_listen_once = MagicMock(return_value=MagicMock())
    hass.config = MagicMock()
    hass.config.is_allowed_path = MagicMock(return_value=True)
    hass.config_entries = MagicMock()
    hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=True)
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.config_entries.async_reload = AsyncMock()
    hass.config_entries.async_entries = MagicMock(return_value=[])
    hass.config_entries.async_loaded_entries = MagicMock(return_value=[])
    hass.config_entries.async_update_entry = MagicMock(
        side_effect=lambda entry, **kw: (
            setattr(entry, "data", MappingProxyType(kw["data"])) if "data" in kw else None,
            setattr(entry, "options", MappingProxyType(kw["options"])) if "options" in kw else None,
            setattr(entry, "unique_id", kw["unique_id"]) if "unique_id" in kw else None,
        )
    )
    hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    hass.async_create_task = MagicMock(side_effect=lambda coro, *_a, **_kw: asyncio.create_task(coro))
    hass.async_create_background_task = MagicMock(
        side_effect=lambda coro, name=None: asyncio.create_task(coro, name=name)
    )
    hass.states = MagicMock()
    hass.states.get = MagicMock(return_value=None)
    return hass


def build_mock_entry(
    entry_id: str = "entry_test_123",
    host: str = "192.168.50.10",
    port: int = 33617,
    serial: str = "SERIAL_TEST_123",
    options: dict[str, Any] | None = None,
    data_extra: dict[str, Any] | None = None,
) -> MagicMock:
    """Construct a mock ConfigEntry using MappingProxyType for data and options."""
    from homeassistant.config_entries import ConfigEntry, ConfigEntryState

    from custom_components.adb_mdns.const import CONF_HOST, CONF_PORT, CONF_PRIVATE_KEY, CONF_SERIALNO

    data: dict[str, Any] = {
        CONF_HOST: host,
        CONF_PORT: port,
        CONF_PRIVATE_KEY: "MOCK_PEM_DATA",
    }
    if serial:
        data[CONF_SERIALNO] = serial
    if data_extra:
        data.update(data_extra)

    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = entry_id
    entry.unique_id = serial or None
    entry.state = ConfigEntryState.LOADED
    entry.pref_disable_polling = False
    entry.title = f"Living Room TV ({host})"
    entry.data = MappingProxyType(data)
    entry.options = MappingProxyType(options or {})
    entry.runtime_data = None
    entry.add_update_listener = MagicMock()
    entry.async_on_unload = MagicMock()
    entry.async_create_background_task = MagicMock(
        side_effect=lambda _hass, coro, name=None: asyncio.create_task(coro, name=name)
    )
    return entry


def build_mock_client(host: str = "192.168.50.10", port: int = 33617) -> MagicMock:
    """Construct an async-ready mock AndroidTvAdbClient."""
    client = MagicMock()
    client.host = host
    client.port = port
    client.is_connected = True
    client.connect = AsyncMock()
    client.disconnect = AsyncMock()
    client.shell = AsyncMock(return_value="")
    client.exec_raw = AsyncMock(return_value=b"")
    client.pull_bytes = AsyncMock(return_value=b"")
    client.push_bytes = AsyncMock()
    client.update_port = MagicMock(side_effect=lambda p: setattr(client, "port", p))
    return client


def build_mock_coordinator(
    hass: MagicMock | None = None,
    entry: MagicMock | None = None,
    client: MagicMock | None = None,
    options: dict[str, Any] | None = None,
) -> tuple[Any, MagicMock, MagicMock]:
    """Construct a real AndroidTvAdbCoordinator with mocked hass, entry, and client."""
    from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator

    hass_obj = hass or build_mock_hass()
    entry_obj = entry or build_mock_entry(options=options)
    client_obj = client or build_mock_client(
        host=str(entry_obj.data.get("host", "192.168.50.10")),
        port=int(entry_obj.data.get("port", 33617)),
    )
    coord = AndroidTvAdbCoordinator(hass_obj, entry_obj, client_obj)
    entry_obj.runtime_data = coord
    return coord, entry_obj, client_obj


@pytest.fixture
def mock_hass() -> MagicMock:
    """Return a mock HomeAssistant instance."""
    return build_mock_hass()


@pytest.fixture
def mock_entry() -> MagicMock:
    """Return a mock ConfigEntry instance."""
    return build_mock_entry()


@pytest.fixture
def mock_client() -> MagicMock:
    """Return a mock AndroidTvAdbClient instance."""
    return build_mock_client()


@pytest.fixture
def mock_coordinator(
    mock_hass: MagicMock,
    mock_entry: MagicMock,
    mock_client: MagicMock,
) -> tuple[Any, MagicMock, MagicMock]:
    """Return a real AndroidTvAdbCoordinator wired to mock hass/entry/client."""
    return build_mock_coordinator(mock_hass, mock_entry, mock_client)
