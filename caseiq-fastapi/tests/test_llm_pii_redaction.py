"""Verifies PII redaction actually happens at the Groq egress boundary
(app.services.llm), not just that the pii_redaction module works in
isolation (see tests/test_pii_redaction.py). Mocks LLMService._call so
these run with no real Groq API key and no network access -- what matters
here is what CaseIQ SENDS to that call, and what it hands back afterward.
"""
import json

import pytest

from app.services.llm import LLMService
from app.services.pii_redaction import restore_deep, restore_text


@pytest.mark.asyncio
async def test_process_query_redacts_before_egress(monkeypatch):
    svc = LLMService()
    sent_messages = []

    async def fake_call(messages, *, temperature=None, max_tokens=3000, **_options):
        sent_messages.extend(messages)
        return json.dumps({
            "conversational_summary": "Contact [PHONE_1] for next steps.",
            "structured_data": {"laws_applicable": []},
        })

    monkeypatch.setattr(svc, "_call", fake_call)

    result = await svc.process_query(
        "My phone is 9876543210, what is the punishment for theft?",
        language="en", history=[], rag_context="", retrieval_strength=0.5,
    )

    # The raw phone number must never appear in what was sent to Groq.
    sent_text = json.dumps(sent_messages)
    assert "9876543210" not in sent_text
    assert "[PHONE_1]" in sent_text


@pytest.mark.asyncio
async def test_process_query_returns_redacted_result_and_a_separate_restore_map(monkeypatch):
    """FIXED 2026-09-06 (checklist item 6, Phase A): process_query used to
    restore internally and return only the restored text -- which is
    exactly what app.api.v1.legal then persisted, meaning every stored
    answer carried whatever PII the model echoed back. It now returns the
    REDACTED text as the primary result (what's honest to store) plus a
    separate `redaction_map` the CALLER uses to build a restored copy for
    the one live HTTP response, without that copy ever being stored. See
    docs/evaluation.md for the storage-vs-live-response split this tests.
    """
    svc = LLMService()

    async def fake_call(messages, *, temperature=None, max_tokens=3000, **_options):
        return json.dumps({
            "conversational_summary": "Contact [PHONE_1] for next steps.",
            "structured_data": {"laws_applicable": [], "your_rights": [{"explanation": "Call [PHONE_1]."}]},
        })

    monkeypatch.setattr(svc, "_call", fake_call)

    result = await svc.process_query(
        "My phone is 9876543210, what is the punishment for theft?",
        language="en", history=[], rag_context="", retrieval_strength=0.5,
    )

    # What's returned as the primary result -- and therefore what
    # app.api.v1.legal stores -- is REDACTED, tokens intact.
    assert "[PHONE_1]" in result["conversational_summary"]
    assert "9876543210" not in result["conversational_summary"]
    assert "9876543210" not in json.dumps(result["structured_data"])

    # The caller restores separately, from the returned map, for the live
    # response only -- exactly what app.api.v1.legal now does.
    assert result["redaction_map"] == {"[PHONE_1]": "9876543210"}
    restored_summary = restore_text(result["conversational_summary"], result["redaction_map"])
    restored_structured = restore_deep(result["structured_data"], result["redaction_map"])
    assert restored_summary == "Contact 9876543210 for next steps."
    assert restored_structured["your_rights"][0]["explanation"] == "Call 9876543210."


@pytest.mark.asyncio
async def test_process_query_redaction_map_is_empty_when_nothing_redacted(monkeypatch):
    svc = LLMService()

    async def fake_call(messages, *, temperature=None, max_tokens=3000, **_options):
        return json.dumps({"conversational_summary": "ok", "structured_data": {}})

    monkeypatch.setattr(svc, "_call", fake_call)

    result = await svc.process_query(
        "What is the punishment for theft?",
        language="en", history=[], rag_context="", retrieval_strength=0.5,
    )
    assert result["redaction_map"] == {}


@pytest.mark.asyncio
async def test_process_query_with_no_pii_sends_query_unchanged(monkeypatch):
    svc = LLMService()
    sent_messages = []

    async def fake_call(messages, *, temperature=None, max_tokens=3000, **_options):
        sent_messages.extend(messages)
        return json.dumps({"conversational_summary": "ok", "structured_data": {}})

    monkeypatch.setattr(svc, "_call", fake_call)

    await svc.process_query(
        "What is the punishment for theft?",
        language="en", history=[], rag_context="", retrieval_strength=0.5,
    )
    assert any(
        "What is the punishment for theft?" in m["content"] for m in sent_messages
    )


@pytest.mark.asyncio
async def test_process_query_redacts_conversation_history_too(monkeypatch):
    svc = LLMService()
    sent_messages = []

    async def fake_call(messages, *, temperature=None, max_tokens=3000, **_options):
        sent_messages.extend(messages)
        return json.dumps({"conversational_summary": "ok", "structured_data": {}})

    monkeypatch.setattr(svc, "_call", fake_call)

    history = [
        {"role": "user", "content": "My name is Ramesh Kumar, my phone was stolen"},
        {"role": "assistant", "content": "..."},
        {"role": "user", "content": "My name is Ramesh Kumar, my phone was stolen"},
        {"role": "assistant", "content": "..."},
    ]
    await svc.process_query(
        "what is the punishment for theft", language="en", history=history,
        rag_context="", retrieval_strength=0.5,
    )
    sent_text = json.dumps(sent_messages)
    assert "Ramesh Kumar" not in sent_text
    assert "[NAME_1]" in sent_text


@pytest.mark.asyncio
async def test_complaint_letter_parts_send_no_name_address_or_phone_and_restore(monkeypatch):
    svc = LLMService()
    sent_prompts = []

    async def fake_call(messages, *, temperature=None, max_tokens=3000, **_options):
        sent_prompts.append("\n".join(m["content"] for m in messages))
        return json.dumps({"what_happened": "He threatened me on [PHONE_1].", "sections": []})

    monkeypatch.setattr(svc, "_call", fake_call)

    form = {
        "complainant_name": "Priya Sharma",
        "complainant_address": "12 Gandhi Road, Nagpur",
        "complainant_phone": "9876543210",
        "incident_date": "2026-12-10",
        "incident_description": "The accused threatened me on 9123456789.",
    }
    parts = await svc.complaint_letter_parts(form, [])

    prompt_sent = sent_prompts[0]
    assert "The accused threatened me on [PHONE_1]." in prompt_sent
    # The letter's name and address lines are filled in by the server, so they are never sent.
    for detail in ("Priya Sharma", "12 Gandhi Road, Nagpur", "9876543210", "9123456789"):
        assert detail not in prompt_sent
    # Restored in the part the user sees.
    assert parts["what_happened"] == "He threatened me on 9123456789."


@pytest.mark.asyncio
async def test_complaint_letter_parts_with_no_pii_are_unchanged(monkeypatch):
    svc = LLMService()
    reply = {"what_happened": "My purse was stolen.", "request": "Please register it.",
             "sections": []}

    async def fake_call(messages, *, temperature=None, max_tokens=3000, **_options):
        return json.dumps(reply)

    monkeypatch.setattr(svc, "_call", fake_call)
    form = {"incident_date": "2026-12-10", "incident_description": "My purse was stolen."}
    assert await svc.complaint_letter_parts(form, []) == reply
