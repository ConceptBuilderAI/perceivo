"""Top-level orchestration validation entry point."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from .._contracts import validate_artifact_constraints, validate_port_contract_match
from .._exposed_in import exposed_in_checks
from .._report import ValidationCheck, ValidationReport, verdict
from ._bundle_ports import bundled_port_checks
from ._component_checks import component_checks
from ._constants import ALLOWED_CONNECTIONS, MAINFLOW_EDGE_KINDS
from ._declaration_findings import (
    declared_out_port_findings,
    policy_port_count_findings,
    property_type_findings,
)
from ._edges import _port_type, edge_rule_findings, port_type_findings
from ._loader import _load_from_directory
from ._mainflow_dataflow import (
    _downstream_contract_port,
    compute_available_response_fields,
    with_effective_contract,
)
from ._mainflow_sequence import mainflow_sequence_findings
from ._mode_rules import port_mode_checks
from ._nested import nested_project_checks
from ._nested_ports import apply_nested_port_fields, unresolved_nested_nodes
from ._node_identity import duplicate_node_id_checks
from ._node_rules import (
    _node_key,
    _node_type_of,
    _validate_pass_through_targets,
    _validate_required_input_parameters,
    _validate_required_secrets,
    _validate_review_survey_spec,
)
from ._ports import (
    _validate_all_ports_connected,
    _validate_declared_slots_listed,
    _validate_fsm_requires_policy,
    _validate_fsm_state_ports_connected,
    _validate_single_edge_per_port,
)
from ._record_checks import component_record_checks
from ._review_answer_keys import validate_review_answer_keys
from ._review_nodes import continue_mode_port_map, manifest_lookup, review_override_checks
from ._review_ports import review_port_survey_findings
from ._secret_deferral import drop_deferred_secret_checks
from ._structure import (
    _validate_end_connections,
    _validate_fsm_depth,
    _validate_mainflow_structure,
)
from ._unreadable import load_failure_check, refuses_bundle


def _append_graph_findings(checks: list[ValidationCheck], findings: Any) -> None:
    """Append ``(stem, title, message)`` findings as numbered graph errors, in place."""
    for stem, title, message in findings:
        checks.append(
            ValidationCheck(
                id=f"{stem}-{len(checks) + 1:03d}",
                severity="error",
                category="graph",
                title=title,
                message=message,
            )
        )


def _load_project(
    project_dir: str, checks: list[ValidationCheck], validate_scripts: bool
) -> Optional[dict[str, Any]]:
    """Load a project directory, appending the load failure or component checks to ``checks``."""
    loaded = _load_from_directory(project_dir)
    if loaded is None:
        checks.append(load_failure_check(project_dir))
        return None
    checks.extend(component_record_checks(project_dir, loaded))
    checks.extend(component_checks(loaded, validate_scripts))
    checks.extend(duplicate_node_id_checks(loaded["nodes"]))
    return loaded


def _append_connection_check(
    checks: list[ValidationCheck],
    edge_kind: Any,
    source_type: str,
    target_type: str,
    source_port: dict[str, Any],
) -> None:
    """Append the connection-matrix check for one edge, if it applies and fails."""
    # A chain hop out of a Pass-through node's ``virtual`` port is node config on the
    # platform and is judged by the port-mode rules. A MAINFLOW edge from a DECLARED
    # out port (START's) is stored as an edge there and meets the matrix, as here.
    declared_out = not source_port.get("virtual") and _port_type(source_port) == "out"
    if str(edge_kind).upper() in MAINFLOW_EDGE_KINDS and not declared_out:
        return
    allowed = ALLOWED_CONNECTIONS.get(source_type, set())
    if target_type and target_type not in allowed:
        checks.append(
            ValidationCheck(
                id=f"ORCH-CONN-{len(checks) + 1:03d}",
                severity="error",
                category="graph",
                title="Invalid connection",
                message=f"{source_type} cannot connect to {target_type}.",
            )
        )


def _contract_source(
    source_port: dict[str, Any], edge_kind: Any, available_response_fields: dict[str, Any]
) -> dict[str, Any]:
    """The source port a contract check sees, with mainflow response fields applied."""
    if str(edge_kind).upper() not in MAINFLOW_EDGE_KINDS:
        return source_port
    source_node_id = str(source_port.get("node_id", ""))
    if source_node_id not in available_response_fields:
        return source_port
    return {
        **source_port,
        "response_data_schema": available_response_fields[source_node_id],
    }


def _unresolved_on_edge(
    source_port: dict[str, Any],
    target_port: dict[str, Any],
    unresolved_nodes: frozenset[str],
) -> list[str]:
    """Ids of this edge's nodes that nest an orchestration not resolved locally."""
    return [
        str(p.get("node_id"))
        for p in (source_port, target_port)
        if str(p.get("node_id", "")) in unresolved_nodes
    ]


