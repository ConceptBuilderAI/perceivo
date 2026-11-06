"""``perceivo validate`` gives the platform's verdict.

The platform judges a component under the ``full`` profile, which sets
``warning_as_error``: a declaration-truth warning (``VAL-PORT-``, ``VAL-REVIEW-``
and the rest of ``is_declaration_truth``) makes a component invalid there, and
any other warning does not. The SDK verdict must equal the vendored
``validate_component(full)`` verdict, so the SDK blocks on exactly those
platform warnings, while an SDK-only or orchestration-level warning never blocks.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from perceivo.validator._bundle_components import raw_manifest, validate_bundle_component
from perceivo.validator._component import PLATFORM_PROFILE, platform_checks
from perceivo.validator._platform.services.component_validation import validator as platform
from perceivo.validator._platform.services.component_validation.models import (
    ComponentValidationReport,
    ValidateComponentRequest,
    ValidationSummary,
)
from perceivo.validator._platform.services.component_validation.models import (
    ValidationCheck as PlatformCheck,
)
from perceivo.validator._report import ValidationCheck, ValidationReport, verdict

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "platform_parity"
    / "fixtures"
    / "components"
    / "http-request.cbcomponent.json"
)


def _with_redis_literal() -> dict:
    # A Redis connection string draws SEC-REDIS-001, a warning. An external URL
    # literal no longer serves: SEC-URL is info when there is no org context.
    component: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))["component"]
    component["script"] = component["script"] + '\n\nREDIS_HINT = "redis://localhost:6379/0"\n'
    return component


def _platform_report(component: dict):
    return platform.validate_component(
        ValidateComponentRequest(
            componentType=component["category"],
            script=component["script"],
            manifest_yaml=raw_manifest(component.get("manifest_yaml")),
            ports=list(component.get("ports") or []),
            validation_profile=PLATFORM_PROFILE,
        )
    )


def test_a_security_warning_only_component_is_valid_as_on_the_platform():
    component = _with_redis_literal()
    report = validate_bundle_component(component)
    expected = _platform_report(component)

    severities = {c.severity for c in report.checks}
    assert "warning" in severities and "error" not in severities
    assert expected.valid is True
    assert report.valid is True
    assert report.to_dict()["valid"] is True


def _platform_warning(check_id: str) -> PlatformCheck:
    return PlatformCheck(
        id=check_id, category="interface", severity="warning", title="t", message="m"
    )


def test_a_declaration_truth_warning_blocks_as_on_the_platform():
    report = ComponentValidationReport(
        valid=False,
        summary=ValidationSummary(warnings=2),
        checks=[_platform_warning("VAL-PORT-UNUSED-001"), _platform_warning("SEC-REDIS-001")],
    )
    blocking = {check.id: check.blocking for check in platform_checks(report)}
    assert blocking == {"VAL-PORT-UNUSED-001": True, "SEC-REDIS-001": False}


def test_the_clean_component_stays_valid():
    component = json.loads(FIXTURE.read_text(encoding="utf-8"))["component"]
    assert validate_bundle_component(component).valid is True
    assert _platform_report(component).valid is True


def test_a_warning_without_a_blocking_flag_does_not_block():
    # Orchestration-level and SDK-only warnings carry no blocking flag.
    soft = ValidationCheck(
        id="ORCH-CONTRACT-UNVERIFIED-001",
        severity="warning",
        category="structure",
        title="t",
        message="m",
    )
    assert verdict([soft]) is True
    hard = ValidationCheck(
        id="SEC-URL-001",
        severity="warning",
        category="security",
        title="t",
        message="m",
        blocking=True,
    )
    assert verdict([soft, hard]) is False
    assert ValidationReport(valid=verdict([soft]), checks=[soft]).valid is True
