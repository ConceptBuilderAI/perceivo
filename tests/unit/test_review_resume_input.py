"""``perceivo run --resume`` starts the run as it first started, and only a finished run spends it.

A resume replays the run from START, so it needs the input artifact the run was given,
and a resume that fails must leave the checkpoint resumable.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from perceivo._cli import main as perceivo_cli
from perceivo.runner import executor
from perceivo.runner._review import ReviewOptions
from perceivo.runner._review_run import (
    ReviewCheckpointError,
    artifact_from_record,
    artifact_to_record,
    resume_run,
)
from perceivo.runner.types import ExecutionResult
from perceivo.types.artifact import Artifact, ArtifactType

UTF8 = "utf-8"
ANSWERS = {"approved": True, "feedback": "fine"}


@pytest.fixture
def review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(perceivo_cli, ["new", "review", "check", "--dir", str(tmp_path)])
    assert result.exit_code == 0
    return tmp_path / "check.yaml"


def _park(review: Path, artifact: Artifact | None = None) -> ExecutionResult:
    result = asyncio.run(
        executor.run_component(
            str(review),
            component_type="REVIEW",
            input_data={"content": "draft"},
            input_artifact=artifact,
            manifest_path=str(review),
            review_options=ReviewOptions(answers={}),
        )
    )
    assert result.status == "pending_review"
    return result


def _checkpoint_status(parked: ExecutionResult) -> Any:
    assert parked.checkpoint_path
    return json.loads(Path(parked.checkpoint_path).read_text(encoding=UTF8))["status"]


@pytest.mark.parametrize(
    "artifact",
    [
        Artifact(type=ArtifactType.TEXT, data="hello"),
        Artifact(type=ArtifactType.JSON, data={"k": [1, 2]}, mime_type="application/json"),
        Artifact(type=ArtifactType.FILE, data=b"\x00\xffbin", mime_type="x/y", file_name="a.bin"),
        Artifact(
            type=ArtifactType.ARRAY,
            data=[Artifact(type=ArtifactType.FILE, data=b"\x01", name="one"), {"plain": 1}],
        ),
    ],
)
def test_an_artifact_survives_the_checkpoint_as_given(artifact: Artifact) -> None:
    stored = json.loads(json.dumps(artifact_to_record(artifact)))
    assert artifact_from_record(stored) == artifact


def test_no_artifact_stays_none() -> None:
    assert artifact_from_record(artifact_to_record(None)) is None


def test_resume_gives_the_run_its_input_artifact(
    review: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given = Artifact(type=ArtifactType.FILE, data=b"\x00\xffbin", file_name="a.bin")
    parked = _park(review, given)
    assert parked.run_id
    seen: dict[str, Any] = {}
    real = executor.run_component

    async def spy(*args: Any, **kwargs: Any) -> ExecutionResult:
        seen.update(kwargs)
        return await real(*args, **kwargs)

    monkeypatch.setattr(executor, "run_component", spy)
    result = asyncio.run(
        resume_run(parked.run_id, review_options=ReviewOptions(answers={"check": ANSWERS}))
    )
    assert result.status == "completed"
    assert seen["input_artifact"] == given
    assert _checkpoint_status(parked) == "resumed"


def test_a_resume_that_fails_can_be_resumed_again(
    review: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parked = _park(review)
    assert parked.run_id
    real = executor.run_component

    async def fails(*args: Any, **kwargs: Any) -> ExecutionResult:
        return ExecutionResult(success=False, status="failed", error="boom")

    monkeypatch.setattr(executor, "run_component", fails)
    answered = ReviewOptions(answers={"check": ANSWERS})
    assert asyncio.run(resume_run(parked.run_id, review_options=answered)).status == "failed"
    assert _checkpoint_status(parked) == "pending"

    monkeypatch.setattr(executor, "run_component", real)
    retried = asyncio.run(
        resume_run(parked.run_id, review_options=ReviewOptions(answers={"check": ANSWERS}))
    )
    assert retried.status == "completed"
    assert _checkpoint_status(parked) == "resumed"
    with pytest.raises(ReviewCheckpointError, match="not pending"):
        asyncio.run(resume_run(parked.run_id, review_options=ReviewOptions()))


def test_an_orchestration_run_keeps_its_input_artifact_for_a_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given = Artifact(type=ArtifactType.FILE, data=b"\x00\xffbin", file_name="a.bin")
    seen: dict[str, Any] = {}
    real = executor._reviewed_run

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return real(*args, **kwargs)

    async def ran(*args: Any) -> ExecutionResult:
        return ExecutionResult(success=True, status="completed")

    monkeypatch.setattr(executor, "_reviewed_run", spy)
    monkeypatch.setattr(executor, "_run_orchestration", ran)
    asyncio.run(executor.run_orchestration(str(tmp_path), input_artifact=given))
    assert artifact_from_record(seen["input_artifact"]) == given
