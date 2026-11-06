"""A review checkpoint is a file on disk: resuming from it trusts none of it.

Its recorded answers meet the survey, its stored options meet their bounds, and the
config the caller gives outranks the one it names.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from perceivo._internal import home as home_module
from perceivo.runner import executor
from perceivo.runner._review import ReviewOptions
from perceivo.runner._review_run import ReviewCheckpointError
from perceivo.runner.executor import resume_run

from .test_review_runner_lifecycle import (  # noqa: F401
    ANSWERS,
    UTF8,
    _answers_file,
    _invoke,
    _park,
    review,
)


def _edit_checkpoint(parked: dict, change) -> None:
    path = Path(parked["checkpoint_path"])
    data = json.loads(path.read_text(encoding=UTF8))
    change(data)
    path.write_text(json.dumps(data), encoding=UTF8)


def test_recorded_answers_that_fail_the_survey_are_refused(review, tmp_path):  # noqa: F811
    parked = _park(review, tmp_path)
    forged = {"approved": "not a boolean"}
    _edit_checkpoint(
        parked,
        lambda d: d.update(answered=[{"node_id": d["parked_node_id"], "answers": forged}]),
    )
    result = asyncio.run(resume_run(parked["run_id"], review_options=ReviewOptions()))
    assert result.status == "failed"
    assert "checkpoint answers refused" in (result.error or "")
    # A refused resume leaves the run resumable.
    assert json.loads(Path(parked["checkpoint_path"]).read_text(encoding=UTF8))["status"] == (
        "pending"
    )


def test_a_stored_review_mode_out_of_bounds_is_refused(review, tmp_path):  # noqa: F811
    parked = _park(review, tmp_path)
    _edit_checkpoint(parked, lambda d: d.update(options={"review_mode": "later"}))
    with pytest.raises(ReviewCheckpointError, match="cannot resume"):
        asyncio.run(resume_run(parked["run_id"], review_options=ReviewOptions()))


def test_a_stored_pause_timeout_out_of_bounds_is_refused(review, tmp_path):  # noqa: F811
    parked = _park(review, tmp_path)
    _edit_checkpoint(
        parked, lambda d: d.update(options={"review_mode": "pause", "pause_timeout_minutes": -5})
    )
    with pytest.raises(ReviewCheckpointError, match="cannot resume"):
        asyncio.run(resume_run(parked["run_id"], review_options=ReviewOptions()))


@pytest.mark.parametrize(
    ("given", "expected"),
    [("mine.yaml", "mine.yaml"), (None, "planted.yaml")],
    ids=["caller-wins", "stored-when-none-given"],
)
def test_the_callers_config_outranks_the_checkpoints(
    review,  # noqa: F811
    tmp_path,
    monkeypatch,
    given,
    expected,
):
    parked = _park(review, tmp_path)
    runs_dir = Path(parked["checkpoint_path"]).parents[1]
    _edit_checkpoint(parked, lambda d: d["run"].update(config_path="planted.yaml"))
    monkeypatch.setattr(home_module, "subdir", lambda *a, **k: runs_dir)
    seen: dict[str, Any] = {}

    async def _capture(*args, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(status="pending_review", run_id="r")

    monkeypatch.setattr(executor, "run_component", _capture)
    monkeypatch.setattr(executor, "run_orchestration", _capture)
    opts = ReviewOptions(answers={"check": ANSWERS})
    asyncio.run(resume_run(parked["run_id"], review_options=opts, config_path=given))
    assert seen["config_path"] == expected


@pytest.mark.parametrize("mode", ["stop", "continue"])
def test_a_chosen_mode_leaves_a_stored_pause_timeout_behind(
    review,  # noqa: F811
    tmp_path,
    monkeypatch,
    mode,
):
    parked = _park(review, tmp_path)
    runs_dir = Path(parked["checkpoint_path"]).parents[1]
    _edit_checkpoint(
        parked, lambda d: d.update(options={"review_mode": "pause", "pause_timeout_minutes": 5})
    )
    monkeypatch.setattr(home_module, "subdir", lambda *a, **k: runs_dir)

    async def _capture(*args, **kwargs):
        return SimpleNamespace(status="pending_review", run_id="r")

    monkeypatch.setattr(executor, "run_component", _capture)
    monkeypatch.setattr(executor, "run_orchestration", _capture)
    opts = ReviewOptions(review_mode=mode, answers={"check": ANSWERS})
    asyncio.run(resume_run(parked["run_id"], review_options=opts))
    assert (opts.review_mode, opts.pause_timeout_minutes) == (mode, None)


def test_a_stored_pause_timeout_still_comes_back_with_its_mode(review, tmp_path, monkeypatch):  # noqa: F811
    parked = _park(review, tmp_path)
    runs_dir = Path(parked["checkpoint_path"]).parents[1]
    _edit_checkpoint(
        parked, lambda d: d.update(options={"review_mode": "pause", "pause_timeout_minutes": 5})
    )
    monkeypatch.setattr(home_module, "subdir", lambda *a, **k: runs_dir)

    async def _capture(*args, **kwargs):
        return SimpleNamespace(status="pending_review", run_id="r")

    monkeypatch.setattr(executor, "run_component", _capture)
    monkeypatch.setattr(executor, "run_orchestration", _capture)
    opts = ReviewOptions(answers={"check": ANSWERS})
    asyncio.run(resume_run(parked["run_id"], review_options=opts))
    assert (opts.review_mode, opts.pause_timeout_minutes) == ("pause", 5)


def test_the_pause_timeout_flag_takes_a_whole_number_of_minutes(review, tmp_path):  # noqa: F811
    parked = _park(review, tmp_path)
    answers = _answers_file(tmp_path, {"check": ANSWERS})
    args = ["run", "--resume", parked["run_id"], "--review-answers", answers, "--json"]
    assert _invoke([*args, "--pause-timeout", "1.5"]).exit_code == 2
    result = _invoke([*args, "--review-mode", "pause", "--pause-timeout", "30"])
    assert result.exit_code == 0, result.output
