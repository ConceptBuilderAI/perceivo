"""The interactive REVIEW responder asks each question by its type."""

from __future__ import annotations

import click
import pytest

from perceivo.runner._review_responders import prompt_answers


def _script(monkeypatch, replies):
    asked = []

    def reply(text, **kwargs):
        asked.append((text.strip(), kwargs.get("type"), kwargs.get("default")))
        return replies[text.strip()]

    monkeypatch.setattr(click, "prompt", reply)
    monkeypatch.setattr(click, "confirm", reply)
    return asked


def test_each_question_type_is_asked_and_answered_as_its_type(monkeypatch):
    asked = _script(
        monkeypatch,
        {
            "ok": False,
            "stars": 4,
            "num": 7,
            "slide": 0.5,
            "one (comma-separated)": " a, b ",
            "many (comma-separated)": "a, ,b",
            "tags (comma-separated)": "",
            "none (comma-separated)": "",
            "art (JSON)": '{"id": 1}',
            "grid (JSON)": "null",
            "words": "free text",
        },
    )
    survey = [
        {"name": "ok", "type": "BOOLEAN"},
        {"name": "stars", "type": "RATING_STARS"},
        {"name": "num", "type": "RATING_NUMERIC"},
        {"name": "slide", "type": "RATING_SLIDER"},
        {"name": "one", "type": "SINGLE_CHOICE"},
        {"name": "many", "type": "MULTI_CHOICE"},
        {"name": "tags", "type": "TAGS"},
        {"name": "none", "type": "SINGLE_CHOICE"},
        {"name": "art", "type": "ARTIFACT_FILE"},
        {"name": "grid", "type": "MATRIX_LIKERT"},
        {"name": "words"},
    ]
    assert prompt_answers("n", survey) == {
        "ok": False,
        "stars": 4,
        "num": 7,
        "slide": 0.5,
        "one": "a",
        "many": ["a", "b"],
        "tags": [],
        "none": [],
        "art": {"id": 1},
        "grid": None,
        "words": "free text",
    }
    types = {text: kind for text, kind, _ in asked}
    assert types["stars"] is int and types["num"] is int and types["slide"] is float
    assert ("ok", None, True) in asked


def test_a_question_is_labelled_by_label_then_question_then_key(monkeypatch):
    _script(monkeypatch, {"L": 1, "Q": 2, "k": 3})
    survey = [
        {"id": "a", "label": "L", "question": "x"},
        {"id": "b", "question": "Q"},
        {"id": "k"},
    ]
    assert prompt_answers("n", survey) == {"a": 1, "b": 2, "k": 3}


def test_an_entry_that_is_no_question_is_not_asked(monkeypatch):
    asked = _script(monkeypatch, {"k": "v"})
    assert prompt_answers("n", ["text", {"label": "no key"}, {"name": "k"}]) == {"k": "v"}
    assert [text for text, _, _ in asked] == ["k"]


@pytest.mark.parametrize("stop", [click.Abort, EOFError, KeyboardInterrupt])
def test_leaving_the_survey_leaves_it_pending(monkeypatch, stop):
    def leave(*args, **kwargs):
        raise stop()

    monkeypatch.setattr(click, "prompt", leave)
    assert prompt_answers("n", [{"name": "k"}]) is None
