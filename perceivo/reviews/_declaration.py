"""The REVIEW declaration and its bounds.

Mirrors the platform's REVIEW declaration rules so the local
validator and runner apply the same rules, with the same messages, as the
platform does. A change on one side is a change on both.

A REVIEW component has no script, so its manifest declaration IS its behaviour:

* ``survey_spec`` / ``survey_mode`` (AC11) -- the questions the reviewer answers;
* ``review_mode`` / ``pause_timeout_minutes`` (AC12) -- continue | pause | stop;
* ``review_assignment`` (AC12b) -- who is asked, and the review's own expiry.

The same bounds apply on every layer of the override chain (run submission >
node config > manifest > default), so they live here, free of service and ORM
imports, and the component validator, the orchestration graph validator, the
manifest parser and the workload/trigger write paths all call them.

Every function returns plain English problem strings; the caller decides the
finding id, the graph code or the HTTP status.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Any, TypeGuard

# ── Vocabulary ───────────────────────────────────────────────────────────────

SURVEY_MODES: tuple[str, ...] = ("static", "dynamic")
DEFAULT_SURVEY_MODE = "static"

REVIEW_MODES: tuple[str, ...] = ("continue", "pause", "stop")
#: A REVIEW manifest must declare review_mode; there is no default.
MISSING_REVIEW_MODE_MESSAGE = (
    "A REVIEW manifest must declare review_mode (" + " | ".join(REVIEW_MODES) + ")."
)
PAUSE_TIMEOUT_MIN = 1
PAUSE_TIMEOUT_MAX = 60
DEFAULT_PAUSE_TIMEOUT_MINUTES = 15

#: Manifest / node-config assignment types (AC12b). The run-submission layer
#: also accepts the pre-existing ``POOL`` (see ``RUN_ASSIGNMENT_TYPES``).
ASSIGNMENT_TYPES: tuple[str, ...] = ("USER", "GROUP")
RUN_ASSIGNMENT_TYPES: tuple[str, ...] = ("USER", "GROUP", "POOL")
ASSIGNMENT_KEYS: tuple[str, ...] = (
    "assignment_type",
    "assignee_user_sub",
    "assignee_group_id",
    "timeout_minutes",
)

#: The question schema (AC11): unchanged from today's ``config.survey_spec``.
ALLOWED_QUESTION_KEYS: frozenset[str] = frozenset(
    {"id", "name", "type", "label", "description", "required", "config", "options", "validation"}
)

#: SurveyQuestionType members (the platform's ``app/enums/review_enums.py``).
#: ``tests`` pin this tuple, the enum below and ``TYPE_RULES`` equal.
SURVEY_QUESTION_TYPES: tuple[str, ...] = (
    "TEXT_SHORT",
    "TEXT_LONG",
    "RATING_STARS",
    "RATING_NUMERIC",
    "RATING_SLIDER",
    "BOOLEAN",
    "SINGLE_CHOICE",
    "MULTI_CHOICE",
    "TAGS",
    "ARTIFACT_PREFERENCE_SINGLE",
    "ARTIFACT_RANKING",
    "ARTIFACT_PAIRWISE_PREFERENCE",
    "ARTIFACT_COMPARATIVE_RATING",
    "MATRIX_LIKERT",
)


class SurveyQuestionType(str, Enum):
    """The platform's ``SurveyQuestionType`` members, by name and value."""

    TEXT_SHORT = "TEXT_SHORT"
    TEXT_LONG = "TEXT_LONG"
    RATING_STARS = "RATING_STARS"
    RATING_NUMERIC = "RATING_NUMERIC"
    RATING_SLIDER = "RATING_SLIDER"
    BOOLEAN = "BOOLEAN"
    SINGLE_CHOICE = "SINGLE_CHOICE"
    MULTI_CHOICE = "MULTI_CHOICE"
    TAGS = "TAGS"
    ARTIFACT_PREFERENCE_SINGLE = "ARTIFACT_PREFERENCE_SINGLE"
    ARTIFACT_RANKING = "ARTIFACT_RANKING"
    ARTIFACT_PAIRWISE_PREFERENCE = "ARTIFACT_PAIRWISE_PREFERENCE"
    ARTIFACT_COMPARATIVE_RATING = "ARTIFACT_COMPARATIVE_RATING"
    MATRIX_LIKERT = "MATRIX_LIKERT"


