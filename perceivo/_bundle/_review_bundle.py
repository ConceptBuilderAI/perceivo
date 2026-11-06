"""How a REVIEW component bundles: its manifest is the whole component.

The platform never executes a REVIEW script, so a REVIEW bundles from its
manifest alone, with an empty script, when no script sits beside it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable


def is_review_manifest(manifest: Any) -> bool:
    """Whether a parsed manifest declares a REVIEW (``extension_type`` or ``category``)."""
    if not isinstance(manifest, dict):
        return False
    value = manifest.get("extension_type") or manifest.get("category")
    return str(value or "").strip().upper() == "REVIEW"


def component_paths(script: Path, manifest_path: Any) -> tuple[Path, Any]:
    """The script and manifest paths; a ``.yaml`` given alone is a manifest-only component.

    A manifest-only component (a REVIEW) has its record beside a ``.py`` stem.
    """
    if script.suffix.lower() in (".yaml", ".yml") and manifest_path is None:
        return script.with_suffix(".py"), script
    return script, manifest_path


def script_source(script: Path, manifest: Any, read: Callable[[Path], str]) -> str:
    """The script's source; empty for a REVIEW whose script does not exist.

    Raises ``FileNotFoundError`` for any other component whose script is missing.
    """
    if script.exists():
        # Bytes, not text mode: universal-newline reads rewrite a CRLF script to LF.
        return read(script)
    if is_review_manifest(manifest):
        return ""
    raise FileNotFoundError(f"Script not found: {script}")
