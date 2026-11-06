"""Port modes in the builder: the Pass-through out port, and edges refused at write time.

A node placed in Pass-through mode hands its result on along the chain through
an out port its manifest never declares. The builder gives such a node a
placement-only out port marked ``virtual``, the spelling the bundle reader uses
for a ``config.mainflow_target_node_ref`` hop, and ``publish`` writes the hop
back into that config.

:meth:`Orchestration.add_edge` refuses at write time the edges ``validate()``
would reject for a node's mode: a chain hop into or out of a Respond node, a call
into a Pass-through node, a second successor of a Pass-through node, and an edge
from a port type its component may not have. A node with no stored mode is not
refused here; its mode is derived from the chain when it is validated.

It also refuses a second edge on any port (``ORCH-MULTI``): a port connects to one
and only one edge, and a config hop occupies its source's Pass-through out and
its target's ``in`` port. The auto START / END refuse to fan out the same way.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Optional

from ...types.errors import ConfigurationError
from ...validator._exposed_in import (
    EXPOSED_IN_CODE,
    exposed_in_message,
    is_exposed_in,
    landing_in,
    port_key,
)
from ...validator._port_modes import (
    ALLOWED_MODES,
    MODES,
    PASS_THROUGH,
    RESPOND,
    allowed_mode_text,
    mode_message,
    node_label,
    pass_through_message_key,
    stored_mode,
)
from ...validator._port_rules import _ZERO_BUDGET_REASON
from ._models import Node

if TYPE_CHECKING:
    from ._orchestration import Orchestration

#: Port types that call another component over an INVOKE edge.
_CALL_PORT_TYPES = frozenset({"tool", "state", "review", "policy"})

#: Types that may hand on through a placement-only out port. A nested
#: ORCHESTRATION node keeps its hop in config instead.
_VIRTUAL_OUT_TYPES = frozenset({"AGENT", "FSM", "ADAPTER", "TOOL"})

#: The port types the port modes took away from a component type.
_REMOVED_PORTS = (("AGENT", "out"), ("ADAPTER", "state"))


class PortModeError(ConfigurationError, ValueError):
    """An edge or a mode the node's port mode does not allow.

    ``code`` is the validator rule that would report it.
    """

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _label(node: Node) -> str:
    return node_label({"name": node.name, "config": node.config, "id": node.id})


def checked_mode(component_type: str, mode: Optional[str]) -> Optional[str]:
    """*mode* when *component_type* may run in it; raise otherwise. None passes."""
    if mode is None:
        return None
    if mode not in MODES:
        raise PortModeError(
            "VAL-PORT-MODE-003",
            f"add_node: mode must be one of {', '.join(MODES)}, not {mode!r}.",
        )
    allowed = ALLOWED_MODES.get(component_type)
    if allowed is not None and mode not in allowed:
        raise PortModeError(
            "VAL-PORT-MODE-003",
            mode_message(
                "VAL-PORT-MODE-003",
                type=component_type,
                mode=allowed_mode_text(component_type),
            ),
        )
    return mode


def _write_mode(node: Node) -> Optional[str]:
    """The mode *node* is known to run in: its stored mode, else the one its type fixes."""
    stored = stored_mode(node.config)
    if stored is not None:
        return stored
    allowed = ALLOWED_MODES.get(node.component_type, ())
    return allowed[0] if len(allowed) == 1 else None


def hands_on_virtually(node: Node, out_port_types: frozenset[str]) -> bool:
    """Whether *node* chains through a placement-only out port: it declares none.

    A placement-only port added by an earlier edge is not a declared one, so a
    second chain edge reaches the same port and is judged by the mode rules.
    """
    if node.component_type not in _VIRTUAL_OUT_TYPES:
        return False
    return not any(
        p.get("port_type") in out_port_types and not p.get("virtual") for p in node.ports
    )


def pass_through_out(orch: Orchestration, node: Node) -> dict[str, Any]:
    """*node*'s placement-only out port, added on first use."""
    port_id = f"virtual_{node.id}_out"
    for port in node.ports:
        if port.get("id") == port_id:
            return port
    port = {
        "id": port_id,
        "node_id": node.id,
        "name": "output",
        "key": "output",
        "direction": "out",
        "port_type": "out",
        "virtual": True,
    }
    node.ports.append(port)
    orch._port_registry[port_id] = node.id
    return port


def _has_successor(orch: Orchestration, node: Node) -> bool:
    if node.config.get("mainflow_target_node_ref"):
        return True
    owned = {str(p.get("id")) for p in node.ports}
    return any(e.kind == "MAINFLOW" and e.source_port_id in owned for e in orch.edges)