CHOICE_TYPES: frozenset[str] = frozenset({"SINGLE_CHOICE", "MULTI_CHOICE", "TAGS"})
RATING_TYPES: frozenset[str] = frozenset({"RATING_STARS", "RATING_NUMERIC", "RATING_SLIDER"})

#: Answer type -> the manifest property types a ``response_data`` key may
#: declare for it. ``number`` is not a permitted property type on this platform
#: (MAN-PROPTYPE), so AC11's "RATING_* -> number" is
#: ``integer`` or ``float``. The ARTIFACT_* / MATRIX rows follow the answer
#: shapes ``perceivo.reviews._answers.TYPE_RULES`` accepts.
RESPONSE_TYPES_BY_QUESTION: dict[str, frozenset[str]] = {
    "BOOLEAN": frozenset({"boolean"}),
    "TEXT_SHORT": frozenset({"string"}),
    "TEXT_LONG": frozenset({"string"}),
    "RATING_STARS": frozenset({"integer"}),
    "RATING_NUMERIC": frozenset({"integer"}),
    "RATING_SLIDER": frozenset({"integer"}),
    "SINGLE_CHOICE": frozenset({"string"}),
    "MULTI_CHOICE": frozenset({"array"}),
    "TAGS": frozenset({"array"}),
    "ARTIFACT_PREFERENCE_SINGLE": frozenset({"string"}),
    "ARTIFACT_PAIRWISE_PREFERENCE": frozenset({"string"}),
    "ARTIFACT_RANKING": frozenset({"array"}),
    "ARTIFACT_COMPARATIVE_RATING": frozenset({"object"}),
    "MATRIX_LIKERT": frozenset({"object"}),
}

#: Rating types whose answer is a ``float`` when the question's ``config.step``
#: is fractional; a star rating is always an integer.
FRACTIONAL_STEP_RATING_TYPES: frozenset[str] = frozenset({"RATING_NUMERIC", "RATING_SLIDER"})


def response_types_for(question: Any) -> frozenset[str] | None:
    """The property types a ``response_data`` key may declare for *question*.

    Ruling 10: BOOLEAN boolean, TEXT_* / SINGLE_CHOICE string, MULTI_CHOICE array,
    RATING_STARS integer, RATING_NUMERIC / RATING_SLIDER integer, or float when the
    step is fractional. Never ``number``. ``None`` for an unknown question type.
    """
    if not isinstance(question, Mapping):
        return None
    qtype = question.get("type")
    allowed = RESPONSE_TYPES_BY_QUESTION.get(qtype) if isinstance(qtype, str) else None
    if allowed is None or qtype not in FRACTIONAL_STEP_RATING_TYPES:
        return allowed
    config = question.get("config")
    step = config.get("step") if isinstance(config, Mapping) else None
    if isinstance(step, (int, float)) and not isinstance(step, bool) and step != int(step):
        return frozenset({"float"})
    return allowed


#: AC12: a ``continue`` REVIEW writes exactly these keys downstream.
CONTINUE_RESPONSE_KEYS: frozenset[str] = frozenset(
    {"review_request_id", "review_status", "review_mode"}
)

#: Top-level manifest keys that make up the REVIEW declaration.
REVIEW_MANIFEST_KEYS: tuple[str, ...] = (
    "survey_spec",
    "survey_mode",
    "review_mode",
    "pause_timeout_minutes",
    "review_assignment",
)


