"""A legacy IN-sourced chain hop loads and publishes; a raw one is refused.

An old project chained an AGENT on with a MAINFLOW edge out of the AGENT's IN
port. The loader and the bundle writer rewrite that edge to a hop from the
node's ``virtual`` out, so the project still validates and publishes as a config
hop. A graph handed to the validator directly, and a TOOL in any project, get no
such rewrite: their IN-sourced edge is refused, as the platform refuses it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from click.testing import CliRunner

from perceivo._bundle._legacy_mainflow import rewrite_legacy_in_sourced_hops
from perceivo._bundle.orchestration import orchestration_to_bundle
from perceivo._cli import main as perceivo_cli
from perceivo.orchestration._builder._bundle_mainflow import _mainflow_port
from perceivo.validator import validate_orchestration
from perceivo.validator._orchestration._main import validate_graph


def _legacy_project(tmp_path: Path) -> Path:
    """The scaffolded chain, with the AGENT's hop drawn out of its IN port."""
    result = CliRunner().invoke(
        perceivo_cli, ["new", "orchestration", "proj", "--dir", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    project = tmp_path / "proj"
    orch_file = project / "orchestration.yaml"
    data = yaml.safe_load(orch_file.read_text(encoding="utf-8"))
    for node in data["nodes"]:
        node.pop("config", None)
    data["ports"] = [p for p in data["ports"] if not p.get("virtual")]
    for edge in data["edges"]:
        if edge["source_port_id"] == "virtual_node_agent_out":
            edge["source_port_id"] = "port_node_agent_input"
    orch_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return project


def _errors(report: Any) -> list[str]:
    return [f"[{c.id}] {c.message}" for c in report.checks if c.severity == "error"]


def test_an_old_project_with_an_in_sourced_hop_still_validates(tmp_path: Path) -> None:
    report = validate_orchestration(str(_legacy_project(tmp_path)))
    assert _errors(report) == []


def test_an_old_project_publishes_its_hop_as_config(tmp_path: Path) -> None:
    bundle = orchestration_to_bundle(_legacy_project(tmp_path))
    agent = next(n for n in bundle["nodes"] if n["local_id"] == "node_agent")
    assert (agent.get("config") or {}).get("mainflow_target_node_ref") == "node_end"
    assert len(bundle["edges"]) == 1, bundle["edges"]  # only START -> AGENT


def test_a_raw_in_sourced_hop_is_refused() -> None:
    nodes = [
        {"id": "s", "component_type": "START"},
        {"id": "a", "component_type": "AGENT"},
        {"id": "e", "component_type": "END"},
    ]
    ports = [
        {"id": "s_out", "node_id": "s", "key": "output", "port_type": "out"},
        {"id": "a_in", "node_id": "a", "key": "input", "port_type": "in"},
        {"id": "e_in", "node_id": "e", "key": "input", "port_type": "in"},
    ]
    edges = [
        {"source_port_id": "s_out", "target_port_id": "a_in", "kind": "MAINFLOW"},
        {"source_port_id": "a_in", "target_port_id": "e_in", "kind": "MAINFLOW"},
    ]
    report = validate_graph(nodes=nodes, ports=ports, edges=edges)
    assert any(e.startswith("[ORCH-DIR") for e in _errors(report)), _errors(report)


def test_only_legacy_types_are_rewritten() -> None:
    ports = [
        {"id": "a_in", "node_id": "a", "direction": "IN", "port_type": "in"},
        {"id": "t_in", "node_id": "t", "direction": "in", "port_type": "in"},
        {"id": "e_in", "node_id": "e", "direction": "in", "port_type": "in"},
    ]
    edges = [
        {"source_port_id": "a_in", "target_port_id": "e_in", "kind": "MAINFLOW"},
        {"source_port_id": "t_in", "target_port_id": "e_in", "kind": "MAINFLOW"},
    ]
    types = {"a": "agent", "t": "TOOL", "e": "END"}
    new_ports, new_edges = rewrite_legacy_in_sourced_hops(types, ports, edges)

    assert [e["source_port_id"] for e in new_edges] == ["virtual_a_out", "t_in"]
    assert [p["id"] for p in new_ports if p.get("virtual")] == ["virtual_a_out"]
    assert edges[0]["source_port_id"] == "a_in" and len(ports) == 3


def test_start_cannot_chain_straight_to_end() -> None:
    nodes = [{"id": "s", "component_type": "START"}, {"id": "e", "component_type": "END"}]
    ports = [
        {"id": "s_out", "node_id": "s", "key": "output", "port_type": "out"},
        {"id": "e_in", "node_id": "e", "key": "input", "port_type": "in"},
    ]
    edges = [{"source_port_id": "s_out", "target_port_id": "e_in", "kind": "MAINFLOW"}]
    report = validate_graph(nodes=nodes, ports=ports, edges=edges)
    assert any(e.startswith("[ORCH-CONN") for e in _errors(report)), _errors(report)


def test_a_loaded_hop_targets_the_declared_in_port() -> None:
    """A loaded row spells its direction ``IN``; the hop must still find the real port."""
    ports: list[dict[str, Any]] = [
        {
            "id": "virtual_b_in",
            "node_id": "b",
            "direction": "in",
            "port_type": "in",
            "virtual": True,
        },
        {"id": "b_in", "node_id": "b", "direction": "IN", "port_type": "in"},
    ]
    assert (_mainflow_port(ports, "b", "in") or {}).get("id") == "b_in"
