"""No declared call-group port of an AGENT/TOOL, or exposed one of an ORCHESTRATION, reaches END.

Platform ``VAL-MAINFLOW-OUT-001`` parity and the web canvas rule
``isBidirectionalPortIntoMainflow``: an AGENT or TOOL port of type ``out``,
``tool``, ``review`` or ``agent`` wired into END is refused, whatever the edge
kind (``ORCH-MFOUT``). So is an ORCHESTRATION's exposed port of those types
(keyed ``<inner node id>.<port key>``); its own continuation port and its merged
``orchestration`` port are not exposed ports. The phantom (``virtual``)
continuation and an ``in`` port still reach END. Non-END targets are unchanged,
and the FSM's existing mainflow out-port refusal is unchanged.
"""

from __future__ import annotations

from typing import Any

import pytest

from perceivo.validator._orchestration._main import validate_graph

GraphRows = list[dict[str, Any]]

SOURCES = ("AGENT", "TOOL", "ORCHESTRATION")
REFUSED_PORT_TYPES = ("out", "tool", "review", "agent")
KINDS = ("INVOKE", "DATA", "MAINFLOW", None)
END_TITLE = "Declared port wired into END"


def _graph(source_type: str, port: dict[str, Any], target_type: str, kind: str | None):
    """START -> AGENT -(config hop)-> END, plus node ``n5`` and one edge from *port*."""
    nodes: GraphRows = [
        {"id": "n0", "component_type": "START"},
        {"id": "n1", "component_type": "AGENT", "config": {"mainflow_target_node_ref": "n2"}},
        {"id": "n2", "component_type": "END"},
    ]
    ports: GraphRows = [
        {"id": "s_out", "node_id": "n0", "key": "output", "port_type": "out"},
        {"id": "a_in", "node_id": "n1", "key": "input", "port_type": "in"},
        {"id": "e_in", "node_id": "n2", "key": "input", "port_type": "in"},
    ]
    edges: GraphRows = [{"source_port_id": "s_out", "target_port_id": "a_in", "kind": "MAINFLOW"}]
    if source_type != "AGENT" or port["node_id"] != "n1":
        nodes.append({"id": "n5", "component_type": source_type})
    ports.append(port)
    target_port = "e_in"
    if target_type != "END":
        nodes.append({"id": "n9", "component_type": target_type})
        ports.append({"id": "t_in", "node_id": "n9", "key": "input", "port_type": "in"})
        target_port = "t_in"
    edge: dict[str, Any] = {"source_port_id": port["id"], "target_port_id": target_port}
    if kind is not None:
        edge["kind"] = kind
    edges.append(edge)
    return nodes, ports, edges


def _end_refusals(nodes: GraphRows, ports: GraphRows, edges: GraphRows) -> list[Any]:
    report = validate_graph(
        nodes=nodes,
        edges=edges,
        ports=ports,
        component_types={n["id"]: n["component_type"] for n in nodes},
    )
    return [c for c in report.checks if c.severity == "error" and c.title == END_TITLE]


def _port(port_type: str, **extra: Any) -> dict[str, Any]:
    # Exposure-keyed, so it counts for every source kind; ORCHESTRATION needs it.
    key = f"inner1.p_{port_type}"
    return {"id": "x_src", "node_id": "n5", "key": key, "port_type": port_type, **extra}


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: k or "no-kind")
@pytest.mark.parametrize("port_type", REFUSED_PORT_TYPES)
@pytest.mark.parametrize("source_type", SOURCES)
def test_call_group_port_into_end_is_refused(source_type, port_type, kind):
    refused = _end_refusals(*_graph(source_type, _port(port_type), "END", kind))
    assert len(refused) == 1, refused
    assert refused[0].id.startswith("ORCH-MFOUT-"), refused[0].id
    message = refused[0].message
    assert "[VAL-MAINFLOW-OUT-001]" in message and source_type in message
    assert "mainflow_target_node_ref" in message


@pytest.mark.parametrize("target_type", ("AGENT", "TOOL", "REVIEW", "ADAPTER"))
@pytest.mark.parametrize("port_type", REFUSED_PORT_TYPES)
@pytest.mark.parametrize("source_type", SOURCES)
def test_non_end_targets_are_unchanged(source_type, port_type, target_type):
    assert _end_refusals(*_graph(source_type, _port(port_type), target_type, "INVOKE")) == []


@pytest.mark.parametrize("source_type", SOURCES)
def test_phantom_continuation_still_reaches_end(source_type):
    port = _port("out", virtual=True)
    assert _end_refusals(*_graph(source_type, port, "END", "MAINFLOW")) == []


@pytest.mark.parametrize("port_type", ("in", "external_in", "state", "policy"))
@pytest.mark.parametrize("source_type", SOURCES)
def test_other_port_types_are_not_this_rule(source_type, port_type):
    assert _end_refusals(*_graph(source_type, _port(port_type), "END", "MAINFLOW")) == []


@pytest.mark.parametrize("source_type", ("FSM", "ADAPTER", "POLICY", "REVIEW"))
def test_other_source_kinds_are_not_this_rule(source_type):
    assert _end_refusals(*_graph(source_type, _port("out"), "END", "DATA")) == []


def test_fsm_out_on_the_mainflow_keeps_its_existing_refusal():
    nodes, ports, edges = _graph("FSM", _port("out"), "END", "MAINFLOW")
    report = validate_graph(
        nodes=nodes,
        edges=edges,
        ports=ports,
        component_types={n["id"]: n["component_type"] for n in nodes},
    )
    titles = {c.title for c in report.checks if c.severity == "error"}
    assert "FSM declares an out port" in titles


@pytest.mark.parametrize("key", ("output", "orchestration"))
@pytest.mark.parametrize("kind", KINDS, ids=lambda k: k or "no-kind")
def test_orchestration_own_port_into_end_is_not_this_rule(key, kind):
    port = {"id": "x_src", "node_id": "n5", "key": key, "port_type": "out"}
    assert _end_refusals(*_graph("ORCHESTRATION", port, "END", kind)) == []


@pytest.mark.parametrize("key", (".p_out", "inner1.", "inner1.a.b"))
def test_any_dot_in_the_key_is_an_exposed_port(key):
    """Matches the platform's ``is_exposure_key``: a degenerate key still counts."""
    port = {"id": "x_src", "node_id": "n5", "key": key, "port_type": "out"}
    assert len(_end_refusals(*_graph("ORCHESTRATION", port, "END", "MAINFLOW"))) == 1


@pytest.mark.parametrize("source_type", ("AGENT", "TOOL"))
def test_agent_and_tool_ports_need_no_exposure_key(source_type):
    port = {"id": "x_src", "node_id": "n5", "key": "output", "port_type": "out"}
    assert len(_end_refusals(*_graph(source_type, port, "END", "DATA"))) == 1
