"""The local runner's REVIEW lifecycle.

A REVIEW is answered, never executed. Responders run in order replay, answers
file, interactive, auto; settings resolve run option > node > manifest > default;
continue / pause / stop behave as the platform does, stop writes a checkpoint and
``perceivo run --resume <run_id>`` replays the run deterministically. The
reviewer is recorded as the local user.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import CliRunner

from perceivo._cli import main as perceivo_cli
from perceivo._internal.home import subdir
from perceivo.reviews._declaration import CONTINUE_RESPONSE_KEYS, resolve_review_settings
from perceivo.runner import _review
from perceivo.runner._review import LOCAL_USER, ReviewOptions
from perceivo.runner._review_run import (
    ReviewCheckpointError,
    checkpoint_path,
    read_checkpoint,
)
from perceivo.runner.executor import resume_run

UTF8 = "utf-8"
INPUT = json.dumps({"content": "draft"})
ANSWERS = {"approved": True, "feedback": "fine"}


def _invoke(args: list[str]):
    return CliRunner().invoke(perceivo_cli, args)


def _payload(result) -> dict:
    out = result.stdout
    payload: dict[str, Any] = json.loads(out[out.index("{") :])
    return payload


@pytest.fixture
def review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scaffolded REVIEW manifest in an otherwise empty project (cwd)."""
    monkeypatch.chdir(tmp_path)
    assert _invoke(["new", "review", "check", "--dir", str(tmp_path)]).exit_code == 0
    return tmp_path / "check.yaml"


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(_review, "emit", lambda event: seen.append(event.event_type.value))
    return seen


def _set_mode(manifest: Path, mode: str, **extra) -> None:
    data = yaml.safe_load(manifest.read_text(encoding=UTF8))
    data["review_mode"] = mode
    data.update(extra)
    manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding=UTF8)


def _run(manifest: Path, *extra: str):
    return _invoke(["run", "component", str(manifest), "--input", INPUT, "--json", *extra])


def _answers_file(tmp_path: Path, content: dict) -> str:
    path = tmp_path / "answers.json"
    path.write_text(json.dumps(content), encoding=UTF8)
    return str(path)


# -- continue --------------------------------------------------------------------


def test_continue_returns_exactly_the_three_keys_and_the_run_proceeds(review, events):
    _set_mode(review, "continue")
    result = _run(review)
    assert result.exit_code == 0, result.output
    payload = _payload(result)
    assert payload["run_status"] == "completed"
    assert set(payload["response_data"]) == CONTINUE_RESPONSE_KEYS
    assert payload["response_data"]["review_status"] == "pending"
    assert payload["response_data"]["review_mode"] == "continue"
    assert events == ["review_created_continuing"]
    assert payload["reviews"][0]["reviewer"]["assignee_user_sub"] == LOCAL_USER


# -- pause -----------------------------------------------------------------------


def test_pause_answered_live_returns_the_answers(review, events):
    _set_mode(review, "pause", pause_timeout_minutes=1)
    result = _run(review)
    assert result.exit_code == 0, result.output
    payload = _payload(result)
    assert payload["run_status"] == "completed"
    assert payload["response_data"]["approved"] is True
    assert events == ["review_paused_live"]


def test_pause_without_an_answer_converts_to_stop_and_parks(review, events, tmp_path, monkeypatch):
    monkeypatch.setattr(_review, "SECONDS_PER_MINUTE", 0.02)
    monkeypatch.setattr(_review, "PAUSE_POLL_SECONDS", 0.01)
    _set_mode(review, "pause", pause_timeout_minutes=1)
    result = _run(review, "--review-answers", _answers_file(tmp_path, {}))
    assert result.exit_code == 3, result.output
    payload = _payload(result)
    assert payload["run_status"] == "pending_review"
    assert events == ["review_pause_converted_to_stop", "pending_review"]
    record = payload["reviews"][0]
    assert record["review_mode"] == "stop" and record["converted_from"] == "pause"
    checkpoint = json.loads(Path(payload["checkpoint_path"]).read_text(encoding=UTF8))
    assert checkpoint["status"] == "pending"
    assert checkpoint["review_mode"] == "stop"


# -- stop ------------------------------------------------------------------------


def test_stop_with_the_auto_responder_parks_and_resumes_in_process(review, events):
    result = _run(review)  # the scaffold is review_mode: stop
    assert result.exit_code == 0, result.output
    payload = _payload(result)
    assert payload["run_status"] == "completed"
    assert events == ["pending_review", "review_resumed"]
    assert [r["responder"] for r in payload["reviews"]] == ["auto"]
    runs = subdir("runs", ".") / payload["run_id"]
    checkpoint = json.loads((runs / "review_checkpoint.json").read_text(encoding=UTF8))
    assert checkpoint["status"] == "resumed_in_process"


def test_stop_with_no_answer_parks_with_a_checkpoint_and_exit_3(review, events, tmp_path):
    result = _run(review, "--review-answers", _answers_file(tmp_path, {}))
    assert result.exit_code == 3, result.output
    payload = _payload(result)
    assert payload["run_status"] == "pending_review"
    assert set(payload["response_data"]) == CONTINUE_RESPONSE_KEYS
    assert events == ["pending_review"]
    checkpoint = json.loads(Path(payload["checkpoint_path"]).read_text(encoding=UTF8))
    assert checkpoint["status"] == "pending"
    assert checkpoint["parked_node_id"] == "check"
    assert checkpoint["reviewer"]["assignee_user_sub"] == LOCAL_USER
    assert checkpoint["request_data"]["content"] == "draft"