def is_int(value: Any) -> bool:
    """A real integer (``True`` is not a number of minutes)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> TypeGuard[int | float]:
    return is_int(value) or isinstance(value, float)


# ── survey_spec ──────────────────────────────────────────────────────────────


def unknown_question_key_problems(survey_spec: Any) -> list[str]:
    """One problem per question key outside the AC11 question schema."""
    problems: list[str] = []
    if not isinstance(survey_spec, list):
        return problems
    for index, question in enumerate(survey_spec):
        if not isinstance(question, Mapping):
            continue
        for key in sorted(set(question) - ALLOWED_QUESTION_KEYS, key=str):
            problems.append(
                f"survey_spec[{index}] has unknown key '{key}'; allowed keys are "
                f"{', '.join(sorted(ALLOWED_QUESTION_KEYS))}"
            )
    return problems


def _question_label(index: int, question: Mapping[str, Any]) -> str:
    ident = question.get("name") or question.get("id")
    return f"survey_spec[{index}] ('{ident}')" if ident else f"survey_spec[{index}]"


def _type_problems(where: str, question: Mapping[str, Any]) -> list[str]:
    q_type = question.get("type")
    if q_type not in SURVEY_QUESTION_TYPES:
        return [
            f"{where} type {q_type!r} is not a SurveyQuestionType; use one of "
            f"{', '.join(SURVEY_QUESTION_TYPES)}"
        ]
    problems: list[str] = []
    config = question.get("config")
    config = config if isinstance(config, Mapping) else {}
    if q_type in CHOICE_TYPES:
        options = question.get("options")
        if not isinstance(options, list) or not options:
            problems.append(f"{where} is {q_type} and must carry a non-empty 'options' list")
    if q_type in RATING_TYPES:
        low, high = config.get("min"), config.get("max")
        if not (_is_number(low) and _is_number(high) and low < high):
            problems.append(
                f"{where} is {q_type} and must carry numeric config.min < config.max "
                f"(got min={low!r}, max={high!r})"
            )
    if q_type == "MATRIX_LIKERT" and not config.get("matrix"):
        problems.append(f"{where} is MATRIX_LIKERT and must carry config.matrix")
    return problems


def question_problems(survey_spec: Any) -> list[str]:
    """VAL-REVIEW-QUESTION: identity, type, options, rating range, matrix, keys."""
    if survey_spec is None:
        return []
    if not isinstance(survey_spec, list):
        return [f"survey_spec must be a list of questions, got {type(survey_spec).__name__}"]
    problems = unknown_question_key_problems(survey_spec)
    seen: dict[str, set[str]] = {"id": set(), "name": set()}
    for index, question in enumerate(survey_spec):
        if not isinstance(question, Mapping):
            problems.append(f"survey_spec[{index}] must be an object")
            continue
        where = _question_label(index, question)
        for field in ("id", "name"):
            value = question.get(field)
            if not isinstance(value, str) or not value.strip():
                problems.append(f"{where} must carry a non-empty string '{field}'")
            elif value in seen[field]:
                problems.append(
                    f"{where} repeats {field} '{value}'; question {field}s must be unique"
                )
            else:
                seen[field].add(value)
        problems.extend(_type_problems(where, question))
    return problems


# ── review_mode / pause_timeout_minutes ──────────────────────────────────────


def mode_problems(
    review_mode: Any,
    pause_timeout_minutes: Any,
    *,
    inherited_mode: str | None = None,
) -> list[str]:
    """VAL-REVIEW-MODE bounds for one layer of the chain.

    ``review_mode`` / ``pause_timeout_minutes`` are this layer's values (``None``
    = not set here). ``inherited_mode`` is the mode the layer below resolves to
    when it is known; an override layer that sets only a pause timeout is valid
    when the mode it inherits is ``pause``. When neither this layer nor the
    caller knows the mode, the "pause only" rule is not decidable and is not
    applied (the run-submission layer cannot see the graph).
    """
    problems: list[str] = []
    if review_mode is not None and review_mode not in REVIEW_MODES:
        problems.append(f"review_mode {review_mode!r} is not one of {', '.join(REVIEW_MODES)}")
    if pause_timeout_minutes is None:
        return problems
    if not is_int(pause_timeout_minutes) or not (
        PAUSE_TIMEOUT_MIN <= pause_timeout_minutes <= PAUSE_TIMEOUT_MAX
    ):
        problems.append(
            f"pause_timeout_minutes must be an integer {PAUSE_TIMEOUT_MIN}..{PAUSE_TIMEOUT_MAX}, "
            f"got {pause_timeout_minutes!r}"
        )
    effective = review_mode if review_mode is not None else inherited_mode
    if effective is not None and effective != "pause":
        problems.append(
            f"pause_timeout_minutes is set but review_mode is '{effective}'; it is allowed only "
            "with review_mode: pause"
        )
    return problems


# ── review_assignment ────────────────────────────────────────────────────────


def assignment_problems(
    assignment: Any,
    *,
    allowed_types: tuple[str, ...] = ASSIGNMENT_TYPES,
    inherited_type: str | None = None,
    reject_unknown_keys: bool = True,
    label: str = "review_assignment",
) -> list[str]:
    """VAL-REVIEW-ASSIGNMENT bounds for one layer (all fields optional).

    ``assignee_user_sub`` is allowed only with ``assignment_type: USER`` and
    ``assignee_group_id`` only with ``GROUP`` -- the type set on this layer, or
    ``inherited_type`` when this layer does not set one. ``timeout_minutes`` is
    a positive integer when set.
    """
    if assignment is None:
        return []
    if not isinstance(assignment, Mapping):
        return [f"{label} must be an object, got {type(assignment).__name__}"]
    problems: list[str] = []
    if reject_unknown_keys:
        for key in sorted(set(assignment) - set(ASSIGNMENT_KEYS), key=str):
            problems.append(
                f"{label} has unknown key '{key}'; allowed keys are {', '.join(ASSIGNMENT_KEYS)}"
            )
    a_type = assignment.get("assignment_type")
    if a_type is not None and a_type not in allowed_types:
        problems.append(
            f"{label}.assignment_type {a_type!r} is not one of {', '.join(allowed_types)}"
        )
    effective = a_type if a_type is not None else inherited_type
    if assignment.get("assignee_user_sub") not in (None, "") and effective != "USER":
        problems.append(f"{label}.assignee_user_sub is allowed only with assignment_type: USER")
    if assignment.get("assignee_group_id") not in (None, "") and effective != "GROUP":
        problems.append(f"{label}.assignee_group_id is allowed only with assignment_type: GROUP")
    timeout = assignment.get("timeout_minutes")
    if timeout is not None and (not is_int(timeout) or timeout < 1):
        problems.append(f"{label}.timeout_minutes must be a positive integer, got {timeout!r}")
    return problems


def assignment_to_engine_config(assignment: Mapping[str, Any]) -> dict[str, Any]:
    """Map a manifest ``review_assignment`` to the engine's ``config.assignment``.

    The platform's run engine reads ``type``, ``default_assignee``,
    ``group_id`` and ``timeout_minutes`` (``AssignmentConfig``). Unset fields
    are omitted so a lower layer (or the run-submitter default) still applies.
    """
    mapping = {
        "assignment_type": "type",
        "assignee_user_sub": "default_assignee",
        "assignee_group_id": "group_id",
        "timeout_minutes": "timeout_minutes",
    }
    return {
        engine_key: assignment[manifest_key]
        for manifest_key, engine_key in mapping.items()
        if assignment.get(manifest_key) not in (None, "")
    }


def engine_config_to_assignment(config_assignment: Any) -> dict[str, Any]:
    """Inverse of :func:`assignment_to_engine_config` (node-config overrides).

    A node override may be written in either spelling: the manifest keys
    (``review_assignment``) or the engine keys (``assignment``).
    """
    if not isinstance(config_assignment, Mapping):
        return {}
    inverse = {
        "type": "assignment_type",
        "default_assignee": "assignee_user_sub",
        "group_id": "assignee_group_id",
        "timeout_minutes": "timeout_minutes",
    }
    return {inverse[key]: value for key, value in config_assignment.items() if key in inverse}


# ── Effective declaration ────────────────────────────────────────────────────


def effective_review_mode(review_mode: Any, required: Any = None) -> str | None:
    """The mode one layer resolves to, applying AC12's legacy rule.

    Legacy: a workload assignment with ``required: false`` and no
    ``review_mode`` means ``continue``. Otherwise a layer that sets no valid
    mode resolves to ``None``: there is no default mode.
    """
    if review_mode in REVIEW_MODES:
        mode: str = review_mode
        return mode
    if required is False:
        return "continue"
    return None


def normalize_property_type(declared: Any) -> set[str]:
    """A ``response_data`` field's declared type(s), with a ``null`` marker dropped."""
    if isinstance(declared, str):
        return {declared}
    if isinstance(declared, list):
        return {t for t in declared if isinstance(t, str) and t != "null"}
    return set()


