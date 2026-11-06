"""REVIEW nodes in the local runner.

The platform never executes a REVIEW script, and neither does this runner. A
REVIEW node creates a review and then, by its resolved ``review_mode``:

``continue``
    The run proceeds at once. The node's response is exactly
    ``{review_request_id, review_status: "pending", review_mode: "continue"}``.
    Event ``review_created_continuing``.
``pause``
    The run waits up to ``pause_timeout_minutes`` for an answer. An answer in
    time is the node's response (``review_paused_live``). No answer converts the
    review to ``stop`` (``review_pause_converted_to_stop``).
``stop``
    The run parks (``pending_review``): a checkpoint is written to
    ``<home>/runs/<run_id>/review_checkpoint.json`` and the run ends with status
    ``pending_review``. ``perceivo run --resume <run_id>`` resumes it
    (``review_resumed``). When an answer is already available (the auto
    responder, or an answers file that names the node), the park, the
    checkpoint and the resume all happen in-process and both events are recorded.

The answer to a pause or stop review is exactly the survey's answer keys. It
comes from the first responder that has one: a replayed answer (on resume),
then ``--review-answers <file.json>`` (``{node_id: {question_name: value}}``),
then ``--interactive-review``, then, only when neither of those two was asked
for, the auto responder (BOOLEAN true, a choice's first option, a rating's
configured maximum, text ``""``).

Mode, pause timeout and reviewer resolve field by field over the run options,
then the node config, then the manifest, then the defaults (``stop``, 15
minutes, the local user as USER reviewer).

A resume is a deterministic replay: the run starts again from START with the
stored input data, and every review answered before the park is answered again
from the checkpoint. A REVIEW is often reached through an invoke port, deep in
a component's own coroutine, and that stack cannot be checkpointed; components
re-run against the same mocks instead.
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional

from ..reviews._answers import TYPE_RULES, validate_answers
from ..reviews._declaration import (
    DEFAULT_PAUSE_TIMEOUT_MINUTES,
    MISSING_REVIEW_MODE_MESSAGE,
    REVIEW_MODES,
    mode_problems,
    resolve_review_settings,
)
from ..validator._orchestration._review_nodes import effective_survey
from ._emit import emit
from ._review_responders import auto_answers
from ._review_responders import prompt_answers as _prompt_answers
from .events import ExecutionEvent
from .types import ExecutionResult

CHECKPOINT_NAME = "review_checkpoint.json"
CHECKPOINT_VERSION = 1
LOCAL_USER = "the local user"
PENDING_REVIEW = "pending_review"

#: Seconds between re-reads of the answers file while a pause waits.
PAUSE_POLL_SECONDS = 1.0
#: Seconds in one minute of ``pause_timeout_minutes``. Tests shorten it.
SECONDS_PER_MINUTE = 60.0


class ReviewAnswerError(RuntimeError):
    """An answer given for a review does not satisfy its survey."""


class ReviewParked(BaseException):
    """A stop review with no answer: the run ends ``pending_review``.

    A ``BaseException`` so that no ``except Exception`` in a component, a port
    dispatcher or the runner turns a park into a node failure.
    """

    def __init__(self, checkpoint: dict[str, Any], path: Optional[Path]):
        super().__init__(f"run parked on REVIEW node {checkpoint.get('parked_node')!r}")
        self.checkpoint = checkpoint
        self.path = path

    def result(self) -> ExecutionResult:
        cp = self.checkpoint
        return ExecutionResult(
            success=False,
            status=PENDING_REVIEW,
            response_data={
                "review_request_id": cp.get("review_request_id"),
                "review_status": "pending",
                "review_mode": "stop",
            },
            reviews=list(cp.get("reviews") or []),
            checkpoint_path=str(self.path) if self.path else None,
        )


@dataclass
class ReviewOptions:
    """How a local run answers its REVIEW nodes, passed as ``review_options=``.

    ``answers`` (``{node_id: {question_name: value}}``) or ``answers_path`` (a JSON
    file of the same shape) answers each review; ``interactive`` prompts on the
    terminal; with neither, the deterministic auto responder answers.
    ``review_mode`` / ``pause_timeout_minutes`` are the run-option layer over the
    manifest and node values. ``replay``, ``parked_node_id`` and ``resumed_from``
    are set by ``perceivo run resume`` and are not meant to be set by hand.

    ```python
    from perceivo.runner import ReviewOptions, run_orchestration

    record = await run_orchestration(
        ".",
        input_data={"query": "..."},
        review_options=ReviewOptions(answers={"approve_draft": {"decision": "approve"}}),
    )
    ```
    """

    answers: Optional[dict[str, Any]] = None
    answers_path: Optional[str] = None
    interactive: bool = False
    review_mode: Optional[str] = None
    pause_timeout_minutes: Optional[int] = None
    local_user: str = LOCAL_USER
    # Resume only: answers to replay, in order, and the node the run parked on.
    replay: list[dict[str, Any]] = field(default_factory=list)
    parked_node_id: Optional[str] = None
    resumed_from: Optional[str] = None

    def run_layer(self) -> dict[str, Any]:
        layer: dict[str, Any] = {}
        if self.review_mode is not None:
            layer["review_mode"] = self.review_mode
        if self.pause_timeout_minutes is not None:
            layer["pause_timeout_minutes"] = self.pause_timeout_minutes
        return layer

    def problems(self) -> list[str]:
        """Bounds problems of the run-option layer (VAL-REVIEW-MODE bounds)."""
        if self.review_mode is None and self.pause_timeout_minutes is None:
            return []
        return mode_problems(self.review_mode, self.pause_timeout_minutes)


def load_answers_file(path: str) -> dict[str, Any]:
    """``{node_id: {question_name: value}}`` from ``path``; anything else is refused."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise ReviewAnswerError(
            f"{path}: review answers must be a JSON object keyed by node id, each value an "
            "object keyed by question name"
        )
    return data


