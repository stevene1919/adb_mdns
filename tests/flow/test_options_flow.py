"""Unit tests for AndroidTvAdbOptionsFlowHandler (sources, polling, controls, apps, rules)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from custom_components.adb_mdns.config_flow import AndroidTvAdbConfigFlow
from custom_components.adb_mdns.const import (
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
    CONF_TURN_OFF_COMMAND,
    CONF_TURN_ON_COMMAND,
    CONF_VOLUME_STEP_FALLBACK,
)
from custom_components.adb_mdns.options_flow import AndroidTvAdbOptionsFlowHandler


@pytest.mark.anyio
async def test_options_flow_all_steps() -> None:
    """Test all OptionsFlow steps: init menu, sources, polling, controls, apps, and rules."""
    entry = MagicMock()
    entry.options = {"scan_interval": 15, "enable_wol": True}
    handler = AndroidTvAdbConfigFlow.async_get_options_flow(entry)
    assert isinstance(handler, AndroidTvAdbOptionsFlowHandler)

    init_res = await handler.async_step_init()
    assert init_res["type"] == "menu"
    assert {"sources", "polling", "controls", "apps", "rules"} <= set(init_res["menu_options"])

    assert (await handler.async_step_sources())["step_id"] == "sources"
    res_src = await handler.async_step_sources(
        {
            CONF_INCLUDE_APPS_IN_SOURCES: False,
            CONF_EXCLUDE_UNNAMED_APPS: True,
            CONF_INCLUDE_LAUNCHER_IN_SOURCES: True,
            CONF_ENABLE_CEC_NAMES: False,
        }
    )
    assert res_src["type"] == "create_entry" and res_src["data"][CONF_INCLUDE_APPS_IN_SOURCES] is False

    assert (await handler.async_step_polling())["step_id"] == "polling"
    res_poll = await handler.async_step_polling(
        {CONF_SCAN_INTERVAL: 1, CONF_HEALTH_INTERVAL: 60, CONF_SCREENCAP_INTERVAL: 0}
    )
    assert res_poll["data"][CONF_SCAN_INTERVAL] == 1
    assert res_poll["data"]["enable_wol"] is True

    assert (await handler.async_step_controls())["step_id"] == "controls"
    res_ctrl = await handler.async_step_controls(
        {
            CONF_ENABLE_WOL: False,
            CONF_VOLUME_STEP_FALLBACK: False,
            CONF_KEY_DELAY: 0.5,
            CONF_KEY_REPEAT: 2,
            CONF_TURN_ON_COMMAND: "input keyevent 224",
            CONF_TURN_OFF_COMMAND: "input keyevent 223",
        }
    )
    assert res_ctrl["data"][CONF_KEY_REPEAT] == 2

    # Clearing turn_on_command / turn_off_command removes them cleanly
    entry.options = {CONF_TURN_ON_COMMAND: "old_on", CONF_TURN_OFF_COMMAND: "old_off"}
    res_clear = await handler.async_step_controls(
        {
            CONF_ENABLE_WOL: True,
            CONF_VOLUME_STEP_FALLBACK: True,
            CONF_KEY_DELAY: 0.2,
            CONF_KEY_REPEAT: 1,
            CONF_TURN_ON_COMMAND: "",
            CONF_TURN_OFF_COMMAND: "   ",
        }
    )
    assert CONF_TURN_ON_COMMAND not in res_clear["data"]
    assert CONF_TURN_OFF_COMMAND not in res_clear["data"]

    # Apps step: add, edit, delete
    entry.options = {}
    assert (await handler.async_step_apps())["step_id"] == "apps"
    assert (await handler.async_step_apps({"app_selection": "__new__"}))["step_id"] == "apps"
    res_app = await handler.async_step_apps({"app_id": "com.example.tv", "app_name": "Example TV"})
    assert res_app["data"]["apps"] == {"com.example.tv": "Example TV"}

    entry.options = {"apps": {"com.example.tv": "Example TV"}}
    assert (await handler.async_step_apps({"app_selection": "com.example.tv"}))["step_id"] == "apps"
    res_app_del = await handler.async_step_apps({"app_delete": True})
    assert "apps" not in res_app_del["data"]

    # Rules step: invalid error, add, edit, delete
    entry.options = {}
    assert (await handler.async_step_rules())["step_id"] == "rules"
    assert (await handler.async_step_rules({"rule_selection": "__new__"}))["step_id"] == "rules"
    res_bad = await handler.async_step_rules({"rule_id": "com.plexapp.android", "rule_values": ["not_a_state"]})
    assert res_bad["type"] == "form" and res_bad["errors"] == {"base": "invalid_det_rules"}

    res_rule = await handler.async_step_rules(
        {
            "rule_id": "com.plexapp.android",
            "rule_values": '[{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "idle"]',
        }
    )
    assert res_rule["data"]["state_detection_rules"]["com.plexapp.android"][0] == {
        "paused": {"media_session_state": 3, "wake_lock_size": 1}
    }

    entry.options = {"state_detection_rules": res_rule["data"]["state_detection_rules"]}
    assert (await handler.async_step_rules({"rule_selection": "com.plexapp.android"}))["step_id"] == "rules"
    res_rule_del = await handler.async_step_rules({"rule_delete": True})
    assert "state_detection_rules" not in res_rule_del["data"]
