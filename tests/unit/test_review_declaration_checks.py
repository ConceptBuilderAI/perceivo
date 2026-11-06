"""The REVIEW declaration checks.

* every ``VAL-REVIEW-*`` check, passing and failing, on the one bidirectional IN
  port; answers and ``survey_spec`` on any other port are never read;
* the survey mode, the review mode and the assignment checks.

Continue mode, the answer types and the graph rules are in
``test_review_declaration_continue_and_graph``.

The manifest-only REVIEW end to end is in ``test_review_sample_end_to_end``.
"""

from __future__ import annotations

import copy

import pytest

from perceivo.validator._port_rules import _manifest_ports, validate_port_rules
from perceivo.validator._review import add_review_checks, is_review_refusal

QUESTIONS = [
    {"id": "q1", "name": "approved", "type": "BOOLEAN", "label": "Approve?", "required": True},
    {"id": "q2", "name": "feedback", "type": "TEXT_LONG", "label": "Why", "required": False},
]


def _manifest(**overrides) -> dict:
    """A valid static REVIEW manifest on the platform's one bidirectional IN port."""
    manifest = {
        "extension_type": "REVIEW",
        "name": "check",
        "survey_mode": "static",
        "survey_spec": copy.deepcopy(QUESTIONS),
        "review_mode": "stop",
        "input_ports": [
            {
                "port_name": "input",
                "port_type": "in",
                "request_data": {"content": {"type": "string", "required": True}},
                "response_data": {
                    "approved": {"type": "boolean", "required": True},
                    "feedback": {"type": "string", "required": False},
                },
            }
        ],
    }
    manifest.update(overrides)
    return manifest


def _dynamic_manifest(**overrides) -> dict:
    manifest = _manifest(survey_mode="dynamic")
    del manifest["survey_spec"]
    port = manifest["input_ports"][0]
    port["request_data"]["survey_spec"] = {"type": "array", "required": True}
    del port["response_data"]
    port["response_data_contract"] = "dynamic"
    port["response_data_contract_reason"] = "the caller names the questions"
    manifest.update(overrides)
    return manifest


def _checks(manifest) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    add_review_checks(
        manifest, lambda cid, sev, cat, title, msg, suggestion=None: found.append((cid, sev))
    )
    return found


def _ids(manifest) -> set[str]:
    return {cid for cid, _ in _checks(manifest)}


# -- each VAL-REVIEW check: pass and fail -----------------------------------------


def test_a_valid_static_manifest_passes_every_check():
    assert _checks(_manifest()) == []


def test_a_valid_dynamic_manifest_passes_every_check():
    assert _checks(_dynamic_manifest()) == []


def test_survey_empty():
    assert "VAL-REVIEW-SURVEY-EMPTY" in _ids(_manifest(survey_spec=[]))
    assert "VAL-REVIEW-SURVEY-EMPTY" not in _ids(_manifest())


@pytest.mark.parametrize(
    "question",
    [
        {"id": "q1", "name": "approved", "type": "NOT_A_TYPE", "label": "x"},
        {"id": "q1", "name": "approved", "type": "SINGLE_CHOICE", "label": "x"},  # no options
        {"id": "q1", "name": "approved", "type": "BOOLEAN", "label": "x", "colour": "red"},
    ],
    ids=["unknown-type", "choice-without-options", "unknown-key"],
)
def test_question_fails(question):
    manifest = _manifest(survey_spec=[question])
    manifest["input_ports"][0]["response_data"] = {"approved": {"type": "string"}}
    assert "VAL-REVIEW-QUESTION" in _ids(manifest)


def test_question_duplicate_name_fails():
    twice = [dict(QUESTIONS[0]), dict(QUESTIONS[0], id="q9")]
    assert "VAL-REVIEW-QUESTION" in _ids(_manifest(survey_spec=twice))


def test_response_fails_on_a_key_no_question_names():
    manifest = _manifest()
    manifest["input_ports"][0]["response_data"]["extra"] = {"type": "string"}
    assert "VAL-REVIEW-RESPONSE" in _ids(manifest)


def test_response_fails_on_a_missing_required_answer():
    manifest = _manifest()
    del manifest["input_ports"][0]["response_data"]["approved"]
    assert "VAL-REVIEW-RESPONSE" in _ids(manifest)


def test_response_fails_on_a_wrong_answer_type():
    manifest = _manifest()
    manifest["input_ports"][0]["response_data"]["approved"] = {"type": "string"}
    assert "VAL-REVIEW-RESPONSE" in _ids(manifest)


def test_the_answers_are_read_from_the_in_port_only():
    """An output port's response_data never stands in for the IN port's answers."""
    manifest = _manifest()
    manifest["input_ports"][0]["response_data"] = {"wrong": {"type": "string"}}
    assert "VAL-REVIEW-RESPONSE" in _ids(manifest)
    manifest["output_ports"] = [
        {"port_name": "out", "response_data": {"approved": {"type": "boolean"}}}
    ]
    assert "VAL-REVIEW-RESPONSE" in _ids(manifest)
    assert _port_rule_errors(manifest)


