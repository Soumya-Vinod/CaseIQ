"""POST /legal/query in production's configuration (section lookup and LLM
relevance gate on), with retrieval and the model replaced by fakes."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import legal
from app.core.config import settings
from app.core.exceptions import LLMBusyError, register_exception_handlers
from app.core.ratelimit import limiter
from app.db.base import get_db
from app.models.legal import LegalQuery
from app.services.safety import CRISIS_MESSAGE

pytestmark = pytest.mark.integration

BUSY = {"error": {"code": "llm_temporarily_unavailable",
                  "message": "CaseIQ is busy, please try again in a minute."}}
SECTION = {"act": "BNS", "section": "303", "title": "Theft", "snippet": "Whoever commits theft",
           "similarity": 0.6, "lexical_hit": True}


class FakeModel:
    """Set an attribute to an exception to make that call fail."""

    sections: object = {"sections": []}
    verdict: object = {"asks_for": "x", "answerable": True, "sections": ["BNS 303"], "missing": ""}
    answer: object = {"conversational_summary": "The answer.", "structured_data": {}}

    def __init__(self):
        self.judged = []

    async def _reply(self, value):
        if isinstance(value, Exception):
            raise value
        return value

    async def identify_sections(self, _query, **_kwargs):
        return await self._reply(self.sections)

    async def judge_answerability(self, query, sections, **_kwargs):
        self.judged.append([s["section"] for s in sections])
        verdict = self.verdict(query, sections) if callable(self.verdict) else self.verdict
        return await self._reply(verdict)

    async def process_query(self, _query, *, language, history, **_kwargs):
        self.history = history
        return {**await self._reply(self.answer), "confidence_score": 0.6, "language": language,
                "is_followup": False, "redaction_map": {}}


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    for name in ("identify_sections", "judge_answerability", "process_query"):
        monkeypatch.setattr(legal.llm_service, name, getattr(fake, name))
    return fake


@pytest.fixture
async def ask(db, model, monkeypatch):
    sessions = async_sessionmaker(db.bind, expire_on_commit=False, class_=AsyncSession)

    async def session_per_request():
        async with sessions() as session:
            yield session
            await session.commit()

    async def search(*_args, **_kwargs):
        return [dict(SECTION)]

    monkeypatch.setattr(legal, "semantic_search", search)
    monkeypatch.setattr(settings, "DEMO_TRIM_MODE", True)  # no language or related-question calls
    monkeypatch.setattr(limiter, "enabled", False)

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(legal.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = session_per_request
    register_exception_handlers(app)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        async def post(query: str, **fields):
            return await client.post("/api/v1/legal/query", json={"query": query, **fields})
        yield post


@pytest.mark.parametrize("failing", ["verdict", "answer"])
async def test_model_failure_is_busy_never_a_refusal(ask, model, db, failing):
    setattr(model, failing, LLMBusyError())
    r = await ask("What is the punishment for theft?")
    assert (r.status_code, r.json()) == (503, BUSY)
    assert (await db.execute(select(LegalQuery))).first() is None


async def test_failed_lookup_alone_does_not_stop_an_answer(ask, model):
    model.sections = LLMBusyError()
    r = await ask("What is the punishment for theft?")
    assert r.status_code == 200
    assert r.json()["abstained"] is False


async def test_no_refusal_when_the_lookup_failed(ask, model):
    model.sections = LLMBusyError()
    model.verdict = {"answerable": False, "sections": [], "missing": "the offence"}
    r = await ask("What is the punishment for theft?")
    assert (r.status_code, r.json()) == (503, BUSY)


async def test_real_refusals_still_work(ask, model):
    model.verdict = {"answerable": False, "sections": [], "missing": "visa rules"}
    r = await ask("How do I get a visa?")
    assert r.status_code == 200
    assert r.json()["abstained"] is True


async def test_urgent_question_is_answered_without_a_date_prompt(ask):
    r = await ask("My husband beats me")
    assert r.status_code == 200
    assert r.json()["conversational_summary"].startswith("The answer.")
    assert r.json()["offer_incident_date"] is False


async def test_past_incident_is_answered_and_the_date_is_only_offered(ask, model):
    query = {"query": "Someone broke into my house last week", "session_id": "s1"}
    first = (await ask(**query)).json()
    assert first["conversational_summary"].startswith("The answer.")
    assert first["offer_incident_date"] is True

    dated = (await ask(**query, incident_date="2024-01-01")).json()
    assert "the older regime applied" in dated["conversational_summary"]
    assert dated["offer_incident_date"] is False
    # The same question with a date is not a follow-up to itself.
    assert model.history == []


@pytest.fixture
def two_topics(model, monkeypatch):
    """Search finds BNS 85 for cruelty, BNS 331 for anything else. A question is
    answerable only from the section it is about."""
    async def search(_db, query, **_kwargs):
        return [{**SECTION, "section": "85" if "dowry" in query else "331"}]

    def verdict(query, sections):
        about = "331" if "broke into" in query else "85" if "dowry" in query or "it" in query.split() else None
        found = any(s["section"] == about for s in sections)
        return {"answerable": found, "sections": [f"BNS {about}"] if found else [], "missing": ""}

    monkeypatch.setattr(legal, "semantic_search", search)
    model.verdict = verdict


async def test_a_new_topic_is_judged_on_its_own_sections(ask, model, two_topics):
    await ask("My husband asks for dowry", session_id="s")
    r = (await ask("Someone broke into my house", session_id="s")).json()
    assert (r["abstained"], r["sections_carried_forward"]) == (False, False)
    assert [s["section"] for s in r["legal_sections"]] == ["331"]
    assert model.judged == [["85"], ["331"]]


async def test_a_follow_up_is_answered_from_the_earlier_sections(ask, model, two_topics):
    await ask("My husband asks for dowry", session_id="s")
    r = (await ask("What happens if I report it ?", session_id="s")).json()
    assert (r["abstained"], r["sections_carried_forward"]) == (False, True)
    assert [s["section"] for s in r["legal_sections"]] == ["85"]


async def test_a_follow_up_the_earlier_sections_do_not_answer_gets_its_own(ask, model, two_topics):
    await ask("My husband asks for dowry", session_id="s")
    r = (await ask("Someone broke into my house, can I stop them", session_id="s")).json()
    assert (r["abstained"], r["sections_carried_forward"]) == (False, False)
    assert model.judged[1:] == [["85"], ["331"]]


async def test_date_is_not_offered_with_a_refusal(ask, model):
    model.verdict = {"answerable": False, "sections": [], "missing": "x"}
    r = await ask("My visa was rejected last week")
    assert r.json()["abstained"] is True
    assert r.json()["offer_incident_date"] is False


AT_RISK = {"sections": [], "at_risk": True}


async def test_the_model_can_ask_for_the_crisis_card(ask, model):
    model.sections = AT_RISK
    r = (await ask("I have been feeling very low since the case")).json()
    assert r["safety_response"] == "crisis_support" and r["can_ask_as_legal_question"] is True
    assert r["conversational_summary"] == CRISIS_MESSAGE
    assert [h["number"] for h in r["helplines"]] == ["14416", "112"]
    assert r["legal_sections"] == [] and r["structured_data"] == {}
    assert model.judged == []  # nothing is judged or written for someone who sees the card


async def test_a_person_can_go_on_to_the_legal_answer(ask, model):
    model.sections = AT_RISK
    query = {"query": "Someone broke into my house last week", "session_id": "s1"}
    await ask(**query)
    r = (await ask(**query, asked_as_legal_question=True)).json()
    assert r["safety_response"] is None and r["conversational_summary"].startswith("The answer.")
    assert r["helplines"][0]["number"] == "14416"  # the support line stays
    assert model.history == []  # not a follow-up to itself
    dated = (await ask(**query, asked_as_legal_question=True, incident_date="2024-01-01")).json()
    assert dated["safety_response"] is None and model.history == []


async def test_the_button_does_not_skip_the_patterns(ask, model):
    r = (await ask("I want to kill myself", asked_as_legal_question=True)).json()
    assert r["safety_response"] == "crisis_support" and r["can_ask_as_legal_question"] is False


@pytest.mark.parametrize("reply", [
    {"sections": [], "at_risk": False}, {"sections": []}, {"sections": [], "at_risk": "true"}, LLMBusyError(),
])
async def test_without_a_clear_yes_only_the_patterns_decide(ask, model, reply):
    model.sections = reply
    assert (await ask("What is the punishment for theft?")).json()["safety_response"] is None
    assert (await ask("I want to kill myself")).json()["safety_response"] == "crisis_support"
