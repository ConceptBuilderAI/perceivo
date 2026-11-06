"""POLICY and REVIEW are budgeted exactly as the platform budgets them.

Each case is one the platform refuses (or accepts) when it creates the
component. A looser local budget is a local pass that the upload then refuses.
"""

from __future__ import annotations

from typing import Any

import pytest

from perceivo.validator._orchestration._constants import VALID_PORT_TYPES_BY_CATEGORY
from perceivo.validator._port_rules import validate_port_rules


def _p(*types: str) -> list[dict[str, Any]]:
    return [{"port_type": t} for t in types]


def _messages(ctype: str, ports: list[dict[str, Any]]) -> list[str]:
    return [c.message for c in validate_port_rules(ctype, ports)]


@pytest.mark.parametrize("extra", ["tool", "agent"])
def test_a_policy_with_one_extra_port_is_clean(extra: str) -> None:
    assert _messages("POLICY", _p("in", extra)) == []


@pytest.mark.parametrize("extra", ["tool", "agent"])
def test_a_policy_with_two_of_one_extra_type_is_refused(extra: str) -> None:
    assert _messages("POLICY", _p("in", extra, extra)) == [
        f"POLICY allows 0-1 '{extra}' ports; found 2."
    ]


def test_a_policy_with_both_extra_types_is_refused() -> None:
    assert _messages("POLICY", _p("in", "tool", "agent")) == [
        "POLICY may declare one 'agent' port or one 'tool' port, never both; found 2."
    ]


def test_an_agent_port_is_a_legal_policy_port_type() -> None:
    assert "agent" in VALID_PORT_TYPES_BY_CATEGORY["POLICY"]


@pytest.mark.parametrize("ctype", ["AGENT", "TOOL"])
def test_only_a_policy_may_declare_an_agent_port(ctype: str) -> None:
    assert _messages(ctype, _p("in", "agent")) == [f"{ctype} requires 0 'agent' ports; found 1."]


def test_a_review_declares_no_review_port() -> None:
    """The review port lives on the calling AGENT, never on the REVIEW."""
    ports = [{"port_type": "in"}, {"port_type": "review", "direction": "IN"}]
    assert _messages("REVIEW", ports) == ["REVIEW requires 0 'review' ports; found 1."]


def test_a_nested_orchestration_declares_only_its_in_port() -> None:
    assert VALID_PORT_TYPES_BY_CATEGORY["ORCHESTRATION"] == {"in"}


def test_a_review_is_one_in_port() -> None:
    assert _messages("REVIEW", _p("in")) == []
    assert VALID_PORT_TYPES_BY_CATEGORY["REVIEW"] == {"in"}
