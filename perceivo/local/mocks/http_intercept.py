"""Transport-level HTTP interception for local mock runs.

Some components call LLM providers (OpenAI, Anthropic, Google), Azure Content
Safety or other third-party APIs directly instead of through a
``perceivo.managed_service`` surface. While mocks are active, this module hooks
the **transport** layer, below every client method:

* ``HTTPTransport.handle_request`` (sync clients) and
  ``AsyncHTTPTransport.handle_async_request`` (async clients) of ``httpx`` and,
  when installed, ``httpx2`` (the fork anthropic 2.x is built on), and
* ``requests.adapters.HTTPAdapter.send``, when ``requests`` is installed.

Hooking the transport rather than ``AsyncClient.post`` matters: the anthropic and
openai SDKs build requests and call ``client.send``, so a method-level patch never
saw them. A client that reaches its host through an HTTP(S) proxy
still goes through one of these transports, so proxied requests are seen too.

Every attempt is recorded in the run's mock trace. Each request is resolved in
this order:

1. A host fixture from ``mocks.seed.http.hosts`` is served (any LLM mode).
2. While the LLM is mocked, LLM provider hosts get a canned response from the
   LLM mock: ``api.openai.com`` and ``*.openai.azure.com``, ``api.anthropic.com``,
   ``generativelanguage.googleapis.com``, and Content Safety on
   ``*.cognitiveservices.azure.com``. The completion is picked per call from the
   request's prompt by ``mocks.seed.llm.completions`` (see ``mocks/llm.py``); the
   trace records the rule as ``matched``. A chat call no rule matches, with no
   default set, gets HTTP 400 with an error naming the call, recorded with mode
   ``unmatched``. A rule's or the seed's ``vary`` applies here only when it is
   ``true``: provider hosts return the completion verbatim by default.
3. Anything else passes through to the real transport (recorded with mode
   ``real``), or, with ``mocks.seed.http.block_unmatched: true``, is refused with
   a connection error (recorded with mode ``blocked``).

Host fixtures (``mocks.seed.http.hosts``) are keyed by host name; a leading
``*.`` matches any subdomain. A host maps to one response or to a list of routes
tried in order, each optionally narrowed by ``method`` and a ``path`` prefix::

    mocks:
      seed:
        http:
          block_unmatched: true
          hosts:
            www.courtlistener.com:
              - path: /api/rest/v4/search/
                json: {count: 0, results: []}
            "*.example.org": {status: 404, text: not found}

A response takes ``status`` (default 200), and ``json`` or ``text`` for the
body, plus optional ``headers``. The patch is reference-counted, so it installs
once per run and restores cleanly.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

_orig_requests: Optional[Callable[..., Any]] = None
_requests_adapter: Any = None
_refcount = 0
_registry: Any = None


class NetworkBlocked(httpx.ConnectError):
    """Raised for a request no mock serves while ``block_unmatched`` is set."""


def _is_openai_host(host: str) -> bool:
    return host == "api.openai.com" or host.endswith(".openai.azure.com")


def _host_path(url: str) -> tuple[str, str]:
    parts = urlsplit(url.lower())
    return (parts.hostname or "").rstrip("."), parts.path


def _match(url: str) -> Optional[str]:
    """Return the LLM interception kind for *url*, or None when it is not an LLM host."""
    host, path = _host_path(url)
    if host.endswith(".cognitiveservices.azure.com") and path.startswith("/contentsafety/"):
        return "content_safety"
    if _is_openai_host(host) and path.endswith("/chat/completions"):
        return "openai_chat"
    if _is_openai_host(host) and path.endswith("/embeddings"):
        return "openai_embed"
    if host == "api.anthropic.com":
        return "anthropic"
    if host == "generativelanguage.googleapis.com":
        return "google"
    return None


def _completion() -> str:
    return _registry.llm._completion_text if _registry else "mock response"


def _embedding_inputs(payload: Any) -> list[str]:
    """Return the texts an OpenAI embeddings request asks for, one per vector.

    ``input`` is a string, a list of strings, or pre-tokenized input (a list of
    integers for one text, or a list of such lists). The mock answers with one
    vector per text, as the provider does.
    """
    raw = payload.get("input") if isinstance(payload, dict) else None
    if raw is None:
        return [""]
    if isinstance(raw, (list, tuple)):
        if raw and all(isinstance(item, int) for item in raw):
            return [str(raw)]
        return [item if isinstance(item, str) else str(item) for item in raw]
    return [str(raw)]


def _embedding_body(body: Optional[bytes]) -> dict[str, Any]:
    """The embeddings response for a request *body*, one vector per input text."""
    try:
        payload = json.loads(body) if body else None
    except ValueError:
        payload = None
    texts = _embedding_inputs(payload)
    if _registry is None:
        vectors = [[0.0] for _ in texts]
    else:
        dimensions = payload.get("dimensions") if isinstance(payload, dict) else None
        dim = int(dimensions) if dimensions else _registry.llm._embedding_dim
        vectors = [_registry.llm._vector(text, dim) for text in texts]
    return {
        "object": "list",
        "data": [
            {"object": "embedding", "embedding": vec, "index": i} for i, vec in enumerate(vectors)
        ],
        "model": "mock-embed",
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }


#: LLM interception kinds that carry a chat prompt and get a picked completion.
_CHAT_KINDS = ("openai_chat", "anthropic", "google")


def _choose(kind: str, body: Optional[bytes]) -> Any:
    """Pick the completion for one chat call. Raises MockLLMNoMatch when none applies."""
    from .llm import LLMChoice, prompt_from_body

    if _registry is None or kind not in _CHAT_KINDS:
        return LLMChoice(_completion(), "completion", vary=False)
    choice = _registry.llm.choose(prompt=prompt_from_body(body))
    # Provider hosts answer verbatim unless vary is set to true explicitly.
    explicit = _registry.seed_for("llm").get("vary") is True
    if choice.rule.startswith("completions["):
        rule = _registry.llm._rules[int(choice.rule[len("completions[") : -1])]
        explicit = rule.vary if rule.vary is not None else explicit
    if not explicit:
        return LLMChoice(choice.text, choice.rule, choice.task, choice.node, vary=False)
    return choice


def _no_match_body(kind: str, message: str) -> dict[str, Any]:
    if kind == "anthropic":
        return {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
    if kind == "google":
        return {"error": {"code": 400, "message": message, "status": "INVALID_ARGUMENT"}}
    return {"error": {"message": message, "type": "invalid_request_error", "code": "mock_no_match"}}


def _llm_body(kind: str, choice: Any = None) -> dict[str, Any]:
    if choice is not None:
        from .llm import MockLLM

        text = MockLLM.render(choice, None, None)
    else:
        text = _completion()
    if kind == "content_safety":
        return {"userPromptAnalysis": {"attackDetected": False}, "documentsAnalysis": []}
    if kind == "openai_chat":
        return {
            "id": "mock-openai",
            "object": "chat.completion",
            "created": 0,
            "model": "mock-model",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
    if kind == "anthropic":
        return {
            "id": "mock-anthropic",
            "type": "message",
            "role": "assistant",
            "model": "mock-model",
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 0, "output_tokens": 0},
        }
    if kind == "google":
        return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]}
    return {"result": text}  # pragma: no cover - defensive


# ── host fixtures ──────────────────────────────────────────────────────────


def _http_seed() -> dict[str, Any]:
    if _registry is None:
        return {}
    seed: dict[str, Any] = _registry.seed_for("http")
    return seed


def _host_matches(pattern: str, host: str) -> bool:
    pattern = str(pattern).lower().rstrip(".")
    if pattern.startswith("*."):
        return host.endswith(pattern[1:])
    return host == pattern


def _fixture(method: str, url: str) -> Optional[dict[str, Any]]:
    """Return the seeded response for (*method*, *url*), or None."""
    hosts = _http_seed().get("hosts") or {}
    if not isinstance(hosts, dict):
        return None
    host, path = _host_path(url)
    for pattern, spec in hosts.items():
        if not _host_matches(pattern, host):
            continue
        routes = spec if isinstance(spec, list) else [spec]
        for route in routes:
            if not isinstance(route, dict):
                continue
            want_method = route.get("method")
            if want_method and str(want_method).upper() != method.upper():
                continue
            prefix = route.get("path")
            if prefix and not path.startswith(str(prefix).lower()):
                continue
            return route
    return None


def _fixture_parts(route: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
    headers = {str(k): str(v) for k, v in (route.get("headers") or {}).items()}
    if "json" in route:
        content = json.dumps(route["json"]).encode("utf-8")
        headers.setdefault("content-type", "application/json")
    else:
        content = str(route.get("text") or "").encode("utf-8")
        headers.setdefault("content-type", "text/plain; charset=utf-8")
    return int(route.get("status") or 200), content, headers


# ── resolution (shared by every transport) ─────────────────────────────────


def _record(mode: str, method: str, url: str, served_by: str, **detail: Any) -> None:
    """Trace a request by method and host only: its query, userinfo and path can hold a secret."""
    if _registry is None:
        return
    host, _ = _host_path(url)
    if served_by.startswith("llm:"):
        # The LLM mock keeps its historical trace shape: service llm, http:<kind>.
        _registry.trace.record("llm", f"http:{served_by[4:]}", mode, host, method=method, **detail)
        return
    _registry.trace.record("http", f"{method.upper()} {host}", mode, "", served_by=served_by)


def _resolve(
    method: str, url: str, body: Optional[bytes] = None
) -> Optional[tuple[int, bytes, dict[str, str]]]:
    """Serve, block or pass *url* through. Returns a response to serve, or None to pass.

    *body* is the request body; an LLM chat call's prompt is read from it to pick
    the completion.

    Raises:
        NetworkBlocked: The request is unmatched and ``block_unmatched`` is set.
    """
    route = _fixture(method, url)
    if route is not None:
        _record("mock", method, url, "fixture")
        return _fixture_parts(route)
    kind = _match(url)
    if kind is not None and _registry is not None and _registry.is_mock("llm"):
        from .llm import MockLLMNoMatch

        headers = {"content-type": "application/json"}
        try:
            choice = _choose(kind, body)
        except MockLLMNoMatch as exc:
            _record("unmatched", method, url, f"llm:{kind}", matched=None, error=str(exc))
            return 400, json.dumps(_no_match_body(kind, str(exc))).encode("utf-8"), headers
        if kind in _CHAT_KINDS:
            detail = {"matched": choice.rule}
            if choice.task is not None:
                detail["task"] = choice.task
            _record("mock", method, url, f"llm:{kind}", **detail)
            return 200, json.dumps(_llm_body(kind, choice)).encode("utf-8"), headers
        _record("mock", method, url, f"llm:{kind}")
        answer = _embedding_body(body) if kind == "openai_embed" else _llm_body(kind)
        return 200, json.dumps(answer).encode("utf-8"), headers
    if _http_seed().get("block_unmatched"):
        _record("blocked", method, url, "none")
        host, _ = _host_path(url)
        raise NetworkBlocked(
            f"perceivo mock: network blocked ({method.upper()} {host}); no "
            "mocks.seed.http.hosts fixture serves it"
        )
    _record("real", method, url, "passthrough")
    return None


#: httpx-compatible client libraries whose transports are hooked when importable.
#: anthropic 2.x ships on ``httpx2``, a separate package with the same transport API.
_HTTPX_MODULES = ("httpx", "httpx2")


def _needs_body(request: Any) -> bool:
    """Only an LLM call's body is read: a chat prompt picks the completion, and an
    embeddings request's inputs set how many vectors it gets. It is never recorded."""
    return _match(str(request.url)) in (*_CHAT_KINDS, "openai_embed")


