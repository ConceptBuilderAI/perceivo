"""``ORCH-REVIEW-PORT``: a caller's survey_spec must suit the REVIEW it reaches.

A REVIEW component is static or dynamic (its manifest ``survey_mode``). A dynamic
REVIEW asks the questions its caller sends, so the caller's port to it declares
a ``survey_spec`` request field. A static REVIEW asks its own questions:

- a caller port declaring ``survey_spec`` into a static REVIEW is an invalid
  edge;
- a caller port into a dynamic REVIEW must declare ``survey_spec``, unless the
  REVIEW node carries its own ``config.survey_spec`` override;
- a declared ``survey_spec`` is an array of questions.

The rule needs the REVIEW's manifest, so it is silent when the manifest is not
known (a graph validated without its project directory).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable, Optional

from ._edges import Finding, _port_label
from ._review_nodes import effective_survey

_SURVEY_FIELD = "survey_spec"
_ARRAY_TYPES = frozenset({"array", "list"})


def _declared_survey(port: Mapping[str, Any]) -> tuple[bool, str]:
    """(declares survey_spec, its declared type) for a caller port."""
    for key in ("request_data_schema", "contract"):
        fields = port.get(key)
        if isinstance(fields, Mapping) and _SURVEY_FIELD in fields:
            spec = fields[_SURVEY_FIELD]
            if isinstance(spec, Mapping):
                return True, str(spec.get("type") or "").lower()
            return True, str(spec or "").split(" - ", 1)[0].split("(", 1)[0].strip().lower()
    return False, ""


def review_port_survey_findings(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    port_map: Mapping[str, dict[str, Any]],
    node_type: Callable[[str], str],
    manifest_of: Optional[Callable[[Any], Any]],
) -> list[Finding]:
    """Check each caller port that reaches a REVIEW against the REVIEW's survey mode."""
    if manifest_of is None:
        return []
    node_by_id = {str(node.get("id", "")): node for node in nodes}
    findings: list[Finding] = []
    for edge in edges:
        source = port_map.get(edge.get("source_port_id", ""))
        target = port_map.get(edge.get("target_port_id", ""))
        if not source or not target:
            continue
        review_id = str(target.get("node_id", ""))
        caller_id = str(source.get("node_id", ""))
        if node_type(review_id) != "REVIEW" or node_type(caller_id) == "REVIEW":
            continue
        manifest = manifest_of(review_id)
        if manifest is None:
            continue
        node = node_by_id.get(review_id) or {}
        _, survey_mode = effective_survey(node, manifest)
        declares, declared_type = _declared_survey(source)
        where = f"{node_type(caller_id)} port '{_port_label(source)}' on node '{caller_id}'"
        if survey_mode != "dynamic":
            if declares:
                findings.append(
                    (
                        "ORCH-REVIEW-PORT",
                        "survey_spec sent to a static REVIEW",
                        f"{where} declares a survey_spec, but REVIEW node '{review_id}' is "
                        f"static: it asks the questions in its manifest. This edge is "
                        f"invalid. REMEDY: remove survey_spec from the caller port, or make "
                        f"the REVIEW component dynamic (survey_mode: dynamic).",
                    )
                )
            continue
        config = node.get("config") or {}
        if not declares:
            if isinstance(config, Mapping) and config.get(_SURVEY_FIELD):
                continue
            findings.append(
                (
                    "ORCH-REVIEW-PORT",
                    "Dynamic REVIEW gets no survey_spec",
                    f"REVIEW node '{review_id}' is dynamic, so its caller must send the "
                    f"questions, but {where} declares no survey_spec request field. "
                    f"REMEDY: declare 'survey_spec: array' in the caller port's "
                    f"request_data and send the questions there.",
                )
            )
        elif declared_type and declared_type not in _ARRAY_TYPES:
            findings.append(
                (
                    "ORCH-REVIEW-PORT",
                    "survey_spec is not an array",
                    f"{where} declares survey_spec as '{declared_type}'. A survey_spec is "
                    f"an array of questions.",
                )
            )
    return findings
