"""Per-edge structural rules the platform enforces on import.

- ``ORCH-DIR``: source and target direction.
- ``ORCH-FSM``: FSM state ports reach only
  AGENT/FSM/ADAPTER/ORCHESTRATION/TOOL/REVIEW.
- ``ORCH-POLICY``: a POLICY declares at most one ``agent`` or ``tool`` port; the
  agent port reaches only an AGENT, the tool port only a TOOL.
- ``ORCH-MFOUT``: no declared AGENT/TOOL ``out``/``tool``/``review``/``agent`` port, nor
  an ORCHESTRATION's exposed port of those types, reaches END, whatever the edge kind.
- ``ORCH-EDGE-KIND``: every edge states its kind; a missing kind is never inferred.
- ``ORCH-BIDIR``: state/policy port pairing.

The per-node port-count rules (``ORCH-OUTPORT`` and the POLICY port count) live
in ``_declaration_findings.py``. Who may sit on the chain, and how a chain hop
meets a called component, are the port-mode rules (``_mode_rules``).

The platform's single-edge-per-port rule is not applied here, because the
platform stores the chain in node config while an SDK project materializes it as
MAINFLOW edges: counting MAINFLOW edges here would reject graphs the platform
accepts.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

from ._constants import VALID_PORT_TYPES_BY_CATEGORY

# A finding: (check-id stem, title, message).
Finding = tuple[str, str, str]

# Mirrors perceivo._bundle.component._DIR_BY_PORT_TYPE, which is how the platform
# assigns a component port's direction when the manifest does not state one.
_DIR_BY_PORT_TYPE: dict[str, str] = {
    "external_in": "IN",
    "in": "IN",
    "out": "OUT",
    "tool": "OUT",
    "policy": "OUT",
    "state": "OUT",
    "review": "OUT",
    "external_out": "OUT",
    "agent": "OUT",
}

# Port types that may source an edge despite an IN direction: they invoke a
# handler rather than carrying flow.
_INVOKE_PORT_TYPES = ("state", "policy", "tool", "agent")

# What an FSM ``state`` port may dispatch to (wiring rule C). A nested
# ORCHESTRATION may run on the chain, so a state may run it.
_FSM_STATE_TARGETS = frozenset({"AGENT", "FSM", "ADAPTER", "ORCHESTRATION", "TOOL", "REVIEW"})

# A POLICY's one extra port and the component type it reaches (wiring rule D).
_POLICY_PORT_TARGETS = {"agent": "AGENT", "tool": "TOOL"}

# Bidirectional port types: these must connect to other bidirectional ports.
_BIDIRECTIONAL_PORT_TYPES = frozenset({"state", "policy"})

# Platform ``VAL-MAINFLOW-OUT-001`` parity (web ``isBidirectionalPortIntoMainflow``): these
# source kinds may not wire these declared port types into END, whatever the edge
# kind. Only the phantom (``virtual``) continuation or an ``in`` port reaches END.
# Non-END targets are unchanged. For an ORCHESTRATION only its exposed ports count:
# one keyed ``<inner node id>.<port key>`` carries the inner port's ``port_type``
# (the platform's ``template_exposure_keys``); its own continuation port is not one.
_END_REFUSED_SOURCES = frozenset({"AGENT", "TOOL", "ORCHESTRATION"})
_END_REFUSED_PORT_TYPES = frozenset({"out", "tool", "review", "agent"})


def port_direction(port: dict[str, Any]) -> str:
    """The port's direction, derived from ``port_type`` when not stated.

    Mirrors the platform's own derivation so a port that omits ``direction``
    is judged the same way here as it is on import.
    """
    explicit = str(port.get("direction") or "").upper()
    if explicit in ("IN", "OUT", "BIDIR"):
        return explicit
    return _DIR_BY_PORT_TYPE.get(str(port.get("port_type") or "").lower(), "IN")


def _port_type(port: dict[str, Any]) -> str:
    return str(port.get("port_type") or "").lower()


def _edge_kind(edge: dict[str, Any]) -> str:
    """The edge's kind, tolerating both the ``kind`` and ``edge_kind`` spellings.

    Returns ``""`` when the edge carries neither: the kind is never inferred, and
    ``ORCH-EDGE-KIND`` reports the edge by name.
    """
    return str(edge.get("kind") or edge.get("edge_kind") or "").upper().strip()


def _edge_name(edge: dict[str, Any], source: dict[str, Any], target: dict[str, Any]) -> str:
    """A name for an edge an author can find: its id, else its two ports."""
    if edge.get("id"):
        return str(edge["id"])
    return (
        f"{source.get('node_id', '?')}.{_port_label(source)} -> "
        f"{target.get('node_id', '?')}.{_port_label(target)}"
    )


def _missing_kind_finding(
    edge: dict[str, Any], source: dict[str, Any], target: dict[str, Any]
) -> Finding:
    return (
        "ORCH-EDGE-KIND",
        "Edge has no kind",
        f"[VAL-EDGE-KIND-001] Edge '{_edge_name(edge, source, target)}' has no kind. Every "
        "edge must state its kind (MAINFLOW, INVOKE, DATA, ...); the validator never "
        "infers one. REMEDY: set kind (edge_kind in a bundle) on this edge. To continue "
        "the chain from a Pass-through node, set config.mainflow_target_node_ref instead "
        "of drawing an edge from a declared out port.",
    )


def _port_label(port: dict[str, Any]) -> str:
    return str(port.get("key") or port.get("name") or port.get("id") or "?")


def _direction_findings(source: dict[str, Any], target: dict[str, Any]) -> list[Finding]:
    """Source must be OUT/BIDIR (or an invoke port); target must be IN/BIDIR."""
    findings: list[Finding] = []

    src_dir = port_direction(source)
    src_type = _port_type(source)

    # A chain hop leaves a Pass-through node's ``virtual`` out port, never its IN.
    source_ok = src_dir in ("OUT", "BIDIR") or src_type in _INVOKE_PORT_TYPES
    if not source_ok:
        findings.append(
            (
                "ORCH-DIR",
                "Invalid edge source direction",
                f"Source port '{_port_label(source)}' must be OUT, bidirectional, or an "
                f"invoke port (state/policy/tool): direction={src_dir}, "
                f"port_type={src_type or 'unset'}.",
            )
        )

    tgt_dir = port_direction(target)
    if tgt_dir not in ("IN", "BIDIR"):
        findings.append(
            (
                "ORCH-DIR",
                "Invalid edge target direction",
                f"Target port '{_port_label(target)}' must be IN or bidirectional: "
                f"direction={tgt_dir}.",
            )
        )
    return findings


def _fsm_state_finding(
    source: dict[str, Any], source_type: str, target_type: str
) -> Finding | None:
    """An FSM ``state`` port dispatches only to AGENT/FSM/ADAPTER/TOOL/REVIEW, whatever the kind."""
    if source_type != "FSM" or _port_type(source) != "state" or not target_type:
        return None
    if target_type in _FSM_STATE_TARGETS:
        return None
    allowed = ", ".join(sorted(_FSM_STATE_TARGETS))
    return (
        "ORCH-FSM",
        "Invalid FSM state connection",
        f"FSM state port '{_port_label(source)}' on node '{source.get('node_id', '')}' may "
        f"connect only to {allowed} (found target: {target_type}). REMEDY: reach a "
        f"POLICY through the FSM's policy port, and continue the chain through "
        f"config.mainflow_target_node_ref, not a state port.",
    )


def _policy_port_finding(
    source: dict[str, Any], source_type: str, target_type: str
) -> Finding | None:
    """A POLICY's ``agent`` port reaches only an AGENT; its ``tool`` port only a TOOL."""
    if source_type != "POLICY" or not target_type:
        return None
    wanted = _POLICY_PORT_TARGETS.get(_port_type(source))
    if wanted is None or target_type == wanted:
        return None
    return (
        "ORCH-POLICY",
        "Invalid POLICY port connection",
        f"POLICY {_port_type(source)} port '{_port_label(source)}' on node "
        f"'{source.get('node_id', '')}' may connect only to a {wanted} (found target: "
        f"{target_type}). A policy's agent port reaches an AGENT and its tool port "
        f"reaches a TOOL.",
    )


