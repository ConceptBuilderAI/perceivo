"""An ADAPTER always runs Pass-through, on the chain or off it, and has exactly one port."""

from __future__ import annotations

import pytest

from perceivo.orchestration._builder._modes import PortModeError, checked_mode
from perceivo.validator._port_modes import ALLOWED_MODES, DEFAULT_MODE, derive_modes
from perceivo.validator._port_rules import validate_port_rules


def test_an_adapter_allows_only_pass_through() -> None:
    assert ALLOWED_MODES["ADAPTER"] == ("pass_through",)
    assert DEFAULT_MODE["ADAPTER"] == "pass_through"


def test_an_adapter_off_the_chain_derives_pass_through() -> None:
    modes = derive_modes("a", {"a": "end"}, {"a": "AGENT", "d": "ADAPTER", "end": "END"}, {})
    assert modes["d"] == "pass_through"


def test_placing_an_adapter_in_respond_is_refused() -> None:
    with pytest.raises(PortModeError) as raised:
        checked_mode("ADAPTER", "respond")
    assert raised.value.code == "VAL-PORT-MODE-003"
    assert "ADAPTER can only run in Pass-through mode." in str(raised.value)


def test_an_adapter_is_exactly_its_one_in_port() -> None:
    assert validate_port_rules("ADAPTER", [{"port_type": "in"}]) == []
    findings = validate_port_rules("ADAPTER", [{"port_type": "in"}, {"port_type": "custom"}])
    assert [c.message for c in findings] == ["ADAPTER must have exactly 1 port, its IN (found 2)"]
