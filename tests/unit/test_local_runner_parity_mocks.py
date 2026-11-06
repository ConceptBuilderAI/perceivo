"""The local runner matches the platform where seed assets depend on it: the mocks.

One embedding vector per input text, Milvus collections seeded before the run, the
packages a component's manifest declares, and a warning for an invoke slot the graph
never lists.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from perceivo.config import Config, MocksConfig
from perceivo.local.context import LocalExtensionManager
from perceivo.local.mocks import http_intercept
from perceivo.local.mocks.registry import MockRegistry
from perceivo.orchestration._builder._bundle_integrity import collect_additional_packages
from perceivo.types.errors import ConfigurationError
from perceivo.validator._orchestration._main import validate_graph

# --- embeddings: one vector per input text -----------------------------------

EMBED_URL = "https://api.openai.com/v1/embeddings"


async def _embed(**request: Any) -> dict[str, Any]:
    reg = MockRegistry(Config())
    reg.install_http()
    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(EMBED_URL, **request)
        return response.json()  # type: ignore[no-any-return]
    finally:
        reg.uninstall_http()
        assert http_intercept._refcount == 0


async def test_embedding_mock_returns_one_vector_per_text() -> None:
    body = await _embed(json={"model": "m", "input": ["a", "b", "c"]})
    assert [row["index"] for row in body["data"]] == [0, 1, 2]
    assert len({tuple(row["embedding"]) for row in body["data"]}) == 3


async def test_embedding_mock_reads_a_raw_json_body_and_dimensions() -> None:
    raw = json.dumps({"model": "m", "input": ["a", "b"], "dimensions": 5}).encode()
    body = await _embed(content=raw, headers={"content-type": "application/json"})
    assert len(body["data"]) == 2
    assert all(len(row["embedding"]) == 5 for row in body["data"])


async def test_embedding_mock_treats_a_string_as_one_text() -> None:
    body = await _embed(json={"model": "m", "input": "only one"})
    assert len(body["data"]) == 1


async def test_embedding_mock_treats_a_token_list_as_one_text() -> None:
    body = await _embed(json={"model": "m", "input": [1, 2, 3]})
    assert len(body["data"]) == 1


async def test_embedding_vectors_are_deterministic_per_text() -> None:
    first = await _embed(json={"input": ["x", "y"]})
    second = await _embed(json={"input": ["y"]})
    assert first["data"][1]["embedding"] == second["data"][0]["embedding"]


def _ext(seed: dict[str, Any] | None = None, **modes: str) -> LocalExtensionManager:
    return LocalExtensionManager(Config(mocks=MocksConfig(seed=seed or {}, modes=dict(modes))))


# --- Milvus: seeded collections ---------------------------------------------------


async def test_milvus_collections_seed_as_a_list_of_names() -> None:
    ext = _ext({"milvus": {"collections": ["general_knowledge", "sysops_knowledge"]}})
    milvus = await ext.get_milvus()
    assert await milvus.list_collections() == ["general_knowledge", "sysops_knowledge"]
    assert await milvus.has_collection("general_knowledge")


async def test_milvus_collections_seed_as_documents() -> None:
    seed = {
        "milvus": {
            "collections": {
                "docs": [{"text": "hello", "vector": [1.0, 0.0], "metadata": {"k": 1}}],
            }
        }
    }
    milvus = await _ext(seed).get_milvus()
    assert await milvus.list_collections() == ["docs"]
    assert milvus._collections["docs"][0]["id"] == "docs-0"
    assert milvus._collections["docs"][0]["text"] == "hello"


async def test_milvus_refuses_a_collections_seed_of_another_shape() -> None:
    with pytest.raises(ConfigurationError, match="list of names or map a name"):
        await _ext({"milvus": {"collections": "docs"}}).get_milvus()


@pytest.mark.parametrize(
    ("metric", "first", "second"), [("COSINE", 0.95, 0.94), ("L2", 0.05, 0.06)]
)
async def test_milvus_distance_ranks_by_the_collection_metric(
    metric: str, first: float, second: float
) -> None:
    milvus = await _ext().get_milvus()
    await milvus.create_collection("c", metric_type=metric)
    await milvus.insert("c", [[0.1], [0.2]])
    hits = (await milvus.search("c", [[0.1]], top_k=2))[0]
    assert [hit["distance"] for hit in hits] == [first, second]


async def test_milvus_defaults_to_no_collections() -> None:
    milvus = await _ext().get_milvus()
    assert await milvus.list_collections() == []


# --- additional packages declared in the component manifest ----------------------


def test_packages_declared_in_manifest_yaml_are_collected() -> None:
    data = {
        "orchestration": {"additional_packages": None},
        "components": {
            "a": {
                "additional_packages": None,
                "manifest_yaml": "additional_packages:\n  - anthropic\n",
            },
            "b": {"additional_packages": ["httpx"], "manifest_yaml": "name: b\n"},
            "c": {"manifest_yaml": ": not yaml : ["},
        },
    }
    assert collect_additional_packages(data) == ["anthropic", "httpx"]


# --- validator: an invoke slot the graph never lists -------------------------------


def _slot(key: str, port_type: str) -> dict[str, str]:
    return {"key": key, "port_type": port_type, "direction": "OUT"}


def _row(port_id: str, node_id: str, name: str, port_type: str, direction: str) -> dict[str, str]:
    return {
        "id": port_id,
        "node_id": node_id,
        "name": name,
        "port_type": port_type,
        "direction": direction,
    }


def _router(listed: tuple[str, ...]) -> dict[str, Any]:
    nodes = [
        {"id": "start", "component_type": "START"},
        {"id": "end", "component_type": "END"},
        {
            "id": "fsm",
            "name": "Router",
            "component_type": "FSM",
            "component_ports": [
                {"key": "input", "port_type": "in", "direction": "IN"},
                _slot("branch_1", "state"),
                _slot("branch_2", "state"),
                _slot("policy", "policy"),
            ],
        },
    ]
    ports = [
        _row("s_out", "start", "output", "out", "out"),
        _row("f_in", "fsm", "input", "in", "in"),
        _row("e_in", "end", "input", "in", "in"),
    ]
    for key in listed:
        ports.append(_row(f"f_{key}", "fsm", key, "policy" if key == "policy" else "state", "out"))
    edges = [{"source_port_id": "s_out", "target_port_id": "f_in", "kind": "MAINFLOW"}]
    return {"nodes": nodes, "ports": ports, "edges": edges}


def _slot_checks(graph: dict[str, Any]) -> list[Any]:
    report = validate_graph(**graph)
    return [c for c in report.checks if c.id.startswith("ORCH-UNLISTED-SLOT")]


def test_a_declared_slot_missing_from_the_graph_warns() -> None:
    checks = _slot_checks(_router(("branch_1",)))
    assert [c.severity for c in checks] == ["warning", "warning"]
    messages = " ".join(c.message for c in checks)
    assert "'branch_2'" in messages
    assert "'policy'" in messages
    assert "'branch_1'" not in messages


def test_listed_slots_do_not_warn() -> None:
    assert _slot_checks(_router(("branch_1", "branch_2", "policy"))) == []
