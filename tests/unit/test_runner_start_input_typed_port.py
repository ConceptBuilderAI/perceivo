"""A START that declares its input on an ``input_ports`` entry typed
``external_in``.

This is the shape of the nested STARTs in the company-policy-chatbot seed
(members 0 and 1, orch_0, platform seed 68bd8bab4c): a Generic Start whose manifest has no
``external_in_port(s)`` and no ``request_data_schema``, only the typed port. The
platform reads that declaration from the port's ``component_ports`` record.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import yaml

from perceivo.runner import run_orchestration
from perceivo.runner._start_input import declared_fields, start_input_error
from perceivo.runner.compiler import compile_project
from tests.unit.test_runner_start_input import _END, _START

UTF8 = "utf-8"

# Verbatim from the seed's members[0]/orchestrations/orch_0 START, less the
# output port's prose.
_SEED_START = """\
extension_type: start
name: Generic Start (Prebuilt)
description: Passthrough start component. Define input contract via Inspector.
input_ports:
- port_name: external_input
  port_type: external_in
  artifact_type_input: json
  artifact_type_output: json
  request_data:
    user_prompt: string - The user's question. The Prompt Shield state screens it and
      blocks the run when it is empty.
output_ports:
- port_name: output
  port_type: out
  artifact_type_input: json
  artifact_type_output: optional(json)
  response_data_contract: dynamic
input_parameters: []
input_prompt: Provide the input data for this orchestration.
"""


def _project(root: Path, manifest_text: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "s.yaml").write_text(manifest_text, encoding=UTF8)
    graph = {
        "nodes": [
            {
                "id": "s",
                "name": "s",
                "component_type": "START",
                "script": "s.py",
                "manifest": "s.yaml",
            },
            {"id": "e", "name": "e", "component_type": "END", "script": "e.py"},
        ],
        "ports": [
            {"id": "s_out", "node_id": "s", "name": "output", "port_type": "out"},
            {"id": "e_in", "node_id": "e", "name": "input", "port_type": "in"},
        ],
        "edges": [{"source_port_id": "s_out", "target_port_id": "e_in", "kind": "MAINFLOW"}],
    }
    (root / "orchestration.yaml").write_text(yaml.safe_dump(graph), encoding=UTF8)
    (root / "s.py").write_text(_START, encoding=UTF8)
    (root / "e.py").write_text(_END, encoding=UTF8)
    return root


def _start(project: Path):
    plan = compile_project(str(project))
    return plan.shells_by_id[plan.start_node_id]


def test_the_seed_nested_start_declares_user_prompt_required(tmp_path):
    fields = declared_fields(_start(_project(tmp_path, _SEED_START)))
    assert set(fields) == {"user_prompt"}
    assert fields["user_prompt"]["required"] is True


def test_a_run_without_the_required_key_fails_before_start(tmp_path):
    project = _project(tmp_path, _SEED_START)
    error = start_input_error(_start(project), {})
    assert error is not None
    assert "missing required key(s) user_prompt" in error
    assert "input_ports[external_in].request_data" in error
    result = asyncio.run(run_orchestration(str(project), input_data={}))
    assert result.success is False
    assert "user_prompt" in str(result.error)


def test_a_run_with_the_required_key_succeeds(tmp_path):
    project = _project(tmp_path, _SEED_START)
    result = asyncio.run(run_orchestration(str(project), input_data={"user_prompt": "hi"}))
    assert result.success, result.error


@pytest.mark.parametrize("port_type", ["in", "out", None])
def test_only_an_external_in_typed_entry_declares(tmp_path, port_type):
    manifest = yaml.safe_load(_SEED_START)
    if port_type is None:
        del manifest["input_ports"][0]["port_type"]
    else:
        manifest["input_ports"][0]["port_type"] = port_type
    project = _project(tmp_path, yaml.safe_dump(manifest))
    assert declared_fields(_start(project)) == {}


def test_external_in_port_still_wins_over_the_typed_entry(tmp_path):
    manifest = yaml.safe_load(_SEED_START)
    manifest["external_in_port"] = {"port_name": "trigger", "request_data": {"query": "string"}}
    project = _project(tmp_path, yaml.safe_dump(manifest))
    assert set(declared_fields(_start(project))) == {"query"}


def test_request_data_schema_still_wins_over_the_typed_entry(tmp_path):
    manifest = yaml.safe_load(_SEED_START)
    manifest["request_data_schema"] = {"query": "string"}
    project = _project(tmp_path, yaml.safe_dump(manifest))
    assert set(declared_fields(_start(project))) == {"query"}
