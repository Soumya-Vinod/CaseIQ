"""The figures scripts/eval_answer_rate.py reports, without a database or model."""
from __future__ import annotations

from scripts.eval_answer_rate import report, summarise


def _row(label, outcome, *, first_person=False, rank=None, question="q"):
    return {"set": "held_out", "label": label, "outcome": outcome, "first_person": first_person,
            "rank_in_top_k": rank, "question": question}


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
    # Retrieval needs no model, so it is scored for every in-scope question.
    assert s["right_section_in_top_k"] == {"count": 3, "of": 5, "rate": 0.6}
    assert s["borderline"] == {"questions": 2, "answered": {"count": 1, "of": 2, "rate": 0.5}}
    assert s["not_in_any_rate"] == {"llm_failure": 2, "not_run": 1, "crisis_support": 0}
    assert s["wrongly_answered_out_of_scope"] == ["wrongly answered"]
    assert s["wrongly_refused_in_scope"] == ["wrongly refused"]


def test_an_empty_set_has_no_rates_and_still_reports():
    empty = summarise([])
    assert empty["answer_rate"] == {"count": 0, "of": 0, "rate": None}
    text = report({"run": {"model": "m", "retrieval": {"top_k": 6}, "stopped_early": None, "rate_limits_hit": [],
                           "tokens": dict.fromkeys(("this_run", "calls_this_run", "all_runs",
                                                    "calls_all_runs"), 0)},
                   "summary": {"held_out": empty}, "questions": []})
    assert "held_out: 0 questions" in text
