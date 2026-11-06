"""Prebuilt-pattern components written into scaffolded orchestration projects."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ...types.errors import ConfigurationError


class PrebuiltTypeError(ConfigurationError, ValueError):
    """The component type has no prebuilt scaffold body."""


def _tool_calls(tool_ports: Sequence[str]) -> str:
    """The AGENT body's call to each of its tool ports, each by its literal name.

    The platform refuses a declared tool port the script never invokes
    (``VAL-PORT-UNUSED``), so every port the template wires is called, in order,
    and the results go to the model with the user's message.
    """
    if not tool_ports:
        return ""
    lines = ["", "        tool_results = {}"]
    lines += [
        f'        tool_results["{port}"] = await perceivo.flow.invoke('
        f'"{port}", request_data={{"query": user_message}})'
        for port in tool_ports
    ]
    lines.append(
        '        user_message += "\\n\\nTool results: " + _json.dumps(tool_results, default=str)'
    )
    return "\n".join(lines) + "\n"


#: One tool port the AGENT body invokes: it sends ``query`` and reads the reply whole.
_TOOL_PORT = """\
  - port_name: {port}
    port_type: tool
    artifact_type_input: json
    artifact_type_output: none
    request_data:
      query:
        type: string
        required: true
        description: The user's message, sent to the tool.
    response_data_contract: dynamic
    response_data_contract_reason: >-
      The tool's reply is passed to the model whole, whatever its keys.
"""


def _write_prebuilt(
    project_dir: Path,
    node_name: str,
    prebuilt_name: str,
    component_type: str,
    tool_ports: Sequence[str] = (),
) -> None:
    """Write a prebuilt component's script and manifest into a project.

    *tool_ports* are the AGENT's tool ports the template wires; the body invokes
    each one.
    """
    ctype = component_type.upper().strip()
    if ctype in ("START", "END"):
        # A terminal's external port must match its orchestration.yaml node, which
        # only the builder writes.
        raise PrebuiltTypeError(f"{ctype} is not a prebuilt component type")
    type_lower = ctype.lower()

    script = f'''\
"""
{node_name} — Uses prebuilt:{prebuilt_name} pattern.
Auto-generated from orchestration template.

@extension_type: {type_lower}
"""

ENTRY_CLASS = "{_to_class_name(node_name)}"

import perceivo
import json as _json
'''

    if ctype == "AGENT":
        script += f"""

class {_to_class_name(node_name)}(perceivo.primitives.Agent):
    async def run(self, input: perceivo.primitives.AgentInput) -> perceivo.primitives.AgentOutput:
        rd = input.request_data or {{}}
        model = perceivo.params.get("model", "gpt-4o")
        system_prompt = perceivo.params.get("system_prompt", "You are a helpful assistant.")
        max_tokens = int(perceivo.params.get("max_tokens", 4096))

        user_message = ""
        if rd.get("prompt"):
            user_message = str(rd["prompt"])
        elif rd.get("query"):
            user_message = str(rd["query"])
        elif input.artifact and input.artifact.data:
            user_message = input.artifact.data if isinstance(input.artifact.data, str) else _json.dumps(input.artifact.data)

        if not user_message:
            raise ValueError("No input provided.")
{_tool_calls(tool_ports)}
        # AI Foundry handles auth via the platform managed identity — no API keys.
        response = await perceivo.managed_service.ai.invoke(
            perceivo.types.AIService.CHAT, model=model,
            messages=[{{"role": "user", "content": user_message}}],
            system_prompt=system_prompt,
            max_tokens=max_tokens,
        )
        text = response["choices"][0]["message"]["content"]
        usage = response.get("usage") or {{}}
        tokens_in = usage.get("prompt_tokens", 0)
        tokens_out = usage.get("completion_tokens", 0)

        return perceivo.primitives.AgentOutput(
            artifact=perceivo.primitives.Artifact(
                type=perceivo.primitives.ArtifactType.JSON,
                data={{"response": text, "tokens_in": tokens_in, "tokens_out": tokens_out}},
                mime_type="application/json",
            ),
            response_data={{"response": text, "result": text}},
            conversation_log=text,
        )
"""
    elif ctype == "TOOL":
        script += f'''

class {_to_class_name(node_name)}(perceivo.primitives.Tool):
    async def run(self, input: perceivo.primitives.ToolInput) -> perceivo.primitives.ToolOutput:
        perceivo.log.info("{node_name}: processing")

        data = {{}}
        if input.artifact and input.artifact.data:
            data = input.artifact.data if isinstance(input.artifact.data, dict) else {{"data": input.artifact.data}}

        # The request_data is forwarded unchanged: the manifest declares it a passthrough.
        return perceivo.primitives.ToolOutput(
            artifact=perceivo.primitives.Artifact(
                type=perceivo.primitives.ArtifactType.JSON,
                data=data,
                mime_type="application/json",
            ),
            response_data=input.request_data,
        )
'''
    else:
        script += _passthrough_body(ctype, node_name)

    manifest = f"""\
extension_type: {type_lower}
name: {node_name}
description: "Auto-generated from template (prebuilt: {prebuilt_name})"
tags:
  - template
  - {prebuilt_name}
