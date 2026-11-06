"""Mock LLM adapter: canned, offline responses for ``perceivo.managed_service.ai``.

Returns the OpenAI Chat Completions shape the managed broker returns
(``choices[0].message.content`` and ``usage``), so components read a response
unchanged. Embeddings are deterministic, so vector-store round-trips are stable
across runs.

The completion comes from ``mocks.seed.llm``. One ``completion`` answers every
call. A ``completions`` list answers per call: each rule has a ``match`` and a
``completion``, the first rule whose match holds wins, and the top-level
``completion`` is the default. With rules and no default of your own, a call no
rule matches fails with :class:`MockLLMNoMatch` naming it; it never falls back
to a canned text silently::

    mocks:
      seed:
        llm:
          completions:
            - match: {task: predicate_extract}
              completion: '{"predicates": []}'
            - match: {prompt_regex: "fact[_ ]match"}
              completion: '{"matches": []}'
              vary: false
          completion: plain default text   # optional

A ``match`` holds when every key it gives holds: ``prompt_contains`` (a substring
of the prompt, case-sensitive), ``prompt_regex`` (``re.search`` over the prompt,
dot matching newlines) and ``task`` (equal to the ``task`` field of the
request_data of the node making the call). The prompt is the system prompt and
every message's text, joined by newlines.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Optional

from ...types.errors import ConfigurationError

# The shipped placeholder completion. With a ``completions`` list it is not a
# default: only a ``completion`` the project set itself is.
from .seed import _DEFAULT_LLM_COMPLETION

_MATCH_KEYS = ("prompt_contains", "prompt_regex", "task")

#: The node making the current call: ``{"node": name, "task": request_data["task"]}``.
_CALL_CONTEXT: ContextVar[Optional[dict[str, Any]]] = ContextVar(
    "perceivo_mock_llm_call_context", default=None
)


@contextmanager
def llm_call_context(node: str, request_data: Any) -> Iterator[None]:
    """Tell the LLM mock which node is calling, for ``match: {task: ...}``."""
    task = request_data.get("task") if isinstance(request_data, dict) else None
    token = _CALL_CONTEXT.set({"node": node, "task": task if isinstance(task, str) else None})
    try:
        yield
    finally:
        _CALL_CONTEXT.reset(token)


class MockLLMNoMatch(RuntimeError):
    """No ``mocks.seed.llm.completions`` rule matches a call and there is no default."""


@dataclass(frozen=True)
class LLMChoice:
    """The completion picked for one call, and which rule picked it."""

    text: str
    #: ``completions[i]`` or ``completion`` (the default).
    rule: str
    task: Optional[str] = None
    node: Optional[str] = None
    vary: bool = True


def prompt_text(messages: Optional[list[Any]] = None, system_prompt: Any = None) -> str:
    """Join a call's system prompt and message texts the way the matcher reads them."""
    parts: list[str] = []
    _collect_text(system_prompt, parts)
    for message in messages or []:
        # A message dict gives its text through content (OpenAI, Anthropic) or parts (Google).
        _collect_text(message, parts)
    return "\n".join(parts)


def _collect_text(value: Any, parts: list[str]) -> None:
    if value is None:
        return
    if isinstance(value, str):
        if value:
            parts.append(value)
    elif isinstance(value, list):
        for item in value:
            _collect_text(item, parts)
    elif isinstance(value, dict):
        # Content blocks: {"type": "text", "text": ...} (OpenAI, Anthropic), {"text": ...}
        # and {"parts": [...]} (Google).
        _collect_text(value.get("text"), parts)
        _collect_text(value.get("parts"), parts)
        _collect_text(value.get("content"), parts)


def prompt_from_body(body: Optional[bytes]) -> str:
    """The prompt text of an OpenAI, Anthropic or Google request body (empty if unreadable)."""
    if not body:
        return ""
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    messages = data.get("messages")
    if messages is None:
        messages = data.get("contents")
    system = data.get("system")
    if system is None:
        system = data.get("systemInstruction")
    return prompt_text(messages if isinstance(messages, list) else None, system)


@dataclass(frozen=True)
class _Rule:
    index: int
    prompt_contains: Optional[str]
    prompt_regex: Optional[re.Pattern[str]]
    task: Optional[str]
    completion: str
    vary: Optional[bool]

    def holds(self, prompt: str, task: Optional[str]) -> bool:
        if self.prompt_contains is not None and self.prompt_contains not in prompt:
            return False
        if self.prompt_regex is not None and not self.prompt_regex.search(prompt):
            return False
        return self.task is None or self.task == task


def _rules(seed: dict[str, Any]) -> list[_Rule]:
    raw = seed.get("completions")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigurationError("mocks.seed.llm.completions must be a list of rules")
    rules = []
    for i, entry in enumerate(raw):
        where = f"mocks.seed.llm.completions[{i}]"
        if not isinstance(entry, dict):
            raise ConfigurationError(f"{where} must be a mapping with match and completion")
        match = entry.get("match")
        if not isinstance(match, dict) or not match:
            raise ConfigurationError(f"{where}.match must be a non-empty mapping")
        unknown = sorted(set(match) - set(_MATCH_KEYS))
        if unknown:
            raise ConfigurationError(
                f"{where}.match has unknown key(s) {unknown}; use {list(_MATCH_KEYS)}"
            )
        for key in _MATCH_KEYS:
            if key in match and not isinstance(match[key], str):
                raise ConfigurationError(f"{where}.match.{key} must be a string")
        if not isinstance(entry.get("completion"), str):
            raise ConfigurationError(f"{where}.completion must be a string")
        vary = entry.get("vary")
        if vary is not None and not isinstance(vary, bool):
            raise ConfigurationError(f"{where}.vary must be true or false")
        regex = None
        if "prompt_regex" in match:
            try:
                regex = re.compile(match["prompt_regex"], re.DOTALL)
            except re.error as exc:
                raise ConfigurationError(f"{where}.match.prompt_regex: {exc}") from None
        rules.append(
            _Rule(
                index=i,
                prompt_contains=match.get("prompt_contains"),
                prompt_regex=regex,
                task=match.get("task"),
                completion=entry["completion"],
                vary=vary,
            )
        )
    return rules


