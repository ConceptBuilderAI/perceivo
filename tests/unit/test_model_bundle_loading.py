"""A trained-model bundle loads as the platform's loader loads it, or says why not."""

from __future__ import annotations

import io
import json
import pickle
import sys
import types

import pytest

from perceivo.runner._model_bundle import (
    MANIFEST_NAME,
    ModelBundleError,
    bundle_dir,
    deserialize_artifact,
    load_model_bundle,
    read_manifest,
)

MANIFEST = MANIFEST_NAME


def _bundle(path, artifacts, files=None, **extra):
    (path / MANIFEST).write_text(json.dumps({"artifacts": artifacts, **extra}), encoding="utf-8")
    for name, data in (files or {}).items():
        (path / name).write_bytes(data)
    return path


def _entry(artifact_type="pickle"):
    return {"filename": "m.bin", "artifact_type": artifact_type, "entry_point": True}


class _Model:
    def __init__(self):
        self.state = None
        self.evaluated = False

    def load_state_dict(self, state):
        self.state = state

    def eval(self):
        self.evaluated = True


class _Component:
    model_config = {"size": 2}

    def create_model(self, config):
        self.created_with = config
        return _Model()


def _fake_module(monkeypatch, name, **attrs):
    monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))


def test_the_manifest_name_is_the_one_a_training_run_writes(tmp_path):
    with pytest.raises(ModelBundleError, match=MANIFEST):
        read_manifest(tmp_path)


def test_each_plain_artifact_type_comes_back_as_written():
    assert deserialize_artifact(b'{"a": 1}', "json") == {"a": 1}
    assert deserialize_artifact(pickle.dumps([1]), "pickle") == [1]
    assert deserialize_artifact(b"\x00raw", "binary") == b"\x00raw"
    with pytest.raises(ModelBundleError, match="Unknown artifact_type"):
        deserialize_artifact(pickle.dumps([2]), "a type the loader does not know")


def test_numpy_refuses_pickled_content(monkeypatch):
    seen = {}

    def load(stream, allow_pickle):
        seen.update(data=stream.read(), allow_pickle=allow_pickle)
        return "array"

    _fake_module(monkeypatch, "numpy", load=load)
    assert deserialize_artifact(b"n", "numpy") == "array"
    assert seen == {"data": b"n", "allow_pickle": False}


def test_joblib_reads_the_bytes(monkeypatch):
    _fake_module(monkeypatch, "joblib", load=lambda stream: stream.read())
    assert deserialize_artifact(b"j", "joblib") == b"j"


@pytest.mark.parametrize(
    ("artifact_type", "weights_only"), [("pytorch_state_dict", True), ("pytorch_module", False)]
)
def test_only_a_state_dict_loads_weights_only(monkeypatch, artifact_type, weights_only):
    seen = {}

    def load(stream, weights_only):
        assert isinstance(stream, io.BytesIO)
        seen["weights_only"] = weights_only
        return "loaded"

    _fake_module(monkeypatch, "torch", load=load)
    assert deserialize_artifact(b"t", artifact_type) == "loaded"
    assert seen == {"weights_only": weights_only}


def test_a_state_dict_is_loaded_into_the_component_model_in_eval_mode(monkeypatch, tmp_path):
    _fake_module(monkeypatch, "torch", load=lambda stream, weights_only: {"w": stream.read()})
    bundle = _bundle(tmp_path, {"m": _entry("pytorch_state_dict")}, {"m.bin": b"s"})
    component = _Component()
    load_model_bundle(component, bundle)
    assert component.created_with == {"size": 2}
    assert component.model.state == {"w": b"s"}
    assert component.model.evaluated


def test_a_saved_module_is_set_in_eval_mode(monkeypatch, tmp_path):
    saved = _Model()
    _fake_module(monkeypatch, "torch", load=lambda stream, weights_only: saved)
    bundle = _bundle(tmp_path, {"m": _entry("pytorch_module")}, {"m.bin": b"s"})
    component = _Component()
    load_model_bundle(component, bundle)
    assert component.model is saved and saved.evaluated


def test_a_package_that_is_not_installed_is_named(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "joblib", None)
    bundle = _bundle(tmp_path, {"m": _entry("joblib")}, {"m.bin": b"j"})
    with pytest.raises(ModelBundleError, match=r"'m' \(joblib\) needs a package"):
        load_model_bundle(_Component(), bundle)


@pytest.mark.parametrize(
    ("metadata", "version"),
    [({"version": "3"}, "3"), ({}, "1.0"), (None, "1.0"), ("not a map", "1.0")],
)
def test_the_model_version_comes_from_the_metadata_or_defaults(tmp_path, metadata, version):
    data = pickle.dumps("model")
    bundle = _bundle(tmp_path, {"m": _entry()}, {"m.bin": data}, metadata=metadata)
    component = _Component()
    load_model_bundle(component, bundle)
    assert component.model == "model"
    assert component._model_version == version


@pytest.mark.parametrize("text", ["{not json", "[1]"])
def test_a_manifest_that_is_not_an_object_is_refused(tmp_path, text):
    (tmp_path / MANIFEST).write_text(text, encoding="utf-8")
    with pytest.raises(ModelBundleError, match=MANIFEST):
        read_manifest(tmp_path)


@pytest.mark.parametrize("artifacts", [{}, None, ["m"]])
def test_a_manifest_with_no_artifacts_is_refused(tmp_path, artifacts):
    with pytest.raises(ModelBundleError, match="has no artifacts"):
        load_model_bundle(_Component(), _bundle(tmp_path, artifacts))


@pytest.mark.parametrize("info", ["text", {"filename": "m.bin"}, {"artifact_type": "json"}])
def test_an_artifact_must_declare_its_file_and_type(tmp_path, info):
    with pytest.raises(ModelBundleError, match="must declare filename and artifact_type"):
        load_model_bundle(_Component(), _bundle(tmp_path, {"m": info}))


def test_an_artifact_file_that_is_missing_is_named(tmp_path):
    with pytest.raises(ModelBundleError, match="Cannot read artifact 'm'"):
        load_model_bundle(_Component(), _bundle(tmp_path, {"m": _entry()}))


@pytest.mark.parametrize("attribute", [None, "", 3])
def test_an_attribute_the_platform_could_not_set_is_refused(tmp_path, attribute):
    info = {"filename": "a.json", "artifact_type": "json", "attribute": attribute}
    bundle = _bundle(tmp_path, {"a": info, "m": _entry()}, {"a.json": b"1"})
    with pytest.raises(ModelBundleError, match="give it a non-empty name"):
        load_model_bundle(_Component(), bundle)


def test_the_bundle_is_the_directory_or_the_one_holding_the_named_file(tmp_path):
    held = tmp_path / "m.bin"
    held.write_bytes(b"x")
    assert bundle_dir(tmp_path) == tmp_path
    assert bundle_dir(held) == tmp_path
    assert bundle_dir(tmp_path / "gone.bin") == tmp_path
    assert bundle_dir(tmp_path / "gone") == tmp_path / "gone"