# ── Parsing and the override chain ───────────────────────────────────────────


def is_review_manifest(manifest: Any) -> bool:
    """A manifest that declares REVIEW, or carries any REVIEW declaration key."""
    if not isinstance(manifest, Mapping):
        return False
    for type_key in ("extension_type", "component_type", "category"):
        value = manifest.get(type_key)
        if isinstance(value, str) and value.strip().upper() == "REVIEW":
            return True
    return any(key in manifest for key in REVIEW_MANIFEST_KEYS)


def parse_review_declaration(manifest: Any) -> tuple[dict[str, Any], list[str]]:
    """The REVIEW declaration of *manifest*, and the problems that reject it.

    Same rules as the platform's manifest parser: values are kept as written
    (so the validator reports an out-of-bounds value instead of a default
    hiding it); ``survey_mode`` defaults to ``static``, ``review_mode`` has no
    default (``None`` when undeclared), ``pause_timeout_minutes`` to 15 under ``pause``; a question key
    outside the AC11 schema is a problem (rejected, not dropped).
    """
    manifest = manifest if isinstance(manifest, Mapping) else {}
    problems: list[str] = []
    survey_spec = manifest.get("survey_spec")
    if survey_spec is not None and not isinstance(survey_spec, list):
        problems.append(
            f"survey_spec must be a list of questions, got {type(survey_spec).__name__}"
        )
        survey_spec = None
    else:
        problems.extend(unknown_question_key_problems(survey_spec))
    survey_mode = manifest.get("survey_mode")
    review_mode = manifest.get("review_mode")
    pause_timeout = manifest.get("pause_timeout_minutes")
    if pause_timeout is None and review_mode == "pause":
        pause_timeout = DEFAULT_PAUSE_TIMEOUT_MINUTES
    assignment = manifest.get("review_assignment")
    declaration = {
        "survey_spec": survey_spec,
        "survey_mode": DEFAULT_SURVEY_MODE if survey_mode is None else survey_mode,
        "review_mode": review_mode,
        "pause_timeout_minutes": pause_timeout,
        "review_assignment": dict(assignment) if isinstance(assignment, Mapping) else assignment,
    }
    return declaration, problems