class MockLLM:
    """Deterministic, offline stand-in for a managed LLM deployment."""

    def __init__(self, seed: dict[str, Any]):
        self._seed = seed or {}
        self._rules = _rules(self._seed)

    @property
    def _completion_text(self) -> str:
        return str(self._seed.get("completion") or "This is a mock LLM response.")

    def _default(self) -> Optional[str]:
        """The default completion, or None when rules are set and the project set none."""
        if not self._rules:
            return self._completion_text
        text = self._seed.get("completion")
        if not isinstance(text, str) or not text or text == _DEFAULT_LLM_COMPLETION:
            return None
        return text

    def choose(
        self,
        *,
        messages: Optional[list[Any]] = None,
        system_prompt: Any = None,
        prompt: Optional[str] = None,
    ) -> LLMChoice:
        """Pick the completion for one call: the first matching rule, else the default.

        Raises:
            MockLLMNoMatch: Rules are set, none matches, and there is no default.
        """
        context = _CALL_CONTEXT.get() or {}
        task, node = context.get("task"), context.get("node")
        text = prompt if prompt is not None else prompt_text(messages, system_prompt)
        default_vary = self._seed.get("vary") is not False
        for rule in self._rules:
            if rule.holds(text, task):
                vary = default_vary if rule.vary is None else rule.vary
                return LLMChoice(rule.completion, f"completions[{rule.index}]", task, node, vary)
        default = self._default()
        if default is None:
            snippet = " ".join(text.split())[:120]
            raise MockLLMNoMatch(
                "perceivo mock: no mocks.seed.llm.completions rule matches this LLM call "
                f"(node={node!r}, task={task!r}, prompt starts {snippet!r}) and no default "
                "mocks.seed.llm.completion is set"
            )
        return LLMChoice(default, "completion", task, node, default_vary)

    def _completion_for(
        self, messages: Optional[list[dict[str, Any]]], model: Optional[str]
    ) -> str:
        """Return the canned completion, made deterministically distinct per call.

        A fixed string would collapse multi-agent deliberations to a single
        proposal (no consensus signal to test). Appending a short, stable variant
        marker derived from the model + last user message keeps distinct callers
        distinct while staying deterministic and offline. Set
        ``mocks.seed.llm.vary`` (or a rule's ``vary``) to false to return the raw
        completion verbatim.
        """
        return self.render(self.choose(messages=messages), messages, model)

    @staticmethod
    def render(
        choice: LLMChoice,
        messages: Optional[list[dict[str, Any]]],
        model: Optional[str],
    ) -> str:
        """The text a managed ``invoke`` returns for *choice*, with its variant marker."""
        if not choice.vary:
            return choice.text
        last = ""
        for message in reversed(messages or []):
            content = message.get("content")
            if content:
                last = str(content)
                break
        marker = hashlib.sha256(f"{model}|{last}".encode()).hexdigest()[:6]
        return f"{choice.text} [variant {marker}]"

    @property
    def _embedding_dim(self) -> int:
        try:
            return int(self._seed.get("embedding_dim", 8)) or 8
        except (TypeError, ValueError):
            return 8

    async def invoke(
        self,
        *,
        model: Optional[str] = None,
        messages: Optional[list[dict[str, Any]]] = None,
        system_prompt: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **_: Any,
    ) -> dict[str, Any]:
        """Return an OpenAI-shaped completion for the given chat messages."""
        choice = self.choose(messages=messages, system_prompt=system_prompt)
        return self.response(choice, messages, model)

    def response(
        self,
        choice: LLMChoice,
        messages: Optional[list[dict[str, Any]]] = None,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        """The OpenAI-shaped body for *choice*."""
        content = self.render(choice, messages, model)
        prompt_tokens = sum(len(str(m.get("content", "")).split()) for m in (messages or []))
        completion_tokens = len(content.split())
        return {
            "id": "mock-llm-completion",
            "model": model or "mock-model",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }

    async def embed(
        self,
        *,
        model: Optional[str] = None,
        texts: Optional[list[str]] = None,
        dimensions: Optional[int] = None,
        **_: Any,
    ) -> dict[str, Any]:
        """Return deterministic embedding vectors, one per input text."""
        dim = int(dimensions) if dimensions else self._embedding_dim
        vectors = [self._vector(text, dim) for text in (texts or [])]
        return {"embeddings": vectors}

    async def list_models(self) -> list[dict[str, Any]]:
        return [
            {
                "model_name": "mock-model",
                "display_name": "Perceivo Local Mock Model",
                "provider": "mock",
                "local": True,
            }
        ]

    @staticmethod
    def _vector(text: str, dim: int) -> list[float]:
        """Hash *text* into a stable pseudo-embedding of length *dim*."""
        digest = hashlib.sha256(str(text).encode("utf-8")).digest()
        # Repeat the digest to reach the requested dimension; scale to [0, 1).
        raw = (digest * ((dim // len(digest)) + 1))[:dim]
        return [b / 255.0 for b in raw]
