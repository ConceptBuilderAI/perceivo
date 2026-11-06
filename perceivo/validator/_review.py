"""The REVIEW contract checks (``VAL-REVIEW-*``).

A REVIEW component has no script, so its manifest declaration is its whole
behaviour and these checks are the complete contract check for the type. A
port of the platform's ``component_validation/review_checks.py``: same ids,
severities and messages. They run in ``perceivo validate`` (component and
orchestration) and gate ``perceivo publish``.

| id | rule | severity |
|---|---|---|
| VAL-REVIEW-SURVEY-EMPTY | ``survey_mode: static`` with zero questions | error |
| VAL-REVIEW-QUESTION | unique ``id``/``name``, SurveyQuestionType, options, rating range, matrix, known keys | error |
| VAL-REVIEW-RESPONSE | static mode: the IN port's ``response_data`` keys match the questions (every review mode; skipped in dynamic mode) | error |
| VAL-REVIEW-DYNAMIC | dynamic mode declares the review-port ``survey_spec`` and a dynamic output contract; static forbids both | error |
| VAL-REVIEW-SURVEY-LEGACY | declaration found only in ``config.survey_spec`` | warning |
| VAL-REVIEW-INPUT | ``review_artifacts`` (array) and ``context`` (object) are optional; declared, they carry that type | error |
| VAL-REVIEW-MODE | ``survey_mode`` declared in the manifest; ``review_mode`` / ``pause_timeout_minutes`` bounds | error |
| VAL-REVIEW-MODE-MISSING | ``review_mode`` not declared in the manifest (there is no default, and a node override does not replace it) | error |
| VAL-REVIEW-ASSIGNMENT | ``review_assignment`` bounds | error |

A REVIEW has exactly one IN port and no OUT port: the IN port is
bidirectional, so its ``request_data`` carries what the reviewer sees (and, in
dynamic mode, ``survey_spec``) and its ``response_data`` carries the answers.
Both are read from that single IN port only. No other port is ever read: a
manifest with an OUT port or a second IN port fails the port-shape check, and
no lookup here lets it partly work.

The bounds themselves live in :mod:`perceivo.reviews._declaration` so the
orchestration graph validator and the local runner apply the same ones.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable, Optional, cast

from ..reviews._declaration import (
    CONTINUE_RESPONSE_KEYS,
    DEFAULT_SURVEY_MODE,
    MISSING_REVIEW_MODE_MESSAGE,
    REVIEW_MODES,
    SURVEY_MODES,
    assignment_problems,
    mode_problems,
    normalize_property_type,
    question_problems,
    response_types_for,
)


def port_declares_dynamic(port: Mapping[str, Any]) -> bool:
    """Whether *port* declares ``response_data_contract: dynamic``.

    Kept here since the SDK's own ``_declaration_truth`` was replaced by the
    vendored platform validator (e7130343).
    """
    return str(port.get("response_data_contract") or "").strip().lower() == "dynamic"


_CATEGORY = "contract"


#: Every VAL-REVIEW-* check id starts with this.
REVIEW_CHECK_PREFIX = "VAL-REVIEW-"


def is_review_refusal(check_id: str, severity: str) -> bool:
    """Whether a (possibly ``component/``-prefixed) check is a REVIEW error ``publish`` refuses."""
    bare = check_id.rsplit("/", 1)[-1]
    return severity == "error" and (
        bare.startswith(REVIEW_CHECK_PREFIX) or bare.startswith("ORCH-REVIEW-MODE-INVALID")
    )


class ReportBuilder:
    """Adapts the validator's ``add`` callback to the platform's builder calls."""

    def __init__(self, add: Callable[..., None]) -> None:
        self._add = add

    def add(
        self,
        check_id: str,
        *,
        category: str,
        severity: str,
        title: str,
        message: str,
        suggestion: Optional[str] = None,
    ) -> None:
        self._add(check_id, severity, category, title, message, suggestion=suggestion)


def _ports(manifest: Mapping[str, Any], section: str) -> list[dict[str, Any]]:
    ports = manifest.get(section)
    if isinstance(ports, Mapping):
        ports = [ports]
    if not isinstance(ports, list):
        return []
    return [p for p in ports if isinstance(p, dict)]


def _fields(port: Mapping[str, Any], key: str) -> dict[str, Any]:
    fields = port.get(key)
    return dict(fields) if isinstance(fields, Mapping) else {}


def _port_name(port: Mapping[str, Any]) -> str:
    return str(port.get("port_name") or port.get("key") or "<unnamed>")


def _error(
    rb: ReportBuilder, check_id: str, title: str, message: str, suggestion: str | None = None
) -> None:
    rb.add(
        check_id,
        category=_CATEGORY,
        severity="error",
        title=title,
        message=message,
        suggestion=suggestion,
    )


def _answer_name(question: Mapping[str, Any]) -> str | None:
    name = question.get("name") or question.get("id")
    return name if isinstance(name, str) and name else None


def _resolve_survey(
    manifest: Mapping[str, Any], config: Mapping[str, Any], rb: ReportBuilder
) -> Any:
    """The survey declaration: the manifest's, else (legacy) the config's."""
    if manifest.get("survey_spec") is not None:
        return manifest.get("survey_spec")
    legacy = config.get("survey_spec")
    if isinstance(legacy, list) and legacy:
        rb.add(
            "VAL-REVIEW-SURVEY-LEGACY",
            category=_CATEGORY,
            severity="warning",
            title="Survey declared only in config",
            message=(
                "This REVIEW component's survey is declared only in config.survey_spec. "
                "The survey is now declared by the manifest's top-level survey_spec; "
                "config.survey_spec is kept only as a per-node override on an orchestration."
            ),
            suggestion="Move the questions to a top-level survey_spec in the manifest.",
        )
        return legacy
    return None


def _check_mode_and_assignment(manifest: Mapping[str, Any], rb: ReportBuilder) -> None:
    for problem in mode_problems(
        manifest.get("review_mode"),
        manifest.get("pause_timeout_minutes"),
    ):
        _error(
            rb,
            "VAL-REVIEW-MODE",
            "Invalid review mode",
            problem,
            "Set review_mode to continue, pause or stop; set pause_timeout_minutes "
            "(1..60) only with pause.",
        )
    for problem in assignment_problems(manifest.get("review_assignment")):
        _error(
            rb,
            "VAL-REVIEW-ASSIGNMENT",
            "Invalid review assignment",
            problem,
            "assignment_type is USER or GROUP; assignee_user_sub goes with USER, "
            "assignee_group_id with GROUP; timeout_minutes is a positive integer.",
        )


def review_in_port(manifest: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """The REVIEW's single bidirectional IN port, or None when there is not exactly one.

    Output, review and any other ports are never read. With zero or several IN
    ports there is no port to read, so the declaration checks fail and the
    port-shape check names the shape.
    """
    ports = _ports(manifest, "input_ports")
    return ports[0] if len(ports) == 1 else None


def response_ports(manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The port that carries the review's answers: the single IN port, as a list."""
    port = review_in_port(manifest)
    return [port] if port is not None else []


