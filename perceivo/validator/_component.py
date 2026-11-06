"""Component validation: the platform's own checks, plus what only the SDK can see.

Every script and contract check comes from the platform's component validator,
vendored unchanged into :mod:`perceivo.validator._platform` by
``scripts/sync_platform_validator.py``. For the same script, manifest and ports
the SDK therefore reports the check ids and severities the platform reports when
it saves or imports the component; no check is re-implemented here.

The SDK adds only findings about the files on disk that the platform never sees:
a script or manifest file that cannot be read, a component whose type nothing
names, the manifest's own shape (``MAN-*``), and a recorded port sidecar export
would refuse (``VAL-RECORD``), and a platform validator that raises instead of
judging (``VAL-PLATFORM``). Their id prefixes are :data:`SDK_ONLY_PREFIXES`.

It also keeps what the published 1.0.0 validator refused and the platform's rules
do not (:mod:`perceivo.validator._published_refusals`), so a component 1.0.0 refused
does not start to pass. ``SEC-PROCESS`` is theirs alone; their ``SEC-IMPORT`` and
``SEC-CALL`` findings share the platform's ids and follow the platform's findings.
``VAL-IMPORT`` reports a ``perceivo`` name the installed SDK cannot resolve, which
the platform's rules cannot judge.

Runs offline, without database access.
"""

from __future__ import annotations

import ast
from typing import Any, Final, Literal, Optional

from ._manifest import parse_manifest
from ._platform.services.component_validation import validator as _platform
from ._platform.services.component_validation.models import (
    ComponentValidationReport,
    ValidateComponentRequest,
)
from ._platform.services.component_validation.policy import SEVERITY_BY_PROFILE
from ._platform.services.component_validation.reporting import blocks_as_warning
from ._port_rules import _manifest_ports
from ._published_refusals import (
    published_entry_refusal,
    published_port_refusals,
    published_refusals,
)
from ._report import ValidationCheck, ValidationReport, verdict
from ._sdk_names import unresolved_sdk_names
from ._unreadable_files import unreadable_manifest_check, unreadable_script_check

#: Id prefixes of the findings only the SDK reports. Every other finding is the
#: platform's, with the platform's id and severity.
SDK_ONLY_PREFIXES: tuple[str, ...] = (
    "MAN-",
    "VAL-TYPE-",
    "VAL-RECORD-",
    "VAL-SCRIPT-",
    "VAL-PLATFORM-",
    "SEC-PROCESS-",
    "VAL-IMPORT-",
)

#: The profile the platform applies when a component is saved or imported.
PLATFORM_PROFILE: Final[Literal["quick", "full"]] = "full"

#: Each SDK-only finding occurs at most once per report, so its sequence number
#: is always the first: ``VAL-TYPE-001``, ``VAL-RECORD-001``.
_FIRST = "001"


def validate_source(
    *,
    script: str,
    component_type: Optional[str],
    manifest_yaml: Optional[str] = None,
    ports: Optional[list[dict[str, Any]]] = None,
    fsm_states: Optional[list[str]] = None,
    ports_recorded: bool = False,
    script_unreadable: Optional[str] = None,
    manifest_unreadable: Optional[str] = None,
) -> ValidationReport:
    """Validate a component held in memory, as the platform validates it.

    Args:
        script: Python source code of the component.
        component_type: Component type (AGENT, TOOL, FSM, ...).
        manifest_yaml: The YAML manifest, or None when there is none.
        ports: Port rows. When None, the ports the manifest declares are used,
            which is what the bundle carries on publish.
        fsm_states: Accepted for compatibility and ignored: the platform judges an
            FSM by its ports and manifest, not by a separate state list.
        ports_recorded: *ports* are the rows an imported component's record
            holds. They are the rows the component is created with, so an empty
            list stands rather than falling back to the manifest, and a row
            that is not a port is refused (``VAL-RECORD``).
        script_unreadable: Why the script file could not be read, when it could
            not. No other check runs then.
        manifest_unreadable: Why the manifest file could not be read, when it
            could not; *manifest_yaml* is then None.

    Returns:
        A :class:`ValidationReport`: the SDK-only findings, then the platform's.
    """
    del fsm_states
    if script_unreadable:
        return ValidationReport(valid=False, checks=[unreadable_script_check(script_unreadable)])

    checks: list[ValidationCheck] = []
    ctype = (component_type or "").upper().strip()

    if manifest_unreadable:
        checks.append(unreadable_manifest_check(manifest_unreadable))

    parsed_manifest: Optional[dict[str, Any]] = None
    if manifest_yaml is not None:
        parsed_manifest, manifest_checks = parse_manifest(manifest_yaml, component_type)
        checks.extend(manifest_checks)

    record_error = _recorded_rows_error(ports) if ports_recorded else None
    if record_error:
        checks.append(
            ValidationCheck(
                id=f"VAL-RECORD-{_FIRST}",
                severity="error",
                category="manifest",
                title="Component record cannot be exported",
                message=f"The component record cannot be exported: {record_error}",
                suggestion=(
                    "Re-import the component, or edit its manifest so the manifest owns the ports."
                ),
            )
        )

    if not ctype:
        # No type means no type-specific rule can run, so it cannot be reported clean.
        checks.append(
            ValidationCheck(
                id=f"VAL-TYPE-{_FIRST}",
                severity="error",
                category="interface",
                title="Component type not determined",
                message=(
                    "No component type was given, and neither the manifest ('extension_type' "
                    "or 'category') nor the script (a component decorator or base class) names "
                    "exactly one, so no type-specific rule could run."
                ),
                suggestion=(
                    "Add 'extension_type: <TYPE>' or 'category: <TYPE>' to the manifest, "
                    "or pass component_type explicitly."
                ),
            )
        )
        return _report(checks)

    rows = _port_rows(ports, parsed_manifest, recorded=ports_recorded, refused=bool(record_error))
    try:
        platform_report = run_platform(
            component_type=ctype, script=script, manifest_yaml=manifest_yaml, ports=rows
        )
    except Exception as exc:  # a crash is a refusal, never a pass
        # The platform validator raises on some malformed manifests (for example
        # ``input_ports: 5``). The platform cannot accept such a component, so
        # the SDK refuses it rather than crashing or reporting it clean.
        checks.append(_platform_crash_check(exc))
        return _report(checks)
    checks.extend(platform_checks(platform_report))
    checks.extend(published_refusals(script or "", checks))
    checks.extend(published_entry_refusal(script or "", ctype, checks))
    if not record_error:
        checks.extend(
            published_port_refusals(ctype, rows, has_manifest=parsed_manifest is not None)
        )
    checks.extend(_unresolved_name_checks(script or ""))
    return _report(checks)


