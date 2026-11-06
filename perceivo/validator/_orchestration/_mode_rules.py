"""Port-mode rules: who sits on the chain and who is called.

- ``VAL-PORT-MODE-001``: a chain hop may not leave or enter a Respond node, and
  a call from a declared call port may not target a Pass-through node.
- ``VAL-PORT-MODE-002``: every Pass-through node lies on the single chain from
  START to END, which reaches END and visits no node twice.
- ``VAL-PORT-MODE-003``: a stored mode is one its component type allows.
- ``VAL-PORT-MODE-004``: a Respond node has a caller, an INVOKE edge into it.

A node with no stored mode takes the one :func:`.._port_modes.derive_modes`
derives from the chain. A chain hop is a MAINFLOW edge or a node's
``config.mainflow_target_node_*``; a nested ORCHESTRATION node's hop stays in
config, so both are read.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from .._port_modes import (
    ALLOWED_MODES,
    PASS_THROUGH,
    RESPOND,
    allowed_mode_text,
    derive_modes,
    mode_message,
    node_label,
    pass_through_message_key,
    stored_mode,
)
from .._report import ValidationCheck
from ._edges import _edge_kind
from ._node_rules import _node_key, _node_type_of
from ._ports import _positional_node_id

#: The declared port types that call another component over an INVOKE edge.
_CALL_PORT_TYPES = frozenset({"tool", "state", "review", "policy"})

#: Config keys a chain hop is stored under, in the order the platform reads them.
_HOP_KEYS = ("mainflow_target_node_ref", "mainflow_target_node_id", "mainflow_target_node_index")


def _check(code: str, title: str, message: str) -> ValidationCheck:
    return ValidationCheck(
        id=code, severity="error", category="graph", title=title, message=message
    )


def _config_hop(config: Any, keys: dict[int, str]) -> Optional[str]:
    """The node a config hop names, or the raw value when it names none."""
    if not isinstance(config, dict):
        return None
    for key in _HOP_KEYS:
        value = config.get(key)
        if value not in (None, ""):
            ref = str(value)
            if ref in keys.values():
                return ref
            return _positional_node_id(ref, keys) or ref
    return None


def _hops(
    nodes: list[dict[str, Any]],
    ports: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    keys: dict[int, str],
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Every chain hop as ``(source, target)``, and each node an INVOKE edge reaches.

    A node is listed as reached once per INVOKE edge, and is in *call_targets* too
    when that edge leaves a declared call port.
    """
    owner = {str(p.get("id")): str(p.get("node_id", "")) for p in ports if isinstance(p, dict)}
    port_type = {
        str(p.get("id")): str(p.get("port_type") or "").lower()
        for p in ports
        if isinstance(p, dict)
    }
    hops: list[tuple[str, str]] = []
    called: list[str] = []
    call_targets: list[str] = []
    for edge in edges:
        source = owner.get(str(edge.get("source_port_id", "")))
        target = owner.get(str(edge.get("target_port_id", "")))
        if source is None or target is None:
            continue
        kind = _edge_kind(edge)
        if kind == "MAINFLOW":
            hops.append((source, target))
        elif kind == "INVOKE":
            called.append(target)
            if port_type.get(str(edge.get("source_port_id", ""))) in _CALL_PORT_TYPES:
                call_targets.append(target)
    wired = {source for source, _ in hops}
    for index, node in enumerate(nodes):
        source = keys[index]
        target = _config_hop(node.get("config"), keys)
        if target is not None and source not in wired:
            hops.append((source, target))
    return hops, called, call_targets


def _walk(
    start: Optional[str], next_hop: dict[str, str], types: dict[str, str]
) -> tuple[list[str], bool, Optional[str]]:
    """The chain from START: the nodes visited, whether END was reached, the stop node."""
    visited: list[str] = []
    current = next_hop.get(start) if start is not None else None
    last = start
    while current is not None and current in types and current not in visited:
        if types[current] == "END":
            return visited, True, None
        visited.append(current)
        last = current
        current = next_hop.get(current)
    return visited, False, current if current in visited else last


def port_mode_checks(
    nodes: list[dict[str, Any]],
    ports: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    node_type: Callable[[Any], str],
) -> list[ValidationCheck]:
    """Every VAL-PORT-MODE finding for one orchestration graph."""
    keys = {i: _node_key(n, i) for i, n in enumerate(nodes)}
    by_key = {keys[i]: n for i, n in enumerate(nodes)}
    types = {keys[i]: _node_type_of(n, keys[i], node_type) for i, n in enumerate(nodes)}
    stored = {
        key: mode
        for key, node in by_key.items()
        if (mode := stored_mode(node.get("config"))) is not None
    }
    hops, called, call_targets = _hops(nodes, ports, edges, keys)
    next_hop: dict[str, str] = {}
    for source, target in hops:
        next_hop.setdefault(source, target)
    starts = [k for k, t in types.items() if t == "START"]
    start = starts[0] if starts else None
    modes = derive_modes(next_hop.get(start) if start else None, next_hop, types, stored)
    judged = {k for k, t in types.items() if t in ALLOWED_MODES}

    def label(key: str) -> str:
        return node_label(by_key[key])

    checks: list[ValidationCheck] = []
    for key in sorted(judged & set(stored)):
        if stored[key] not in ALLOWED_MODES[types[key]]:
            message = mode_message(
                "VAL-PORT-MODE-003", type=types[key], mode=allowed_mode_text(types[key])
            )
            checks.append(_check("VAL-PORT-MODE-003", "Mode not allowed for type", message))

    respond_on_chain: list[str] = []
    for source, target in hops:
        for key in (source, target):
            if key in judged and modes.get(key) == RESPOND and key not in respond_on_chain:
                respond_on_chain.append(key)
    for key in respond_on_chain:
        message = mode_message("VAL-PORT-MODE-001", node=label(key))
        checks.append(_check("VAL-PORT-MODE-001", "Edge does not fit the mode", message))
    for key in dict.fromkeys(call_targets):
        if key in judged and modes.get(key) == PASS_THROUGH:
            code = pass_through_message_key("VAL-PORT-MODE-001.pass_through_target", types[key])
            message = mode_message(code, node=label(key))
            checks.append(_check("VAL-PORT-MODE-001", "Edge does not fit the mode", message))

    if len(starts) == 1 and sum(1 for t in types.values() if t == "END") == 1:
        visited, reached_end, stop = _walk(start, next_hop, types)
        off_chain = [
            k
            for k in by_key
            if k in judged
            and types[k] not in ("START", "END")
            and modes.get(k) == PASS_THROUGH
            and k not in visited
        ]
        if not reached_end and stop is not None and stop in by_key and stop not in off_chain:
            off_chain.insert(0, stop)
        for key in off_chain:
            code = pass_through_message_key("VAL-PORT-MODE-002", types[key])
            message = mode_message(code, node=label(key))
            checks.append(_check("VAL-PORT-MODE-002", "Pass-through node off the chain", message))

    for key in by_key:
        if key in judged and modes.get(key) == RESPOND and types[key] not in ("START", "END"):
            if key not in called and key not in respond_on_chain:
                message = mode_message("VAL-PORT-MODE-004", node=label(key))
                checks.append(_check("VAL-PORT-MODE-004", "Respond node without a caller", message))
    return checks
