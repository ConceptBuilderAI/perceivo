"""``perceivo run --json`` reports the END outcome and error-key nodes.

* ``terminal_failed`` / ``terminal_failure_reason``: an END that returns
  ``EndOutput(failed=True)`` completes the run, so ``success`` stays true at
  platform parity, but the JSON must still say the run reported failure.
* ``response_error`` / ``response_error_nodes``: a node whose response_data has a
  truthy ``error`` is not a failure on the platform, so success is unchanged, but
  the run prints a warning line (stderr) and flags it in the JSON. A falsy
  ``error`` (None, "", {}, []) is a component's success shape: no flag, INFO only.
"""

from __future__ import annotations

import json

import pytest

from perceivo._cli.run_cmd import RESULT_NODE, _emit, _result_dict
from perceivo.runner.types import ExecutionResult, NodeTrace, has_response_error


def _result(**kw) -> ExecutionResult:
    return ExecutionResult(
        success=True,
        response_data=kw.pop("response_data", {"answer": "x"}),
        trace=kw.pop(
            "trace",
            [
                NodeTrace(node="Start", component_type="START", output_keys=["q"]),
                NodeTrace(
                    node="Fetch",
                    component_type="TOOL",
                    output_keys=["error", "hits"],
                    response_error=True,
                ),
            ],
        ),
        **kw,
    )


def test_terminal_failure_is_in_the_json():
    payload = _result_dict(
        _result(terminal_failed=True, terminal_failure_reason="END rejected the run")
    )
    assert payload["success"] is True
    assert payload["terminal_failed"] is True
    assert payload["terminal_failure_reason"] == "END rejected the run"


def test_a_clean_end_reports_no_terminal_failure():
    payload = _result_dict(_result(trace=[]))
    assert payload["terminal_failed"] is False
    assert payload["terminal_failure_reason"] is None
    assert payload["response_error"] is False
    assert payload["response_error_nodes"] == []


def test_error_key_nodes_are_flagged_and_success_is_unchanged():
    payload = _result_dict(_result(response_data={"error": "boom"}))
    assert payload["success"] is True and payload["status"] == "PASS"
    assert payload["response_error"] is True
    assert payload["response_error_nodes"] == ["Fetch", RESULT_NODE]


def test_the_warning_line_goes_to_stderr_and_json_stays_parseable(capsys):
    _emit(_result(), as_json=True)
    out, err = capsys.readouterr()
    assert json.loads(out)["response_error_nodes"] == ["Fetch"]
    assert "WARNING: response_data has a non-empty 'error' value from: Fetch" in err


def test_no_warning_without_an_error_key(capsys):
    _emit(_result(trace=[]), as_json=False)
    _, err = capsys.readouterr()
    assert "'error'" not in err


@pytest.mark.parametrize("value", [None, "", {}, []])
def test_a_falsy_error_value_is_not_an_error(value, capsys):
    result = _result(
        response_data={"answer": "x", "error": value},
        trace=[NodeTrace(node="Fetch", component_type="TOOL", output_keys=["error", "hits"])],
    )
    payload = _result_dict(result)
    assert payload["response_error"] is False
    assert payload["response_error_nodes"] == []
    _emit(result, as_json=True)
    _, err = capsys.readouterr()
    assert "WARNING" not in err
    assert "INFO: response_data has an empty 'error' value (not an error) from: Fetch" in err


@pytest.mark.parametrize("value", [None, "", {}, []])
def test_has_response_error_ignores_falsy_values(value):
    assert has_response_error({"error": value}) is False


@pytest.mark.parametrize("value", ["boom", {"code": 500}, ["bad"]])
def test_a_truthy_error_string_or_dict_is_an_error(value):
    assert has_response_error({"error": value}) is True
    payload = _result_dict(_result(response_data={"error": value}, trace=[]))
    assert payload["response_error"] is True
    assert payload["response_error_nodes"] == [RESULT_NODE]


def test_the_executor_trace_flags_only_a_truthy_error():
    from perceivo.runner.types import NodeTrace as NT

    assert NT(node="n", component_type="TOOL", response_error=True).to_dict()["response_error"]
    assert not NT(node="n", component_type="TOOL").to_dict()["response_error"]


@pytest.mark.parametrize(("value", "flagged"), [("None", False), ("''", False), ("'boom'", True)])
def test_a_real_run_flags_only_a_truthy_node_error(tmp_path, value, flagged):
    from pathlib import Path

    from click.testing import CliRunner

    from perceivo._cli import main as perceivo_cli
    from tests.unit.test_bundle_project import _bundle

    bundle = _bundle()
    bundle["components"]["c_start"]["script"] = (
        "import perceivo\n@perceivo.start\nasync def start(i):\n"
        f"    return perceivo.primitives.StartOutput(artifact=i.artifact, "
        f"response_data={{'answer': 'x', 'error': {value}}})\n"
    )
    source = tmp_path / "bundle.json"
    source.write_text(json.dumps(bundle), encoding="utf-8")
    runner = CliRunner()
    imported = runner.invoke(
        perceivo_cli, ["import-bundle", str(source), "--output", str(tmp_path / "o")]
    )
    assert imported.exit_code == 0, imported.output
    project = Path(imported.stdout.strip().splitlines()[-1])
    ran = runner.invoke(perceivo_cli, ["run", "orchestration", str(project), "--json"])
    payload = json.JSONDecoder().raw_decode(ran.stdout[ran.stdout.index("{") :])[0]
    start = next(t for t in payload["trace"] if t["node"] in ("start", "Start"))
    assert start["response_error"] is flagged
    assert ("Start" in payload["response_error_nodes"]) is flagged


def test_blocked_calls_are_not_counted_as_real_calls():
    calls = [
        {"service": "llm", "operation": "http:anthropic", "mode": "mock"},
        {"service": "http", "operation": "GET api.example.org", "mode": "blocked"},
        {"service": "http", "operation": "GET api.example.org", "mode": "blocked"},
        {"service": "http", "operation": "GET other.example.org", "mode": "real"},
    ]
    payload = _result_dict(_result(trace=[], mock_calls=calls))
    assert payload["mock_call_count"] == 1
    assert payload["blocked_call_count"] == 2
    assert payload["real_call_count"] == 1
