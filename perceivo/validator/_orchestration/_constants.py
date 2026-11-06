"""Validation constants for orchestration graphs."""

from __future__ import annotations

MAX_FSM_DEPTH = 10

# Connection matrix for INVOKE edges only, matching the shared
# ``orchestration_connection_policy.json`` fixture. A chain hop is judged by the
# port-mode rules instead (``_mode_rules``).
ALLOWED_CONNECTIONS: dict[str, set[str]] = {
    "START": {"AGENT", "FSM", "ADAPTER", "ORCHESTRATION", "TOOL"},
    # END is terminal: the key is the source, so nothing may leave it.
    "END": set(),
    "AGENT": {"TOOL", "REVIEW"},
    # An ADAPTER is a chain step, never called: a component a caller invokes is a TOOL.
    "FSM": {"AGENT", "FSM", "POLICY", "REVIEW", "END", "TOOL", "ORCHESTRATION"},
    "ADAPTER": set(),
    "TOOL": {"TOOL", "REVIEW", "AGENT", "FSM", "END", "ORCHESTRATION"},
    # A POLICY has at most one extra port: its agent port reaches an AGENT, its
    # tool port a TOOL (wiring rule); ``ORCH-POLICY`` judges the port. A POLICY
    # never reaches a REVIEW.
    "POLICY": {"TOOL", "AGENT"},
    "ORCHESTRATION": {"AGENT", "FSM", "ORCHESTRATION", "TOOL", "END"},
    "REVIEW": set(),
}

# Edge kinds the SDK project format materializes for the chain. The platform
# keeps the chain in node config, so per-edge structural checks skip them.
MAINFLOW_EDGE_KINDS = {"MAINFLOW"}

VALID_PORT_TYPES_BY_CATEGORY: dict[str, set[str]] = {
    "START": {"out", "external_in"},
    "END": {"in", "external_out"},
    "AGENT": {"in", "tool", "review"},
    "FSM": {"in", "state", "policy"},
    "TOOL": {"in", "tool"},
    # At most one of ``agent`` / ``tool`` (``ORCH-POLICY``).
    "POLICY": {"in", "tool", "agent"},
    "ADAPTER": {"in"},
    "ORCHESTRATION": {"in"},
    "REVIEW": {"in"},
}
