"""A REVIEW is manifest-only end to end, on the documentation sample.

Import writes a REVIEW as its manifest alone, the imported sample validates
clean, a legacy REVIEW stub is not judged by the script checks, the caller of
the sample's REVIEW in continue mode reads the continue keys, and publish
refuses a REVIEW declaration error.

``tests/fixtures/review_dynamic_survey_bundle.json`` is the documentation library's
``dynamic-survey-review`` sample orchestration, the acceptance bundle for these defects.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import CliRunner

from perceivo._cli import main as perceivo_cli
from perceivo.orchestration.publish import PublishError, _refuse_review_errors
from perceivo.reviews._declaration import CONTINUE_RESPONSE_KEYS
from perceivo.validator import validate_orchestration
from perceivo.validator._component import validate_source

from .test_review_declaration_checks import _manifest

UTF8 = "utf-8"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "review_dynamic_survey_bundle.json"


@pytest.fixture
def sample(tmp_path: Path) -> Path:
    """The docs sample bundle imported with ``perceivo import-bundle``."""
    result = CliRunner().invoke(
        perceivo_cli, ["import-bundle", str(FIXTURE), "--output", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    (project,) = [p for p in tmp_path.iterdir() if (p / "orchestration.yaml").exists()]
    return project


def _review_node(project: Path) -> dict:
    data = yaml.safe_load((project / "orchestration.yaml").read_text(encoding=UTF8))
    (node,) = [n for n in data["nodes"] if n.get("component_type") == "REVIEW"]
    review: dict[str, Any] = node
    return review


def _set_review_node(project: Path, **fields) -> None:
    path = project / "orchestration.yaml"
    data = yaml.safe_load(path.read_text(encoding=UTF8))
    for node in data["nodes"]:
        if node.get("component_type") == "REVIEW":
            node.update(fields)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding=UTF8)


def _counts(project: Path) -> tuple[int, int, list[str]]:
    report = validate_orchestration(str(project))
    errors = [c for c in report.checks if c.severity == "error"]
    warnings = [c for c in report.checks if c.severity == "warning"]
    return len(errors), len(warnings), [c.id for c in errors + warnings]


def test_import_bundle_writes_a_review_as_its_manifest_only(sample):
    node = _review_node(sample)
    assert "script" not in node
    manifest = sample / node["manifest"]
    assert manifest.exists()
    assert not manifest.with_suffix(".py").exists()


def test_the_imported_sample_validates_with_no_errors_or_warnings(sample):
    """Defects 1 and 2: the empty REVIEW script imports, and a node with no
    ``script:`` entry no longer crashes the record checks."""
    assert _counts(sample)[:2] == (0, 0), _counts(sample)


def test_the_cli_validates_the_imported_sample_clean(sample):
    result = CliRunner().invoke(perceivo_cli, ["validate", "orchestration", str(sample)])
    assert result.exit_code == 0, result.output


def test_a_legacy_review_stub_is_not_judged_by_the_script_checks(sample):
    """Ruling 10: VAL-CONTRACT-* (here DYNAMIC-001 and RESP-001) never judge a REVIEW
    script; and a stub whose file is gone is not ORCH-BUNDLE-UNVERIFIED (defect 3)."""
    node = _review_node(sample)
    stub = (sample / node["manifest"]).with_suffix(".py")
    # The decorated stub returns a key no contract declares: VAL-CONTRACT-* would
    # report it on any other component type.
    stub.write_text(
        "import perceivo\n"
        "from perceivo.primitives import ReviewInput, ReviewOutput\n\n\n"
        "@perceivo.review\n"
        "async def review(input: ReviewInput) -> ReviewOutput:\n"
        "    return ReviewOutput(artifact=input.artifact, response_data={'x': 1})\n",
        encoding=UTF8,
    )
    _set_review_node(sample, script=stub.name)
    errors, warnings, ids = _counts(sample)
    assert (errors, warnings) == (0, 0), ids
    stub.unlink()
    errors, warnings, ids = _counts(sample)
    assert not any(i.startswith("ORCH-BUNDLE-UNVERIFIED") for i in ids), ids
    assert errors == 0, ids


def _set_caller_response(project: Path, schema: dict) -> None:
    path = project / "orchestration.yaml"
    data = yaml.safe_load(path.read_text(encoding=UTF8))
    for port in data["ports"]:
        if port.get("port_type") == "review":
            port["response_data_schema"] = schema
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding=UTF8)


def test_the_caller_of_the_sample_review_in_continue_mode_reads_the_continue_keys(sample):
    """Switched to continue, the sample's REVIEW answers its agent with exactly the
    continue keys: a caller that requires an answer fails its contract, and a
    caller that requires the continue keys passes."""
    _set_review_node(sample, config={"review_mode": "continue"})
    _set_caller_response(sample, {"approved": {"type": "boolean", "required": True}})
    errors, _, ids = _counts(sample)
    assert errors >= 1, ids
    _set_caller_response(
        sample, {key: {"type": "string", "required": True} for key in CONTINUE_RESPONSE_KEYS}
    )
    assert _counts(sample)[0] == 0, _counts(sample)


def test_publish_refuses_a_review_declaration_error(sample):
    _refuse_review_errors(sample)  # the clean sample is not refused
    manifest = sample / _review_node(sample)["manifest"]
    data = yaml.safe_load(manifest.read_text(encoding=UTF8))
    data["review_mode"] = "later"
    manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding=UTF8)
    with pytest.raises(PublishError) as raised:
        _refuse_review_errors(sample)
    assert any("VAL-REVIEW-MODE" in c["id"] for c in raised.value.checks)


def test_component_import_and_export_of_a_manifest_only_review(tmp_path):
    from perceivo._bundle.component import bundle_to_component, component_to_bundle

    manifest = tmp_path / "check.yaml"
    manifest.write_text(yaml.safe_dump(_manifest()), encoding=UTF8)
    bundle = component_to_bundle(str(manifest))
    assert bundle["component"]["script"] == ""
    out = tmp_path / "out"
    bundle_to_component(bundle, str(out))
    assert list(out.glob("*.yaml")) and not list(out.glob("*.py"))


def test_validate_source_of_a_review_stub_skips_the_script_contract_checks():
    stub = (
        "from perceivo.primitives import Review\n\n\n"
        "class Check(Review):\n"
        "    async def run(self, inp):\n"
        "        return {'unrelated': 1}\n"
    )
    report = validate_source(
        script=stub, component_type="REVIEW", manifest_yaml=yaml.safe_dump(_manifest())
    )
    ids = [c.id for c in report.checks if c.severity in ("error", "warning")]
    assert not any(i.startswith(("VAL-CONTRACT", "VAL-RETURN", "VAL-PORT")) for i in ids), ids