def _append_artifact_checks(
    checks: list[ValidationCheck],
    source_port: dict[str, Any],
    target_port: dict[str, Any],
    port_map: Mapping[str, dict[str, Any]],
    edge_kind: Any,
    unresolved_nodes: frozenset[str],
) -> None:
    """Append the artifact-type checks for one edge, in place."""
    # A config-declared hop's source is a synthesized ``virtual`` port with no artifact
    # types, so check the source node's real downstream port instead.
    unresolved = _unresolved_on_edge(source_port, target_port, unresolved_nodes)
    if unresolved:
        # The platform generates this port from the nested child, which is not
        # available locally, so its artifact types are unknown rather than absent.
        checks.append(
            ValidationCheck(
                id=f"ORCH-ARTIFACT-UNVERIFIED-{len(checks) + 1:03d}",
                severity="warning",
                category="contract",
                title="Artifact types not verifiable",
                message=(
                    f"Node '{unresolved[0]}' nests an orchestration that is not resolved "
                    "locally (no 'project'), so the artifact types on this edge cannot be "
                    "checked. Import with its capability members to check them."
                ),
            )
        )
        return

    artifact_source = source_port
    if source_port.get("virtual"):
        artifact_source = (
            _downstream_contract_port(str(source_port.get("node_id", "")), list(port_map.values()))
            or source_port
        )
    artifact_errors = validate_artifact_constraints(
        artifact_source, target_port, edge_kind=str(edge_kind or "")
    )
    for err in artifact_errors:
        checks.append(
            ValidationCheck(
                id=f"ORCH-ARTIFACT-{len(checks) + 1:03d}",
                severity="error",
                category="contract",
                title="Artifact type mismatch",
                message=err,
            )
        )


def _append_contract_checks(
    checks: list[ValidationCheck],
    source_port: dict[str, Any],
    target_port: dict[str, Any],
    edge_kind: Any,
    available_response_fields: dict[str, Any],
    ports: list[dict[str, Any]],
    unresolved_sides: frozenset[str] = frozenset(),
) -> None:
    """Append the port-contract checks for one edge, in place.

    ``unresolved_sides`` names the ends (``"source"``, ``"target"``) whose node
    nests an orchestration not resolved locally. Those ends' fields are unknown,
    so field coverage is not compared; a malformed schema on a resolved end is
    still an error, because it is wrong whatever the nested child declares.
    """
    contract_source = with_effective_contract(
        _contract_source(source_port, edge_kind, available_response_fields), ports
    )
    contract_errors = validate_port_contract_match(
        contract_source,
        with_effective_contract(target_port, ports),
        edge_kind=edge_kind,
    )
    if unresolved_sides:
        resolved = {"source", "target"} - unresolved_sides
        contract_errors = [
            err
            for err in contract_errors
            if any(err.startswith(f"Invalid {side} ") for side in resolved)
        ]
    for err in contract_errors:
        checks.append(
            ValidationCheck(
                id=f"ORCH-CONTRACT-{len(checks) + 1:03d}",
                severity="error",
                category="contract",
                title="Port contract mismatch",
                message=err,
            )
        )