def _end_port_finding(source: dict[str, Any], source_type: str, target_type: str) -> Finding | None:
    """A declared call-group port of an AGENT/TOOL, or an ORCHESTRATION's exposed one,
    never reaches END."""
    ptype = _port_type(source)
    if (
        target_type != "END"
        or source_type not in _END_REFUSED_SOURCES
        or ptype not in _END_REFUSED_PORT_TYPES
        or source.get("virtual")
        or (source_type == "ORCHESTRATION" and not _is_exposed_port(source))
    ):
        return None
    node_id = str(source.get("node_id", ""))
    return (
        "ORCH-MFOUT",
        "Declared port wired into END",
        f"[VAL-MAINFLOW-OUT-001] The '{_port_label(source)}' {ptype} port of {source_type} "
        f"node '{node_id}' is wired into END. A declared {ptype} port gets no response "
        f"back on the mainflow, so it must not end it. REMEDY: delete this edge and end "
        f"the mainflow through the node's mainflow (phantom) out port, "
        f"config.mainflow_target_node_ref on node '{node_id}' naming the END node.",
    )


def _is_exposed_port(port: dict[str, Any]) -> bool:
    """True for an ORCHESTRATION's exposed port, keyed ``<inner node id>.<port key>``.

    Any ``.`` in the key, exactly as the platform's ``is_exposure_key``: the merged
    port's key ``orchestration`` and a node's own continuation port carry none.
    """
    key = port.get("key") or port.get("name")
    return isinstance(key, str) and "." in key


