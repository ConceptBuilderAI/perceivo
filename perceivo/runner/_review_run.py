"""The run-level side of REVIEW nodes for the local executor.

Opens a run's review session beside its run record, runs a REVIEW node for the
orchestration executor, and resumes a run parked ``pending_review``. The node
rules themselves live in :mod:`perceivo.runner._review`.
"""

from __future__ import annotations

import base64
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from ..types.artifact import Artifact, ArtifactType
from ._recording import recorded_run
from ._review import (
    CHECKPOINT_NAME,
    ReviewOptions,
    ReviewParked,
    ReviewSession,
    handle_review,
    review_session,
)
from .types import ExecutionResult, NodeTrace, has_response_error

_ARTIFACT_KEY = "__artifact__"
_BYTES_KEY = "__bytes__"


def artifact_to_record(value: Any) -> Any:
    """*value* as JSON a checkpoint can hold; an artifact or bytes anywhere in it survives."""
    if isinstance(value, Artifact):
        record = {
            "type": value.type.value,
            "data": artifact_to_record(value.data),
            "mime_type": value.mime_type,
            "file_name": value.file_name,
            "name": value.name,
        }
        return {_ARTIFACT_KEY: record}
    if isinstance(value, (bytes, bytearray)):
        return {_BYTES_KEY: base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, dict):
        return {key: artifact_to_record(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [artifact_to_record(item) for item in value]
    return value


def artifact_from_record(record: Any) -> Any:
    """What :func:`artifact_to_record` stored, as it was given to the run."""
    if isinstance(record, list):
        return [artifact_from_record(item) for item in record]
    if not isinstance(record, dict):
        return record
    if set(record) == {_BYTES_KEY}:
        return base64.b64decode(record[_BYTES_KEY])
    if set(record) == {_ARTIFACT_KEY}:
        fields = record[_ARTIFACT_KEY]
        return Artifact(
            type=ArtifactType(fields["type"]),
            data=artifact_from_record(fields["data"]),
            mime_type=fields["mime_type"],
            file_name=fields["file_name"],
            name=fields["name"],
        )
    return {key: artifact_from_record(item) for key, item in record.items()}


def finish_reviews(result: ExecutionResult, session: ReviewSession) -> None:
    """Attach the run's reviews, id and status to its result."""
    result.reviews = list(session.reviews)
    result.run_id = session.run_id
    if result.status is None:
        result.status = "completed" if result.success else "failed"


@contextmanager
def reviewed_run(
    base_dir: str,
    *,
    name: str,
    kind: str,
    target: str,
    input_data: Optional[dict[str, Any]],
    config_path: Optional[str],
    config_file: Optional[str],
    review_options: Optional[ReviewOptions],
    **context: Any,
) -> Iterator[Callable[[ExecutionResult], None]]:
    """Open one run record and its review session; yield the run's finisher.

    The kind, resolved ``target``, input data, ``config_path`` as given and any
    other ``context`` are what a resume needs to start the run again; they are
    stored in the checkpoint of a run that parks.
    """
    session = ReviewSession(review_options)
    with (
        recorded_run(
            base_dir, name=name, kind=kind, input_data=input_data, config_path=config_file
        ) as run,
        review_session(session),
    ):
        session.runs_dir = run.runs_dir
        session.run_id = run.record.run_id
        session.run_context = {
            "kind": kind,
            "target": str(Path(target).resolve()),
            **context,
            "input_data": input_data,
            "config_path": config_path,
        }

        def finish(result: ExecutionResult) -> None:
            finish_reviews(result, session)
            run.finish(result)

        yield finish


def run_review_node(
    trace_list: list[NodeTrace],
    shell: Any,
    artifact: Optional[Artifact],
    request_data: dict[str, Any],
    artifacts: dict[str, Any],
) -> dict[str, Any]:
    """A REVIEW node: no script runs; its response is the review's (see ``_review``).

    It passes on the artifact it was given and the run's artifacts, as the
    engine's REVIEW handler does. A park raises ``ReviewParked`` through every
    caller up to the run.
    """
    trace = NodeTrace(
        node=shell.name, component_type="REVIEW", input_keys=sorted(request_data.keys())
    )
    trace_list.append(trace)
    try:
        result = handle_review(
            shell.node_id, shell.name, shell.manifest, shell.config, request_data
        )
    except ReviewParked:
        trace.status = "pending_review"
        raise
    except Exception as exc:
        trace.status = "failed"
        trace.error = str(exc)
        raise
    trace.output_keys = sorted(result.response_data.keys())
    trace.response_error = has_response_error(result.response_data)
    return {"artifact": artifact, "response_data": result.response_data, "artifacts": artifacts}


class ReviewCheckpointError(ValueError):
    """A run cannot be resumed: no checkpoint, a bad run id, or not pending."""


def checkpoint_path(runs_dir: Path, run_id: str) -> Path:
    """``<runs_dir>/<run_id>/review_checkpoint.json``; a run id is one path segment."""
    if not run_id or run_id in (".", "..") or any(sep in run_id for sep in ("/", "\\", ":")):
        raise ReviewCheckpointError(f"{run_id!r} is not a run id")
    return runs_dir / run_id / CHECKPOINT_NAME


def read_checkpoint(runs_dir: Path, run_id: str) -> dict[str, Any]:
    """The checkpoint of a run parked pending review."""
    path = checkpoint_path(runs_dir, run_id)
    if not path.is_file():
        raise ReviewCheckpointError(f"no review checkpoint for run {run_id!r} at {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReviewCheckpointError(f"review checkpoint {path} is unreadable: {exc}") from None
    if not isinstance(data, dict) or data.get("status") != "pending":
        status = data.get("status") if isinstance(data, dict) else None
        raise ReviewCheckpointError(f"run {run_id!r} is not pending review (status {status!r})")
    return data


def mark_resumed(runs_dir: Path, run_id: str, by_run_id: Optional[str]) -> None:
    path = checkpoint_path(runs_dir, run_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["status"] = "resumed"
    data["resumed_by"] = by_run_id
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


async def resume_run(
    run_id: str,
    *,
    review_options: Optional[ReviewOptions] = None,
    base_dir: str = ".",
    config_path: Optional[str] = None,
) -> ExecutionResult:
    """Resume a run parked ``pending_review`` (``perceivo run --resume``).

    Reads ``<home>/runs/<run_id>/review_checkpoint.json`` (the home ``base_dir``
    resolves), then replays the run from START with its stored input data: every
    review answered before the park is answered again from the checkpoint, and
    the parked review is answered by ``review_options``' responders (an answers
    file, the terminal, else the auto responder). The run starts with the input
    artifact it was first given. The resumed run is a new run with its own record;
    the checkpoint is marked resumed only when that run completes, so a run that
    fails or parks again can be resumed again.
    """
    from .._internal.home import subdir as _home_subdir
    from .executor import run_component, run_orchestration

    runs_dir = _home_subdir("runs", base_dir, config_path=config_path)
    checkpoint = read_checkpoint(runs_dir, run_id)
    stored = checkpoint.get("options") or {}
    opts = review_options or ReviewOptions()
    chosen_mode = opts.review_mode
    if chosen_mode is None:
        opts.review_mode = stored.get("review_mode")
    # A stored timeout belongs to a pause: a caller who chose another mode leaves it behind.
    if opts.pause_timeout_minutes is None and chosen_mode in (None, "pause"):
        opts.pause_timeout_minutes = stored.get("pause_timeout_minutes")
    problems = opts.problems()
    if problems:
        raise ReviewCheckpointError(f"Run {run_id!r} cannot resume: {'; '.join(problems)}")
    opts.replay = list(checkpoint.get("answered") or [])
    opts.parked_node_id = checkpoint.get("parked_node_id")
    opts.resumed_from = run_id

    run = checkpoint.get("run") or {}
    # The caller's config outranks the one the checkpoint file names.
    resume_config = config_path or run.get("config_path")
    input_artifact = artifact_from_record(run.get("input_artifact"))
    if run.get("kind") == "component":
        result = await run_component(
            run["target"],
            component_type=run.get("component_type") or "REVIEW",
            input_data=run.get("input_data"),
            input_artifact=input_artifact,
            manifest_path=run.get("manifest_path"),
            config_path=resume_config,
            review_options=opts,
        )
    else:
        result = await run_orchestration(
            run["target"],
            input_data=run.get("input_data"),
            input_artifact=input_artifact,
            config_path=resume_config,
            review_options=opts,
        )
    if result.status == "completed":
        mark_resumed(runs_dir, run_id, result.run_id)
    return result
