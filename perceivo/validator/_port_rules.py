"""Port count rules from the platform's one budget table, and the manifest port reader.

The budgets are the platform's ``ORCHESTRATION_PORT_RULES``, read from the vendored
platform validator (:mod:`perceivo.validator._platform`); there is no SDK copy of
the table. :func:`validate_port_rules` counts ports exactly as the platform does
and words each finding as the platform words it. Component validation does not
call it (the platform validator judges a component's ports itself); it judges the
components of a bundle as ``publish`` will build them.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from ._platform.services.component_validation.ast_utils import extract_payload_ports
from ._platform.services.component_validation.policy import (
    ALL_COMPONENT_TYPES as _PLATFORM_TYPES,
)
from ._platform.services.component_validation.policy import (
    ORCHESTRATION_PORT_RULES,
    POLICY_EXTRA_PORT_TYPES,
    normalize_component_type,
)
from ._report import ValidationCheck

#: The only two directions the platform stores.
_CANONICAL_DIRECTIONS = ("IN", "OUT")


def known_type(component_type: str) -> bool:
    """Whether the platform knows *component_type*, matched in any case as it matches."""
    return normalize_component_type(component_type) in _PLATFORM_TYPES


def _direction_findings(ports: list[dict[str, Any]], add: Callable[[str], None]) -> None:
    """Report any port whose ``direction`` is not exactly IN or OUT.

    The platform stores only those two. A sectioned manifest never trips this (the
    section fixes the direction); a hand-written port list can.
    """
    for port in ports:
        direction = port.get("direction")
        if direction is None or direction in _CANONICAL_DIRECTIONS:
            continue
        name = port.get("key") or port.get("port_name") or port.get("name") or "?"
        add(
            f"Port '{name}' declares direction {direction!r}; the platform "
            f"accepts only 'IN' or 'OUT'"
        )


def budget_findings(component_type: str, ports: list[dict[str, Any]]) -> list[str]:
    """The platform's port-count findings for *ports*, in its words and its order."""
    ctype = normalize_component_type(component_type)
    _, counts = extract_payload_ports([p for p in ports if isinstance(p, dict)] or None)
    findings: list[str] = []
    for port_type, expected in ORCHESTRATION_PORT_RULES.get(ctype, {}).items():
        actual = int(counts.get(str(port_type), 0))
        if isinstance(expected, int):
            if actual != expected:
                reason = (
                    _ZERO_BUDGET_REASON.get((ctype, str(port_type)), "") if not expected else ""
                )
                findings.append(
                    f"{ctype} requires {expected} '{port_type}' ports{reason}; found {actual}."
                )
        elif isinstance(expected, dict):
            low = int(expected.get("min", 0))
            high = int(expected.get("max", low))
            if actual < low or actual > high:
                findings.append(f"{ctype} allows {low}-{high} '{port_type}' ports; found {actual}.")
    if ctype == "POLICY":
        present = [t for t in POLICY_EXTRA_PORT_TYPES if int(counts.get(t, 0)) > 0]
        # One of each: the per-type caps above already reported two of one type.
        if len(present) > 1:
            extra = sum(int(counts.get(t, 0)) for t in present)
            findings.append(
                f"POLICY may declare one 'agent' port or one 'tool' port, never both; "
                f"found {extra}."
            )
    return findings


def validate_port_rules(
    component_type: str,
    ports: list[dict[str, Any]],
    fsm_states: Optional[list[str]] = None,
) -> list[ValidationCheck]:
    """Validate *ports* against the platform's budget for *component_type*.

    A type the platform sets no budget for yields no count finding. *fsm_states* is
    accepted for compatibility and ignored: the platform has no state-count rule.
    """
    del fsm_states
    checks: list[ValidationCheck] = []

    def _add(msg: str) -> None:
        checks.append(
            ValidationCheck(
                id=f"PORT-RULE-{len(checks) + 1:03d}",
                severity="error",
                category="interface",
                title="Port rule violation",
                message=msg,
            )
        )

    _direction_findings(ports, _add)
    for message in budget_findings(component_type, ports):
        _add(message)
    # The budgets count only the types they name; an ADAPTER has one port, its IN,
    # so a port of any other type is still one too many.
    if normalize_component_type(component_type) == "ADAPTER" and not checks and len(ports) != 1:
        _add(f"ADAPTER must have exactly 1 port, its IN (found {len(ports)})")
    return checks


