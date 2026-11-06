"""A Pass-through AGENT hands on through its placement, and the bundle carries no OUT port.

``perceivo new orchestration`` places the AGENT in Pass-through mode. An AGENT
declares no ``out`` port, so the builder chains it through a placement-only out
port marked ``virtual``; the writer moves that hop into
``config.mainflow_target_node_ref`` and drops the port, as the platform stores
it. A declared AGENT ``out`` port never carries the mainflow (wiring rule).

These tests pin the bundle shape and the local check that reports an
unconnected bundled port before upload.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import CliRunner

from perceivo._bundle._port_consistency import TerminalPortShapeError
from perceivo._bundle.orchestration import orchestration_to_bundle
from perceivo._cli import main as perceivo_cli
from perceivo.orchestration import publish
from perceivo.orchestration._builder import Orchestration
from perceivo.orchestration._builder._modes import PortModeError
from perceivo.validator import validate_orchestration
from perceivo.validator._orchestration._bundle_connections import unconnected_port_checks


def _scaffold(tmp_path: Path, name: str = "proj") -> Path:
    result = CliRunner().invoke(
        perceivo_cli, ["new", "orchestration", name, "--dir", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    return tmp_path / name


def _by_category(bundle: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["category"]: c for c in bundle["components"].values()}


def _node(bundle: dict[str, Any], local_id: str) -> dict[str, Any]:
    return next(n for n in bundle["nodes"] if n["local_id"] == local_id)


# ---------------------------------------------------------------------------
# The builder: an AGENT hands on through its placement, never a declared out
# ---------------------------------------------------------------------------


def _chain(orch: Orchestration, **agent_kwargs: Any):
    start = orch.add_node("s", "START", script="s.py", manifest="s.yaml")
    agent = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml", **agent_kwargs)
    end = orch.add_node("e", "END", script="e.py", manifest="e.yaml")
    orch.add_edge(start, agent)
    return agent, end


@pytest.mark.parametrize("mode", ["pass_through", None])
def test_an_agent_hands_on_through_its_pass_through_out(mode: str | None) -> None:
    orch = Orchestration("chain")
    agent, end = _chain(orch, mode=mode)
    hop = orch.add_edge(agent, end)
    port = next(p for p in agent.ports if p["id"] == hop.source_port_id)
    assert (hop.kind, port["port_type"], port.get("virtual")) == ("MAINFLOW", "out", True)


def test_a_declared_agent_out_port_is_still_refused() -> None:
    orch = Orchestration("chain")
    agent, end = _chain(orch, extra_ports=[{"name": "next", "port_type": "out"}])
    for source_port in ("next", None):
        with pytest.raises(PortModeError, match="AGENT cannot have OUT ports") as info:
            orch.add_edge(agent, end, source_port=source_port)
        assert info.value.code == "PORT-RULE"
    assert [e.kind for e in orch.edges] == ["MAINFLOW"]  # only START -> AGENT


def test_a_declared_adapter_state_port_is_still_refused() -> None:
    orch = Orchestration("chain")
    adapter = orch.add_node(
        "x",
        "ADAPTER",
        script="x.py",
        manifest="x.yaml",
        extra_ports=[{"name": "s1", "port_type": "state"}],
    )
    target = orch.add_node("t", "TOOL", script="t.py", manifest="t.yaml", mode="respond")
    with pytest.raises(PortModeError, match="ADAPTER cannot have STATE ports") as info:
        orch.add_edge(adapter, target, source_port="s1")
    assert info.value.code == "PORT-RULE" and orch.edges == []


def test_the_pass_through_out_still_meets_the_mode_rules() -> None:
    orch = Orchestration("chain")
    agent, end = _chain(orch, mode="pass_through")
    called = orch.add_node("r", "AGENT", script="r.py", manifest="r.yaml", mode="respond")
    with pytest.raises(PortModeError) as into_respond:
        orch.add_edge(agent, called)
    assert into_respond.value.code == "VAL-PORT-MODE-001"
    orch.add_edge(agent, end)
    other = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml", mode="pass_through")
    with pytest.raises(PortModeError) as second_successor:
        orch.add_edge(agent, other)
    assert second_successor.value.code == "VAL-PORT-MODE-002"
    assert len(orch.edges) == 2  # START -> AGENT -> END


# ---------------------------------------------------------------------------
# The scaffold, end to end
# ---------------------------------------------------------------------------


async def test_scaffold_bundle_has_no_unconnected_port(tmp_path: Path) -> None:
    bundle = (await publish(str(_scaffold(tmp_path)), name="scaffold", dry_run=True)).bundle
    assert unconnected_port_checks(bundle) == []


async def test_scaffold_agent_carries_its_contract_on_the_in_port(tmp_path: Path) -> None:
    bundle = (await publish(str(_scaffold(tmp_path)), name="scaffold", dry_run=True)).bundle
    agent = _by_category(bundle)["AGENT"]
    assert [(p["key"], p["direction"]) for p in agent["ports"]] == [("input", "IN")]
    in_port = agent["ports"][0]
    assert set(in_port["response_data_schema"]) == {"answer", "result"}
    assert in_port["request_data_schema"] is not None
    assert in_port["artifact_type_output"] == "json"
    assert _node(bundle, "node_agent")["config"]["mainflow_target_node_ref"] == "node_end"


def test_scaffold_files_chain_the_agent_through_its_placement(tmp_path: Path) -> None:
    """The local graph spells the hop from a ``virtual`` port: the translation happens
    only in the bundle. The manifest is in the platform's shape, its response contract
    on IN and no ``output_ports`` (a manifest OUT port the bundle retires would fail
    the platform's VAL-MANIFEST-PORTS)."""
    project = _scaffold(tmp_path)
    data = yaml.safe_load((project / "orchestration.yaml").read_text(encoding="utf-8"))
    edges = {(e["source_port_id"], e["target_port_id"]) for e in data["edges"]}
    assert ("virtual_node_agent_out", "port_node_end_input") in edges
    virtual = next(p for p in data["ports"] if p["id"] == "virtual_node_agent_out")
    assert virtual["virtual"] is True
    agent = next(n for n in data["nodes"] if n["id"] == "node_agent")
    assert agent["config"]["mode"] == "pass_through"
    manifest = yaml.safe_load((project / "agent.yaml").read_text(encoding="utf-8"))
    assert "output_ports" not in manifest
    assert manifest["input_ports"][0]["response_data"]


def test_scaffold_validates_including_bundle_connectivity(tmp_path: Path) -> None:
    report = validate_orchestration(_scaffold(tmp_path))
    assert report.valid, [c.message for c in report.errors]


def test_a_renamed_external_port_refuses_the_bundle(tmp_path: Path) -> None:
    """A START node port named apart from its manifest's is a second port, not a rename."""
    project = _scaffold(tmp_path)
    path = project / "orchestration.yaml"
    text = path.read_text(encoding="utf-8")
    assert text.count("name: external_input") == 1
    path.write_text(text.replace("name: external_input", "name: trigger"), encoding="utf-8")
    refusal = "START requires 1 'external_in' ports; found 2"
    with pytest.raises(TerminalPortShapeError, match=re.escape(refusal)):
        orchestration_to_bundle(project)


# ---------------------------------------------------------------------------
# A genuinely unconnected port is reported locally (control: this must fail)
# ---------------------------------------------------------------------------


@pytest.fixture
def unwired_project(tmp_path: Path) -> Path:
    """The scaffold with an AGENT tool port that no edge ever wires.

    The scaffold's own out is the placement-only (virtual) mainflow port and never
    reaches the bundle, so ``extra`` is the only port left unwired.
    """
    project = _scaffold(tmp_path, "unwired")
    path = project / "agent.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    manifest["tool_ports"] = [{"port_name": "extra", "artifact_type_input": "json"}]
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return project


def test_unwired_port_is_in_the_bundle(unwired_project: Path) -> None:
    bundle = orchestration_to_bundle(unwired_project)
    messages = [c.message for c in unconnected_port_checks(bundle)]
    assert len(messages) == 1, messages
    assert messages[0].startswith("Port 'extra' on node 'agent' has no connected edge")


def test_unwired_port_fails_validation(unwired_project: Path) -> None:
    report = validate_orchestration(unwired_project, validate_scripts=False)
    found = [c for c in report.errors if c.id.startswith("ORCH-BUNDLE-UNCONNECTED-")]
    assert not report.valid
    assert len(found) == 1, [c.message for c in report.errors]
    assert "'extra'" in found[0].message


# ---------------------------------------------------------------------------
# unconnected_port_checks: the platform's exemptions, and nothing more
# ---------------------------------------------------------------------------


def _bundle(ports: list[dict[str, Any]], *, config: dict[str, Any] | None = None, **node: Any):
    return {
        "components": {"c": {"name": "c", "category": "AGENT", "ports": ports}},
        "nodes": [
            {"local_id": "a", "name": "a", "component_ref": "c", "config": config, **node},
            {"local_id": "b", "name": "b", "component_ref": "", "config": None},
        ],
        "ports": [],
        "edges": [],
    }


def _p(key: str, direction: str, port_type: str) -> dict[str, Any]:
    return {"key": key, "direction": direction, "port_type": port_type}


@pytest.mark.parametrize(
    ("ports", "config", "extra"),
    [
        pytest.param([_p("x", "IN", "external_in")], None, {}, id="external-in"),
        pytest.param([_p("x", "OUT", "external_out")], None, {}, id="external-out"),
        pytest.param([_p("t", "IN", "tool")], {"is_agent_tool": True}, {}, id="combo-tool-in"),
        pytest.param([_p("s", "OUT", "state")], None, {}, id="state-without-row"),
        pytest.param([_p("p", "OUT", "policy")], None, {}, id="policy-without-row"),
        pytest.param([_p("o", "OUT", "out")], None, {"orchestration_ref": "orch_0"}, id="nested"),
    ],
)
def test_exempt_ports_are_not_reported(
    ports: list[dict[str, Any]], config: dict[str, Any] | None, extra: dict[str, Any]
) -> None:
    assert unconnected_port_checks(_bundle(ports, config=config, **extra)) == []


def test_in_port_on_a_mainflow_target_is_exempt() -> None:
    bundle = _bundle([_p("input", "IN", "in")])
    bundle["nodes"][1]["config"] = {"mainflow_target_node_ref": "a"}
    assert unconnected_port_checks(bundle) == []


@pytest.mark.parametrize(
    ("port", "config"),
    [
        pytest.param(_p("o", "OUT", "out"), {"is_agent_tool": True}, id="out-never-exempt"),
        pytest.param(_p("input", "IN", "in"), None, id="in-not-a-target"),
        pytest.param(_p("t", "IN", "tool"), None, id="tool-in-not-combo"),
    ],
)
def test_unconnected_ports_are_reported(
    port: dict[str, Any], config: dict[str, Any] | None
) -> None:
    checks = unconnected_port_checks(_bundle([port], config=config))
    assert [c.id for c in checks] == ["ORCH-BUNDLE-UNCONNECTED-001"]
    assert checks[0].severity == "error"


def test_a_state_port_with_a_row_but_no_edge_is_reported() -> None:
    bundle = _bundle([_p("s", "OUT", "state")])
    bundle["ports"] = [
        {"node_ref": "a", "component_port_key": "s", "component_port_direction": "OUT"}
    ]
    assert len(unconnected_port_checks(bundle)) == 1


def test_an_edge_connects_both_of_its_rows() -> None:
    bundle = _bundle([_p("o", "OUT", "out"), _p("i", "IN", "in")])
    bundle["ports"] = [
        {"node_ref": "a", "component_port_key": "o", "component_port_direction": "OUT"},
        {"node_ref": "a", "component_port_key": "i", "component_port_direction": "IN"},
    ]
    bundle["edges"] = [
        {"source_port_index": 0, "target_port_index": 1},
        {"source_port_index": 7, "target_port_index": None},
    ]
    assert unconnected_port_checks(bundle) == []
