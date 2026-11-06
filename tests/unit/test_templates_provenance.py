"""The vendored template library's provenance and rewrite rules.

(c) **Provenance.** Each vendored file's sha256 is ``SOURCE.json``'s
``vendored_sha256``; each component copy's manifest carries the library master's
``template_source_id``; nothing ``use`` writes carries the System label.

The rewrite rules ``scripts/vendor_template_library.py`` applies are each
scoped and leave the vendored content a fixed point. Split out of
``test_templates_plane``, which keeps the names and the runs.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

import perceivo
from scripts import vendor_template_library as vendor
from tests.unit.test_templates_plane import (
    LIBRARY,
    LIBRARY_COMPONENTS,
    LIBRARY_ORCHESTRATIONS,
    SOURCE,
)

# --- (c) provenance -------------------------------------------------------------


def provenance_findings(library: Path, record: dict[str, Any]) -> list[str]:
    """Every vendored file whose bytes differ from its recorded sha256."""
    return [
        name
        for name, entry in sorted(record["entries"].items())
        if hashlib.sha256((library / entry["file"]).read_bytes()).hexdigest()
        != entry["vendored_sha256"]
    ]


def test_every_vendored_file_matches_its_recorded_hash():
    assert provenance_findings(LIBRARY, SOURCE) == []
    files = {p.name for p in LIBRARY.iterdir() if p.is_file()}
    assert files == {e["file"] for e in SOURCE["entries"].values()} | {"SOURCE.json"}


def test_control_5_one_changed_byte_is_a_finding(tmp_path):
    copy = tmp_path / "_library"
    copy.mkdir()
    for entry in SOURCE["entries"].values():
        (copy / entry["file"]).write_bytes((LIBRARY / entry["file"]).read_bytes())
    target = copy / SOURCE["entries"]["delay-wait"]["file"]
    data = bytearray(target.read_bytes())
    data[-2] = ord("X") if data[-2] != ord("X") else ord("Y")
    target.write_bytes(bytes(data))
    assert provenance_findings(copy, SOURCE) == ["delay-wait"]


def test_every_rule_5_edit_landed_in_the_vendored_error_handler():
    text = (LIBRARY / SOURCE["entries"]["error-handler"]["file"]).read_text(encoding="utf-8")
    edits = [
        (vendor.RULE5_RETURN_OLD, vendor.RULE5_RETURN_NEW),
        (vendor.RULE5_DOC_OLD, vendor.RULE5_DOC_NEW),
        *vendor.RULE5_PROSE,
    ]
    assert len(edits) == 8
    for old, new in edits:
        assert json.dumps(new)[1:-1] in text, new
        assert json.dumps(old)[1:-1] not in text, old
    primary = json.loads(text)["components"]["comp_4"]
    prose = json.dumps(
        [
            primary["description"],
            primary["manifest_yaml"],
            primary["config"]["input_parameters"]["declarations"],
            primary["script"],
        ]
    )
    for claim in ("pass data through", "straight through", "the same data", "pass-through"):
        assert claim not in prose, claim


def test_the_vendored_content_is_a_fixed_point_of_the_rewrite():
    """Re-applying every rule changes nothing: no removed name is left to rewrite."""
    for name, entry in SOURCE["entries"].items():
        data = (LIBRARY / entry["file"]).read_bytes()
        assert vendor.serialise(vendor.rewrite_bundle(json.loads(data), name)) == data, name


def test_the_recorded_asset_ids_are_the_platform_derivation():
    for name, entry in SOURCE["entries"].items():
        assert entry["asset_id"] == perceivo.templates.get(name).template_source_id
    assert SOURCE["entries"]["generic-start"]["asset_id"] == "a0000000-0000-000a-00c0-000000000011"
    assert (
        SOURCE["entries"]["sequential-executor"]["asset_id"]
        == "a0000000-0000-0006-0000-000000000001"
    )


@pytest.mark.parametrize("name", sorted(LIBRARY_COMPONENTS))
def test_a_component_copy_carries_its_library_id(name, tmp_path):
    written = perceivo.templates.use(name, into=str(tmp_path))
    manifest = yaml.safe_load(next(written.glob("*.yaml")).read_text(encoding="utf-8"))
    assert manifest["template_source_id"] == SOURCE["entries"][name]["asset_id"]


@pytest.mark.parametrize("name", sorted(LIBRARY_COMPONENTS | LIBRARY_ORCHESTRATIONS))
def test_nothing_use_writes_carries_the_system_label(name, tmp_path):
    written = perceivo.templates.use(name, into=str(tmp_path))
    labelled = [
        p.name
        for p in written.rglob("*")
        if p.is_file() and "READ-ONLY" in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert labelled == []


# --- the rewrite rules ----------------------------------------------------------


def test_rule_1_and_2_move_root_classes_under_primitives():
    text = "perceivo.AgentOutput(artifact=perceivo.Artifact(type=perceivo.ArtifactType.JSON))"
    assert vendor.rewrite_text(text, "x") == (
        "perceivo.primitives.AgentOutput(artifact=perceivo.primitives.Artifact("
        "type=perceivo.primitives.ArtifactType.JSON))"
    )
    assert vendor.rewrite_text("perceivo.LayerOutput", "x") == "perceivo.primitives.FsmOutput"
    assert vendor.rewrite_text("@perceivo.agent", "x") == "@perceivo.agent"


def test_rule_3_is_scoped_to_parallel_executor():
    text = '\n    fail_fast = failure_strategy == "fail_fast"\n    x(\n        fail_fast=fail_fast,\n    )'
    assert "fail_fast=" not in vendor.rewrite_text(text, "parallel-executor")
    assert vendor.rewrite_text(text, "sequential-executor") == text


def test_rule_5_is_scoped_to_error_handler_and_fixes_every_primary_claim():
    edits = [
        (vendor.RULE5_RETURN_OLD, vendor.RULE5_RETURN_NEW),
        (vendor.RULE5_DOC_OLD, vendor.RULE5_DOC_NEW),
        *vendor.RULE5_PROSE,
    ]
    text = "\n".join(old for old, _ in edits)
    out = vendor.rewrite_text(text, "error-handler")
    assert out == "\n".join(new for _, new in edits)
    assert "forwards" not in out
    assert "pass-through" not in out
    assert vendor.rewrite_text(text, "parallel-executor") == text


def test_rule_6_drops_private_ticket_references():
    # Spelled in two pieces so this file itself carries no ticket identifier.
    marker = "TI" + "CK-999"
    assert vendor.rewrite_text(f"# Fail-closed ({marker}): x", "x") == "# Fail-closed: x"
