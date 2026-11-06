"""The template catalog is the platform library, and every entry runs.

(a) **Names.** The library entries are exactly the platform template library's
twenty components and five orchestrations; the SDK's orchestration scaffolds may
sit beside them under names that do not collide.

(b) **Runnable.** For every entry: ``templates.use``, then the public path
validator on what it wrote, then a local run -- ``runner.run_component`` for a
component, ``runner.run_orchestration`` for an orchestration, after
:func:`~tests.unit._template_harness.fill_slots` on a copy for a slot template.

(c) **Provenance** and the vendoring rewrite rules are in
``test_templates_provenance``.

The planted controls prove each check can fail; the harness control proves the
slot fill is doing the work.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
from pathlib import Path
from typing import Any

import pytest
import yaml

import perceivo
from perceivo.runner import run_component, run_orchestration
from perceivo.templates import _catalog
from scripts import vendor_template_library as vendor
from tests.start_input_fit import fit_start_input
from tests.unit._template_harness import fill_slots, stubs_that_ran

LIBRARY = Path(_catalog.__file__).with_name("_library")
SOURCE = json.loads((LIBRARY / "SOURCE.json").read_text(encoding="utf-8"))

LIBRARY_COMPONENTS = {
    "ai-foundry-gpt-5-nano-agent",
    "ai-foundry-gpt-5.2-agent",
    "chat-channel-gateway",
    "context-builder",
    "data-adapter",
    "database-connector",
    "delay-wait",
    "elasticsearch",
    "embedding",
    "files",
    "generic-end",
    "generic-start",
    "http-request",
    "human-review",
    "json-handler",
    "llm-request",
    "mcp-tool-runner",
    "milvus",
    "redis-cache",
    "sequential-executor-component",
    "sequential-executor-policy",
}
LIBRARY_ORCHESTRATIONS = {
    "conditional-router",
    "error-handler",
    "iterator",
    "parallel-executor",
    "sequential-executor",
}
#: Slot placeholders each library orchestration ships wired into its FSM's state
#: ports, and how many of them the run must reach (the router takes one branch).
SLOTS = {
    "conditional-router": (2, 1),
    "error-handler": (0, 0),
    "iterator": (1, 1),
    "parallel-executor": (2, 2),
    "sequential-executor": (2, 2),
}
#: The library's name suffix for the component a template ships in each slot.
PLACEHOLDER = "SLOT PLACEHOLDER"
COMPONENT_INPUT = {"prompt": "hi", "message": "hi", "data": {"a": 1}, "query": "select 1"}
#: A template that refuses to run unconfigured -- each says which setting it lacks --
#: is run with the settings a builder would give it in the Inspector (written as the
#: used copy's manifest defaults) and the fields its settings read.
CONFIGURED: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "chat-channel-gateway": ({"platform": "slack", "recipient": "#ops", "message": "hi"}, {}),
    "context-builder": ({}, {"sources": [{"text": "Paris is in France."}]}),
    "database-connector": ({"platform_database_id": "db-1", "table_name": "users"}, {}),
    "elasticsearch": ({"index_name": "docs"}, {}),
    "embedding": ({}, {"chunks": ["hi"]}),
    # A file the local mock seeds into the org storage root.
    "files": ({}, {"file_path": "story_beginning.txt"}),
    "json-handler": (
        {"array_path": "rows", "filter_field": "a", "filter_value": "1"},
        {"rows": [{"a": "1"}, {"a": "2"}]},
    ),
    "milvus": ({"collection_name": "docs"}, {"embeddings": [[0.1, 0.2]], "texts": ["hi"]}),
    "redis-cache": ({}, {"key": "k"}),
    # The States list the platform master ships in its node values; a used copy's
    # manifest default is the empty list, which probes state_1 upward.
    "sequential-executor-component": (
        {"states": '[{"port_name":"state_1"},{"port_name":"state_2"}]'},
        {},
    ),
}
#: A stand-alone FSM component invokes its slots through ``perceivo.flow``, which only
#: an orchestration run provides. It runs with each slot its States list names answered
#: by a stub, and the run must reach every one of them, in order.
FSM_SLOTS = {"sequential-executor-component": ["state_1", "state_2"]}
#: Start input for an orchestration whose first step reads more than a prompt.
# The shipped conditional-router routes on ``max_length`` (branch_1 at <= 199,
# branch_2 at >= 200) with no default branch, so an input without that field
# fails closed by design.
ROUTER_INPUT = {"prompt": "hi", "max_length": 50}
ORCHESTRATION_INPUT: dict[str, dict[str, Any]] = {
    "iterator": {"items": [1, 2]},
    "conditional-router": ROUTER_INPUT,
}

ALL = [t.name for t in perceivo.templates.list()]

#: Library components that cannot run on their own, with the reason. They are
#: still used and validated; only the standalone run is skipped.
NOT_STANDALONE = {
    "sequential-executor-component": (
        "FSM invokes its policy and state ports; covered by the sequential-executor orchestration"
    ),
}


def _errors(report: Any) -> list[str]:
    return [c.id for c in report.errors]


def _exercise(name: str, into: Path) -> dict[str, Any]:
    """(b) for one entry: use -> validate -> run. Returns what happened."""
    template = perceivo.templates.get(name)
    written = perceivo.templates.use(name, into=str(into / "used"))
    if template.kind == "component":
        report = perceivo.validator.validate_component(written)
        script = next(written.glob("*.py"))
        assert template.component_type is not None
        params, extra = CONFIGURED.get(name, ({}, {}))
        if name == "http-request":
            params = {"base_url": _loopback_server()}
        _set_defaults(script.with_suffix(".yaml"), params)
        result = asyncio.run(
            run_component(
                str(script),
                component_type=template.component_type,
                manifest_path=str(script.with_suffix(".yaml")),
                input_data={**COMPONENT_INPUT, **extra},
            )
        )
        return {"errors": _errors(report), "result": result, "stubs": [], "ran": []}
    report = perceivo.validator.validate_orchestration(written)
    filled, stubs = fill_slots(written, into / "filled")
    filled_report = perceivo.validator.validate_orchestration(filled)
    result = asyncio.run(
        run_orchestration(
            str(filled),
            input_data=fit_start_input(filled, ORCHESTRATION_INPUT.get(name, {"prompt": "hi"})),
        )
    )
    placeholders = _placeholders(written)
    ran = [
        t.node
        for t in getattr(result, "trace", None) or []
        if t.node in placeholders and t.status == "ok"
    ]
    return {
        "errors": _errors(report) + _errors(filled_report),
        "result": result,
        "stubs": stubs,
        "placeholders": placeholders,
        "ran": list(dict.fromkeys(ran)) + stubs_that_ran(result, stubs),
    }


def _placeholder_ids(raw: dict[str, Any]) -> set[str]:
    return {
        node["id"]
        for node in raw.get("nodes", [])
        if str((node.get("component_metadata") or {}).get("name", "")).endswith(PLACEHOLDER)
    }


def _placeholders(project: Path) -> list[str]:
    """The names of the slot placeholder nodes a used orchestration ships."""
    raw = yaml.safe_load((project / "orchestration.yaml").read_text(encoding="utf-8"))
    ids = _placeholder_ids(raw)
    return [node["name"] for node in raw.get("nodes", []) if node["id"] in ids]


def _strip_placeholders(project: Path) -> None:
    """Remove every slot placeholder, its ports and its edges, leaving the slots open."""
    path = project / "orchestration.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    ids = _placeholder_ids(raw)
    ports = {port["id"] for port in raw.get("ports", []) if port.get("node_id") in ids}
    raw["nodes"] = [node for node in raw["nodes"] if node["id"] not in ids]
    raw["ports"] = [port for port in raw.get("ports", []) if port["id"] not in ports]
    raw["edges"] = [
        edge
        for edge in raw.get("edges", [])
        if edge["source_port_id"] not in ports and edge["target_port_id"] not in ports
    ]
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8", newline="\n")


def _loopback_server() -> str:
    """A one-route JSON server on 127.0.0.1 for the duration of the test process."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/"


