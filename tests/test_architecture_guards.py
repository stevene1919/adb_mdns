"""Architectural compliance tests enforcing unidirectional layering and core invariants."""

from __future__ import annotations

import ast
import json
from pathlib import Path

INTEGRATION_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "adb_mdns"

_CORE_FORBIDDEN_INTERNAL = frozenset(
    {
        "tv",
        "coordinator",
        "media_player",
        "remote",
        "sensor",
        "binary_sensor",
        "button",
        "switch",
        "services",
        "services_extra",
        "services_target",
        "config_flow",
        "options_flow",
        "flow_helpers",
        "diagnostics",
        "repairs",
        "entity",
        "const",
    }
)

_TV_FORBIDDEN_INTERNAL = frozenset(
    {
        "coordinator",
        "media_player",
        "remote",
        "sensor",
        "binary_sensor",
        "button",
        "switch",
        "services",
        "services_extra",
        "services_target",
        "config_flow",
        "options_flow",
        "flow_helpers",
        "diagnostics",
        "repairs",
        "entity",
    }
)


def _iter_runtime_imports(py_path: Path, package_subdir: str) -> list[tuple[int, str]]:
    """Return (lineno, target) for non-TYPE_CHECKING imports targeting integration or homeassistant."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"))
    results: list[tuple[int, str]] = []

    def _visit(node: ast.AST) -> None:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            for stmt in node.orelse:
                _visit(stmt)
            return
        if isinstance(node, ast.ImportFrom):
            if node.level >= 2:
                if node.module:
                    results.append((node.lineno, node.module.split(".")[0]))
                else:
                    results.extend((node.lineno, alias.name.split(".")[0]) for alias in node.names)
            elif node.level == 0 and node.module:
                if node.module == "homeassistant" or node.module.startswith("homeassistant."):
                    results.append((node.lineno, "homeassistant"))
                elif node.module.startswith("custom_components.adb_mdns."):
                    target = node.module[len("custom_components.adb_mdns.") :].split(".")[0]
                    if target != package_subdir:
                        results.append((node.lineno, target))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "homeassistant" or alias.name.startswith("homeassistant."):
                    results.append((node.lineno, "homeassistant"))
                elif alias.name.startswith("custom_components.adb_mdns."):
                    target = alias.name[len("custom_components.adb_mdns.") :].split(".")[0]
                    if target != package_subdir:
                        results.append((node.lineno, target))
        for child in ast.iter_child_nodes(node):
            _visit(child)

    _visit(tree)
    return results


def test_unidirectional_layering_compliance() -> None:
    """Layer 0 (core/) and Layer 1 (tv/) must never import upward layers or homeassistant at runtime."""
    core_violations: list[str] = []
    for py_path in sorted((INTEGRATION_DIR / "core").rglob("*.py")):
        for lineno, target in _iter_runtime_imports(py_path, "core"):
            if target == "homeassistant" or target in _CORE_FORBIDDEN_INTERNAL:
                rel = py_path.relative_to(INTEGRATION_DIR)
                core_violations.append(f"{rel}:{lineno} -> {target}")

    tv_violations: list[str] = []
    for py_path in sorted((INTEGRATION_DIR / "tv").rglob("*.py")):
        for lineno, target in _iter_runtime_imports(py_path, "tv"):
            if target == "homeassistant" or target in _TV_FORBIDDEN_INTERNAL:
                rel = py_path.relative_to(INTEGRATION_DIR)
                tv_violations.append(f"{rel}:{lineno} -> {target}")

    assert not core_violations, f"Layer 0 core/ upward or HA imports: {core_violations}"
    assert not tv_violations, f"Layer 1 tv/ upward or HA imports: {tv_violations}"


def test_zero_port_5555_invariant() -> None:
    """Production code must never reference or fall back to legacy plaintext port 5555."""
    violations: list[str] = []
    for py_path in sorted(INTEGRATION_DIR.rglob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and (
                node.value == 5555 or (isinstance(node.value, str) and "5555" in node.value)
            ):
                rel = py_path.relative_to(INTEGRATION_DIR)
                violations.append(f"{rel}:{getattr(node, 'lineno', '?')} -> {node.value!r}")
    assert not violations, f"Port 5555 references found in production code: {violations}"


def test_strings_and_english_translation_parity() -> None:
    """Ensure strings.json and translations/en.json stay 100% synchronized."""
    strings = json.loads((INTEGRATION_DIR / "strings.json").read_text(encoding="utf-8"))
    en_trans = json.loads((INTEGRATION_DIR / "translations" / "en.json").read_text(encoding="utf-8"))
    assert strings == en_trans
