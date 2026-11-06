"""Per-call LLM mock completions: ``mocks.seed.llm.completions`` rules.

The first rule whose match holds answers the call; the top-level ``completion`` is
the default. With rules and no default of the project's own, a call no rule
matches fails with an error naming it and is traced as ``unmatched``. It never
falls back to a canned text silently. The single ``completion`` form keeps working.
"""

from __future__ import annotations

import json

import httpx
import pytest

from perceivo.config import Config, MocksConfig
from perceivo.local.context import LocalExtensionManager
from perceivo.local.mocks import MockLLM, MockRegistry, http_intercept
from perceivo.local.mocks.llm import MockLLMNoMatch, llm_call_context, prompt_from_body
from perceivo.types.errors import ConfigurationError

_RULES = [
    {"match": {"task": "predicate_extract"}, "completion": '{"predicates": []}'},
    {"match": {"prompt_regex": r"fact[_ ]match\b"}, "completion": '{"matches": []}'},
    {"match": {"prompt_contains": "Summarise"}, "completion": "summary"},
]


def _llm(**seed):
    return MockLLM({"completions": _RULES, "vary": False, **seed})


def _user(text):
    return [{"role": "user", "content": text}]


def test_match_by_substring():
    choice = _llm().choose(messages=_user("Summarise the holding."))
    assert (choice.text, choice.rule) == ("summary", "completions[2]")


def test_substring_match_is_case_sensitive():
    with pytest.raises(MockLLMNoMatch):
        _llm().choose(messages=_user("summarise the holding."))


def test_match_by_regex_over_system_prompt_and_messages():
    choice = _llm().choose(system_prompt="You do batch\nfact match work.", messages=_user("go"))
    assert choice.rule == "completions[1]"
    assert choice.text == '{"matches": []}'


def test_match_by_the_calling_nodes_task():
    with llm_call_context("Position Tool", {"task": "predicate_extract", "context": {}}):
        choice = _llm().choose(messages=_user("anything at all"))
    assert (choice.rule, choice.task, choice.node) == (
        "completions[0]",
        "predicate_extract",
        "Position Tool",
    )
    # Outside that node, the task rule no longer applies.
    with pytest.raises(MockLLMNoMatch):
        _llm().choose(messages=_user("anything at all"))


def test_default_answers_what_no_rule_matches():
    choice = _llm(completion="fallback").choose(messages=_user("unrelated"))
    assert (choice.text, choice.rule) == ("fallback", "completion")


def test_no_match_and_no_default_fails_naming_the_call():
    with (
        llm_call_context("Writer", {"task": "narrative"}),
        pytest.raises(MockLLMNoMatch) as err,
    ):
        _llm().choose(messages=_user("Write the narrative section"))
    message = str(err.value)
    assert "node='Writer'" in message and "task='narrative'" in message
    assert "Write the narrative section" in message


def test_first_matching_rule_wins():
    rules = [
        {"match": {"prompt_contains": "fact"}, "completion": "first"},
        {"match": {"prompt_contains": "fact match"}, "completion": "second"},
    ]
    llm = MockLLM({"completions": rules, "vary": False})
    assert llm.choose(messages=_user("batch fact match")).text == "first"
    llm = MockLLM({"completions": list(reversed(rules)), "vary": False})
    assert llm.choose(messages=_user("batch fact match")).text == "second"


def test_every_key_of_a_match_must_hold():
    rules = [{"match": {"task": "gate_extract", "prompt_contains": "gate"}, "completion": "g"}]
    llm = MockLLM({"completions": rules, "completion": "d", "vary": False})
    with llm_call_context("n", {"task": "gate_extract"}):
        assert llm.choose(messages=_user("no keyword")).text == "d"
        assert llm.choose(messages=_user("the gate list")).text == "g"


def test_single_completion_form_still_works():
    llm = MockLLM({"completion": "base", "vary": False})
    assert llm.choose(messages=_user("x")).text == "base"
    assert llm._completion_for(_user("x"), "m") == "base"


def test_shipped_default_is_not_a_default_once_rules_are_set():
    # The merged seed always carries the shipped placeholder; with rules it must not
    # answer an unmatched call.
    reg = MockRegistry(Config(mocks=MocksConfig(seed={"llm": {"completions": _RULES}})))
    assert reg.seed_for("llm").get("completion")
    with pytest.raises(MockLLMNoMatch):
        reg.llm.choose(messages=_user("unrelated"))