"""
    # ``optional(json)``: every body falls back to request_data when no artifact
    # arrives. ``artifact_type_output`` stays bare: the return is unconditional.
    if ctype in ("AGENT", "TOOL", "FSM", "POLICY", "ADAPTER"):
        manifest += """\
input_ports:
  - port_name: input
    port_type: in
    artifact_type_input: optional(json)
    artifact_type_output: json
"""
    if ctype in ("TOOL", "FSM", "POLICY", "ADAPTER"):
        # The key set echoes the caller's input and cannot be enumerated; an undeclared
        # computed response_data is rejected on import as unverifiable, and so is a
        # request_data used whole without the passthrough capability.
        manifest += """    request_data_passthrough: true
    request_data_passthrough_reason: >-
      The request_data is forwarded unchanged as the response_data.
    response_data_contract: dynamic
    response_data_contract_reason: >-
      Echoes the inbound request_data, so the keys are those the caller sends.
"""
    if ctype == "AGENT":
        # The chat body reads ``prompt`` and ``query`` from request_data; a read the
        # manifest does not declare is refused on import.
        manifest += """    request_data:
      prompt:
        type: string
        required: false
        description: The user's message. When absent, query (or the artifact) is sent.
      query:
        type: string
        required: false
        description: The user's message, as a START component forwards it.
"""
        # What the body returns, declared on the in port, which carries what an
        # AGENT hands on in Pass-through mode; END requires ``result``.
        manifest += """    response_data:
      response:
        type: string
        description: The model's reply.
      result:
        type: string
        description: The model's reply, as the result handed downstream.
input_parameters:
  - name: model
    type: string
    required: false
    default: gpt-4o
    description: The chat model to call.
  - name: system_prompt
    type: string
    required: false
    default: You are a helpful assistant.
    description: The system prompt sent with every message.
  - name: max_tokens
    type: integer
    required: false
    default: 4096
    description: The most tokens the reply may use.
"""
    manifest += _CONTROL_PORTS.get(ctype, "")
    if ctype == "AGENT" and tool_ports:
        manifest += "tool_ports:\n" + "".join(_TOOL_PORT.format(port=port) for port in tool_ports)
    (project_dir / f"{node_name}.py").write_text(script, encoding="utf-8")
    (project_dir / f"{node_name}.yaml").write_text(manifest, encoding="utf-8")


#: The class each passthrough type inherits and the Input/Output pair its ``run``
#: takes and returns.
_PASSTHROUGH_PRIMITIVES: dict[str, tuple[str, str, str]] = {
    "FSM": ("FSM", "FsmInput", "FsmOutput"),
    "POLICY": ("Policy", "PolicyInput", "PolicyOutput"),
    "ADAPTER": ("Adapter", "AdapterInput", "AdapterOutput"),
}

#: An FSM declares one policy port and invokes it, then the state.
#: A POLICY names the states it may choose.
_FSM_PORTS = """\
policy_ports:
  - port_name: policy
    artifact_type_input: none
    artifact_type_output: none
state_ports:
  - port_name: state_1
    artifact_type_input: optional(json)
    artifact_type_output: json
"""
_CONTROL_PORTS: dict[str, str] = {
    "FSM": _FSM_PORTS,
    "POLICY": "policy_states:\n  - state_1\n",
}

_FSM_WORK = """\
        decision = await perceivo.flow.invoke("policy", request_data=input.request_data)
        perceivo.log.info("{node}: policy chose " + str(decision.get("next_state") or "state_1"))
        await perceivo.flow.invoke("state_1", request_data=input.request_data, artifact=input.artifact)
"""


def _passthrough_body(ctype: str, node_name: str) -> str:
    """The class of a FSM / POLICY / ADAPTER prebuilt, which echoes its input.

    Each inherits its own primitive and returns that type's Output, so the
    scaffold passes the SDK's own validator. An FSM asks its policy for the next
    state and invokes it; a POLICY names ``state_1``.
    """
    if ctype not in _PASSTHROUGH_PRIMITIVES:
        raise PrebuiltTypeError(f"{ctype} is not a prebuilt component type")
    base, in_type, out_type = _PASSTHROUGH_PRIMITIVES[ctype]
    work = _FSM_WORK.format(node=node_name) if base == "FSM" else ""
    next_state = '            next_state="state_1",\n' if base == "Policy" else ""
    return f"""

class {_to_class_name(node_name)}(perceivo.primitives.{base}):
    async def run(self, input: perceivo.primitives.{in_type}) -> perceivo.primitives.{out_type}:
{work}        data = input.artifact.data if input.artifact else {{}}
        # The request_data is forwarded unchanged: the manifest declares it a passthrough.
        return perceivo.primitives.{out_type}(
{next_state}            artifact=perceivo.primitives.Artifact(
                type=perceivo.primitives.ArtifactType.JSON, data=data, mime_type="application/json",
            ),
            response_data=input.request_data,
        )
"""


def _to_class_name(name: str) -> str:
    """Convert a snake_case or kebab-case name to PascalCase."""
    return "".join(part.capitalize() for part in name.replace("-", "_").split("_"))
