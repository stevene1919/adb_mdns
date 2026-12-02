"""Tests verifying Home Assistant Quality Scale and metadata compliance."""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.adb_mdns import PLATFORMS
from custom_components.adb_mdns.media_player import PARALLEL_UPDATES as MP_PARALLEL_UPDATES
from custom_components.adb_mdns.remote import PARALLEL_UPDATES as REMOTE_PARALLEL_UPDATES

INTEGRATION_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "adb_mdns"


def test_manifest_and_hacs_metadata() -> None:
    """Verify manifest.json and hacs.json required fields."""
    manifest = json.loads((INTEGRATION_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["domain"] == "adb_mdns"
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


def test_parallel_updates_and_platforms_declared() -> None:
    """Verify PARALLEL_UPDATES guards and expected platforms are declared."""
    assert MP_PARALLEL_UPDATES == 1
    assert REMOTE_PARALLEL_UPDATES == 1
    assert len(PLATFORMS) == 6