def _append_edge_checks(
    checks: list[ValidationCheck],
    edge: dict[str, Any],
    port_map: Mapping[str, dict[str, Any]],
    node_type: Any,
    available_response_fields: dict[str, Any],
    unresolved_nodes: frozenset[str] = frozenset(),
) -> None:
    """Append connection, contract, and artifact checks for a single edge.

    Appends to ``checks`` in place; check ids derive from the running
    ``len(checks)``.
    """
    source_port = port_map.get(edge.get("source_port_id", ""))
    target_port = port_map.get(edge.get("target_port_id", ""))
    if not source_port or not target_port:
        return

    edge_kind = edge.get("kind") or edge.get("edge_kind") or ""  # never inferred
    source_type = node_type(source_port.get("node_id", ""))
    target_type = node_type(target_port.get("node_id", ""))

    # Structural rules: direction, layered source and bidirectional port pairing.
    _append_graph_findings(checks, edge_rule_findings(edge, port_map, node_type))

    _append_connection_check(checks, edge_kind, source_type, target_type, source_port)

    unresolved_sides = frozenset(
        side
        for side, port in (("source", source_port), ("target", target_port))
        if str(port.get("node_id", "")) in unresolved_nodes
    )
    _append_contract_checks(
        checks,
        source_port,
        target_port,
        edge_kind,
        available_response_fields,
        list(port_map.values()),
        unresolved_sides,
    )
    unresolved = _unresolved_on_edge(source_port, target_port, unresolved_nodes)
    if unresolved:
        # The platform generates this port's contract from the nested child, which
        # is not available locally, so its fields are unknown rather than absent.
        checks.append(
            ValidationCheck(
                id=f"ORCH-CONTRACT-UNVERIFIED-{len(checks) + 1:03d}",
                severity="warning",
                category="contract",
                title="Port contract not verifiable",
                message=(
                    f"Node '{unresolved[0]}' nests an orchestration that is not resolved "
                    "locally (no 'project'), so the fields this edge exchanges with it "
                    "cannot be checked. Import with its capability members to check them."
                ),
            )
        )

    _append_artifact_checks(checks, source_port, target_port, port_map, edge_kind, unresolved_nodes)


def validate_orchestration(
    path: str | Path,
    *,
    validate_scripts: bool = True,
) -> ValidationReport:
    """Validate an orchestration project on disk.

    Args:
        path: The project directory holding ``orchestration.yaml`` and the
            component files.
        validate_scripts: Whether to also validate each component's script.

    A template project -- ``orchestration.yaml`` carries
    ``config.is_orchestration_template`` -- may leave ports open, as the platform
    allows when it saves a template. A nested project is validated in full.

    Returns:
        A :class:`ValidationReport` with all findings.

    Example:
        ```python
        report = perceivo.validator.validate_orchestration("./my_pipeline")
        print(report.valid, [c.message for c in report.errors])
        ```
    """
    return _validate(str(path), validate_scripts=validate_scripts)


def validate_graph(
    *,
    nodes: Optional[list[dict[str, Any]]] = None,
    edges: Optional[list[dict[str, Any]]] = None,
    ports: Optional[list[dict[str, Any]]] = None,
    component_types: Optional[dict[str, str]] = None,
    allow_open_ports: bool = False,
) -> ValidationReport:
    """Validate an orchestration graph held in memory (private).

    Args:
        nodes: List of node dicts (id, component_type, ...).
        edges: List of edge dicts (source_port_id, target_port_id, kind).
        ports: List of port dicts (id, node_id, direction, port_type, ...).
        component_types: Optional mapping of node_id to component type.
        allow_open_ports: Skip the every-port-connected rule (a template).
    """
    return _validate(
        None,
        nodes=nodes,
        edges=edges,
        ports=ports,
        component_types=component_types,
        allow_open_ports=allow_open_ports,
    )