def _sync_body(request: Any) -> Optional[bytes]:
    if not _needs_body(request):
        return None
    try:
        return bytes(request.read())
    except Exception:  # an unreadable body just matches no prompt rule
        return None


async def _async_body(request: Any) -> Optional[bytes]:
    if not _needs_body(request):
        return None
    try:
        return bytes(await request.aread())
    except Exception:  # an unreadable body just matches no prompt rule
        return None


def _make_handlers(mod: Any) -> tuple[Callable[..., Any], Callable[..., Any]]:
    """Build the sync and async transport hooks for one httpx-compatible module."""

    def _respond(request: Any, parts: tuple[int, bytes, dict[str, str]]) -> Any:
        status, content, headers = parts
        return mod.Response(status, content=content, headers=headers, request=request)

    def _sync_handle(self: Any, request: Any) -> Any:
        try:
            parts = _resolve(request.method, str(request.url), _sync_body(request))
        except NetworkBlocked as exc:
            raise mod.ConnectError(str(exc), request=request) from None
        if parts is not None:
            return _respond(request, parts)
        return _originals[(mod.__name__, "HTTPTransport")](self, request)

    async def _async_handle(self: Any, request: Any) -> Any:
        try:
            parts = _resolve(request.method, str(request.url), await _async_body(request))
        except NetworkBlocked as exc:
            raise mod.ConnectError(str(exc), request=request) from None
        if parts is not None:
            return _respond(request, parts)
        return await _originals[(mod.__name__, "AsyncHTTPTransport")](self, request)

    return _sync_handle, _async_handle


