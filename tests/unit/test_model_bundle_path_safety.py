"""Data cannot choose the file a model bundle unpickles.

Each payload only creates a marker directory, so a test sees whether it ran.
"""

from __future__ import annotations

import json
import os
import pickle
from pathlib import Path

import pytest

from perceivo.orchestration import Orchestration
from perceivo.runner._configuration import _warn_unrecognised_config_keys
from perceivo.runner._model_bundle import (
    ModelBundleError,
    load_model_bundle,
    refuse_remote_path,
)
from perceivo.runner._start_input import declared_fields
from perceivo.runner.compiler import compile_project
from perceivo.runner.executor import run_component, run_orchestration

INFER = """
from perceivo.intelligence import InferenceComponent

class Infer(InferenceComponent):
    async def predict(self, input):
        return {"label": str(getattr(self, "model", "no model"))}

ENTRY_CLASS = "Infer"
"""


class _Payload:
    def __init__(self, marker: Path) -> None:
        self.marker = str(marker)

    def __reduce__(self):
        return (os.mkdir, (self.marker,))


class _Component:
    pass


def _bundle(directory: Path, marker: Path, filename: str = "m.bin", at: Path | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (at or directory / filename).write_bytes(pickle.dumps(_Payload(marker)))
    entry = {"filename": filename, "artifact_type": "pickle", "entry_point": True}
    (directory / "_manifest.json").write_text(
        json.dumps({"artifacts": {"m": entry}}), encoding="utf-8"
    )
    return directory


def _json_bundle(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "m.json").write_text('"configured model"', encoding="utf-8")
    entry = {"filename": "m.json", "artifact_type": "json", "entry_point": True}
    (directory / "_manifest.json").write_text(
        json.dumps({"artifacts": {"m": entry}}), encoding="utf-8"
    )
    return directory


def _graph(root: Path, forwarded: dict, node_config: dict | None = None) -> Path:
    """A graph whose AGENT hands *forwarded*, as data it got from outside, to an INFERENCE node."""
    (root / "infer.py").write_text(INFER, encoding="utf-8")
    (root / "up.py").write_text(
        "class C:\n"
        "    async def run(self, inp):\n"
        "        from perceivo.primitives import AgentOutput, Artifact, ArtifactType\n"
        "        return AgentOutput(artifact=Artifact(type=ArtifactType.TEXT, data='u'),\n"
        f"            response_data={forwarded!r}, conversation_log='')\n"
        "ENTRY_CLASS = 'C'\n",
        encoding="utf-8",
    )
    (root / "up.yaml").write_text(
        "extension_type: AGENT\nname: up\ninput_ports:\n- port_name: input\n  port_type: in\n",
        encoding="utf-8",
    )
    (root / "infer.yaml").write_text("extension_type: INFERENCE\nname: infer\n", encoding="utf-8")
    graph = Orchestration("g", project_dir=str(root))
    up = graph.add_node("up", "AGENT", script="up.py", manifest="up.yaml")
    infer = graph.add_node(
        "infer",
        "INFERENCE",
        script="infer.py",
        manifest="infer.yaml",
        config=node_config,
        ports=[{"name": "input", "port_type": "in"}, {"name": "output", "port_type": "out"}],
    )
    graph.add_edge(up, infer)
    graph.add_library_endpoints()
    project = root / "proj"
    graph.save(str(project))
    return project


def _start_input(project: Path) -> dict:
    plan = compile_project(str(project))
    fields = declared_fields(plan.shells_by_id[plan.start_node_id])
    return {name: "hi" for name, field in fields.items() if field.get("required")}


async def _run_graph(project: Path):
    return await run_orchestration(str(project), input_data=_start_input(project))


# 1. A graph node does not take the path from data.


async def test_a_graph_node_refuses_a_model_path_in_its_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    marker = tmp_path / "ran"
    bundle = _bundle(tmp_path / "bundle", marker)
    project = _graph(tmp_path, {"model_path": str(bundle), "features": {}})

    result = await _run_graph(project)

    assert not marker.exists()
    assert not result.success
    assert "node's config" in str(result.error)


async def test_a_graph_node_loads_the_bundle_its_author_configured(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = _json_bundle(tmp_path / "bundle")
    project = _graph(tmp_path, {"features": {}}, node_config={"model_path": str(bundle)})

    result = await _run_graph(project)

    assert result.success, result.error
    assert "configured model" in json.dumps(result.response_data)


def test_a_configured_model_path_is_not_reported_as_ignored(caplog):
    with caplog.at_level("WARNING"):
        _warn_unrecognised_config_keys({"model_path": "./model"})
    assert "model_path" not in caplog.text


async def test_a_direct_run_still_takes_the_path_from_its_input(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "infer.py").write_text(INFER, encoding="utf-8")
    _json_bundle(tmp_path / "model")

    result = await run_component(
        str(tmp_path / "infer.py"),
        component_type="INFERENCE",
        input_data={"model_path": "./model", "features": {}},
    )

    assert result.success, result.error
    assert "configured model" in json.dumps(result.response_data)


# 2. A remote path is refused before anything opens it.


@pytest.mark.parametrize(
    "path",
    [
        "\\\\host\\share\\model",
        "//host/share/model",
        "\\\\?\\UNC\\host\\share\\model",
        "\\??\\UNC\\host\\share\\model",
        "\\??\\unc\\host\\share\\model",
        "/??/UNC/host/share/model",
        "/??\\UNC/host/share/model",
        "\\.\\??\\UNC\\host\\share\\model",
        "\\??\\GLOBALROOT\\Device\\Mup\\host\\share\\model",
        "https://host/model",
        "file:///model",
    ],
)
def test_a_remote_model_path_is_refused_before_it_is_opened(path, monkeypatch):
    def fail(*_args):
        raise AssertionError("the path was opened")

    monkeypatch.setattr("perceivo.runner._model_bundle.read_manifest", fail)
    monkeypatch.setattr("perceivo.runner._model_bundle.bundle_dir", fail)
    with pytest.raises(ModelBundleError, match="remote location"):
        load_model_bundle(_Component(), path)


@pytest.mark.parametrize(
    "path", ["C:/x/model", "C:\\x\\model", "./model", "../model", "/opt/model", "model"]
)
def test_a_local_path_form_is_not_refused(path):
    refuse_remote_path(path)


def test_a_local_absolute_path_is_not_taken_for_a_remote_one(tmp_path):
    component = _Component()
    load_model_bundle(component, str(_json_bundle(tmp_path / "model")))
    assert component.model == "configured model"


# An unknown type is refused, not read as a pickle.


def test_an_unknown_artifact_type_is_refused_and_does_not_run(tmp_path):
    marker = tmp_path / "ran"
    bundle = _bundle(tmp_path / "bundle", marker)
    manifest = json.loads((bundle / "_manifest.json").read_text(encoding="utf-8"))
    manifest["artifacts"]["m"]["artifact_type"] = "not-a-type"
    (bundle / "_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ModelBundleError, match="Unknown artifact_type"):
        load_model_bundle(_Component(), str(bundle))
    assert not marker.exists()


# 3. A manifest cannot point outside its bundle.


def test_a_manifest_filename_above_the_bundle_is_refused(tmp_path):
    marker = tmp_path / "ran"
    outside = tmp_path / "elsewhere.bin"
    bundle = _bundle(tmp_path / "bundle", marker, filename="../elsewhere.bin", at=outside)

    with pytest.raises(ModelBundleError, match="outside the bundle directory"):
        load_model_bundle(_Component(), str(bundle))
    assert not marker.exists()


def test_an_absolute_manifest_filename_outside_the_bundle_is_refused(tmp_path):
    marker = tmp_path / "ran"
    outside = tmp_path / "elsewhere.bin"
    bundle = _bundle(tmp_path / "bundle", marker, filename=str(outside), at=outside)

    with pytest.raises(ModelBundleError, match="outside the bundle directory"):
        load_model_bundle(_Component(), str(bundle))
    assert not marker.exists()


def test_a_remote_manifest_filename_is_refused(tmp_path):
    bundle = _json_bundle(tmp_path / "bundle")
    manifest = json.loads((bundle / "_manifest.json").read_text(encoding="utf-8"))
    manifest["artifacts"]["m"]["filename"] = "\\\\host\\share\\m.bin"
    (bundle / "_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ModelBundleError, match="remote location"):
        load_model_bundle(_Component(), str(bundle))


def test_a_subdirectory_file_inside_the_bundle_still_loads(tmp_path):
    bundle = _json_bundle(tmp_path / "bundle")
    (bundle / "sub").mkdir()
    (bundle / "sub" / "m.json").write_text('"nested"', encoding="utf-8")
    manifest = json.loads((bundle / "_manifest.json").read_text(encoding="utf-8"))
    manifest["artifacts"]["m"]["filename"] = "sub/m.json"
    (bundle / "_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    component = _Component()
    load_model_bundle(component, str(bundle))
    assert component.model == "nested"
