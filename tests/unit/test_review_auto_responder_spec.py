"""The REVIEW auto responder answers from the survey it is given.

Every question, required or not, gets a value of its declared type that the
answer validator accepts, and the same survey always gets the same answers. A
survey_spec sent at run time wins over the declared one and is sanitized as the
platform engine sanitizes it.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from perceivo.reviews._answers import TYPE_RULES, answer_key, validate_answers
from perceivo.runner._review import _survey_for, runtime_survey
from perceivo.runner._review_responders import auto_answer, auto_answers

_OPTIONS = [{"value": "approve", "label": "Approve"}, {"value": "reject", "label": "Reject"}]

#: One required question of every validated type, with the settings that bound it.
_EVERY_TYPE: list[dict[str, Any]] = [
    {"name": "short", "type": "TEXT_SHORT", "label": "s", "config": {"max_length": 12}},
    {"name": "long", "type": "TEXT_LONG", "label": "l", "config": {"min_length": 60}},
    {"name": "stars", "type": "RATING_STARS", "label": "r", "config": {"max": 7}},
    {"name": "numeric", "type": "RATING_NUMERIC", "label": "n", "config": {"min": 1, "max": 4}},
    {
        "name": "slider",
        "type": "RATING_SLIDER",
        "label": "sl",
        "config": {"min": 3, "max": 20, "step": 4},
    },
    {"name": "ok", "type": "BOOLEAN", "label": "b"},
    {"name": "pick", "type": "SINGLE_CHOICE", "label": "p", "options": _OPTIONS},
    {"name": "picks", "type": "MULTI_CHOICE", "label": "m", "options": _OPTIONS},
    {"name": "tags", "type": "TAGS", "label": "t"},
    {"name": "best", "type": "ARTIFACT_PREFERENCE_SINGLE", "label": "a"},
    {"name": "rank", "type": "ARTIFACT_RANKING", "label": "a"},
    {"name": "pair", "type": "ARTIFACT_PAIRWISE_PREFERENCE", "label": "a"},
    {"name": "compare", "type": "ARTIFACT_COMPARATIVE_RATING", "label": "a", "config": {"max": 3}},
    {
        "name": "matrix",
        "type": "MATRIX_LIKERT",
        "label": "x",
        "config": {
            "matrix": {
                "rows": [{"id": "clarity"}, {"id": "accuracy"}],
                "columns": [{"value": 2}, {"value": 4}],
            }
        },
    },
]

#: The shape of the position agent's intake survey (lexograph position generator).
_INTAKE = [
    {
        "id": "q_summary_ab12cd",
        "name": "intake_summary_ack",
        "type": "BOOLEAN",
        "label": "Acknowledge you have reviewed the draft analysis?",
        "config": {},
        "required": True,
    },
    {
        "id": "q1",
        "name": "mi_q1",
        "type": "TEXT_LONG",
        "label": "[CRITICAL] What was the placed-in-service date?",
        "config": {"max_length": 5000},
        "required": True,
    },
    {
        "id": "q_gate_e1",
        "name": "gate_e1",
        "type": "BOOLEAN",
        "label": "Gate 'e1' is currently unknown.",
        "config": {},
        "required": False,
    },
    {
        "id": "q_gate_e1_note",
        "name": "gate_e1_note",
        "type": "TEXT_LONG",
        "label": "Reason for gate 'e1' (optional)",
        "config": {"max_length": 2000},
        "required": False,
    },
]


def test_every_validated_type_is_covered() -> None:
    assert {q["type"] for q in _EVERY_TYPE} == set(TYPE_RULES)


def test_every_answer_has_the_declared_type_and_passes_the_validator() -> None:
    survey = [{**q, "required": True} for q in _EVERY_TYPE]
    answers = auto_answers(survey)
    assert validate_answers(survey, answers) == []
    assert set(answers) == {q["name"] for q in survey}
    assert all(answers[q["name"]] not in ("", [], {}, None) for q in survey)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ({"name": "k", "type": "RATING_SLIDER", "config": {"min": 3, "max": 20, "step": 4}}, 19),
        ({"name": "k", "type": "RATING_NUMERIC", "config": {"min": 1, "max": 4}}, 4),
        ({"name": "k", "type": "RATING_STARS"}, 5),
        ({"name": "k", "type": "TEXT_SHORT", "config": {"max_length": 6}}, "auto a"),
        ({"name": "k", "type": "TAGS", "options": [{"value": "x"}]}, ["x"]),
        ({"name": "k", "type": "NUMBER", "max_length": 5000}, 1),
        ({"name": "k", "type": "NUMBER", "config": {"min": 2, "max": 9.5}}, 9.5),
        ({"name": "k", "type": "integer", "config": {"min": 2}}, 2),
        ({"name": "k", "type": "boolean"}, True),
        ({"name": "k", "type": "array"}, ["auto answer: k"]),
        ({"name": "k", "type": "object"}, {"answer": "auto answer: k"}),
        ({"name": "k", "type": "string"}, "auto answer: k"),
    ],
)
def test_answer_follows_the_spec(question: dict, expected: object) -> None:
    assert auto_answer(question) == expected


def test_text_respects_a_top_level_max_length() -> None:
    # The position agent's final-review survey puts max_length beside the type.
    question = {"id": "notes_with_a_long_key", "type": "TEXT_LONG", "max_length": 10}
    assert len(auto_answer(question)) == 10


def test_position_intake_answers_match_its_spec() -> None:
    answers = auto_answers(_INTAKE)
    assert validate_answers(_INTAKE, answers) == []
    assert answers["intake_summary_ack"] is True
    assert answers["mi_q1"] == "auto answer: mi_q1"
    assert answers["gate_e1"] is True
    assert isinstance(answers["gate_e1_note"], str) and answers["gate_e1_note"]


def test_answers_are_deterministic() -> None:
    survey = copy.deepcopy(_EVERY_TYPE + _INTAKE)
    assert auto_answers(survey) == auto_answers(copy.deepcopy(survey))


def test_runtime_survey_is_sanitized_as_the_engine_does() -> None:
    sent = [
        {"name": "ok", "type": "BOOLEAN", "label": "Approve?"},
        {"id": "final_summary", "type": "BOOLEAN", "label": "no name", "required": True},
        {"name": "score", "type": "NUMBER", "label": "unknown type"},
        {"name": "nolabel", "type": "TEXT_SHORT"},
        {"name": "bad", "type": ["TEXT_SHORT"], "label": "unhashable type"},
        "not a question",
        {"id": "keep", "name": "kept", "type": "TEXT_LONG", "label": "Notes"},
    ]
    original = copy.deepcopy(sent)
    survey = runtime_survey(sent)
    assert [q["name"] for q in survey] == ["ok", "kept"]
    assert survey[0]["id"] == "dyn_0_ok"
    assert survey[1]["id"] == "keep"
    assert sent == original


@pytest.mark.parametrize("mode", ["dynamic", "static", None])
def test_a_sent_survey_wins_over_the_node_override(mode: str | None) -> None:
    node_config = {"survey_spec": [{"id": "placeholder", "type": "TEXT_SHORT", "label": "x"}]}
    manifest = {"survey_mode": mode} if mode else {}
    sent = {"survey_spec": _INTAKE}
    survey = _survey_for(node_config, manifest, sent)
    assert [answer_key(q) for q in survey] == [q["name"] for q in _INTAKE]


@pytest.mark.parametrize("sent", [{}, {"survey_spec": []}, {"survey_spec": {"a": "string"}}])
def test_without_a_sent_list_the_declared_survey_is_used(sent: dict) -> None:
    node_config = {"survey_spec": [{"id": "placeholder", "type": "TEXT_SHORT", "label": "x"}]}
    survey = _survey_for(node_config, {"survey_mode": "dynamic"}, sent)
    assert [q["id"] for q in survey] == ["placeholder"]
