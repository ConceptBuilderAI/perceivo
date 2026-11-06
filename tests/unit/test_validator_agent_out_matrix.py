"""Wiring rules on port targets, edge kinds and the mainflow.

* A. REVIEW and POLICY always run Respond, so no chain hop enters or leaves one
  (``VAL-PORT-MODE-001``); a TOOL may run Pass-through on the chain.
* B. An AGENT declares no ``out`` port: it hands on through its Pass-through
  out, and calls through its ``tool`` and ``review`` ports. An ADAPTER declares
  only its ``in`` port, and nothing calls it (``ORCH-PORTTYPE``, ``ORCH-CONN``).
* An FSM declares no ``out`` port (``ORCH-OUTPORT``).
* C. An FSM ``state`` port may reach only an AGENT, FSM, ADAPTER, ORCHESTRATION,
  TOOL or REVIEW, whatever the edge kind (``ORCH-FSM``, "Invalid FSM state
  connection").
* D. A POLICY may declare ONE ``agent`` port (to an AGENT) or ONE ``tool`` port
  (to a TOOL), never both and never more than one (``ORCH-POLICY``).
* No edge kind is inferred: an edge without one is ``ORCH-EDGE-KIND``.
* The mainflow is one START-to-END sequence (``ORCH-MFSEQ``, QC-020 Check 3).
"""

from __future__ import annotations

from typing import Any

import pytest

from perceivo.validator._orchestration._constants import ALLOWED_CONNECTIONS
from perceivo.validator._orchestration._main import validate_graph

GraphRows = list[dict[str, Any]]

# (source node type, source port type) pairs the rulings constrain.
SOURCES = (
    ("FSM", "state"),
    ("POLICY", "agent"),
    ("POLICY", "tool"),
)
TARGETS = (
    "START",
    "AGENT",
    "FSM",
    "ADAPTER",
    "TOOL",
    "POLICY",
    "REVIEW",
    "ORCHESTRATION",
    "END",
)
KINDS = ("INVOKE", "DATA", "MAINFLOW", None)

# What each source port may reach, and the title its refusal carries.
ALLOWED = {
    ("FSM", "state"): (
        {"AGENT", "FSM", "ADAPTER", "ORCHESTRATION", "TOOL", "REVIEW"},
        "Invalid FSM state connection",
    ),
    ("POLICY", "agent"): ({"AGENT"}, "Invalid POLICY port connection"),
    ("POLICY", "tool"): ({"TOOL"}, "Invalid POLICY port connection"),
}


def _checks(nodes: GraphRows, ports: GraphRows, edges: GraphRows) -> list[Any]:
    report = validate_graph(
        nodes=nodes,
        edges=edges,
        ports=ports,
        component_types={n["id"]: n["component_type"] for n in nodes},
    )
    return [c for c in report.checks if c.severity == "error"]


def _errors(nodes: GraphRows, ports: GraphRows, edges: GraphRows) -> list[str]:
    return [f"[{c.id}] {c.message}" for c in _checks(nodes, ports, edges)]


def _ids(errors: list[str], stem: str) -> list[str]:
    return [e for e in errors if e.startswith(f"[{stem}-")]


def _base(source_type: str) -> tuple[GraphRows, GraphRows, GraphRows]:
    """START -> X -(phantom hop)-> END, X an AGENT or an FSM with its policy.

    A POLICY source is the FSM's policy node ``n3``.
    """
    mainflow_type = "AGENT" if source_type == "AGENT" else "FSM"
    nodes: GraphRows = [
        {"id": "n0", "component_type": "START"},
        {"id": "n1", "component_type": mainflow_type, "config": {"mainflow_target_node_ref": "n2"}},
        {"id": "n2", "component_type": "END"},
    ]
    ports: GraphRows = [
        {"id": "s_ext", "node_id": "n0", "key": "trigger", "port_type": "external_in"},
        {"id": "s_out", "node_id": "n0", "key": "output", "port_type": "out"},
        {"id": "x_in", "node_id": "n1", "key": "input", "port_type": "in"},
        {"id": "e_in", "node_id": "n2", "key": "input", "port_type": "in"},
        {"id": "e_ext", "node_id": "n2", "key": "result", "port_type": "external_out"},
    ]
    edges: GraphRows = [{"source_port_id": "s_out", "target_port_id": "x_in", "kind": "MAINFLOW"}]
    if mainflow_type == "FSM":
        nodes.append({"id": "n3", "component_type": "POLICY"})
        ports.append({"id": "f_pol", "node_id": "n1", "key": "policy", "port_type": "policy"})
        ports.append({"id": "p_in", "node_id": "n3", "key": "input", "port_type": "in"})
        edges.append({"source_port_id": "f_pol", "target_port_id": "p_in", "kind": "INVOKE"})
    return nodes, ports, edges


