"""A template may be saved with open ports; an orchestration may not.

Mirrors the platform: a template save skips every-port-connected for the root
only (``allow_open_ports``), decided by the stored ``is_orchestration_template``
marker, and relaxes nothing else. A nested project is validated in full.
"""

from __future__ import annotations

import pytest

from perceivo.validator._orchestration._main import (
    _validate,
    validate_graph,
    validate_orchestration,
)

_PROJECT = """\
name: open-port
{config}
nodes:
- {{id: s, component_type: START}}
- {{id: x, component_type: AGENT, config: {{mainflow_target_node_ref: t}}}}
- {{id: t, component_type: ORCHESTRATION, {project}config: {{mainflow_target_node_ref: e}}}}
{tool}
- {{id: e, component_type: END}}
ports:
- {{id: s_out, node_id: s, key: out, direction: out, port_type: out}}
- {{id: s_ext, node_id: s, key: ext, direction: in, port_type: external_in}}
- {{id: x_in, node_id: x, key: input, direction: in, port_type: in}}
- {{id: t_in, node_id: t, key: orchestration, direction: in, port_type: in}}
{tool_port}
- {{id: e_in, node_id: e, key: input, direction: in, port_type: in}}
- {{id: e_ext, node_id: e, key: ext, direction: out, port_type: external_out}}
edges:
- {{source_port_id: s_out, target_port_id: x_in, kind: MAINFLOW}}
"""

_MARKED = "config: {is_orchestration_template: true}"


def _write(directory, config="", project="", open_port=True):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "orchestration.yaml").write_text(
        _PROJECT.format(
            config=config,
            project=project,
            tool="- {id: z, component_type: TOOL}" if open_port else "",
            tool_port=(
                "- {id: z_in, node_id: z, key: input, direction: in, port_type: in}"
                if open_port
                else ""
            ),
        ),
        encoding="utf-8",
    )
    return str(directory)


def _unwired(report):
    return [c for c in report.errors if "ORCH-UNWIRED" in c.id]


def test_an_orchestration_with_an_open_port_is_refused(tmp_path):
    report = validate_orchestration(_write(tmp_path))
    assert [c.message for c in _unwired(report)] == [
        "Port 'z_in' on TOOL node is not connected. Wire it, or remove it from the "
        "component if it has nothing to connect to."
    ]


@pytest.mark.parametrize("marker", ["true", '"true"'], ids=["bool", "string"])
def test_a_template_project_may_leave_ports_open(tmp_path, marker):
    config = f"config: {{is_orchestration_template: {marker}}}"
    report = validate_orchestration(_write(tmp_path, config=config))
    assert _unwired(report) == [], report.errors


@pytest.mark.parametrize(
    "config",
    [
        "config: {is_orchestration_template: false}",
        "config: {is_template: true}",
        "config: {is_orchestration_template: yes-please}",
    ],
    ids=["false", "component-template-marker", "other-string"],
)
def test_only_the_orchestration_template_marker_relaxes(tmp_path, config):
    assert _unwired(validate_orchestration(_write(tmp_path, config=config)))


def test_nothing_else_is_relaxed_for_a_template(tmp_path):
    """The uncalled tool is still reported: only every-port-connected is skipped."""
    report = validate_orchestration(_write(tmp_path, config=_MARKED))
    assert [c.id for c in report.errors] == ["VAL-PORT-MODE-004"], report.errors


def test_the_caller_may_override_the_marker(tmp_path):
    marked = _write(tmp_path / "marked", config=_MARKED)
    plain = _write(tmp_path / "plain")
    assert _unwired(_validate(marked, allow_open_ports=False))
    assert _unwired(_validate(plain, allow_open_ports=True)) == []


def test_a_nested_project_is_validated_in_full(tmp_path):
    _write(tmp_path / "child", config=_MARKED)
    parent = _write(tmp_path, config=_MARKED, project="project: child, ", open_port=False)
    report = validate_orchestration(parent)
    assert [c.id for c in _unwired(report)] == ["t/ORCH-UNWIRED-001"], report.errors


def _graph():
    nodes = [
        {"id": "s", "component_type": "START"},
        {"id": "z", "component_type": "TOOL"},
        {"id": "e", "component_type": "END"},
    ]
    ports = [
        {"id": "s_out", "node_id": "s", "port_type": "out"},
        {"id": "z_in", "node_id": "z", "port_type": "in"},
        {"id": "e_in", "node_id": "e", "port_type": "in"},
    ]
    edges = [{"source_port_id": "s_out", "target_port_id": "e_in", "kind": "MAINFLOW"}]
    return nodes, edges, ports


def test_validate_graph_takes_the_template_flag():
    nodes, edges, ports = _graph()
    assert _unwired(validate_graph(nodes=nodes, edges=edges, ports=ports))
    relaxed = validate_graph(nodes=nodes, edges=edges, ports=ports, allow_open_ports=True)
    assert _unwired(relaxed) == []
