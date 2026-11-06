"""``validate_component``: decorator recognition, entry points, and the manifest
branches reached through them.

Split out of ``test_cov_validators_core.py``. The verdicts are the vendored
platform validator's (``perceivo/validator/_platform``): what the parser
recognises, what it rejects, and which check each recognition path reaches.
Where a test asserts only "no error", the verdict is left out on purpose: under
the full profile a warning (no ports, no conversation_log) still refuses.
"""

from __future__ import annotations

import textwrap

from perceivo.validator._component import validate_source

# Under the platform's "full" profile a warning refuses too: give fragments ports.
ONE_PORT = [{"name": "input", "port_type": "in"}]
FSM_PORTS = [*ONE_PORT, {"name": "policy", "port_type": "policy"}]


def _dedent_validate(script: str, ctype: str = "AGENT", **kwargs):
    if kwargs.get("manifest_yaml") is None:
        kwargs.setdefault("ports", FSM_PORTS if ctype == "FSM" else ONE_PORT)
    return validate_source(script=textwrap.dedent(script), component_type=ctype, **kwargs)


def test_component_direct_decorator_name_valid():
    # @agent (imported directly) recognized as a perceivo decorator.
    report = _dedent_validate(
        """
        from perceivo import agent
        @agent
        async def my_agent(inp):
            return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        """
    )
    assert not report.errors, [c.message for c in report.errors]


def test_component_decorator_call_form_is_not_an_entry_point():
    # The platform validator recognises ``@perceivo.agent``, not the call form
    # ``@perceivo.agent()``; the SDK reports what the platform reports.
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent()
        async def my_agent(inp):
            return None
        """
    )
    assert [(c.id, c.severity) for c in report.errors] == [("VAL-ENTRY-CLASS-001", "error")]


def test_component_entry_class_bare_name_is_refused():
    # ENTRY_CLASS = SomeName (an ast.Name, not a string constant). The platform's
    # validator accepts it; the published 1.0.0 refused it and the local runner
    # cannot load it, so the SDK keeps the refusal.
    report = _dedent_validate(
        """
        import perceivo
        class X(perceivo.primitives.Agent):
            async def run(self, inp):
                return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        ENTRY_CLASS = X
        """
    )
    assert [c.id for c in report.errors] == ["VAL-ENTRY-CLASS-001"]


def test_component_entry_class_instance_is_rejected():
    # ENTRY_CLASS = X(), the form 19 documented examples used: fails everywhere.
    report = _dedent_validate(
        """
        import perceivo
        class X(perceivo.primitives.Agent):
            async def run(self, inp):
                return None
        ENTRY_CLASS = X()
        """
    )
    assert not report.valid
    assert any("ENTRY_CLASS" in c.message for c in report.errors)


def test_component_entry_class_string_is_accepted():
    # The positive control: without it the two tests above would still pass if
    # the validator started rejecting every ENTRY_CLASS form.
    report = _dedent_validate(
        """
        import perceivo
        class X(perceivo.primitives.Agent):
            async def run(self, inp):
                return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        ENTRY_CLASS = "X"
        """
    )
    assert not report.errors, [c.message for c in report.errors]


def test_component_base_via_attribute_matches():
    # Base referenced as perceivo.primitives.Agent (ast.Attribute) resolves to "Agent".
    report = _dedent_validate(
        """
        import perceivo
        class X(perceivo.primitives.Agent):
            async def run(self, inp):
                return None
        ENTRY_CLASS = "X"
        """
    )
    assert not any(c.id.startswith("VAL-BASE") for c in report.warnings)


def test_component_manifest_extracts_ports_and_applies_rules():
    # manifest_yaml provided (no explicit ports) -> ports extracted -> rules run.
    # START with two OUT ports must produce a VAL-PORT-RULES violation.
    manifest = textwrap.dedent(
        """
        extension_type: START
        output_ports:
          - port_name: a
            port_type: out
            artifact_type_input: none
            artifact_type_output: none
          - port_name: b
            port_type: out
            artifact_type_input: none
            artifact_type_output: none
        """
    )
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.start
        async def s(inp):
            return None
        """,
        ctype="START",
        manifest_yaml=manifest,
    )
    assert "START requires 1 'out' ports; found 2." in [
        c.message for c in report.errors if c.id.startswith("VAL-PORT-RULES")
    ]


def test_component_explicit_ports_trigger_rules():
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent
        async def a(inp):
            return None
        """,
        ctype="AGENT",
        ports=[{"direction": "OUT", "port_type": "out", "key": "output"}],  # missing IN
    )
    messages = [c.message for c in report.errors if c.id.startswith("VAL-PORT-RULES")]
    assert "AGENT requires 1 'in' ports; found 0." in messages
    assert any(m.startswith("AGENT requires 0 'out' ports") for m in messages), messages


def test_component_manifest_checks_included():
    # A top-level flat ``ports:`` list is not a manifest form: MAN-PORTS.
    manifest = textwrap.dedent(
        """
        extension_type: AGENT
        ports:
          - base_schema: AgentIn
        """
    )
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent
        async def a(inp):
            return None
        """,
        ctype="AGENT",
        manifest_yaml=manifest,
    )
    assert any(c.id.startswith("MAN-PORTS") for c in report.checks)


