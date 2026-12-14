"""Unit tests for AndroidTvAdbRemote platform."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adb_mdns.const import CONF_KEY_DELAY, CONF_KEY_REPEAT
from custom_components.adb_mdns.remote import PARALLEL_UPDATES, AndroidTvAdbRemote
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_remote_send_command_keys_raw_and_validation() -> None:
    """Test sending named keys, raw ADB commands, and ServiceValidationError on unknown key."""
    assert PARALLEL_UPDATES == 1
    coord, entry, client = build_mock_coordinator()
    remote = AndroidTvAdbRemote(coord, entry)

    await remote.async_send_command(["home", "volume_up", "26"])
    assert client.shell.call_count == 3

    coord2, entry2, _ = build_mock_coordinator(options={CONF_KEY_REPEAT: "bad", CONF_KEY_DELAY: "bad"})
    coord2.data = None
    coord2.async_send_key = AsyncMock()  # type: ignore[method-assign]
    coord2.async_run_command = AsyncMock(return_value="")  # type: ignore[method-assign]
    remote2 = AndroidTvAdbRemote(coord2, entry2)
    assert remote2.is_on is False

    with patch("custom_components.adb_mdns.remote.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(ServiceValidationError):
            await remote2.async_send_command(["UNKNOWN_XYZ"], num_repeats="bad", delay_secs="bad")
        await remote2.async_send_command(["HOME", "input keyevent 3"], num_repeats=1, delay_secs=0)
    coord2.async_send_key.assert_awaited_once()
    coord2.async_run_command.assert_awaited_once_with("input keyevent 3")
