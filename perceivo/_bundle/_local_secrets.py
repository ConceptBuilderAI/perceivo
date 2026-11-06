"""Local secret binding for imported projects (secret binding parity with the platform).

A portable bundle declares its secrets but binds none: each node's
``config.secret_bindings.bindings`` maps every alias to ``null``, and each
level's ``secrets_required`` lists the aliases with a hint. On the platform the
platform's seed walker binds each
alias to the org secret of that name, and the import route reports what it could
not bind as ``unresolved_secrets``.

Locally the same thing happens against the local configuration's secrets
source (``secrets.source``: inline, env or dotenv). An alias whose name has a
value there is bound **by name**: ``bindings[alias] = alias``. The local
secrets service resolves a name to its value at fetch time, so no value is ever
written to a project file. An alias with no value stays ``null`` and is
reported as unresolved. ``perceivo export``/``publish`` writes a by-name binding
back as ``null`` (:func:`strip_local_bindings`), because a name is not a
platform secret id.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

HasValue = Callable[[str], bool]


def local_secret_checker(config: Any) -> HasValue:
    """Return ``has_value(name)`` for the configured local secrets source.

    Mirrors what :class:`~perceivo.local.context.LocalExtensionManager` builds, so
    a name reported as bound here is one a run can fetch. Only presence is read;
    no value leaves the secrets service. A disabled secrets service binds nothing.
    The mock fallback value does not count: it is not the local config's secret.
    """
    if config.service_mode("secrets") == "disabled":
        return lambda _name: False
    from ..local.adapters.secrets import LocalSecretsService

    service = LocalSecretsService(
        source=config.secrets.source,
        dotenv_path=config.secrets.dotenv_path,
        inline=config.secrets.inline,
    )
    return service.has_value


def _declared_names(block: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for decl in block.get("declarations") or []:
        if isinstance(decl, dict):
            name = decl.get("name") or decl.get("alias") or decl.get("key")
            if name and str(name) not in names:
                names.append(str(name))
    for name in block.get("bindings") or {}:
        if str(name) not in names:
            names.append(str(name))
    return names


def _required(block: dict[str, Any], alias: str) -> bool:
    for decl in block.get("declarations") or []:
        if isinstance(decl, dict) and (decl.get("name") or decl.get("alias")) == alias:
            return decl.get("required") is not False
    return True


def bind_graph_secrets(
    graph: dict[str, Any], has_value: HasValue, *, orchestration_ref: str | None = None
) -> tuple[bool, list[dict[str, Any]]]:
    """Bind one orchestration level's secret aliases by name, in place.

    Returns ``(changed, unresolved)``. Each unresolved entry carries ``alias``,
    ``node_ref``, ``required`` and, when known, ``hint``; a nested level adds
    ``orchestration_ref`` (the ``/``-joined path from the root), the platform's
    ``unresolved_secrets`` shape.
    """
    changed = False
    unresolved: list[dict[str, Any]] = []
    hints: dict[tuple[str | None, str], Any] = {}
    nodes = {
        str(n.get("id") or n.get("local_id") or ""): n
        for n in graph.get("nodes") or []
        if isinstance(n, dict)
    }
    for hint in graph.get("secrets_required") or []:
        if not isinstance(hint, dict) or not hint.get("alias"):
            continue
        alias, node_ref = str(hint["alias"]), hint.get("node_ref")
        hints[(node_ref, alias)] = hint.get("hint")
        node = nodes.get(str(node_ref)) if node_ref else None
        if node is None:
            continue
        config = node.get("config")
        if not isinstance(config, dict):
            config = node["config"] = {} if config is None else config
        if not isinstance(config, dict):
            continue
        block = config.get("secret_bindings")
        if isinstance(block, dict) or not has_value(alias):
            continue
        # The seed walker's shape for a node with a hint but no block.
        config["secret_bindings"] = {
            "declarations": [{"name": alias, "required": True}],
            "bindings": {alias: None},
        }

    seen: set[tuple[str, str]] = set()
    for node_id, node in nodes.items():
        config = node.get("config")
        block = config.get("secret_bindings") if isinstance(config, dict) else None
        if not isinstance(block, dict):
            continue
        bindings = block.get("bindings")
        if not isinstance(bindings, dict):
            bindings = block["bindings"] = {}
        for alias in _declared_names(block):
            if bindings.get(alias):
                continue
            if has_value(alias):
                bindings[alias] = alias
                changed = True
                continue
            seen.add((node_id, alias))
            unresolved.append(
                _entry(alias, node_id, _required(block, alias), hints, orchestration_ref)
            )

    # A hint whose node carries no block (or names no node) is still a secret the
    # bundle needs; the platform reports it, so it is reported here too.
    for (node_ref, alias), _hint in hints.items():
        node_key = str(node_ref) if node_ref else ""
        if (node_key, alias) in seen:
            continue
        node = nodes.get(node_key)
        config = node.get("config") if node else None
        block = config.get("secret_bindings") if isinstance(config, dict) else None
        if isinstance(block, dict) and alias in _declared_names(block):
            continue  # handled above: bound, or already reported
        if not has_value(alias):
            unresolved.append(_entry(alias, node_ref, True, hints, orchestration_ref))
    return changed, unresolved


def _entry(
    alias: Any, node_ref: Any, required: Any, hints: Any, orchestration_ref: Any
) -> dict[str, Any]:
    entry: dict[str, Any] = {"alias": alias, "node_ref": node_ref, "required": required}
    hint = hints.get((node_ref, alias))
    if hint:
        entry["hint"] = hint
    if orchestration_ref:
        entry["orchestration_ref"] = orchestration_ref
    return entry


def bind_project_secrets(
    project_dir: str | Path, has_value: HasValue, *, write: bool, _ref: str | None = None
) -> list[dict[str, Any]]:
    """Bind every level of an imported project by name; return the unresolved aliases.

    With ``write`` the changed ``orchestration.yaml`` files are rewritten (names
    only, never values); without it the project is read and left untouched, which
    is what ``perceivo run`` uses to report.
    """
    path = Path(project_dir) / "orchestration.yaml"
    try:
        graph = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        # An unreadable level binds nothing and reports nothing: ``perceivo run``
        # reads (and fails on) a nested project only when the run reaches it.
        return []
    if not isinstance(graph, dict):
        return []
    changed, unresolved = bind_graph_secrets(graph, has_value, orchestration_ref=_ref)
    if write and changed:
        path.write_text(
            yaml.safe_dump(graph, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
    for node in graph.get("nodes") or []:
        if isinstance(node, dict) and isinstance(node.get("project"), str):
            child_ref = Path(node["project"]).name
            path_ref = f"{_ref}/{child_ref}" if _ref else child_ref
            unresolved.extend(
                bind_project_secrets(
                    Path(project_dir) / node["project"], has_value, write=write, _ref=path_ref
                )
            )
    return unresolved


def strip_local_bindings(config: Any) -> Any:
    """*config* with every by-name local binding (``bindings[alias] == alias``) reset to null.

    Applied on export so a project bound locally publishes the portable form: a
    secret name is not a platform secret id.
    """
    if not isinstance(config, dict):
        return config
    block = config.get("secret_bindings")
    if not isinstance(block, dict) or not isinstance(block.get("bindings"), dict):
        return config
    bindings = block["bindings"]
    if not any(value == alias for alias, value in bindings.items()):
        return config
    cleaned = {alias: (None if value == alias else value) for alias, value in bindings.items()}
    return {**config, "secret_bindings": {**block, "bindings": cleaned}}
