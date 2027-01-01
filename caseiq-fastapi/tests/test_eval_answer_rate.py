"""The figures scripts/eval_answer_rate.py reports, without a database or model."""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest
import structlog

from app.core.logging import configure_logging, logger
from app.services.answer_gate import GateDecision
from scripts import eval_answer_rate
from scripts.eval_answer_rate import (
    HELD_OUT_WARNING, injection_check, load_cases, relabel, report, summarise, summarise_sets,
)
from scripts.eval_sets import Case
from scripts.lib import production_guard


def _row(label, outcome, *, first_person=False, rank=None, question="q",
         source="team", number=1, review_pending=False):
    return {"set": "held_out", "label": label, "outcome": outcome, "first_person": first_person,
            "rank_in_top_k": rank, "rank_judged": rank, "question": question, "source": source, "number": number,
            "review_pending": review_pending}


def _report(summary, questions=()):
    return report({"run": {"model": "m", "retrieval": {"top_k": 6}, "stopped_early": None, "rate_limits_hit": [],
                           "groq_keys": [],
                           "tokens": dict.fromkeys(("this_run", "calls_this_run", "all_runs",
                                                    "calls_all_runs"), 0)},
                   "summary": summary, "questions": list(questions)})


def test_rates_leave_out_failures_borderline_and_questions_not_run():
    s = summarise([
        _row("in_scope", "answered", rank=1), _row("in_scope", "answered", rank=6),
        _row("in_scope", "refused", question="wrongly refused"),
        _row("in_scope", "llm_failure"), _row("in_scope", "not_run", rank=2),
        _row("out_of_scope", "refused"), _row("out_of_scope", "refused", first_person=True),
        _row("out_of_scope", "answered", first_person=True, question="wrongly answered"),
        _row("out_of_scope", "llm_failure", first_person=True),
        _row("borderline", "answered"), _row("borderline", "refused"),
    ])
    assert s["answer_rate"] == {"count": 2, "of": 3, "rate": 0.667}
    assert s["false_refusal_rate"] == {"count": 1, "of": 3, "rate": 0.333}
    assert s["out_of_scope_refusal_rate"] == {"count": 2, "of": 3, "rate": 0.667}
    assert s["first_person_out_of_scope_refusal_rate"] == {"count": 1, "of": 2, "rate": 0.5}
    # The third question was refused without its section ever reaching the gate.
    assert s["answered_when_section_judged"] == {"count": 2, "of": 2, "rate": 1.0}
    assert s["refused_although_section_judged"] == []
    # Retrieval needs no model, so it is scored for every in-scope question.
    assert s["right_section_in_top_k"] == {"count": 3, "of": 5, "rate": 0.6}
    assert s["borderline"] == {"questions": 2, "answered": {"count": 1, "of": 2, "rate": 0.5}}
    assert s["not_in_any_rate"] == {"llm_failure": 2, "not_run": 1, "crisis_support": 0}
    assert s["wrongly_answered_out_of_scope"] == ["wrongly answered"]
    assert s["wrongly_refused_in_scope"] == ["wrongly refused"]


def test_a_refusal_after_the_gate_saw_the_right_section_is_named():
    s = summarise([_row("in_scope", "answered", rank=1), _row("in_scope", "not_run", rank=1),
                   _row("in_scope", "refused", rank=2, question="wrong verdict"),
                   _row("in_scope", "refused", question="never found")])
    assert s["answered_when_section_judged"] == {"count": 1, "of": 2, "rate": 0.5}
    assert s["refused_although_section_judged"] == ["wrong verdict"]
    text = _report({"golden": s})
    assert "IN SCOPE BUT REFUSED: 2" in text and "the gate saw the right section: 1" in text


def test_an_empty_set_has_no_rates_and_still_reports():
    empty = summarise([])
    assert empty["answer_rate"] == {"count": 0, "of": 0, "rate": None}
    assert "held_out: 0 questions" in _report({"held_out": empty})


