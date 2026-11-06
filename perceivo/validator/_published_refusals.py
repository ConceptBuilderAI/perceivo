"""What the published 1.0.0 validator refused and the vendored platform rules do not.

``perceivo validate`` judges a script with the platform's rules, vendored unchanged
in :mod:`perceivo.validator._platform`. Those rules are narrower than the lists SDK
1.0.0 shipped: they leave out most process-spawning calls and ``importlib.util`` and
``importlib.machinery``. A component 1.0.0 refused must not start to pass, so this
module keeps the 1.0.0 lists and reports what the platform's rules did not.

Each finding carries the id, title and message 1.0.0 gave it, numbered after the
findings of the same id already in the report. Whatever the platform already reports
is left to it, so nothing is reported twice, and an entry a later re-vendor drops is
picked up here without a change.

The same goes for the port cases the platform's validator lets through and its create
step answers with a 400: a manifest that declares no ports, port rows given with no
manifest, any port on a SCORING or EVALUATOR, and a REVIEW port whose direction is not
IN. :func:`published_port_refusals` judges them, in the create step's words.
"""

from __future__ import annotations

import ast
from typing import Any, Optional

from ._component_tables import CLASS_ENTRY_TYPES
from ._platform.services.component_validation.invoke_ast import extract_call_chain
from ._platform.services.component_validation.policy import (
    BLOCKED_IMPORT_ROOTS,
    BLOCKED_PROCESS_CALLS,
    normalize_component_type,
)
from ._platform.services.component_validation.sdk_spelling import find_perceivo_decorator
from ._port_rules import validate_port_rules
from ._report import ValidationCheck

_ENTRY_PREFIX = "VAL-ENTRY-CLASS"

_REVIEW_OUT_WHY = (
    "Its IN port is bidirectional -- the survey response returns through the same port. "
    "A declared OUT port cannot be connected to anything, because REVIEW calls no other "
    "component."
)

#: The 1.0.0 lists, as published.
PUBLISHED_IMPORT_ROOTS = frozenset(
    {"app", "subprocess", "multiprocessing", "socket", "socketserver", "ctypes", "cffi"}
)
PUBLISHED_MODULES = frozenset({"importlib.util", "importlib.machinery"})
PUBLISHED_CALL_NAMES = frozenset({"eval", "exec", "compile", "__import__"})
PUBLISHED_PROCESS_CALLS = frozenset(
    {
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
    }
)


def published_refusals(script: str, reported: list[ValidationCheck]) -> list[ValidationCheck]:
    """The 1.0.0 refusals of *script* that the findings in *reported* do not already make.

    A script that does not parse gives none: the platform's syntax finding refuses it.
    """
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    found: list[ValidationCheck] = []

    def add(prefix: str, title: str, message: str, node: ast.AST) -> None:
        taken = sum(check.id.startswith(f"{prefix}-") for check in (*reported, *found))
        found.append(
            ValidationCheck(
                id=f"{prefix}-{taken + 1:03d}",
                severity="error",
                category="security",
                title=title,
                message=message,
                line=getattr(node, "lineno", None),
            )
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_lost_module(alias.name):
                    add("SEC-IMPORT", "Blocked module", f"Blocked module: {alias.name}", node)
        elif isinstance(node, ast.ImportFrom):
            if node.module and _is_lost_module(node.module):
                add("SEC-IMPORT", "Blocked module", f"Blocked module: {node.module}", node)
        elif isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name in PUBLISHED_CALL_NAMES and not isinstance(node.func, ast.Name):
                add("SEC-CALL", "Blocked built-in call", f"Blocked call: {name}()", node)
            elif name in PUBLISHED_PROCESS_CALLS and (
                extract_call_chain(node.func) not in BLOCKED_PROCESS_CALLS
            ):
                add("SEC-PROCESS", "Blocked process call", f"Blocked process call: {name}()", node)
    return found


def published_entry_refusal(
    script: str, component_type: str, reported: list[ValidationCheck]
) -> list[ValidationCheck]:
    """1.0.0's refusal of ``ENTRY_CLASS = SomeClass`` where the runtime resolves by name.

    The platform's validator takes the bound name as if it were the string, and the
    runner refuses it, so without this it would pass validation and fail to run. The
    types the resolvers load as a class (``CLASS_ENTRY_TYPES``) may bind it, and a
    decorated script has no ENTRY_CLASS to judge.
    """
    if normalize_component_type(component_type) in CLASS_ENTRY_TYPES:
        return []
    if any(check.id.startswith(_ENTRY_PREFIX) for check in reported):
        return []
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    if find_perceivo_decorator(tree) is not None:
        return []
    bound = _bound_entry_class(tree)
    if bound is None:
        return []
    return [
        ValidationCheck(
            id="VAL-ENTRY-CLASS-001",
            severity="error",
            category="interface",
            title="ENTRY_CLASS is not a string",
            message=(
                f"ENTRY_CLASS = {bound.id} assigns a class or an instance. The runtime "
                "resolves the entry point by name and rejects any other form."
            ),
            suggestion='Name the class as a string, for example ENTRY_CLASS = "MyTool".',
            line=getattr(bound, "lineno", None),
        )
    ]


def _bound_entry_class(tree: ast.AST) -> Optional[ast.Name]:
    """The bare name ENTRY_CLASS is bound to, unless a string binding names the entry too.

    The first string binding settles it only when it names a class the script defines, as
    for 1.0.0.
    """
    named: Optional[str] = None
    bound: Optional[ast.Name] = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "ENTRY_CLASS" for t in node.targets):
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            named = node.value.value if named is None else named
        elif bound is None and isinstance(node.value, ast.Name):
            bound = node.value
    classes = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    return None if named in classes else bound


def _is_lost_module(name: str) -> bool:
    root = name.split(".")[0]
    if root in BLOCKED_IMPORT_ROOTS:
        return False
    return root in PUBLISHED_IMPORT_ROOTS or name in PUBLISHED_MODULES


def _call_name(func: ast.expr) -> str:
    """The dotted name 1.0.0 judged: the attribute chain, with any non-name root dropped."""
    if isinstance(func, ast.Name):
        return func.id
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def _create_refusal(ctype: str, rows: list[dict[str, Any]]) -> Optional[str]:
    """The refusal the platform's create step gives where its validator counts nothing."""
    if ctype in ("SCORING", "EVALUATOR") and rows:
        return f"{ctype} components cannot define orchestration ports"
    if ctype == "REVIEW":
        found = sum(1 for row in rows if str(row.get("direction") or "IN").upper() != "IN")
        if found:
            return f"REVIEW must have NO OUT port (found {found}). {_REVIEW_OUT_WHY}"
    return None


def published_port_refusals(
    component_type: str,
    rows: Optional[list[dict[str, Any]]],
    *,
    has_manifest: bool,
) -> list[ValidationCheck]:
    """The port findings 1.0.0 gave where the platform's validator reports nothing.

    With a manifest and rows the platform counts them itself, so only the create step's
    own refusals are added. With neither there is no port declaration to judge. A type
    the platform sets no budget for yields no count finding.
    """
    ctype = normalize_component_type(component_type)
    declared = list(rows or [])
    refusal = _create_refusal(ctype, declared)
    if refusal is not None:
        return [
            ValidationCheck(
                id="PORT-RULE-001",
                severity="error",
                category="interface",
                title="Port rule violation",
                message=refusal,
            )
        ]
    zero_port_manifest = has_manifest and not declared
    rows_without_manifest = bool(declared) and not has_manifest
    if not (zero_port_manifest or rows_without_manifest):
        return []
    return validate_port_rules(component_type, declared)
