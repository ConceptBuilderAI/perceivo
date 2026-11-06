"""A graph's node ids identify its nodes, so one id may not name two."""

from __future__ import annotations

from collections import Counter
from typing import Any

from .._report import ValidationCheck


def duplicate_node_id_checks(nodes: list[Any]) -> list[ValidationCheck]:
    """One refusal for each node id that more than one node carries."""
    ids = Counter(str(n["id"]) for n in nodes if isinstance(n, dict) and n.get("id"))
    return [
        ValidationCheck(
            id=f"ORCH-NODE-ID-{index:03d}",
            severity="error",
            category="graph",
            title="Duplicate node id",
            message=f"{count} nodes carry the id {node_id!r}; each node needs its own.",
        )
        for index, (node_id, count) in enumerate(
            ((node_id, count) for node_id, count in ids.items() if count > 1), start=1
        )
    ]