def _source_port(source_type: str, port_type: str) -> dict[str, Any]:
    node = "n3" if source_type == "POLICY" else "n1"
    key = {"out": "output"}.get(port_type, port_type)
    return {"id": "x_src", "node_id": node, "key": key, "port_type": port_type}


def _target(nodes: GraphRows, ports: GraphRows, edges: GraphRows, target_type: str) -> str:
    """Add a node of *target_type* (END reuses ``n2``) and return its in port id."""
    if target_type == "END":
        return "e_in"
    nodes.append({"id": "n9", "component_type": target_type})
    ports.append({"id": "t_in", "node_id": "n9", "key": "input", "port_type": "in"})
    if target_type == "FSM":
        # A target FSM carries its own policy wiring, so FSM-policy findings
        # (which share the ORCH-FSM stem) cannot mask the edge's own verdict.
        nodes.append({"id": "n8", "component_type": "POLICY"})
        ports.append({"id": "t_pol", "node_id": "n9", "key": "policy", "port_type": "policy"})
        ports.append({"id": "tp_in", "node_id": "n8", "key": "input", "port_type": "in"})
        edges.append({"source_port_id": "t_pol", "target_port_id": "tp_in", "kind": "INVOKE"})
    return "t_in"


def _with_edge(source: tuple[str, str], target_type: str, kind: str | None):
    nodes, ports, edges = _base(source[0])
    ports.append(_source_port(*source))
    target_port = _target(nodes, ports, edges, target_type)
    edge: dict[str, Any] = {"source_port_id": "x_src", "target_port_id": target_port}
    if kind is not None:
        edge["kind"] = kind
    edges.append(edge)
    return nodes, ports, edges


@pytest.mark.parametrize("source_type", ("AGENT", "FSM", "POLICY"))
def test_base_graphs_are_clean(source_type):
    assert _errors(*_base(source_type)) == []


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: k or "no-kind")
@pytest.mark.parametrize("target_type", TARGETS)
@pytest.mark.parametrize("source", SOURCES, ids=lambda s: f"{s[0]}-{s[1]}")
def test_source_port_target_matrix(source, target_type, kind):
    checks = _checks(*_with_edge(source, target_type, kind))
    allowed, title = ALLOWED[source]
    refused = [c for c in checks if c.title == title]
    if target_type in allowed:
        assert not refused, [c.message for c in checks]
    else:
        assert refused, [c.message for c in checks]
        assert target_type in refused[0].message, refused[0].message

    errors = [f"[{c.id}] {c.message}" for c in checks]
    no_kind = _ids(errors, "ORCH-EDGE-KIND")
    assert bool(no_kind) is (kind is None), errors
    if kind is None:
        assert any(f"{_source_port(*source)['node_id']}." in e for e in no_kind), no_kind


def test_phantom_out_port_may_carry_the_mainflow():
    """The virtual (phantom) out port is the mainflow's continuation, not a declared port."""
    nodes, ports, edges = _base("AGENT")
    nodes[1]["config"] = {}
    ports.append(
        {"id": "x_out", "node_id": "n1", "key": "output", "port_type": "out", "virtual": True}
    )
    edges.append({"source_port_id": "x_out", "target_port_id": "e_in", "kind": "MAINFLOW"})
    assert _errors(nodes, ports, edges) == []


def test_missing_kind_names_the_edge_by_id():
    nodes, ports, edges = _base("AGENT")
    edges[0] = {"id": "edge-start", "source_port_id": "s_out", "target_port_id": "x_in"}
    no_kind = _ids(_errors(nodes, ports, edges), "ORCH-EDGE-KIND")
    assert no_kind and "'edge-start'" in no_kind[0], no_kind


