"""No edge onto a template's exposed ``in`` port, as on the platform.

The graphs are the ones probed against the platform's execution engine, which
does not yet route an exposed port to its inner node: START -> X, X's config hop
-> T (a template node), and an edge from Z onto T's exposed ``in``.

Relax point: when the platform routes exposed ports.
"""

from __future__ import annotations

import pytest

from perceivo.orchestration._builder import Orchestration
from perceivo.orchestration._builder._modes import PortModeError
from perceivo.validator._exposed_in import (
    EXPOSED_IN_CODE,
    MERGED_PORT_KEY,
    is_exposed_in,
    is_exposure_key,
    landing_in,
)
from perceivo.validator._orchestration._main import validate_graph
from perceivo.validator._orchestration._ports import _validate_single_edge_per_port

INNER = "6f1c2a3b-0000-4000-8000-000000000001"
EXPOSED_KEY = f"{INNER}.in"


def _graph(exposed_first: bool = False):
    nodes = [
        {"id": "s", "component_type": "START"},
        {"id": "x", "component_type": "AGENT", "config": {"mainflow_target_node_ref": "t"}},
        {"id": "t", "component_type": "ORCHESTRATION", "config": {"mainflow_target_node_ref": "e"}},
        {"id": "z", "component_type": "TOOL"},
        {"id": "a", "component_type": "AGENT"},
        {"id": "e", "component_type": "END"},
    ]
    template = [
        {
            "id": "t_in",
            "node_id": "t",
            "key": MERGED_PORT_KEY,
            "direction": "in",
            "port_type": "in",
        },
        {"id": "t_x", "node_id": "t", "key": EXPOSED_KEY, "direction": "in", "port_type": "in"},
    ]
    if exposed_first:
        template.reverse()
    ports = [
        {"id": "s_out", "node_id": "s", "port_type": "out"},
        {"id": "s_ext", "node_id": "s", "port_type": "external_in"},
        {"id": "x_in", "node_id": "x", "port_type": "in"},
        *template,
        {"id": "z_in", "node_id": "z", "port_type": "in"},
        {"id": "z_vout", "node_id": "z", "direction": "out", "port_type": "out", "virtual": True},
        {"id": "a_tool", "node_id": "a", "direction": "out", "port_type": "tool"},
        {"id": "e_in", "node_id": "e", "port_type": "in"},
        {"id": "e_ext", "node_id": "e", "port_type": "external_out"},
    ]
    return nodes, ports


_START = {"source_port_id": "s_out", "target_port_id": "x_in", "kind": "MAINFLOW"}


def _exposed_errors(edges, exposed_first=False):
    nodes, ports = _graph(exposed_first)
    report = validate_graph(nodes=nodes, edges=edges, ports=ports)
    return [c for c in report.errors if c.id.startswith(EXPOSED_IN_CODE)]


@pytest.mark.parametrize(
    "edge",
    [
        pytest.param(
            {"source_port_id": "z_vout", "target_port_id": "t_x", "kind": "MAINFLOW"},
            id="mainflow-onto-exposed-in",
        ),
        pytest.param(
            {"source_port_id": "a_tool", "target_port_id": "t_x", "kind": "INVOKE"},
            id="invoke-onto-exposed-in",
        ),
    ],
)
def test_validator_refuses_an_edge_onto_an_exposed_in(edge):
    errors = _exposed_errors([_START, edge])
    assert len(errors) == 1, errors
    assert EXPOSED_KEY in errors[0].message
    assert "not yet supported" in errors[0].message


def test_validator_allows_an_edge_onto_the_merged_in():
    edge = {"source_port_id": "a_tool", "target_port_id": "t_in", "kind": "INVOKE"}
    assert _exposed_errors([_START, edge]) == []


@pytest.mark.parametrize("exposed_first", [False, True], ids=["merged-first", "exposed-first"])
def test_the_hop_lands_on_the_merged_in_whatever_the_port_order(exposed_first):
    """An INVOKE onto the merged in beside x's hop to t is two edges on it."""
    nodes, ports = _graph(exposed_first)
    edges = [_START, {"source_port_id": "a_tool", "target_port_id": "t_in", "kind": "INVOKE"}]
    checks = _validate_single_edge_per_port(ports, edges, nodes)
    assert [c.title for c in checks] == ["Multiple incoming edges"], checks


