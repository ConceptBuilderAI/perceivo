"""A REVIEW node's effective declaration.

A REVIEW node's survey is its node ``config.survey_spec`` override, else its
component manifest's top-level ``survey_spec`` (else, legacy, the manifest's
``config.survey_spec``). ``survey_mode: dynamic`` supplies the survey at run
time, so a node of that mode is not required to have one.

``REVIEW_MODE_INVALID``: node-config overrides of ``review_mode``,
``pause_timeout_minutes`` and the reviewer assignment obey the same bounds as
the manifest (VAL-REVIEW-MODE / VAL-REVIEW-ASSIGNMENT), judged against the mode
and assignment type the component's manifest gives them.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

import yaml

from ...reviews._declaration import (
    REVIEW_MODES,
    assignment_problems,
    engine_config_to_assignment,
    mode_problems,
)
from .._report import ValidationCheck

ManifestOf = Callable[[Any], Optional[Mapping[str, Any]]]

#: The graph code the platform reports for an invalid REVIEW override.
REVIEW_MODE_INVALID = "REVIEW_MODE_INVALID"


def manifest_lookup(component_by_node: Optional[Mapping[str, Mapping[str, Any]]]) -> ManifestOf:
    """``node_id -> parsed manifest`` over a loaded project's components."""
    cache: dict[str, Optional[Mapping[str, Any]]] = {}

    def manifest_of(node_id: Any) -> Optional[Mapping[str, Any]]:
        key = str(node_id or "")
        if key not in cache:
            comp = (component_by_node or {}).get(key) or {}
            text = comp.get("manifest_yaml")
            parsed: Any = None
            if text:
                try:
                    parsed = yaml.safe_load(text)
                except yaml.YAMLError:
                    parsed = None
            cache[key] = parsed if isinstance(parsed, Mapping) else None
        return cache[key]

    return manifest_of


def effective_review_mode(node: Mapping[str, Any], manifest: Optional[Mapping[str, Any]]) -> Any:
    """A REVIEW node's review_mode: node config, else manifest; ``None`` when neither sets one."""
    config = node.get("config") if isinstance(node, Mapping) else None
    if isinstance(config, Mapping) and config.get("review_mode"):
        return config.get("review_mode")
    if isinstance(manifest, Mapping) and manifest.get("review_mode"):
        return manifest.get("review_mode")
    return None


#: The response a continue-mode REVIEW gives its caller.
CONTINUE_RESPONSE_SCHEMA: dict[str, dict[str, Any]] = {
    "review_request_id": {"type": "string", "required": True},
    "review_status": {"type": "string", "required": True},
    "review_mode": {"type": "string", "required": True},
}


def continue_mode_port_map(
    nodes: list[dict[str, Any]],
    port_map: Mapping[str, dict[str, Any]],
    node_type: Callable[[str], str],
    manifest_of: Optional[ManifestOf],
) -> Mapping[str, dict[str, Any]]:
    """*port_map* with each continue-mode REVIEW port answering the continue shape.

    Ruling 10: whatever survey contract a REVIEW declares, in continue mode its
    caller receives exactly ``{review_request_id, review_status, review_mode}``, so
    the caller's INVOKE contract check reads that shape. The original rows are not
    changed; the copy is used only for edge checks.
    """
    continue_nodes = set()
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        node_id = str(node.get("id") or "")
        if not node_id or node_type(node_id) != "REVIEW":
            continue
        manifest = manifest_of(node_id) if manifest_of else None
        if effective_review_mode(node, manifest) == "continue":
            continue_nodes.add(node_id)
    if not continue_nodes:
        return port_map
    shaped = dict(port_map)
    for port_id, port in port_map.items():
        if str(port.get("node_id") or "") in continue_nodes:
            row = {**port, "response_data_schema": dict(CONTINUE_RESPONSE_SCHEMA)}
            contract = port.get("effective_contract")
            if isinstance(contract, dict) and contract.get("response_data_schema") is not None:
                row["effective_contract"] = {
                    **contract,
                    "response_data_schema": dict(CONTINUE_RESPONSE_SCHEMA),
                }
            shaped[port_id] = row
    return shaped


def effective_survey(
    node: Mapping[str, Any], manifest: Optional[Mapping[str, Any]]
) -> tuple[Any, str]:
    """(survey_spec, survey_mode) for one REVIEW node: node override, else manifest."""
    config = node.get("config") or {}
    manifest = manifest or {}
    survey_mode = manifest.get("survey_mode") or "static"
    override = config.get("survey_spec") if isinstance(config, Mapping) else None
    if override:
        return override, survey_mode
    if manifest.get("survey_spec") is not None:
        return manifest.get("survey_spec"), survey_mode
    legacy = manifest.get("config")
    if isinstance(legacy, Mapping) and legacy.get("survey_spec"):
        return legacy.get("survey_spec"), survey_mode
    return override, survey_mode


def override_problems(layer: Mapping[str, Any], manifest: Optional[Mapping[str, Any]]) -> list[str]:
    """The bounds problems of one override *layer* (node config or run options)."""
    manifest = manifest or {}
    inherited_mode = manifest.get("review_mode") or None
    manifest_assignment = manifest.get("review_assignment")
    inherited_type = (
        manifest_assignment.get("assignment_type")
        if isinstance(manifest_assignment, Mapping)
        else None
    )
    problems = mode_problems(
        layer.get("review_mode"),
        layer.get("pause_timeout_minutes"),
        inherited_mode=inherited_mode if inherited_mode in REVIEW_MODES else None,
    )
    problems += assignment_problems(
        layer.get("review_assignment"),
        inherited_type=inherited_type,
        label="review_assignment",
    )
    engine_assignment = layer.get("assignment")
    if engine_assignment is not None and not isinstance(engine_assignment, Mapping):
        problems.append(f"assignment must be an object, got {type(engine_assignment).__name__}")
    elif engine_assignment:
        problems += assignment_problems(
            engine_config_to_assignment(engine_assignment),
            inherited_type=inherited_type,
            reject_unknown_keys=False,
            label="assignment",
        )
    return problems


def review_override_checks(
    nodes: list[dict[str, Any]],
    is_review: Callable[[dict[str, Any], int], bool],
    manifest_of: Optional[ManifestOf],
) -> list[ValidationCheck]:
    """One ``REVIEW_MODE_INVALID`` error per bad node-config override."""
    checks: list[ValidationCheck] = []
    for index, node in enumerate(nodes):
        if not is_review(node, index):
            continue
        config = node.get("config") or {}
        if not isinstance(config, Mapping):
            continue
        manifest = manifest_of(node.get("id")) if manifest_of else None
        name = (
            config.get("label")
            or config.get("name")
            or node.get("name")
            or f"node {node.get('id', index)}"
        )
        checks.extend(
            ValidationCheck(
                id="ORCH-REVIEW-MODE-INVALID-001",
                severity="error",
                category="graph",
                title="REVIEW node override out of bounds",
                message=f"[{REVIEW_MODE_INVALID}] REVIEW node '{name}': {problem}.",
                suggestion=(
                    "Node overrides obey the manifest bounds: review_mode continue|pause|stop; "
                    "pause_timeout_minutes 1..60 with pause only; assignment_type USER|GROUP."
                ),
            )
            for problem in override_problems(config, manifest)
        )
    return checks
