"""T4: Orchestration.add_edge — port resolution, kind inference, error paths."""

from __future__ import annotations

import pytest

from perceivo.orchestration._builder import Orchestration


def _make_pair():
    orch = Orchestration("t")
    src = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    tgt = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    return orch, src, tgt


def test_add_edge_defaults_to_mainflow_between_agents():
    """An AGENT declares no out port, so it hands on through its Pass-through out."""
    orch, src, tgt = _make_pair()
    edge = orch.add_edge(src, tgt)
    assert edge.kind == "MAINFLOW"
    assert edge.source_port_id == f"virtual_{src.id}_out"
    assert edge.target_port_id == f"port_{tgt.id}_input"
    virtual = next(p for p in src.ports if p["id"] == edge.source_port_id)
    assert virtual["virtual"] is True
    assert orch._port_registry[edge.source_port_id] == src.id


def test_add_edge_infers_invoke_for_policy_source_port():
    orch = Orchestration("t")
    fsm = orch.add_node("f", "FSM", script="f.py", manifest="f.yaml")
    policy = orch.add_node("p", "POLICY", script="p.py", manifest="p.yaml")
    edge = orch.add_edge(fsm, policy, source_port="policy")
    assert edge.kind == "INVOKE"


def test_add_edge_explicit_kind_overrides_inference():
    orch, src, tgt = _make_pair()
    edge = orch.add_edge(src, tgt, kind="invoke")
    assert edge.kind == "INVOKE"


def test_add_edge_uppercases_and_strips_kind():
    orch, src, tgt = _make_pair()
    edge = orch.add_edge(src, tgt, kind=" mainflow ")
    assert edge.kind == "MAINFLOW"


def test_add_edge_unknown_source_port_raises():
    orch, src, tgt = _make_pair()
    with pytest.raises(ValueError, match="no port named 'missing'"):
        orch.add_edge(src, tgt, source_port="missing")


def test_add_edge_unknown_target_port_raises():
    orch, src, tgt = _make_pair()
    with pytest.raises(ValueError, match="no port named 'missing'"):
        orch.add_edge(src, tgt, target_port="missing")


def test_add_edge_source_with_no_out_ports_raises():
    orch = Orchestration("t")
    # END has only IN / external_out — external_out IS an OUT-type, so use a
    # bare node with no defaults to test the "no OUT" path.
    src = orch.add_node("nada", "WHATEVER", script="n.py", manifest="n.yaml")
    tgt = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    with pytest.raises(ValueError, match="no OUT ports"):
        orch.add_edge(src, tgt)


def test_add_edge_target_with_no_in_ports_raises():
    orch = Orchestration("t")
    src = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    tgt = orch.add_node("nada", "WHATEVER", script="n.py", manifest="n.yaml")
    with pytest.raises(ValueError, match="no IN ports"):
        orch.add_edge(src, tgt)


def test_add_edge_appends_to_edges_list():
    orch, src, tgt = _make_pair()
    assert orch.edges == []
    edge = orch.add_edge(src, tgt)
    assert orch.edges == [edge]


def test_connect_is_removed_and_add_edge_covers_it():
    """The builder has no ``connect``, and ``add_edge`` produces the edge.

    Asserting the edge as well as the absence keeps the behaviour covered, not
    only the name.
    """
    orch, src, tgt = _make_pair()
    assert not hasattr(orch, "connect")
    assert orch.add_edge(src, tgt).kind == "MAINFLOW"


def test_add_invoke_is_removed_and_add_edge_still_infers_invoke():
    """Same removal, and the inference that made the shim redundant.

    ``add_invoke`` existed to spell INVOKE explicitly. ``add_edge`` infers it
    from a named source port, which is why the shim could be dropped rather
    than replaced -- so the kind assertion here is load-bearing, not decoration:
    without it, removing the verb would look identical to losing INVOKE edges.
    """
    orch = Orchestration("t")
    fsm = orch.add_node("f", "FSM", script="f.py", manifest="f.yaml")
    policy = orch.add_node("p", "POLICY", script="p.py", manifest="p.yaml")
    assert not hasattr(orch, "add_invoke")
    edge = orch.add_edge(fsm, policy, source_port="policy")
    assert edge.kind == "INVOKE"


