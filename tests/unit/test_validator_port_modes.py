"""VAL-PORT-MODE-001..004 over an in-memory graph.

Each rule is shown firing with the fixture's message text, and the canonical
START -> AGENT -> END chain, its mode derived, is shown clean as the floor.
"""

from __future__ import annotations

from typing import Any, Optional

from perceivo.validator._orchestration._main import validate_graph
from perceivo.validator._port_modes import MODE_MESSAGES


def _graph(
    agent_config: Optional[dict[str, Any]] = None,
    extra_nodes: Optional[list[dict[str, Any]]] = None,
    extra_ports: Optional[list[dict[str, Any]]] = None,
    extra_edges: Optional[list[dict[str, Any]]] = None,
) -> dict[str, list[dict[str, Any]]]:
    """START -> AGENT ``a`` -> END, the AGENT's hop carried by config."""
    config: dict[str, Any] = {"mainflow_target_node_id": "e"}
    config.update(agent_config or {})
    nodes: list[dict[str, Any]] = [
        {"id": "s", "component_type": "START"},
        {"id": "a", "component_type": "AGENT", "config": config},
        {"id": "e", "component_type": "END"},
        *(extra_nodes or []),
    ]
    ports = [
        {"id": "s_ext", "node_id": "s", "port_type": "external_in", "key": "external_in"},
        {"id": "s_out", "node_id": "s", "port_type": "out", "key": "output"},
        {"id": "a_in", "node_id": "a", "port_type": "in", "key": "input"},
        {"id": "e_in", "node_id": "e", "port_type": "in", "key": "input"},
        {"id": "e_ext", "node_id": "e", "port_type": "external_out", "key": "external_out"},
        *(extra_ports or []),
    ]
    edges = [
        {"source_port_id": "s_out", "target_port_id": "a_in", "kind": "MAINFLOW"},
        *(extra_edges or []),
    ]
    return {"nodes": nodes, "ports": ports, "edges": edges}


def _mode_findings(graph: dict[str, Any]) -> list[tuple[str, str]]:
    report = validate_graph(nodes=graph["nodes"], edges=graph["edges"], ports=graph["ports"])
    return [(c.id, c.message) for c in report.checks if c.id.startswith("VAL-PORT-MODE")]


def _text(key: str, **fields: str) -> str:
    return MODE_MESSAGES[key].format(**fields)


def _node(node_id: str, ctype: str, **config: Any) -> dict[str, Any]:
    return {"id": node_id, "component_type": ctype, "config": config}


def _in_port(node_id: str) -> dict[str, Any]:
    return {"id": f"{node_id}_in", "node_id": node_id, "port_type": "in", "key": "input"}


_A_CALLS_T: dict[str, Any] = {
    "extra_ports": [
        {"id": "a_tool", "node_id": "a", "port_type": "tool", "key": "search"},
        _in_port("t"),
    ],
    "extra_edges": [{"source_port_id": "a_tool", "target_port_id": "t_in", "kind": "INVOKE"}],
}


def test_the_derived_chain_is_clean() -> None:
    assert _mode_findings(_graph()) == []


def test_a_stored_pass_through_on_the_chain_is_clean() -> None:
    assert _mode_findings(_graph({"mode": "pass_through"})) == []


def test_001_a_respond_node_on_the_chain() -> None:
    findings = _mode_findings(_graph({"mode": "respond"}))
    assert ("VAL-PORT-MODE-001", _text("VAL-PORT-MODE-001", node="a")) in findings


def test_001_a_call_into_a_pass_through_node() -> None:
    tool = _node("t", "TOOL", mode="pass_through", label="Search")
    findings = _mode_findings(_graph(extra_nodes=[tool], **_A_CALLS_T))
    expected = _text("VAL-PORT-MODE-001.pass_through_target", node="Search")
    assert ("VAL-PORT-MODE-001", expected) in findings


def test_002_a_pass_through_node_off_the_chain() -> None:
    loose = {**_node("b", "AGENT", mode="pass_through"), "name": "Loose"}
    graph = _graph(extra_nodes=[loose], extra_ports=[_in_port("b")])
    assert ("VAL-PORT-MODE-002", _text("VAL-PORT-MODE-002", node="Loose")) in _mode_findings(graph)