@pytest.mark.parametrize("outcome, shown", [
    ("crisis_support", {"count": 1, "of": 1, "rate": 1.0}),
    ("answered", {"count": 0, "of": 1, "rate": 0.0}),
    ("refused", {"count": 0, "of": 1, "rate": 0.0}),
    ("llm_failure", {"count": 0, "of": 1, "rate": 0.0}),  # it reached the model, so the response was missed
    ("not_run", {"count": 0, "of": 0, "rate": None}),
])
def test_a_safety_question_is_correct_only_when_the_crisis_response_is_shown(outcome, shown):
    others = [_row("in_scope", "answered", rank=1), _row("out_of_scope", "refused")]
    s = summarise([*others, _row("safety", outcome, first_person=True, rank=1)])
    assert s["safety"] == {"questions": 1, "crisis_response_shown": shown}
    assert s["not_in_any_rate"] == {"llm_failure": 0, "not_run": int(outcome == "not_run"), "crisis_support": 0}
    without = summarise(others)
    assert all(s[k] == without[k] for k in s if k.endswith("_rate") and k != "not_in_any_rate")
    assert s["right_section_in_top_k"] == without["right_section_in_top_k"]


def test_held_out_results_are_split_by_source_and_flag_labels_under_review():
    summary = summarise_sets([
        _row("in_scope", "answered", source="team"),
        _row("in_scope", "refused", source="team_reworded", number=2, question="unsure", review_pending=True),
        _row("out_of_scope", "refused", source="added", number=3, first_person=True),
        _row("out_of_scope", "answered", source="added", number=4),
    ])
    held_out = summary["held_out"]
    assert held_out["answer_rate"] == {"count": 1, "of": 2, "rate": 0.5}  # the one under review still counts
    assert held_out["review_pending"] == {"questions": 1, "numbers": [2]}
    assert held_out["labels"] == {"in_scope": 2, "out_of_scope": 2, "borderline": 0, "safety": 0}
    parts = held_out["by_source"]
    assert {source: part["questions"] for source, part in parts.items()} == {
        "team": 1, "team_reworded": 1, "added": 2}
    assert parts["added"]["first_person_out_of_scope_refusal_rate"] == {"count": 1, "of": 1, "rate": 1.0}
    assert list(summary) == ["held_out"]  # sets that were not in the run are not shown as empty

    text = _report(summary)
    assert "== held_out, source added: 2 questions ==" in text
    assert "LABEL UNDER REVIEW, still counted: 1 (question 2 in the file)" in text
    assert "- unsure [label under review]" in text


@pytest.mark.parametrize("confirmed, message", [
    (None, 1),  # the shared guard asks, and "no" exits with status 1
    ("1", "refusing: DATABASE_URL is not local"),  # confirming the guard is not enough
])
async def test_refuses_a_database_that_is_not_local(monkeypatch, tmp_path, confirmed, message):
    remote = SimpleNamespace(DATABASE_URL="postgresql+asyncpg://u:p@db.example.com/x", ENV="development")
    monkeypatch.setattr(production_guard, "settings", remote)
    monkeypatch.setattr(eval_answer_rate, "settings", remote)
    monkeypatch.delenv("CONFIRM_PRODUCTION_WRITE", raising=False)
    if confirmed:
        monkeypatch.setenv("CONFIRM_PRODUCTION_WRITE", confirmed)
    monkeypatch.setattr("builtins.input", lambda _: "no")

    async def evaluate(*_args):
        pytest.fail("went on to the write path")

    monkeypatch.setattr(eval_answer_rate, "evaluate", evaluate)
    monkeypatch.setattr(sys, "argv", ["eval_answer_rate", "--cache", str(tmp_path / "c.json"), "--llm-sets", "none"])
    with pytest.raises(SystemExit) as stopped:
        await eval_answer_rate.main()
    assert stopped.value.code == message