class ReviewSession:
    """One run's reviews: the options, what was answered and where to checkpoint."""

    def __init__(self, options: Optional[ReviewOptions] = None):
        self.options = options or ReviewOptions()
        self.reviews: list[dict[str, Any]] = []
        self.answered: list[dict[str, Any]] = []
        self._replay: dict[str, list[dict[str, Any]]] = {}
        for entry in self.options.replay:
            self._replay.setdefault(str(entry.get("node_id")), []).append(
                entry.get("answers") or {}
            )
        self.runs_dir: Optional[Path] = None
        self.run_id: Optional[str] = None
        #: What a resume re-runs: kind, target, input data and the rest.
        self.run_context: dict[str, Any] = {}

    def pop_replay(self, node_id: str) -> Optional[dict[str, Any]]:
        queue = self._replay.get(node_id)
        return queue.pop(0) if queue else None

    def has_replay(self, node_id: str) -> bool:
        return bool(self._replay.get(node_id))


_SESSION: ContextVar[Optional[ReviewSession]] = ContextVar("perceivo_review_session", default=None)


@contextmanager
def review_session(session: ReviewSession) -> Iterator[ReviewSession]:
    token = _SESSION.set(session)
    try:
        yield session
    finally:
        _SESSION.reset(token)


def current_session() -> ReviewSession:
    session = _SESSION.get()
    return session if session is not None else ReviewSession()


# ── responders in order ──────────────────────────────────────────────────────


def _checked(node_name: str, survey: list[Any], answers: Any, source: str) -> dict[str, Any]:
    errors = validate_answers(survey, answers)
    if errors:
        detail = "; ".join(f"{e.question or '(answers)'}: {e.message}" for e in errors)
        raise ReviewAnswerError(f"REVIEW {node_name}: {source} answers refused: {detail}")
    return dict(answers)


