"""Turn a Pass-through out port's MAINFLOW edge into node config.

Split out of :mod:`perceivo._bundle.orchestration` (which re-exports both names)
so the writer stays under the 500-line source file limit.
"""

from __future__ import annotations

from typing import Any

from perceivo._bundle._port_consistency import absorb_synthesized_target, set_mainflow_target
from perceivo._bundle.component import BundleConfigError, _port_direction


def _port_info_by_id(raw_ports: list[dict[str, Any]]) -> dict[str, tuple[str, str, str, str]]:
    """Port lookup: sdk port id -> (node_id, key, direction, port_type)."""
    port_info: dict[str, tuple[str, str, str, str]] = {}
    for port in raw_ports:
        port_info[str(port.get("id"))] = (
            str(port.get("node_id") or ""),
            str(port.get("key") or port.get("name") or ""),
            _port_direction(port),
            str(port.get("port_type") or ""),
        )
    return port_info


def _translate_mainflow_edges(
    raw_edges: list[dict[str, Any]],
    port_info: dict[str, tuple[str, str, str, str]],
    node_config: dict[str, dict[str, Any] | None],
    raw_ports: list[dict[str, Any]],
) -> tuple[list[tuple[str, str, str]], set[str]]:
    """Translate a Pass-through (``virtual``) out port's MAINFLOW edge into node config.

    The next hop is written to the source node's ``config.mainflow_target_node_ref``
    (mutating *node_config*), the edge is dropped, and every synthesized port is
    dropped even when no edge references it. This runs before the components dict
    is built, so a dropped port is never carried onto the component definition.

    A MAINFLOW edge from a declared ``out`` port (START's) is kept as an edge, as
    the platform stores it.

    Returns:
        The kept ``(source_id, target_id, kind)`` edges and the dropped port ids.
    """
    kept_edges: list[tuple[str, str, str]] = []
    synthesized = {str(p.get("id")) for p in raw_ports if p.get("virtual")}
    dropped_out_ports: set[str] = set(synthesized)
    for edge in raw_edges:
        kind = str(edge.get("kind") or "").upper().strip()  # never inferred (VAL-EDGE-KIND-001)
        if not kind:
            raise BundleConfigError(
                f"Edge {edge.get('source_port_id')!r} -> {edge.get('target_port_id')!r} "
                "has no kind; set MAINFLOW or INVOKE explicitly (ORCH-EDGE-KIND)"
            )
        s_id = str(edge.get("source_port_id"))
        t_id = str(edge.get("target_port_id"))
        s_info = port_info.get(s_id)
        t_info = port_info.get(t_id)
        if s_info is None or t_info is None:
            missing = s_id if s_info is None else t_id
            raise BundleConfigError(
                f"{kind} edge {s_id!r} -> {t_id!r} references port {missing!r}, which no "
                "port row declares; the edge cannot be exported (ORCH-EDGE-PORT)"
            )
        s_node = s_info[0]
        if kind == "MAINFLOW" and s_id in synthesized:
            set_mainflow_target(node_config, s_node, t_info[0])
            dropped_out_ports.add(s_id)
            continue
        if s_id in synthesized:
            # The Pass-through out is never exported, so this edge has nowhere to go.
            raise BundleConfigError(
                f"{kind} edge {s_id!r} -> {t_id!r} leaves node {s_node!r} from its "
                "Pass-through (virtual) out port; only a MAINFLOW hop may use it. "
                "Draw a call from a declared tool, state, review or policy port"
            )
        if t_id in synthesized and kind != "MAINFLOW":
            raise BundleConfigError(
                f"{kind} edge {s_id!r} -> {t_id!r} enters node {t_info[0]!r} through its "
                "Pass-through (virtual) port; only a MAINFLOW hop may use it"
            )
        if absorb_synthesized_target(node_config, s_node, t_id, t_info[0], kind, synthesized):
            continue
        kept_edges.append((s_id, t_id, kind))
    return kept_edges, dropped_out_ports