def test_the_human_output_names_the_resume_command(review, tmp_path):
    answers = _answers_file(tmp_path, {})
    result = _invoke(
        ["run", "component", str(review), "--input", INPUT, "--review-answers", answers]
    )
    assert result.exit_code == 3, result.output
    assert "RESULT: PENDING_REVIEW" in result.stdout
    assert "perceivo run --resume " in result.stdout


# -- resume ----------------------------------------------------------------------


def _park(review: Path, tmp_path: Path) -> dict:
    result = _run(review, "--review-answers", _answers_file(tmp_path, {}))
    assert result.exit_code == 3, result.output
    return _payload(result)


def test_cli_resume_answers_the_parked_review_and_marks_the_checkpoint(review, tmp_path, events):
    parked = _park(review, tmp_path)
    events.clear()
    answers = _answers_file(tmp_path, {"check": ANSWERS})
    result = _invoke(["run", "--resume", parked["run_id"], "--review-answers", answers, "--json"])
    assert result.exit_code == 0, result.output
    payload = _payload(result)
    assert payload["run_status"] == "completed"
    assert payload["response_data"] == ANSWERS
    assert payload["run_id"] != parked["run_id"]
    assert events == ["review_resumed"]
    checkpoint = json.loads(Path(parked["checkpoint_path"]).read_text(encoding=UTF8))
    assert checkpoint["status"] == "resumed"
    assert checkpoint["resumed_by"] == payload["run_id"]


def test_resume_run_is_a_deterministic_replay_and_refuses_a_second_resume(review, tmp_path):
    parked = _park(review, tmp_path)
    opts = ReviewOptions(answers={"check": ANSWERS})
    result = asyncio.run(resume_run(parked["run_id"], review_options=opts))
    assert result.status == "completed"
    assert result.response_data == ANSWERS
    with pytest.raises(ReviewCheckpointError, match="not pending"):
        asyncio.run(resume_run(parked["run_id"], review_options=ReviewOptions()))


def test_resume_that_still_has_no_answer_parks_again(review, tmp_path):
    parked = _park(review, tmp_path)
    opts = ReviewOptions(answers={})
    result = asyncio.run(resume_run(parked["run_id"], review_options=opts))
    assert result.status == "pending_review"
    # The original checkpoint is not marked resumed by a run that parked again.
    assert json.loads(Path(parked["checkpoint_path"]).read_text(encoding=UTF8))["status"] == (
        "pending"
    )


@pytest.mark.parametrize("run_id", ["", ".", "..", "a/b", "a\\b", "c:x"])
def test_a_bad_run_id_is_refused(tmp_path, run_id):
    with pytest.raises(ReviewCheckpointError):
        checkpoint_path(tmp_path, run_id)


def test_an_unknown_run_is_refused(tmp_path):
    with pytest.raises(ReviewCheckpointError, match="no review checkpoint"):
        read_checkpoint(tmp_path, "nope")


def test_cli_resume_of_an_unknown_run_fails_cleanly(review):
    result = _invoke(["run", "--resume", "nope"])
    assert result.exit_code != 0
    assert "no review checkpoint" in result.output


# -- responders ------------------------------------------------------------------


def test_a_file_answer_that_fails_the_survey_is_refused(review, tmp_path):
    answers = _answers_file(tmp_path, {"check": {"approved": "yes"}})
    result = _run(review, "--review-answers", answers)
    assert result.exit_code != 0
    assert "answers refused" in result.output


def test_the_interactive_responder_answers_before_auto(review, monkeypatch):
    monkeypatch.setattr(_review, "_prompt_answers", lambda name, survey: dict(ANSWERS))
    result = _run(review, "--interactive-review")
    assert result.exit_code == 0, result.output
    payload = _payload(result)
    assert payload["response_data"] == ANSWERS
    assert [r["responder"] for r in payload["reviews"]] == ["interactive"]


def test_an_invalid_review_mode_option_is_refused(review):
    result = _run(review, "--review-mode", "later")
    assert result.exit_code != 0


def test_the_review_script_is_never_executed(review):
    (review.parent / "check.py").write_text("raise SystemExit('executed')\n", encoding=UTF8)
    result = _run(review)
    assert result.exit_code == 0, result.output


# -- settings precedence ---------------------------------------------------------


def test_settings_resolve_run_option_then_node_then_manifest_with_no_default_mode():
    run, node, manifest = (
        {"review_mode": "continue"},
        {"review_mode": "pause"},
        {"review_mode": "stop"},
    )
    assert resolve_review_settings(run, node, manifest)["review_mode"] == "continue"
    assert resolve_review_settings({}, node, manifest)["review_mode"] == "pause"
    assert resolve_review_settings({}, {}, manifest)["review_mode"] == "stop"
    default = resolve_review_settings({}, {}, {})
    assert default["review_mode"] is None
    assert default["pause_timeout_minutes"] == 15
    assert default["reviewer"]["assignee_user_sub"] == LOCAL_USER


def test_the_run_option_overrides_the_manifest_mode(review, events):
    result = _run(review, "--review-mode", "continue")  # the manifest says stop
    assert result.exit_code == 0, result.output
    assert set(_payload(result)["response_data"]) == CONTINUE_RESPONSE_KEYS
    assert events == ["review_created_continuing"]


def test_a_configured_reviewer_is_recorded(review):
    _set_mode(
        review,
        "stop",
        review_assignment={"assignment_type": "GROUP", "assignee_group_id": "editors"},
    )
    result = _run(review)
    assert result.exit_code == 0, result.output
    reviewer = _payload(result)["reviews"][0]["reviewer"]
    assert reviewer["assignment_type"] == "GROUP"
    assert reviewer["assignee_group_id"] == "editors"
