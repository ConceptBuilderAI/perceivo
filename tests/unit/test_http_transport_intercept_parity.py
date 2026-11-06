"""The mock HTTP hook sits at the transport, not on AsyncClient.post.

The anthropic and openai SDKs build a request and call ``client.send``; seedL saw
such a call reach a loopback proxy unlogged because only ``AsyncClient.post`` was
patched. These tests drive ``.send`` (the SDK-style path), a sync client, a
proxied client and host fixtures through the real httpx transports.
"""

import httpx
import pytest

from perceivo.config import Config, MocksConfig
from perceivo.local.mocks import http_intercept
from perceivo.local.mocks.registry import MockRegistry

FIXTURE_SEED = {
    "http": {
        "block_unmatched": True,
        "hosts": {
            "www.courtlistener.com": [
                {"path": "/api/rest/v4/search/", "json": {"count": 1, "results": [{"id": 7}]}},
            ],
            "*.example.org": {"status": 404, "text": "nope"},
        },
    }
}


def _registry(seed=None, **modes):
    return MockRegistry(Config(mocks=MocksConfig(seed=seed or {}, modes=modes)))


def _calls(reg):
    return [(c.service, c.operation, c.mode) for c in reg.trace.calls]


@pytest.fixture
def installed():
    regs = []

    def _install(reg):
        reg.install_http()
        regs.append(reg)
        return reg

    yield _install
    for reg in regs:
        reg.uninstall_http()
    assert http_intercept._refcount == 0


async def test_anthropic_style_send_is_served_and_logged(installed):
    reg = installed(_registry())
    async with httpx.AsyncClient() as client:
        request = client.build_request(
            "POST", "https://api.anthropic.com/v1/messages", json={"model": "x"}
        )
        response = await client.send(request)
    body = response.json()
    assert body["type"] == "message" and body["content"][0]["text"]
    assert _calls(reg) == [("llm", "http:anthropic", "mock")]


async def test_proxied_send_is_still_seen(installed, monkeypatch):
    """A client routed through an HTTP proxy uses a proxy-configured transport of
    the same class, so the hook sees the request before any socket opens."""
    reg = installed(_registry(FIXTURE_SEED))
    async with httpx.AsyncClient(proxy="http://127.0.0.1:9") as client:
        request = client.build_request("GET", "https://unknown.invalid/x")
        with pytest.raises(httpx.ConnectError, match="network blocked"):
            await client.send(request)
    assert _calls(reg) == [("http", "GET unknown.invalid", "blocked")]


def test_sync_client_and_host_fixtures(installed):
    reg = installed(_registry(FIXTURE_SEED))
    with httpx.Client() as client:
        hit = client.get("https://www.courtlistener.com/api/rest/v4/search/?q=a")
        missing = client.get("https://api.example.org/anything")
        with pytest.raises(httpx.ConnectError):
            client.get("https://www.courtlistener.com/other/path")
    assert hit.status_code == 200 and hit.json()["results"] == [{"id": 7}]
    assert missing.status_code == 404 and missing.text == "nope"
    assert [mode for _, _, mode in _calls(reg)] == ["mock", "mock", "blocked"]


def test_unmatched_passes_through_without_block_unmatched(installed, monkeypatch):
    """Without block_unmatched, an unmatched host reaches the real transport (recorded real)."""
    seen = []

    def _fake(self, request):
        seen.append(str(request.url))
        return httpx.Response(200, text="real", request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _fake)
    reg = installed(_registry())
    with httpx.Client() as client:
        assert client.get("https://example.com/x").text == "real"
    assert seen == ["https://example.com/x"]
    assert _calls(reg) == [("http", "GET example.com", "real")]


def test_llm_host_passes_through_when_llm_not_mocked_but_fixtures_seeded(installed, monkeypatch):
    def _fake(self, request):
        return httpx.Response(200, text="real", request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _fake)
    reg = installed(_registry({"http": {"hosts": {"x.test": {"json": {}}}}}, llm="byo-key"))
    with httpx.Client() as client:
        assert client.post("https://api.anthropic.com/v1/messages").text == "real"
    assert _calls(reg) == [("http", "POST api.anthropic.com", "real")]


def test_requests_adapter_is_hooked_when_installed(installed):
    requests = pytest.importorskip("requests")
    reg = installed(_registry(FIXTURE_SEED))
    response = requests.get("https://www.courtlistener.com/api/rest/v4/search/")
    assert response.json()["count"] == 1
    with pytest.raises(requests.exceptions.ConnectionError):
        requests.get("https://unknown.invalid/")
    assert [mode for _, _, mode in _calls(reg)] == ["mock", "blocked"]


def test_uninstall_restores_transports(installed):
    orig_sync = httpx.HTTPTransport.handle_request
    orig_async = httpx.AsyncHTTPTransport.handle_async_request
    reg = _registry()
    reg.install_http()
    assert httpx.HTTPTransport.handle_request is not orig_sync
    reg.uninstall_http()
    assert httpx.HTTPTransport.handle_request is orig_sync
    assert httpx.AsyncHTTPTransport.handle_async_request is orig_async


async def test_real_anthropic_sdk_through_a_proxy_is_served(installed, monkeypatch):
    """The exact seedL case: the anthropic SDK (built on httpx2 in 2.x) with
    HTTP(S)_PROXY pointing at a dead loopback port. It must be served by the mock,
    not fail with 'Connection error' after an unlogged proxy connect."""
    anthropic = pytest.importorskip("anthropic")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    reg = installed(_registry())
    client = anthropic.AsyncAnthropic(api_key="mock-key", max_retries=0)
    message = await client.messages.create(
        model="claude-mock", max_tokens=5, messages=[{"role": "user", "content": "hi"}]
    )
    assert message.content[0].text
    assert _calls(reg) == [("llm", "http:anthropic", "mock")]
