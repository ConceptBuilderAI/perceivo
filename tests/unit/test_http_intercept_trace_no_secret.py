"""A traced request names its method and host; nothing else in the URL reaches the trace.

The trace prints on ``perceivo run`` and goes into ``--json``, so a key in a query, in
userinfo or in a webhook path must not reach it, whichever way the request resolves.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from perceivo.local.mocks import http_intercept
from perceivo.local.mocks.http_intercept import NetworkBlocked
from perceivo.local.mocks.trace import MockTrace

_CANARY = "c4naryV4lue"
_URLS = [
    f"https://example.test/hook?key={_CANARY}",
    f"https://user:{_CANARY}@example.test/hook",
    f"https://{_CANARY}@example.test/hook",
    f"https://example.test/bot{_CANARY}/send",
]
_LLM_PATH = "/v1/chat/completions"


def _llm_urls() -> list[str]:
    host = "api.openai.com"
    return [
        f"https://{host}{_LLM_PATH}?key={_CANARY}",
        f"https://user:{_CANARY}@{host}{_LLM_PATH}",
    ]


@pytest.fixture
def installed(monkeypatch):
    def install(http: dict, llm_mock: bool = False) -> SimpleNamespace:
        registry = SimpleNamespace(
            trace=MockTrace(),
            is_mock=lambda service: llm_mock and service == "llm",
            seed_for=lambda service: http if service == "http" else {},
        )
        monkeypatch.setattr(http_intercept, "_registry", registry)
        return registry

    return install


def _only(registry: SimpleNamespace):
    (call,) = registry.trace.calls
    assert _CANARY.lower() not in json.dumps(call.to_dict()).lower()
    return call


@pytest.mark.parametrize("url", _URLS)
def test_a_real_request_traces_its_method_and_host_only(installed, url):
    registry = installed({})
    assert http_intercept._resolve("GET", url) is None
    call = _only(registry)
    assert (call.operation, call.mode, call.summary) == ("GET example.test", "real", "")


@pytest.mark.parametrize("url", _URLS)
def test_a_blocked_request_traces_its_method_and_host_only(installed, url):
    registry = installed({"block_unmatched": True})
    with pytest.raises(NetworkBlocked) as blocked:
        http_intercept._resolve("POST", url)
    assert _CANARY not in str(blocked.value)
    call = _only(registry)
    assert (call.operation, call.mode, call.summary) == ("POST example.test", "blocked", "")


@pytest.mark.parametrize("url", _URLS)
def test_a_fixture_request_traces_its_method_and_host_only(installed, url):
    registry = installed({"hosts": {"example.test": {"status": 200, "text": "ok"}}})
    assert http_intercept._resolve("GET", url)[0] == 200
    call = _only(registry)
    assert (call.operation, call.mode, call.summary) == ("GET example.test", "mock", "")


@pytest.mark.parametrize("url", _llm_urls())
def test_a_mocked_llm_request_traces_its_host_only(installed, monkeypatch, url):
    registry = installed({}, llm_mock=True)
    monkeypatch.setattr(http_intercept, "_llm_body", lambda kind, choice=None: {})
    monkeypatch.setattr(
        http_intercept, "_choose", lambda kind, body: SimpleNamespace(rule="r", task=None)
    )
    assert http_intercept._resolve("POST", url, b"{}")[0] == 200
    call = _only(registry)
    assert call.service == "llm"
    assert call.summary == "api.openai.com"
