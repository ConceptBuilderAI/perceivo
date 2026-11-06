"""``perceivo run`` takes the run's input artifact (text, JSON, a file or an array)."""

import json
import re
from unittest.mock import AsyncMock, patch

import click
import pytest
from click.testing import CliRunner

from perceivo._cli import main as perceivo_cli
from perceivo._cli._run_artifact import build_input_artifact
from perceivo.runner.types import ExecutionResult
from perceivo.types.artifact import Artifact, ArtifactType

from .fixtures_runner_coverage import _AGENT, _MANIFEST
from .test_runner_orchestration_coverage import _build_linear

# A START that hands on the artifact the run was given.
_START_PASSES_ARTIFACT = """
class StartC:
    async def start(self, inp):
        from perceivo.primitives import StartOutput
        return StartOutput(artifact=inp.artifact, response_data={})
ENTRY_CLASS = "StartC"
"""


@pytest.fixture
def runner():
    return CliRunner()


def _agent(tmp_path):
    script = tmp_path / "a.py"
    script.write_text(_AGENT, encoding="utf-8")
    (tmp_path / "a.yaml").write_text(_MANIFEST, encoding="utf-8")
    return str(script)


def test_component_input_text_reaches_the_component(runner, tmp_path):
    result = runner.invoke(
        perceivo_cli,
        ["run", "component", _agent(tmp_path), "--type", "AGENT", "--input-text", "Once upon"],
    )
    assert result.exit_code == 0, result.output
    assert "Once upon+agent" in result.output


def test_component_input_text_file_reaches_the_component(runner, tmp_path):
    opening = tmp_path / "input.txt"
    opening.write_text("It was a dark night", encoding="utf-8")
    result = runner.invoke(
        perceivo_cli,
        [
            "run",
            "component",
            _agent(tmp_path),
            "--type",
            "AGENT",
            "--input-text-file",
            str(opening),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "It was a dark night+agent" in result.output


def test_orchestration_input_text_reaches_the_flow(runner, tmp_path):
    project = _build_linear(tmp_path, start=_START_PASSES_ARTIFACT)
    result = runner.invoke(
        perceivo_cli, ["run", "orchestration", str(project), "--input-text", "Once"]
    )
    assert result.exit_code == 0, result.output
    assert "Once+agent" in result.output


@pytest.mark.parametrize("command", ["component", "orchestration"])
def test_input_without_artifact_flags_passes_no_artifact(runner, tmp_path, command):
    target = _agent(tmp_path) if command == "component" else str(_build_linear(tmp_path))
    extra = ["--type", "AGENT"] if command == "component" else []
    name = "run_component" if command == "component" else "run_orchestration"
    fake = AsyncMock(return_value=ExecutionResult(success=True))
    with patch(f"perceivo.runner.{name}", new=fake):
        result = runner.invoke(
            perceivo_cli, ["run", command, target, *extra, "--input", '{"q": 1}']
        )
    assert result.exit_code == 0, result.output
    kwargs = fake.call_args.kwargs
    assert kwargs["input_data"] == {"q": 1}
    assert kwargs["input_artifact"] is None


@pytest.mark.parametrize("command", ["component", "orchestration"])
def test_input_and_artifact_are_both_passed(runner, tmp_path, command):
    target = _agent(tmp_path) if command == "component" else str(_build_linear(tmp_path))
    extra = ["--type", "AGENT"] if command == "component" else []
    name = "run_component" if command == "component" else "run_orchestration"
    fake = AsyncMock(return_value=ExecutionResult(success=True))
    with patch(f"perceivo.runner.{name}", new=fake):
        result = runner.invoke(
            perceivo_cli,
            ["run", command, target, *extra, "--input", '{"q": 1}', "--input-json", "[1, 2]"],
        )
    assert result.exit_code == 0, result.output
    kwargs = fake.call_args.kwargs
    assert kwargs["input_data"] == {"q": 1}
    assert kwargs["input_artifact"].type is ArtifactType.JSON
    assert kwargs["input_artifact"].data == [1, 2]


def test_two_artifact_flags_are_refused(runner, tmp_path):
    result = runner.invoke(
        perceivo_cli,
        [
            "run",
            "component",
            _agent(tmp_path),
            "--type",
            "AGENT",
            "--input-text",
            "a",
            "--input-json",
            "{}",
        ],
    )
    assert result.exit_code == 2
    assert "Give one input artifact, not 2: --input-text, --input-json." in result.output


def test_no_flags_is_no_artifact():
    assert build_input_artifact() is None


def test_text_defaults_to_text_plain():
    art = build_input_artifact(input_text="")
    assert (art.type, art.data, art.mime_type) == (ArtifactType.TEXT, "", "text/plain")


def test_json_artifact_from_string_and_file(tmp_path):
    art = build_input_artifact(input_json_artifact='{"k": [1]}')
    assert (art.type, art.data, art.mime_type) == (
        ArtifactType.JSON,
        {"k": [1]},
        "application/json",
    )
    path = tmp_path / "a.json"
    path.write_text('"just a string"', encoding="utf-8")
    assert build_input_artifact(input_json_artifact_file=str(path)).data == "just a string"


def test_file_artifact_carries_bytes_name_and_guessed_mime(tmp_path):
    path = tmp_path / "report.pdf"
    path.write_bytes(b"%PDF-1.7\x00\xff")
    art = build_input_artifact(input_artifact_file=str(path))
    assert art.type is ArtifactType.FILE
    assert art.data == b"%PDF-1.7\x00\xff"
    assert (art.file_name, art.mime_type) == ("report.pdf", "application/pdf")


def test_file_artifact_unknown_extension_and_mime_override(tmp_path):
    path = tmp_path / "blob.zzunknown"
    path.write_bytes(b"x")
    assert build_input_artifact(input_artifact_file=str(path)).mime_type == (
        "application/octet-stream"
    )
    art = build_input_artifact(input_artifact_file=str(path), input_mime="image/png")
    assert art.mime_type == "image/png"


def test_mime_without_an_artifact_is_refused():
    with pytest.raises(click.UsageError, match="--input-mime needs an input artifact"):
        build_input_artifact(input_mime="text/plain")


def test_input_array_builds_an_array_artifact():
    items = [
        {"type": "text", "content": "two"},
        {"type": "json", "content": '{"three": 3}'},
        {"type": "file", "content": "aGk=", "file_name": "hi.txt"},
    ]
    art = build_input_artifact(input_array=json.dumps(items))
    assert art.type == ArtifactType.ARRAY
    assert art.data == [
        {"type": "text", "data": "two", "mime_type": "text/plain", "file_name": None},
        {"type": "json", "data": {"three": 3}, "mime_type": "application/json", "file_name": None},
        {
            "type": "file",
            "data": "aGk=",
            "mime_type": "application/octet-stream",
            "file_name": "hi.txt",
        },
    ]
    assert art.mime_type == "application/json"
    assert build_input_artifact(input_array="[]").data == []


def test_input_array_refuses_bad_json_and_non_arrays():
    with pytest.raises(click.BadParameter, match="not JSON") as info:
        build_input_artifact(input_array="[1,")
    assert info.value.param_hint == "--input-array"
    with pytest.raises(click.BadParameter, match="not a JSON array"):
        build_input_artifact(input_array='{"a": 1}')


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([1], "array element 0 must be an object"),
        ([{"content": "x"}], "array element 0: missing artifact type"),
        (
            [{"type": "text", "content": "a"}, {"type": "image"}],
            "array element 1: unknown artifact type 'image'",
        ),
        ([{"type": "array", "content": []}], "array element 0: unknown artifact type 'array'"),
        ([{"type": "optional(text)"}], "array element 0: unknown artifact type"),
        ([{"type": "json", "content": "{nope SECRET"}], "array element 0: invalid json"),
    ],
)
def test_input_array_refuses_elements_the_platform_refuses(items, message):
    with pytest.raises(click.BadParameter, match=re.escape(message)) as info:
        build_input_artifact(input_array=json.dumps(items))
    assert info.value.param_hint == "--input-array"
    assert "SECRET" not in str(info.value.message)