def _validate(
    project_dir: Optional[str],
    *,
    nodes: Optional[list[dict[str, Any]]] = None,
    edges: Optional[list[dict[str, Any]]] = None,
    ports: Optional[list[dict[str, Any]]] = None,
    component_types: Optional[dict[str, str]] = None,
    validate_scripts: bool = True,
    bindable_secrets: frozenset[str] = frozenset(),
    allow_open_ports: Optional[bool] = None,
) -> ValidationReport:
    """The one implementation behind both entry points.

    ``bindable_secrets`` names the secrets a later bind stage fills; a null,
    declared binding for one of them is not reported (see ``_secret_deferral``).
    Empty, the default, defers nothing.

    ``allow_open_ports`` skips every-port-connected (a template); ``None`` reads it
    from the project's ``is_orchestration_template`` marker.
    """
    checks: list[ValidationCheck] = []
    bundled_ports: Optional[dict[str, list[dict[str, Any]]]] = None

    if project_dir is not None:
        loaded = _load_project(project_dir, checks, validate_scripts)
        if loaded is None:
            return ValidationReport(valid=False, checks=checks)
        nodes = loaded["nodes"]
        edges = loaded["edges"]
        ports = loaded["ports"]
        component_types = loaded["component_types"]
        if allow_open_ports is None:
            allow_open_ports = loaded.get("is_template", False)
        bundled_ports = loaded.get("bundled_ports")

    if not nodes or not edges or not ports:
        checks.append(
            ValidationCheck(
                id="ORCH-EMPTY-001",
                severity="error",
                category="graph",
                title="Empty orchestration",
                message="Orchestration has no nodes, edges, or ports.",
            )
        )
        return ValidationReport(valid=False, checks=checks)

    types_map = component_types or {}
    node_map = {n["id"]: n for n in nodes}
    port_map = {p["id"]: p for p in ports}

    def _node_type(node_id: str) -> str:
        t = types_map.get(node_id, "")
        if not t and node_id in node_map:
            t = node_map[node_id].get("component_type", "")
        return t.upper().strip()

    # A nested node's ports carry the request and response fields the platform
    # generates from the child's START and END (see _nested_ports).
    if project_dir is not None:
        apply_nested_port_fields(project_dir, nodes, ports, _node_type, _load_from_directory)

    _append_graph_findings(checks, property_type_findings(nodes, ports))

    checks.extend(_validate_mainflow_structure(nodes, edges, ports, _node_type))
    checks.extend(_validate_end_connections(nodes, edges, port_map, _node_type))
    checks.extend(_validate_fsm_depth(nodes, edges, ports, _node_type))

    # Node-scoped rules: a port's port_type must be legal for its node's category, and
    # each node's mode must fit its type and its place on the chain.
    node_findings = list(port_type_findings(ports, _node_type))
    node_findings += policy_port_count_findings(ports, _node_type)
    node_findings += declared_out_port_findings(ports, _node_type)
    node_findings += mainflow_sequence_findings(nodes, ports, edges, _node_type)
    _append_graph_findings(checks, node_findings)
    checks.extend(port_mode_checks(nodes, ports, edges, _node_type))

    available_response_fields = compute_available_response_fields(nodes, ports, edges)
    unresolved_nodes = (
        unresolved_nested_nodes(nodes, _node_type) if project_dir is not None else frozenset()
    )
    manifest_of = (
        manifest_lookup(loaded.get("component_by_node"))
        if project_dir is not None and loaded is not None
        else None
    )
    # Ruling 10: a continue-mode REVIEW answers its caller with exactly the continue keys.
    edge_port_map = continue_mode_port_map(nodes, port_map, _node_type, manifest_of)
    for edge in edges:
        _append_edge_checks(
            checks, edge, edge_port_map, _node_type, available_response_fields, unresolved_nodes
        )

    checks.extend(_validate_single_edge_per_port(ports, edges, nodes))
    checks.extend(exposed_in_checks(ports, edges, _node_type))
    if not allow_open_ports:  # a template may leave ports open; nothing else is relaxed
        checks.extend(_validate_all_ports_connected(ports, edges, _node_type, nodes))
    checks.extend(_validate_fsm_requires_policy(nodes, ports, edges, _node_type))
    checks.extend(_validate_fsm_state_ports_connected(nodes, ports, edges, _node_type))
    checks.extend(_validate_declared_slots_listed(nodes, ports, _node_type, bundled_ports))

    # Node-config rules; each is a no-op when its config key is absent.
    checks.extend(_validate_review_survey_spec(nodes, _node_type, manifest_of))
    checks.extend(validate_review_answer_keys(nodes, _node_type, manifest_of))
    _append_graph_findings(
        checks, review_port_survey_findings(nodes, edges, port_map, _node_type, manifest_of)
    )
    checks.extend(
        review_override_checks(
            nodes,
            lambda node, index: _node_type_of(node, _node_key(node, index), _node_type) == "REVIEW",
            manifest_of,
        )
    )
    checks.extend(
        drop_deferred_secret_checks(
            _validate_required_secrets(nodes, _node_type), nodes, bindable_secrets
        )
    )
    checks.extend(_validate_required_input_parameters(nodes, _node_type))
    checks.extend(_validate_pass_through_targets(nodes))

    # Nested projects are validated too, and components are judged as publish bundles
    # them, with node ports merged.
    if project_dir is not None:
        nested = nested_project_checks(
            project_dir,
            nodes,
            _node_type,
            lambda child: _validate(
                str(child),
                validate_scripts=validate_scripts,
                bindable_secrets=bindable_secrets,
                allow_open_ports=False,
            ),
        )
        refused = any(refuses_bundle(c) for c in checks + nested)
        reported = {c.message for c in checks}
        checks.extend(bundled_port_checks(project_dir, _node_type, reported, file_refused=refused))
        checks.extend(nested)

    # A component's platform warning blocks as it does on the platform (full profile).
    return ValidationReport(valid=verdict(checks), checks=checks)
