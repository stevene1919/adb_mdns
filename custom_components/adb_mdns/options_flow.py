"""Options flow for the Android TV ADB integration."""

from __future__ import annotations

import json
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.selector import (
    ObjectSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_APPS,
    CONF_ENABLE_CEC_NAMES,
    CONF_ENABLE_WOL,
    CONF_EXCLUDE_UNNAMED_APPS,
    CONF_HEALTH_INTERVAL,
    CONF_INCLUDE_APPS_IN_SOURCES,
    CONF_INCLUDE_LAUNCHER_IN_SOURCES,
    CONF_KEY_DELAY,
    CONF_KEY_REPEAT,
    CONF_SCAN_INTERVAL,
    CONF_SCREENCAP_INTERVAL,
    CONF_STATE_DETECTION_RULES,
    CONF_TURN_OFF_COMMAND,
    CONF_TURN_ON_COMMAND,
    CONF_VOLUME_STEP_FALLBACK,
    DEFAULT_ENABLE_CEC_NAMES,
    DEFAULT_ENABLE_WOL,
    DEFAULT_EXCLUDE_UNNAMED_APPS,
    DEFAULT_HEALTH_INTERVAL,
    DEFAULT_INCLUDE_APPS_IN_SOURCES,
    DEFAULT_INCLUDE_LAUNCHER_IN_SOURCES,
    DEFAULT_KEY_DELAY,
    DEFAULT_KEY_REPEAT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SCREENCAP_INTERVAL,
    DEFAULT_VOLUME_STEP_FALLBACK,
)
from .tv import validate_state_detection_rules

_NEW_ITEM_ID = "__new__"
_CONF_APP_SELECTION = "app_selection"
_CONF_APP_ID = "app_id"
_CONF_APP_NAME = "app_name"
_CONF_APP_DELETE = "app_delete"
_CONF_RULE_SELECTION = "rule_selection"
_CONF_RULE_ID = "rule_id"
_CONF_RULE_VALUES = "rule_values"
_CONF_RULE_DELETE = "rule_delete"


class AndroidTvAdbOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for Android TV ADB."""

    def __init__(self, config_entry: config_entries.ConfigEntry | None = None) -> None:
        """Initialize options flow."""
        if config_entry is not None:
            self._initial_config_entry = config_entry
        self._selected_app_id: str | None = None
        self._selected_rule_id: str | None = None

    @property
    def _entry(self) -> config_entries.ConfigEntry | None:
        entry = getattr(self, "_initial_config_entry", None)
        if entry is None:
            try:
                entry = self.config_entry
            except Exception:
                entry = None
        return entry

    def _options(self) -> dict[str, Any]:
        entry = self._entry
        return dict(getattr(entry, "options", {}) or {})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Manage the options menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["sources", "polling", "controls", "apps", "rules"],
        )

    async def async_step_sources(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Configure sources and application visibility."""
        options = self._options()
        if user_input is not None:
            return self.async_create_entry(title="", data={**options, **user_input})

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_INCLUDE_APPS_IN_SOURCES,
                    default=options.get(CONF_INCLUDE_APPS_IN_SOURCES, DEFAULT_INCLUDE_APPS_IN_SOURCES),
                ): bool,
                vol.Optional(
                    CONF_EXCLUDE_UNNAMED_APPS,
                    default=options.get(CONF_EXCLUDE_UNNAMED_APPS, DEFAULT_EXCLUDE_UNNAMED_APPS),
                ): bool,
                vol.Optional(
                    CONF_INCLUDE_LAUNCHER_IN_SOURCES,
                    default=options.get(CONF_INCLUDE_LAUNCHER_IN_SOURCES, DEFAULT_INCLUDE_LAUNCHER_IN_SOURCES),
                ): bool,
                vol.Optional(
                    CONF_ENABLE_CEC_NAMES,
                    default=options.get(CONF_ENABLE_CEC_NAMES, DEFAULT_ENABLE_CEC_NAMES),
                ): bool,
            }
        )
        return self.async_show_form(step_id="sources", data_schema=schema)

    async def async_step_polling(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Configure polling intervals and screen capture telemetry."""
        options = self._options()
        if user_input is not None:
            return self.async_create_entry(title="", data={**options, **user_input})

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
                vol.Optional(
                    CONF_HEALTH_INTERVAL,
                    default=options.get(CONF_HEALTH_INTERVAL, DEFAULT_HEALTH_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Range(min=15, max=300)),
                vol.Optional(
                    CONF_SCREENCAP_INTERVAL,
                    default=options.get(CONF_SCREENCAP_INTERVAL, DEFAULT_SCREENCAP_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=120)),
            }
        )
        return self.async_show_form(step_id="polling", data_schema=schema)

    async def async_step_controls(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Configure remote controls, volume fallback, and Wake-on-LAN."""
        options = self._options()
        if user_input is not None:
            merged = {**options, **user_input}
            for key in (CONF_TURN_ON_COMMAND, CONF_TURN_OFF_COMMAND):
                val = str(user_input.get(key) or "").strip()
                if val:
                    merged[key] = val
                else:
                    merged.pop(key, None)
            return self.async_create_entry(title="", data=merged)

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_ENABLE_WOL,
                    default=options.get(CONF_ENABLE_WOL, DEFAULT_ENABLE_WOL),
                ): bool,
                vol.Optional(
                    CONF_VOLUME_STEP_FALLBACK,
                    default=options.get(CONF_VOLUME_STEP_FALLBACK, DEFAULT_VOLUME_STEP_FALLBACK),
                ): bool,
                vol.Optional(
                    CONF_KEY_DELAY,
                    default=options.get(CONF_KEY_DELAY, DEFAULT_KEY_DELAY),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.05, max=2.0)),
                vol.Optional(
                    CONF_KEY_REPEAT,
                    default=options.get(CONF_KEY_REPEAT, DEFAULT_KEY_REPEAT),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=10)),
                vol.Optional(
                    CONF_TURN_ON_COMMAND,
                    description={"suggested_value": options.get(CONF_TURN_ON_COMMAND, "")},
                ): str,
                vol.Optional(
                    CONF_TURN_OFF_COMMAND,
                    description={"suggested_value": options.get(CONF_TURN_OFF_COMMAND, "")},
                ): str,
            }
        )
        return self.async_show_form(step_id="controls", data_schema=schema)

    async def async_step_apps(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Manage custom friendly app name mappings (CONF_APPS)."""
        options = self._options()
        apps: dict[str, str] = {str(k): str(v) for k, v in (options.get(CONF_APPS) or {}).items()}

        if user_input is None:
            self._selected_app_id = None
            choices = [SelectOptionDict(value=_NEW_ITEM_ID, label="Add new app")] + [
                SelectOptionDict(value=pkg, label=f"{name} ({pkg})" if name else pkg)
                for pkg, name in sorted(apps.items())
            ]
            return self.async_show_form(
                step_id="apps",
                data_schema=vol.Schema(
                    {
                        vol.Required(_CONF_APP_SELECTION, default=_NEW_ITEM_ID): SelectSelector(
                            SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
                        )
                    }
                ),
            )

        if _CONF_APP_SELECTION in user_input:
            self._selected_app_id = str(user_input[_CONF_APP_SELECTION])
            return self._show_app_edit_form(apps, self._selected_app_id)

        app_id = str(user_input.get(_CONF_APP_ID) or self._selected_app_id or "").strip()
        if app_id and app_id != _NEW_ITEM_ID:
            if user_input.get(_CONF_APP_DELETE):
                apps.pop(app_id, None)
            else:
                apps[app_id] = str(user_input.get(_CONF_APP_NAME) or "").strip()
        self._selected_app_id = None
        merged = {**options}
        if apps:
            merged[CONF_APPS] = apps
        else:
            merged.pop(CONF_APPS, None)
        return self.async_create_entry(title="", data=merged)

    def _show_app_edit_form(self, apps: dict[str, str], app_id: str) -> config_entries.ConfigFlowResult:
        if app_id == _NEW_ITEM_ID:
            schema = vol.Schema({vol.Required(_CONF_APP_ID): str, vol.Optional(_CONF_APP_NAME, default=""): str})
        else:
            schema = vol.Schema(
                {
                    vol.Optional(_CONF_APP_NAME, description={"suggested_value": apps.get(app_id, "")}): str,
                    vol.Optional(_CONF_APP_DELETE, default=False): bool,
                }
            )
        return self.async_show_form(
            step_id="apps",
            data_schema=schema,
            description_placeholders={"app_id": app_id if app_id != _NEW_ITEM_ID else "New App"},
        )

    async def async_step_rules(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Manage custom per-app state detection rules (CONF_STATE_DETECTION_RULES)."""
        options = self._options()
        rules: dict[str, Any] = dict(options.get(CONF_STATE_DETECTION_RULES) or {})

        if user_input is None:
            self._selected_rule_id = None
            choices = [SelectOptionDict(value=_NEW_ITEM_ID, label="Add new rule")] + [
                SelectOptionDict(value=pkg, label=pkg) for pkg in sorted(rules)
            ]
            return self.async_show_form(
                step_id="rules",
                data_schema=vol.Schema(
                    {
                        vol.Required(_CONF_RULE_SELECTION, default=_NEW_ITEM_ID): SelectSelector(
                            SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
                        )
                    }
                ),
            )

        if _CONF_RULE_SELECTION in user_input:
            self._selected_rule_id = str(user_input[_CONF_RULE_SELECTION])
            return self._show_rule_edit_form(rules, self._selected_rule_id)

        rule_id = str(user_input.get(_CONF_RULE_ID) or self._selected_rule_id or "").strip()
        if rule_id and rule_id != _NEW_ITEM_ID:
            if user_input.get(_CONF_RULE_DELETE):
                rules.pop(rule_id, None)
            elif (raw_val := user_input.get(_CONF_RULE_VALUES)) is not None:
                try:
                    parsed = (
                        json.loads(raw_val)
                        if isinstance(raw_val, str) and raw_val.strip().startswith(("[", "{"))
                        else raw_val
                    )
                    rules[rule_id] = validate_state_detection_rules(parsed)
                except (ValueError, json.JSONDecodeError):
                    return self._show_rule_edit_form(
                        rules,
                        self._selected_rule_id or _NEW_ITEM_ID,
                        errors={"base": "invalid_det_rules"},
                    )
        self._selected_rule_id = None
        merged = {**options}
        if rules:
            merged[CONF_STATE_DETECTION_RULES] = rules
        else:
            merged.pop(CONF_STATE_DETECTION_RULES, None)
        return self.async_create_entry(title="", data=merged)

    def _show_rule_edit_form(
        self,
        rules: dict[str, Any],
        rule_id: str,
        errors: dict[str, str] | None = None,
    ) -> config_entries.ConfigFlowResult:
        existing = rules.get(rule_id)
        if rule_id == _NEW_ITEM_ID:
            schema = vol.Schema({vol.Required(_CONF_RULE_ID): str, vol.Required(_CONF_RULE_VALUES): ObjectSelector()})
        else:
            schema = vol.Schema(
                {
                    vol.Optional(_CONF_RULE_VALUES, default=existing): ObjectSelector(),
                    vol.Optional(_CONF_RULE_DELETE, default=False): bool,
                }
            )
        return self.async_show_form(
            step_id="rules",
            data_schema=schema,
            description_placeholders={"rule_id": rule_id if rule_id != _NEW_ITEM_ID else "New Rule"},
            errors=errors,
        )