def _review_port_survey_field(manifest: Mapping[str, Any]) -> Any:
    """The IN port's ``request_data.survey_spec``, parsed as the platform parses it.

    The mapping form and the string shorthand (``survey_spec: array - <description>``)
    both become ``{type, required, description}``, through the manifest parser.
    """
    from ._orchestration._manifest_overlay import parse_data_fields

    port = review_in_port(manifest)
    if port is None:
        return None
    return parse_data_fields(port.get("request_data")).get("survey_spec")


def _check_dynamic(manifest: Mapping[str, Any], survey_mode: Any, rb: ReportBuilder) -> None:
    if survey_mode not in SURVEY_MODES:
        _error(
            rb,
            "VAL-REVIEW-DYNAMIC",
            "Invalid survey mode",
            f"survey_mode {survey_mode!r} is not one of {', '.join(SURVEY_MODES)}.",
        )
        return
    survey_field = _review_port_survey_field(manifest)
    dynamic_outputs = [p for p in response_ports(manifest) if port_declares_dynamic(p)]
    if survey_mode == "dynamic":
        # The survey is a list of questions, carried as an array or an object.
        field_ok = (
            isinstance(survey_field, Mapping)
            and bool(normalize_property_type(survey_field.get("type")))
            and normalize_property_type(survey_field.get("type")) <= {"array", "object"}
            and survey_field.get("required", True) is True
        )
        if not field_ok:
            _error(
                rb,
                "VAL-REVIEW-DYNAMIC",
                "Dynamic survey not declared on the IN port",
                "survey_mode: dynamic requires the REVIEW's single IN port to declare "
                "request_data.survey_spec as a required array or object.",
                "Add `survey_spec: array - <description>` (or `{type: array, required: true}`) "
                "to the IN port's request_data.",
            )
        if not dynamic_outputs:
            _error(
                rb,
                "VAL-REVIEW-DYNAMIC",
                "Dynamic survey without a dynamic output contract",
                "survey_mode: dynamic requires the IN port to declare "
                "response_data_contract: dynamic.",
                "Add `response_data_contract: dynamic` and a reason to the IN port.",
            )
        return
    if survey_field is not None:
        _error(
            rb,
            "VAL-REVIEW-DYNAMIC",
            "Static survey with an IN-port survey_spec",
            "survey_mode: static forbids request_data.survey_spec on the IN port; "
            "the survey is the manifest's survey_spec.",
        )
    for port in dynamic_outputs:
        _error(
            rb,
            "VAL-REVIEW-DYNAMIC",
            "Static survey with a dynamic output contract",
            f"survey_mode: static forbids response_data_contract: dynamic on port "
            f"'{_port_name(port)}'; the output keys are the question names.",
        )


