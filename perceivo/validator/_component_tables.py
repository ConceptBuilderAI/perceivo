"""The per-type tables the SDK reads, taken from the platform's validator policy.

There is no SDK copy: every table here is the vendored platform's
(:mod:`perceivo.validator._platform`), so a type the platform accepts is a type the
SDK accepts.
"""

from __future__ import annotations

from typing import Optional

from ._platform.services.component_validation.policy import (
    ALL_COMPONENT_TYPES,
    COMPONENT_BASES,
    COMPONENT_REQUIRED_METHODS,
    FEATURE_CORE_METHODS,
    FEATURE_ITERATIVE_METHODS,
)
from ._platform.services.component_validation.policy import (
    INTELLIGENCE_TYPES as _INTELLIGENCE_TYPES,
)

__all__ = [
    "ALL_COMPONENT_TYPES",
    "CLASS_ENTRY_TYPES",
    "COMPONENT_BASES",
    "COMPONENT_REQUIRED_METHODS",
    "FEATURE_CORE_METHODS",
    "FEATURE_ITERATIVE_METHODS",
    "INTELLIGENCE_TYPES",
    "unknown_component_type_message",
]

INTELLIGENCE_TYPES = frozenset(_INTELLIGENCE_TYPES)

# These types are loaded by resolvers that take ENTRY_CLASS as the class itself as
# well as its name; every other type is resolved by name only.
CLASS_ENTRY_TYPES = INTELLIGENCE_TYPES | {"EVALUATOR"}


def unknown_component_type_message(component_type: Optional[str]) -> str:
    """The platform's refusal of a component type it does not create, in its words."""
    return (
        f"Unknown component_type '{component_type}'. "
        f"Must be one of: {', '.join(sorted(ALL_COMPONENT_TYPES))}."
    )