def _set_defaults(manifest: Path, values: dict[str, Any]) -> None:
    """Give the used copy's declared parameters *values* as their defaults."""
    if not values:
        return
    doc = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    declared = {p["name"]: p for p in doc["input_parameters"]}
    for key, value in values.items():
        declared[key]["default"] = value
    manifest.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def _with_bundle_edit(monkeypatch: pytest.MonkeyPatch, name: str, edit: Any) -> None:
    """Serve library entry *name* through ``use`` with *edit* applied to its strings."""
    original = _catalog._library_bundle

    def edited(entry: str) -> dict[str, Any]:
        bundle = original(entry)
        return _map_strings(bundle, edit) if entry == name else bundle

    monkeypatch.setattr(_catalog, "_library_bundle", edited)


def _map_strings(value: Any, edit: Any) -> Any:
    if isinstance(value, str):
        return edit(value)
    if isinstance(value, list):
        return [_map_strings(v, edit) for v in value]
    if isinstance(value, dict):
        return {k: _map_strings(v, edit) for k, v in value.items()}
    return value


# --- (a) names ------------------------------------------------------------------


def library_name_findings(entries: dict[str, dict[str, Any]]) -> list[str]:
    """Every way a library record's names differ from the platform library's."""
    components = {n for n, e in entries.items() if e["kind"] == "component"}
    orchestrations = {n for n, e in entries.items() if e["kind"] == "orchestration"}
    findings = [f"extra component {n}" for n in sorted(components - LIBRARY_COMPONENTS)]
    findings += [f"missing component {n}" for n in sorted(LIBRARY_COMPONENTS - components)]
    findings += [
        f"extra orchestration {n}" for n in sorted(orchestrations - LIBRARY_ORCHESTRATIONS)
    ]
    findings += [
        f"missing orchestration {n}" for n in sorted(LIBRARY_ORCHESTRATIONS - orchestrations)
    ]
    return findings