def test_002_a_chain_that_never_reaches_end_names_its_last_node() -> None:
    graph = _graph({"mode": "pass_through"})
    del graph["nodes"][1]["config"]["mainflow_target_node_id"]
    assert ("VAL-PORT-MODE-002", _text("VAL-PORT-MODE-002", node="a")) in _mode_findings(graph)


def test_002_a_chain_that_revisits_a_node_names_it() -> None:
    graph = _graph({"mainflow_target_node_id": "a"})
    assert ("VAL-PORT-MODE-002", _text("VAL-PORT-MODE-002", node="a")) in _mode_findings(graph)


def test_003_a_mode_the_type_does_not_allow() -> None:
    policy = _node("p", "POLICY", mode="pass_through")
    graph = _graph(extra_nodes=[policy], extra_ports=[_in_port("p")])
    findings = _mode_findings(graph)
    assert ("VAL-PORT-MODE-003", "POLICY can only run in Respond mode.") in findings
    assert graph["nodes"][3]["config"]["mode"] == "pass_through"


def test_004_a_respond_node_nothing_calls() -> None:
    graph = _graph(extra_nodes=[_node("t", "TOOL")], extra_ports=[_in_port("t")])
    assert ("VAL-PORT-MODE-004", _text("VAL-PORT-MODE-004", node="t")) in _mode_findings(graph)


def test_004_is_quiet_for_a_called_node() -> None:
    assert _mode_findings(_graph(extra_nodes=[_node("t", "TOOL")], **_A_CALLS_T)) == []


# A type that cannot run Respond is never told to switch to it.

_FIXED_001 = (
    "Shape always runs Pass-through and cannot be called. Put it on the chain, and connect "
    "the TOOL/STATE port to a TOOL instead."
)
_FIXED_002 = (
    "Shape always runs Pass-through but is not on the chain from START to END. "
    "Connect it in the chain."
)


def test_001_a_state_call_into_an_adapter_has_the_fixed_wording() -> None:
    adapter = {**_node("d", "ADAPTER"), "name": "Shape"}
    graph = _graph(
        extra_nodes=[adapter],
        extra_ports=[
            {"id": "a_state", "node_id": "a", "port_type": "state", "key": "s1"},
            _in_port("d"),
        ],
        extra_edges=[{"source_port_id": "a_state", "target_port_id": "d_in", "kind": "INVOKE"}],
    )
    findings = _mode_findings(graph)
    assert ("VAL-PORT-MODE-001", _FIXED_001) in findings
    assert _text("VAL-PORT-MODE-001.fixed_pass_through", node="Shape") == _FIXED_001
    assert not any("switch it to Respond" in message for _, message in findings)


def test_002_an_unwired_adapter_off_the_chain_has_the_fixed_wording() -> None:
    adapter = {**_node("d", "ADAPTER"), "name": "Shape"}
    findings = _mode_findings(_graph(extra_nodes=[adapter], extra_ports=[_in_port("d")]))
    assert findings == [("VAL-PORT-MODE-002", _FIXED_002)]
    assert _text("VAL-PORT-MODE-002.fixed_pass_through", node="Shape") == _FIXED_002


def test_a_switchable_agent_keeps_the_switch_to_respond_wording() -> None:
    agent = _node("b", "AGENT", mode="pass_through", label="Search")
    graph = _graph(
        extra_nodes=[agent],
        extra_ports=[
            {"id": "a_tool", "node_id": "a", "port_type": "tool", "key": "s"},
            _in_port("b"),
        ],
        extra_edges=[{"source_port_id": "a_tool", "target_port_id": "b_in", "kind": "INVOKE"}],
    )
    findings = _mode_findings(graph)
    assert (
        "VAL-PORT-MODE-001",
        "Search is Pass-through and sits on the chain. To call it from a TOOL/STATE port, "
        "switch it to Respond.",
    ) in findings
    assert (
        "VAL-PORT-MODE-002",
        "Search is Pass-through but not on the chain from START to END. Connect it in the "
        "chain or switch it to Respond.",
    ) in findings
