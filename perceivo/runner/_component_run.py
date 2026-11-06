"""``run_component``: one component, run as a whole local run.

:func:`run_component` wraps :func:`run_component_body` in the run's history
record; ``perceivo.runner.executor`` re-exports it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace as _replace
from pathlib import Path as _Path
from typing import Any, Optional

from ..config import load
from ..local.context import LocalExtensionManager
from ..log._logger import flush_pending_writes as _flush_log_writes
from ..types.artifact import Artifact
from ..validator._component_tables import CLASS_ENTRY_TYPES
from ._component_execution import execute_component as _execute_component
from ._configuration import configure_ext_from_manifest as _configure_ext_from_manifest
from ._recording import run_config_path as _run_config_path
from ._review import ReviewOptions, ReviewParked, handle_review
from ._review_run import artifact_to_record as _artifact_to_record
from ._review_run import reviewed_run as _reviewed_run
from .loader import load_component_class, load_manifest
from .types import ExecutionResult


def _review_component(
    script_path: str, manifest_path: Optional[str], request_data: dict[str, Any]
) -> ExecutionResult:
    """One REVIEW as the whole run: the node is the manifest's ``name``, else the file stem."""
    from pathlib import Path

    manifest = load_manifest(manifest_path) if manifest_path else {}
    manifest = manifest if isinstance(manifest, dict) else {}
    node_id = str(manifest.get("name") or Path(script_path).stem)
    return handle_review(node_id, node_id, manifest, {}, request_data)


logger = logging.getLogger("perceivo.runner")


async def run_component_body(
    script_path: str,
    component_type: str,
    input_data: Optional[dict[str, Any]],
    input_artifact: Optional[Artifact],
    manifest_path: Optional[str],
    config_path: Optional[str],
) -> ExecutionResult:
    config = load(config_path)
    ext = LocalExtensionManager(config)
    result: Optional[ExecutionResult] = None

    if manifest_path:
        manifest = load_manifest(manifest_path)
        _configure_ext_from_manifest(ext, manifest)

    ext.activate()

    try:
        if component_type.upper().strip() == "REVIEW":
            # A REVIEW is its manifest; no script runs.
            result = _review_component(script_path, manifest_path, input_data or {})
            return result
        instance = load_component_class(
            script_path,
            accept_class=component_type.upper().strip() in CLASS_ENTRY_TYPES,
        )

        setup_hook = getattr(instance, "setup", None)
        if asyncio.iscoroutinefunction(setup_hook):
            await setup_hook()

        ctype = component_type.upper().strip()
        # A component given no artifact receives None, as a node does in a run.
        artifact = input_artifact
        request_data = input_data or {}

        result = await _execute_component(
            instance, ctype, artifact, request_data, input_model_path_allowed=True
        )
        # One component is the whole run here, so a terminal-failed END fails the run,
        # as it does in ``run_orchestration``.
        if result.terminal_failed:
            result = _replace(
                result,
                success=False,
                error=result.error or result.terminal_failure_reason,
            )
        return result
    except ReviewParked as parked:
        result = parked.result()
        return result
    except Exception as exc:
        logger.exception("Component execution failed: %s", exc)
        result = ExecutionResult(success=False, error=str(exc))
        return result
    finally:
        # Every log line the component wrote is out before the run returns.
        await _flush_log_writes()
        ext.deactivate()
        # Attached in ``finally`` so the failure paths carry the mock trace too.
        if result is not None:
            result.mock_calls = ext._mocks.trace.to_list()


async def run_component(
    script_path: str,
    *,
    component_type: str = "AGENT",
    input_data: Optional[dict[str, Any]] = None,
    input_artifact: Optional[Artifact] = None,
    manifest_path: Optional[str] = None,
    config_path: Optional[str] = None,
    review_options: Optional[ReviewOptions] = None,
) -> ExecutionResult:
    """Run a single component script.

    Loads the component, creates a local execution context, and calls
    the component's entry method (run/start/end).

    Args:
        script_path: Path to the component .py file.
        component_type: Component type (default: AGENT).
        input_data: Optional input data dict.
        input_artifact: Optional input artifact.
        manifest_path: Optional path to the component's YAML manifest.
        config_path: Path to perceivo.yaml (defaults to auto-detect).

    Returns:
        An :class:`ExecutionResult` with the component's output.

    Every call writes exactly one run record (``kind="component"``) under the
    ``<home>/runs/`` of the script's project.
    """
    script_dir = str(_Path(script_path).resolve().parent)
    config_file = _run_config_path(script_dir, config_path)
    with _reviewed_run(
        script_dir,
        name=_Path(script_path).stem,
        kind="component",
        target=script_path,
        input_data=input_data,
        config_path=config_path,
        config_file=config_file,
        review_options=review_options,
        component_type=component_type,
        manifest_path=str(_Path(manifest_path).resolve()) if manifest_path else None,
        input_artifact=_artifact_to_record(input_artifact),
    ) as finish:
        result = await run_component_body(
            script_path, component_type, input_data, input_artifact, manifest_path, config_file
        )
        finish(result)
    return result