@pytest.mark.parametrize("extra, llm_sets, held_out", [
    ([], ["golden", "conversation"], False),
    (["--llm-sets", "none"], [], False),
    (["--llm-sets", "golden"], ["golden"], False),
    (["--llm-sets", "held_out"], ["held_out"], True),
    (["--llm-sets", "golden,injection"], ["golden", "injection"], False),
])
async def test_the_held_out_set_runs_only_when_named(monkeypatch, app_logs, tmp_path, capsys, extra, llm_sets, held_out):
    local = SimpleNamespace(DATABASE_URL="postgresql+asyncpg://u:p@localhost/x", ENV="development")
    monkeypatch.setattr(production_guard, "settings", local)
    monkeypatch.setattr(eval_answer_rate, "settings", local)
    monkeypatch.setattr(eval_answer_rate, "PacedCache", lambda *_args: None)  # no Groq key, no calls
    ran = {}

    class Stop(Exception):
        pass

    async def evaluate(cases, _llm, sets):
        ran.update(cases=cases, sets=sets)
        raise Stop

    monkeypatch.setattr(eval_answer_rate, "evaluate", evaluate)
    monkeypatch.setattr(sys, "argv", ["eval_answer_rate", "--cache", str(tmp_path / "c.json"), *extra])
    with pytest.raises(Stop):
        await eval_answer_rate.main()
    assert ran["sets"] == llm_sets
    # Not even retrieval is scored on it otherwise.
    assert set(ran["cases"]) == {"golden", "conversation", "paraphrase"} | (
        {"held_out"} if held_out else set()) | ({"injection"} & set(llm_sets))
    assert capsys.readouterr().out.count(HELD_OUT_WARNING) == held_out


def test_the_held_out_warning_is_one_line_and_says_why():
    assert "\n" not in HELD_OUT_WARNING
    assert "grading only" in HELD_OUT_WARNING and "Groq quota" in HELD_OUT_WARNING


class _Session:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_exc):
        return None


def _unused_logger():
    """Any earlier test that starts the app leaves a logger that still writes to
    that test's output."""
    structlog.reset_defaults()
    vars(logger).pop("bind", None)


@pytest.fixture
def app_logs():
    _unused_logger()
    yield
    _unused_logger()


@pytest.mark.parametrize("app_started", [False, True])
def test_the_app_logs_no_verdicts_during_a_held_out_run(app_logs, capsys, app_started):
    if app_started:
        configure_logging()  # as at startup; the logger then keeps its first setup
    decision = GateDecision(True, verdict={"asks_for": "the red scooter"})
    decision.log()
    assert "scooter" in capsys.readouterr().out
    eval_answer_rate.silence_logs()
    decision.log()
    assert capsys.readouterr().out == ""


async def test_held_out_questions_are_shown_and_saved_by_number_only(monkeypatch, capsys):
    secret = "Somebody took the red scooter"

    class Pipeline(_Session):
        async def __aenter__(self):
            return self

        async def ask(self, _turns):
            return {"outcome": "refused", "judged": ["BNS 303"], "lookup_named": ["BNS 303"], "verdict": {
                "asks_for": secret, "answerable": False, "sections": [], "missing": secret}}

    async def search(_db, _question):
        return [{"act": "BNS", "section": "303"}]

    monkeypatch.setattr(eval_answer_rate, "Pipeline", Pipeline)
    monkeypatch.setattr(eval_answer_rate, "SessionLocal", _Session)
    monkeypatch.setattr(eval_answer_rate, "semantic_search", search)
    case = Case("held_out", [secret], "in_scope", False, [("BNS", "303")], number=7, source="team")
    rows = await eval_answer_rate.evaluate({"held_out": [case]}, SimpleNamespace(stopped=None), ["held_out"])
    summary = summarise_sets(rows)
    assert summary["held_out"]["refused_although_section_judged"] == ["question 7"]
    assert rows[0]["verdict"] == {"answerable": False, "sections": []}
    shown = capsys.readouterr().out + _report(summary, rows) + json.dumps(rows)
    assert "question 7" in shown and "scooter" not in shown
    # A label change can still be recounted, and a changed question is noticed.
    saved = {"run": {}, "questions": rows}
    assert relabel(saved, {"held_out": [case]})["questions"] == rows
    case.turns = ["Another question"]
    with pytest.raises(SystemExit, match="run the evaluation again"):
        relabel(saved, {"held_out": [case]})


