"""A component the platform's create step answers with a 400 does not pass ``validate``.

The platform's validate step warns about a manifest with no ports, does not count port
rows given with no manifest, and has no finding for a port on a SCORING or EVALUATOR or a
REVIEW port of direction OUT. Creating any of them is refused, and SDK 1.0.0 refused them
all, so the local answer stays a refusal.
"""

from __future__ import annotations

from typing import Any

import pytest

from perceivo.validator._component import validate_source

SCRIPT = """
import perceivo
@perceivo.agent
async def a(inp):
    return perceivo.primitives.AgentOutput(artifact=None, response_data={}, conversation_log=[])
"""
ONE_IN = """
extension_type: AGENT
input_ports:
  - key: in
"""
NO_PORTS = "extension_type: AGENT\n"


def _rule_errors(**kwargs: Any) -> list[str]:
    report = validate_source(script=SCRIPT, component_type="AGENT", **kwargs)
    return [c.message for c in report.errors if c.id.startswith("PORT-RULE")]


def _rule_errors_for(ctype: str, **kwargs: Any) -> list[str]:
    report = validate_source(script=SCRIPT, component_type=ctype, **kwargs)
    return [c.message for c in report.errors if c.id.startswith("PORT-RULE")]


def test_a_manifest_with_no_ports_is_refused() -> None:
    report = validate_source(script=SCRIPT, component_type="AGENT", manifest_yaml=NO_PORTS)
    assert not report.valid
    assert "AGENT requires 1 'in' ports; found 0." in _rule_errors(manifest_yaml=NO_PORTS)


def test_rows_with_no_manifest_are_counted() -> None:
    rows = [{"name": "o", "port_type": "out", "direction": "OUT"}]
    assert _rule_errors(ports=rows)


def test_good_rows_with_no_manifest_pass_the_count() -> None:
    assert _rule_errors(ports=[{"name": "i", "port_type": "in", "direction": "IN"}]) == []


def test_a_manifest_with_its_port_is_left_to_the_platform() -> None:
    assert _rule_errors(manifest_yaml=ONE_IN) == []


def test_no_manifest_and_no_rows_has_no_declaration_to_judge() -> None:
    assert _rule_errors() == []


@pytest.mark.parametrize("ctype", ["SCORING", "EVALUATOR", "scoring"])
@pytest.mark.parametrize("manifest", [None, "extension_type: X\n"])
def test_a_capability_extension_defines_no_port(ctype: str, manifest: str | None) -> None:
    rows = [{"name": "i", "port_type": "in", "direction": "IN"}]
    report = validate_source(
        script=SCRIPT, component_type=ctype, manifest_yaml=manifest, ports=rows
    )
    assert f"{ctype.upper()} components cannot define orchestration ports" in [
        c.message for c in report.errors
    ]


@pytest.mark.parametrize("ctype", ["SCORING", "EVALUATOR"])
def test_a_capability_extension_with_no_port_is_not_refused_for_it(ctype: str) -> None:
    assert _rule_errors_for(ctype, ports=[]) == []
    assert _rule_errors_for(ctype) == []


@pytest.mark.parametrize("direction", ["OUT", "out", "BOTH"])
@pytest.mark.parametrize("manifest", [None, "extension_type: REVIEW\n"])
def test_a_review_port_of_direction_out_is_refused(direction: str, manifest: str | None) -> None:
    rows = [{"name": "r", "port_type": "in", "direction": direction}]
    found = _rule_errors_for("REVIEW", manifest_yaml=manifest, ports=rows)
    assert any(m.startswith("REVIEW must have NO OUT port (found 1).") for m in found)


@pytest.mark.parametrize("row", [{"direction": "IN"}, {"direction": "in"}, {}])
def test_a_review_port_read_as_in_is_not_refused_for_direction(row: dict[str, str]) -> None:
    rows = [{"name": "r", "port_type": "in", **row}]
    found = _rule_errors_for("REVIEW", manifest_yaml="extension_type: REVIEW\n", ports=rows)
    assert found == []


@pytest.mark.parametrize("ctype", ["NOT_A_TYPE"])
def test_an_unknown_type_is_not_counted(ctype: str) -> None:
    report = validate_source(script=SCRIPT, component_type=ctype, manifest_yaml=NO_PORTS)
    assert not [c for c in report.errors if c.id.startswith("PORT-RULE")]
