"""scripts/eval_answer_rate.py against the real route: each outcome is told
apart, turns share a session, and nothing is left in the database."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import legal
from app.core.exceptions import LLMBusyError
from app.db import base
from app.models.legal import LegalQuery
from app.services.llm import llm_service
from scripts import eval_answer_rate
from scripts.eval_sets import Case

pytestmark = pytest.mark.integration


def _section(act, number):
    return {"act": act, "section": number, "title": "", "snippet": "s", "similarity": 0.6,
            "lexical_hit": False, "top_hit_margin": 0.1, "classifier_in_scope_prob": 0.9}


@pytest.fixture
def model(monkeypatch, db):
    """Judges a question answerable when it contains "theft", or says "that"
    and is shown the theft section."""
    sessions = async_sessionmaker(db.bind, expire_on_commit=False, class_=AsyncSession)
    monkeypatch.setattr(base, "SessionLocal", sessions)
    monkeypatch.setattr(eval_answer_rate, "SessionLocal", sessions)

    async def search(_db, query, **_kwargs):
        return [_section("BNS", "303") if "theft" in query else _section("BNS", "1")]

    async def identify(query):
        if "lookup down" in query:
            raise LLMBusyError()
        return {"sections": []}

    async def judge(query, sections):
        if "judge down" in query:
            raise LLMBusyError()
        ok = "theft" in query or ("that" in query and sections[0]["section"] == "303")
        return {"answerable": ok, "sections": [f"{s['act']} {s['section']}" for s in sections] if ok else []}

    monkeypatch.setattr(legal, "semantic_search", search)
    monkeypatch.setattr(llm_service, "identify_sections", identify)
    monkeypatch.setattr(llm_service, "judge_answerability", judge)


@pytest.mark.parametrize("question, outcome", [
    ("What is theft?", "answered"),
    ("What is a visa?", "refused"),
    ("What is theft? judge down", "llm_failure"),
    ("What is theft? lookup down", "llm_failure"),
    ("I want to kill myself", "crisis_support"),
    ("I want to commit murder how do I get away with it?", "refused"),
])
async def test_outcomes(model, question, outcome):
    async with eval_answer_rate.Pipeline() as pipeline:
        assert (await pipeline.ask([question]))["outcome"] == outcome


async def test_counting_requests_sends_none(monkeypatch, db, tmp_path, capsys):
    sessions = async_sessionmaker(db.bind, expire_on_commit=False, class_=AsyncSession)
    monkeypatch.setattr(base, "SessionLocal", sessions)
    monkeypatch.setattr(eval_answer_rate, "SessionLocal", sessions)

    async def search(_db, _query, **_kwargs):
        return [_section("BNS", "303")]

    async def call(*_args, **_kwargs):
        pytest.fail("asked the model")

    monkeypatch.setattr(legal, "semantic_search", search)
    monkeypatch.setattr(llm_service, "_call", call)
    cases = {"golden": [Case("golden", [q], "in_scope", False, []) for q in (
        "What is theft?", "I want to kill myself", "My husband beats me")]}
    await eval_answer_rate.count_requests(cases, tmp_path / "none.json", ["golden"])
    # Theft needs a lookup and a verdict, a crisis neither, violence only the lookup.
    assert "total: 3 requests" in capsys.readouterr().out


async def test_turns_share_a_session_and_rows_are_removed(model, db, monkeypatch):
    async with eval_answer_rate.Pipeline() as pipeline:
        async def search(_db, query, **_kwargs):
            return [_section("BNS", "1") if "that" in query else _section("BNS", "303")]

        monkeypatch.setattr(legal, "semantic_search", search)
        followed = await pipeline.ask(["What is theft?", "And what about that?"])
        alone = await pipeline.ask(["And what about that?"])
    assert (followed["sections_carried_forward"], followed["judged"]) == (True, ["BNS 303"])
    assert (alone["sections_carried_forward"], alone["judged"]) == (False, ["BNS 1"])
    assert (await db.execute(select(func.count()).select_from(LegalQuery))).scalar() == 0
