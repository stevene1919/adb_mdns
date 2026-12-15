"""File transfer (sync pull/push) and sendevent learning mixin."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from ..const import DOMAIN
from ..core import AdbAuthError, AdbConnectionError, AdbError, AdbTimeoutError
from ..tv import learn_sendevent_cmd, parse_getevent_output


class CoordinatorTransferMixin:
    """Mixin implementing ``learn_sendevent``, ``download``, and ``upload``."""

    last_adb_response: str | None

    def _validate_allowed_path(self: Any, local_path: str) -> None:
        """Ensure ``local_path`` is permitted by Home Assistant's allowlist."""
        if not self.hass.config.is_allowed_path(local_path):
            raise ServiceValidationError(
                f"Path '{local_path}' is not in Home Assistant's allowlist",
                translation_domain=DOMAIN,
                translation_key="path_not_allowed",
                translation_placeholders={"path": local_path},
            )

    def _translate_transfer_error(self: Any, err: Exception) -> HomeAssistantError:
        """Translate ADB auth or transport errors into ``HomeAssistantError``."""
        if isinstance(err, AdbAuthError):
            if hasattr(self.entry, "async_start_reauth"):
                self.entry.async_start_reauth(self.hass)
            return HomeAssistantError(
                f"ADB authentication rejected by {self.host}",
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"host": str(self.host)},
            )
        return HomeAssistantError(
            f"Failed to send ADB command to {self.host}: {err}",
            translation_domain=DOMAIN,
            translation_key="command_failed",
            translation_placeholders={"host": str(self.host), "error": str(err)},
        )

    async def async_learn_sendevent(self: Any, timeout_s: int = 8) -> str:
        """Capture remote ``getevent`` input and convert to ``sendevent`` commands."""
        raw = await self._async_shell(learn_sendevent_cmd(timeout_s), timeout=float(timeout_s) + 5.0)
        learned = parse_getevent_output(raw)
        if learned:
            self.last_adb_response = learned
            if self.data is not None:
                self.async_set_updated_data({**self.data, "adb_response": learned})
            try:
                from homeassistant.components import persistent_notification

                persistent_notification.async_create(
                    self.hass,
                    f"Captured sendevent command for {self.host}: `{learned}`",
                    title="ADB mDNS - Learn Sendevent",
                )
            except Exception:
                pass
        return learned

    async def async_download_file(self: Any, device_path: str, local_path: str, timeout: float = 30.0) -> int:
        """Pull ``device_path`` from the TV to an allowlisted ``local_path``."""
        self._validate_allowed_path(local_path)
        try:
            data = await self.client.pull_bytes(device_path, timeout=timeout)
        except AdbAuthError as err:
            raise self._translate_transfer_error(err) from err
        except (AdbConnectionError, AdbTimeoutError, AdbError) as err:
            if hasattr(self.client, "disconnect"):
                await self.client.disconnect()
            raise self._translate_transfer_error(err) from err

        try:
            await self.hass.async_add_executor_job(Path(local_path).write_bytes, data)
        except OSError as err:
            raise HomeAssistantError(f"Failed to write '{local_path}': {err}") from err
        return len(data)

    async def async_upload_file(self: Any, local_path: str, device_path: str, timeout: float = 30.0) -> int:
        """Push an allowlisted ``local_path`` file to ``device_path`` on the TV."""
        self._validate_allowed_path(local_path)
        try:
            data = await self.hass.async_add_executor_job(Path(local_path).read_bytes)
        except OSError as err:
            raise HomeAssistantError(f"Failed to read '{local_path}': {err}") from err

        try:
            await self.client.push_bytes(device_path, data, timeout=timeout)
        except AdbAuthError as err:
            raise self._translate_transfer_error(err) from err
        except (AdbConnectionError, AdbTimeoutError, AdbError) as err:
            if hasattr(self.client, "disconnect"):
                await self.client.disconnect()
            raise self._translate_transfer_error(err) from err
        return len(data)
