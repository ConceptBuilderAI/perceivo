"""``ORCH-MFSEQ``: the mainflow is one sequence from START to END.

QC-020 Check 3 (Knowledge Base/QC Guide/QC-020.md) asks for an unbroken mainflow
path from START to END through every non-hidden node, with no orphan. The other
rules only check each hop on its own (``ORCH-FLOW-*`` and the port-mode rules
``VAL-PORT-MODE-*``), so a graph with a gap, a branch or a stray node passed them all.

A mainflow hop is either of these:

- an explicit ``MAINFLOW`` edge, unless it leaves a declared (non-virtual) AGENT
  or FSM ``out`` port. An AGENT may declare none (its port budget
  reports one) and ``ORCH-FSM`` reports the FSM's;
- a phantom hop, ``config.mainflow_target_node_ref`` (or ``_index`` / ``_id``).

A virtual-port MAINFLOW edge and the config hop it renders are the same hop, so
they count once.

Starting at START and following the hops, the walk must reach END and visit every
mainflow node exactly once. These nodes are off the mainflow and are not required:

- hidden TOOL, POLICY and REVIEW nodes;
- nodes whose config sets ``is_agent_tool_internal`` or ``is_agent_tool``;
- nodes reached by any non-mainflow edge (INVOKE, DATA, ...), or from a declared
  AGENT/FSM out port. These are owned by their caller, for example an FSM's state
  handlers, and a cycle among owned nodes belongs to the FSM that owns them.

It reports the following:

- a node with two mainflow successors (a branch);
- a node claimed by two predecessors;
- a cycle on the mainflow;
- a walk that stops before END;
- a node that is on no chain at all (an orphan).

The check runs only with exactly one START and one END. ``ORCH-FLOW-001/002``
report any other count.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ._edges import Finding, _edge_kind
from ._ports import _positional_node_id

_HIDDEN_TYPES = frozenset({"TOOL", "POLICY", "REVIEW"})
_STACKED_SOURCES = frozenset({"AGENT", "FSM"})
_TITLE = "Mainflow is not one START-to-END sequence"
_REMEDY = (
    "The mainflow must be a single chain START -> ... -> END. Each mainflow node "
    "continues it exactly once, through an explicit MAINFLOW edge or its phantom hop "
    "(config.mainflow_target_node_ref), and receives it exactly once."
)


def _config_target(
    config: dict[str, Any], node_ids: set[str], key_by_index: dict[int, str]
) -> str | None:
    """The node a config hop names, or None.

    An exact node id always wins: a seed's ``node_4`` is the node with that id,
    not the node at position 4. Only when no node has that id does a ``_ref`` or
    ``_index`` spelling resolve by position.
    """
    for key in (
        "mainflow_target_node_ref",
        "mainflow_target_node_index",
        "mainflow_target_node_id",
    ):
        value = config.get(key)
        if value is None or value == "":
            continue
        if str(value) in node_ids:
            return str(value)
        if key != "mainflow_target_node_id":
            resolved = _positional_node_id(value, key_by_index)
            if resolved in node_ids:
                return resolved
        return f"<unknown {key}={value!r}>"
    return None


def _hops_and_owned(
    nodes: list[dict[str, Any]],
    ports: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    node_type: Callable[[str], str],
) -> tuple[list[tuple[str, str]], set[str]]:
    port_map = {str(p.get("id")): p for p in ports}
    node_ids = {str(n.get("id")) for n in nodes}
    key_by_index = {i: str(n.get("id", "")) for i, n in enumerate(nodes)}
    hops: list[tuple[str, str]] = []
    owned: set[str] = set()
    for edge in edges:
        source = port_map.get(str(edge.get("source_port_id", "")))
        target = port_map.get(str(edge.get("target_port_id", "")))
        if not source or not target:
            continue
        s_node, t_node = str(source.get("node_id", "")), str(target.get("node_id", ""))
        declared_out = (
            str(source.get("port_type") or "").lower() == "out"
            and not source.get("virtual")
            and node_type(s_node) in _STACKED_SOURCES
        )
        if _edge_kind(edge) == "MAINFLOW" and not declared_out:
            hops.append((s_node, t_node))
        else:
            owned.add(t_node)
    for node in nodes:
        config_target = _config_target(node.get("config") or {}, node_ids, key_by_index)
        if config_target is not None:
            hops.append((str(node.get("id")), config_target))
    unique: list[tuple[str, str]] = []
    for hop in hops:
        if hop not in unique:
            unique.append(hop)
    return unique, owned


def mainflow_sequence_findings(
    nodes: list[dict[str, Any]],
    ports: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    node_type: Callable[[str], str],
) -> list[Finding]:
    """Report every way the mainflow fails to be one START-to-END sequence."""
    starts = [str(n.get("id")) for n in nodes if node_type(str(n.get("id"))) == "START"]
    ends = {str(n.get("id")) for n in nodes if node_type(str(n.get("id"))) == "END"}
    if len(starts) != 1 or len(ends) != 1:
        return []

    hops, owned = _hops_and_owned(nodes, ports, edges, node_type)
    successors: dict[str, list[str]] = {}
    predecessors: dict[str, list[str]] = {}
    for source, target in hops:
        if source in owned and target in owned:
            continue  # inside an FSM- or AGENT-owned sub-flow
        successors.setdefault(source, []).append(target)
        predecessors.setdefault(target, []).append(source)

    messages: list[str] = []
    for node_id, targets in successors.items():
        if len(targets) > 1:
            messages.append(
                f"Node '{node_id}' continues the mainflow more than once (to "
                f"{', '.join(repr(t) for t in targets)}): the mainflow cannot branch."
            )
    for node_id, sources in predecessors.items():
        if len(sources) > 1:
            messages.append(
                f"Node '{node_id}' is claimed by more than one mainflow predecessor "
                f"({', '.join(repr(s) for s in sources)}): it must be on the chain once."
            )

    chain: list[str] = []
    current: str | None = starts[0]
    while current is not None and current not in chain:
        chain.append(current)
        nxt = successors.get(current) or []
        current = nxt[0] if nxt else None
    if current is not None:
        messages.append(
            f"The mainflow cycles back to node '{current}' "
            f"({' -> '.join(chain)} -> {current}). Only an FSM may own a cycle, through "
            f"its state ports, never on the mainflow."
        )
    elif chain[-1] not in ends:
        messages.append(
            f"The mainflow stops at node '{chain[-1]}' before reaching END "
            f"({' -> '.join(chain)}). Continue it from '{chain[-1]}'."
        )

    on_chain = set(chain)
    for node in nodes:
        node_id = str(node.get("id"))
        config = node.get("config") or {}
        if (
            node_id in on_chain
            or node_id in owned
            or node_type(node_id) in _HIDDEN_TYPES
            or config.get("is_agent_tool_internal")
            or config.get("is_agent_tool")
        ):
            continue
        messages.append(
            f"Node '{node_id}' ({node_type(node_id) or 'unknown type'}) is not on the "
            f"START-to-END mainflow and no caller owns it: it would never run."
        )

    return [("ORCH-MFSEQ", _TITLE, f"[VAL-MAINFLOW-SEQ-001] {m} {_REMEDY}") for m in messages]
