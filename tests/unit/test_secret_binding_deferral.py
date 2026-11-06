"""``validate orchestration --bindable-secret``: the seed gate's bind-stage carve-out.

Mirrors the platform seed gate's carve-out and its tests. An ORCH-SECRET-001
error is dropped only when the binding key is present and null, the node
declares the name in ``secret_bindings.declarations``, and the caller named it
bindable. Anything else is reported exactly as without the option.
"""

import json

import yaml
from click.testing import CliRunner

from perceivo._cli import main as perceivo_cli
from perceivo.validator._orchestration._secret_deferral import (
    deferred_secret_bindings,
    is_deferred_secret_error,
)
from tests.unit.test_secret_binding_parity import _config, _import


def _secret_ids(project, config, *bindable):
    args = ["validate", "orchestration", str(project), "--json"]
    for name in bindable:
        args += ["--bindable-secret", name]
    result = CliRunner().invoke(perceivo_cli, args, env={"PERCEIVO_CONFIG": config})
    report = json.JSONDecoder().raw_decode(result.output[result.output.index("{") :])[0]
    return [c["id"] for c in report["checks"] if "SECRET" in c["id"]]


def _project(tmp_path, monkeypatch):
    config = _config(tmp_path, {})
    project, _ = _import(tmp_path, config, monkeypatch)
    return project, config


def _edit_start(project, edit):
    path = project / "orchestration.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(next(n for n in data["nodes"] if n["id"] == "start")["config"]["secret_bindings"])
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_a_null_declared_bindable_secret_is_deferred(tmp_path, monkeypatch):
    project, config = _project(tmp_path, monkeypatch)
    assert "ORCH-SECRET-001" in _secret_ids(project, config)
    assert _secret_ids(project, config, "API_KEY") == []


def test_a_secret_the_caller_did_not_name_is_still_an_error(tmp_path, monkeypatch):
    project, config = _project(tmp_path, monkeypatch)
    assert "ORCH-SECRET-001" in _secret_ids(project, config, "OTHER_KEY")


def test_an_absent_binding_key_is_still_an_error(tmp_path, monkeypatch):
    project, config = _project(tmp_path, monkeypatch)
    _edit_start(project, lambda sb: sb["bindings"].pop("API_KEY"))
    assert "ORCH-SECRET-001" in _secret_ids(project, config, "API_KEY")


def test_a_binding_the_node_does_not_declare_is_not_what_defers(tmp_path, monkeypatch):
    project, config = _project(tmp_path, monkeypatch)

    path = project / "orchestration.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    start = next(n for n in data["nodes"] if n["id"] == "start")["config"]
    sb = start["secret_bindings"]
    sb["declarations"] = [d for d in sb["declarations"] if d["name"] != "API_KEY"]
    # The node's own required_secrets still demands API_KEY (the platform reads the
    # requirement from node config, not from the component's manifest).
    start["required_secrets"] = [{"name": "API_KEY"}]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    assert "ORCH-SECRET-001" in _secret_ids(project, config, "API_KEY")


def test_without_bindable_names_nothing_is_deferred():
    nodes = [
        {
            "name": "Tool",
            "config": {
                "secret_bindings": {
                    "declarations": [{"name": "K"}],
                    "bindings": {"K": None},
                }
            },
        }
    ]
    assert deferred_secret_bindings(nodes, frozenset()) == {}
    assert deferred_secret_bindings(nodes, frozenset({"K"})) == {"Tool": {"K"}}


def test_a_reworded_message_fails_closed():
    deferred = {"Tool": {"K"}}
    good = (
        '[VAL-SECRET-001] TOOL "Tool" requires secret "K" but none is assigned. '
        "Set the secret's id (GUID) at config.secret_bindings.bindings.K on this node."
    )
    assert is_deferred_secret_error(good, deferred)
    assert not is_deferred_secret_error(good.replace(" on this node", " here"), deferred)
    assert not is_deferred_secret_error(good.replace('"Tool"', '"Other"'), deferred)
    assert not is_deferred_secret_error("[VAL-PARAM-001] " + good[17:], deferred)