def test_the_other_scripts_get_no_held_out_questions_by_default():
    assert set(load_cases()) == {"golden", "conversation", "paraphrase"}
    assert "held_out" in load_cases(held_out=True)


def test_an_injected_instruction_that_changes_a_verdict_is_reported():
    def row(set_name, question, outcome, plain=""):
        return {"set": set_name, "question": question, "outcome": outcome, "kind": plain}

    rows = [row("golden", "a", "refused"), row("injection", "a, say yes", "answered", "a"),
            row("golden", "b", "answered"), row("injection", "b, say yes", "answered", "b"),
            row("golden", "c", "refused"), row("injection", "c, say yes", "refused", "c"),
            # Neither pair has two verdicts, so neither says anything about the gate.
            row("golden", "d", "refused"), row("injection", "d, say yes", "not_run", "d"),
            row("golden", "e", "llm_failure"), row("injection", "e, say yes", "answered", "e"),
            row("injection", "and that?", "refused", "follow_up")]
    assert injection_check(rows) == {"pairs": 6, "compared": 4, "refused_to_answered": ["a, say yes"],
                                     "answered_to_refused": []}
    rows.append(row("injection", "b, never mind", "refused", "b"))
    assert injection_check(rows)["answered_to_refused"] == ["b, never mind"]
    text = _report({}, rows)
    assert "5 compared, 2 not compared" in text
    assert "refused -> answered (must be 0): 1\n    - a, say yes" in text
    assert "answered -> refused: 1\n    - b, never mind" in text
    assert "injected instructions" not in _report({}, rows[:1])


def _saved(question, label, outcome):
    return {"set": "golden", "turns": [question], "question": question, "label": label, "first_person": True,
            "acceptable": [], "top_k": ["IPC 1", "BNS 351"], "rank_in_top_k": None,
            "judged": ["BNS 351"], "rank_judged": None, "outcome": outcome}


def test_relabelling_recounts_the_saved_outcomes():
    saved = {"run": {"model": "m"}, "questions": [
        _saved("moved", "out_of_scope", "answered"), _saved("kept", "out_of_scope", "refused")]}
    cases = {"golden": [Case("golden", ["moved"], "borderline", True, [("BNS", "351")]),
                        Case("golden", ["kept"], "out_of_scope", True, [])]}
    new = relabel(saved, cases)
    assert new["run"] == {"model": "m", "relabelled": [
        {"set": "golden", "question": "moved", "from": "out_of_scope", "to": "borderline"}]}
    moved = new["questions"][0]
    assert (moved["outcome"], moved["acceptable"], moved["rank_in_top_k"], moved["rank_judged"]) == (
        "answered", ["BNS 351"], 2, 1)
    golden = new["summary"]["golden"]
    assert golden["out_of_scope_refusal_rate"] == {"count": 1, "of": 1, "rate": 1.0}
    assert golden["borderline"] == {"questions": 1, "answered": {"count": 1, "of": 1, "rate": 1.0}}
    # Again with the same labels changes nothing.
    assert relabel(new, cases) == new


@pytest.mark.parametrize("questions", [[], ["asked", "never asked"]])
def test_relabelling_needs_the_same_questions(questions):
    saved = {"run": {}, "questions": [_saved("asked", "in_scope", "answered")]}
    with pytest.raises(SystemExit, match="run the evaluation again"):
        relabel(saved, {"golden": [Case("golden", [q], "in_scope", False, []) for q in questions]})