# --------------------------------------------------------------------------
# D: a POLICY declares at most one agent or tool port
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "port_types",
    [("agent", "tool"), ("tool", "tool"), ("agent", "agent")],
    ids=lambda t: "+".join(t),
)
def test_policy_declares_at_most_one_agent_or_tool_port(port_types):
    nodes, ports, edges = _base("FSM")
    for i, ptype in enumerate(port_types):
        ports.append({"id": f"pp{i}", "node_id": "n3", "key": f"{ptype}{i}", "port_type": ptype})
    policy = [c for c in _checks(nodes, ports, edges) if c.id.startswith("ORCH-POLICY")]
    assert len(policy) == 1, policy
    assert "never both and never more than one" in policy[0].message


@pytest.mark.parametrize("ptype", ("agent", "tool"))
def test_policy_with_one_wired_port_is_clean(ptype):
    target_type = {"agent": "AGENT", "tool": "TOOL"}[ptype]
    nodes, ports, edges = _with_edge(("POLICY", ptype), target_type, "INVOKE")
    assert _errors(nodes, ports, edges) == []


def test_policy_connection_row_is_agent_or_tool_only():
    assert ALLOWED_CONNECTIONS["POLICY"] == {"AGENT", "TOOL"}


@pytest.mark.parametrize("ptype", ("agent", "tool"))
def test_policy_to_review_is_an_invalid_connection(ptype):
    checks = _checks(*_with_edge(("POLICY", ptype), "REVIEW", "INVOKE"))
    refused = [c for c in checks if c.title == "Invalid connection"]
    assert refused, [c.message for c in checks]
    assert refused[0].message == "POLICY cannot connect to REVIEW."


# --------------------------------------------------------------------------
# START hands on to a chain node; nothing calls an ADAPTER
# --------------------------------------------------------------------------


def _start_edge(target_type: str, kind: str):
    """START -> n1 -(phantom hop)-> END plus one edge from START to *target_type*."""
    nodes, ports, edges = _base("AGENT")
    target_port = _target(nodes, ports, edges, target_type)
    edges.append({"source_port_id": "s_out", "target_port_id": target_port, "kind": kind})
    return nodes, ports, edges


def test_start_row_holds_only_chain_nodes():
    assert ALLOWED_CONNECTIONS["START"] == {"AGENT", "FSM", "ADAPTER", "ORCHESTRATION", "TOOL"}


@pytest.mark.parametrize("target_type", ("REVIEW", "POLICY"))
def test_start_to_a_respond_only_node_is_an_invalid_connection(target_type):
    checks = _checks(*_start_edge(target_type, "INVOKE"))
    refused = [c for c in checks if c.title == "Invalid connection"]
    assert refused and refused[0].message == f"START cannot connect to {target_type}.", checks


def test_start_to_tool_meets_the_matrix():
    checks = _checks(*_start_edge("TOOL", "MAINFLOW"))
    assert not [c for c in checks if c.title == "Invalid connection"], checks


def test_adapter_row_is_empty():
    assert ALLOWED_CONNECTIONS["ADAPTER"] == set()
    assert "ADAPTER" not in ALLOWED_CONNECTIONS["AGENT"]


@pytest.mark.parametrize("port_type", ("out", "state", "tool"))
def test_adapter_declares_only_its_in_port(port_type):
    nodes, ports, edges = _base("AGENT")
    nodes[1]["component_type"] = "ADAPTER"
    ports.append({"id": "x_src", "node_id": "n1", "key": port_type, "port_type": port_type})
    found = _ids(_errors(nodes, ports, edges), "ORCH-PORTTYPE")
    assert found and "ADAPTER allows: ['in']" in found[0], found


@pytest.mark.parametrize("kind", ("INVOKE", "DATA"))
def test_nothing_calls_an_adapter(kind):
    nodes, ports, edges = _base("AGENT")
    ports.append({"id": "x_src", "node_id": "n1", "key": "tools", "port_type": "tool"})
    target_port = _target(nodes, ports, edges, "ADAPTER")
    edges.append({"source_port_id": "x_src", "target_port_id": target_port, "kind": kind})
    checks = _checks(nodes, ports, edges)
    assert [c for c in checks if c.message == "AGENT cannot connect to ADAPTER."], checks