def _platform_crash_check(exc: Exception) -> ValidationCheck:
    return ValidationCheck(
        id="VAL-PLATFORM-001",
        severity="error",
        category="manifest",
        title="The platform validator could not judge this component",
        message=(
            "The platform validator raised while judging this component "
            f"({type(exc).__name__}: {exc}); the platform cannot accept it."
        ),
        suggestion="Fix the manifest findings above; each manifest section must be a list.",
    )


def run_platform(
    *,
    component_type: str,
    script: str,
    manifest_yaml: Optional[str],
    ports: Optional[list[dict[str, Any]]],
) -> ComponentValidationReport:
    """The platform's report for one component, with the profile it saves under."""
    return _platform.validate_component(
        ValidateComponentRequest(
            componentType=component_type,
            script=script or "",
            manifest_yaml=manifest_yaml,
            ports=ports,
            validation_profile=PLATFORM_PROFILE,
        )
    )


def platform_checks(report: ComponentValidationReport) -> list[ValidationCheck]:
    """The platform's findings as SDK :class:`ValidationCheck` objects, ids unchanged."""
    warns_block = _warns_block(report)
    return [
        ValidationCheck(
            id=check.id,
            severity=check.severity,
            category=check.category,
            title=check.title,
            message=check.message,
            line=check.location.line if check.location else None,
            column=check.location.column if check.location else None,
            suggestion=check.suggestion,
            # The verdict is the platform's: under ``full`` a declaration-truth
            # warning refuses too; any other warning does not.
            blocking=check.severity == "error" or (warns_block and blocks_as_warning(check)),
        )
        for check in report.checks
    ]


def _warns_block(report: ComponentValidationReport) -> bool:
    """Whether the profile the platform judged *report* under refuses on a warning.

    The platform's own verdict (``build_report``) is ``errors == 0 and not
    (warning_as_error and blocking_warnings > 0)``, where a blocking warning is a
    declaration-truth one (``blocks_as_warning``); ``full`` sets ``warning_as_error``.
    """
    del report
    return bool(SEVERITY_BY_PROFILE.get(PLATFORM_PROFILE, {}).get("warning_as_error", False))


def _unresolved_name_checks(script: str) -> list[ValidationCheck]:
    """The ``perceivo`` names *script* evaluates at load that do not resolve."""
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []  # the platform's syntax finding refuses it
    return [
        ValidationCheck(
            id=f"VAL-IMPORT-{index:03d}",
            severity="error",
            category="interface",
            title="SDK name does not resolve",
            message=f"The component would fail when loaded: {error}",
            line=line,
            suggestion="Use a name the installed perceivo SDK exports.",
        )
        for index, (line, error) in enumerate(unresolved_sdk_names(tree), start=1)
    ]


def _report(checks: list[ValidationCheck]) -> ValidationReport:
    return ValidationReport(valid=verdict(checks), checks=checks)


def _port_rows(
    ports: Optional[list[dict[str, Any]]],
    parsed_manifest: Optional[dict[str, Any]],
    *,
    recorded: bool,
    refused: bool,
) -> Optional[list[dict[str, Any]]]:
    """The port rows the platform is given.

    Recorded rows stand as recorded (an empty list included). A record export
    refuses gives no rows: the component cannot be created from it, so there
    are no rows to judge, and VAL-RECORD-001 already says why. Otherwise
    explicit rows, else the manifest's sections, else none.
    """
    if recorded:
        return None if refused else list(ports or [])
    if ports and not recorded:
        return ports
    if parsed_manifest is not None:
        return _manifest_ports(parsed_manifest)
    return None


class RecordRefusal(str):
    """Why export refuses a component record; stands in for its port rows."""


def _recorded_rows_error(rows: Any) -> Optional[str]:
    """Why the recorded rows would fail the exporter, or None."""
    from pydantic import ValidationError

    from .._bundle.schema import PortExportData

    if isinstance(rows, RecordRefusal):
        return str(rows)
    if not isinstance(rows, list):
        return f"its ports are {type(rows).__name__}, not a list of port rows"
    for index, row in enumerate(rows):
        try:
            PortExportData.model_validate(row)
        except ValidationError as exc:
            return f"port row {index}: {exc.errors()[0]['msg']}"
    return None


def is_sdk_only(check_id: str) -> bool:
    """Whether *check_id* is a finding only the SDK reports."""
    return check_id.startswith(SDK_ONLY_PREFIXES)