def test_landing_in_prefers_the_merged_in():
    exposed = {"id": "x", "key": EXPOSED_KEY, "port_type": "in"}
    merged = {"id": "m", "key": MERGED_PORT_KEY, "port_type": "in"}
    assert landing_in([exposed, merged]) is merged
    assert landing_in([exposed]) is exposed
    assert landing_in([]) is None


def test_a_dotted_in_key_on_a_non_template_node_is_not_an_exposed_in():
    port = {"key": "v1.input", "direction": "IN", "port_type": "in"}
    assert not is_exposed_in(port, "AGENT")
    assert is_exposed_in(port, "ORCHESTRATION")


@pytest.mark.parametrize(
    "port",
    [
        {"key": EXPOSED_KEY, "direction": "out", "port_type": "out"},
        {"key": EXPOSED_KEY, "direction": "in", "port_type": "tool"},
        {"key": MERGED_PORT_KEY, "direction": "in", "port_type": "in"},
        {"key": EXPOSED_KEY, "direction": "in", "port_type": "in", "virtual": True},
    ],
    ids=["exposed-out", "exposed-non-in-type", "merged-in", "virtual"],
)
def test_only_an_exposed_in_typed_in_port_counts(port):
    assert not is_exposed_in(port, "ORCHESTRATION")


def _builder_template():
    orch = Orchestration("t")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    tool = orch.add_node("tool", "TOOL", script="t.py", manifest="t.yaml")
    tpl = orch.add_node(
        "tpl",
        "ORCHESTRATION",
        script="tpl.py",
        manifest="tpl.yaml",
        ports=[
            {"name": MERGED_PORT_KEY, "port_type": "in"},
            {"name": EXPOSED_KEY, "port_type": "in"},
        ],
    )
    return orch, a, tool, tpl


@pytest.mark.parametrize("kind", ["MAINFLOW", "INVOKE"])
def test_builder_refuses_an_edge_onto_an_exposed_in(kind):
    orch, _a, tool, tpl = _builder_template()
    with pytest.raises(PortModeError, match="not yet supported") as err:
        orch.add_edge(tool, tpl, target_port=EXPOSED_KEY, kind=kind)
    assert err.value.code == EXPOSED_IN_CODE
    assert orch.edges == []


def test_builder_allows_an_edge_onto_the_merged_in():
    orch, _a, tool, tpl = _builder_template()
    orch.add_edge(tool, tpl, target_port=MERGED_PORT_KEY, kind="INVOKE")
    assert len(orch.edges) == 1


#: The same table as the platform's own refusal test (``KEY_TABLE``), which runs it through ``template_exposure_keys.is_exposure_key``:
#: both sides must classify every key the same way.
KEY_TABLE = [
    (f"{INNER}.in", True),
    (f"{INNER}.input", True),
    (f"{INNER}.v1.input", True),
    ("v1.input", True),
    (".in", True),
    ("in.", True),
    (MERGED_PORT_KEY, False),
    ("input", False),
    ("", False),
    (None, False),
]


@pytest.mark.parametrize(("key", "expected"), KEY_TABLE)
def test_exposure_key_table(key, expected):
    assert is_exposure_key(key) is expected


_PROJECT = """\
name: hop-onto-template
nodes:
- {{id: s, component_type: START}}
- {{id: x, component_type: AGENT, config: {{mainflow_target_node_ref: t}}}}
- {{id: t, component_type: ORCHESTRATION, config: {{mainflow_target_node_ref: e}}}}
- {{id: e, component_type: END}}
ports:
- {{id: s_out, node_id: s, key: out, direction: out, port_type: out}}
- {{id: s_ext, node_id: s, key: ext, direction: in, port_type: external_in}}
- {{id: x_in, node_id: x, key: input, direction: in, port_type: in}}
{template}
- {{id: e_in, node_id: e, key: input, direction: in, port_type: in}}
- {{id: e_ext, node_id: e, key: ext, direction: out, port_type: external_out}}
edges:
- {{source_port_id: s_out, target_port_id: x_in, kind: MAINFLOW}}
"""