@pytest.mark.parametrize("chained", ("ADAPTER", "TOOL"))
def test_adapter_or_tool_may_sit_on_the_chain(chained):
    nodes, ports, edges = _base("AGENT")
    nodes.append(
        {"id": "h", "component_type": chained, "config": {"mainflow_target_node_ref": "n2"}}
    )
    ports.append({"id": "h_in", "node_id": "h", "key": "input", "port_type": "in"})
    nodes[1]["config"] = {"mainflow_target_node_ref": "h"}
    errors = _errors(nodes, ports, edges)
    assert _ids(errors, "VAL-PORT-MODE") == [] and _ids(errors, "ORCH-CONN") == [], errors


# --------------------------------------------------------------------------
# A: REVIEW and POLICY run Respond, so no chain hop enters or leaves one
# --------------------------------------------------------------------------


@pytest.mark.parametrize("hidden", ("REVIEW", "POLICY"))
def test_config_hop_into_a_respond_only_node_is_refused(hidden):
    nodes, ports, edges = _base("AGENT")
    nodes.append({"id": "h", "component_type": hidden, "config": {}})
    nodes[1]["config"] = {"mainflow_target_node_ref": "h"}
    found = _ids(_errors(nodes, ports, edges), "VAL-PORT-MODE")
    assert any("h is in Respond mode and returns to its caller" in e for e in found), found


@pytest.mark.parametrize("hidden", ("REVIEW", "POLICY"))
def test_mainflow_edge_from_a_respond_only_node_is_refused(hidden):
    nodes, ports, edges = _base("AGENT")
    nodes.append({"id": "h", "component_type": hidden})
    ports.append({"id": "h_out", "node_id": "h", "key": "output", "port_type": "out"})
    edges.append({"source_port_id": "h_out", "target_port_id": "e_in", "kind": "MAINFLOW"})
    found = _ids(_errors(nodes, ports, edges), "VAL-PORT-MODE")
    assert any("h is in Respond mode and returns to its caller" in e for e in found), found


# --------------------------------------------------------------------------
# ORCH-MFSEQ: one START-to-END sequence
# --------------------------------------------------------------------------


def _two_agent_chain() -> tuple[GraphRows, GraphRows, GraphRows]:
    """START -> A1 -(hop)-> A2 -(hop)-> END."""
    nodes: GraphRows = [
        {"id": "n0", "component_type": "START"},
        {"id": "a1", "component_type": "AGENT", "config": {"mainflow_target_node_ref": "a2"}},
        {"id": "a2", "component_type": "AGENT", "config": {"mainflow_target_node_ref": "n2"}},
        {"id": "n2", "component_type": "END"},
    ]
    ports: GraphRows = [
        {"id": "s_ext", "node_id": "n0", "key": "trigger", "port_type": "external_in"},
        {"id": "s_out", "node_id": "n0", "key": "output", "port_type": "out"},
        {"id": "a1_in", "node_id": "a1", "key": "input", "port_type": "in"},
        {"id": "a2_in", "node_id": "a2", "key": "input", "port_type": "in"},
        {"id": "e_in", "node_id": "n2", "key": "input", "port_type": "in"},
        {"id": "e_ext", "node_id": "n2", "key": "result", "port_type": "external_out"},
    ]
    edges: GraphRows = [{"source_port_id": "s_out", "target_port_id": "a1_in", "kind": "MAINFLOW"}]
    return nodes, ports, edges


def test_two_hop_chain_is_one_sequence():
    assert _errors(*_two_agent_chain()) == []


def test_gap_before_end_is_reported():
    nodes, ports, edges = _two_agent_chain()
    nodes[2]["config"] = {}
    seq = _ids(_errors(nodes, ports, edges), "ORCH-MFSEQ")
    assert any("stops at node 'a2' before reaching END" in e for e in seq), seq


def test_orphan_node_is_reported():
    nodes, ports, edges = _two_agent_chain()
    nodes.insert(3, {"id": "lost", "component_type": "AGENT"})
    seq = _ids(_errors(nodes, ports, edges), "ORCH-MFSEQ")
    assert any("Node 'lost'" in e and "not on the START-to-END mainflow" in e for e in seq), seq


def test_node_claimed_twice_is_reported():
    nodes, ports, edges = _two_agent_chain()
    nodes[1]["config"] = {"mainflow_target_node_ref": "n2"}
    seq = _ids(_errors(nodes, ports, edges), "ORCH-MFSEQ")
    assert any("claimed by more than one" in e for e in seq), seq


