"""An ADAPTER is a chain step, never a call target.

Rule of 2026-10-28: a component an FSM calls is a TOOL, so an ADAPTER
is no longer the target of an INVOKE edge from an FSM, a TOOL or an
ORCHESTRATION. Each refusal below has a control that differs only in the edge:
the same pair joined by a Pass-through hop, which the connection matrix does not
judge, stays valid. So a matrix that refused every ADAPTER would not pass here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from perceivo.validator._orchestration._constants import ALLOWED_CONNECTIONS
from perceivo.validator._orchestration._main import validate_graph

LIBRARY = Path(__file__).resolve().parents[2] / "perceivo" / "templates" / "_library"

#: The port each caller type calls through.
_CALL_PORT = {"FSM": "state", "TOOL": "tool", "ORCHESTRATION": "in"}


def _conn_errors(
    nodes: list[dict[str, Any]], ports: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> list[str]:
    report = validate_graph(nodes=nodes, edges=edges, ports=ports)
    return [c.message for c in report.errors if c.id.startswith("ORCH-CONN")]


def _pair(source_type: str, kind: str) -> list[str]:
    """``source_type`` -> ADAPTER over one edge of *kind*."""
    if kind == "INVOKE":
        source_port: dict[str, Any] = {
            "id": "x_call",
            "node_id": "x",
            "port_type": _CALL_PORT[source_type],
        }
    else:
        source_port = {"id": "x_call", "node_id": "x", "port_type": "out", "virtual": True}
    nodes = [
        {"id": "x", "component_type": source_type},
        {"id": "d", "component_type": "ADAPTER"},
    ]
    ports = [source_port, {"id": "d_in", "node_id": "d", "port_type": "in"}]
    edges = [{"source_port_id": "x_call", "target_port_id": "d_in", "kind": kind}]
    return _conn_errors(nodes, ports, edges)


@pytest.mark.parametrize("caller", ["FSM", "TOOL", "ORCHESTRATION"])
def test_no_caller_may_invoke_an_adapter(caller: str) -> None:
    assert _pair(caller, "INVOKE") == [f"{caller} cannot connect to ADAPTER."]


@pytest.mark.parametrize("caller", ["FSM", "TOOL"])
def test_a_pass_through_hop_into_an_adapter_stays_valid(caller: str) -> None:
    assert _pair(caller, "MAINFLOW") == []


@pytest.mark.parametrize("caller", ["FSM", "TOOL", "ORCHESTRATION"])
def test_the_same_caller_may_still_invoke_a_tool(caller: str) -> None:
    assert "TOOL" in ALLOWED_CONNECTIONS[caller]


def test_only_start_reaches_an_adapter() -> None:
    """START's declared out port meets the matrix, so START -> ADAPTER must stay."""
    sources = {src for src, targets in ALLOWED_CONNECTIONS.items() if "ADAPTER" in targets}
    assert sources == {"START"}
    nodes = [
        {"id": "s", "component_type": "START"},
        {"id": "d", "component_type": "ADAPTER"},
    ]
    ports = [
        {"id": "s_out", "node_id": "s", "port_type": "out"},
        {"id": "d_in", "node_id": "d", "port_type": "in"},
    ]
    edges = [{"source_port_id": "s_out", "target_port_id": "d_in", "kind": "MAINFLOW"}]
    assert _conn_errors(nodes, ports, edges) == []


def _invoked_categories(bundle: dict[str, Any]) -> list[tuple[str, str]]:
    """``(source, target)`` component categories of every INVOKE edge in *bundle*."""
    nodes = {n["local_id"]: n for n in bundle["nodes"]}
    ports = bundle["ports"]

    def category(port_index: int) -> str:
        node = nodes[ports[port_index]["node_ref"]]
        return str(bundle["components"][node["component_ref"]]["category"])

    return [
        (category(e["source_port_index"]), category(e["target_port_index"]))
        for e in bundle["edges"]
        if e["edge_kind"] == "INVOKE"
    ]


@pytest.mark.parametrize(
    "path", sorted(LIBRARY.glob("*.cborchestration.json")), ids=lambda p: p.name.split(".")[0]
)
def test_no_library_template_invokes_an_adapter(path: Path) -> None:
    calls = _invoked_categories(json.loads(path.read_text(encoding="utf-8")))
    assert calls, "every library orchestration calls at least one component"
    assert [pair for pair in calls if pair[1] == "ADAPTER"] == []
