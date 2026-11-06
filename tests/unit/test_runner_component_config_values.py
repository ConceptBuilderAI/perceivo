"""Platform template nodes carry their parameter values on
``component_config.input_parameters.values``.

The runner takes those as the node's defaults and lets the node's own
``config.input_parameters.values`` override them key by key.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from perceivo.runner._configuration import configure_ext_from_shell


def _ext() -> MagicMock:
    ext = MagicMock()
    ext.get_node_env.return_value = {"values": {}, "declarations": {}}
    return ext


def _shell(config=None, component_config=None) -> SimpleNamespace:
    return SimpleNamespace(
        name="node",
        manifest_path=None,
        config=config or {},
        component_config=component_config or {},
    )


def test_component_config_values_reach_the_node_env():
    ext = _ext()
    shell = _shell(
        component_config={"input_parameters": {"values": {"branches": "[]", "default_branch": ""}}}
    )
    configure_ext_from_shell(ext, shell)
    _, kwargs = ext.set_node_env.call_args
    assert kwargs["values"] == {"branches": "[]", "default_branch": ""}


def test_node_config_values_override_component_config_values():
    ext = _ext()
    shell = _shell(
        config={"input_parameters": {"values": {"default_branch": "branch_2"}}},
        component_config={"input_parameters": {"values": {"branches": "[]", "default_branch": ""}}},
    )
    configure_ext_from_shell(ext, shell)
    _, kwargs = ext.set_node_env.call_args
    assert kwargs["values"] == {"branches": "[]", "default_branch": "branch_2"}


def test_no_values_anywhere_sets_nothing():
    ext = _ext()
    configure_ext_from_shell(ext, _shell(component_config={"detected_endpoints": []}))
    ext.set_node_env.assert_not_called()


def test_a_shell_without_component_config_still_configures():
    ext = _ext()
    shell = SimpleNamespace(
        name="node", manifest_path=None, config={"input_parameters": {"values": {"k": 1}}}
    )
    configure_ext_from_shell(ext, shell)
    _, kwargs = ext.set_node_env.call_args
    assert kwargs["values"] == {"k": 1}


def test_a_non_mapping_component_config_is_refused():
    with pytest.raises(ValueError, match="Component config for node must be a mapping"):
        configure_ext_from_shell(_ext(), _shell(component_config=["not", "a", "mapping"]))


def test_the_compiler_carries_component_config_onto_the_shell(tmp_path):
    import perceivo.templates
    from perceivo.runner.compiler import compile_project

    written = perceivo.templates.use("conditional-router", into=str(tmp_path))
    plan = compile_project(str(written))
    routers = [s for s in plan.shells_by_id.values() if s.component_type == "FSM"]
    assert routers
    values = routers[0].component_config["input_parameters"]["values"]
    assert "branches" in values and "default_branch" in values