def _port_rule_errors(manifest) -> list[str]:
    ports = _manifest_ports(manifest)
    return [c.message for c in validate_port_rules("REVIEW", ports) if c.severity == "error"]


@pytest.mark.parametrize("section", ["output_ports", "review_ports", "second_input_port"])
def test_a_survey_spec_on_any_other_port_is_not_read_and_the_node_fails(section):
    """Only the single IN port is read. A survey_spec elsewhere is not found, so the
    dynamic declaration fails, and the extra port fails the port-shape check."""
    manifest = _dynamic_manifest()
    in_port = manifest["input_ports"][0]
    del in_port["request_data"]["survey_spec"]
    other = {
        "port_name": "other",
        "request_data": {"survey_spec": {"type": "array", "required": True}},
        "response_data_contract": "dynamic",
        "response_data_contract_reason": "the caller names the questions",
    }
    if section == "second_input_port":
        manifest["input_ports"].append({**other, "port_type": "in"})
    else:
        manifest[section] = [other]
    titles = [t for cid, t in _titled(manifest) if cid == "VAL-REVIEW-DYNAMIC"]
    assert "Dynamic survey not declared on the IN port" in titles
    assert _port_rule_errors(manifest)


def test_two_in_ports_are_not_read_even_when_one_is_valid():
    """No lookup picks one of several IN ports, so a second IN port cannot partly work."""
    manifest = _dynamic_manifest()
    manifest["input_ports"].append(copy.deepcopy(manifest["input_ports"][0]))
    manifest["input_ports"][1]["port_name"] = "second"
    assert "VAL-REVIEW-DYNAMIC" in _ids(manifest)
    assert _port_rule_errors(manifest)
    static = _manifest()
    static["input_ports"].append(copy.deepcopy(static["input_ports"][0]))
    static["input_ports"][1]["port_name"] = "second"
    assert "VAL-REVIEW-RESPONSE" in _ids(static)
    assert _port_rule_errors(static)


def test_dynamic_fails_without_the_review_port_survey_spec():
    manifest = _dynamic_manifest()
    del manifest["input_ports"][0]["request_data"]["survey_spec"]
    assert "VAL-REVIEW-DYNAMIC" in _ids(manifest)


@pytest.mark.parametrize(
    "survey_spec",
    [
        "array - the questions the caller sends",
        "object - the questions the caller sends",
        {"type": "array", "required": True},
        {"type": "object"},
    ],
    ids=["array-shorthand", "object-shorthand", "array-mapping", "object-mapping"],
)
def test_dynamic_accepts_the_review_port_survey_spec_shorthand_and_mapping(survey_spec):
    manifest = _dynamic_manifest()
    manifest["input_ports"][0]["request_data"]["survey_spec"] = survey_spec
    assert "VAL-REVIEW-DYNAMIC" not in _ids(manifest)


@pytest.mark.parametrize(
    "survey_spec",
    [
        "string - the questions",
        "array (optional) - the questions",
        {"type": "integer", "required": True},
        {"type": "array", "required": False},
    ],
    ids=["string-shorthand", "optional-shorthand", "integer-mapping", "optional-mapping"],
)
def test_dynamic_rejects_a_survey_spec_of_the_wrong_type_or_optional(survey_spec):
    manifest = _dynamic_manifest()
    manifest["input_ports"][0]["request_data"]["survey_spec"] = survey_spec
    assert "VAL-REVIEW-DYNAMIC" in _ids(manifest)


@pytest.mark.parametrize("survey_spec", ["array - the questions", {"type": "array"}])
def test_static_mode_rejects_a_review_port_survey_spec(survey_spec):
    manifest = _manifest()
    manifest["input_ports"][0]["request_data"]["survey_spec"] = survey_spec
    assert "VAL-REVIEW-DYNAMIC" in _ids(manifest)


def test_the_survey_mode_defaults_to_static_and_is_not_inferred_from_the_port():
    manifest = _dynamic_manifest()
    del manifest["survey_mode"]
    titles = [t for cid, t in _titled(manifest) if cid == "VAL-REVIEW-DYNAMIC"]
    assert "Static survey with an IN-port survey_spec" in titles


def _titled(manifest) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    add_review_checks(
        manifest, lambda cid, sev, cat, title, msg, suggestion=None: found.append((cid, title))
    )
    return found


def test_dynamic_fails_without_a_dynamic_response_contract():
    manifest = _dynamic_manifest()
    del manifest["input_ports"][0]["response_data_contract"]
    assert "VAL-REVIEW-DYNAMIC" in _ids(manifest)


def test_static_fails_with_a_dynamic_response_contract():
    manifest = _manifest()
    manifest["input_ports"][0]["response_data_contract"] = "dynamic"
    assert "VAL-REVIEW-DYNAMIC" in _ids(manifest)


def test_survey_mode_must_be_known():
    assert "VAL-REVIEW-DYNAMIC" in _ids(_manifest(survey_mode="sometimes"))


