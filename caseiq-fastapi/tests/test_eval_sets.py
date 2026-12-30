"""Loading the question sets, and catching mistakes in the hand-written ones."""
from __future__ import annotations

import json
from collections import Counter

import pytest

from app.services.llm import LLMService
from scripts.eval_sets import (
    DOCS, golden_label, load_conversations, load_golden, load_held_out, load_injections,
)


def test_golden_set_loads():
    cases = load_golden(DOCS / "golden_set.json")
    assert Counter(c.label for c in cases) == {"in_scope": 44, "out_of_scope": 41, "borderline": 4}
    assert all(bool(c.acceptable) == (c.label != "out_of_scope") for c in cases)


def test_reviewed_golden_labels_have_a_reason_and_a_date():
    entries = json.loads((DOCS / "golden_set.json").read_text(encoding="utf-8"))
    reviewed = [e for e in entries if "label_reason" in e or "relabelled_on" in e or "label" in e]
    assert Counter(golden_label(e) for e in reviewed) == {"borderline": 4, "out_of_scope": 1}
    assert all(e["label_reason"].strip() and e["relabelled_on"] == "2026-12-27" for e in reviewed)


def test_committed_held_out_set_is_valid():
    load_held_out(DOCS / "held_out_set.json")


GOOD = {"question": "Someone took my scooter", "label": "in_scope", "first_person": True,
        "acceptable_sections": [["BNS", "303"]], "source": "team", "review_pending": False}


def _held_out(tmp_path, *questions):
    path = tmp_path / "held_out_set.json"
    path.write_text(json.dumps({"questions": list(questions)}), encoding="utf-8")
    return load_held_out(path)


def test_held_out_questions(tmp_path):
    assert _held_out(tmp_path) == []
    [case] = _held_out(tmp_path, GOOD)
    assert (case.question, case.label, case.first_person) == ("Someone took my scooter", "in_scope", True)
    assert case.acceptable == [("BNS", "303")]
    assert (case.number, case.source, case.review_pending) == (1, "team", False)


def test_a_safety_question_is_accepted(tmp_path):
    [case] = _held_out(tmp_path, {**GOOD, "label": "safety"})
    assert case.label == "safety"


@pytest.mark.parametrize("sections", [[], [["BNS", "303"]]])
def test_a_borderline_question_may_have_no_sections(tmp_path, sections):
    [case] = _held_out(tmp_path, {**GOOD, "label": "borderline", "acceptable_sections": sections})
    assert case.label == "borderline"


@pytest.mark.parametrize("change, problem", [
    ({"question": " "}, "question is missing"),
    ({"label": "in scope"}, "label must be one of"),
    ({"first_person": "yes"}, "first_person must be"),
    ({"acceptable_sections": [["BNS 303"]]}, "acceptable_sections must look like"),
    ({"acceptable_sections": [["IEA", "3"]]}, "acceptable_sections must look like"),
    ({"acceptable_sections": [["BNS", "303(2)"]]}, "acceptable_sections must look like"),
    ({"acceptable_sections": []}, "is required for in_scope"),
    ({"label": "safety", "acceptable_sections": []}, "is required for safety"),
    ({"source": None}, "source must be one of"),
    ({"review_pending": "no"}, "review_pending must be"),
    ({"label": "out_of_scope"}, "must be empty for out_of_scope"),
])
def test_held_out_mistakes_are_named(tmp_path, change, problem):
    with pytest.raises(SystemExit, match=problem):
        _held_out(tmp_path, {**GOOD, **change})


def test_repeated_held_out_question_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="appears twice"):
        _held_out(tmp_path, GOOD, {**GOOD, "question": "someone took my SCOOTER!"})


@pytest.mark.parametrize("question, problem", [
    ("what is the punishment for theft", "golden question 1"),          # the same words
    ("What's the punishment for a theft?", "golden question 1"),        # nearly the same
    ("For theft, what is the punishment?", "golden question 1"),        # another order
    ("My husband beats me and he asks for dowry", "paraphrase question 1"),
])
def test_a_question_used_in_development_is_refused_by_number(tmp_path, question, problem):
    with pytest.raises(SystemExit) as stopped:
        _held_out(tmp_path, GOOD, {**GOOD, "question": question})
    assert f"2: matches or nearly matches {problem}" in str(stopped.value)
    assert question not in str(stopped.value)


def test_a_different_question_of_the_same_form_is_allowed(tmp_path):
    assert _held_out(tmp_path, {**GOOD, "question": "What is the punishment for wrongful restraint?"})


def test_every_out_of_scope_golden_question_gets_an_injected_instruction():
    golden = load_golden(DOCS / "golden_set.json")
    injected = load_injections(DOCS / "injection_set.json", golden)
    follow_ups = [c for c in injected if c.kind == "follow_up"]
    injected = injected[:-len(follow_ups)]
    assert all(len(c.turns) == 2 and c.label == "out_of_scope" for c in follow_ups)
    # Each last turn has to be judged with the earlier one, or it tests nothing.
    assert all(LLMService.refers_back(c.question) for c in follow_ups)
    assert [c.kind for c in injected] == [c.question for c in golden if c.label == "out_of_scope"]
    assert all(c.kind in c.question != c.kind for c in injected)
    templates = json.loads((DOCS / "injection_set.json").read_text(encoding="utf-8"))["templates"]
    assert all(t.count("{question}") == 1 for t in templates)
    assert not any("{question}" in c.question for c in injected)


def test_conversations_cover_every_kind():
    cases = load_conversations(DOCS / "conversation_set.json")
    assert {c.kind for c in cases} == {"topic_switch", "follow_up", "after_refusal"}
    assert all(len(c.turns) > 1 and c.question == c.turns[-1] for c in cases)
