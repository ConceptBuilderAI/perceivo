"""The manifest and engine spellings of a review assignment, and a layer's mode."""

from __future__ import annotations

import pytest

from perceivo.reviews._declaration import (
    assignment_to_engine_config,
    effective_review_mode,
    engine_config_to_assignment,
    normalize_property_type,
)


def test_a_manifest_assignment_maps_to_the_engine_keys_and_drops_what_is_unset():
    assert assignment_to_engine_config(
        {
            "assignment_type": "user",
            "assignee_user_sub": "s",
            "assignee_group_id": "",
            "timeout_minutes": None,
            "other": 1,
        }
    ) == {"type": "user", "default_assignee": "s"}


def test_an_engine_assignment_maps_back_and_ignores_other_keys():
    given = {"type": "group", "group_id": "g", "timeout_minutes": 5, "other": 1}
    assert engine_config_to_assignment(given) == {
        "assignment_type": "group",
        "assignee_group_id": "g",
        "timeout_minutes": 5,
    }
    assert engine_config_to_assignment("not a mapping") == {}


@pytest.mark.parametrize(
    ("mode", "required", "expected"),
    [
        ("continue", None, "continue"),
        (None, False, "continue"),
        (None, True, None),
        ("x", None, None),
    ],
)
def test_a_layer_resolves_its_mode_and_no_mode_is_the_default(mode, required, expected):
    assert effective_review_mode(mode, required) == expected


@pytest.mark.parametrize(
    ("declared", "expected"),
    [("string", {"string"}), (["string", "null", 1], {"string"}), (None, set())],
)
def test_a_declared_type_drops_its_null_marker(declared, expected):
    assert normalize_property_type(declared) == expected
