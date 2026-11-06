"""Component dispatch for the standalone orchestration runner."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from ..types.artifact import Artifact
from ._component_kinds import COMPONENT_KIND_TYPES, execute_component_kind
from .types import ExecutionResult

logger = logging.getLogger("perceivo.runner")


async def run_setup_hook(instance: Any, name: str) -> None:
    """Call the instance's async ``setup`` if it has one; a failure only warns.

    A child it reaches that cannot be read is refused as anywhere else in the run.
    """
    from ._nested import UnreadableChildError

    setup_hook = getattr(instance, "setup", None)
    if asyncio.iscoroutinefunction(setup_hook):
        try:
            await setup_hook()
        except UnreadableChildError:
            raise
        except Exception as exc:
            logger.warning("Setup failed for %s: %s", name, exc)


# Reason used when an END declares failure but supplies none; matches the
# platform's ``error_message`` for the same case.
END_FAILURE_DEFAULT_REASON = "END component reported failure"

# VAL-AGENT-LOG: the same id and wording the component validator reports. An AGENT
# returns ``conversation_log`` on every return path; an empty string is valid.
VAL_AGENT_LOG_MESSAGE = (
    "An AGENT must return conversation_log on every return path "
    '(AgentOutput(..., conversation_log=...)); an empty string "" is allowed.'
)


def agent_log_error(out: Any) -> Optional[str]:
    """The VAL-AGENT-LOG error for an AGENT output without a log, else ``None``.

    The log is missing when the output has no ``conversation_log`` (attribute or
    mapping key) or it is ``None``. ``""`` is a log.
    """
    if isinstance(out, dict):
        log = out.get("conversation_log")
    else:
        log = getattr(out, "conversation_log", None)
    if log is None:
        return f"VAL-AGENT-LOG: {VAL_AGENT_LOG_MESSAGE}"
    return None


def _end_result(out: Any) -> ExecutionResult:
    """Translate an ``EndOutput`` into a run outcome the way the engine does.

    The platform reads ``failed`` / ``failure_reason`` off the END node and
    records the run as FAILED while keeping the output END returned.
    """
    failed = bool(getattr(out, "failed", False))
    reason = getattr(out, "failure_reason", None) or END_FAILURE_DEFAULT_REASON
    return ExecutionResult(
        # ``success`` means the node dispatched without raising. An END's failure
        # outcome is carried in ``terminal_failed``.
        success=True,
        artifact=getattr(out, "artifact", None),
        response_data=getattr(out, "response_data", {}),
        artifacts=getattr(out, "artifacts", None) or {},
        error=reason if failed else None,
        terminal_failed=failed,
        # Separate from ``error`` so a declared failure is distinguishable from a raise.
        terminal_failure_reason=reason if failed else None,
    )


async def execute_component(
    instance: Any,
    component_type: str,
    artifact: Optional[Artifact],
    request_data: dict[str, Any],
    artifacts: Optional[dict[str, Any]] = None,
    *,
    input_model_path_allowed: bool = False,
    configured_model_path: Any = None,
) -> ExecutionResult:
    """Call the appropriate method on a component instance.

    ``artifacts`` is the run's named artifacts. Each input except a REVIEW
    node's gets its own copy, as the engine passes ``dict(self._artifacts)``, so
    a component that changes ``input.artifacts`` does not change the run's. A
    REVIEW node's input gets an empty ``artifacts``.

    ``input_model_path_allowed`` is for a direct single-component run only;
    ``configured_model_path`` is the bundle path from a graph node's config.
    """
    from ..types.inputs import (
        AdapterInput,
        AgentInput,
        EndInput,
        FsmInput,
        PolicyInput,
        ReviewInput,
        StartInput,
        ToolInput,
    )

    try:
        ctype = component_type.upper().strip()

        if ctype in COMPONENT_KIND_TYPES:
            # The engine refuses a node of these types, so no engine result says what
            # one leaves the run holding. Locally the node passes the run's artifact
            # and artifacts through unchanged, so a graph holding one still runs.
            result = await execute_component_kind(
                instance,
                ctype,
                request_data,
                input_model_path_allowed=input_model_path_allowed,
                configured_model_path=configured_model_path,
            )
            result.artifact = artifact
            result.artifacts = dict(artifacts or {})
            return result

        if ctype == "REVIEW":
            return await _execute_review(
                instance, artifact, request_data, ReviewInput, dict(artifacts or {})
            )

        inp: Any
        if ctype == "START":
            inp = StartInput(
                artifact=artifact,
                request_data=request_data,
                artifacts=dict(artifacts or {}),
            )
            out = (
                await instance.start(inp)
                if hasattr(instance, "start")
                else await instance._start(inp)
            )
            return ExecutionResult(
                success=True,
                artifact=getattr(out, "artifact", None),
                response_data=getattr(out, "response_data", {}),
                artifacts=getattr(out, "artifacts", None) or {},
            )

        elif ctype == "END":
            inp = EndInput(
                artifact=artifact,
                response_data=request_data,
                artifacts=dict(artifacts or {}),
            )
            out = await instance.end(inp) if hasattr(instance, "end") else await instance._end(inp)
            return _end_result(out)

        elif ctype == "AGENT":
            inp = AgentInput(
                artifact=artifact,
                request_data=request_data,
                artifacts=dict(artifacts or {}),
            )
            out = await instance.run(inp)
            log_error = agent_log_error(out)
            if log_error is not None:
                return ExecutionResult(success=False, error=log_error)
            return ExecutionResult(
                success=True,
                artifact=getattr(out, "artifact", None),
                response_data=getattr(out, "response_data", {}),
                artifacts=getattr(out, "artifacts", {}),
                conversation_log=getattr(out, "conversation_log", None),
            )

        elif ctype == "TOOL":
            inp = ToolInput(
                artifact=artifact,
                request_data=request_data,
                artifacts=dict(artifacts or {}),
            )
            out = await instance.run(inp)
            return ExecutionResult(
                success=True,
                artifact=getattr(out, "artifact", None),
                response_data=getattr(out, "response_data", {}),
                artifacts=getattr(out, "artifacts", None) or {},
            )

        elif ctype in ("FSM", "POLICY", "ADAPTER"):
            input_class = {
                "FSM": FsmInput,
                "POLICY": PolicyInput,
                "ADAPTER": AdapterInput,
            }[ctype]

            inp = input_class(
                artifact=artifact,
                request_data=request_data,
                artifacts=dict(artifacts or {}),
            )
            out = await instance.run(inp)
            return ExecutionResult(
                success=True,
                artifact=getattr(out, "artifact", None),
                response_data=getattr(out, "response_data", {}),
                artifacts=getattr(out, "artifacts", None) or {},
            )

        else:
            return ExecutionResult(
                success=False,
                error=f"Unsupported component type: {component_type}",
            )

    except Exception as exc:
        # Imported here: _nested imports this module.
        from ._nested import UnreadableChildError

        if isinstance(exc, UnreadableChildError):
            # A child reached through a port is refused like one on the mainflow.
            raise
        logger.exception("Component execution error")
        return ExecutionResult(success=False, error=str(exc))


async def _execute_review(
    instance: Any,
    artifact: Optional[Artifact],
    request_data: dict[str, Any],
    review_input_cls: Any,
    artifacts: dict[str, Any],
) -> ExecutionResult:
    """A REVIEW dispatched on its own: the review lifecycle, no script.

    The platform never executes a REVIEW script, so the
    instance is not called. The response is the review's (``_review``): the
    survey's answer keys for pause/stop, or the three continue keys. With no
    manifest in reach the survey is empty. The input ``artifact`` and the run's
    ``artifacts`` are returned unchanged, as the engine's REVIEW handler returns them.
    """
    from ._review import handle_review

    del instance, review_input_cls
    manifest = None
    result = handle_review("review", "review", manifest, {}, request_data)
    return ExecutionResult(
        success=True,
        artifact=artifact,
        response_data=result.response_data,
        artifacts=artifacts,
    )


def apply_result_artifacts(store: dict[str, Any], result: dict[str, Any]) -> None:
    """Replace ``store`` with what a node's ``result`` leaves the run holding.

    As the engine applies a result: the node's named artifacts, else its artifact
    as ``"main"``, else nothing when it returned no artifact. A result without an
    ``artifact`` key leaves the store as it is. ``store`` is changed in place
    because the run shares it by reference.
    """
    if result.get("artifacts"):
        replacement = dict(result["artifacts"])
    elif result.get("artifact"):
        replacement = {"main": result["artifact"]}
    elif "artifact" in result:
        replacement = {}
    else:
        return
    store.clear()
    store.update(replacement)
