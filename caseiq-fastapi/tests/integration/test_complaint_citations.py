"""Complaint drafts use the same answer gate as questions (COMP-01)."""
from __future__ import annotations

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
        async def verdict(_narrative, _sections):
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
    async def down(_narrative):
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
