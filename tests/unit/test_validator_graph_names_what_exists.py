"""A graph is refused when a node names a missing script or two nodes share an id."""

from __future__ import annotations

from pathlib import Path

import yaml
from click.testing import CliRunner

from perceivo._cli import main
from perceivo.orchestration import create
from perceivo.validator import validate_orchestration


def _blocking(project: Path) -> set[str]:
    report = validate_orchestration(str(project))
    return {c.id for c in report.checks if c.severity == "error"}


def _edit_graph(project: Path, change) -> None:
    graph = project / "orchestration.yaml"
    doc = yaml.safe_load(graph.read_text(encoding="utf-8"))
    change(doc)
    graph.write_text(yaml.safe_dump(doc), encoding="utf-8")


def test_the_scaffold_itself_is_valid(tmp_path):
    assert _blocking(create("hello", str(tmp_path))) == set()


def test_a_node_naming_a_deleted_script_is_refused(tmp_path):
    project = create("hello", str(tmp_path))
    (project / "agent.py").unlink()
    assert "agent/VAL-SCRIPT-MISSING-001" in _blocking(project)


def test_a_missing_script_is_refused_without_script_checks_too(tmp_path):
    project = create("hello", str(tmp_path))
    (project / "agent.py").unlink()
    report = validate_orchestration(str(project), validate_scripts=False)
    assert not report.valid
    assert "agent/VAL-SCRIPT-MISSING-001" in {c.id for c in report.checks}


def _set_type(graph_dir: Path, component_type: str, **extra) -> None:
    def change(doc):
        node = next(n for n in doc["nodes"] if n.get("script") == "agent.py")
        node["component_type"] = component_type
        node.update(extra)

    _edit_graph(graph_dir, change)


def test_a_stale_script_on_an_orchestration_node_is_not_a_missing_script(tmp_path):
    """Export bundles the node's project and never reads its script."""
    project = create("hello", str(tmp_path))
    (project / "agent.py").unlink()
    _set_type(project, "ORCHESTRATION", project="kid")
    report = validate_orchestration(str(project), validate_scripts=False)
    assert not any("VAL-SCRIPT-MISSING" in c.id for c in report.checks)


def test_a_review_manifest_stands_in_for_its_missing_script(tmp_path):
    """Export bundles a REVIEW from its manifest alone."""
    project = create("hello", str(tmp_path))
    (project / "agent.py").unlink()
    manifest = project / "agent.yaml"
    doc = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    doc["extension_type"] = "REVIEW"
    manifest.write_text(yaml.safe_dump(doc), encoding="utf-8")
    _set_type(project, "REVIEW")
    report = validate_orchestration(str(project), validate_scripts=False)
    assert not any("VAL-SCRIPT-MISSING" in c.id for c in report.checks)


def test_a_review_manifest_on_an_agent_node_does_not_excuse_its_script(tmp_path):
    """Only a REVIEW node bundles from its manifest: this one's run would fail."""
    project = create("hello", str(tmp_path))
    (project / "agent.py").unlink()
    manifest = project / "agent.yaml"
    doc = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    doc["extension_type"] = "REVIEW"
    manifest.write_text(yaml.safe_dump(doc), encoding="utf-8")
    report = validate_orchestration(str(project), validate_scripts=False)
    assert not report.valid
    assert any("VAL-SCRIPT-MISSING" in c.id for c in report.checks)


def test_a_review_node_with_no_manifest_still_needs_its_script(tmp_path):
    """No manifest means nothing to bundle from: export raises, so validate refuses."""
    project = create("hello", str(tmp_path))
    (project / "agent.py").unlink()
    (project / "agent.yaml").unlink()
    _set_type(project, "REVIEW")
    report = validate_orchestration(str(project), validate_scripts=False)
    assert any("VAL-SCRIPT-MISSING" in c.id for c in report.checks)


def test_two_nodes_sharing_an_id_are_refused(tmp_path):
    project = create("hello", str(tmp_path))
    _edit_graph(project, lambda doc: doc["nodes"].append(dict(doc["nodes"][1])))
    assert "ORCH-NODE-ID-001" in _blocking(project)


def test_new_with_a_component_template_prints_no_run_line_that_fails(tmp_path):
    result = CliRunner().invoke(
        main,
        ["new", "orchestration", "rv", "--template", "human-review", "--dir", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert "perceivo run orchestration" not in result.output
    assert "component template" in result.output
