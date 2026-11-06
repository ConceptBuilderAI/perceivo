"""Which ``VAL-SECRET-001`` errors a later bind stage is going to satisfy.

The platform's seed gate accepts a shipped bundle whose secret binding is left
``null`` for the seed's ``bind`` stage to fill after import: a bundle cannot
carry a secret id, because that id belongs to one organization's ``secrets``
table. This module mirrors the platform seed gate's carve-out
condition for condition, so
``perceivo validate orchestration --bindable-secret NAME`` judges a bundle the
way the seed gate does.

It is opt-in. With no bindable names nothing is deferred, and every
``VAL-SECRET-001`` error is reported exactly as before. An error is dropped only
when all of these line up for the node the message names:

* the binding KEY is present with a ``None`` value (an absent key is a binding
  nothing will ever write);
* the node declares that name in ``config.secret_bindings.declarations``;
* the caller listed the name as one its bind stage resolves.

The message is parsed on the literals the rule emits, so a change to its wording
fails closed: the error is reported rather than deferred.
"""

from __future__ import annotations

from typing import Any, Iterable

from .._report import ValidationCheck

#: The literals the VAL-SECRET-001 message carries; see ``_node_rules``.
SECRET_RULE = "[VAL-SECRET-001]"
SECRET_PATH = "config.secret_bindings.bindings."
SECRET_PATH_END = " on this node"


def deferred_secret_bindings(
    nodes: Iterable[dict[str, Any]], bindable: frozenset[str]
) -> dict[str, set[str]]:
    """``node name`` -> the names that node has left for the bind stage."""
    deferred: dict[str, set[str]] = {}
    if not bindable:
        return deferred
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        config = node.get("config")
        if not isinstance(config, dict):
            continue
        sb = config.get("secret_bindings")
        if not isinstance(sb, dict):
            continue
        bindings = sb.get("bindings")
        if not isinstance(bindings, dict):
            continue
        declared = {
            d.get("name") or d.get("alias") or d.get("key")
            for d in (sb.get("declarations") or [])
            if isinstance(d, dict)
        }
        ok = {
            alias
            for alias, value in bindings.items()
            if value is None and alias in declared and alias in bindable
        }
        if ok:
            deferred.setdefault(str(node.get("name")), set()).update(ok)
    return deferred


def is_deferred_secret_error(line: str, deferred: dict[str, set[str]]) -> bool:
    """True for a VAL-SECRET-001 message the bind stage will satisfy."""
    if not line.startswith(SECRET_RULE):
        return False
    start = line.find(SECRET_PATH)
    end = line.find(SECRET_PATH_END, start)
    if start == -1 or end == -1 or '"' not in line:
        return False
    alias = line[start + len(SECRET_PATH) : end].strip()
    node_name = line.split('"')[1]
    return alias in deferred.get(node_name, ())


def drop_deferred_secret_checks(
    checks: list[ValidationCheck],
    nodes: Iterable[dict[str, Any]],
    bindable: frozenset[str],
) -> list[ValidationCheck]:
    """``checks`` without the ORCH-SECRET-001 errors the bind stage resolves."""
    deferred = deferred_secret_bindings(nodes, bindable)
    if not deferred:
        return checks
    return [
        check
        for check in checks
        if not (check.id == "ORCH-SECRET-001" and is_deferred_secret_error(check.message, deferred))
    ]
