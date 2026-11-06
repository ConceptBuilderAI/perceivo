"""Expand bundle mainflow targets into explicit SDK graph edges.

Split out of :mod:`._bundle_project` (which re-exports :func:`_add_mainflow_edges`)
to keep that reader under the 500-line source file limit. The validator's loader uses
the same expansion, so a project and its bundle walk the same mainflow.
"""

from __future__ import annotations

from typing import Any

from ...validator._exposed_in import landing_in
from ...validator._orchestration._ports import _positional_node_id


def _add_mainflow_edges(
    nodes: list[dict[str, Any]],
    ports: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> None:
    """Expand ordinary component mainflow targets into explicit SDK graph edges.

    Nested orchestration targets stay in node config.  Their bundle graph is
    already the authoritative representation, and unlike AGENT/TOOL edges the
    exporter does not translate a synthesized nested edge back into config.
    """
    existing = {(edge["source_port_id"], edge["target_port_id"]) for edge in edges}
    node_ids = {node["id"] for node in nodes}
    for node in nodes:
        if node.get("component_type") == "ORCHESTRATION":
            continue
        config = node.get("config") or {}
        # The next hop may be keyed by node ref, bare node id or node index; normalize
        # all three to a node id. Select by presence: index 0 is a valid target.
        key, raw = _first_set_item(
            config,
            "mainflow_target_node_ref",
            "mainflow_target_node_id",
            "mainflow_target_node_index",
        )
        node_order = [str(n["id"]) for n in nodes]
        if key == "mainflow_target_node_index":
            # A position whether or not nodes carry ids, as the validator reads it and
            # the platform's bundle import wires it; out of range: no hop.
            target_id = _positional_node_id(raw, dict(enumerate(node_order)))
        else:
            target_id = _resolve_target_node_id(raw, node_ids, node_order)
        if not target_id:
            continue
        # A declared out port (START's) carries its hop and meets the connection
        # matrix; a node that declares none hands on through its Pass-through out.
        source = _mainflow_port(ports, node["id"], "out")
        if source is None:
            source = _virtual_port(ports, node["id"], "out")
        target = _mainflow_port(ports, str(target_id), "in")
        if target is None:
            target = _virtual_port(ports, str(target_id), "in")
        pair = (source["id"], target["id"])
        if pair not in existing:
            edges.append(
                {
                    "source_port_id": pair[0],
                    "target_port_id": pair[1],
                    "kind": "MAINFLOW",
                }
            )
            existing.add(pair)


def _first_set_item(config: dict[str, Any], *keys: str) -> tuple[str | None, Any]:
    """The first key in *keys* that is present and non-empty, with its value."""
    for key in keys:
        value = config.get(key)
        if value is not None and value != "":
            return key, value
    return None, None


def _resolve_target_node_id(
    raw: Any, node_ids: set[str], node_order: list[str] | None = None
) -> str | None:
    """Normalize a mainflow target reference to a real node id.

    Accepts a full ``node_N`` id or a bare integer ``N`` (mapped to ``node_N``).
    When neither names a node, ``N`` / ``node_N`` is the node at position ``N``
    in *node_order*: the canvas writes ``mainflow_target_node_index`` as a
    position, and a project's node ids need not be ``node_N``.
    """
    if raw is None or raw == "":
        return None
    text = str(raw)
    if text in node_ids:
        return text
    candidate = f"node_{text}"
    if candidate in node_ids:
        return candidate
    position = text[len("node_") :] if text.startswith("node_") else text
    if node_order is not None and position.isdigit() and int(position) < len(node_order):
        return node_order[int(position)]
    return text


def _mainflow_port(
    ports: list[dict[str, Any]], node_id: str, direction: str
) -> dict[str, Any] | None:
    # Loaded rows spell IN/OUT, builder rows in/out; a template's merged in wins by key.
    found = [
        port
        for port in ports
        if port.get("node_id") == node_id
        and not port.get("virtual")
        and str(port.get("direction") or "").lower() == direction
        and str(port.get("port_type") or "").lower() == direction
    ]
    return landing_in(found) if direction == "in" else next(iter(found), None)


def _virtual_port(ports: list[dict[str, Any]], node_id: str, direction: str) -> dict[str, Any]:
    port = {
        "id": f"virtual_{node_id}_{direction}",
        "node_id": node_id,
        "name": "output" if direction == "out" else "input",
        "key": "output" if direction == "out" else "input",
        "direction": direction,
        "port_type": direction,
        "virtual": True,
    }
    ports.append(port)
    return port
