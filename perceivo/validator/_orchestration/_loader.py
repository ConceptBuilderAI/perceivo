"""Project directory loader for orchestration validation."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Optional

import yaml

from perceivo._internal.paths import resolve_within_project
from perceivo.validator._paths import read_text_or_reason

from ._component_ports import apply_component_ports
from ._manifest_overlay import overlay_manifest_ports


def _read_orchestration(orch_file: Path) -> Optional[dict[str, Any]]:
    """Parse the top-level orchestration.yaml, returning None if unreadable or not YAML."""
    text, _ = read_text_or_reason(orch_file)
    if text is None:
        return None
    try:
        return yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return None


def is_orchestration_template(config: Any) -> bool:
    """Whether an orchestration's ``config`` carries the platform's template marker."""
    if not isinstance(config, dict):
        return False
    value = config.get("is_orchestration_template")
    return value is True or value == "true"


def orchestration_unreadable(project_dir: str) -> Optional[str]:
    """Why the project's orchestration.yaml cannot be read, if it exists and cannot."""
    orch_file = Path(project_dir) / "orchestration.yaml"
    return read_text_or_reason(orch_file)[1] if orch_file.exists() else None


def node_builds_component(node: Any) -> bool:
    """Whether the loader builds a component for *node*: it names a script, or it is
    a script-less REVIEW that names its manifest."""
    if not isinstance(node, dict):
        return False
    if node.get("script"):
        return True
    return bool(node.get("manifest")) and str(node.get("component_type", "")).upper() == "REVIEW"


def _build_component(node: dict[str, Any], path: Path) -> Optional[dict[str, Any]]:
    """Build a component dict from a node, or None if the node has no script."""
    script_name = node.get("script", "")
    manifest_name = node.get("manifest", "")
    if not script_name:
        # A REVIEW has no script: its manifest is its whole contract.
        if manifest_name and str(node.get("component_type", "")).upper() == "REVIEW":
            return _build_review_component(node, path, manifest_name)
        return None

    # Graph-supplied paths are confined to the project, so a project naming
    # ``../../.ssh/id_rsa`` cannot make the validator read it.
    node_id = node.get("id") or node.get("name")
    script_path = resolve_within_project(path, script_name, field="script", node_id=node_id)
    # With no manifest named, export reads the one beside the resolved script.
    manifest_path = (
        resolve_within_project(path, manifest_name, field="manifest", node_id=node_id)
        if manifest_name
        else script_path.resolve().with_suffix(".yaml")
    )

    comp: dict[str, Any] = {
        "name": node.get("name", script_name),
        "component_type": node.get("component_type", ""),
        "script": "",
        "manifest_yaml": None,
        "manifest_unreadable": None,
        "script_unreadable": None,
    }
    if manifest_path.exists():
        comp["manifest_yaml"], comp["manifest_unreadable"] = read_text_or_reason(manifest_path)
    if script_path.exists():
        script, comp["script_unreadable"] = read_text_or_reason(script_path)
        comp["script"] = script or ""
    elif _export_needs_script(node, comp["manifest_yaml"]):
        comp["script_missing"] = script_name
    return comp


def _export_needs_script(node: dict[str, Any], manifest_yaml: Optional[str]) -> bool:
    """Whether export refuses this node when its named script is absent.

    Export bundles an ORCHESTRATION node's project and never its script, and it
    bundles a REVIEW from its manifest alone. Every other node needs the file, so a
    REVIEW manifest on a node of another type does not excuse it.
    """
    # Deferred: perceivo._bundle imports this package.
    from perceivo._bundle._review_bundle import is_review_manifest

    node_type = str(node.get("component_type", "")).upper()
    if node_type == "ORCHESTRATION":
        return False
    if node_type != "REVIEW":
        return True
    try:
        manifest = yaml.safe_load(manifest_yaml or "")
    except yaml.YAMLError:
        return True
    return not is_review_manifest(manifest)


def _build_review_component(node: dict[str, Any], path: Path, manifest_name: str) -> dict[str, Any]:
    """A script-less REVIEW node's component: its manifest alone."""
    node_id = node.get("id") or node.get("name")
    manifest_path = resolve_within_project(path, manifest_name, field="manifest", node_id=node_id)
    comp: dict[str, Any] = {
        "name": node.get("name", manifest_name),
        "component_type": node.get("component_type", ""),
        "script": "",
        "manifest_yaml": None,
        "manifest_unreadable": None,
        "script_unreadable": None,
    }
    if manifest_path.exists():
        comp["manifest_yaml"], comp["manifest_unreadable"] = read_text_or_reason(manifest_path)
    return comp


