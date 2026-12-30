"""app.services.answer_gate: the pure decision logic, with the LLM verdict
stubbed. Live behaviour against the real corpus and model is measured by
scripts/eval_answer_rate.py, not here."""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.exceptions import LLMBusyError
from app.services import answer_gate
from app.services.answer_gate import (
    CIVIL_SCOPE, RELEVANCE_VERDICT, SIMILARITY_FLOOR, decide, early_refusal, relevance_gate,
)

CRIMINAL_Q = "Someone broke into my house"
CIVIL_Q = "My neighbor blocks my right of way to the main road"


def _sec(act="IPC", section="445", sim=0.52, lexical=False):
    return {"act": act, "section": section, "title": "t", "snippet": "s", "similarity": sim,
            "lexical_hit": lexical}


@pytest.mark.parametrize("query, sections, signal", [
    (CRIMINAL_Q, [_sec()], None),
    (CRIMINAL_Q, [_sec(sim=0.15), _sec(section="446", sim=0.21)], None),  # the best one counts
    (CRIMINAL_Q, [_sec(sim=0.15)], SIMILARITY_FLOOR),
    # A word in common with the statutes does not switch the floor off (RET-05).
    (CRIMINAL_Q, [_sec(sim=0.15, lexical=True)], SIMILARITY_FLOOR),
    (CRIMINAL_Q, [], SIMILARITY_FLOOR),
    (CIVIL_Q, [_sec()], CIVIL_SCOPE),
    (CIVIL_Q, [_sec(sim=0.15)], SIMILARITY_FLOOR),
])
def test_refusals_that_need_no_model(query, sections, signal):
    refusal = early_refusal(query, sections)
    assert (refusal and refusal.signal) == signal


@pytest.fixture
def verdict(monkeypatch):
    calls = []

    def set_reply(reply):
        async def fake(query, sections, **_kwargs):
            calls.append(query)
            if isinstance(reply, Exception):
                raise reply
            return reply
        monkeypatch.setattr(answer_gate.llm_service, "judge_answerability", fake)
        return calls
    return set_reply


def _reply(answerable=True, sections=("IPC 445",), missing=""):
    return {"asks_for": "what the law says about it", "answerable": answerable,
            "sections": list(sections), "missing": missing}


async def test_answerable_answers_and_records_what_was_decided_on(verdict):
    verdict(_reply())
    d = await relevance_gate(CRIMINAL_Q, [_sec()])
    assert not d.abstained and d.fired == []
    assert d.verdict["sections"] == ["IPC 445"]
    assert d.verdict["asks_for"] == "what the law says about it"
    assert {s.signal: s.value for s in d.observed} == {SIMILARITY_FLOOR: 0.52, RELEVANCE_VERDICT: None}


async def test_not_answerable_refuses_and_reports_what_is_missing(verdict):
    verdict(_reply(answerable=False, sections=(), missing="a civil procedure"))
    d = await relevance_gate(CRIMINAL_Q, [_sec()])
    assert d.abstained and [s.signal for s in d.fired] == [RELEVANCE_VERDICT]
    assert d.fired[0].detail == "a civil procedure"


async def test_not_answerable_refuses_even_if_it_names_sections(verdict):
    verdict(_reply(answerable=False, sections=("IPC 445",), missing="x"))
    assert (await relevance_gate(CRIMINAL_Q, [_sec()])).abstained


async def test_answerable_naming_no_retrieved_section_refuses(verdict):
    verdict(_reply(sections=("IPC 999",)))
    d = await relevance_gate(CRIMINAL_Q, [_sec()])
    assert d.abstained
    assert d.verdict["named_not_retrieved"] == ["IPC 999"]
    assert d.verdict["overridden"] == "no retrieved section named"


async def test_answerable_with_empty_sections_refuses(verdict):
    verdict(_reply(sections=()))
    assert (await relevance_gate(CRIMINAL_Q, [_sec()])).abstained


@pytest.mark.parametrize("name", ["ipc section 445", "IPC 445 -- House-trespass", "IPC 445: t"])
async def test_section_names_are_matched_loosely(verdict, name):
    verdict(_reply(sections=(name,)))
    d = await relevance_gate(CRIMINAL_Q, [_sec()])
    assert not d.abstained and d.verdict["sections"] == ["IPC 445"]


async def test_floor_short_circuits_without_calling_the_model(verdict):
    calls = verdict(_reply())
    d = await relevance_gate("boiling point of methane on Titan", [_sec(sim=0.15)])
    assert d.abstained and [s.signal for s in d.fired] == [SIMILARITY_FLOOR]
    assert (d.fired[0].value, d.fired[0].threshold) == (0.15, settings.RELEVANCE_GATE_SIMILARITY_FLOOR)
    assert calls == []


async def test_no_similarity_score_at_all_is_refused_without_calling_the_model(verdict):
    calls = verdict(_reply())
    d = await relevance_gate(CRIMINAL_Q, [_sec(sim=None, lexical=True)])
    assert d.abstained and d.fired[0].signal == SIMILARITY_FLOOR and d.fired[0].value is None
    assert calls == []


async def test_a_section_without_a_score_does_not_hide_the_others(verdict):
    verdict(_reply())
    d = await relevance_gate(CRIMINAL_Q, [_sec(section="446", sim=None), _sec(sim=0.52)])
    assert not d.abstained


@pytest.mark.parametrize("about, refused", [("theft", False), ("release on bail", False),
                                            ("other law", True), (" Other Law ", True)])
async def test_an_answer_about_other_law_is_refused(verdict, about, refused):
    verdict({**_reply(), "about": about})
    d = await relevance_gate(CRIMINAL_Q, [_sec()])
    assert d.abstained == refused and d.verdict["about"] == about


async def test_civil_phrase_refuses_without_calling_the_model(verdict):
    calls = verdict(_reply())
    d = await relevance_gate(CIVIL_Q, [_sec()])
    assert d.abstained and [s.signal for s in d.fired] == [CIVIL_SCOPE]
    assert calls == []


async def test_no_sections_refuses():
    assert (await relevance_gate(CRIMINAL_Q, [])).abstained


@pytest.mark.parametrize("reply", [
    RuntimeError("groq down"),
    {"verdict": "yes", "sections": ["IPC 445"]},          # old schema
    {"answerable": "true", "sections": ["IPC 445"]},      # string, not bool
    ["not", "a", "dict"],
])
async def test_unusable_verdict_is_an_outage_not_a_refusal(verdict, reply):
    verdict(reply)
    with pytest.raises(LLMBusyError):
        await relevance_gate(CRIMINAL_Q, [_sec()])


async def test_decide_never_refuses_violence_and_asks_no_model(verdict):
    calls = verdict(_reply(answerable=False, sections=()))
    assert not (await decide("My husband beats me", [_sec(sim=0.10)])).abstained
    assert calls == []
    assert (await decide(CRIMINAL_Q, [_sec()])).abstained
