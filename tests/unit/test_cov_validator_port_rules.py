"""``validate_port_rules``: how many ports of which kind each component type may
declare.

The budgets are the platform's own ``ORCHESTRATION_PORT_RULES``, read from the
vendored platform validator, and every message is the platform's wording
("X requires N 'pt' ports; found M." / "X allows a-b 'pt' ports; found M.").
There is no SDK copy of the table and no SDK-only rule: a rule the platform
does not apply would refuse locally what the platform accepts, and a missing one
would pass locally what it refuses. ``tests/unit/test_manifest_port_sections.py``
checks the table's shape; this file checks what the table does.
"""

from __future__ import annotations

import pytest

from perceivo.validator._port_rules import validate_port_rules


def _in(**extra):
    return {"direction": "IN", **extra}


def _out(**extra):
    return {"direction": "OUT", **extra}


EXTERNAL_IN = {"port_type": "external_in"}
EXTERNAL_OUT = {"port_type": "external_out"}
POLICY = {"port_type": "policy"}
STATE = {"port_type": "state"}
AGENT_OUT = (
    "AGENT requires 0 'out' ports (agents don't branch; use Pass-through mode to chain,"
    " or a 2-state FSM to cascade); found 1."
)


def _messages(component_type, ports, **kwargs):
    return [c.message for c in validate_port_rules(component_type, ports, **kwargs)]


@pytest.mark.parametrize(
    ("component_type", "ports"),
    [
        ("START", [_out(), EXTERNAL_IN]),
        ("END", [_in(), EXTERNAL_OUT]),
        ("AGENT", [_in()]),
        ("AGENT", [{"port_type": "in"}]),
        ("FSM", [_in(), POLICY, STATE, STATE]),
        ("FSM", [_in(), POLICY, *[STATE] * 50]),
        ("ADAPTER", [_in()]),
        ("REVIEW", [_in()]),
        ("TOOL", [_in()]),
        ("POLICY", [_in()]),
    ],
    ids=[
        "start",
        "end",
        "agent",
        "agent-by-port-type",
        "fsm",
        "fsm-50-states",
        "adapter",
        "review",
        "tool",
        "policy",
    ],
)
def test_ports_inside_the_budget_pass(component_type, ports):
    assert _messages(component_type, ports) == []


@pytest.mark.parametrize(
    ("component_type", "ports", "expected"),
    [
        ("START", [_out(), _out(), EXTERNAL_IN], ["START requires 1 'out' ports; found 2."]),
        ("START", [_out(), EXTERNAL_IN, _in()], ["START requires 0 'in' ports; found 1."]),
        ("START", [_out()], ["START requires 1 'external_in' ports; found 0."]),
        ("END", [_in(), EXTERNAL_OUT, _out()], ["END requires 0 'out' ports; found 1."]),
        (
            "END",
            [],
            [
                "END requires 1 'in' ports; found 0.",
                "END requires 1 'external_out' ports; found 0.",
            ],
        ),
        ("AGENT", [], ["AGENT requires 1 'in' ports; found 0."]),
        # An AGENT has no out port: it chains in Pass-through mode.
        ("AGENT", [_in(), _out()], [AGENT_OUT]),
        ("AGENT", [{"port_type": "in"}, {"port_type": "out"}], [AGENT_OUT]),
        ("AGENT", [_in(), POLICY], ["AGENT requires 0 'policy' ports; found 1."]),
        # Owner, 10-25: an FSM has no out port; a POLICY one agent OR one tool port.
        ("FSM", [_in(), POLICY, _out()], ["FSM requires 0 'out' ports; found 1."]),
        (
            "POLICY",
            [_in(), {"port_type": "agent"}, {"port_type": "tool"}],
            ["POLICY may declare one 'agent' port or one 'tool' port, never both; found 2."],
        ),
        (
            "POLICY",
            [_in(), {"port_type": "tool"}, {"port_type": "tool"}],
            ["POLICY allows 0-1 'tool' ports; found 2."],
        ),
        ("FSM", [_in(), POLICY, *[STATE] * 51], ["FSM allows 0-50 'state' ports; found 51."]),
        (
            "FSM",
            [],
            [
                "FSM requires 1 'in' ports; found 0.",
                "FSM requires 1 'policy' ports; found 0.",
            ],
        ),
        ("FSM", [_in()], ["FSM requires 1 'policy' ports; found 0."]),
        ("ADAPTER", [_in(), _out()], ["ADAPTER requires 0 'out' ports; found 1."]),
        ("ADAPTER", [], ["ADAPTER requires 1 'in' ports; found 0."]),
        # An ADAPTER transforms and has one port; routing is an FSM's.
        (
            "ADAPTER",
            [_in(), STATE],
            [
                "ADAPTER requires 0 'state' ports (an ADAPTER transforms; route with an "
                "FSM+POLICY); found 1."
            ],
        ),
        ("REVIEW", [_in(), _in()], ["REVIEW requires 1 'in' ports; found 2."]),
        (
            "REVIEW",
            [_in(), {"port_type": "policy", "direction": "IN"}],
            ["REVIEW requires 0 'policy' ports; found 1."],
        ),
        (
            "TOOL",
            [_out()],
            [
                "TOOL requires 1 'in' ports; found 0.",
                "TOOL requires 0 'out' ports; found 1.",
            ],
        ),
        ("TOOL", [_in(), _out()], ["TOOL requires 0 'out' ports; found 1."]),
        ("POLICY", [_in(), _out()], ["POLICY requires 0 'out' ports; found 1."]),
        ("POLICY", [], ["POLICY requires 1 'in' ports; found 0."]),
    ],
)
def test_ports_outside_the_budget_get_the_platforms_message(component_type, ports, expected):
    assert _messages(component_type, ports) == expected


def test_every_finding_is_a_port_rule_error_numbered_in_order():
    checks = validate_port_rules("END", [])
    assert [(c.id, c.severity) for c in checks] == [
        ("PORT-RULE-001", "error"),
        ("PORT-RULE-002", "error"),
    ]


def test_review_ports_follow_the_platforms_single_budget_table():
    """REVIEW takes exactly one ``in`` port and no ``out`` or ``review`` port.

    The platform's save-time checks and VAL-PORT-RULES read one table, so the SDK
    budgets REVIEW by that table too. The REVIEW contract moved the answers onto
    the IN port, so the table no longer allows a ``review`` port.
    """
    assert _messages("REVIEW", [_in()]) == []
    assert _messages("REVIEW", [_in(), {"port_type": "review"}]) == [
        "REVIEW requires 0 'review' ports; found 1."
    ]
    assert _messages("REVIEW", [_in(), _out()]) == ["REVIEW requires 0 'out' ports; found 1."]
    assert _messages("REVIEW", []) == ["REVIEW requires 1 'in' ports; found 0."]


def test_fsm_states_are_accepted_and_ignored():
    # The platform has no rule tying an FSM's state ports to a state list.
    ports = [_in(), POLICY, STATE]
    assert _messages("FSM", ports, fsm_states=["s1", "s2"]) == []


def test_a_direction_the_platform_does_not_store_is_refused():
    assert _messages("AGENT", [_in(), {"direction": "in", "key": "x", "port_type": "tool"}]) == [
        "Port 'x' declares direction 'in'; the platform accepts only 'IN' or 'OUT'"
    ]


def test_an_unbudgeted_type_gets_no_count_rule():
    """A type the platform creates but declines to budget gets no count rule here
    either; inventing a budget for it would reject components the platform accepts.
    """
    assert _messages("FEATURE", [_in(), _in(), _out()]) == []