# What the caller may hand the reviewer beside the survey (owner, 10-25): both
# optional, and shown in the review UI when given.
_REVIEWER_INPUT_TYPES = {"review_artifacts": "array", "context": "object"}


def _declared_type(field: Any) -> Any:
    """A field's type; the ``"type - description"`` / ``"type (optional)"`` shorthand counts."""
    if isinstance(field, str):
        return field.split(" - ", 1)[0].split("(", 1)[0].strip()
    return field.get("type") if isinstance(field, Mapping) else None


def _check_declared_modes(manifest: Mapping[str, Any], rb: ReportBuilder) -> None:
    """survey_mode is the manifest's to declare."""
    if manifest.get("survey_mode") is None:
        _error(
            rb,
            "VAL-REVIEW-MODE",
            "survey_mode is not declared",
            f"A REVIEW manifest must declare survey_mode ({' | '.join(SURVEY_MODES)}).",
            f"Add `survey_mode: {SURVEY_MODES[0]}` (or another allowed value) to the manifest.",
        )


def _check_review_mode_declared(manifest: Mapping[str, Any], rb: ReportBuilder) -> None:
    """review_mode has no default: every REVIEW manifest declares it, even with a node override."""
    if manifest.get("review_mode") is None:
        _error(
            rb,
            "VAL-REVIEW-MODE-MISSING",
            "review_mode is not declared",
            MISSING_REVIEW_MODE_MESSAGE,
            f"Add review_mode to the manifest: one of {', '.join(REVIEW_MODES)}.",
        )


def _check_input(manifest: Mapping[str, Any], rb: ReportBuilder) -> None:
    """review_artifacts and context are optional; when declared, they are typed."""
    for port in _ports(manifest, "input_ports"):
        fields = _fields(port, "request_data")
        for key, expected in _REVIEWER_INPUT_TYPES.items():
            if key not in fields:
                continue
            declared = _declared_type(fields[key])
            if isinstance(declared, str) and declared.strip().lower() == expected:
                continue
            _error(
                rb,
                "VAL-REVIEW-INPUT",
                f"{key} has the wrong type",
                f"Port '{_port_name(port)}' declares request_data.{key} as {declared!r}; "
                f"the review UI reads it as an {expected}.",
                f"Declare `{key}: {{type: {expected}, required: false}}`.",
            )