def test_component_non_perceivo_decorators_are_skipped():
    # A function with non-perceivo decorators (attribute + plain name forms)
    # is not treated as an entry point; the class ENTRY_CLASS is used instead.
    # ``foo`` is never imported, which the platform reports as its own finding.
    report = _dedent_validate(
        """
        import perceivo
        @foo.bar
        @plaindeco
        def helper():
            return 1
        class X(perceivo.primitives.Agent):
            async def run(self, inp):
                return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        ENTRY_CLASS = "X"
        """,
        ctype="AGENT",
    )
    assert [c.id for c in report.errors] == ["VAL-UNDEFINED-MODULE-001"]
    imported = _dedent_validate(
        """
        import perceivo
        import foo
        @foo.bar
        @plaindeco
        def helper():
            return 1
        class X(perceivo.primitives.Agent):
            async def run(self, inp):
                return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        ENTRY_CLASS = "X"
        """,
        ctype="AGENT",
    )
    assert not imported.errors, [c.message for c in imported.errors]


def test_component_decorator_component_after_other_functions():
    # An earlier function with a non-perceivo decorator is walked before the
    # perceivo-decorated one (exercises the decorated-function search loop).
    report = _dedent_validate(
        """
        import perceivo
        @staticmethod
        def other():
            return 1
        @perceivo.agent
        async def a(inp):
            return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        """,
        ctype="AGENT",
    )
    assert not report.errors, [c.message for c in report.errors]


def test_component_entry_class_non_str_non_name_value():
    # ENTRY_CLASS that is neither a string constant nor a Name: no entry point.
    report = validate_source(script="ENTRY_CLASS = 123\n", component_type="AGENT")
    assert any(c.id.startswith("VAL-ENTRY") for c in report.errors)


def test_component_base_plain_name_matches():
    # Base referenced as a bare Name (Agent) resolves correctly -> no warning.
    report = _dedent_validate(
        """
        from perceivo.primitives import Agent
        class X(Agent):
            async def run(self, inp):
                return None
        ENTRY_CLASS = "X"
        """,
        ctype="AGENT",
    )
    assert not any(c.id.startswith("VAL-BASE") for c in report.warnings)


def test_component_base_subscript_is_ignored():
    # A subscripted base (Generic-style) is neither Name nor Attribute and is
    # skipped, while perceivo.primitives.Agent still satisfies the base check.
    report = _dedent_validate(
        """
        import perceivo
        class X(mixins[0], perceivo.primitives.Agent):
            async def run(self, inp):
                return None
        ENTRY_CLASS = "X"
        """,
        ctype="AGENT",
    )
    assert not any(c.id.startswith("VAL-BASE") for c in report.warnings)


def test_component_class_based_review_needs_the_review_base():
    # The REVIEW contract: the platform never executes a REVIEW script, so it
    # does not judge one. A class-based REVIEW draws no base-class or method
    # finding whether or not it inherits ``perceivo.primitives.Review``.
    report = _dedent_validate(
        """
        class R:
            async def run(self, inp):
                return perceivo.primitives.ReviewOutput(artifact=None, response_data={})
        ENTRY_CLASS = "R"
        """,
        ctype="REVIEW",
    )
    assert not any(c.id.startswith(("VAL-BASE", "VAL-METHOD")) for c in report.checks)
    assert any(c.id.startswith("VAL-REVIEW-SCRIPT") for c in report.checks)
    inherited = _dedent_validate(
        """
        import perceivo
        class R(perceivo.primitives.Review):
            async def run(self, inp):
                return perceivo.primitives.ReviewOutput(artifact=None, response_data={})
        ENTRY_CLASS = "R"
        """,
        ctype="REVIEW",
    )
    assert not any(c.id.startswith("VAL-BASE") for c in inherited.checks)


def test_component_manifest_and_explicit_ports_skips_extraction():
    # When explicit ports are supplied alongside a manifest, the manifest port
    # extraction branch is skipped but manifest checks still run.
    manifest = textwrap.dedent(
        """
        extension_type: AGENT
        input_ports:
          - port_name: input
            port_type: in
            artifact_type_input: none
            artifact_type_output: none
            response_data:
              answer:
                type: string
        """
    )
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent
        async def a(inp):
            return perceivo.primitives.AgentOutput(artifact=None, response_data={"answer": ""}, conversation_log=[])
        """,
        ctype="AGENT",
        manifest_yaml=manifest,
        ports=[{"direction": "IN", "port_type": "in", "key": "input"}],
    )
    assert not report.errors, [c.message for c in report.errors]


def test_component_manifest_ports_not_a_list_is_judged_not_crashed():
    """ports: not_a_list must not crash the reader; it must be *judged*.

    A top-level ``ports:`` key is not a manifest form, so the manifest draws
    MAN-PORTS; with no readable port rows the platform reports VAL-PORTS-001
    (no port definitions), and a manifest with no ports is refused by the port count
    as the platform's create step refuses it.
    """
    manifest = textwrap.dedent(
        """
        extension_type: AGENT
        ports: not_a_list
        """
    )
    report = _dedent_validate(
        """
        import perceivo
        @perceivo.agent
        async def a(inp):
            return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
        """,
        ctype="AGENT",
        manifest_yaml=manifest,
    )
    assert not report.valid
    assert [c.id for c in report.errors] == ["MAN-PORTS-001", "PORT-RULE-001"]
    assert "VAL-PORTS-001" in [c.id for c in report.warnings]
