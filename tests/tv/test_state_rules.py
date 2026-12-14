"""Unit tests for custom per-app state detection rules (Layer 1)."""

from __future__ import annotations

import pytest

from custom_components.adb_mdns.tv.state_rules import (
    evaluate_state_detection_rules,
    validate_state_detection_rules,
)


def test_validate_state_detection_rules_branches() -> None:
    """Test validation of valid and invalid state detection rule shapes."""
    assert validate_state_detection_rules("playing") == ["playing"]
    assert (
        len(validate_state_detection_rules([{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "idle"])) == 2
    )

    for bad_rule in (
        [],
        ["invalid_state"],
        [123],
        [{}],
        [{"unknown_state": {"wake_lock_size": 1}}],
        [{"playing": "not_a_dict"}],
        [{"playing": {}}],
        [{"playing": {"bad_prop": 1}}],
        [{"playing": {"wake_lock_size": True}}],
        [{"playing": {"audio_state": 123}}],
    ):
        with pytest.raises(ValueError):
            validate_state_detection_rules(bad_rule)


def test_evaluate_state_detection_rules_branches() -> None:
    """Test evaluation of constant, property, and conditional state detection rules."""
    assert (
        evaluate_state_detection_rules(None, "app", media_session_state=3, wake_lock_size=1, audio_state=None) is None
    )
    assert (
        evaluate_state_detection_rules(
            {"app": "not_a_list"}, "app", media_session_state=3, wake_lock_size=1, audio_state=None
        )
        is None
    )

    rules_map = {
        "com.plexapp.android": [{"paused": {"media_session_state": 3, "wake_lock_size": 1}}, "playing"],
        "com.example.ms": ["media_session_state"],
        "com.example.audio": ["audio_state"],
        "com.example.cond": [{"playing": {"audio_state": "playing", "unknown_key": 1}}, "idle"],
    }
    assert (
        evaluate_state_detection_rules(
            rules_map, "com.plexapp.android", media_session_state=3, wake_lock_size=1, audio_state=None
        )
        == "paused"
    )
    assert (
        evaluate_state_detection_rules(
            rules_map, "com.example.ms", media_session_state=2, wake_lock_size=None, audio_state=None
        )
        == "paused"
    )
    assert (
        evaluate_state_detection_rules(
            rules_map, "com.example.ms", media_session_state=3, wake_lock_size=None, audio_state=None
        )
        == "playing"
    )
    assert (
        evaluate_state_detection_rules(
            rules_map, "com.example.ms", media_session_state=0, wake_lock_size=None, audio_state=None
        )
        == "idle"
    )
    assert (
        evaluate_state_detection_rules(
            rules_map, "com.example.audio", media_session_state=None, wake_lock_size=None, audio_state="playing"
        )
        == "playing"
    )
    assert (
        evaluate_state_detection_rules(
            rules_map, "com.example.cond", media_session_state=None, wake_lock_size=None, audio_state="playing"
        )
        == "idle"
    )
    assert (
        evaluate_state_detection_rules(
            {"a": ["audio_state"]}, "a", media_session_state=None, wake_lock_size=None, audio_state="bogus"
        )
        is None
    )