def refuse_edge(
    orch: Orchestration,
    source: Node,
    target: Node,
    source_port: dict[str, Any],
    kind: str,
    target_port: Optional[dict[str, Any]] = None,
) -> None:
    """Raise :class:`PortModeError` when the edge breaks a mode or a port budget.

    The mode checks run first, so their codes win over ``ORCH-MULTI``. An edge
    onto a template's exposed ``in`` is refused before either (``ORCH-EXPOSED-IN``;
    relax point: when the platform routes exposed ports).
    """
    for node, port in ((source, source_port), (target, target_port)):
        if port is not None and is_exposed_in(port, node.component_type):
            raise PortModeError(EXPOSED_IN_CODE, exposed_in_message(port_key(port)))
    port_type = str(source_port.get("port_type") or "")
    if not source_port.get("virtual") and (source.component_type, port_type) in _REMOVED_PORTS:
        reason = _ZERO_BUDGET_REASON[(source.component_type, port_type)]
        raise PortModeError(
            "PORT-RULE",
            f"{source.component_type} cannot have {port_type.upper()} ports{reason}.",
        )
    if port_type in _CALL_PORT_TYPES:
        if _write_mode(target) == PASS_THROUGH:
            raise PortModeError(
                "VAL-PORT-MODE-001",
                mode_message(
                    pass_through_message_key(
                        "VAL-PORT-MODE-001.pass_through_target", target.component_type
                    ),
                    node=_label(target),
                ),
            )
    elif kind == "MAINFLOW":
        for node in (source, target):
            if _write_mode(node) == RESPOND:
                raise PortModeError(
                    "VAL-PORT-MODE-001", mode_message("VAL-PORT-MODE-001", node=_label(node))
                )
        if stored_mode(source.config) == PASS_THROUGH and _has_successor(orch, source):
            code = pass_through_message_key("VAL-PORT-MODE-002", target.component_type)
            raise PortModeError("VAL-PORT-MODE-002", mode_message(code, node=_label(target)))
    if target_port is not None:
        refuse_second_edge(orch, (source, source_port), (target, target_port))


def _occupied_ports(orch: Orchestration) -> set[str]:
    """Every port id an edge or a config hop already uses.

    As in the validator, a hop is skipped only when a MAINFLOW edge from its node
    already reaches its target; it leaves the node's declared out port, else its
    Pass-through out.
    """
    registry = orch._port_registry
    taken = {pid for e in orch.edges for pid in (e.source_port_id, e.target_port_id)}
    wired = {
        (registry.get(e.source_port_id), registry.get(e.target_port_id))
        for e in orch.edges
        if e.kind == "MAINFLOW"
    }
    for node in orch.nodes.values():
        target = orch.nodes.get(str(node.config.get("mainflow_target_node_ref") or ""))
        if target is None or (node.id, target.id) in wired:
            continue
        declared = [p for p in node.ports if p.get("port_type") == "out" and not p.get("virtual")]
        taken.add(str(declared[0]["id"]) if declared else f"virtual_{node.id}_out")
        landing = landing_in(target.ports)
        if landing is not None:
            taken.add(str(landing["id"]))
    return taken


def refuse_second_edge(
    orch: Orchestration,
    source: tuple[Node, dict[str, Any]],
    target: tuple[Node, dict[str, Any]],
) -> None:
    """Raise ``ORCH-MULTI`` when either endpoint port already has an edge or a hop."""
    taken = _occupied_ports(orch)
    for node, port in (source, target):
        if str(port.get("id")) in taken:
            raise PortModeError(
                "ORCH-MULTI",
                f"Port '{node.name}.{port.get('name')}' already has an edge (max 1).",
            )


def loose_ends(orch: Orchestration, nodes: Iterable[Node], linked: set[str]) -> list[Node]:
    """The body nodes of *nodes* not in *linked* that an auto START / END would wire.

    A node an INVOKE edge calls is never a root or a leaf: it answers its caller
    and sits off the chain.
    """
    called = {orch._port_registry.get(e.target_port_id) for e in orch.edges if e.kind == "INVOKE"}
    return [
        n
        for n in nodes
        if n.component_type not in ("START", "END") and n.id not in linked and n.id not in called
    ]


def refuse_endpoint_fan(orch: Orchestration, *, start: bool, end: bool) -> None:
    """Refuse an auto START with 2+ roots or an auto END with 2+ leaves.

    A port connects to one edge, so START can feed one node and END receive
    one. Checked before either endpoint is added, so a refusal changes nothing.
    """
    has_in, has_out = orch._mainflow_endpoints()
    for wanted, endpoint, linked, side, hint in (
        (start, "START", has_in, "roots", "entry"),
        (end, "END", has_out, "leaves", "exit"),
    ):
        loose = [n.name for n in loose_ends(orch, orch.nodes.values(), linked)]
        if wanted and len(loose) > 1:
            raise PortModeError(
                "ORCH-MULTI",
                f"{endpoint} can connect to only one node; {side}: {', '.join(loose)}. "
                f"Add one {hint} node or wire {endpoint} yourself.",
            )
