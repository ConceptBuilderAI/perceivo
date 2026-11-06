"""Every prebuilt scaffold the SDK writes passes the SDK's own validator.

A scaffold that draws an error from ``perceivo validate`` is a defect in the
generator, not in the user's project.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from perceivo.orchestration._builder._prebuilt import _write_prebuilt
from perceivo.validator import validate_component

PREBUILT_TYPES = ("AGENT", "TOOL", "FSM", "POLICY", "ADAPTER")


@pytest.mark.parametrize("ctype", PREBUILT_TYPES)
def test_every_prebuilt_type_validates_with_no_errors(ctype: str, tmp_path: Path) -> None:
    _write_prebuilt(tmp_path, "probe_node", "probe", ctype)
    report = validate_component(tmp_path)
    assert [(c.id, c.message) for c in report.errors] == []
    assert report.valid


def test_an_agent_with_tool_ports_validates_with_no_errors(tmp_path: Path) -> None:
    _write_prebuilt(
        tmp_path, "probe_node", "tool_pipeline", "AGENT", tool_ports=("search", "fetch")
    )
    report = validate_component(tmp_path)
    assert [(c.id, c.message) for c in report.errors] == []


@pytest.mark.parametrize("ctype", ["START", "END", "REVIEW", "EVALUATOR", "LAYER"])
def test_a_type_with_no_prebuilt_body_is_refused(ctype: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a prebuilt component type"):
        _write_prebuilt(tmp_path, "probe_node", "probe", ctype)
    assert not list(tmp_path.iterdir())