def _node_port_rows(ports: list[dict[str, Any]], node_id: str) -> Optional[list[dict[str, Any]]]:
    """Return the port rows the graph declares for *node_id*, shaped for the port rules.

    These stand in for the component's ports only where its bundled ports cannot
    be built (:func:`._component_ports.apply_component_ports`), so a component
    whose files are incomplete is still judged on the ports the graph lists.
    Where the graph declares no port for the node, None keeps the manifest as the
    only declaration there is.

    Only what the count rules read is carried: the stored ``direction`` is IN or
    OUT, and the graph's lower-case spelling of it is not a component finding.
    """
    rows = [
        {
            "key": p.get("key") or p.get("name"),
            "port_type": p.get("port_type"),
            "direction": str(p.get("direction") or "").upper() or None,
        }
        for p in ports
        if isinstance(p, dict) and str(p.get("node_id", "")) == node_id and not p.get("virtual")
    ]
    return rows or None


def _expand_config_mainflow(
    nodes: list[dict[str, Any]],
    ports: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> None:
    """Materialize ``config.mainflow_target_node_*`` hops as MAINFLOW edges.

    A Pass-through node records its hop in config, not as an edge, as the
    platform stores it. The bundle reader already expands that
    into an edge from a synthesized ``virtual`` out port; the project loader must
    do the same, or a project that spells its mainflow the way the platform
    requires would load as a broken chain, with END unwired and no mainflow
    structure.

    Reuses the bundle reader's implementation so the two paths cannot drift.
    Imported lazily: ``perceivo.orchestration._builder`` pulls in the bundle
    writer, and importing it at module scope would tie the validator to that
    import cycle.
    """
    if not isinstance(nodes, list) or not isinstance(ports, list):
        return
    if not isinstance(edges, list):
        return
    if not any((node.get("config") or {}) for node in nodes if isinstance(node, dict)):
        return

    from perceivo.orchestration._builder._bundle_project import _add_mainflow_edges

    _add_mainflow_edges(nodes, ports, edges)


def _load_from_directory(project_dir: str) -> Optional[dict[str, Any]]:
    """Load an orchestration definition from a project directory.

    The directory holds ``orchestration.yaml`` (the graph: nodes, edges, or a node
    list) and ``*.py`` / ``*.yaml`` pairs (component scripts and manifests).
    """
    path = Path(project_dir)
    orch_file = path / "orchestration.yaml"
    if not orch_file.exists():
        return None

    orch = _read_orchestration(orch_file)
    if orch is None:
        return None

    nodes = orch.get("nodes", [])
    edges = orch.get("edges", [])
    ports = orch.get("ports", [])
    component_types: dict[str, str] = {}
    components: list[dict[str, Any]] = []
    component_by_node: dict[str, dict[str, Any]] = {}
    # The rows as written, before the manifest overlay rewrites them: publish
    # builds each component port from these.
    source_ports = copy.deepcopy(ports)

    for node in nodes:
        node_id = node.get("id", "")
        component_types[node_id] = node.get("component_type", "")

        comp = _build_component(node, path)
        # The manifest is the platform's source of truth for port schemas and
        # artifact types; the graph's copy can be stale. A node with no script
        # has no manifest, but its rows still need their direction.
        overlay_manifest_ports((comp["manifest_yaml"] or "") if comp else "", node_id, ports)
        if comp is None:
            continue

        comp["ports"] = _node_port_rows(ports, node_id)
        components.append(comp)
        component_by_node[str(node_id or "")] = comp

    bundled: dict[str, list[dict[str, Any]]] = {}
    if isinstance(ports, list):
        # The platform counts the ports of the component publish creates, which
        # include manifest ports no row lists.
        bundled = apply_component_ports(path, nodes, ports, source_ports)
        for node_id, bundled_ports in bundled.items():
            if node_id in component_by_node:
                component_by_node[node_id]["ports"] = bundled_ports
        if isinstance(edges, list):
            # Deferred: perceivo._bundle imports this package.
            from perceivo._bundle._legacy_mainflow import rewrite_legacy_in_sourced_hops

            ports, edges = rewrite_legacy_in_sourced_hops(component_types, ports, edges)
    _expand_config_mainflow(nodes, ports, edges)

    return {
        "nodes": nodes,
        "edges": edges,
        "ports": ports,
        "component_types": component_types,
        "components": components,
        "component_by_node": component_by_node,
        "is_template": is_orchestration_template(orch.get("config")),
        "bundled_ports": bundled,
    }
