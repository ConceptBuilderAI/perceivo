"""The REVIEW declaration checks: continue mode, answer types and graph rules.

* ``REVIEW_MODE_INVALID`` on node overrides, and the publish refusal;
* dynamic mode is exempt from the survey requirement, an AGENT's ``review`` port
  type is legal, the caller of a continue-mode REVIEW is checked against exactly
  the continue keys, and the answer types.

Split out of ``test_review_declaration_checks``, which holds the manifest
fixtures shared here.
"""

from __future__ import annotations

import pytest

from perceivo.reviews._declaration import CONTINUE_RESPONSE_KEYS, response_types_for
from perceivo.validator._contracts import validate_port_contract_match
from perceivo.validator._orchestration._edges import port_type_findings
from perceivo.validator._orchestration._node_rules import _validate_review_survey_spec
from perceivo.validator._orchestration._review_nodes import (
    CONTINUE_RESPONSE_SCHEMA,
    REVIEW_MODE_INVALID,
    continue_mode_port_map,
    effective_review_mode,
    review_override_checks,
)
from perceivo.validator._review import add_review_checks, is_review_refusal
from tests.unit.test_review_declaration_checks import _checks, _ids, _manifest

# -- Ruling 10: continue mode ------------------------------------------------------


def test_continue_mode_judges_the_declared_answer_contract_for_the_record():
    """Whatever survey contract is declared, the caller sees the continue keys; the
    declared contract governs the review record, so it is still judged."""
    assert _checks(_manifest(review_mode="continue")) == []
    bad = _manifest(review_mode="continue")
    bad["input_ports"][0]["response_data"]["extra"] = {"type": "string"}
    assert "VAL-REVIEW-RESPONSE" in _ids(bad)


@pytest.mark.parametrize("review_mode", ["continue", "pause", "stop"])
def test_a_review_port_declaring_only_the_continue_keys_fails(review_mode):
    """The continue keys are the caller's INVOKE view, never the REVIEW's own
    declaration: no deviation is allowed in any mode."""
    manifest = _manifest(review_mode=review_mode)
    manifest["input_ports"][0]["response_data"] = {
        key: {"type": "string", "required": True} for key in CONTINUE_RESPONSE_KEYS
    }
    titles: set[str] = set()
    add_review_checks(
        manifest,
        lambda cid, sev, cat, title, msg, suggestion=None: (
            titles.add(title) if cid == "VAL-REVIEW-RESPONSE" and sev == "error" else None
        ),
    )
    assert "Continue key declared on the REVIEW" in titles
    assert "Required answer not declared" in titles


def _caller_and_review(caller_response: dict) -> tuple[dict, dict]:
    caller = {
        "id": "p_caller",
        "node_id": "agent",
        "port_type": "review",
        "request_data_schema": {"content": {"type": "string", "required": True}},
        "response_data_schema": caller_response,
    }
    review = {
        "id": "p_review",
        "node_id": "rev",
        "port_type": "in",
        "request_data_schema": {"content": {"type": "string", "required": True}},
        "response_data_schema": {"approved": {"type": "boolean", "required": True}},
    }
    return caller, review


@pytest.mark.parametrize(
    ("node_config", "manifest", "expected"),
    [
        ({"review_mode": "continue"}, {"review_mode": "stop"}, "continue"),
        ({}, {"review_mode": "pause"}, "pause"),
        ({}, None, None),
    ],
)
def test_effective_review_mode_is_node_then_manifest_with_no_default(
    node_config, manifest, expected
):
    assert effective_review_mode({"config": node_config}, manifest) == expected


def test_the_caller_of_a_continue_review_is_checked_against_the_continue_keys():
    caller, review = _caller_and_review({"approved": {"type": "boolean", "required": True}})
    ports = {"p_caller": caller, "p_review": review}
    node_type = {"agent": "AGENT", "rev": "REVIEW"}.get
    # Stop mode: the answers come back, so a caller requiring `approved` matches.
    stop_nodes = [{"id": "rev", "config": {"review_mode": "stop"}}]
    shaped = continue_mode_port_map(stop_nodes, ports, node_type, None)
    assert validate_port_contract_match(caller, shaped["p_review"], "INVOKE") == []
    # Continue mode: the caller receives only the continue keys, so it does not.
    continue_nodes = [{"id": "rev", "config": {"review_mode": "continue"}}]
    shaped = continue_mode_port_map(continue_nodes, ports, node_type, None)
    assert shaped["p_review"]["response_data_schema"] == CONTINUE_RESPONSE_SCHEMA
    assert validate_port_contract_match(caller, shaped["p_review"], "INVOKE")
    assert ports["p_review"]["response_data_schema"] == review["response_data_schema"]
    # A caller that asks for the continue keys matches.
    keys_caller, _ = _caller_and_review(
        {key: {"type": "string", "required": True} for key in CONTINUE_RESPONSE_KEYS}
    )
    assert validate_port_contract_match(keys_caller, shaped["p_review"], "INVOKE") == []


