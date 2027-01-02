"""Complaint drafts use the same answer gate as questions (COMP-01), and the
letter is built from the form (COMP-06 to COMP-08)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.api.v1 import complaints
from app.core.exceptions import LLMBusyError
from app.models.complaint import Complaint
from app.services.section_lookup import LookupResult
from tests.integration.test_complaint_downloads import PAYLOAD, client  # noqa: F401

pytestmark = pytest.mark.integration

SECTION = {"act": "BNS", "section": "303", "title": "Theft", "snippet": "Whoever commits theft",
           "similarity": 0.4, "lexical_hit": False}


@pytest.fixture
def judge(client, monkeypatch):  # noqa: F811
    async def search(*_args, **_kwargs):
        return [dict(SECTION)]

    def reply(value):
        async def verdict(_narrative, _sections, **_kwargs):
            if isinstance(value, Exception):
                raise value
            return value
        monkeypatch.setattr(complaints.llm_service, "judge_answerability", verdict)

    monkeypatch.setattr(complaints, "semantic_search", search)
    return reply


@pytest.mark.parametrize("answerable", [True, False])
async def test_the_gate_decides_which_citations_a_draft_keeps(client, judge, answerable):  # noqa: F811
    judge({"answerable": answerable, "sections": ["BNS 303"] if answerable else [], "missing": ""})
    r = await client.post("/api/v1/complaints", json=PAYLOAD)
    assert r.status_code == 201, r.text
    assert [s["section"] for s in r.json()["legal_sections"]] == (["303"] if answerable else [])
    assert r.json()["grounded"] is answerable


async def test_sections_named_for_the_narrative_reach_the_gate(client, judge, monkeypatch):  # noqa: F811
    async def lookup(*_args, **_kwargs):
        return LookupResult(sections=[{**SECTION, "section": "316"}])

    monkeypatch.setattr(complaints, "lookup_sections", lookup)
    judge({"answerable": True, "sections": ["BNS 316"], "missing": ""})
    r = await client.post("/api/v1/complaints", json=PAYLOAD)
    assert [s["section"] for s in r.json()["legal_sections"]] == ["316", "303"]


async def test_no_uncited_draft_when_the_lookup_failed(client, judge, monkeypatch, db):  # noqa: F811
    async def down(_narrative, **_kwargs):
        raise LLMBusyError()

    monkeypatch.setattr(complaints.llm_service, "identify_sections", down)
    judge({"answerable": False, "sections": [], "missing": "the offence"})
    r = await client.post("/api/v1/complaints", json=PAYLOAD)
    assert r.status_code == 503
    assert (await db.execute(select(Complaint))).first() is None


async def test_an_unreachable_model_is_an_error_not_an_uncited_draft(client, judge, db):  # noqa: F811
    judge(LLMBusyError())
    r = await client.post("/api/v1/complaints", json=PAYLOAD)
    assert r.status_code == 503
    assert (await db.execute(select(Complaint))).first() is None


async def test_a_future_incident_date_is_refused_and_nothing_is_saved(client, db):  # noqa: F811
    tomorrow = complaints.complaint_letter.today_in_india() + timedelta(days=1)
    future = {**PAYLOAD, "incident_date": tomorrow.isoformat()}
    r = await client.post("/api/v1/complaints", json=future)
    assert r.status_code == 422
    assert r.json()["error"]["message"] == "The incident date can't be in the future."
    assert (await db.execute(select(Complaint))).first() is None


@pytest.fixture
def parts(client, judge, monkeypatch):  # noqa: F811
    """parts(reply) -> what the drafting model returns; .offered: the sections it was offered."""
    offered: list[list[str]] = []

    def reply_with(reply):
        async def letter_parts(_form, allowed):
            offered.append([f"{s['act']} {s['section']}" for s in allowed])
            if isinstance(reply, Exception):
                raise reply
            return reply
        monkeypatch.setattr(complaints.llm_service, "complaint_letter_parts", letter_parts)

    reply_with.offered = offered
    return reply_with


async def test_the_draft_is_a_letter_citing_only_matching_current_law(client, judge, parts, db,  # noqa: F811
                                                                     monkeypatch):
    async def search(*_args, **_kwargs):
        return [dict(SECTION), {**SECTION, "section": "137", "title": "Kidnapping"},
                {**SECTION, "act": "IPC", "section": "379", "title": "Theft"},
                {**SECTION, "act": "BNSS", "section": "51", "title": "Medical examination"}]

    monkeypatch.setattr(complaints, "semantic_search", search)
    judge({"answerable": True, "sections": ["BNS 303"], "missing": ""})
    # The model picks the section that matches; kidnapping was offered but not picked.
    parts({"what_happened": "Test description.", "offence": "theft", "sections": ["BNS 303"]})
    r = await client.post("/api/v1/complaints", json=PAYLOAD)
    assert r.status_code == 201, r.text
    draft = r.json()["generated_draft"]
    assert draft.startswith("To,\nThe Station House Officer,")
    assert "Section 303 of the Bharatiya Nyaya Sanhita, 2023" in draft
    for absent in ("137", "379", "Indian Penal Code", "Section 51"):
        assert absent not in draft
    # Only the incident date's offence Act is offered to the model.
    assert parts.offered == [["BNS 303", "BNS 137"]]
    saved = (await db.execute(select(Complaint))).scalar_one()
    assert saved.applicable_sections == ["BNS 303"]


async def test_the_letter_is_written_when_the_drafting_model_is_busy(client, judge, parts):  # noqa: F811
    judge({"answerable": True, "sections": ["BNS 303"], "missing": ""})
    parts(LLMBusyError())
    r = await client.post("/api/v1/complaints", json=PAYLOAD)
    assert r.status_code == 201, r.text
    assert "Test description." in r.json()["generated_draft"]
    assert "[fill in: BNS section" in r.json()["generated_draft"]


async def test_a_complaint_is_looked_up_without_the_at_risk_question(client, judge, monkeypatch):  # noqa: F811
    """The form does not use the answer, and asking changes which sections are named."""
    asked = []

    async def identify(_narrative, *, ask_risk=True):
        asked.append(ask_risk)
        return {"sections": []}

    monkeypatch.setattr(complaints.llm_service, "identify_sections", identify)
    judge({"answerable": True, "sections": ["BNS 303"], "missing": ""})
    await client.post("/api/v1/complaints", json=PAYLOAD)
    assert asked == [False]
