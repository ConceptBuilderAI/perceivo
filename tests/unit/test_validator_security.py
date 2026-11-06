"""What ``perceivo validate`` refuses for security: the published 1.0.0 lists and cases.

The nine cases of the 1.0.0 test file are kept here, judged through
:func:`validate_source`, the path ``perceivo validate component`` takes. Three
findings changed name or weight when the vendored platform rules replaced the SDK's
own, and each case says so. No refusal became a pass.
"""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from perceivo._cli import main
from perceivo.validator._component import is_sdk_only, validate_source
from perceivo.validator._published_refusals import published_refusals
from perceivo.validator._report import ValidationCheck


def _security(script: str) -> list[ValidationCheck]:
    report = validate_source(script=script, component_type="TOOL")
    return [c for c in report.checks if c.id.startswith("SEC-")]


def _stems(script: str) -> list[str]:
    return [c.id.rsplit("-", 1)[0] for c in _security(script)]


def _valid(script: str) -> bool:
    return validate_source(script=script, component_type="TOOL").valid


# The nine cases of 1.0.0.


def test_blocked_root_import_subprocess() -> None:
    (check,) = _security("import subprocess\n")
    assert check.id.startswith("SEC-IMPORT")
    assert check.severity == "error"


def test_blocked_app_import_root() -> None:
    (check,) = _security("import app.routes\n")
    assert check.id.startswith("SEC-IMPORT")
    assert check.severity == "error"


def test_blocked_perceivo_internal_import() -> None:
    (check,) = _security("from perceivo._internal.context import _ExecutionContext\n")
    assert check.id.startswith("SEC-IMPORT")
    assert check.severity == "error"


def test_blocked_eval_call() -> None:
    (check,) = _security("x = eval('1+1')\n")
    assert check.id.startswith("SEC-CALL")
    assert check.severity == "error"
    assert "eval" in check.message


def test_blocked_subprocess_run_call() -> None:
    """Still refused. Its id was SEC-PROCESS in 1.0.0; the platform's rule reports SEC-CALL."""
    script = "import subprocess\nsubprocess.run(['ls'])\n"
    assert _stems(script) == ["SEC-IMPORT", "SEC-CALL"]
    assert not _valid(script)


def test_redis_direct_import_warning_only() -> None:
    """Still a warning only. Its id was SEC-REDIS in 1.0.0; the platform reports SEC-IMPORT."""
    (check,) = _security("import redis\n")
    assert check.id.startswith("SEC-IMPORT")
    assert check.severity == "warning"
    assert not check.blocks


def test_external_url_warning() -> None:
    """Still reported and still no refusal. A warning in 1.0.0; the platform reports info."""
    (check,) = _security('URL = "https://example.com/path"\n')
    assert check.id.startswith("SEC-URL")
    assert check.severity == "info"
    assert not check.blocks


def test_safe_code_produces_no_findings() -> None:
    assert _security("def add(a, b):\n    return a + b\n") == []


@pytest.mark.parametrize("name", ["exec", "compile", "__import__"])
def test_other_blocked_builtins(name: str) -> None:
    (check,) = _security(f"{name}('x')\n")
    assert check.id.startswith("SEC-CALL")
    assert check.severity == "error"


# The lists 1.0.0 published, written out so a change to either side fails here.

_PROCESS_CALLS = [
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_output",
    "subprocess.check_call",
    "os.system",
    "os.popen",
    "os.exec",
    "os.execv",
    "os.execve",
    "os.spawnl",
    "os.spawnle",
    "socket.socket",
]
_IMPORTS = [
    "app",
    "subprocess",
    "multiprocessing",
    "socket",
    "socketserver",
    "ctypes",
    "cffi",
    "importlib.util",
    "importlib.machinery",
    "perceivo._internal",
]
_LOST_CALLS = [
    "subprocess.call",
    "subprocess.check_output",
    "subprocess.check_call",
    "os.popen",
    "os.exec",
    "os.execv",
    "os.execve",
    "os.spawnl",
    "os.spawnle",
    "socket.socket",
]


