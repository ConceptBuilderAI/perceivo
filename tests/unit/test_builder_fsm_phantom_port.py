"""An FSM's mainflow hop leaves from its phantom out port, never a declared one in use."""

from __future__ import annotations

from perceivo.orchestration._builder import Orchestration
from perceivo.orchestration._builder._graph_edit import phantom_out_port
from perceivo.orchestration._builder._models import Edge


def _fsm_with_output(script="f.py"):
    orch = Orchestration("t")
    ports = [{"name": "input", "port_type": "in"}, {"name": "output", "port_type": "out"}]
    return orch, orch.add_node("f", "FSM", script=script, ports=ports)


def _fsm_fn(input, ext):
    return None


def test_an_unused_output_becomes_the_phantom_and_is_kept_as_it():
    orch, fsm = _fsm_with_output()
    port = phantom_out_port(orch, fsm)
    assert port["name"] == "output" and port["virtual"] is True
    assert phantom_out_port(orch, fsm) is port


def test_a_generated_manifest_no_longer_declares_the_output_it_gave_up():
    orch, fsm = _fsm_with_output(_fsm_fn)
    assert fsm.manifest_source is not None
    phantom_out_port(orch, fsm)
    assert "output" not in fsm.manifest_source


def test_an_fsm_with_no_output_gets_a_dedicated_phantom_port():
    orch = Orchestration("t")
    fsm = orch.add_node("f", "FSM", script="f.py", ports=[{"name": "input", "port_type": "in"}])
    port = phantom_out_port(orch, fsm)
    assert port["name"] == "mainflow" and port["virtual"] is True
    assert orch._port_registry[port["id"]] == fsm.id


def test_an_output_an_edge_uses_stays_declared_and_the_hop_gets_its_own_port():
    orch, fsm = _fsm_with_output()
    output = next(p for p in fsm.ports if p["name"] == "output")
    orch.edges.append(Edge(source_port_id=output["id"], target_port_id="x", kind="INVOKE"))
    port = phantom_out_port(orch, fsm)
    assert port["name"] == "mainflow"
    assert not output.get("virtual")
