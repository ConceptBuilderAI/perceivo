"""The vendored validator knows the array artifact type the platform accepts."""

from __future__ import annotations

from typing import Any

import pytest

from perceivo.validator._platform.utilities.artifact_types import (
    ARRAY_ELEMENT_TYPES,
    BASE_ARTIFACT_TYPES,
    validate_artifact_dict,
    validate_artifact_type,
    validate_base_artifact_type,
)


def test_array_is_a_base_artifact_type() -> None:
    assert "array" in BASE_ARTIFACT_TYPES
    assert validate_artifact_type("array") == "array"
    assert validate_base_artifact_type("array") == "array"


def test_an_array_holds_only_text_json_or_file() -> None:
    assert {"text", "json", "file"} == ARRAY_ELEMENT_TYPES


def test_a_well_formed_array_passes() -> None:
    artifact = {
        "type": "array",
        "content": [
            {"type": "text", "content": "a"},
            {"type": "json", "content": '{"k": 1}'},
            {"type": "file", "content": "b"},
        ],
    }
    assert validate_artifact_dict(artifact) == artifact


@pytest.mark.parametrize(
    ("element", "message"),
    [
        ("text", "array element 0 must be an object"),
        ({"content": "a"}, "array element 0: missing artifact type"),
        ({"type": " "}, "array element 0: missing artifact type"),
        ({"type": "array", "content": []}, "array element 0: unknown artifact type"),
        ({"type": "none"}, "array element 0: unknown artifact type"),
        ({"type": "optional(text)"}, "array element 0: unknown artifact type"),
        ({"type": 3}, "array element 0: unknown artifact type"),
        ({"type": "json", "content": "{not json"}, "array element 0: invalid json"),
    ],
)
def test_a_bad_element_is_refused(element: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        validate_artifact_dict({"type": "array", "content": [element]})


def test_the_refusal_names_the_position_of_the_bad_element() -> None:
    good = {"type": "text", "content": "a"}
    with pytest.raises(ValueError, match="array element 1: unknown artifact type"):
        validate_artifact_dict({"type": "array", "content": [good, {"type": "nope"}]})


@pytest.mark.parametrize("content", [None, "not a list", {"k": 1}])
def test_array_content_must_be_a_list(content: Any) -> None:
    with pytest.raises(ValueError, match="array artifact content must be a list"):
        validate_artifact_dict({"type": "array", "content": content})