def _from_file(session: ReviewSession, node_id: str, wait_seconds: float) -> Optional[Any]:
    """The node's entry in the answers file, re-read until ``wait_seconds`` pass."""
    opts = session.options
    deadline = time.monotonic() + wait_seconds
    answers = opts.answers or {}
    while True:
        if node_id in answers:
            return answers[node_id]
        if not opts.answers_path or time.monotonic() >= deadline:
            return None
        time.sleep(min(PAUSE_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
        try:
            answers = load_answers_file(opts.answers_path)
        except (OSError, ValueError, ReviewAnswerError):
            answers = {}


def obtain_answers(
    session: ReviewSession,
    node_id: str,
    node_name: str,
    survey: list[Any],
    *,
    wait_seconds: float = 0.0,
    prompt: Optional[Callable[[str, list[Any]], Optional[dict[str, Any]]]] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """(answers, responder) from the first responder that has an answer, else (None, None)."""
    replayed = session.pop_replay(node_id)
    if replayed is not None:
        # A checkpoint is a file on disk: its answers meet the survey like any other.
        return _checked(node_name, survey, replayed, "checkpoint"), "replay"
    opts = session.options
    if opts.answers is not None or opts.answers_path:
        entry = _from_file(session, node_id, wait_seconds)
        if entry is not None:
            return _checked(node_name, survey, entry, "--review-answers"), "file"
    if opts.interactive:
        given = (prompt or _prompt_answers)(node_name, survey)
        if given is not None:
            return _checked(node_name, survey, given, "interactive"), "interactive"
        return None, None
    if opts.answers is not None or opts.answers_path:
        return None, None
    return auto_answers(survey), "auto"


# ── the REVIEW node ──────────────────────────────────────────────────────────


def _event(kind: str, node_name: str, data: dict[str, Any], message: str) -> None:
    emit(ExecutionEvent.review(kind, node_name, data, message))


def _write_checkpoint(session: ReviewSession, checkpoint: dict[str, Any]) -> Optional[Path]:
    if session.runs_dir is None or session.run_id is None:
        return None
    path = session.runs_dir / session.run_id / CHECKPOINT_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(checkpoint, indent=2, default=str), encoding="utf-8")
    return path


def runtime_survey(spec: list[Any]) -> list[dict[str, Any]]:
    """A survey_spec sent at run time, sanitized as the platform engine does.

    The platform engine (``ReviewHandler._validate_dynamic_survey_spec``)
    drops an item that is not an object, lacks ``type``, ``label`` or ``name``, or
    has a type outside the 14 question types, and gives a kept item without an
    ``id`` the id ``dyn_<index>_<name>``. A dropped question is never shown.
    """
    kept: list[dict[str, Any]] = []
    for index, item in enumerate(spec):
        if not isinstance(item, Mapping):
            continue
        if not item.get("type") or not item.get("label") or not item.get("name"):
            continue
        if not isinstance(item["type"], str) or item["type"] not in TYPE_RULES:
            continue
        question = dict(item)
        if not question.get("id"):
            question["id"] = f"dyn_{index}_{question['name']}"
        kept.append(question)
    return kept


def _survey_for(
    node_config: Mapping[str, Any], manifest: Optional[Mapping[str, Any]], request_data: Any
) -> list[Any]:
    """The survey a REVIEW node shows, resolved as the platform engine does.

    A non-empty list ``survey_spec`` in the node's request wins, whatever the
    ``survey_mode`` and even over a node ``config.survey_spec`` (engine
    ``ReviewHandler._resolve_survey_spec``); otherwise the declared survey.
    """
    sent = request_data.get("survey_spec") if isinstance(request_data, Mapping) else None
    if sent and isinstance(sent, list):
        return runtime_survey(sent)
    survey, _survey_mode = effective_survey({"config": dict(node_config or {})}, manifest)
    return list(survey) if isinstance(survey, list) else []


def handle_review(
    node_id: str,
    node_name: str,
    manifest: Optional[Mapping[str, Any]],
    node_config: Optional[Mapping[str, Any]],
    request_data: dict[str, Any],
) -> ExecutionResult:
    """Run one REVIEW node; returns its result, or raises :class:`ReviewParked`."""
    session = current_session()
    opts = session.options
    node_config = node_config or {}
    survey = _survey_for(node_config, manifest, request_data)
    if (manifest or {}).get("review_mode") is None:
        raise ReviewAnswerError(f"REVIEW {node_name}: {MISSING_REVIEW_MODE_MESSAGE}")
    settings = resolve_review_settings(
        opts.run_layer(), node_config, manifest or {}, local_user=opts.local_user
    )
    mode = settings["review_mode"]
    if mode not in REVIEW_MODES:
        raise ReviewAnswerError(
            f"REVIEW {node_name}: review_mode {mode!r} is not one of {REVIEW_MODES}"
        )
    timeout = settings["pause_timeout_minutes"] or DEFAULT_PAUSE_TIMEOUT_MINUTES
    review_id = f"local-{uuid.uuid4()}"
    record: dict[str, Any] = {
        "node_id": node_id,
        "node": node_name,
        "review_request_id": review_id,
        "review_mode": mode,
        "reviewer": settings["reviewer"],
        "status": "pending",
    }
    if mode == "pause":
        record["pause_timeout_minutes"] = timeout
    session.reviews.append(record)
    data = {k: record[k] for k in ("node_id", "review_request_id", "review_mode", "reviewer")}

    if mode == "continue":
        _event(
            "review_created_continuing", node_name, data, f"REVIEW {node_name}: created, continuing"
        )
        return ExecutionResult(
            success=True,
            response_data={
                "review_request_id": review_id,
                "review_status": "pending",
                "review_mode": "continue",
            },
        )

    # The parked occurrence is the first visit to the parked node with no replay left.
    resuming_here = opts.parked_node_id == node_id and not session.has_replay(node_id)
    if mode == "pause" and not resuming_here:
        answers, responder = obtain_answers(
            session, node_id, node_name, survey, wait_seconds=timeout * SECONDS_PER_MINUTE
        )
        if answers is not None:
            if responder != "replay":
                _event("review_paused_live", node_name, data, f"REVIEW {node_name}: answered live")
            return _answered(session, record, node_id, answers, responder)
        _event(
            "review_pause_converted_to_stop",
            node_name,
            {**data, "pause_timeout_minutes": timeout},
            f"REVIEW {node_name}: no answer in {timeout} min, converted to stop",
        )
        record["review_mode"] = "stop"
        record["converted_from"] = "pause"
        return _park(session, record, node_id, node_name, survey, request_data, data)

    answers, responder = obtain_answers(session, node_id, node_name, survey)
    if answers is not None and responder == "replay":
        return _answered(session, record, node_id, answers, responder)
    if answers is not None and resuming_here:
        opts.parked_node_id = None
        _event(
            "review_resumed",
            node_name,
            {**data, "resumed_from": opts.resumed_from},
            f"REVIEW {node_name}: resumed",
        )
        return _answered(session, record, node_id, answers, responder)
    if answers is not None:
        # Park, checkpoint and resume in-process: the answer is already here.
        _event(PENDING_REVIEW, node_name, data, f"REVIEW {node_name}: pending review")
        checkpoint = _checkpoint(session, record, node_id, node_name, survey, request_data)
        checkpoint["status"] = "resumed_in_process"
        _write_checkpoint(session, checkpoint)
        _event(
            "review_resumed",
            node_name,
            {**data, "in_process": True},
            f"REVIEW {node_name}: resumed in-process",
        )
        return _answered(session, record, node_id, answers, responder)
    return _park(session, record, node_id, node_name, survey, request_data, data, emit_pending=True)


def _answered(
    session: ReviewSession,
    record: dict[str, Any],
    node_id: str,
    answers: dict[str, Any],
    responder: Optional[str],
) -> ExecutionResult:
    record["status"] = "completed"
    record["responder"] = responder
    record["answers"] = answers
    session.answered.append({"node_id": node_id, "answers": answers})
    return ExecutionResult(success=True, response_data=dict(answers))


def _checkpoint(
    session: ReviewSession,
    record: dict[str, Any],
    node_id: str,
    node_name: str,
    survey: list[Any],
    request_data: Any,
) -> dict[str, Any]:
    opts = session.options
    return {
        "version": CHECKPOINT_VERSION,
        "run_id": session.run_id,
        "status": "pending",
        "parked_node_id": node_id,
        "parked_node": node_name,
        "review_request_id": record["review_request_id"],
        "review_mode": record["review_mode"],
        "reviewer": record["reviewer"],
        "survey_spec": survey,
        "request_data": request_data,
        "answered": list(session.answered),
        "reviews": list(session.reviews),
        "options": {
            "review_mode": opts.review_mode,
            "pause_timeout_minutes": opts.pause_timeout_minutes,
            "local_user": opts.local_user,
        },
        "run": dict(session.run_context),
        "resumed_from": opts.resumed_from,
    }


def _park(
    session: ReviewSession,
    record: dict[str, Any],
    node_id: str,
    node_name: str,
    survey: list[Any],
    request_data: Any,
    data: dict[str, Any],
    emit_pending: bool = True,
) -> ExecutionResult:
    if emit_pending:
        _event(
            PENDING_REVIEW,
            node_name,
            {**data, "review_mode": record["review_mode"]},
            f"REVIEW {node_name}: pending review; run parked",
        )
    checkpoint = _checkpoint(session, record, node_id, node_name, survey, request_data)
    path = _write_checkpoint(session, checkpoint)
    raise ReviewParked(checkpoint, path)
