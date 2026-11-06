"""The SDK's port-mode tables match the shared fixtures, entry for entry.

``orchestration_port_modes.json`` and ``orchestration_connection_policy.json``
are copied byte-for-byte from the platform. Each table below is the SDK's copy
of one fixture section; a drift on either side fails here rather than as a
graph the platform rejects on import.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from perceivo.validator._orchestration._constants import ALLOWED_CONNECTIONS
from perceivo.validator._platform.services.component_validation.policy import (
    ORCHESTRATION_PORT_RULES,
)
from perceivo.validator._port_modes import (
    ALLOWED_MODES,
    DEFAULT_MODE,
    MODE_LABELS,
    MODE_MESSAGES,
    MODES,
    derive_modes,
    node_label,
)
from perceivo.validator._port_rules import _ZERO_BUDGET_REASON, budget_findings

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _load(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((_FIXTURES / name).read_text(encoding="utf-8"))
    return loaded


MODES_FIXTURE = _load("orchestration_port_modes.json")
POLICY_FIXTURE = _load("orchestration_connection_policy.json")

#: Not a port group: the fixture's cap across a POLICY's ``agent`` and ``tool``.
_NOT_GROUPS = frozenset({"extra_max"})


def _range(budget: Any) -> list[int]:
    if isinstance(budget, int):
        return [budget, budget]
    return [budget["min"], budget["max"]]


def test_allowed_connections_are_the_invoke_matrix() -> None:
    expected = {src: set(targets) for src, targets in POLICY_FIXTURE["type_matrix"].items()}
    assert expected == ALLOWED_CONNECTIONS


def test_modes_match() -> None:
    assert list(MODES) == MODES_FIXTURE["modes"]


def test_allowed_modes_match() -> None:
    assert {k: list(v) for k, v in ALLOWED_MODES.items()} == MODES_FIXTURE["allowed_modes"]


def test_default_modes_match() -> None:
    assert MODES_FIXTURE["default_mode"] == DEFAULT_MODE


def test_mode_labels_match() -> None:
    assert MODES_FIXTURE["mode_labels"] == MODE_LABELS


def test_every_message_key_matches() -> None:
    """Every key, including ``VAL-PORT-MODE-001.pass_through_target``, verbatim."""
    assert MODES_FIXTURE["messages"] == MODE_MESSAGES


@pytest.mark.parametrize("ctype", sorted(MODES_FIXTURE["port_budgets"]))
def test_port_budgets_match(ctype: str) -> None:
    platform = ORCHESTRATION_PORT_RULES[ctype]
    for group, expected in MODES_FIXTURE["port_budgets"][ctype].items():
        if group not in _NOT_GROUPS:
            assert _range(platform.get(group, 0)) == expected, (ctype, group)


def test_policy_extra_max_is_one() -> None:
    assert MODES_FIXTURE["port_budgets"]["POLICY"]["extra_max"] == 1


@pytest.mark.parametrize("key", sorted(MODES_FIXTURE["zero_budget_reasons"]))
def test_zero_budget_reasons_match(key: str) -> None:
    ctype, group = key.split(".")
    reason = MODES_FIXTURE["zero_budget_reasons"][key]
    assert _ZERO_BUDGET_REASON[(ctype, group)] == f" ({reason})"


def test_an_agent_out_port_gets_the_agent_out_reason() -> None:
    reason = MODES_FIXTURE["zero_budget_reasons"]["AGENT.out"]
    ports = [{"port_type": "in"}, {"port_type": "out"}]
    assert budget_findings("AGENT", ports) == [f"AGENT requires 0 'out' ports ({reason}); found 1."]


@pytest.mark.parametrize("case", MODES_FIXTURE["derivation_cases"], ids=lambda c: c["id"])
def test_derivation_cases(case: dict[str, Any]) -> None:
    default = MODES_FIXTURE["default_case_type"]
    types = case.get("types", {})
    node_types = {node: types.get(node, default) for node in case["nodes"]}
    node_types["end"] = "END"
    modes = derive_modes(case["start_to"], case["next"], node_types, case.get("stored", {}))
    assert {node: modes[node] for node in case["expect"]} == case["expect"]


def test_message_node_name_order() -> None:
    assert MODES_FIXTURE["message_node_name"] == ["name", "config.label", "id"]
    node = {"id": "n1", "name": "Writer", "config": {"label": "Draft"}}
    assert node_label(node) == "Writer"
    assert node_label({"id": "n1", "config": {"label": "Draft"}}) == "Draft"
    assert node_label({"id": "n1"}) == "n1"
