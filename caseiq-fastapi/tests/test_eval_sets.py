"""Loading the question sets, and catching mistakes in the hand-written ones."""
from __future__ import annotations

import json

import pytest

from scripts.eval_sets import DOCS, load_conversations, load_golden, load_held_out


def test_golden_set_loads():
    cases = load_golden(DOCS / "golden_set.json")
    assert len(cases) == 89
    assert all(c.acceptable for c in cases if c.label == "in_scope")


def test_committed_held_out_set_is_valid():
    load_held_out(DOCS / "held_out_set.json")


GOOD = {"question": "Someone took my scooter", "label": "in_scope", "first_person": True,
        "acceptable_sections": [["BNS", "303"]]}


def _held_out(tmp_path, *questions):
    path = tmp_path / "held_out_set.json"
    path.write_text(json.dumps({"questions": list(questions)}), encoding="utf-8")
    return load_held_out(path)


def test_held_out_questions(tmp_path):
    assert _held_out(tmp_path) == []
    [case] = _held_out(tmp_path, GOOD)
    assert (case.question, case.label, case.first_person) == ("Someone took my scooter", "in_scope", True)
    assert case.acceptable == [("BNS", "303")]


@pytest.mark.parametrize("change, problem", [
    ({"question": " "}, "question is missing"),
    ({"label": "in scope"}, "label must be one of"),
    ({"first_person": "yes"}, "first_person must be"),
    ({"acceptable_sections": [["BNS 303"]]}, "acceptable_sections must look like"),
    ({"acceptable_sections": [["IEA", "3"]]}, "acceptable_sections must look like"),
    ({"acceptable_sections": []}, "required for in_scope"),
    ({"label": "out_of_scope"}, "must be empty for out_of_scope"),
])
def test_held_out_mistakes_are_named(tmp_path, change, problem):
    with pytest.raises(SystemExit, match=problem):
        _held_out(tmp_path, {**GOOD, **change})


def test_repeated_held_out_question_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="appears twice"):
        _held_out(tmp_path, GOOD, GOOD)


def test_conversations_cover_every_kind():
    cases = load_conversations(DOCS / "conversation_set.json")
    assert {c.kind for c in cases} == {"topic_switch", "follow_up", "after_refusal"}
    assert all(len(c.turns) > 1 and c.question == c.turns[-1] for c in cases)
