"""The local runner matches the platform where seed assets depend on it: the components.

An inference component's model bundle, a log line written in run order and before the
run returns, and a feature component's ingest folder.
"""

from __future__ import annotations

import json
import pickle
import textwrap
from pathlib import Path

import pytest

from perceivo.runner import run_component
from perceivo.types.errors import ConfigurationError, PerceivoError

# --- inference: the model bundle -------------------------------------------------

INFERENCE = """
from perceivo.intelligence import InferenceComponent

class Infer(InferenceComponent):
    async def predict(self, input):
        label = self.model["labels"][input.features["x"]]
        return {"label": label, "names": self.feature_names, "v": self._model_version}

ENTRY_CLASS = "Infer"
"""


def _script(tmp_path: Path) -> str:
    path = tmp_path / "infer.py"
    path.write_text(textwrap.dedent(INFERENCE), encoding="utf-8")
    return str(path)


def _bundle(tmp_path: Path, *, entry: bool = True) -> Path:
    bundle = tmp_path / "model"
    bundle.mkdir()
    (bundle / "model.pkl").write_bytes(pickle.dumps({"labels": {"1": "one", "2": "two"}}))
    (bundle / "features.json").write_text(json.dumps(["x"]), encoding="utf-8")
    manifest = {
        "artifacts": {
            "classifier": {
                "filename": "model.pkl",
                "artifact_type": "pickle",
                "entry_point": entry,
            },
            "names": {
                "filename": "features.json",
                "artifact_type": "json",
                "attribute": "feature_names",
            },
        },
        "metadata": {"version": "7"},
    }
    (bundle / "_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle


async def test_inference_loads_the_bundle_before_predict(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    result = await run_component(
        _script(tmp_path),
        component_type="INFERENCE",
        input_data={"model_path": str(bundle), "features": {"x": "2"}},
    )
    assert result.success, result.error
    assert result.response_data["result"] == {"label": "two", "names": ["x"], "v": "7"}


async def test_inference_accepts_a_file_inside_the_bundle(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    result = await run_component(
        _script(tmp_path),
        component_type="INFERENCE",
        input_data={"model_path": str(bundle / "model.pkl"), "features": {"x": "1"}},
    )
    assert result.success, result.error
    assert result.response_data["result"]["label"] == "one"


async def test_inference_without_a_bundle_says_how_to_supply_one(tmp_path: Path) -> None:
    result = await run_component(
        _script(tmp_path), component_type="INFERENCE", input_data={"features": {"x": "1"}}
    )
    assert not result.success
    assert "model_path" in str(result.error)
    assert "_manifest.json" in str(result.error)
    assert "has no attribute" not in str(result.error)


async def test_inference_bundle_without_an_entry_point_is_refused(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path, entry=False)
    result = await run_component(
        _script(tmp_path),
        component_type="INFERENCE",
        input_data={"model_path": str(bundle), "features": {"x": "1"}},
    )
    assert not result.success
    assert "entry_point" in str(result.error)


async def test_inference_bundle_without_a_manifest_says_so(tmp_path: Path) -> None:
    bundle = tmp_path / "empty"
    bundle.mkdir()
    result = await run_component(
        _script(tmp_path),
        component_type="INFERENCE",
        input_data={"model_path": str(bundle), "features": {"x": "1"}},
    )
    assert not result.success
    assert "No artifact manifest found" in str(result.error)


def test_bundle_errors_are_rooted() -> None:
    from perceivo.runner._model_bundle import ModelBundleError

    assert issubclass(ModelBundleError, PerceivoError)
    assert issubclass(ModelBundleError, ConfigurationError)


# --- log lines: written in order, all present when the run returns -----------------

_LOG_START = """
import perceivo

class StartC:
    async def start(self, inp):
        from perceivo.primitives import StartOutput
        perceivo.log.info("supervisor: starting the line")
        return StartOutput(artifact=None, response_data={})
ENTRY_CLASS = "StartC"
"""

_LOG_AGENT = """
import perceivo

class AgentC:
    async def run(self, inp):
        from perceivo.primitives import AgentOutput
        perceivo.log.info("cut: working")
        return AgentOutput(artifact=None, response_data={}, conversation_log=[])
ENTRY_CLASS = "AgentC"
"""

_LOG_END = """
import perceivo

class EndC:
    async def end(self, inp):
        from perceivo.primitives import EndOutput
        perceivo.log.info("supervisor: line finished")
        return EndOutput(artifact=None, response_data={"done": True})
ENTRY_CLASS = "EndC"
"""


def _logging_orchestration(workspace: Path) -> Path:
    from perceivo.orchestration._builder import Orchestration

    orch = Orchestration("logorder")
    s = orch.add_node("s", "START", script="s.py", manifest="s.yaml", node_id="s")
    a = orch.add_node("cut", "AGENT", script="a.py", manifest="a.yaml", node_id="a")
    e = orch.add_node("e", "END", script="e.py", manifest="e.yaml", node_id="e")
    orch.add_edge(s, a)
    orch.add_edge(a, e)
    orch.save(str(workspace))
    for name, body in (("s", _LOG_START), ("a", _LOG_AGENT), ("e", _LOG_END)):
        (workspace / f"{name}.py").write_text(body, encoding="utf-8")
        (workspace / f"{name}.yaml").write_text(
            "ports: []\ninput_parameters: []\nrequired_secrets: []\n", encoding="utf-8"
        )
    return workspace


def _messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


async def test_node_log_lines_print_in_run_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from perceivo.runner.executor import run_orchestration

    monkeypatch.chdir(tmp_path)
    _logging_orchestration(tmp_path)
    caplog.set_level("INFO", logger="perceivo")
    result = await run_orchestration(str(tmp_path))
    lines = _messages(caplog)
    assert result.success, result.error
    wanted = ["supervisor: starting the line", "Executing: cut (AGENT)", "cut: working"]
    wanted.append("supervisor: line finished")
    assert all(line in lines for line in wanted), lines
    assert [lines.index(line) for line in wanted] == sorted(lines.index(line) for line in wanted)


async def test_a_component_log_line_is_written_before_the_run_returns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    script = tmp_path / "e.py"
    script.write_text(_LOG_END, encoding="utf-8")
    caplog.set_level("INFO", logger="perceivo")
    result = await run_component(str(script), component_type="END")
    assert result.success, result.error
    assert "supervisor: line finished" in _messages(caplog)


# --- inference: every missing artifact is named ------------------------------------

_MF_INFERENCE = """
from perceivo.intelligence import InferenceComponent

class MF(InferenceComponent):
    async def predict(self, input):
        index = self.user_id_map.get(input.features["user"], 0)
        return {"index": index, "model": self.model["labels"]["1"]}

ENTRY_CLASS = "MF"
"""


def _mf_script(tmp_path: Path) -> str:
    path = tmp_path / "mf.py"
    path.write_text(textwrap.dedent(_MF_INFERENCE), encoding="utf-8")
    return str(path)


async def test_inference_names_a_missing_declared_artifact(tmp_path: Path) -> None:
    result = await run_component(
        _mf_script(tmp_path), component_type="INFERENCE", input_data={"features": {"user": "u"}}
    )
    assert not result.success
    assert "self.user_id_map" in str(result.error)
    assert "model_path" in str(result.error)


async def test_inference_names_an_artifact_the_bundle_lacks(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    result = await run_component(
        _mf_script(tmp_path),
        component_type="INFERENCE",
        input_data={"model_path": str(bundle), "features": {"user": "u"}},
    )
    assert not result.success
    assert "self.user_id_map" in str(result.error)
    assert str(bundle) in str(result.error)


async def test_inference_loads_a_bundle_artifact_by_its_attribute(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    (bundle / "users.json").write_text(json.dumps({"u": 4}), encoding="utf-8")
    manifest = json.loads((bundle / "_manifest.json").read_text(encoding="utf-8"))
    manifest["artifacts"]["user_id_map"] = {"filename": "users.json", "artifact_type": "json"}
    (bundle / "_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    result = await run_component(
        _mf_script(tmp_path),
        component_type="INFERENCE",
        input_data={"model_path": str(bundle), "features": {"user": "u"}},
    )
    assert result.success, result.error
    assert result.response_data["result"] == {"index": 4, "model": "one"}


# --- feature: the ingest folder's files arrive as bytes ------------------------------

_FEATURE = """
import perceivo
from perceivo.intelligence import FeatureComponent
from perceivo.types import BatchResult, IngestPlan

SEEN = {}

class Feed(FeatureComponent):
    def get_schema(self):
        return {}

    async def get_samples(self, *args, **kwargs):
        return []

    async def prepare_data(self, input):
        contents = input.source_config.get("file_contents") or {}
        SEEN.update({name: type(data).__name__ for name, data in contents.items()})
        rows = sum(data.count(10) for data in contents.values())
        return IngestPlan(total_items=rows, batch_size=rows or 1)

    async def process_batch(self, index):
        return BatchResult(records={}, records_processed=len(SEEN))

ENTRY_CLASS = "Feed"
"""


def _feature(tmp_path: Path) -> tuple[str, str]:
    script = tmp_path / "feed.py"
    script.write_text(_FEATURE, encoding="utf-8")
    org = tmp_path / "org"
    config = tmp_path / "perceivo.yaml"
    config.write_text(f"files:\n  org_dir: {org.as_posix()}\n", encoding="utf-8")
    return str(script), str(config)


async def test_feature_ingest_folder_files_are_preloaded_as_bytes(tmp_path: Path) -> None:
    script, config = _feature(tmp_path)
    folder = tmp_path / "org" / "recsys"
    folder.mkdir(parents=True)
    (folder / "users.csv").write_bytes(b"user_id\nu1\nu2\n")
    (folder / "items.csv").write_bytes(b"item_id\ni1\n")
    (folder / "nested").mkdir()
    result = await run_component(
        script,
        component_type="FEATURE",
        input_data={"ingest": {"source_path": "recsys"}},
        config_path=config,
    )
    assert result.success, result.error
    assert result.response_data["records_processed"] == 2
    assert result.response_data["batches"] == 1


async def test_feature_inline_file_contents_are_handed_over_as_bytes(tmp_path: Path) -> None:
    script, config = _feature(tmp_path)
    contents = {"a.csv": "x\n1\n", "b.csv": "y\n"}
    result = await run_component(
        script,
        component_type="FEATURE",
        input_data={"ingest": {"source_config": {"file_contents": contents}}},
        config_path=config,
    )
    assert result.success, result.error
    assert result.response_data["records_processed"] == 2