def test_add_edge_picks_first_out_port_when_multiple():
    orch = Orchestration("t")
    src = orch.add_node(
        "multi",
        "START",
        script="a.py",
        manifest="a.yaml",
        extra_ports=[{"name": "secondary_out", "port_type": "out"}],
    )
    tgt = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    edge = orch.add_edge(src, tgt)
    # The first OUT port is START's default "output", not the extra. (START is the
    # only type that declares an out: every other type's Pass-through out is virtual.)
    assert edge.source_port_id == f"port_{src.id}_output"


# ---------------------------------------------------------------------------
# One port, one edge: a second edge on either endpoint port is refused.
# ---------------------------------------------------------------------------


def _multi(match: str | None):
    from perceivo.orchestration._builder._modes import PortModeError

    return pytest.raises(PortModeError, match=match)


def test_second_invoke_from_one_port_raises_orch_multi():
    orch = Orchestration("t")
    fsm = orch.add_node("f", "FSM", script="f.py", manifest="f.yaml")
    p1 = orch.add_node("p1", "POLICY", script="p1.py", manifest="p1.yaml")
    p2 = orch.add_node("p2", "POLICY", script="p2.py", manifest="p2.yaml")
    orch.add_edge(fsm, p1, source_port="policy")
    with _multi(r"Port 'f\.policy' already has an edge \(max 1\)") as err:
        orch.add_edge(fsm, p2, source_port="policy")
    assert err.value.code == "ORCH-MULTI"
    assert len(orch.edges) == 1


def test_second_mainflow_into_one_in_port_raises_orch_multi():
    orch = Orchestration("t")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    c = orch.add_node("c", "AGENT", script="c.py", manifest="c.yaml")
    orch.add_edge(a, c)
    with _multi(r"Port 'c\.input' already has an edge") as err:
        orch.add_edge(b, c)
    assert err.value.code == "ORCH-MULTI"


def test_start_out_used_twice_raises_orch_multi():
    orch = Orchestration("t")
    s = orch.add_node("s", "START", script="s.py", manifest="s.yaml")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    orch.add_edge(s, a)
    with _multi("already has an edge") as err:
        orch.add_edge(s, b)
    assert err.value.code == "ORCH-MULTI"


def test_config_hop_occupies_target_in_port():
    orch = Orchestration("t")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    e = orch.add_node("e", "END", script="e.py", manifest="e.yaml")
    a.config["mainflow_target_node_ref"] = e.id
    with _multi(r"Port 'e\.") as err:
        orch.add_edge(b, e)
    assert err.value.code == "ORCH-MULTI"


def test_mode_error_wins_over_orch_multi():
    """A Pass-through node's second successor keeps its VAL-PORT-MODE-002 code."""
    orch = Orchestration("t")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml", mode="pass_through")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    c = orch.add_node("c", "AGENT", script="c.py", manifest="c.yaml")
    orch.add_edge(a, b)
    with _multi(None) as err:
        orch.add_edge(a, c)
    assert err.value.code == "VAL-PORT-MODE-002"


def test_auto_inject_refuses_two_roots_and_adds_nothing():
    orch = Orchestration("t")
    orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    with _multi(r"START can connect to only one node; roots: a, b\.") as err:
        orch._auto_inject_endpoints()
    assert err.value.code == "ORCH-MULTI"
    assert [n.name for n in orch.nodes.values()] == ["a", "b"]
    assert orch.edges == []


def test_auto_inject_refuses_two_leaves():
    orch = Orchestration("t")
    a = orch.add_node("a", "FSM", script="a.py", manifest="a.yaml")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    c = orch.add_node("c", "AGENT", script="c.py", manifest="c.yaml")
    orch.add_edge(a, b)
    orch.add_edge(a, c, source_port="policy", kind="MAINFLOW")
    with _multi(r"END can connect to only one node; leaves: b, c\.") as err:
        orch._auto_inject_endpoints()
    assert err.value.code == "ORCH-MULTI"
    assert all(n.component_type not in ("START", "END") for n in orch.nodes.values())


