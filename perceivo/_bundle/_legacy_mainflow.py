"""A legacy project's chain hop: a MAINFLOW edge drawn out of a node's IN port.

Before Pass-through mode, an SDK project chained a node on to its successor with
a MAINFLOW edge leaving the node's IN port. The platform refuses that edge, and so
does the validator. The project loader and the bundle writer rewrite it to today's
spelling, an edge from the node's ``virtual`` out port, so an old project still
loads and publishes. Only the types that could chain that way are rewritten: a
TOOL never could, so a TOOL's IN-sourced edge stays as written and is refused.
"""

from __future__ import annotations

from typing import Any

#: The component types whose IN port could source a MAINFLOW edge before
#: Pass-through mode.
LEGACY_IN_SOURCES = frozenset({"AGENT", "FSM", "ADAPTER", "ORCHESTRATION"})


def _is_declared_in(port: dict[str, Any]) -> bool:
    direction = str(port.get("direction") or "IN").upper()
    port_type = str(port.get("port_type") or "").lower()
    return not port.get("virtual") and direction == "IN" and port_type == "in"


def _is_mainflow(edge: dict[str, Any]) -> bool:
    return str(edge.get("kind") or edge.get("edge_kind") or "MAINFLOW").upper() == "MAINFLOW"


def rewrite_legacy_in_sourced_hops(
    node_types: dict[str, str], ports: list[Any], edges: list[Any]
) -> tuple[list[Any], list[Any]]:
    """Return *ports* and *edges* with each legacy IN-sourced hop leaving a ``virtual`` out.

    The inputs are not mutated. A ``virtual`` out port is added once per node that
    needs one, under the id the builder gives it.
    """
    by_id = {str(p.get("id")): p for p in ports if isinstance(p, dict)}
    new_ports = list(ports)
    new_edges: list[Any] = []
    for edge in edges:
        source = by_id.get(str(edge.get("source_port_id"))) if isinstance(edge, dict) else None
        node_id = str(source.get("node_id") or "") if source else ""
        legacy = (
            source is not None
            and _is_mainflow(edge)
            and _is_declared_in(source)
            and str(node_types.get(node_id) or "").upper() in LEGACY_IN_SOURCES
        )
        if not legacy:
            new_edges.append(edge)
            continue
        virtual_id = f"virtual_{node_id}_out"
        if virtual_id not in by_id:
            port = {
                "id": virtual_id,
                "node_id": node_id,
                "name": "output",
                "key": "output",
                "direction": "out",
                "port_type": "out",
                "virtual": True,
            }
            new_ports.append(port)
            by_id[virtual_id] = port
        new_edges.append({**edge, "source_port_id": virtual_id})
    return new_ports, new_edges