def test_the_library_is_the_platform_library():
    assert library_name_findings(SOURCE["entries"]) == []


def test_control_4_an_extra_or_missing_name_is_a_finding():
    planted = dict(SOURCE["entries"])
    planted["json-transform"] = {"kind": "component"}
    del planted["delay-wait"]
    assert library_name_findings(planted) == [
        "extra component json-transform",
        "missing component delay-wait",
    ]


def test_the_catalog_is_the_library_plus_non_colliding_scaffolds():
    catalog = {t.name: t for t in perceivo.templates.list()}
    library = {n for n, t in catalog.items() if t.template_source_id is not None}
    assert library == LIBRARY_COMPONENTS | LIBRARY_ORCHESTRATIONS
    scaffolds = set(catalog) - library
    assert scaffolds and all(catalog[n].kind == "orchestration" for n in scaffolds)
    assert len(catalog) == len(library) + len(scaffolds)
    assert len(catalog) >= 23


def test_the_sdk_only_component_templates_are_gone():
    catalog = {t.name: t for t in perceivo.templates.list()}
    assert "json-transform" not in catalog
    # http-request is back, but as the library's master, not the SDK's own scaffold.
    assert (
        catalog["http-request"].template_source_id == SOURCE["entries"]["http-request"]["asset_id"]
    )


def test_database_connector_is_the_librarys_agent():
    template = perceivo.templates.get("database-connector")
    assert template.component_type == "AGENT"
    bundle = _catalog._library_bundle("database-connector")["component"]
    declared = {d["name"] for d in bundle["config"]["input_parameters"]["declarations"]}
    assert {"connection_mode", "platform_database_id", "operation", "custom_query"} <= declared


# --- (b) runnable ---------------------------------------------------------------