_METHOD = {"HTTPTransport": "handle_request", "AsyncHTTPTransport": "handle_async_request"}
#: (module name, transport class name) -> the unpatched method.
_originals: dict[tuple[str, str], Callable[..., Any]] = {}
_patched: list[tuple[Any, str, Callable[..., Any]]] = []


def _requests_send(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
    import requests

    try:
        body = request.body if _needs_body(request) else None
        if isinstance(body, str):
            body = body.encode("utf-8")
        parts = _resolve(
            request.method or "GET", str(request.url), body if isinstance(body, bytes) else None
        )
    except NetworkBlocked as exc:
        raise requests.exceptions.ConnectionError(str(exc), request=request) from None
    if parts is None:
        assert _orig_requests is not None
        return _orig_requests(self, request, *args, **kwargs)
    status, content, headers = parts
    response = requests.Response()
    response.status_code = status
    response._content = content
    response.headers.update(headers)
    response.url = request.url
    response.request = request
    response.encoding = "utf-8"
    return response


def install(registry: Any) -> None:
    """Install the interception (reference-counted, idempotent)."""
    global _orig_requests, _requests_adapter, _refcount, _registry
    _registry = registry
    if _refcount == 0:
        import importlib

        for name in _HTTPX_MODULES:
            try:
                mod = importlib.import_module(name)
            except ImportError:
                continue
            sync_handle, async_handle = _make_handlers(mod)
            for cls_name, hook in (
                ("HTTPTransport", sync_handle),
                ("AsyncHTTPTransport", async_handle),
            ):
                cls = getattr(mod, cls_name, None)
                if cls is None:
                    continue
                method = _METHOD[cls_name]
                original = getattr(cls, method)
                _originals[(name, cls_name)] = original
                _patched.append((cls, method, original))
                setattr(cls, method, hook)
        try:
            from requests.adapters import HTTPAdapter
        except ImportError:
            _requests_adapter = None
        else:
            _requests_adapter = HTTPAdapter
            _orig_requests = HTTPAdapter.send
            HTTPAdapter.send = _requests_send  # type: ignore[method-assign, unused-ignore]
    _refcount += 1


def uninstall() -> None:
    """Remove the interception when the last holder releases it."""
    global _orig_requests, _requests_adapter, _refcount, _registry
    if _refcount == 0:
        return
    _refcount -= 1
    if _refcount:
        return
    for cls, method, original in reversed(_patched):
        setattr(cls, method, original)
    _patched.clear()
    _originals.clear()
    if _requests_adapter is not None and _orig_requests is not None:
        _requests_adapter.send = _orig_requests
    _orig_requests = _requests_adapter = None
    _registry = None
