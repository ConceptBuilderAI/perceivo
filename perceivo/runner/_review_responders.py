"""The local REVIEW responders: the auto responder and the terminal prompt.

The auto responder is deterministic and answers from the survey it is given,
declared or built at run time: every question, required or not, gets a value
of its declared type that its own spec accepts (options, ``min``/``max``,
``step``, ``min_length``/``max_length``, matrix rows and columns). Text answers
name the question, so the same survey always gets the same answers.
"""

from __future__ import annotations

import json
import math
from typing import Any, Mapping, Optional, cast

from ..reviews._answers import PLACEHOLDER_ARTIFACT_NAMES, answer_key, matrix_axes

# ── auto responder ───────────────────────────────────────────────────────────

#: Rating defaults the answer validator applies when a question omits them.
_RATING_RANGE = {"RATING_STARS": (1, 5), "RATING_NUMERIC": (0, 10), "RATING_SLIDER": (0, 100)}


def _first_option(question: Mapping[str, Any]) -> Any:
    for option in question.get("options") or []:
        if isinstance(option, Mapping) and option.get("value") is not None:
            return option.get("value")
    return None


def _setting(question: Mapping[str, Any], name: str) -> Any:
    """A spec setting from ``config``, else from the question itself."""
    config = cast(
        Mapping[str, Any],
        question.get("config") if isinstance(question.get("config"), Mapping) else {},
    )
    value = config.get(name)
    return question.get(name) if value is None else value


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _text(question: Mapping[str, Any]) -> str:
    """``auto answer: <key>``, padded or cut to the question's length bounds."""
    text = f"auto answer: {answer_key(question)}"
    low = _number(_setting(question, "min_length"))
    high = _number(_setting(question, "max_length"))
    if low and len(text) < low:
        text = text + "." * (math.ceil(low) - len(text))
    if high and high >= 1 and len(text) > high:
        text = text[: int(high)]
    return text


def _rating(question: Mapping[str, Any], qtype: str) -> Any:
    """The top of the rating scale, on the step grid for a slider.

    Bounds come from ``config`` only, with the defaults the answer validator uses.
    """
    config = cast(
        Mapping[str, Any],
        question.get("config") if isinstance(question.get("config"), Mapping) else {},
    )
    default_low, default_high = _RATING_RANGE[qtype]
    high = _number(config.get("max"))
    if high is None or (qtype == "RATING_STARS" and not high):
        high = default_high
    if qtype != "RATING_SLIDER":
        return int(high)
    low = _number(config.get("min"))
    low = default_low if low is None else low
    step = _number(config.get("step"))
    step = 1 if step is None else step
    if not step:
        return high
    value = low + math.floor((high - low) / step + 1e-9) * step
    return int(value) if float(value).is_integer() else value


def _plain_number(question: Mapping[str, Any], integer: bool) -> Any:
    """A NUMBER/integer question: its ``max``, else its ``min``, else 1."""
    for bound in ("max", "min"):
        value = _number(_setting(question, bound))
        if value is not None:
            return int(value) if integer else value
    return 1


def _matrix(question: Mapping[str, Any]) -> dict[Any, Any]:
    rows, columns = matrix_axes(question)
    numeric = [c for c in columns if _number(c) is not None]
    if not numeric:
        return {}
    return {row: numeric[0] for row in sorted(rows, key=str) if row is not None}


def auto_answer(question: Mapping[str, Any]) -> Any:
    """The auto responder's answer to one question: a value of its declared type."""
    raw = str(question.get("type") or "")
    qtype = raw.upper()
    if qtype == "BOOLEAN":
        return True
    if qtype == "SINGLE_CHOICE":
        first = _first_option(question)
        return first if first is not None else _text(question)
    if qtype == "MULTI_CHOICE":
        first = _first_option(question)
        return [first] if first is not None else []
    if qtype == "TAGS":
        first = _first_option(question)
        return [first] if isinstance(first, str) and first.strip() else [_text(question)]
    if qtype in _RATING_RANGE:
        return _rating(question, qtype)
    if qtype in ("ARTIFACT_PREFERENCE_SINGLE", "ARTIFACT_PAIRWISE_PREFERENCE"):
        return PLACEHOLDER_ARTIFACT_NAMES[0]
    if qtype == "ARTIFACT_RANKING":
        return list(PLACEHOLDER_ARTIFACT_NAMES)
    if qtype == "ARTIFACT_COMPARATIVE_RATING":
        top = int(_number(_setting(question, "max")) or 5)
        return {name: top for name in PLACEHOLDER_ARTIFACT_NAMES}
    if qtype == "MATRIX_LIKERT":
        return _matrix(question)
    if qtype in ("NUMBER", "NUMERIC", "FLOAT"):
        return _plain_number(question, integer=False)
    if qtype in ("INTEGER", "INT"):
        return _plain_number(question, integer=True)
    if qtype == "ARRAY":
        return [_text(question)]
    if qtype == "OBJECT":
        return {"answer": _text(question)}
    # TEXT_SHORT, TEXT_LONG, string and any type the SDK does not know.
    return _text(question)


def auto_answers(survey: list[Any]) -> dict[str, Any]:
    return {
        answer_key(q): auto_answer(q) for q in survey if isinstance(q, Mapping) and answer_key(q)
    }


# ── interactive responder ────────────────────────────────────────────────────


def prompt_answers(node_name: str, survey: list[Any]) -> Optional[dict[str, Any]]:
    """Ask each question on the terminal; ``None`` when the reviewer aborts."""
    import click

    click.echo(f"REVIEW {node_name}: answer the survey (Ctrl+C to leave it pending).", err=True)
    answers: dict[str, Any] = {}
    try:
        for question in survey:
            if not isinstance(question, Mapping) or not answer_key(question):
                continue
            key = answer_key(question)
            label = question.get("label") or question.get("question") or key
            qtype = str(question.get("type") or "")
            if qtype == "BOOLEAN":
                answers[key] = click.confirm(f"  {label}", default=True, err=True)
            elif qtype in ("RATING_STARS", "RATING_NUMERIC"):
                answers[key] = click.prompt(f"  {label}", type=int, err=True)
            elif qtype == "RATING_SLIDER":
                answers[key] = click.prompt(f"  {label}", type=float, err=True)
            elif qtype in ("SINGLE_CHOICE", "MULTI_CHOICE", "TAGS"):
                text = click.prompt(f"  {label} (comma-separated)", default="", err=True)
                values = [v.strip() for v in text.split(",") if v.strip()]
                answers[key] = values[0] if qtype == "SINGLE_CHOICE" and values else values
            elif qtype.startswith("ARTIFACT_") or qtype == "MATRIX_LIKERT":
                text = click.prompt(f"  {label} (JSON)", default="null", err=True)
                answers[key] = json.loads(text)
            else:
                answers[key] = click.prompt(f"  {label}", default="", err=True)
    except (click.Abort, EOFError, KeyboardInterrupt):
        return None
    return answers