def test_a_rule_can_set_its_own_vary():
    rules = [{"match": {"prompt_contains": "x"}, "completion": "c", "vary": True}]
    llm = MockLLM({"completions": rules, "vary": False})
    assert llm._completion_for(_user("x"), "m").startswith("c [variant ")


@pytest.mark.parametrize(
    "completions",
    [
        "not a list",
        ["not a mapping"],
        [{"match": {}, "completion": "c"}],
        [{"match": {"prompt": "x"}, "completion": "c"}],
        [{"match": {"task": 3}, "completion": "c"}],
        [{"match": {"task": "t"}}],
        [{"match": {"prompt_regex": "("}, "completion": "c"}],
        [{"match": {"task": "t"}, "completion": "c", "vary": "no"}],
    ],
)
def test_a_malformed_rule_is_a_configuration_error(completions):
    with pytest.raises(ConfigurationError):
        MockLLM({"completions": completions})


@pytest.mark.parametrize(
    "body,expected",
    [
        ({"system": "sys", "messages": [{"role": "user", "content": "hi"}]}, "sys\nhi"),
        (
            {"messages": [{"role": "user", "content": [{"type": "text", "text": "blocks"}]}]},
            "blocks",
        ),
        ({"contents": [{"parts": [{"text": "gem"}]}]}, "gem"),
    ],
)
def test_prompt_is_read_from_each_provider_body(body, expected):
    assert prompt_from_body(json.dumps(body).encode()) == expected


async def test_managed_invoke_traces_the_matched_rule():
    cfg = Config(mocks=MocksConfig(seed={"llm": {"completions": _RULES, "vary": False}}))
    ext = LocalExtensionManager(cfg)
    with llm_call_context("Tool", {"task": "predicate_extract"}):
        reply = await ext.invoke_ai_foundry(model="m", messages=_user("x"))
    assert reply["choices"][0]["message"]["content"] == '{"predicates": []}'
    call = ext._mocks.trace.calls[-1]
    assert (call.mode, call.detail["matched"], call.detail["task"]) == (
        "mock",
        "completions[0]",
        "predicate_extract",
    )


async def test_managed_invoke_with_no_match_raises_and_traces_unmatched():
    ext = LocalExtensionManager(Config(mocks=MocksConfig(seed={"llm": {"completions": _RULES}})))
    with pytest.raises(MockLLMNoMatch):
        await ext.invoke_ai_foundry(model="m", messages=_user("unrelated"))
    call = ext._mocks.trace.calls[-1]
    assert call.mode == "unmatched" and call.detail["matched"] is None


async def test_provider_host_call_is_matched_by_its_request_prompt():
    reg = MockRegistry(Config(mocks=MocksConfig(seed={"llm": {"completions": _RULES}})))
    reg.install_http()
    try:
        async with httpx.AsyncClient() as client:
            ok = await client.post(
                "https://api.anthropic.com/v1/messages",
                json={
                    "system": "batch fact_match",
                    "messages": [{"role": "user", "content": "go"}],
                },
            )
            miss = await client.post(
                "https://api.openai.com/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "unrelated"}]},
            )
        # Verbatim on provider hosts: no variant marker unless vary is true.
        assert ok.json()["content"][0]["text"] == '{"matches": []}'
        assert miss.status_code == 400
        assert "no mocks.seed.llm.completions rule matches" in miss.json()["error"]["message"]
    finally:
        reg.uninstall_http()
    assert http_intercept._refcount == 0
    modes = [(c.mode, c.detail.get("matched")) for c in reg.trace.calls]
    assert modes == [("mock", "completions[1]"), ("unmatched", None)]


def test_sync_provider_host_call_is_matched_too():
    rules = [{"match": {"prompt_contains": "sync"}, "completion": "s"}]
    reg = MockRegistry(Config(mocks=MocksConfig(seed={"llm": {"completions": rules}})))
    reg.install_http()
    try:
        with httpx.Client() as client:
            reply = client.post(
                "https://api.openai.com/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "a sync call"}]},
            )
        assert reply.json()["choices"][0]["message"]["content"] == "s"
    finally:
        reg.uninstall_http()
