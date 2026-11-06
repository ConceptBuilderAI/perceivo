"""No edge is silently dropped by the runner or the bundle writer.

Edge kind: an edge whose kind is null, empty or not runnable raises in the compiler and in
the nested-flatten pass instead of being skipped (a skipped START -> ADAPTER edge ran
START -> END). A project file with no ``kind`` key keeps its pre-kind meaning,
MAINFLOW, on load.

Stacked call: an INVOKE edge from an AGENT's declared ``tool`` port is exported whether it
is added before or after the AGENT's chain hop, and the bundle writer raises rather
than dropping a call that uses the Pass-through (virtual) out it does not export.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from perceivo._bundle.component import BundleConfigError
from perceivo._bundle.orchestration import orchestration_to_bundle
from perceivo.orchestration import Orchestration
from perceivo.orchestration._builder._project_io import load
from perceivo.runner.compiler import compile_orchestration, edge_kind_of
from perceivo.types.errors import ConfigurationError


def _adapter_graph(kind_value: object, *, present: bool = True) -> dict:
    edges: list[dict[str, object]] = [
        {"source_port_id": "s_out", "target_port_id": "a_in"},
        {"source_port_id": "a_out", "target_port_id": "e_in"},
    ]
    if present:
        for edge in edges:
            edge["kind"] = kind_value
    return {
        "nodes": [
            {"id": "s", "name": "s", "component_type": "START"},
            {"id": "a", "name": "a", "component_type": "ADAPTER"},
            {"id": "e", "name": "e", "component_type": "END"},
        ],
        "ports": [
            {"id": "s_out", "node_id": "s", "name": "output", "port_type": "out"},
            {"id": "a_in", "node_id": "a", "name": "input", "port_type": "in"},
            {"id": "a_out", "node_id": "a", "name": "output", "port_type": "out"},
            {"id": "e_in", "node_id": "e", "name": "input", "port_type": "in"},
        ],
        "edges": edges,
    }


# --- edge kind -----------------------------------------------------------------


@pytest.mark.parametrize("kind_value", [None, "", "  ", "DATA", "SIDEWAYS"])
def test_compiler_raises_on_null_empty_or_unrunnable_kind(kind_value: object) -> None:
    with pytest.raises(ConfigurationError, match="ORCH-EDGE-KIND"):
        compile_orchestration(_adapter_graph(kind_value))


def test_compiler_runs_every_node_when_kind_is_stated() -> None:
    result = compile_orchestration(_adapter_graph("mainflow"))
    assert result.shells_by_id["s"].mainflow_successors == ["a"]
    assert result.shells_by_id["a"].mainflow_successors == ["e"]


def test_compiler_reads_an_absent_kind_key_as_mainflow() -> None:
    result = compile_orchestration(_adapter_graph(None, present=False))
    assert result.shells_by_id["s"].mainflow_successors == ["a"]
    assert result.shells_by_id["a"].mainflow_successors == ["e"]


@pytest.mark.parametrize("edge", [{"kind": None}, {"edge_kind": ""}, {"kind": "DATA"}])
def test_edge_kind_of_raises(edge: dict) -> None:
    with pytest.raises(ConfigurationError, match="ORCH-EDGE-KIND"):
        edge_kind_of({"source_port_id": "x", "target_port_id": "y", **edge})


def test_edge_kind_of_accepts_both_spellings() -> None:
    assert edge_kind_of({"kind": "invoke"}) == "INVOKE"
    assert edge_kind_of({"edge_kind": "MAINFLOW"}) == "MAINFLOW"
    assert edge_kind_of({}) == "MAINFLOW"


def test_nested_flatten_raises_on_null_kind() -> None:
    from perceivo.runner import _nested

    with pytest.raises(ConfigurationError, match="ORCH-EDGE-KIND"):
        _nested.inline_endpoints(_adapter_graph(None), "child")


def _write_project(directory: Path, edge: dict) -> None:
    (directory / "orchestration.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "p",
                "nodes": [
                    {"id": "s", "name": "s", "component_type": "START"},
                    {"id": "e", "name": "e", "component_type": "END"},
                ],
                "ports": [
                    {"id": "s_out", "node_id": "s", "name": "output", "port_type": "out"},
                    {"id": "e_in", "node_id": "e", "name": "input", "port_type": "in"},
                ],
                "edges": [{"source_port_id": "s_out", "target_port_id": "e_in", **edge}],
            }
        ),
        encoding="utf-8",
    )


def test_load_keeps_a_kindless_legacy_edge_mainflow_through_save(tmp_path: Path) -> None:
    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    _write_project(src, {})
    orch = load(str(src))
    assert [e.kind for e in orch.edges] == ["MAINFLOW"]
    orch.save(str(out))
    saved = yaml.safe_load((out / "orchestration.yaml").read_text(encoding="utf-8"))
    assert [e["kind"] for e in saved["edges"]] == ["MAINFLOW"]


def test_load_keeps_an_explicit_null_kind_for_the_checks_to_refuse(tmp_path: Path) -> None:
    _write_project(tmp_path, {"kind": None})
    assert [e.kind for e in load(str(tmp_path)).edges] == [None]


# --- stacked edge from the phantom port -----------------------------------------


def _agent_fn(input, ext):
    return None


def _sub_fn(input, ext):
    return None


def _stacked(order: str) -> Orchestration:
    orch = Orchestration("p")
    s = orch.add_node("s", "START")
    a = orch.add_node(
        "a", "AGENT", script=_agent_fn, extra_ports=[{"name": "tools", "port_type": "tool"}]
    )
    sub = orch.add_node("sub", "TOOL", script=_sub_fn)
    e = orch.add_node("e", "END")
    orch.add_edge(s, a)
    if order == "mainflow_first":
        orch.add_edge(a, e)
        orch.add_edge(a, sub, source_port="tools", kind="INVOKE")
    else:
        orch.add_edge(a, sub, source_port="tools", kind="INVOKE")
        orch.add_edge(a, e)
    return orch


def _shape(orch: Orchestration) -> tuple:
    a = next(n for n in orch.nodes.values() if n.name == "a")
    ports = sorted((p["name"], bool(p.get("virtual"))) for p in a.ports if p["port_type"] == "out")
    names = {p["id"]: p["name"] for n in orch.nodes.values() for p in n.ports}
    edges = sorted((names[x.source_port_id], names[x.target_port_id], x.kind) for x in orch.edges)
    return ports, edges


@pytest.mark.parametrize("order", ["mainflow_first", "stacked_first"])
def test_stacked_invoke_from_tools_is_exported_in_either_order(order: str, tmp_path: Path) -> None:
    orch = _stacked(order)
    orch.save(str(tmp_path))
    bundle = orchestration_to_bundle(tmp_path)
    kinds = sorted(edge["edge_kind"] for edge in bundle["edges"])
    assert kinds == ["INVOKE", "MAINFLOW"], bundle["edges"]


def test_stacked_edge_graph_is_independent_of_call_order() -> None:
    first, second = _shape(_stacked("mainflow_first")), _shape(_stacked("stacked_first"))
    assert first == second
    ports, _ = first
    assert ports == [("output", True)]


def test_bundle_writer_raises_on_invoke_from_a_virtual_port(tmp_path: Path) -> None:
    orch = _stacked("stacked_first")
    orch.save(str(tmp_path))
    path = tmp_path / "orchestration.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    invoke = next(e for e in data["edges"] if e["kind"] == "INVOKE")
    mainflow_port = next(p for p in data["ports"] if p.get("virtual"))
    invoke["source_port_id"] = mainflow_port["id"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(BundleConfigError, match=r"Pass-through \(virtual\) out port"):
        orchestration_to_bundle(tmp_path)


def test_bundle_writer_raises_on_an_edge_to_an_undeclared_port(tmp_path: Path) -> None:
    _write_project(tmp_path, {"kind": "MAINFLOW"})
    path = tmp_path / "orchestration.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["edges"][0]["target_port_id"] = "port_typo"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(BundleConfigError, match="port_typo"):
        orchestration_to_bundle(tmp_path)


def test_bundle_writer_raises_on_invoke_into_a_virtual_port(tmp_path: Path) -> None:
    orch = _stacked("stacked_first")
    orch.save(str(tmp_path))
    path = tmp_path / "orchestration.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    invoke = next(e for e in data["edges"] if e["kind"] == "INVOKE")
    mainflow_port = next(p for p in data["ports"] if p.get("virtual"))
    invoke["target_port_id"] = mainflow_port["id"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(BundleConfigError, match=r"Pass-through \(virtual\) port"):
        orchestration_to_bundle(tmp_path)