@pytest.mark.parametrize("call", _PROCESS_CALLS)
def test_every_published_process_call_is_refused(call: str) -> None:
    assert not _valid(f"{call}('x')\n")


@pytest.mark.parametrize("module", _IMPORTS)
@pytest.mark.parametrize("form", ["import {}\n", "from {} import x\n"])
def test_every_published_import_is_refused(form: str, module: str) -> None:
    script = form.format(module)
    assert not _valid(script)
    assert [c.severity for c in _security(script)] == ["error"]


@pytest.mark.parametrize("call", _LOST_CALLS)
def test_a_lost_process_call_has_the_published_finding(call: str) -> None:
    (check,) = _security(f"\n{call}('x')\n")
    assert check.id == "SEC-PROCESS-001"
    assert check.title == "Blocked process call"
    assert check.message == f"Blocked process call: {call}()"
    assert check.line == 2
    assert check.blocks
    assert is_sdk_only(check.id)


@pytest.mark.parametrize(
    ("script", "module"),
    [
        ("import importlib.util\n", "importlib.util"),
        ("import importlib.machinery as m\n", "importlib.machinery"),
        ("from importlib.util import find_spec\n", "importlib.util"),
        ("from importlib.machinery import SourceFileLoader\n", "importlib.machinery"),
    ],
)
def test_a_lost_import_has_the_published_finding(script: str, module: str) -> None:
    (check,) = _security(script)
    assert check.id == "SEC-IMPORT-001"
    assert check.title == "Blocked module"
    assert check.message == f"Blocked module: {module}"
    assert check.blocks


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("factory().os.popen('x')\n", "Blocked process call: os.popen()"),
        ("factory().eval('x')\n", "Blocked call: eval()"),
        ("rows[0].exec('x')\n", "Blocked call: exec()"),
    ],
)
def test_a_call_with_no_name_at_its_root_is_judged_as_1_0_0_did(script: str, expected: str) -> None:
    assert [c.message for c in _security(script)] == [expected]
    assert not _valid(script)


def test_each_is_numbered_after_the_findings_of_that_id() -> None:
    script = "import socket\nimport importlib.util\nimport importlib.machinery\nos.popen('x')\n"
    assert sorted(c.id for c in _security(script)) == [
        "SEC-IMPORT-001",
        "SEC-IMPORT-002",
        "SEC-IMPORT-003",
        "SEC-PROCESS-001",
    ]
    assert len({c.message for c in _security(script)}) == 4


@pytest.mark.parametrize(
    "script",
    [
        "import os\nimport importlib\nimportlib.import_module('json')\n",
        "from importlib import import_module\n",
        "from importlib import util\n",
        "import importlib.util.x\n",
        "from os import popen\npopen('x')\n",
        "os.getcwd()\n",
        "self.client.exec('x')\n",
        "re.compile('x')\n",
        "os.spawnv(0, 'x', [])\n",
        "from . import util\n",
    ],
)
def test_what_1_0_0_let_through_is_not_refused_here(script: str) -> None:
    assert published_refusals(script, []) == []


def test_a_script_that_does_not_parse_is_the_platforms_finding_alone() -> None:
    assert published_refusals("def (:\n", []) == []
    assert published_refusals("x\0y\n", []) == []
    assert not _valid("def (:\n")


def test_nothing_the_platform_reports_is_reported_twice() -> None:
    script = "import subprocess\nsubprocess.run([])\nos.system('x')\neval('1')\n"
    assert published_refusals(script, []) == []


def test_the_cli_refuses_a_lost_entry(tmp_path) -> None:
    script = tmp_path / "c.py"
    script.write_text("import os\nos.popen('x')\n", encoding="utf-8")
    result = CliRunner().invoke(
        main, ["validate", "component", str(script), "--type", "TOOL"], catch_exceptions=False
    )
    assert result.exit_code == 1
    assert "SEC-PROCESS-001" in result.output