#: Why a component type has no port of a type the platform budgets at zero for it,
#: for the builder's write-time refusal of an edge from such a port.
_ZERO_BUDGET_REASON: dict[tuple[str, str], str] = {
    ("AGENT", "out"): (
        " (agents don't branch; use Pass-through mode to chain, or a 2-state FSM to cascade)"
    ),
    ("ADAPTER", "state"): " (an ADAPTER transforms; route with an FSM+POLICY)",
}


#: port_type -> IN/OUT. Only ``in`` and ``external_in`` are IN; the control ports
#: (tool/policy/state/review) are all INVOKE sources.
_DIRECTION_BY_PORT_TYPE: dict[str, str] = {
    "external_in": "IN",
    "in": "IN",
    "out": "OUT",
    "tool": "OUT",
    "policy": "OUT",
    "state": "OUT",
    "external_out": "OUT",
    "review": "OUT",
    "agent": "OUT",
}

# Manifest port sections -> (port_type, IN/OUT direction). A copy of the bundler's
# section tables, so ``validator`` stays independent of ``_bundle``.
_MANIFEST_PORT_SECTIONS: dict[str, tuple[str, str]] = {
    "input_ports": ("in", "IN"),
    "output_ports": ("out", "OUT"),
    "tool_ports": ("tool", "OUT"),
    "policy_ports": ("policy", "OUT"),
    "state_ports": ("state", "OUT"),
    "review_ports": ("review", "OUT"),
    "external_in_port": ("external_in", "IN"),
    "external_out_port": ("external_out", "OUT"),
}

#: Sections whose items may name their own ``port_type`` (the table value is the
#: default). The control sections above are fixed by the section they sit in.
_TYPED_SECTIONS = ("input_ports", "output_ports")

#: The keys a port item carries its name under, in the order the platform tries them.
_PORT_NAME_KEYS = ("port_name", "key", "name")


def _manifest_ports(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Every port a manifest declares, as rule-ready dicts.

    A component manifest declares ports in sections: ``input_ports`` /
    ``output_ports`` / ``tool_ports`` / ``policy_ports`` / ``state_ports`` /
    ``review_ports`` lists plus ``external_in_port`` / ``external_out_port``.
    The section fixes the port type and direction; the item carries no
    ``direction`` field.

    Returns dicts carrying ``key``, ``port_type`` and ``direction``, the three
    fields :func:`validate_port_rules` groups on.
    """
    return _sectioned_manifest_ports(parsed)


def _manifest_port_entry(item: dict[str, Any], port_type: str, direction: str) -> dict[str, Any]:
    """One rule-ready port dict; the name is the first non-blank name key."""
    key = ""
    for candidate in _PORT_NAME_KEYS:
        value = item.get(candidate)
        if isinstance(value, str) and value.strip():
            key = value.strip()
            break
    return {"key": key, "port_type": port_type, "direction": direction}


def _manifest_section_items(parsed: dict[str, Any], section: str) -> list[Any]:
    """A section's items under either spelling; ``[]`` if absent or not a list."""
    # The platform reads the singular and plural spelling of each section
    # interchangeably.
    alias = section[:-1] if section.endswith("s") else section + "s"
    block = parsed.get(section)
    if block is None:
        block = parsed.get(alias)
    if block is None:
        return []
    items = [block] if isinstance(block, dict) else block
    return items if isinstance(items, list) else []


def _sectioned_manifest_ports(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Ports from the canonical sectioned form, in section-table order."""
    ports: list[dict[str, Any]] = []
    for section, (port_type, direction) in _MANIFEST_PORT_SECTIONS.items():
        for item in _manifest_section_items(parsed, section):
            if not isinstance(item, dict):
                continue
            item_type = port_type
            if section in _TYPED_SECTIONS:
                item_type = str(item.get("port_type") or port_type)
            ports.append(
                _manifest_port_entry(
                    item, item_type, _DIRECTION_BY_PORT_TYPE.get(item_type, direction)
                )
            )
    return ports
