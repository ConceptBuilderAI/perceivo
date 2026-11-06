"""perceivo.flow turns the engine's unwired-port ValueError into PortNotConnectedError."""

from __future__ import annotations

from typing import Any

import pytest

import perceivo
from perceivo._internal.context import _ExecutionContext


class _Ext:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def invoke_port(self, **_: Any) -> dict[str, Any]:
        raise self._exc

    async def invoke_port_parallel(self, **_: Any) -> dict[str, Any]:
        raise self._exc


@pytest.fixture
def ext(monkeypatch):
    def _install(exc: Exception) -> None:
        monkeypatch.setattr(_ExecutionContext, "get_ext", classmethod(lambda cls: _Ext(exc)))

    return _install


async def test_invoke_translates_engine_error(ext):
    engine = ValueError("No connection found for port state_3 on node node_2")
    ext(engine)
    with pytest.raises(perceivo.flow.PortNotConnectedError) as info:
        await perceivo.flow.invoke("state_3")
    assert (info.value.port_name, info.value.node_id) == ("state_3", "node_2")
    assert info.value.__cause__ is engine
    assert str(info.value) == str(engine)


async def test_invoke_parallel_translates_engine_error(ext):
    ext(ValueError("No connection found for port state_1 on node node_2"))
    with pytest.raises(perceivo.flow.PortNotConnectedError) as info:
        await perceivo.flow.invoke_parallel(["state_1", "state_2"])
    assert info.value.port_name == "state_1"


async def test_other_value_errors_propagate_unchanged(ext):
    other = ValueError("No connection found for port state_9 on node node_2")
    ext(other)
    # A different port's message is not this call's unwired port.
    with pytest.raises(ValueError) as info:
        await perceivo.flow.invoke("state_1")
    assert info.value is other
    assert not isinstance(info.value, perceivo.flow.PortNotConnectedError)


async def test_typed_error_passes_through(ext):
    typed = perceivo.flow.PortNotConnectedError("state_1", "n1")
    ext(typed)
    with pytest.raises(perceivo.flow.PortNotConnectedError) as info:
        await perceivo.flow.invoke("state_1")
    assert info.value is typed