@pytest.mark.parametrize("exposed_first", [False, True], ids=["merged-first", "exposed-first"])
def test_a_loaded_hop_onto_a_template_lands_on_its_merged_in(tmp_path, exposed_first):
    """The loader writes x's hop as an edge onto t's merged in, whatever the port order,
    so a graph the platform accepts is not refused."""
    from perceivo.validator._orchestration._loader import _load_from_directory

    template = [
        f'- {{id: t_x, node_id: t, key: "{EXPOSED_KEY}", direction: in, port_type: in}}',
        f"- {{id: t_in, node_id: t, key: {MERGED_PORT_KEY}, direction: in, port_type: in}}",
    ]
    if not exposed_first:
        template.reverse()
    (tmp_path / "orchestration.yaml").write_text(
        _PROJECT.format(template="\n".join(template)), encoding="utf-8"
    )
    data = _load_from_directory(str(tmp_path))
    hops = [e for e in data["edges"] if e["source_port_id"] == "virtual_x_out"]
    assert [e["target_port_id"] for e in hops] == ["t_in"]
    report = validate_graph(nodes=data["nodes"], edges=data["edges"], ports=data["ports"])
    assert [c for c in report.errors if c.id.startswith(EXPOSED_IN_CODE)] == []


def test_builder_default_target_is_the_templates_merged_in():
    orch = Orchestration("t")
    tool = orch.add_node("tool", "TOOL", script="t.py", manifest="t.yaml")
    tpl = orch.add_node(
        "tpl",
        "ORCHESTRATION",
        script="tpl.py",
        manifest="tpl.yaml",
        ports=[
            {"name": EXPOSED_KEY, "port_type": "in"},
            {"name": MERGED_PORT_KEY, "port_type": "in"},
        ],
    )
    edge = orch.add_edge(tool, tpl, kind="INVOKE")
    assert edge.target_port_id == next(p["id"] for p in tpl.ports if p["name"] == MERGED_PORT_KEY)


def test_an_unwired_exposed_in_is_reported_unconnected():
    """Saving an orchestration needs every port occupied, a template instance's
    included, so an unwired exposed in is reported, as on the platform."""
    from perceivo.validator._orchestration._ports import _validate_all_ports_connected

    nodes, ports = _graph()
    nodes[1]["config"] = {}  # x does not hop to t: t is not a mainflow target
    edges = [_START, {"source_port_id": "a_tool", "target_port_id": "t_in", "kind": "INVOKE"}]
    types = {n["id"]: n["component_type"] for n in nodes}
    checks = _validate_all_ports_connected(ports, edges, types.get, nodes)
    assert [c for c in checks if EXPOSED_KEY in c.message or "'t_x'" in c.message], checks


def test_a_hop_onto_a_template_does_not_fill_its_exposed_in():
    """A hop occupies the merged in only, as on the platform, so the exposed in stays
    open and the orchestration is refused until it can be wired (when the platform routes exposed ports)."""
    from perceivo.validator._orchestration._ports import _validate_all_ports_connected

    nodes, ports = _graph()  # x hops to t
    types = {n["id"]: n["component_type"] for n in nodes}
    checks = _validate_all_ports_connected(ports, [_START], types.get, nodes)
    on_t = [c.message for c in checks if "ORCHESTRATION node" in c.message]
    assert on_t and all("'t_x'" in m for m in on_t), checks


def test_a_dotted_in_on_a_non_template_hop_target_stays_exempt():
    from perceivo.validator._orchestration._ports import _validate_all_ports_connected

    nodes, ports = _graph()
    nodes[2]["component_type"] = "AGENT"
    types = {n["id"]: n["component_type"] for n in nodes}
    checks = _validate_all_ports_connected(ports, [_START], types.get, nodes)
    assert not [c for c in checks if "'t_x'" in c.message], checks