def test_a_continue_mode_manifest_reaches_the_caller_check():
    manifest_of = {"rev": {"review_mode": "continue"}}.get
    caller, review = _caller_and_review({})
    shaped = continue_mode_port_map(
        [{"id": "rev", "config": {}}],
        {"p_caller": caller, "p_review": review},
        {"agent": "AGENT", "rev": "REVIEW"}.get,
        manifest_of,
    )
    assert shaped["p_review"]["response_data_schema"] == CONTINUE_RESPONSE_SCHEMA


# -- Ruling 10: answer types --------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ({"type": "BOOLEAN"}, {"boolean"}),
        ({"type": "TEXT_SHORT"}, {"string"}),
        ({"type": "TEXT_LONG"}, {"string"}),
        ({"type": "SINGLE_CHOICE"}, {"string"}),
        ({"type": "MULTI_CHOICE"}, {"array"}),
        ({"type": "RATING_STARS"}, {"integer"}),
        ({"type": "RATING_STARS", "config": {"step": 0.5}}, {"integer"}),
        ({"type": "RATING_NUMERIC"}, {"integer"}),
        ({"type": "RATING_NUMERIC", "config": {"step": 0.5}}, {"float"}),
        ({"type": "RATING_SLIDER", "config": {"step": 5}}, {"integer"}),
        ({"type": "RATING_SLIDER", "config": {"step": 0.25}}, {"float"}),
    ],
)
def test_answer_types(question, expected):
    allowed = response_types_for(question)
    assert set(allowed) == expected
    assert "number" not in allowed


def test_a_float_answer_for_an_integer_rating_is_a_mismatch():
    rating = {
        "id": "q1",
        "name": "score",
        "type": "RATING_NUMERIC",
        "label": "Score",
        "required": True,
    }
    manifest = _manifest(survey_spec=[rating])
    manifest["input_ports"][0]["response_data"] = {"score": {"type": "float", "required": True}}
    assert "VAL-REVIEW-RESPONSE" in _ids(manifest)
    rating["config"] = {"min": 0, "max": 1, "step": 0.1}
    assert "VAL-REVIEW-RESPONSE" not in _ids(manifest)


# -- graph rules -----------------------------------------------------------------


def test_review_mode_invalid_on_a_node_override():
    nodes = [{"id": "rev", "config": {"review_mode": "stop", "pause_timeout_minutes": 5}}]
    checks = review_override_checks(nodes, lambda node, index: True, None)
    assert [c.id for c in checks] == ["ORCH-REVIEW-MODE-INVALID-001"]
    assert REVIEW_MODE_INVALID in checks[0].message
    assert is_review_refusal(checks[0].id, checks[0].severity)
    ok = [{"id": "rev", "config": {"review_mode": "pause", "pause_timeout_minutes": 5}}]
    assert review_override_checks(ok, lambda node, index: True, None) == []


def test_a_dynamic_review_node_needs_no_survey_questions():
    nodes = [{"id": "rev", "component_type": "REVIEW", "config": {}}]
    node_type = {"rev": "REVIEW"}.get
    assert (
        _validate_review_survey_spec(nodes, node_type, {"rev": {"survey_mode": "dynamic"}}.get)
        == []
    )
    static = _validate_review_survey_spec(nodes, node_type, {"rev": {"survey_mode": "static"}}.get)
    assert [c.id for c in static] == ["ORCH-REVIEW-001"]


def test_an_agent_review_port_type_is_legal():
    ports = [
        {"id": "a", "node_id": "agent", "port_type": "review"},
        {"id": "r", "node_id": "rev", "port_type": "in"},
    ]
    node_type = {"agent": "AGENT", "rev": "REVIEW"}.get
    assert port_type_findings(ports, node_type) == []
    bad = [{"id": "r", "node_id": "rev", "port_type": "review"}]
    assert port_type_findings(bad, node_type)


def test_is_review_refusal_names_review_errors_only():
    assert is_review_refusal("component/VAL-REVIEW-MODE", "error")
    assert not is_review_refusal("VAL-REVIEW-SURVEY-LEGACY", "warning")
    assert not is_review_refusal("VAL-CONTRACT-RESP-001", "error")
