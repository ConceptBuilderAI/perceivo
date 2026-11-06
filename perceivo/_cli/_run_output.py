"""perceivo run: the result it reports, as JSON or for a human."""

import json

import click


def _result_dict(result) -> dict:
    """Serialize an ExecutionResult to a JSON-friendly dict."""
    artifact = None
    if result.artifact is not None:
        artifact = {"type": getattr(result.artifact.type, "value", str(result.artifact.type))}
        data = getattr(result.artifact, "data", None)
        if isinstance(data, (dict, list, str, int, float, bool)) or data is None:
            artifact["data"] = data
    return {
        "success": result.success,
        "status": "PASS" if result.success else "FAIL",
        "error": result.error,
        "artifact": artifact,
        "response_data": result.response_data,
        "trace": [t.to_dict() if hasattr(t, "to_dict") else t for t in result.trace],
        "mock_calls": result.mock_calls,
        "mock_call_count": _mocked(result.mock_calls),
        "real_call_count": _real(result.mock_calls),
        "blocked_call_count": _blocked(result.mock_calls),
        # LLM calls no mocks.seed.llm.completions rule matched (and no default): each
        # failed with a clear error, even if the component swallowed it.
        "unmatched_llm_call_count": _unmatched(result.mock_calls),
        "missing_packages": list(getattr(result, "missing_packages", []) or []),
        "unresolved_secrets": list(getattr(result, "unresolved_secrets", []) or []),
        # An END's own outcome: EndOutput(failed=True) completes the run (success
        # stays at platform parity) but records that the run reported failure.
        "terminal_failed": bool(getattr(result, "terminal_failed", False)),
        "terminal_failure_reason": getattr(result, "terminal_failure_reason", None),
        # Nodes whose response_data carries an ``error`` key. The platform gives the
        # key no meaning, so success is unchanged; this only surfaces it.
        "response_error": bool(_error_key_nodes(result)),
        "response_error_nodes": _error_key_nodes(result),
        # completed / failed / pending_review, and the reviews.
        "run_status": getattr(result, "status", None),
        "run_id": getattr(result, "run_id", None),
        "reviews": list(getattr(result, "reviews", []) or []),
        "checkpoint_path": getattr(result, "checkpoint_path", None),
    }


#: Stands for the run's final response_data in ``response_error_nodes``.
RESULT_NODE = "(result)"


def _error_key_nodes(result) -> list[str]:
    """Nodes whose response_data has a truthy ``error``, then RESULT_NODE for the result's own.

    ``{"error": None}`` (or ``""``, ``{}``, ``[]``) is a component's success shape
    and is not an error; :func:`_falsy_error_nodes` lists those for an INFO line.
    """
    from ..runner.types import has_response_error

    nodes = []
    for entry in getattr(result, "trace", None) or []:
        item = entry.to_dict() if hasattr(entry, "to_dict") else entry
        if isinstance(item, dict) and item.get("response_error"):
            nodes.append(str(item.get("node")))
    if has_response_error(getattr(result, "response_data", None)):
        nodes.append(RESULT_NODE)
    return nodes


def _falsy_error_nodes(result) -> list[str]:
    """Nodes (and RESULT_NODE) with an ``error`` key whose value is falsy: no error."""
    nodes = []
    for entry in getattr(result, "trace", None) or []:
        item = entry.to_dict() if hasattr(entry, "to_dict") else entry
        if (
            isinstance(item, dict)
            and "error" in (item.get("output_keys") or [])
            and not item.get("response_error")
        ):
            nodes.append(str(item.get("node")))
    data = getattr(result, "response_data", None)
    if isinstance(data, dict) and "error" in data and not data.get("error"):
        nodes.append(RESULT_NODE)
    return nodes


def _warn_response_errors(result) -> None:
    """Say on stderr which nodes returned an ``error`` key, without failing the run."""
    falsy = _falsy_error_nodes(result)
    if falsy:
        click.echo(
            "INFO: response_data has an empty 'error' value (not an error) from: "
            + ", ".join(falsy),
            err=True,
        )
    nodes = _error_key_nodes(result)
    if nodes:
        click.echo(
            "WARNING: response_data has a non-empty 'error' value from: "
            + ", ".join(nodes)
            + ". The platform does not treat this as a failure, so the result is unchanged.",
            err=True,
        )


def _mocked(calls) -> int:
    """How many recorded platform calls were served by a mock."""
    return sum(1 for call in calls if call.get("mode") == "mock")


def _blocked(calls) -> int:
    """How many outbound calls the network guard refused (``mocks.seed.http.block_unmatched``)."""
    return sum(1 for call in calls if call.get("mode") == "blocked")


def _unmatched(calls) -> int:
    """How many LLM calls no ``mocks.seed.llm.completions`` rule matched, with no default."""
    return sum(1 for call in calls if call.get("mode") == "unmatched")


def _real(calls) -> int:
    """How many calls actually left the process: not mocked, blocked or unmatched."""
    return len(calls) - _mocked(calls) - _blocked(calls) - _unmatched(calls)


