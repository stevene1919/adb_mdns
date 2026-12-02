"""Tests verifying Home Assistant Quality Scale and metadata compliance."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from custom_components.adb_mdns import PLATFORMS
from custom_components.adb_mdns.binary_sensor import PARALLEL_UPDATES as BS_PARALLEL_UPDATES
from custom_components.adb_mdns.button import PARALLEL_UPDATES as BTN_PARALLEL_UPDATES
from custom_components.adb_mdns.media_player import PARALLEL_UPDATES as MP_PARALLEL_UPDATES
from custom_components.adb_mdns.remote import PARALLEL_UPDATES as REMOTE_PARALLEL_UPDATES
from custom_components.adb_mdns.sensor import PARALLEL_UPDATES as SENSOR_PARALLEL_UPDATES
from custom_components.adb_mdns.switch import PARALLEL_UPDATES as SW_PARALLEL_UPDATES

INTEGRATION_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "adb_mdns"


def test_manifest_and_hacs_metadata() -> None:
    """Verify manifest.json stays pinned to bronze and hacs.json has required fields."""
    manifest = json.loads((INTEGRATION_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["domain"] == "adb_mdns"
    assert manifest["quality_scale"] == "bronze"
    assert manifest["config_flow"] is True
    assert manifest["iot_class"] == "local_polling"
    assert manifest["integration_type"] == "device"
    assert "zeroconf" in manifest["dependencies"]
    assert manifest["issue_tracker"].startswith("https://github.com/")

    hacs = json.loads((INTEGRATION_DIR.parent.parent / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["name"]
    assert hacs["render_readme"] is True


def test_translations_and_strings_parity() -> None:
    """Verify strings.json and translations/en.json are valid JSON and stay in sync."""
    strings = json.loads((INTEGRATION_DIR / "strings.json").read_text(encoding="utf-8"))
    en_json = json.loads((INTEGRATION_DIR / "translations" / "en.json").read_text(encoding="utf-8"))
    assert set(strings.keys()) == set(en_json.keys())
    assert set(strings["config"]["step"].keys()) == set(en_json["config"]["step"].keys())
    assert set(strings["options"]["step"].keys()) == set(en_json["options"]["step"].keys())


def test_icons_and_quality_scale_files_present() -> None:
    """Verify icons.json, quality_scale.yaml, diagnostics, and repairs modules exist."""
    assert (INTEGRATION_DIR / "icons.json").is_file()
    assert (INTEGRATION_DIR / "quality_scale.yaml").is_file()
    assert (INTEGRATION_DIR / "diagnostics.py").is_file()
    assert (INTEGRATION_DIR / "repairs.py").is_file()
    icons = json.loads((INTEGRATION_DIR / "icons.json").read_text(encoding="utf-8"))
    assert "entity" in icons

    qs = yaml.safe_load((INTEGRATION_DIR / "quality_scale.yaml").read_text(encoding="utf-8"))
    rules = qs["rules"]
    for key in (
        "config-flow-test-coverage",
        "entity-unavailable",
        "log-when-unavailable",
        "parallel-updates",
        "reauthentication-flow",
        "diagnostics",
        "discovery-update-info",
        "reconfiguration-flow",
        "repair-issues",
        "stale-devices",
        "strict-typing",
    ):
        assert key in rules


def test_parallel_updates_and_platforms_declared() -> None:
    """Verify PARALLEL_UPDATES guards across all 6 platforms."""
    assert MP_PARALLEL_UPDATES == 1
    assert REMOTE_PARALLEL_UPDATES == 1
    assert BTN_PARALLEL_UPDATES == 1
    assert SW_PARALLEL_UPDATES == 1
    assert SENSOR_PARALLEL_UPDATES == 0
    assert BS_PARALLEL_UPDATES == 0
    assert len(PLATFORMS) == 6
