"""The local runner serves ``perceivo.capabilities``, as the published 1.0.0 did.

Restored from 9e71ff0a, the commit PyPI 1.0.0 carries and dev never received. Without
it the public functions raise ``AttributeError`` on ``LocalExtensionManager``.
"""

from __future__ import annotations

from typing import Any

import pytest

import perceivo
from perceivo._internal.context import _ExecutionContext
from perceivo.config import Config, MocksConfig
from perceivo.local._modes import allowed_modes
from perceivo.local.context import LocalExtensionManager
from perceivo.types.errors import ConfigurationError, NotFoundError

CAP_SEED = {
    "capabilities": {
        "items": [
            {"id": "cap-b", "name": "Bravo"},
            {"id": "cap-a", "name": "Alpha", "organization_id": "org-1"},
        ],
        "graphs": {
            "cap-a": [
                {
                    "graph_id": "g-1",
                    "entries": [{"orchestration_id": "o-1"}],
                    "summary": {"runs": 1},
                }
            ]
        },
    }
}


def _ext(seed: dict[str, Any] | None = None, **modes: str) -> LocalExtensionManager:
    return LocalExtensionManager(Config(mocks=MocksConfig(seed=seed or {}, modes=dict(modes))))


async def test_local_manager_serves_seeded_capabilities() -> None:
    ext = _ext(CAP_SEED)
    caps = await ext.list_capabilities()
    assert [c["name"] for c in caps] == ["Alpha", "Bravo"]
    assert caps[1]["organization_id"] == "mock-organization"
    refs = await ext.list_execution_graphs("cap-a")
    assert [r["graph_id"] for r in refs] == ["g-1"]
    graph = await ext.get_execution_graph(graph_id="g-1", capability_id="cap-a")
    assert graph is not None and graph["entries"] == [{"orchestration_id": "o-1"}]
    assert await ext.get_execution_graph(graph_id="nope", capability_id="cap-a") is None
    assert await ext.list_execution_graphs("cap-b") == []


async def test_public_capabilities_client_runs_against_the_local_manager() -> None:
    _ExecutionContext.set_ext(_ext(CAP_SEED))
    try:
        caps = await perceivo.capabilities.list()
        assert [c.id for c in caps] == ["cap-a", "cap-b"]
        refs = await perceivo.capabilities.graphs("cap-a")
        assert refs[0].blob_path.endswith("g-1.json")
        graph = await perceivo.capabilities.graph("g-1", capability_id="cap-a")
        assert graph.graph_type == "full_run"
        assert graph.summary == {"runs": 1}
        with pytest.raises(NotFoundError):
            await perceivo.capabilities.graph("missing", capability_id="cap-a")
    finally:
        _ExecutionContext.clear()


async def test_unseeded_capabilities_are_empty() -> None:
    ext = _ext()
    assert await ext.list_capabilities() == []
    assert await ext.list_execution_graphs("anything") == []


async def test_disabled_capabilities_raise_a_configuration_error() -> None:
    ext = _ext(capabilities="disabled")
    with pytest.raises(ConfigurationError, match="capabilities"):
        await ext.list_capabilities()


async def test_public_functions_are_empty_on_an_unseeded_organization() -> None:
    _ExecutionContext.set_ext(_ext())
    try:
        assert await perceivo.capabilities.list() == []
        assert await perceivo.capabilities.graphs("anything") == []
    finally:
        _ExecutionContext.clear()


async def test_reads_are_recorded_in_the_trace() -> None:
    ext = _ext(CAP_SEED)
    await ext.list_capabilities()
    await ext.list_execution_graphs("cap-a")
    await ext.get_execution_graph(graph_id="g-1", capability_id="cap-a")
    assert [c.service for c in ext._mocks.trace.calls] == ["capabilities"] * 3


def test_there_is_no_local_backend_to_select() -> None:
    assert allowed_modes("capabilities") == ("mock", "disabled")
