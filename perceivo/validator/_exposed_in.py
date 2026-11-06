"""No edge onto a template's exposed ``in`` port, as on the platform.

A node that uses an orchestration template carries the template's merged ``in``
(key ``orchestration``) and, for each port the template exposes, a port keyed
``<inner node id>.<port key>``. The platform's execution engine does not yet
route an edge to the inner node an exposed port names, so the platform refuses
any edge with an exposed ``in`` at either end (``PORT_EXPOSED_IN_UNSUPPORTED``);
the local validator and the builder refuse it the same way (``ORCH-EXPOSED-IN``).

The rule is keyed by the port's key, never by its position on the node.

Relax point: when the platform routes exposed ports,
delete this module and its callers.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from ._report import ValidationCheck

#: The separator of an exposed port's key, exactly as the platform defines it
#: (``_SEP``): any key that contains it is an exposure key.
EXPOSURE_SEPARATOR = "."

#: The key of a template node's merged in port (``MERGED_PORT_KEY`` there).
MERGED_PORT_KEY = "orchestration"

#: The node type whose ports can be exposed template ports.
TEMPLATE_TYPE = "ORCHESTRATION"

EXPOSED_IN_CODE = "ORCH-EXPOSED-IN"


def is_exposure_key(key: object) -> bool:
    """True for an exposed port's key, as ``template_exposure_keys.is_exposure_key``."""
    return isinstance(key, str) and EXPOSURE_SEPARATOR in key


def port_key(port: dict[str, Any]) -> Any:
    """A port's component key: ``key`` on a loaded row, else its bundle or builder name."""
    for field in ("key", "component_port_key", "name"):
        if port.get(field) is not None:
            return port[field]
    return None


def is_exposed_in(port: dict[str, Any], node_type: str) -> bool:
    """Whether ``port`` is an exposed ``in`` on a template node of ``node_type``."""
    if str(node_type or "").upper() != TEMPLATE_TYPE or port.get("virtual"):
        return False
    direction = str(port.get("direction") or "in").lower()  # absent reads as IN, as at create
    return (
        is_exposure_key(port_key(port))
        and direction == "in"
        and str(port.get("port_type") or "").lower() == "in"
    )


def landing_in(ports: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """The in port a hop lands on: the merged in of a template node, else the first in."""
    ins = [p for p in ports if str(p.get("port_type") or "").lower() == "in"]
    merged = [p for p in ins if not is_exposure_key(port_key(p))]
    found = merged or ins
    return found[0] if found else None


def exposed_in_message(key: Any) -> str:
    """The refusal for an edge onto the exposed ``in`` keyed ``key``."""
    return (
        f"Port '{key}' is a template's exposed in port. Connecting an edge to an "
        f"exposed in port is not yet supported; connect to the template's "
        f"'{MERGED_PORT_KEY}' in port instead."
    )


def exposed_in_checks(
    ports: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    node_type: Callable[[str], str],
) -> list[ValidationCheck]:
    """One error per exposed ``in`` that an edge, of any kind, touches."""
    exposed = {
        str(p.get("id")): p for p in ports if is_exposed_in(p, node_type(str(p.get("node_id", ""))))
    }
    checks: list[ValidationCheck] = []
    for edge in edges:
        for side in ("source_port_id", "target_port_id"):
            port = exposed.pop(str(edge.get(side, "")), None)
            if port is None:
                continue
            checks.append(
                ValidationCheck(
                    # EXPOSED_IN_CODE, spelled out: the support catalog reads the stem here.
                    id=f"ORCH-EXPOSED-IN-{len(checks) + 1:03d}",
                    severity="error",
                    category="graph",
                    title="Edge onto an exposed in port",
                    message=exposed_in_message(port_key(port)),
                )
            )
    return checks
