"""A POLICY's ``agent`` port runs the AGENT wired to it (wiring rule D)."""

from __future__ import annotations

from pathlib import Path

import yaml

from perceivo.runner import run_orchestration

from .test_runner_artifacts_forwarded import _END, _START

_POLICY = """
import perceivo

class C:
    async def run(self, inp):
        from perceivo.primitives import PolicyOutput
        answer = await perceivo.flow.invoke("helper", {"q": "route?"})
        data = dict(inp.request_data or {})
        data["agent_said"] = answer["response_data"]["said"]
        return PolicyOutput(artifact=inp.artifact, response_data=data, next_state="done")
ENTRY_CLASS = "C"
"""

_AGENT = """
class C:
    async def run(self, inp):
        from perceivo.primitives import AgentOutput
        said = "agent:" + str((inp.request_data or {}).get("q"))
        return AgentOutput(artifact=inp.artifact, response_data={"said": said}, conversation_log="")
ENTRY_CLASS = "C"
"""

_TOOL = """
class C:
    async def run(self, inp):
        from perceivo.primitives import ToolOutput
        return ToolOutput(artifact=inp.artifact, response_data={"said": "tool"})
ENTRY_CLASS = "C"
"""


def _write(root: Path, callee_type: str, callee_script: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    nodes = [("s", "START", _START), ("pol", "POLICY", _POLICY), ("e", "END", _END)]
    graph: dict = {"nodes": [], "ports": [], "edges": []}
    for node_id, ctype, script in [*nodes, ("callee", callee_type, callee_script)]:
        (root / f"{node_id}.py").write_text(script, encoding="utf-8")
        graph["nodes"].append(
            {"id": node_id, "name": node_id, "component_type": ctype, "script": f"{node_id}.py"}
        )
        for name in ("in", "out"):
            graph["ports"].append(
                {"id": f"{node_id}_{name}", "node_id": node_id, "name": name, "port_type": name}
            )
    graph["ports"].append(
        {"id": "pol_helper", "node_id": "pol", "name": "helper", "port_type": "agent"}
    )
    graph["edges"] = [
        {"source_port_id": "s_out", "target_port_id": "pol_in", "kind": "MAINFLOW"},
        {"source_port_id": "pol_out", "target_port_id": "e_in", "kind": "MAINFLOW"},
        {"source_port_id": "pol_helper", "target_port_id": "callee_in", "kind": "INVOKE"},
    ]
    (root / "orchestration.yaml").write_text(yaml.safe_dump(graph), encoding="utf-8")
    return root


async def test_policy_agent_port_runs_the_agent(tmp_path):
    result = await run_orchestration(str(_write(tmp_path, "AGENT", _AGENT)), input_data={})
    assert result.success is True, result.error
    assert result.response_data["agent_said"] == "agent:route?"


async def test_policy_agent_port_never_runs_a_tool(tmp_path):
    result = await run_orchestration(str(_write(tmp_path, "TOOL", _TOOL)), input_data={})
    assert result.success is False
    assert "ORCH-POLICY" in str(result.error), result.error
