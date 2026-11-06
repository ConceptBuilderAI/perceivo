"""``validate_component``: what the vendored platform validator refuses.

Unknown types, empty or unparsable scripts, a missing or wrong entry point, the
wrong base class or a sync entry, and the input sanitising in front of them.
Split out of ``test_cov_validator_component.py``, which keeps the recognition
paths; the helper and the port fixtures are shared from there.
"""

from __future__ import annotations

from perceivo.validator._component import validate_source
from tests.unit.test_cov_validator_component import _dedent_validate


def test_component_unknown_type_errors():
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent
        async def a(inp):
            return None
        """,
        ctype="MYSTERY",
    )
    assert [c.id for c in report.errors] == ["VAL-COMPONENT-TYPE-001"]
    assert report.errors[0].message == "Unsupported component type 'MYSTERY'."


def test_component_unknown_type_with_ports_is_one_finding():
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent
        async def a(inp):
            return None
        """,
        ctype="MYSTERY",
        ports=[{"direction": "IN"}],
    )
    assert [c.id for c in report.errors] == ["VAL-COMPONENT-TYPE-001"]


def test_component_empty_script_non_review_errors():
    report = validate_source(script="", component_type="AGENT")
    assert not report.valid
    assert any(c.id.startswith("VAL-SCRIPT") for c in report.errors)


def test_component_empty_script_review_ok():
    # The REVIEW contract: no script is fine; only the VAL-REVIEW-* checks judge it.
    report = validate_source(script="   \n  ", component_type="REVIEW")
    assert not any(c.id.startswith(("VAL-SCRIPT", "VAL-ENTRY")) for c in report.checks)
    assert report.errors and all(c.id.startswith("VAL-REVIEW-") for c in report.errors)


def test_component_syntax_error_errors():
    report = validate_source(script="def f(:\n    pass\n", component_type="AGENT")
    assert not report.valid
    assert any(c.id.startswith("VAL-SYNTAX") for c in report.errors)


def test_component_no_entry_point_errors():
    report = validate_source(script="x = 1\n", component_type="AGENT")
    assert any(c.id.startswith("VAL-ENTRY") for c in report.errors)


def test_component_entry_class_not_found_errors():
    report = validate_source(script="ENTRY_CLASS = 'Ghost'\n", component_type="AGENT")
    assert any(c.id.startswith("VAL-ENTRY") for c in report.errors)


def test_component_missing_required_method_errors():
    report = _dedent_validate(
        """
        import perceivo
        class X(perceivo.primitives.Agent):
            pass
        ENTRY_CLASS = "X"
        """,
        ctype="AGENT",
    )
    assert any(c.id.startswith("VAL-METHOD") for c in report.errors)


def test_component_wrong_base_is_an_error():
    # The platform validator refuses a class that does not inherit its base.
    report = _dedent_validate(
        """
        class X:
            async def run(self, inp):
                return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        ENTRY_CLASS = "X"
        """,
        ctype="AGENT",
    )
    assert [c.id for c in report.errors] == ["VAL-BASE-001"]


def test_component_sync_decorator_errors():
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent
        def a(inp):
            return None
        """,
        ctype="AGENT",
    )
    assert [c.message for c in report.errors if c.id == "VAL-DECORATOR-001"] == [
        "@perceivo.agent requires an async function."
    ]


def test_component_layer_is_refused_with_its_replacement():
    report = _dedent_validate(
        """
        import perceivo
        class MyLayer(perceivo.primitives.FSM):
            async def run(self, inp):
                await perceivo.flow.invoke(port_name="policy", request_data={})
                return perceivo.primitives.FsmOutput(artifact=None, response_data={})
        ENTRY_CLASS = "MyLayer"
        """,
        ctype="LAYER",
    )
    refusal = [c for c in report.errors if c.id == "VAL-COMPONENT-TYPE-001"]
    assert [c.message for c in refusal] == ["Unsupported component type 'LAYER'."]
    assert "use 'FSM'" in (refusal[0].suggestion or "")


def test_component_sanitizes_bom_and_crlf():
    # BOM and CRLF do not break the parse: the platform reaches the return
    # checks, which are the only findings for a body of ``...`` (no return, so
    # no AgentOutput carrying a conversation_log either).
    script = (
        "﻿ENTRY_CLASS = 'X'\r\nimport perceivo\r\n"
        "class X(perceivo.primitives.Agent):\r\n    async def run(self, i): ...\r\n"
    )
    report = validate_source(script=script, component_type="AGENT")
    assert [c.id for c in report.errors] == ["VAL-RETURN-001", "VAL-AGENT-LOG-001"]
    assert not any(c.id.startswith(("VAL-SYNTAX", "VAL-ENTRY")) for c in report.checks)


def test_component_decorator_without_function_still_ok():
    # An async decorated function skips VAL-ASYNC and reaches the end (valid).
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.tool
        async def t(inp):
            return perceivo.primitives.ToolOutput(artifact=None, response_data={})
        """,
        ctype="TOOL",
    )
    assert not report.errors, [c.message for c in report.errors]
