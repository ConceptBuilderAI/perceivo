"""Import-bundle and run bind secret aliases by name, like the seed walker.

The platform seed walker binds each alias to the org secret of that name and the
import route reports the rest as ``unresolved_secrets``. Locally the configured
secrets source plays the org: a name with a value is bound by name (never by
value), the rest are reported, ORCH-SECRET passes for a bound alias, and export
writes the portable null back.
"""

import hashlib
import json
from pathlib import Path

import yaml
from click.testing import CliRunner

from perceivo._bundle.orchestration import orchestration_to_bundle
from perceivo._cli import main as perceivo_cli
from tests.unit.test_bundle_project import _bundle

SECRET_VALUE = "secret-binding-inline-test-value"
# The script compares a digest so the value itself never appears in a project file.
START_SCRIPT = (
    "import hashlib\n"
    "import perceivo\n"
    "@perceivo.start\n"
    "async def start(i):\n"
    "    key = await perceivo.secrets.get('API_KEY')\n"
    "    digest = hashlib.sha256(key.encode()).hexdigest()\n"
    "    return perceivo.primitives.StartOutput(artifact=i.artifact, "
    "response_data={'key_len': len(key), 'is_test_value': digest == "
    + repr(hashlib.sha256(SECRET_VALUE.encode()).hexdigest())
    + "})\n"
)

_TERMINAL_PORTS = {
    "c_start": [("external_in", "IN", "external_in"), ("output", "OUT", "out")],
    "c_end": [("input", "IN", "in"), ("external_out", "OUT", "external_out")],
}


def _secret_bundle():
    bundle = _bundle()
    bundle["components"]["c_start"]["script"] = START_SCRIPT
    bundle["components"]["c_start"]["manifest_yaml"] += "required_secrets:\n  - name: API_KEY\n"
    for ref, ports in _TERMINAL_PORTS.items():
        bundle["components"][ref]["ports"] = [
            {"key": key, "direction": direction, "port_type": port_type}
            for key, direction, port_type in ports
        ]
    bundle["secrets_required"] = [
        {"alias": "API_KEY", "hint": "the API key", "node_ref": "start"},
        {"alias": "OPTIONAL_KEY", "hint": "optional", "node_ref": "start"},
    ]
    bundle["nodes"][0]["config"]["secret_bindings"] = {
        "declarations": [
            {"name": "API_KEY", "required": True},
            {"name": "OPTIONAL_KEY", "required": False},
        ],
        "bindings": {"API_KEY": None, "OPTIONAL_KEY": None},
    }
    return bundle


def _config(tmp_path, values):
    path = tmp_path / "perceivo.yaml"
    path.write_text(
        yaml.safe_dump({"secrets": {"source": "inline", "inline": values}}), encoding="utf-8"
    )
    return str(path)


def _import(tmp_path, config, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.delenv("OPTIONAL_KEY", raising=False)
    source = tmp_path / "bundle.json"
    source.write_text(json.dumps(_secret_bundle()), encoding="utf-8")
    result = CliRunner().invoke(
        perceivo_cli,
        ["import-bundle", str(source), "--output", str(tmp_path / "out"), "--config", config],
    )
    assert result.exit_code == 0, result.output
    project = Path(result.stdout.strip().splitlines()[-1])
    return project, result


def _start_bindings(project):
    data = yaml.safe_load((project / "orchestration.yaml").read_text(encoding="utf-8"))
    start = next(n for n in data["nodes"] if n["id"] == "start")
    return start["config"]["secret_bindings"]["bindings"]


def _secret_checks(project, config):
    result = CliRunner().invoke(
        perceivo_cli,
        ["validate", "orchestration", str(project), "--json"],
        env={"PERCEIVO_CONFIG": config},
    )
    start = result.output.index("{")
    report = json.JSONDecoder().raw_decode(result.output[start:])[0]
    return [c["id"] for c in report["checks"] if "SECRET" in c["id"]]


def test_bound_alias_is_bound_by_name_and_passes_orch_secret(tmp_path, monkeypatch):
    config = _config(tmp_path, {"API_KEY": SECRET_VALUE})
    project, result = _import(tmp_path, config, monkeypatch)

    assert _start_bindings(project) == {"API_KEY": "API_KEY", "OPTIONAL_KEY": None}
    assert "OPTIONAL_KEY" in result.stderr and "API_KEY (node" not in result.stderr
    for path in project.rglob("*"):
        if path.is_file():
            assert SECRET_VALUE not in path.read_text(encoding="utf-8"), path
    assert _secret_checks(project, config) == []


def test_alias_without_a_value_stays_null_and_is_reported(tmp_path, monkeypatch):
    config = _config(tmp_path, {})
    project, result = _import(tmp_path, config, monkeypatch)

    assert _start_bindings(project) == {"API_KEY": None, "OPTIONAL_KEY": None}
    assert "API_KEY (node start, required)" in result.stderr, result.stderr
    assert any(c.endswith("ORCH-SECRET-001") for c in _secret_checks(project, config))


def test_run_binds_at_run_time_and_reports_unresolved(tmp_path, monkeypatch):
    # Imported with no value: the project file keeps the null slot.
    project, _ = _import(tmp_path, _config(tmp_path, {}), monkeypatch)
    assert _start_bindings(project)["API_KEY"] is None

    unbound = CliRunner().invoke(
        perceivo_cli,
        ["run", "orchestration", str(project), "--json", "--config", _config(tmp_path, {})],
    )
    payload = json.JSONDecoder().raw_decode(unbound.stdout[unbound.stdout.index("{") :])[0]
    assert {u["alias"] for u in payload["unresolved_secrets"]} == {"API_KEY", "OPTIONAL_KEY"}

    # Run with a config that holds the value: bound by name at run time, real value served.
    bound = CliRunner().invoke(
        perceivo_cli,
        [
            "run",
            "orchestration",
            str(project),
            "--json",
            "--config",
            _config(tmp_path, {"API_KEY": SECRET_VALUE}),
        ],
    )
    payload = json.JSONDecoder().raw_decode(bound.stdout[bound.stdout.index("{") :])[0]
    assert [u["alias"] for u in payload["unresolved_secrets"]] == ["OPTIONAL_KEY"]
    start = next(t for t in payload["trace"] if t["node"] in ("start", "Start"))
    assert start["status"] == "ok", start
    assert payload["response_data"].get("is_test_value") is True, payload["response_data"]
    assert SECRET_VALUE not in bound.stdout


def test_export_writes_by_name_bindings_back_as_null(tmp_path, monkeypatch):
    project, _ = _import(tmp_path, _config(tmp_path, {"API_KEY": SECRET_VALUE}), monkeypatch)
    exported = orchestration_to_bundle(project)
    start = next(n for n in exported["nodes"] if n.get("local_id") == "start")
    assert start["config"]["secret_bindings"]["bindings"] == {"API_KEY": None, "OPTIONAL_KEY": None}