def test_dynamic_mode_skips_response_and_survey_empty():
    """Ruling 10: VAL-REVIEW-RESPONSE and the >=1-question rule do not apply in
    dynamic mode."""
    ids = _ids(_dynamic_manifest())
    assert "VAL-REVIEW-RESPONSE" not in ids and "VAL-REVIEW-SURVEY-EMPTY" not in ids


def test_survey_legacy_is_a_warning_and_still_judged():
    manifest = _manifest(config={"survey_spec": copy.deepcopy(QUESTIONS)})
    del manifest["survey_spec"]
    assert ("VAL-REVIEW-SURVEY-LEGACY", "warning") in _checks(manifest)
    assert "VAL-REVIEW-SURVEY-EMPTY" not in _ids(manifest)


def test_reviewer_inputs_are_optional():
    """Owner, 10-25: the artifact and the metadata are optional."""
    manifest = _manifest()
    manifest["input_ports"][0]["request_data"] = {"content": {"type": "string", "required": False}}
    assert "VAL-REVIEW-INPUT" not in _ids(manifest)


@pytest.mark.parametrize(
    ("key", "declared"),
    [
        ("review_artifacts", {"type": "string"}),
        ("context", {"type": "array"}),
        ("context", "string (optional) - shown beside the items"),
    ],
)
def test_reviewer_inputs_are_typed(key, declared):
    manifest = _manifest()
    manifest["input_ports"][0]["request_data"] = {key: declared}
    assert "VAL-REVIEW-INPUT" in _ids(manifest)


def test_reviewer_inputs_accept_the_shorthand():
    manifest = _manifest()
    manifest["input_ports"][0]["request_data"] = {
        "review_artifacts": "array (optional) - items",
        "context": "object (optional) - beside the items",
    }
    assert "VAL-REVIEW-INPUT" not in _ids(manifest)


def test_survey_mode_is_declared_in_the_manifest():
    manifest = _manifest()
    manifest.pop("survey_mode", None)
    assert "VAL-REVIEW-MODE" in _ids(manifest)


def test_a_manifest_without_review_mode_is_an_error():
    manifest = _manifest()
    manifest.pop("review_mode", None)
    found = []
    add_review_checks(manifest, lambda cid, sev, *a, **k: found.append((cid, sev, a)))
    missing = [f for f in found if f[0] == "VAL-REVIEW-MODE-MISSING"]
    assert [sev for _, sev, _ in missing] == ["error"]
    message = missing[0][2][2]
    assert all(mode in message for mode in ("continue", "pause", "stop"))
    assert is_review_refusal("VAL-REVIEW-MODE-MISSING", "error")


def test_a_node_override_does_not_replace_the_manifest_review_mode():
    manifest = _manifest()
    manifest.pop("review_mode", None)
    manifest["config"] = {"review_mode": "continue"}
    assert "VAL-REVIEW-MODE-MISSING" in _ids(manifest)


@pytest.mark.parametrize("mode", ["continue", "pause", "stop"])
def test_each_declared_review_mode_passes(mode):
    manifest = _manifest()
    manifest["review_mode"] = mode
    ids = _ids(manifest)
    assert "VAL-REVIEW-MODE-MISSING" not in ids
    assert "VAL-REVIEW-MODE" not in ids


def test_an_invalid_review_mode_is_an_error():
    manifest = _manifest()
    manifest["review_mode"] = "later"
    ids = _ids(manifest)
    assert "VAL-REVIEW-MODE" in ids
    assert "VAL-REVIEW-MODE-MISSING" not in ids


@pytest.mark.parametrize(
    "overrides",
    [
        {"review_mode": "later"},
        {"review_mode": "stop", "pause_timeout_minutes": 10},
        {"review_mode": "pause", "pause_timeout_minutes": 0},
        {"review_mode": "pause", "pause_timeout_minutes": 61},
    ],
    ids=["unknown", "timeout-without-pause", "zero", "over-60"],
)
def test_mode_fails(overrides):
    assert "VAL-REVIEW-MODE" in _ids(_manifest(**overrides))


@pytest.mark.parametrize("mode", ["continue", "pause", "stop"])
def test_mode_passes(mode):
    assert "VAL-REVIEW-MODE" not in _ids(_manifest(review_mode=mode))


@pytest.mark.parametrize(
    "assignment",
    [
        {"assignment_type": "ROLE"},
        {"assignment_type": "USER", "assignee_group_id": "g"},
        {"assignment_type": "GROUP", "assignee_user_sub": "u"},
        {"assignment_type": "USER", "timeout_minutes": -1},
    ],
    ids=["unknown-type", "user-with-group", "group-with-user", "negative-timeout"],
)
def test_assignment_fails(assignment):
    assert "VAL-REVIEW-ASSIGNMENT" in _ids(_manifest(review_assignment=assignment))


def test_assignment_passes():
    good = {"assignment_type": "GROUP", "assignee_group_id": "editors", "timeout_minutes": 30}
    assert "VAL-REVIEW-ASSIGNMENT" not in _ids(_manifest(review_assignment=good))
