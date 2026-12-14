"""Custom per-app state detection rules (Layer 1, HA Core ``androidtv`` parity)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

VALID_STATES = ("idle", "off", "playing", "paused", "standby")
VALID_STATE_PROPERTIES = ("media_session_state", "audio_state")
VALID_PROPERTIES = ("media_session_state", "audio_state", "wake_lock_size")
VALID_PROPERTY_TYPES: dict[str, type] = {
    "media_session_state": int,
    "audio_state": str,
    "wake_lock_size": int,
}

_VALID_STR_RULES = VALID_STATES + VALID_STATE_PROPERTIES


def validate_state_detection_rules(rules: Any) -> list[Any]:
    """Validate a per-app list of state detection rules, raising ``ValueError`` on invalid entries."""
    if not isinstance(rules, list):
        rules = [rules]
    if not rules:
        raise ValueError("State detection rules list must not be empty")

    for rule in rules:
        if isinstance(rule, str):
            if rule not in _VALID_STR_RULES:
                raise ValueError(f"Invalid rule '{rule}'; expected one of {_VALID_STR_RULES}")
        elif isinstance(rule, dict):
            if not rule:
                raise ValueError("Conditional rule mapping must not be empty")
            for state, conditions in rule.items():
                if state not in VALID_STATES:
                    raise ValueError(f"Invalid target state '{state}'; expected one of {VALID_STATES}")
                if not isinstance(conditions, dict) or not conditions:
                    raise ValueError(f"Conditions for state '{state}' must be a non-empty mapping")
                for prop, val in conditions.items():
                    if prop not in VALID_PROPERTIES:
                        raise ValueError(f"Invalid property '{prop}'; expected one of {VALID_PROPERTIES}")
                    expected_type = VALID_PROPERTY_TYPES[prop]
                    if not isinstance(val, expected_type) or (expected_type is int and isinstance(val, bool)):
                        raise ValueError(
                            f"Conditional value for '{prop}' must be {expected_type.__name__}, got {type(val).__name__}"
                        )
        else:
            raise ValueError(f"Expected a string or mapping rule, got {type(rule).__name__}")
    return list(rules)


def _conditions_match(
    conditions: Mapping[str, Any],
    *,
    media_session_state: int | None,
    wake_lock_size: int | None,
    audio_state: str | None,
) -> bool:
    for key, expected in conditions.items():
        if key == "media_session_state":
            if media_session_state is None or media_session_state != expected:
                return False
        elif key == "wake_lock_size":
            if wake_lock_size is None or wake_lock_size != expected:
                return False
        elif key == "audio_state":
            if audio_state is None or audio_state != expected:
                return False
        else:
            return False
    return True


def evaluate_state_detection_rules(
    rules_map: Mapping[str, Any] | None,
    current_app: str | None,
    *,
    media_session_state: int | None,
    wake_lock_size: int | None,
    audio_state: str | None,
) -> str | None:
    """Evaluate custom state detection rules for ``current_app``."""
    if not isinstance(rules_map, Mapping) or not current_app or current_app not in rules_map:
        return None
    rules = rules_map[current_app]
    if not isinstance(rules, list):
        return None

    for rule in rules:
        if isinstance(rule, str):
            if rule in VALID_STATES:
                return rule
            if rule == "media_session_state":
                if media_session_state == 2:
                    return "paused"
                if media_session_state in (3, 4, 5, 6):
                    return "playing"
                if media_session_state is not None:
                    return "idle"
            elif rule == "audio_state" and audio_state in VALID_STATES:
                return audio_state
        elif isinstance(rule, Mapping):
            for state, conditions in rule.items():
                if (
                    state in VALID_STATES
                    and isinstance(conditions, Mapping)
                    and _conditions_match(
                        conditions,
                        media_session_state=media_session_state,
                        wake_lock_size=wake_lock_size,
                        audio_state=audio_state,
                    )
                ):
                    return str(state)
    return None


__all__ = [
    "VALID_PROPERTIES",
    "VALID_PROPERTY_TYPES",
    "VALID_STATES",
    "VALID_STATE_PROPERTIES",
    "evaluate_state_detection_rules",
    "validate_state_detection_rules",
]