def layer_assignment(layer: Mapping[str, Any]) -> dict[str, Any]:
    """One layer's reviewer assignment, in manifest spelling.

    A layer may name it ``review_assignment`` (manifest keys) or ``assignment``
    (the engine keys); the manifest spelling wins field by field.
    """
    merged = engine_config_to_assignment(layer.get("assignment"))
    own = layer.get("review_assignment")
    if isinstance(own, Mapping):
        merged.update({k: v for k, v in own.items() if v is not None})
    return {k: v for k, v in merged.items() if v not in (None, "")}


def resolve_review_settings(
    *layers: Mapping[str, Any] | None, local_user: str = "the local user"
) -> dict[str, Any]:
    """Resolve mode, pause timeout and reviewer over *layers*, most specific first.

    Each layer is a mapping that may carry ``review_mode``,
    ``pause_timeout_minutes`` and ``review_assignment`` / ``assignment`` (run
    options, node config, manifest). The chain is field by field. No layer
    setting a mode leaves ``review_mode`` ``None`` (there is no default mode); the
    timeout defaults to 15 minutes and the reviewer to the run submitter
    (``local_user``) as USER.
    """
    present = [layer for layer in layers if isinstance(layer, Mapping)]
    mode: Any = None
    timeout: Any = None
    for layer in present:
        if mode is None and layer.get("review_mode") is not None:
            mode = layer.get("review_mode")
        if timeout is None and layer.get("pause_timeout_minutes") is not None:
            timeout = layer.get("pause_timeout_minutes")
    timeout = timeout if timeout is not None else DEFAULT_PAUSE_TIMEOUT_MINUTES

    assignment: dict[str, Any] = {}
    for layer in reversed(present):
        assignment.update(layer_assignment(layer))
    a_type = assignment.get("assignment_type")
    if a_type is None:
        a_type = "GROUP" if assignment.get("assignee_group_id") else "USER"
    if a_type == "GROUP":
        reviewer = {
            "assignment_type": "GROUP",
            "assignee_group_id": assignment.get("assignee_group_id"),
        }
        source = "configured"
    else:
        sub = assignment.get("assignee_user_sub")
        reviewer = {"assignment_type": "USER", "assignee_user_sub": sub or local_user}
        source = "configured" if sub else "default (run submitter)"
    if assignment.get("timeout_minutes") is not None:
        reviewer["timeout_minutes"] = assignment["timeout_minutes"]
    reviewer["source"] = source
    return {"review_mode": mode, "pause_timeout_minutes": timeout, "reviewer": reviewer}
