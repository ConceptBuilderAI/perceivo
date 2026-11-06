"""Per-node declaration findings: port counts and property types.

- ``ORCH-POLICY``: a POLICY declares at most one ``agent`` or ``tool`` port.
- ``ORCH-OUTPORT``: an FSM declares no out port; an AGENT declares at most one.
- ``ORCH-PROPTYPE``: every port schema type and declaration ``_schema_type`` is
  in the platform's vocabulary.

Each returns ``(stem, title, message)`` findings, numbered by the caller
(``_main._append_graph_findings``). Split out of ``_edges.py`` and ``_main.py``,
which hold the per-edge rules and the entry point.
"""

from __future__ import annotations

from typing import Any, Callable

from .._type_names import (
    invalid_declaration_schema_types,
    invalid_port_schema_types,
    invalid_property_type_message,
)
from ._edges import _POLICY_PORT_TARGETS, Finding, _port_label, _port_type


def policy_port_count_findings(
    ports: list[dict[str, Any]],
    node_type: Callable[[str], str],
) -> list[Finding]:
    """A POLICY declares ONE agent port or ONE tool port at most, never both."""
    by_node: dict[str, list[str]] = {}
    for port in ports:
        node_id = str(port.get("node_id", ""))
        if _port_type(port) in _POLICY_PORT_TARGETS and node_type(node_id) == "POLICY":
            by_node.setdefault(node_id, []).append(_port_label(port))
    return [
        (
            "ORCH-POLICY",
            "POLICY declares more than one agent/tool port",
            f"POLICY node '{node_id}' declares {len(labels)} agent/tool ports "
            f"({', '.join(repr(label) for label in labels)}). A policy may declare one "
            f"agent port or one tool port, never both and never more than one.",
        )
        for node_id, labels in by_node.items()
        if len(labels) > 1
    ]


def declared_out_port_findings(
    ports: list[dict[str, Any]],
    node_type: Callable[[str], str],
) -> list[Finding]:
    """An FSM declares no ``out`` port; an AGENT declares at most one.

    The phantom (``virtual``) out port is the mainflow continuation, not a
    declared port, so it is not counted.
    """
    by_node: dict[str, list[str]] = {}
    for port in ports:
        if _port_type(port) != "out" or port.get("virtual"):
            continue
        node_id = str(port.get("node_id", ""))
        if node_type(node_id) in ("AGENT", "FSM"):
            by_node.setdefault(node_id, []).append(_port_label(port))
    findings: list[Finding] = []
    for node_id, labels in by_node.items():
        category = node_type(node_id)
        named = ", ".join(repr(label) for label in labels)
        if category == "FSM":
            findings.append(
                (
                    "ORCH-OUTPORT",
                    "FSM declares an out port",
                    f"FSM node '{node_id}' declares {len(labels)} out port(s) ({named}). An "
                    f"FSM has in, policy and state ports only. REMEDY: dispatch through a "
                    f"state port, and continue the mainflow through "
                    f"config.mainflow_target_node_ref.",
                )
            )
        elif len(labels) > 1:
            findings.append(
                (
                    "ORCH-OUTPORT",
                    "AGENT declares more than one out port",
                    f"AGENT node '{node_id}' declares {len(labels)} out ports ({named}). An "
                    f"AGENT has one out port, for stacked (hierarchical) reasoning.",
                )
            )
    return findings


def property_type_findings(
    nodes: list[dict[str, Any]], ports: list[dict[str, Any]]
) -> list[Finding]:
    """Return every port schema type and declaration ``_schema_type`` outside the vocabulary.

    The platform validates the same values on write and refuses a non-canonical
    spelling (``number``, ``int``, ``double``) with HTTP 400 rather than rewriting
    it. A declaration's widget ``type`` is not judged: ``number`` is a legitimate
    numeric editor there.
    """
    findings: list[Finding] = []
    for port in ports:
        if not isinstance(port, dict):
            continue
        for path, value in invalid_port_schema_types(port, f"port '{port.get('id', '')}'"):
            findings.append(
                (
                    "ORCH-PROPTYPE",
                    "Invalid property type",
                    invalid_property_type_message(value, path),
                )
            )
    for node in nodes:
        if not isinstance(node, dict):
            continue
        for path, value in invalid_declaration_schema_types(
            node.get("config"), f"node '{node.get('id', '')}'"
        ):
            findings.append(
                (
                    "ORCH-PROPTYPE",
                    "Invalid property type",
                    invalid_property_type_message(value, path),
                )
            )
    return findings
