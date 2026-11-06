"""The bundle connectivity check exempts exactly what the platform's importer does.

Each project below imports on the platform, so ``perceivo validate
orchestration`` must pass it. The exemptions come from the same derivation the
file-level check uses (``_ports._unwired_exempt_nodes``), so a mainflow target
named by any of its three spellings, and any port on a hidden
(``is_agent_tool_internal``) node, is exempt. Each must-pass case has a control
that differs only in the property under test and must fail, so a check that
exempted everything would not pass here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import CliRunner

import perceivo.orchestration as orch_api
from perceivo._bundle.orchestration import orchestration_to_bundle
from perceivo._cli import main as perceivo_cli
from perceivo.validator import validate_orchestration
from perceivo.validator._orchestration._bundle_connections import unconnected_port_checks


def _scaffold(tmp_path: Path, name: str) -> Path:
    result = CliRunner().invoke(
        perceivo_cli, ["new", "orchestration", name, "--dir", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    return tmp_path / name


def _load(path: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded


def _save(path: Path, data: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _unconnected(project: Path) -> list[str]:
    return [c.message for c in unconnected_port_checks(orchestration_to_bundle(project))]


def _config_hop(tmp_path: Path, name: str, config: dict[str, Any]) -> Path:
    """The scaffold in the platform's own shape: the AGENT has no OUT port, its
    contract is on IN, and its hop to END is carried by *config* alone, so END's
    IN port is unwired and exempt only if the check reads *config*."""
    project = _scaffold(tmp_path, name)
    manifest = _load(project / "agent.yaml")
    # The scaffold's AGENT manifest is already in that shape; only the graph's
    # OUT port is removed here.
    assert "output_ports" not in manifest and manifest["input_ports"][0]["response_data"]
    graph = _load(project / "orchestration.yaml")
    graph["ports"] = [p for p in graph["ports"] if p["id"] != "virtual_node_agent_out"]
    graph["edges"] = [e for e in graph["edges"] if e["source_port_id"] != "virtual_node_agent_out"]
    agent = next(n for n in graph["nodes"] if n["id"] == "node_agent")
    agent["config"] = config
    _save(project / "orchestration.yaml", graph)
    return project


@pytest.mark.parametrize(
    "config",
    [
        pytest.param({"mainflow_target_node_ref": "node_end"}, id="ref"),
        pytest.param({"mainflow_target_node_index": 2}, id="index"),
        pytest.param({"mainflow_target_node_index": "2"}, id="index-as-string"),
        pytest.param({"mainflow_target_node_id": "node_end"}, id="id-raw"),
    ],
)
def test_every_mainflow_target_spelling_exempts_the_target(
    tmp_path: Path, config: dict[str, Any]
) -> None:
    project = _config_hop(tmp_path, "hop", config)
    assert _unconnected(project) == []
    report = validate_orchestration(project, validate_scripts=False)
    assert report.valid, [c.message for c in report.errors]


def _import_index_hop(tmp_path: Path, value: Any) -> tuple[Path, dict[str, Any]]:
    """Export the config-hop scaffold, rewrite the AGENT's hop as a node index
    (the spelling the web builder's create bundle carries), and import it."""
    exported = orchestration_to_bundle(
        _config_hop(tmp_path / "src", "hop", {"mainflow_target_node_ref": "node_end"})
    )
    assert [n["local_id"] for n in exported["nodes"]] == ["node_start", "node_agent", "node_end"]
    agent = next(n for n in exported["nodes"] if n["local_id"] == "node_agent")
    agent["config"] = {"mainflow_target_node_index": value}
    project = Path(orch_api.load_bundle(exported, str(tmp_path / "imported")))
    return project, _load(project / "orchestration.yaml")


@pytest.mark.parametrize("value", [2, "2"], ids=["index", "index-as-string"])
def test_an_imported_index_hop_names_the_node_at_that_position(tmp_path: Path, value: Any) -> None:
    """The node ids are not ``node_N``, so only a positional read reaches END."""
    project, graph = _import_index_hop(tmp_path, value)
    owner = {p["id"]: p["node_id"] for p in graph["ports"]}
    hops = {
        (owner[e["source_port_id"]], owner[e["target_port_id"]])
        for e in graph["edges"]
        if e.get("kind") == "MAINFLOW"
    }
    assert ("node_agent", "node_end") in hops
    report = validate_orchestration(project, validate_scripts=False)
    assert report.valid, [c.message for c in report.errors]


def test_an_imported_index_hop_out_of_range_stays_dangling(tmp_path: Path) -> None:
    """An index past the node list names no node: nothing is invented for it."""
    project, graph = _import_index_hop(tmp_path, 9)
    node_ids = {n["id"] for n in graph["nodes"]}
    assert {p["node_id"] for p in graph["ports"]} <= node_ids
    owner = {p["id"]: p["node_id"] for p in graph["ports"]}
    assert not [
        e
        for e in graph["edges"]
        if e.get("kind") == "MAINFLOW" and owner.get(e["source_port_id"]) == "node_agent"
    ]
    report = validate_orchestration(project, validate_scripts=False)
    assert not report.valid
    assert "VAL-PORT-MODE-002" in {c.id for c in report.errors}


def _chain(tmp_path: Path, name: str, hop: dict[str, Any]) -> Path:
    """start -> agent, then agent -> agent2 by *hop*, then agent2 -> end by ref.

    agent2 is not an END, so nothing on the platform repairs its IN port: it is
    exempt only if *hop* names it. (An unwired END IN port is repaired on import
    whatever the hop says, so END cannot serve as the control.)
    """
    project = _config_hop(tmp_path, name, hop)
    graph = _load(project / "orchestration.yaml")
    graph["nodes"].insert(
        2,
        {
            "id": "node_agent2",
            "name": "agent2",
            "component_type": "AGENT",
            "script": "agent.py",
            "manifest": "agent.yaml",
            "config": {"mainflow_target_node_ref": "node_end"},
        },
    )
    graph["ports"].append(
        {
            "id": "port_node_agent2_input",
            "node_id": "node_agent2",
            "name": "input",
            "port_type": "in",
            "direction": "in",
        }
    )
    _save(project / "orchestration.yaml", graph)
    return project


@pytest.mark.parametrize(
    "hop",
    [
        pytest.param({"mainflow_target_node_ref": "node_agent2"}, id="ref"),
        pytest.param({"mainflow_target_node_index": 2}, id="index"),
    ],
)
def test_a_hop_naming_a_mid_chain_node_exempts_it(tmp_path: Path, hop: dict[str, Any]) -> None:
    assert _unconnected(_chain(tmp_path, "chain", hop)) == []


@pytest.mark.parametrize(
    "hop",
    [
        pytest.param({"mainflow_target_node_index": 0}, id="index-names-another-node"),
        pytest.param({}, id="no-hop"),
    ],
)
def test_a_hop_that_does_not_name_the_node_exempts_nothing(
    tmp_path: Path, hop: dict[str, Any]
) -> None:
    messages = _unconnected(_chain(tmp_path, "chain", hop))
    assert any(m.startswith("Port 'input' on node 'agent2'") for m in messages), messages


def _with_helper(tmp_path: Path, name: str, config: dict[str, Any]) -> Path:
    """The scaffold plus a fifth node whose IN port row no edge wires."""
    project = _scaffold(tmp_path, name)
    graph = _load(project / "orchestration.yaml")
    graph["nodes"].append(
        {
            "id": "node_helper",
            "name": "helper",
            "component_type": "AGENT",
            "script": "agent.py",
            "manifest": "agent.yaml",
            "config": config,
        }
    )
    graph["ports"].append(
        {
            "id": "port_node_helper_input",
            "node_id": "node_helper",
            "name": "input",
            "port_type": "in",
            "direction": "in",
        }
    )
    _save(project / "orchestration.yaml", graph)
    return project


def test_every_port_on_a_hidden_node_is_exempt(tmp_path: Path) -> None:
    project = _with_helper(tmp_path, "hidden", {"is_agent_tool_internal": True})
    assert _unconnected(project) == []


def test_the_same_node_not_hidden_is_reported(tmp_path: Path) -> None:
    messages = _unconnected(_with_helper(tmp_path, "visible", {}))
    assert any(m.startswith("Port 'input' on node 'helper'") for m in messages), messages


# ---------------------------------------------------------------------------
# Conflicting response contracts on a mainflow node
# ---------------------------------------------------------------------------


def _out_port(response_data: dict[str, Any]) -> dict[str, Any]:
    """The OUT port the scaffold's AGENT declared before its contract moved to IN."""
    return {
        "port_name": "output",
        "port_type": "out",
        "artifact_type_input": "json",
        "artifact_type_output": "json",
        "response_data": response_data,
    }


@pytest.mark.parametrize("narrower_in", [False, True], ids=["agreeing", "conflicting"])
def test_declared_agent_out_port_is_not_folded_into_in(tmp_path: Path, narrower_in: bool) -> None:
    """Wiring rule: an AGENT has no declared out port.

    The writer used to fold such a port's response contract into the in port and
    drop the port. That path is gone: the port reaches the bundle as written, and
    the local check refuses it as an illegal port type for the category.
    """
    project = _scaffold(tmp_path, "declared")
    manifest = _load(project / "agent.yaml")
    manifest["output_ports"] = [_out_port(manifest["input_ports"][0]["response_data"])]
    if narrower_in:
        manifest["input_ports"][0]["response_data"] = {
            "answer": {"type": "string", "description": "The agent's answer."}
        }
    _save(project / "agent.yaml", manifest)

    report = validate_orchestration(project, validate_scripts=False)
    messages = [c.message for c in report.errors]
    assert not report.valid
    assert any("AGENT allows" in m or "AGENT requires 0 'out' ports" in m for m in messages), (
        messages
    )
    bundle = orchestration_to_bundle(project)
    agent_ports = [
        port
        for component in bundle["components"].values()
        if component.get("category") == "AGENT"
        for port in component["ports"]
    ]
    assert "out" in {str(p.get("port_type") or "").lower() for p in agent_ports}, agent_ports
