"""Structured model replies: JSON mode is requested, and a reply that still
cannot be used is an outage (503), never raw text shown to the user."""
from __future__ import annotations

import json

import pytest

from app.core.exceptions import LLMBusyError
from app.services.llm import LLMService

SECTION = {"act": "BNS", "section": "303", "title": "Theft", "snippet": "s", "text": "t"}


def _ask(service: LLMService):
    return service.process_query(
        "What is theft?", language="en", history=[], rag_context="", retrieval_strength=0.5
    )


STRUCTURED_CALLS = {
    "answer": _ask,
    "verdict": lambda s: s.judge_answerability("What is theft?", [SECTION]),
    "lookup": lambda s: s.identify_sections("What is theft?"),
    "timeline": lambda s: s.generate_timeline("What is theft?", [SECTION]),
    "letter": lambda s: s.complaint_letter_parts(
        {"incident_date": "2026-12-10", "incident_description": "My purse was stolen."},
        [{"act": "BNS", "section": "303", "title_plain": "theft"}]),
}


@pytest.fixture
def service(monkeypatch):
    service = LLMService()

    def reply_with(text: str) -> LLMService:
        async def call(messages, *, json_mode=False, **_options):
            service.sent.append((messages, json_mode))
            return text

        service.sent = []
        monkeypatch.setattr(service, "_call", call)
        return service

    return reply_with


@pytest.mark.parametrize("name", STRUCTURED_CALLS)
@pytest.mark.parametrize("reply", ['{"conversational_summary": "Cut off', "plain text", "[1, 2]", ""])
async def test_unusable_reply_is_busy(service, name, reply):
    with pytest.raises(LLMBusyError):
        await STRUCTURED_CALLS[name](service(reply))


@pytest.mark.parametrize("reply", [
    {}, {"conversational_summary": ""}, {"conversational_summary": {"text": "x"}},
    {"conversational_summary": "x", "structured_data": ["not an object"]},
])
async def test_answer_with_the_wrong_shape_is_busy(service, reply):
    with pytest.raises(LLMBusyError):
        await _ask(service(json.dumps(reply)))


async def test_answer_without_details_is_still_an_answer(service):
    result = await _ask(service('{"conversational_summary": "Hello."}'))
    assert (result["conversational_summary"], result["structured_data"]) == ("Hello.", {})


@pytest.mark.parametrize("name", STRUCTURED_CALLS)
async def test_structured_calls_request_json_mode(service, name):
    s = service('{"conversational_summary": "x", "stages": []}')
    await STRUCTURED_CALLS[name](s)
    [(messages, json_mode)] = s.sent
    assert json_mode
    # Groq rejects JSON mode unless the messages mention JSON.
    assert "json" in " ".join(m["content"] for m in messages).lower()


async def test_related_questions(service):
    s = service('{"questions": ["a?", "b?", "c?"]}')
    assert await s.related_questions("q", "a") == ["a?", "b?", "c?"]
    # Optional extras: a bad reply must not fail an answer already generated.
    assert await service("broken").related_questions("q", "a") == []


async def test_complaint_letter_parts_are_a_json_reply(service):
    s = service('{"what_happened": "My purse was stolen.", "sections": ["BNS 303"]}')
    parts = await STRUCTURED_CALLS["letter"](s)
    assert parts == {"what_happened": "My purse was stolen.", "sections": ["BNS 303"]}
    assert s.sent[0][1] is True
