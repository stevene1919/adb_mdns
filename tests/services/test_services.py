"""Unit tests for all 15 domain services and extra transfer/sendevent services."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import ServiceCall
from homeassistant.exceptions import ServiceValidationError

from custom_components.adb_mdns import async_setup
from custom_components.adb_mdns.const import (
    ATTR_APP,
    ATTR_COMMAND,
    ATTR_DELAY_SECS,
    ATTR_DEVICE,
    ATTR_KEY,
    ATTR_KEY_SEQUENCE,
    ATTR_NUM_REPEATS,
    ATTR_QUERY,
    ATTR_SUBMIT,
    ATTR_TARGET,
    ATTR_TEXT,
    DOMAIN,
    SERVICE_ADB_COMMAND,
    SERVICE_CONNECT_BLUETOOTH,
    SERVICE_DISCONNECT_BLUETOOTH,
    SERVICE_DOWNLOAD,
    SERVICE_LAUNCH_APP,
    SERVICE_LEARN_SENDEVENT,
    SERVICE_PAIR_BLUETOOTH,
    SERVICE_SEARCH,
    SERVICE_SEND_KEY,
    SERVICE_SEND_KEY_SEQUENCE,
    SERVICE_SEND_TEXT_INPUT,
    SERVICE_START_SCREENSAVER,
    SERVICE_STOP_APP,
    SERVICE_TRIM_CACHES,
    SERVICE_UPLOAD,
)
from custom_components.adb_mdns.coordinator import AndroidTvAdbCoordinator
from custom_components.adb_mdns.services import async_setup_services, async_unload_services
from custom_components.adb_mdns.services_target import _resolve_service_targets
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_all_services_dispatch_and_unload() -> None:
    """Test all 15 service handlers, target ambiguity, and service unload."""
    registered: dict[str, object] = {}

    hass = MagicMock()
    hass.data = {}
    hass.services = MagicMock()
    hass.services.has_service = lambda dom, srv: f"{dom}.{srv}" in registered
    hass.services.async_register = lambda dom, srv, handler, **kw: registered.__setitem__(f"{dom}.{srv}", handler)
    hass.services.async_remove = lambda dom, srv: registered.pop(f"{dom}.{srv}", None)

    coord = MagicMock(spec=AndroidTvAdbCoordinator)
    coord.host = "192.168.50.10"
    coord.entry = SimpleNamespace(entry_id="e1", title="TV 1")
    coord.async_run_command = AsyncMock(return_value="ok")
    coord.async_send_key = AsyncMock()
    coord.async_launch_app = AsyncMock()
    coord.async_stop_app = AsyncMock()
    coord.async_send_text = AsyncMock()
    coord.async_search = AsyncMock()
    coord.async_trim_caches = AsyncMock(return_value="trimmed")
    coord.async_start_screensaver = AsyncMock()
    coord.async_pair_bluetooth = AsyncMock()
    coord.async_connect_bluetooth = AsyncMock()
    coord.async_disconnect_bluetooth = AsyncMock()

    entry = SimpleNamespace(entry_id="e1", title="TV 1", runtime_data=coord)
    hass.config_entries = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[entry])
    hass.data[DOMAIN] = {"e1": coord}

    async_setup_services(hass)
    assert len(registered) == 15

    res = await registered[f"{DOMAIN}.{SERVICE_ADB_COMMAND}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_ADB_COMMAND, {ATTR_COMMAND: "echo hi"})
    )
    assert res == {"response": {"192.168.50.10": "ok"}}

    await registered[f"{DOMAIN}.{SERVICE_SEND_KEY}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_SEND_KEY, {ATTR_KEY: "HOME", ATTR_NUM_REPEATS: 1, ATTR_DELAY_SECS: 0.0})
    )
    with patch("custom_components.adb_mdns.services.asyncio.sleep", new_callable=AsyncMock):
        await registered[f"{DOMAIN}.{SERVICE_SEND_KEY_SEQUENCE}"](  # type: ignore[operator]
            ServiceCall(
                hass,
                DOMAIN,
                SERVICE_SEND_KEY_SEQUENCE,
                {ATTR_KEY_SEQUENCE: ["HOME", "BACK"], ATTR_NUM_REPEATS: 1, ATTR_DELAY_SECS: 0.0},
            )
        )
    await registered[f"{DOMAIN}.{SERVICE_LAUNCH_APP}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_LAUNCH_APP, {ATTR_APP: "netflix"})
    )
    await registered[f"{DOMAIN}.{SERVICE_STOP_APP}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_STOP_APP, {ATTR_APP: "netflix"})
    )
    await registered[f"{DOMAIN}.{SERVICE_SEND_TEXT_INPUT}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_SEND_TEXT_INPUT, {ATTR_TEXT: "hello", ATTR_SUBMIT: False})
    )
    await registered[f"{DOMAIN}.{SERVICE_SEARCH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_SEARCH, {ATTR_QUERY: "cats", ATTR_TARGET: "global"})
    )
    assert (
        await registered[f"{DOMAIN}.{SERVICE_TRIM_CACHES}"](  # type: ignore[operator]
            ServiceCall(hass, DOMAIN, SERVICE_TRIM_CACHES, {})
        )
        is not None
    )
    await registered[f"{DOMAIN}.{SERVICE_START_SCREENSAVER}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_START_SCREENSAVER, {})
    )
    await registered[f"{DOMAIN}.{SERVICE_PAIR_BLUETOOTH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_PAIR_BLUETOOTH, {})
    )
    await registered[f"{DOMAIN}.{SERVICE_CONNECT_BLUETOOTH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_CONNECT_BLUETOOTH, {ATTR_DEVICE: "Buds"})
    )
    await registered[f"{DOMAIN}.{SERVICE_DISCONNECT_BLUETOOTH}"](  # type: ignore[operator]
        ServiceCall(hass, DOMAIN, SERVICE_DISCONNECT_BLUETOOTH, {ATTR_DEVICE: "Buds"})
    )

    coord2 = MagicMock(spec=AndroidTvAdbCoordinator)
    coord2.host = "192.168.50.11"
    coord2.entry = SimpleNamespace(entry_id="e2", title="TV 2")
    entry2 = SimpleNamespace(entry_id="e2", title="TV 2", runtime_data=coord2)
    hass.config_entries.async_entries = MagicMock(return_value=[entry, entry2])
    with pytest.raises(ServiceValidationError):
        _resolve_service_targets(hass, ServiceCall(hass, DOMAIN, SERVICE_SEND_KEY, {}))
    assert len(_resolve_service_targets(hass, ServiceCall(hass, DOMAIN, SERVICE_SEND_KEY, {"target": "all"}))) == 2

    async_unload_services(hass)
    assert len(registered) == 0


@pytest.mark.anyio
async def test_extra_services_dispatch(tmp_path: Path) -> None:
    """Test learn_sendevent, download, and upload service handlers."""
    coord, entry, client = build_mock_coordinator()
    coord.data = {"adb_response": None}
    coord.hass.data = {DOMAIN: {entry.entry_id: coord}}
    coord.hass.config_entries.async_entries.return_value = [entry]
    coord.hass.config_entries.async_loaded_entries.return_value = [entry]

    await async_setup(coord.hass, {})

    client.shell = AsyncMock(return_value="/dev/input/event2: 0004 0004 0007004f\n")
    handler_learn, _ = coord.hass.services.registered[(DOMAIN, SERVICE_LEARN_SENDEVENT)]
    with patch("homeassistant.components.persistent_notification.async_create"):
        res = await handler_learn(SimpleNamespace(data={"timeout": 2}))
    assert res == {"response": {"192.168.50.10": "sendevent /dev/input/event2 4 4 458831"}}

    dl_path = tmp_path / "dl.bin"
    client.pull_bytes = AsyncMock(return_value=b"hi")
    handler_dl, _ = coord.hass.services.registered[(DOMAIN, SERVICE_DOWNLOAD)]
    assert await handler_dl(SimpleNamespace(data={"device_path": "/a", "local_path": str(dl_path)})) == {
        "bytes": {"192.168.50.10": 2}
    }

    handler_ul, _ = coord.hass.services.registered[(DOMAIN, SERVICE_UPLOAD)]
    assert await handler_ul(SimpleNamespace(data={"device_path": "/b", "local_path": str(dl_path)})) == {
        "bytes": {"192.168.50.10": 2}
    }
