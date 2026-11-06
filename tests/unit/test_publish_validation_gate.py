"""``perceivo publish`` refuses a component that fails validation.

The gate validates each bundle component with the vendored platform validator,
from the bundle's own script, manifest and port rows, before anything is sent.
Every refusal here has a control that differs only in the defect and passes, so
a gate that refused everything would not pass this file.
"""

from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from perceivo._cli import main as perceivo_cli
from perceivo.orchestration import publish
from perceivo.orchestration.publish import PublishError, _refuse_invalid_components
from perceivo.validator._bundle_components import raw_manifest, validate_bundle_components

from .fixtures_public_api import write_project

publish_module = importlib.import_module("perceivo.orchestration.publish")

FIXTURES = Path(__file__).resolve().parents[1] / "platform_parity" / "fixtures" / "components"
#: A platform seed component the pinned platform validator passes clean.
CLEAN = "generic-start.cbcomponent.json"


def _seed_component() -> dict:
    component: dict[str, Any] = json.loads((FIXTURES / CLEAN).read_text(encoding="utf-8"))[
        "component"
    ]
    return component


def _bundle(component: dict) -> dict:
    return {"components": {"comp_0": component}}


def _broken(component: dict) -> dict:
    broken = copy.deepcopy(component)
    broken["script"] = "def f(:\n    pass\n"
    return broken


def test_the_clean_seed_component_passes_the_gate():
    bundle = _bundle(_seed_component())
    assert all(r.report.valid for r in validate_bundle_components(bundle))
    _refuse_invalid_components(bundle)


def test_a_failing_component_is_refused_with_its_check_ids():
    component = _broken(_seed_component())
    with pytest.raises(PublishError) as err:
        _refuse_invalid_components(_bundle(component))
    refusal = err.value
    assert refusal.status_code is None
    ids = [c["id"] for c in refusal.checks]
    assert ids and all(i.startswith("VAL-SYNTAX") for i in ids), ids
    assert all(c["message"].startswith(f"{component['name']} (START): ") for c in refusal.checks)
    assert "refused before sending: 1 component(s) fail validation" in str(refusal)
    for check_id in ids:
        assert check_id in str(refusal)


def test_the_gate_reads_a_base64_manifest_as_the_platform_does():
    import base64

    component = _seed_component()
    plain = raw_manifest(component["manifest_yaml"])
    encoded = copy.deepcopy(component)
    encoded["manifest_yaml"] = base64.b64encode(plain.encode("utf-8")).decode("ascii")
    assert raw_manifest(encoded["manifest_yaml"]) == plain
    _refuse_invalid_components(_bundle(encoded))


def _no_send(monkeypatch):
    async def refuse(*args, **kwargs):  # pragma: no cover - reached only on a defect
        raise AssertionError("publish sent a bundle the gate should have refused")

    monkeypatch.setattr(publish_module.transport, "request", refuse)


def _project(tmp_path: Path, monkeypatch, component: dict) -> str:
    """A project whose built bundle carries *component*.

    The builder's own START -> END project has no component scripts, so the
    bundle the project builds is replaced with one holding the seed component:
    the gate judges the bundle, whatever built it.
    """
    project = write_project(tmp_path / "proj")
    real = publish_module.orchestration_to_bundle

    def build(path):
        bundle = real(path)
        bundle["components"] = {"comp_0": copy.deepcopy(component)}
        return bundle

    monkeypatch.setattr(publish_module, "orchestration_to_bundle", build)
    return project


async def test_publish_refuses_before_sending(tmp_path, monkeypatch):
    _no_send(monkeypatch)
    project = _project(tmp_path, monkeypatch, _broken(_seed_component()))
    with pytest.raises(PublishError) as err:
        await publish(project, credentials=None)
    assert err.value.status_code is None


async def test_a_dry_run_is_gated_too(tmp_path, monkeypatch):
    _no_send(monkeypatch)
    project = _project(tmp_path, monkeypatch, _broken(_seed_component()))
    with pytest.raises(PublishError):
        await publish(project, dry_run=True)


async def test_the_control_project_dry_runs_clean(tmp_path, monkeypatch):
    _no_send(monkeypatch)
    project = _project(tmp_path, monkeypatch, _seed_component())
    result = await publish(project, dry_run=True)
    assert result.dry_run and result.bundle["components"]


def test_the_cli_exits_non_zero_listing_the_checks(tmp_path, monkeypatch):
    _no_send(monkeypatch)
    project = _project(tmp_path, monkeypatch, _broken(_seed_component()))
    result = CliRunner().invoke(perceivo_cli, ["publish", project, "--dry-run"])
    assert result.exit_code != 0
    assert "VAL-SYNTAX" in result.output
    assert "Traceback" not in result.output


def test_the_cli_control_dry_run_exits_zero(tmp_path, monkeypatch):
    _no_send(monkeypatch)
    project = _project(tmp_path, monkeypatch, _seed_component())
    result = CliRunner().invoke(perceivo_cli, ["publish", project, "--dry-run"])
    assert result.exit_code == 0, result.output
