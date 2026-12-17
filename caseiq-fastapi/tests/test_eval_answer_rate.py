"""The figures scripts/eval_answer_rate.py reports, without a database or model."""
from __future__ import annotations

from unittest.mock import MagicMock

import groq
import httpx
import pytest

from app.services.llm import llm_service
from scripts.diagnostics.trace_pipeline import PacedCache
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
    text = report({"run": {"model": "m", "retrieval": {"top_k": 6}, "stopped_early": None,
                           "tokens": dict.fromkeys(("this_run", "calls_this_run", "all_runs",
                                                    "calls_all_runs"), 0)},
                   "summary": {"held_out": empty}, "questions": []})
    assert "held_out: 0 questions" in text


async def test_replies_are_cached_and_calls_stop_at_the_first_429(tmp_path, monkeypatch):
    class Key:
        is_cold = False
        client = MagicMock()

    async def limited(**_kwargs):
        raise groq.RateLimitError(
            "Rate limit reached in organization `org_secret` on tokens per day (TPD): "
            "Limit 200000, Used 199500, Requested 900.",
            response=httpx.Response(429, request=httpx.Request("POST", "http://groq")), body=None)

    Key.client.chat.completions.create = limited

    asked = []

    async def call(messages, **_options):
        asked.append(messages[0]["content"])
        if messages[0]["content"] == "limited":
            Key.is_cold = True
            await Key.client.chat.completions.create()
        return "reply"

    monkeypatch.setattr(llm_service, "_keys", [Key])
    monkeypatch.setattr(llm_service, "_call", call)
    path = tmp_path / "cache.json"

    def ask(cache, text):
        return cache([{"role": "user", "content": text}], max_tokens=1)

    first = PacedCache(path, 10_000)
    assert await ask(first, "one") == "reply"
    with pytest.raises(groq.RateLimitError):
        await ask(first, "limited")
    with pytest.raises(RuntimeError, match="not_run"):
        await ask(first, "two")
    assert asked == ["one", "limited"]
    assert first.stopped == "429 from Groq: tokens per day (TPD), 199500 of 200000 used"

    # A later run picks up where it stopped, without paying for "one" again.
    monkeypatch.setattr(llm_service, "_keys", [])
    resumed = PacedCache(path, 10_000)
    assert await ask(resumed, "one") == await ask(resumed, "two") == "reply"
    assert asked == ["one", "limited", "two"]
