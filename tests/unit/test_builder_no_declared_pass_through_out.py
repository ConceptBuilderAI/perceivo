"""The builder never declares a Pass-through out port.

Rule of 2026-10-28: a Pass-through out is the placement's, never a
declared port. So every default port the builder gives a node must be a type
``validate()`` accepts for it, and an FSM hands on through the virtual out the
placement carries, exactly as an AGENT does.
"""

from __future__ import annotations

from typing import Any

import pytest

from perceivo.orchestration._builder import Orchestration
from perceivo.orchestration._builder._models import _COMPONENT_PORT_DEFAULTS
from perceivo.validator._orchestration._constants import VALID_PORT_TYPES_BY_CATEGORY


@pytest.mark.parametrize("ctype", sorted(_COMPONENT_PORT_DEFAULTS))
def test_every_default_port_is_a_legal_port_type(ctype: str) -> None:
    allowed = VALID_PORT_TYPES_BY_CATEGORY[ctype]
    assert [p["port_type"] for p in _COMPONENT_PORT_DEFAULTS[ctype]] != []
    assert {p["port_type"] for p in _COMPONENT_PORT_DEFAULTS[ctype]} <= allowed


def _node(orch: Orchestration, name: str, ctype: str, **kwargs: Any):
    return orch.add_node(name, ctype, script=f"{name}.py", manifest=f"{name}.yaml", **kwargs)


def _chain_through(ctype: str) -> tuple[Orchestration, Any]:
    """START -> a Pass-through *ctype* -> END, every port from the builder's defaults."""
    orch = Orchestration("t")
    start = _node(orch, "s", "START")
    middle = _node(orch, "m", ctype, mode="pass_through")
    end = _node(orch, "e", "END")
    orch.add_edge(start, middle)
    orch.add_edge(middle, end)
    return orch, middle


@pytest.mark.parametrize("ctype", ["FSM", "AGENT"])
def test_a_pass_through_hop_leaves_through_the_virtual_out(ctype: str) -> None:
    orch, middle = _chain_through(ctype)
    outs = [p for p in middle.ports if p.get("port_type") == "out"]
    assert [p.get("virtual") for p in outs] == [True]
    port_types = [c.message for c in orch.validate().errors if c.id.startswith("ORCH-PORTTYPE")]
    assert port_types == []


def test_a_declared_fsm_out_is_still_refused() -> None:
    """Control: the same chain with the FSM's out declared, not virtual, is reported."""
    orch, middle = _chain_through("FSM")
    for port in middle.ports:
        port.pop("virtual", None)
    messages = [c.message for c in orch.validate().errors if c.id.startswith("ORCH-PORTTYPE")]
    assert any("Invalid port_type 'out' on FSM" in m for m in messages), messages
