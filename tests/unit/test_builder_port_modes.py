"""Orchestration.add_node(mode=) and the edges add_edge refuses for a node's mode.

A refusal at write time carries the code and the text ``validate()`` would
report for the same graph, so an author sees one message either way.
"""

from __future__ import annotations

import pytest

from perceivo.orchestration._builder import Orchestration
from perceivo.orchestration._builder._modes import PortModeError
from perceivo.validator._port_modes import MODE_MESSAGES


def _node(orch: Orchestration, name: str, ctype: str = "AGENT", **kwargs):
    return orch.add_node(name, ctype, script=f"{name}.py", manifest=f"{name}.yaml", **kwargs)


def test_mode_is_stored_in_config() -> None:
    orch = Orchestration("t")
    node = _node(orch, "a", mode="respond")
    assert node.config["mode"] == "respond"


def test_no_mode_stores_none() -> None:
    orch = Orchestration("t")
    assert "mode" not in _node(orch, "a").config


def test_an_unknown_mode_is_refused() -> None:
    orch = Orchestration("t")
    with pytest.raises(ValueError, match="mode must be one of"):
        _node(orch, "a", mode="sideways")


def test_a_mode_the_type_does_not_allow_is_refused() -> None:
    orch = Orchestration("t")
    with pytest.raises(PortModeError) as info:
        _node(orch, "p", "POLICY", mode="pass_through")
    assert info.value.code == "VAL-PORT-MODE-003"
    assert str(info.value) == "POLICY can only run in Respond mode."
    assert "node_p" not in orch.nodes


def test_a_chain_hop_into_a_respond_node_is_refused() -> None:
    orch = Orchestration("t")
    first = _node(orch, "a", mode="pass_through")
    called = _node(orch, "b", mode="respond")
    with pytest.raises(PortModeError) as info:
        orch.add_edge(first, called)
    assert info.value.code == "VAL-PORT-MODE-001"
    assert str(info.value) == MODE_MESSAGES["VAL-PORT-MODE-001"].format(node="b")
    assert orch.edges == []


def test_a_chain_hop_out_of_a_respond_node_is_refused() -> None:
    orch = Orchestration("t")
    called = _node(orch, "a", mode="respond")
    end = _node(orch, "end", "END")
    with pytest.raises(PortModeError) as info:
        orch.add_edge(called, end)
    assert info.value.code == "VAL-PORT-MODE-001"
    assert "a is in Respond mode" in str(info.value)


def test_a_tool_call_into_a_pass_through_node_is_refused() -> None:
    orch = Orchestration("t")
    caller = _node(orch, "a", extra_ports=[{"name": "search", "port_type": "tool"}])
    tool = _node(orch, "t", "TOOL", mode="pass_through")
    with pytest.raises(PortModeError) as info:
        orch.add_edge(caller, tool, source_port="search")
    assert info.value.code == "VAL-PORT-MODE-001"
    expected = MODE_MESSAGES["VAL-PORT-MODE-001.pass_through_target"].format(node="t")
    assert str(info.value) == expected


def test_a_state_call_into_a_pass_through_node_is_refused() -> None:
    orch = Orchestration("t")
    fsm = _node(orch, "f", "FSM", extra_ports=[{"name": "s1", "port_type": "state"}])
    agent = _node(orch, "a", mode="pass_through")
    with pytest.raises(PortModeError, match="a is Pass-through and sits on the chain"):
        orch.add_edge(fsm, agent, source_port="s1")


def test_a_state_call_into_an_adapter_has_the_fixed_wording() -> None:
    orch = Orchestration("t")
    fsm = _node(orch, "f", "FSM", extra_ports=[{"name": "s1", "port_type": "state"}])
    adapter = _node(orch, "d", "ADAPTER")
    with pytest.raises(PortModeError) as info:
        orch.add_edge(fsm, adapter, source_port="s1")
    assert info.value.code == "VAL-PORT-MODE-001"
    assert str(info.value) == (
        "d always runs Pass-through and cannot be called. Put it on the chain, and connect "
        "the TOOL/STATE port to a TOOL instead."
    )


def test_a_tool_call_into_a_respond_node_is_kept() -> None:
    orch = Orchestration("t")
    caller = _node(orch, "a", extra_ports=[{"name": "search", "port_type": "tool"}])
    tool = _node(orch, "t", "TOOL", mode="respond")
    edge = orch.add_edge(caller, tool, source_port="search")
    assert edge.kind == "INVOKE"


def test_a_second_successor_of_a_pass_through_node_is_refused() -> None:
    orch = Orchestration("t")
    first = _node(orch, "a", mode="pass_through")
    orch.add_edge(first, _node(orch, "b", mode="pass_through"))
    with pytest.raises(PortModeError) as info:
        orch.add_edge(first, _node(orch, "c", mode="pass_through"))
    assert info.value.code == "VAL-PORT-MODE-002"
    assert str(info.value) == MODE_MESSAGES["VAL-PORT-MODE-002"].format(node="c")
    assert len(orch.edges) == 1


def test_an_agent_out_port_is_refused() -> None:
    orch = Orchestration("t")
    agent = _node(
        orch,
        "a",
        ports=[{"name": "input", "port_type": "in"}, {"name": "output", "port_type": "out"}],
    )
    with pytest.raises(PortModeError) as info:
        orch.add_edge(agent, _node(orch, "b"), source_port="output")
    assert info.value.code == "PORT-RULE"
    assert str(info.value) == (
        "AGENT cannot have OUT ports (agents don't branch; use Pass-through mode to chain, "
        "or a 2-state FSM to cascade)."
    )


def test_an_adapter_state_port_is_refused() -> None:
    orch = Orchestration("t")
    adapter = _node(orch, "x", "ADAPTER", extra_ports=[{"name": "s1", "port_type": "state"}])
    with pytest.raises(PortModeError, match="ADAPTER cannot have STATE ports"):
        orch.add_edge(adapter, _node(orch, "b"), source_port="s1")


def test_a_chain_without_modes_is_built_as_before() -> None:
    """With no stored mode the builder refuses nothing; the validator derives the modes."""
    orch = Orchestration("t")
    start = _node(orch, "start", "START")
    first = _node(orch, "a")
    second = _node(orch, "b")
    end = _node(orch, "end", "END")
    orch.add_edge(start, first)
    orch.add_edge(first, second)
    orch.add_edge(second, end)
    assert [e.kind for e in orch.edges] == ["MAINFLOW"] * 3
    assert orch.edges[1].source_port_id == "virtual_node_a_out"
