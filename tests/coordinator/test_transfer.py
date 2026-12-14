"""Unit tests for CoordinatorTransferMixin (learn_sendevent, download, upload)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adb_mdns.core import AdbAuthError, AdbConnectionError, AdbTimeoutError
from tests.conftest import build_mock_coordinator


@pytest.mark.anyio
async def test_learn_sendevent_happy_empty_and_notification_error() -> None:
    """Test learn_sendevent captures events, handles empty output, and ignores notification errors."""
    coord, _entry, client = build_mock_coordinator()
    coord.async_set_updated_data = MagicMock()  # type: ignore[method-assign]
    coord.data = {"adb_response": None}

    client.shell = AsyncMock(return_value="/dev/input/event2: 0004 0004 0007004f\n")
    with patch("homeassistant.components.persistent_notification.async_create") as mock_pn:
        learned = await coord.async_learn_sendevent(timeout_s=2)
    assert learned == "sendevent /dev/input/event2 4 4 458831"
    mock_pn.assert_called_once()
    coord.async_set_updated_data.assert_called_once()

    with patch("homeassistant.components.persistent_notification.async_create", side_effect=RuntimeError("no ui")):
        assert await coord.async_learn_sendevent(timeout_s=1) == "sendevent /dev/input/event2 4 4 458831"

    client.shell = AsyncMock(return_value="")
    assert await coord.async_learn_sendevent(timeout_s=1) == ""


@pytest.mark.anyio
async def test_download_and_upload_happy_and_error_paths(tmp_path: Path) -> None:
    """Test download/upload allowlist checks, OS errors, and ADB error translation."""
    coord, entry, client = build_mock_coordinator()
    entry.async_start_reauth = MagicMock()
    client.pull_bytes = AsyncMock(return_value=b"hello")

    dl_path = tmp_path / "dl.bin"
    assert await coord.async_download_file("/sdcard/dl.bin", str(dl_path)) == 5
    assert dl_path.read_bytes() == b"hello"
    assert await coord.async_upload_file(str(dl_path), "/sdcard/up.bin") == 5
    client.push_bytes.assert_awaited_once_with("/sdcard/up.bin", b"hello", timeout=30.0)

    # Disallowed path
    coord.hass.config.is_allowed_path = MagicMock(return_value=False)
    with pytest.raises(ServiceValidationError):
        await coord.async_download_file("/sdcard/dl.bin", "/etc/passwd")
    with pytest.raises(ServiceValidationError):
        await coord.async_upload_file("/etc/passwd", "/sdcard/up.bin")

    # Local OSError on read/write
    coord.hass.config.is_allowed_path = MagicMock(return_value=True)
    with pytest.raises(HomeAssistantError, match="Failed to read"):
        await coord.async_upload_file(str(tmp_path / "missing.bin"), "/sdcard/up.bin")
    with (
        patch.object(Path, "write_bytes", side_effect=OSError("disk full")),
        pytest.raises(HomeAssistantError, match="Failed to write"),
    ):
        await coord.async_download_file("/sdcard/dl.bin", str(dl_path))

    # ADB auth & transport errors on pull/push
    client.pull_bytes = AsyncMock(side_effect=AdbAuthError("denied"))
    with pytest.raises(HomeAssistantError):
        await coord.async_download_file("/sdcard/dl.bin", str(dl_path))
    entry.async_start_reauth.assert_called_once()

    client.pull_bytes = AsyncMock(side_effect=AdbConnectionError("dropped"))
    with pytest.raises(HomeAssistantError):
        await coord.async_download_file("/sdcard/dl.bin", str(dl_path))
    client.disconnect.assert_awaited()

    client.push_bytes = AsyncMock(side_effect=AdbAuthError("denied"))
    with pytest.raises(HomeAssistantError):
        await coord.async_upload_file(str(dl_path), "/sdcard/up.bin")

    client.disconnect.reset_mock()
    client.push_bytes = AsyncMock(side_effect=AdbTimeoutError("timed out"))
    with pytest.raises(HomeAssistantError):
        await coord.async_upload_file(str(dl_path), "/sdcard/up.bin")
    client.disconnect.assert_awaited_once()
