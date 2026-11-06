"""A component's manifest-declared additional_packages count.

The lexograph seed's anthropic tool declares ``additional_packages: [anthropic]``
inside its ``manifest_yaml`` and leaves the component record's field empty. Before
this change ``collect_additional_packages`` read only the record, so ``run``
never reported the package as missing and the node failed with ImportError.
"""

import json

import pytest
import yaml

from perceivo.orchestration import load_bundle
from perceivo.orchestration._builder._bundle_integrity import collect_additional_packages
from perceivo.runner import run_orchestration
from tests.unit.test_bundle_project import _bundle

_ABSENT = "perceivo-manifest-only-test-pkg"


def _manifest_bundle():
    bundle = _bundle()
    comp = bundle["components"]["c_start"]
    comp["manifest_yaml"] += f"additional_packages:\n  - {_ABSENT}\n"
    assert not comp.get("additional_packages")
    return bundle


def test_manifest_declared_packages_are_collected():
    assert collect_additional_packages(_manifest_bundle()) == [_ABSENT]


def test_dict_manifest_and_malformed_manifest():
    bundle = _bundle()
    bundle["components"]["c_start"]["manifest_yaml"] = {"additional_packages": ["a-pkg"]}
    bundle["components"]["c_end"]["manifest_yaml"] = "::: not: [yaml"
    assert collect_additional_packages(bundle) == ["a-pkg"]


def test_bundle_without_manifest_packages_collects_nothing():
    """Positive control: the fixture alone declares nothing."""
    assert collect_additional_packages(_bundle()) == []


@pytest.mark.asyncio
async def test_run_reports_manifest_declared_package_as_missing(tmp_path):
    source = tmp_path / "bundle.json"
    source.write_text(json.dumps(_manifest_bundle()), encoding="utf-8")
    project = load_bundle(str(source), str(tmp_path / "out"))

    data = yaml.safe_load((project / "orchestration.yaml").read_text(encoding="utf-8"))
    assert data["additional_packages"] == [_ABSENT]

    result = await run_orchestration(str(project), input_data={"prompt": "hi"})
    assert result.missing_packages == [_ABSENT], result.missing_packages
