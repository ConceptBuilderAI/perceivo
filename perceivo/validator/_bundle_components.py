"""Validate the components of a built orchestration bundle, as the platform does.

``perceivo publish`` uploads the bundle :func:`perceivo._bundle.orchestration.orchestration_to_bundle`
builds. The platform validates each component of that bundle when it imports it,
so the publish gate validates the same bytes: each component's ``script``,
``manifest_yaml`` and ``ports``, judged by :func:`validate_source`.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from typing import Any, Optional

from ._component import validate_source
from ._report import ValidationReport


def raw_manifest(manifest_yaml: Optional[str]) -> Optional[str]:
    """Decode a bundle's ``manifest_yaml`` the way the platform does on import.

    The platform's own manifest decoder passes YAML through and decodes a value that looks
    base64-encoded. The SDK writes plaintext, but an exported bundle may carry
    either form, so the gate reads both exactly as the platform reads them.
    """
    if not manifest_yaml:
        return manifest_yaml
    stripped = manifest_yaml.strip()
    if "\n" in stripped or stripped.startswith(("name:", "extension_type:")):
        return manifest_yaml
    try:
        decoded = base64.b64decode(manifest_yaml).decode("utf-8")
    except (binascii.Error, ValueError):
        return manifest_yaml
    if "name:" in decoded or "extension_type:" in decoded:
        return decoded
    return manifest_yaml


@dataclass(frozen=True)
class ComponentResult:
    """One bundle component and the report the validator gave it."""

    key: str
    name: str
    component_type: str
    report: ValidationReport


def iter_bundle_components(bundle: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """``(key, component)`` pairs of a bundle, whatever container shape it uses."""
    components = bundle.get("components") or {}
    if isinstance(components, dict):
        return [(str(k), v) for k, v in components.items() if isinstance(v, dict)]
    if isinstance(components, list):
        return [(f"comp_{i}", v) for i, v in enumerate(components) if isinstance(v, dict)]
    return []


def validate_bundle_component(component: dict[str, Any]) -> ValidationReport:
    """Validate one bundle component from its script, manifest and port rows."""
    return validate_source(
        script=component.get("script") or "",
        component_type=component.get("category"),
        manifest_yaml=raw_manifest(component.get("manifest_yaml")),
        # The import creates the component's port rows from the bundle's, so
        # they stand as given: an empty list is no rows, not the manifest's.
        ports=list(component.get("ports") or []),
        ports_recorded=True,
    )


def validate_bundle_components(bundle: dict[str, Any]) -> list[ComponentResult]:
    """Validate every component of *bundle*, in bundle order."""
    return [
        ComponentResult(
            key=key,
            name=str(component.get("name") or key),
            component_type=str(component.get("category") or ""),
            report=validate_bundle_component(component),
        )
        for key, component in iter_bundle_components(bundle)
    ]
