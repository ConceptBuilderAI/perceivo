"""T5: Component validator (validate_component)."""

from __future__ import annotations

import textwrap

from perceivo.validator._component import validate_source

# The platform saves a component under the "full" profile, where a warning also
# refuses it. A script validated on its own has no manifest, so it is given one
# input port; without it every fragment here would carry VAL-PORTS-001.
ONE_PORT = [{"name": "input", "port_type": "in"}]
FSM_PORTS = [*ONE_PORT, {"name": "policy", "port_type": "policy"}]


def _default_ports(ctype: str) -> list[dict[str, str]]:
    return FSM_PORTS if ctype == "FSM" else ONE_PORT


def _validate(script: str, ctype: str = "AGENT", manifest_yaml: str | None = None):
    return validate_source(
        script=textwrap.dedent(script),
        component_type=ctype,
        manifest_yaml=manifest_yaml,
        ports=_default_ports(ctype) if manifest_yaml is None else None,
    )


def test_decorator_async_function_is_valid():
    report = _validate("""
        import perceivo
        @perceivo.agent
        async def my_agent(input):
            return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
    """)
    # No error. Under the platform's full profile a warning (no ports, no
    # conversation_log) still refuses, so the verdict is not asserted here.
    assert not report.errors, [c.message for c in report.errors]


def test_decorator_on_sync_function_errors():
    report = _validate("""
        import perceivo
        @perceivo.agent
        def my_agent(input):
            return None
    """)
    assert not report.valid
    assert any(c.id == "VAL-DECORATOR-001" for c in report.errors)


def test_unknown_component_type_errors():
    report = _validate(
        "ENTRY_CLASS = 'X'\nclass X(perceivo.primitives.Agent):\n    async def run(self, i): ...\n",
        ctype="MYSTERY",
    )
    assert [c.id for c in report.errors] == ["VAL-COMPONENT-TYPE-001"]


def test_layer_is_refused_with_no_alias():
    report = _validate(
        """
        ENTRY_CLASS = "MyLayer"
        import perceivo
        class MyLayer(perceivo.primitives.FSM):
            async def run(self, input):
                await perceivo.flow.invoke(port_name="policy", request_data={})
                return perceivo.primitives.FsmOutput(artifact=None, response_data={})
    """,
        ctype="LAYER",
    )
    assert not report.valid
    assert "Unsupported component type 'LAYER'." in [c.message for c in report.errors]


def test_empty_script_errors_for_non_review():
    report = _validate("", ctype="AGENT")
    assert not report.valid
    assert any(c.id.startswith("VAL-SCRIPT") for c in report.errors)


def test_empty_script_ok_for_review():
    # The REVIEW contract: a REVIEW needs no script; the manifest is the whole
    # contract, so with no manifest only the VAL-REVIEW-* checks refuse.
    report = _validate("", ctype="REVIEW")
    assert not any(c.id.startswith(("VAL-SCRIPT", "VAL-ENTRY")) for c in report.checks)
    assert report.errors and all(c.id.startswith("VAL-REVIEW-") for c in report.errors)


def test_syntax_error_blocks_remaining_checks():
    report = _validate("def f(:\n  pass\n", ctype="AGENT")
    assert not report.valid
    assert any(c.id.startswith("VAL-SYNTAX") for c in report.errors)


def test_missing_entry_point_errors():
    report = _validate("x = 1\n", ctype="AGENT")
    assert any(c.id.startswith("VAL-ENTRY") for c in report.errors)


def test_entry_class_not_defined_errors():
    report = _validate("ENTRY_CLASS = 'Ghost'\n", ctype="AGENT")
    assert any(c.id.startswith("VAL-ENTRY") for c in report.errors)


def test_class_missing_required_run_method_errors():
    report = _validate(
        """
        ENTRY_CLASS = "X"
        import perceivo
        class X(perceivo.primitives.Agent):
            pass
    """,
        ctype="AGENT",
    )
    assert any(c.id.startswith("VAL-METHOD") for c in report.errors)


def test_class_with_wrong_base_is_an_error():
    report = _validate(
        """
        ENTRY_CLASS = "X"
        class X:
            async def run(self, input):
                return None
    """,
        ctype="AGENT",
    )
    # The platform validator refuses a class without its type's base.
    assert "VAL-BASE-001" in [c.id for c in report.errors]


def test_sanitizes_bom_and_crlf():
    script = (
        "﻿ENTRY_CLASS = 'X'\r\nimport perceivo\r\nclass X(perceivo.primitives.Agent):\r\n"
        "    async def run(self, i):\r\n"
        "        return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])\r\n"
    )
    report = validate_source(script=script, component_type="AGENT", ports=ONE_PORT)
    assert report.valid, [c.message for c in report.errors]


def test_report_to_dict_has_summary():
    report = _validate("x = 1\n", ctype="AGENT")
    d = report.to_dict()
    assert "summary" in d
    assert d["summary"]["errors"] >= 1
    assert "checks" in d