def test_mainflow_cycle_is_reported():
    nodes, ports, edges = _two_agent_chain()
    nodes[2]["config"] = {"mainflow_target_node_ref": "a1"}
    seq = _ids(_errors(nodes, ports, edges), "ORCH-MFSEQ")
    assert any("cycles back to node 'a1'" in e for e in seq), seq


def test_fsm_state_handler_is_owned_not_orphaned():
    """An FSM's state handler is reached over INVOKE; it is not on the mainflow."""
    nodes, ports, edges = _base("FSM")
    ports = [p for p in ports if p["id"] != "x_out"]
    nodes.append({"id": "h", "component_type": "AGENT"})
    ports.append({"id": "f_state", "node_id": "n1", "key": "state_a", "port_type": "state"})
    ports.append({"id": "h_in", "node_id": "h", "key": "input", "port_type": "in"})
    edges.append({"source_port_id": "f_state", "target_port_id": "h_in", "kind": "INVOKE"})
    assert _ids(_errors(nodes, ports, edges), "ORCH-MFSEQ") == []


def test_exact_node_id_wins_over_position():
    """``node_4`` names the node with id ``node_4``, not the node at position 4.

    Seed bundles keep their sparse local ids (node_0, node_4, node_10, ...), so a
    positional reading would re-point every hop (plain-llm-chatbot seed).
    """
    nodes: GraphRows = [
        {"id": "node_0", "component_type": "START"},
        {
            "id": "node_4",
            "component_type": "ADAPTER",
            "config": {"mainflow_target_node_ref": "node_14"},
        },
        {"id": "node_10", "component_type": "END"},
        {
            "id": "node_11",
            "component_type": "AGENT",
            "config": {"mainflow_target_node_ref": "node_4"},
        },
        {
            "id": "node_14",
            "component_type": "AGENT",
            "config": {"mainflow_target_node_ref": "node_10"},
        },
    ]
    ports: GraphRows = [
        {"id": "s_ext", "node_id": "node_0", "key": "trigger", "port_type": "external_in"},
        {"id": "s_out", "node_id": "node_0", "key": "output", "port_type": "out"},
        {"id": "x_in", "node_id": "node_11", "key": "input", "port_type": "in"},
        {"id": "d_in", "node_id": "node_4", "key": "input", "port_type": "in"},
        {"id": "r_in", "node_id": "node_14", "key": "input", "port_type": "in"},
        {"id": "e_in", "node_id": "node_10", "key": "input", "port_type": "in"},
        {"id": "e_ext", "node_id": "node_10", "key": "result", "port_type": "external_out"},
    ]
    edges: GraphRows = [{"source_port_id": "s_out", "target_port_id": "x_in", "kind": "MAINFLOW"}]
    assert _ids(_errors(nodes, ports, edges), "ORCH-MFSEQ") == []


# --------------------------------------------------------------------------
# Out ports: an FSM declares none, an AGENT at most one
# --------------------------------------------------------------------------


def test_fsm_declaring_an_out_port_is_refused():
    nodes, ports, edges = _base("FSM")
    ports.append({"id": "f_out", "node_id": "n1", "key": "output", "port_type": "out"})
    found = _ids(_errors(nodes, ports, edges), "ORCH-OUTPORT")
    assert len(found) == 1 and "FSM node 'n1'" in found[0], found


def test_fsm_phantom_out_port_is_not_declared():
    nodes, ports, edges = _base("FSM")
    nodes[1]["config"] = {}
    ports.append(
        {"id": "f_out", "node_id": "n1", "key": "output", "port_type": "out", "virtual": True}
    )
    edges.append({"source_port_id": "f_out", "target_port_id": "e_in", "kind": "MAINFLOW"})
    assert _ids(_errors(nodes, ports, edges), "ORCH-OUTPORT") == []


def test_agent_with_one_out_port_passes_the_count():
    nodes, ports, edges = _base("AGENT")
    ports.append({"id": "a_out", "node_id": "n1", "key": "output", "port_type": "out"})
    assert _ids(_errors(nodes, ports, edges), "ORCH-OUTPORT") == []


def test_agent_with_two_out_ports_is_refused():
    nodes, ports, edges = _base("AGENT")
    for i in range(2):
        ports.append({"id": f"a_out{i}", "node_id": "n1", "key": f"out{i}", "port_type": "out"})
    found = _ids(_errors(nodes, ports, edges), "ORCH-OUTPORT")
    assert len(found) == 1 and "declares 2 out ports" in found[0], found
