"""ORCH-REVIEW-PORT: a caller's survey_spec must suit the REVIEW it reaches.

The review contract: a static REVIEW with a caller-supplied survey_spec is
an invalid edge; a dynamic REVIEW needs its caller to pass a properly formatted
``survey_spec``.
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from perceivo.validator._orchestration._review_ports import review_port_survey_findings

_TYPES = {"a": "AGENT", "r": "REVIEW", "f": "FSM"}


def _findings(
    request: Optional[dict[str, Any]],
    manifest: Optional[dict[str, Any]],
    *,
    config: Optional[dict[str, Any]] = None,
    caller: str = "a",
) -> list[tuple[str, str, str]]:
    source: dict[str, Any] = {
        "id": "src",
        "node_id": caller,
        "key": "review",
        "port_type": "review",
    }
    if request is not None:
        source["request_data_schema"] = request
    port_map = {"src": source, "dst": {"id": "dst", "node_id": "r", "key": "in", "port_type": "in"}}
    nodes: list[dict[str, Any]] = [{"id": caller}, {"id": "r", "config": config or {}}]
    edges = [{"source_port_id": "src", "target_port_id": "dst", "kind": "INVOKE"}]
    return review_port_survey_findings(
        nodes, edges, port_map, lambda n: _TYPES.get(n, ""), lambda n: manifest
    )


_SPEC = {"survey_spec": {"type": "array", "required": True}}
_STATIC = {"survey_mode": "static", "survey_spec": [{"id": "q", "name": "q", "type": "TEXT"}]}
_DYNAMIC = {"survey_mode": "dynamic"}


def test_static_review_with_a_caller_spec_is_an_invalid_edge():
    (finding,) = _findings(_SPEC, _STATIC)
    assert finding[0] == "ORCH-REVIEW-PORT" and "invalid" in finding[2]


def test_static_review_without_a_caller_spec_is_clean():
    assert _findings({"context": {"type": "object"}}, _STATIC) == []


def test_review_without_survey_mode_is_static():
    assert _findings(_SPEC, {"survey_spec": _STATIC["survey_spec"]})


def test_dynamic_review_with_a_caller_spec_is_clean():
    assert _findings(_SPEC, _DYNAMIC) == []


def test_dynamic_review_without_a_caller_spec_is_refused():
    (finding,) = _findings(None, _DYNAMIC)
    assert "declares no survey_spec" in finding[2]


def test_dynamic_review_with_a_node_override_needs_no_caller_spec():
    config = {"survey_spec": [{"id": "q", "name": "q", "type": "TEXT"}]}
    assert _findings(None, _DYNAMIC, config=config) == []


@pytest.mark.parametrize("spec", [{"type": "object"}, "string - The survey"])
def test_caller_spec_must_be_an_array(spec):
    (finding,) = _findings({"survey_spec": spec}, _DYNAMIC)
    assert "not an array" in finding[1]


def test_shorthand_array_spec_is_clean():
    assert _findings({"survey_spec": "array - The survey"}, _DYNAMIC) == []


def test_unknown_manifest_is_silent():
    assert _findings(_SPEC, None) == []


def test_review_to_review_edges_are_not_callers():
    _TYPES["r2"] = "REVIEW"
    try:
        assert _findings(_SPEC, _STATIC, caller="r2") == []
    finally:
        del _TYPES["r2"]