def test_auto_inject_wires_one_root_and_one_leaf():
    orch = Orchestration("t")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    orch.add_edge(a, b)
    orch._auto_inject_endpoints()
    assert len(orch.edges) == 3
    assert {e.target_port_id for e in orch.edges} >= {f"port_{a.id}_input", "port_auto_end_input"}


def test_library_endpoints_refuse_two_roots():
    from perceivo.orchestration._builder._graph_edit import add_library_endpoints

    orch = Orchestration("t")
    orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    with _multi("START can connect to only one node; roots: a, b"):
        add_library_endpoints(orch)
    assert len(orch.nodes) == 2


def test_library_endpoints_refuse_two_orchestration_leaves():
    """Two nested leaves would both hop onto END's one in port through config."""
    from perceivo.orchestration._builder._graph_edit import add_library_endpoints

    orch = Orchestration("t")
    s = orch.add_node("s", "START", script="s.py", manifest="s.yaml")
    n1 = orch.add_node("n1", "ORCHESTRATION", project="nested/n1")
    orch.add_node("n2", "ORCHESTRATION", project="nested/n2")
    orch.add_edge(s, n1)
    with _multi("END can connect to only one node; leaves: n1, n2"):
        add_library_endpoints(orch)
    assert "mainflow_target_node_ref" not in n1.config


def _called_pair(kind: str):
    """A chain node and the node it calls over INVOKE: one root, one leaf."""
    orch = Orchestration("t")
    if kind == "agent":
        a = orch.add_node(
            "a",
            "AGENT",
            script="a.py",
            manifest="a.yaml",
            extra_ports=[{"name": "tools", "port_type": "tool"}],
        )
        t = orch.add_node("t", "TOOL", script="t.py", manifest="t.yaml")
        orch.add_edge(a, t, source_port="tools", kind="INVOKE")
    else:
        a = orch.add_node("a", "FSM", script="a.py", manifest="a.yaml")
        t = orch.add_node("t", "POLICY", script="t.py", manifest="t.yaml")
        orch.add_edge(a, t, source_port="policy")
    return orch, a, t


def _chain_pairs(orch):
    owner = orch._port_registry
    return sorted(
        (owner[e.source_port_id], owner[e.target_port_id])
        for e in orch.edges
        if e.kind == "MAINFLOW"
    )


@pytest.mark.parametrize("kind", ["agent", "fsm"])
def test_auto_inject_skips_invoke_targets(kind):
    orch, a, _ = _called_pair(kind)
    orch._auto_inject_endpoints()
    assert _chain_pairs(orch) == sorted([("auto_start", a.id), (a.id, "auto_end")])


@pytest.mark.parametrize("kind", ["agent", "fsm"])
def test_library_endpoints_skip_invoke_targets(kind):
    from perceivo.orchestration._builder._graph_edit import add_library_endpoints

    orch, a, _ = _called_pair(kind)
    start, end = add_library_endpoints(orch)
    assert _chain_pairs(orch) == sorted([(start.id, a.id), (a.id, end.id)])


def test_start_config_hop_occupies_its_out_port():
    """START hopping to b through config has used its one out port."""
    orch = Orchestration("t")
    s = orch.add_node("s", "START", script="s.py", manifest="s.yaml")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    s.config["mainflow_target_node_ref"] = b.id
    with _multi(r"Port 's\.") as err:
        orch.add_edge(s, a)
    assert err.value.code == "ORCH-MULTI"


def test_hop_to_another_node_than_the_edge_still_occupies_its_target():
    """An edge a->b does not cancel a's config hop to e: e's in port is taken."""
    orch = Orchestration("t")
    a = orch.add_node("a", "AGENT", script="a.py", manifest="a.yaml")
    b = orch.add_node("b", "AGENT", script="b.py", manifest="b.yaml")
    c = orch.add_node("c", "AGENT", script="c.py", manifest="c.yaml")
    e = orch.add_node("e", "END", script="e.py", manifest="e.yaml")
    orch.add_edge(a, b)
    a.config["mainflow_target_node_ref"] = e.id
    with _multi(r"Port 'e\.") as err:
        orch.add_edge(c, e)
    assert err.value.code == "ORCH-MULTI"