def _bidir_findings(
    source: dict[str, Any],
    target: dict[str, Any],
    edge_kind: str,
) -> list[Finding]:
    """``state``/``policy`` ports must pair with ``state``/``policy`` ports.

    INVOKE edges are exempt: an FSM state or policy port dispatches to a handler
    whose IN port is unidirectional, which is the normal INVOKE pattern.
    """
    if edge_kind == "INVOKE":
        return []

    source_is_bidir = _port_type(source) in _BIDIRECTIONAL_PORT_TYPES
    target_is_bidir = _port_type(target) in _BIDIRECTIONAL_PORT_TYPES
    if source_is_bidir == target_is_bidir:
        return []

    if source_is_bidir:
        message = (
            f"Port type mismatch: bidirectional port '{_port_label(source)}' cannot "
            f"connect to unidirectional port '{_port_label(target)}'."
        )
    else:
        message = (
            f"Port type mismatch: unidirectional port '{_port_label(source)}' cannot "
            f"connect to bidirectional port '{_port_label(target)}'."
        )
    return [("ORCH-BIDIR", "Port type mismatch", message)]


def edge_rule_findings(
    edge: dict[str, Any],
    port_map: Mapping[str, dict[str, Any]],
    node_type: Callable[[str], str],
) -> list[Finding]:
    """Return every structural finding for one edge, in the platform's order."""
    source = port_map.get(str(edge.get("source_port_id", "")))
    target = port_map.get(str(edge.get("target_port_id", "")))
    if not source or not target:
        return []

    edge_kind = _edge_kind(edge)
    source_type = node_type(str(source.get("node_id", "")))
    target_type = node_type(str(target.get("node_id", "")))

    findings: list[Finding] = []
    if not edge_kind:
        findings.append(_missing_kind_finding(edge, source, target))
    findings += _direction_findings(source, target)

    for finding in [
        _fsm_state_finding(source, source_type, target_type),
        _policy_port_finding(source, source_type, target_type),
        _end_port_finding(source, source_type, target_type),
    ]:
        if finding:
            findings.append(finding)

    findings.extend(_bidir_findings(source, target, edge_kind))
    return findings


def port_type_findings(
    ports: list[dict[str, Any]],
    node_type: Callable[[str], str],
) -> list[Finding]:
    """Report ports whose ``port_type`` is illegal for their node's component category.

    The legal types come from ``VALID_PORT_TYPES_BY_CATEGORY`` in ``_constants``.
    A ``virtual`` port is a Pass-through out on the placement, not a declared
    port, so it is not judged.
    """
    findings: list[Finding] = []
    for port in ports:
        ptype = _port_type(port)
        if not ptype or port.get("virtual"):
            continue
        category = node_type(str(port.get("node_id", "")))
        allowed = VALID_PORT_TYPES_BY_CATEGORY.get(category)
        if not allowed or ptype in allowed:
            continue
        findings.append(
            (
                "ORCH-PORTTYPE",
                "Invalid port type for component",
                f"Invalid port_type '{ptype}' on {category} component "
                f"(port '{_port_label(port)}'). {category} allows: {sorted(allowed)}.",
            )
        )
    return findings