def _check_answer_response(
    outputs: list[dict[str, Any]], survey: list[Any], rb: ReportBuilder
) -> None:
    # The filter keeps only questions with a name, so every key is a str.
    questions = cast(
        dict[str, Any],
        {_answer_name(q): q for q in survey if isinstance(q, Mapping) and _answer_name(q)},
    )
    required = sorted(n for n, q in questions.items() if q.get("required") is True)
    if not outputs:
        if required:
            _error(
                rb,
                "VAL-REVIEW-RESPONSE",
                "No IN port",
                f"Required questions {required} are answered, but the REVIEW has no single IN "
                "port to declare response_data for them.",
            )
        return
    for port in outputs:
        fields = _fields(port, "response_data")
        name = _port_name(port)
        for key in sorted(set(fields) - set(questions)):
            if key in CONTINUE_RESPONSE_KEYS:
                _error(
                    rb,
                    "VAL-REVIEW-RESPONSE",
                    "Continue key declared on the REVIEW",
                    f"IN port '{name}' declares response_data '{key}'. "
                    f"{', '.join(sorted(CONTINUE_RESPONSE_KEYS))} are what a caller sees in "
                    "review_mode: continue, never the REVIEW's own contract; the REVIEW's "
                    f"response_data holds the survey answers {sorted(questions)}.",
                    "Declare the survey answers in response_data, not the continue keys.",
                )
                continue
            _error(
                rb,
                "VAL-REVIEW-RESPONSE",
                "response_data key is not a question",
                f"IN port '{name}' declares response_data '{key}', which no survey "
                f"question is named; question names are {sorted(questions)}.",
            )
        for key in required:
            if key not in fields:
                _error(
                    rb,
                    "VAL-REVIEW-RESPONSE",
                    "Required answer not declared",
                    f"Question '{key}' is required, but IN port '{name}' does not declare "
                    "it in response_data.",
                )
        for key in sorted(set(fields) & set(questions)):
            allowed = response_types_for(questions[key])
            field = fields[key]
            declared = (
                normalize_property_type(field.get("type")) if isinstance(field, Mapping) else set()
            )
            if allowed and not (declared and declared <= allowed):
                _error(
                    rb,
                    "VAL-REVIEW-RESPONSE",
                    "Answer type mismatch",
                    f"IN port '{name}' declares '{key}' as {sorted(declared) or 'untyped'}, "
                    f"but question type {questions[key].get('type')} answers "
                    f"{' or '.join(sorted(allowed))}.",
                )


def run_review_checks(
    *,
    manifest: Mapping[str, Any] | None,
    config: Mapping[str, Any] | None,
    rb: ReportBuilder,
) -> None:
    """Add every ``VAL-REVIEW-*`` finding for one REVIEW component."""
    manifest = manifest if isinstance(manifest, Mapping) else {}
    config = config if isinstance(config, Mapping) else {}

    if manifest:
        _check_declared_modes(manifest, rb)
    _check_review_mode_declared(manifest, rb)
    _check_mode_and_assignment(manifest, rb)
    survey = _resolve_survey(manifest, config, rb)
    survey_mode = manifest.get("survey_mode", DEFAULT_SURVEY_MODE)
    if survey_mode is None:
        survey_mode = DEFAULT_SURVEY_MODE
    _check_dynamic(manifest, survey_mode, rb)

    if survey_mode == "static" and not (isinstance(survey, list) and survey):
        _error(
            rb,
            "VAL-REVIEW-SURVEY-EMPTY",
            "Survey has no questions",
            "survey_mode: static declares zero questions, so the reviewer has nothing to answer.",
            "Add questions to the manifest's top-level survey_spec.",
        )
    for problem in question_problems(survey):
        _error(rb, "VAL-REVIEW-QUESTION", "Invalid survey question", problem)

    if not manifest:
        # No manifest: there are no ports to check the survey against.
        return
    _check_input(manifest, rb)

    outputs = response_ports(manifest)
    questions = survey if isinstance(survey, list) else []
    # The REVIEW's own response_data holds the survey answers in every
    # review mode. In continue mode the CALLER sees exactly the continue keys (the
    # orchestration validator substitutes that shape on the caller's edge); those
    # keys are never the REVIEW's own declaration, so a port declaring them fails.
    if survey_mode != "static":
        return
    _check_answer_response(outputs, questions, rb)


def add_review_checks(
    manifest: Optional[Mapping[str, Any]],
    add: Callable[..., None],
    *,
    config: Optional[Mapping[str, Any]] = None,
) -> None:
    """Report every ``VAL-REVIEW-*`` finding for one REVIEW manifest through *add*.

    *config* is the component config when the caller has a record; with none,
    the manifest's own ``config`` mapping is read, so a legacy manifest whose
    survey lives only in ``config.survey_spec`` is reported (and judged) by it.
    """
    if config is None and isinstance(manifest, Mapping):
        own = manifest.get("config")
        config = own if isinstance(own, Mapping) else None
    run_review_checks(manifest=manifest, config=config, rb=ReportBuilder(add))


def add_manifest_review_checks(
    manifest_yaml: Optional[str],
    component_type: Optional[str],
    checks: list[Any],
    add: Callable[..., None],
) -> None:
    """Parse a script-less REVIEW's manifest and judge it by the ``VAL-REVIEW-*`` checks.

    The parse findings are appended to *checks*; the review findings go through *add*.
    """
    if manifest_yaml is None:
        return
    from ._manifest import parse_manifest

    parsed, manifest_checks = parse_manifest(manifest_yaml, component_type)
    checks.extend(manifest_checks)
    if parsed is not None:
        add_review_checks(parsed, add)