def test_input_array_counts_as_one_of_the_artifact_options():
    with pytest.raises(click.UsageError, match="not 2: --input-text, --input-array"):
        build_input_artifact(input_text="x", input_array="[]")


def test_artifact_accepts_array_by_name():
    art = Artifact(type="array", data=["a", "b"])
    assert art.type is ArtifactType.ARRAY
    assert art["type"] == "array"
    assert art.get("data") == ["a", "b"]


def test_bad_json_names_the_flag():
    with pytest.raises(click.BadParameter, match="not JSON") as info:
        build_input_artifact(input_json_artifact="{nope")
    assert info.value.param_hint == "--input-json"


def test_unreadable_and_non_utf8_files_name_the_flag(tmp_path):
    with pytest.raises(click.BadParameter, match="cannot read") as info:
        build_input_artifact(input_artifact_file=str(tmp_path / "missing.bin"))
    assert info.value.param_hint == "--input-artifact-file"
    path = tmp_path / "latin1.txt"
    path.write_bytes(b"caf\xe9")
    with pytest.raises(click.BadParameter, match="not UTF-8 text") as info:
        build_input_artifact(input_text_file=str(path))
    assert info.value.param_hint == "--input-text-file"


def test_an_array_element_is_shaped_as_the_platform_hands_it_over():
    """The rules of ``array_artifacts._element`` in the orchestration service."""
    items = [
        {"type": " JSON ", "data": {"a": 1}, "mime_type": "ignored/type"},
        {"type": "json", "data": '{"kept": "as a string"}', "content": "{nope"},
        {"type": "json", "content": {"already": "decoded"}},
        {"type": "text", "data": "", "content": "unused"},
        {"type": "text", "data": None, "content": "fallback"},
        {"type": "text"},
    ]
    mime = {"text": "text/plain", "json": "application/json"}
    expected = [
        ("json", {"a": 1}),
        ("json", '{"kept": "as a string"}'),
        ("json", {"already": "decoded"}),
        ("text", ""),
        ("text", "fallback"),
        ("text", None),
    ]
    assert build_input_artifact(input_array=json.dumps(items)).data == [
        {"type": kind, "data": data, "mime_type": mime[kind], "file_name": None}
        for kind, data in expected
    ]
