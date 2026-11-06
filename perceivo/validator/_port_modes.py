"""Port modes: whether a placed component sits on the chain or is called.

Every placed component runs in one of two modes, stored as ``config.mode``:

* ``pass_through``: it receives from its predecessor on the chain from START to
  END and hands its result to its successor, through a one-way in and a one-way
  out. The out port is never declared in a manifest; it exists only on the
  placement.
* ``respond``: it is called over an INVOKE edge from another component's
  TOOL/STATE/REVIEW/POLICY port and returns to that caller through its single
  bidirectional in port.

A stored mode is kept verbatim, never coerced; a mode its type does not allow is
a validation finding, not a rewrite. A row with no stored mode has one derived
from the chain (:func:`derive_modes`).

These tables match the shared ``orchestration_port_modes.json`` fixture.
"""

from __future__ import annotations

from typing import Any, Optional

PASS_THROUGH = "pass_through"
RESPOND = "respond"

MODES = (PASS_THROUGH, RESPOND)

#: The config key a placement's mode is stored under.
MODE_KEY = "mode"

#: The word the builder and the messages use for each mode.
MODE_LABELS = {PASS_THROUGH: "Pass-through", RESPOND: "Respond"}

#: The modes each component type may run in.
ALLOWED_MODES: dict[str, tuple[str, ...]] = {
    "START": (PASS_THROUGH,),
    "END": (PASS_THROUGH,),
    "AGENT": (PASS_THROUGH, RESPOND),
    "FSM": (PASS_THROUGH, RESPOND),
    "ADAPTER": (PASS_THROUGH,),
    "ORCHESTRATION": (PASS_THROUGH, RESPOND),
    "TOOL": (PASS_THROUGH, RESPOND),
    "POLICY": (RESPOND,),
    "REVIEW": (RESPOND,),
}

#: The mode a new placement takes when none is chosen.
DEFAULT_MODE: dict[str, str] = {
    "START": PASS_THROUGH,
    "END": PASS_THROUGH,
    "AGENT": RESPOND,
    "FSM": RESPOND,
    "ADAPTER": PASS_THROUGH,
    "ORCHESTRATION": RESPOND,
    "TOOL": RESPOND,
    "POLICY": RESPOND,
    "REVIEW": RESPOND,
}

MODE_MESSAGES: dict[str, str] = {
    "VAL-PORT-MODE-001": (
        "{node} is in Respond mode and returns to its caller. To put it on the chain, "
        "switch it to Pass-through; to call it, connect it from a TOOL/STATE port."
    ),
    "VAL-PORT-MODE-001.pass_through_target": (
        "{node} is Pass-through and sits on the chain. To call it from a TOOL/STATE "
        "port, switch it to Respond."
    ),
    "VAL-PORT-MODE-001.fixed_pass_through": (
        "{node} always runs Pass-through and cannot be called. Put it on the chain, and "
        "connect the TOOL/STATE port to a TOOL instead."
    ),
    "VAL-PORT-MODE-002": (
        "{node} is Pass-through but not on the chain from START to END. Connect it in "
        "the chain or switch it to Respond."
    ),
    "VAL-PORT-MODE-002.fixed_pass_through": (
        "{node} always runs Pass-through but is not on the chain from START to END. "
        "Connect it in the chain."
    ),
    "VAL-PORT-MODE-003": "{type} can only run in {mode} mode.",
    "VAL-PORT-MODE-004": "{node} is in Respond mode but nothing calls it.",
}


def node_label(node: dict[str, Any]) -> str:
    """The name a message gives a node: its name, then its config label, then its id."""
    config = node.get("config")
    label = config.get("label") if isinstance(config, dict) else None
    for value in (node.get("name"), label, node.get("id")):
        if value not in (None, ""):
            return str(value)
    return "?"


def mode_message(code: str, **fields: str) -> str:
    """The message for *code*, filled from *fields*."""
    return MODE_MESSAGES[code].format(**fields)


def pass_through_message_key(code: str, component_type: Optional[str]) -> str:
    """The message key for a Pass-through finding on a node of *component_type*.

    A type that cannot run Respond takes the ``<code>.fixed_pass_through``
    wording, which does not offer a switch to Respond; any other type keeps
    *code*.
    """
    allowed = ALLOWED_MODES.get(component_type or "")
    if allowed is None or RESPOND in allowed:
        return code
    return code.split(".", 1)[0] + ".fixed_pass_through"


def allowed_mode_text(component_type: str) -> str:
    """The modes *component_type* allows, as the VAL-PORT-MODE-003 message names them."""
    allowed = ALLOWED_MODES.get(component_type, MODES)
    return " or ".join(MODE_LABELS[mode] for mode in allowed)


def stored_mode(config: Any) -> Optional[str]:
    """The mode a node config stores, verbatim; None when it stores none."""
    if not isinstance(config, dict):
        return None
    value = config.get(MODE_KEY)
    return None if value in (None, "") else str(value)


def derive_modes(
    start_to: Optional[str],
    next_hop: dict[str, str],
    node_types: dict[str, str],
    stored: dict[str, str],
) -> dict[str, str]:
    """Each node's mode: the stored one, else the one its type fixes, else the chain's.

    *start_to* is the node START hands on to; *next_hop* maps a node to the node
    it hands on to; *node_types* maps every node to its upper-cased type. The
    walk from START follows each node's next hop and stops at END, at the first
    revisit, at a hop naming no node, or at a node with no next hop. A node the
    walk visits is ``pass_through``; any other is ``respond``. START, END and
    ADAPTER are always ``pass_through``, on the walk or off it, and POLICY and
    REVIEW always ``respond`` unless a mode is stored.
    """
    visited: set[str] = set()
    current = start_to
    while (
        current is not None
        and current in node_types
        and node_types[current] != "END"
        and current not in visited
    ):
        visited.add(current)
        current = next_hop.get(current)

    modes: dict[str, str] = {}
    for node_id, ntype in node_types.items():
        if node_id in stored:
            modes[node_id] = stored[node_id]
        elif len(ALLOWED_MODES.get(ntype, ())) == 1:
            modes[node_id] = ALLOWED_MODES[ntype][0]
        else:
            modes[node_id] = PASS_THROUGH if node_id in visited else RESPOND
    return modes