def _warn_unmatched_llm_calls(result) -> None:
    """Say on stderr which LLM calls matched no completions rule; a component may swallow them."""
    calls = [c for c in (result.mock_calls or []) if c.get("mode") == "unmatched"]
    if not calls:
        return
    click.echo(
        f"WARNING: {len(calls)} LLM call(s) matched no mocks.seed.llm.completions rule "
        "and no default completion is set; each failed:",
        err=True,
    )
    for call in calls[:10]:
        click.echo(
            f"  {(call.get('detail') or {}).get('error', call.get('summary', ''))}", err=True
        )


def _emit(result, as_json: bool) -> None:
    _warn_response_errors(result)
    _warn_unmatched_llm_calls(result)
    from .import_cmd import warn_unresolved_secrets

    warn_unresolved_secrets(list(getattr(result, "unresolved_secrets", []) or []))
    if as_json:
        click.echo(json.dumps(_result_dict(result), indent=2, default=str))
    else:
        _print_human(result)


def _print_call(call: dict, indent: str) -> None:
    click.echo(
        f"{indent}mock: {call['service']}.{call['operation']} "
        f"[{call['mode']}] {call.get('summary', '')}".rstrip()
    )


def _print_trace(result) -> None:
    """Print the execution trace with the mocks that served each platform call.

    An orchestration run reports per node. A component run has no nodes, since the
    component is the whole run, so its calls print as one flat list rather
    than going unreported.
    """
    if not result.trace:
        if result.mock_calls:
            click.echo("Execution trace:")
            for call in result.mock_calls:
                _print_call(call, "  ")
            click.echo("")
        return
    click.echo("Execution trace:")
    for entry in result.trace:
        item = entry.to_dict() if hasattr(entry, "to_dict") else entry
        marker = {"ok": "+", "failed": "x", "skipped": "-", "pending_review": "~"}.get(
            item["status"], "?"
        )
        click.echo(f"  [{marker}] {item['node']} ({item['component_type']})")
        for call in item.get("mocks", []):
            _print_call(call, "        ")
        if item.get("error"):
            click.echo(f"        error: {item['error']}")
    click.echo("")


def _print_artifact_and_data(result) -> None:
    if result.artifact is not None:
        click.echo(f"\nArtifact type: {result.artifact.type}")
        data = result.artifact.data
        if isinstance(data, (dict, list)):
            click.echo(f"Artifact data:\n{json.dumps(data, indent=2, default=str)}")
        elif data is not None:
            click.echo(f"Artifact data: {data}")
    if result.response_data:
        click.echo(f"\nResponse data:\n{json.dumps(result.response_data, indent=2, default=str)}")


def _print_missing_packages(result) -> None:
    """Say which declared additional_packages this interpreter does not have."""
    from .._internal.packages import missing_packages_warning

    missing = list(getattr(result, "missing_packages", []) or [])
    if missing:
        click.echo(
            "WARNING: " + missing_packages_warning(missing, where="This orchestration"),
            err=True,
        )


def _print_reviews(result) -> None:
    """One line per review the run created: node, mode, status and reviewer."""
    reviews = list(getattr(result, "reviews", []) or [])
    if not reviews:
        return
    click.echo("Reviews:")
    for review in reviews:
        click.echo(
            f"  {review.get('node')}: {review.get('review_mode')} -> {review.get('status')}"
            f" (reviewer: {_reviewer_label(review.get('reviewer'))},"
            f" id {review.get('review_request_id')})"
        )
    click.echo("")


def _reviewer_label(reviewer) -> str:
    """The recorded reviewer in a few words: the user, group or role it names."""
    if not isinstance(reviewer, dict):
        return str(reviewer)
    for key in ("assignee_user_sub", "assignee_group_id", "assignee_role"):
        if reviewer.get(key):
            return str(reviewer[key])
    return str(reviewer.get("assignment_type") or "unassigned")


def _print_human(result) -> None:
    """Print a human-readable run result with a per-node execution trace."""
    _print_missing_packages(result)
    _print_trace(result)
    _print_reviews(result)
    if getattr(result, "status", None) == "pending_review":
        click.echo("RESULT: PENDING_REVIEW")
        if getattr(result, "checkpoint_path", None):
            click.echo(f"Checkpoint: {result.checkpoint_path}")
        click.echo(f"Resume with: perceivo run --resume {result.run_id}")
        _print_artifact_and_data(result)
        return
    if result.success:
        mocked = _mocked(result.mock_calls)
        real = _real(result.mock_calls)
        blocked = _blocked(result.mock_calls)
        served = f"{mocked} mock call(s) served"
        if real:
            served += f", {real} real call(s) made"
        if blocked:
            served += f", {blocked} call(s) blocked"
        unmatched = _unmatched(result.mock_calls)
        if unmatched:
            served += f", {unmatched} LLM call(s) unmatched"
        click.echo(f"RESULT: PASS  ({served})")
        _print_artifact_and_data(result)
    else:
        click.echo(f"RESULT: FAIL\nReason: {result.error}")