def _answer_fsm_slots(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer ``perceivo.flow.invoke`` for a stand-alone FSM component; record the ports."""
    invoked: list[str] = []

    async def invoke(port_name: str, request_data: Any = None, **_: Any) -> dict[str, Any]:
        invoked.append(port_name)
        return {"response_data": {"slot": port_name}}

    monkeypatch.setattr(perceivo.flow, "invoke", invoke)
    return invoked


@pytest.mark.parametrize("name", ALL)
def test_every_entry_is_used_validated_and_run(name, tmp_path, monkeypatch):
    invoked = _answer_fsm_slots(monkeypatch) if name in FSM_SLOTS else None
    outcome = _exercise(name, tmp_path)
    assert outcome["errors"] == []
    if name in NOT_STANDALONE:
        pytest.skip(NOT_STANDALONE[name])
    result = outcome["result"]
    assert result.success, result.error
    if invoked is not None:
        assert invoked == FSM_SLOTS[name]
    if name in SLOTS:
        shipped, reached = SLOTS[name]
        assert outcome["stubs"] == [], "a library orchestration ships an open slot"
        assert len(outcome["placeholders"]) == shipped
        assert len(outcome["ran"]) >= reached
        if shipped:
            assert outcome["ran"], "no slot placeholder appears in the run trace"


def test_every_not_standalone_entry_is_a_library_component():
    assert set(NOT_STANDALONE) <= LIBRARY_COMPONENTS
    assert set(NOT_STANDALONE) <= set(ALL)


def test_the_population_is_the_whole_catalog():
    assert len(ALL) >= 23
    assert set(SLOTS) == LIBRARY_ORCHESTRATIONS


def test_harness_control_a_slot_template_does_not_run_unfilled(tmp_path):
    written = perceivo.templates.use("conditional-router", into=str(tmp_path))
    _strip_placeholders(written)
    assert _placeholders(written) == []
    result = asyncio.run(
        run_orchestration(str(written), input_data=fit_start_input(written, ROUTER_INPUT))
    )
    assert result.success is False
    assert "No connection found for port" in str(result.error)


def test_control_1_a_planted_removed_name_fails_the_run(tmp_path, monkeypatch):
    planted = []

    def plant(text: str) -> str:
        if not planted and "perceivo.primitives.FsmOutput" in text:
            planted.append(True)
            return text.replace("perceivo.primitives.FsmOutput", "perceivo.LayerOutput", 1)
        return text

    _with_bundle_edit(monkeypatch, "sequential-executor", plant)
    outcome = _exercise("sequential-executor", tmp_path)
    assert planted
    assert outcome["result"].success is False
    assert "LayerOutput" in str(outcome["result"].error)


def test_control_2_parallel_executor_without_rule_3_fails_the_run(tmp_path, monkeypatch):
    call = "timeout_seconds=timeout,\n            failure_strategy=failure_strategy,"
    unfixed = (
        "timeout_seconds=timeout,\n"
        '            fail_fast=failure_strategy == "fail_fast",\n'
        "            failure_strategy=failure_strategy,"
    )
    _with_bundle_edit(monkeypatch, "parallel-executor", lambda s: s.replace(call, unfixed))
    outcome = _exercise("parallel-executor", tmp_path)
    assert outcome["result"].success is False
    assert "fail_fast" in str(outcome["result"].error)


def test_control_3_error_handler_without_rule_5_fails_validation(tmp_path, monkeypatch):
    _with_bundle_edit(
        monkeypatch,
        "error-handler",
        lambda s: s.replace(vendor.RULE5_RETURN_NEW, vendor.RULE5_RETURN_OLD),
    )
    outcome = _exercise("error-handler", tmp_path)
    assert any(e.endswith("VAL-UNVERIFIABLE-RESP-001") for e in outcome["errors"]), outcome[
        "errors"
    ]


def test_control_4b_an_unrewritten_entry_fails_the_run(tmp_path, monkeypatch):
    _with_bundle_edit(
        monkeypatch, "sequential-executor", lambda s: s.replace("perceivo.primitives.", "perceivo.")
    )
    outcome = _exercise("sequential-executor", tmp_path)
    assert outcome["result"].success is False
    assert "has no attribute" in str(outcome["result"].error)
