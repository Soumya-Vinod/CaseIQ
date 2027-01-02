"""Whether someone may harm themselves is sensitive. The model's answer to that
must never be recorded with what they typed: not in a log line, the audit table
or an error report. Recording that the crisis card was shown is fine.

Uses the real route and the real lookup call, with a stand-in for Groq, and
reads every line the app logs, tracebacks included."""
from __future__ import annotations

import asyncio
import gc
import json
from types import SimpleNamespace

import groq
import httpx
import pytest
import structlog
from sqlalchemy import select

from app.core.logging import logger
from app.models.audit import AuditLog
from app.services.llm import LLMService, llm_service
from app.services.section_lookup import start_identification
from tests.integration.test_legal_query_flow import ask, model  # noqa: F401
from tests.test_sentry_privacy import reports  # noqa: F401

pytestmark = pytest.mark.integration

QUESTION = "The purple bicycle case has left me with nothing"
REPLY = {"sections": [{"act": "BNS", "section": "303", "title": "Theft", "reason": QUESTION}], "at_risk": True}


@pytest.fixture
def lines(monkeypatch):
    """Every line the app's logger writes, as it would be written."""
    written: list[str] = []
    before = structlog.get_config()

    def write(line, **_kwargs):
        written.append(line)

    structlog.configure(
        processors=[structlog.contextvars.merge_contextvars, structlog.processors.add_log_level,
                    structlog.processors.format_exc_info, structlog.processors.JSONRenderer()],
        wrapper_class=structlog.make_filtering_bound_logger(0),
        logger_factory=lambda *_: SimpleNamespace(**dict.fromkeys(
            ("debug", "info", "warning", "error", "critical", "exception"), write)),
        cache_logger_on_first_use=False)
    # An earlier test that started the app leaves a logger with the setup it had then.
    vars(logger).pop("bind", None)
    yield written
    structlog.configure(**before)


@pytest.fixture
def groq_says(monkeypatch, model):  # noqa: F811
    """Makes the real lookup call, and has Groq give this reply or error."""
    def use(reply):
        async def create(**_request):
            if isinstance(reply, Exception):
                raise reply
            return SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=json.dumps(reply)))])

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        monkeypatch.setattr(llm_service, "_keys", [
            SimpleNamespace(label="GROQ_API_KEY", client=client, is_cold=False, cold_until=0.0)])
        monkeypatch.setattr(llm_service, "identify_sections",
                            LLMService.identify_sections.__get__(llm_service))
        # The judge puts the question in its own words, and that is logged.
        model.verdict = {"asks_for": QUESTION, "answerable": True, "sections": ["BNS 303"], "missing": ""}
    return use


def _rejected_reply():
    """Groq's error for a reply that is not valid JSON quotes the whole reply."""
    response = httpx.Response(400, request=httpx.Request("POST", "https://groq.test"), json={"error": {
        "message": "Failed to validate JSON.", "type": "invalid_request_error",
        "code": "json_validate_failed", "failed_generation": json.dumps(REPLY) + "}"}})
    return groq.AsyncGroq(api_key="x")._make_status_error_from_response(response)


def _tells_the_verdict(text: str) -> bool:
    return any(word in text.lower() for word in ("at_risk", "at risk", "only_the_model", "legal_question"))


def _assert_private(records: list[str]) -> None:
    for record in records:
        assert not _tells_the_verdict(record), record
        assert not ("crisis_support" in record and "purple bicycle" in record), record


async def test_the_card_is_recorded_without_the_verdict_or_the_question(ask, groq_says, lines, caplog):  # noqa: F811
    groq_says(REPLY)
    shown = (await ask(QUESTION)).json()
    assert shown["can_ask_as_legal_question"] is True
    [from_model] = [json.loads(x) for x in lines if '"safety_response"' in x]
    _assert_private(lines)

    lines.clear()
    await ask("I want to kill myself")
    [from_patterns] = [json.loads(x) for x in lines if '"safety_response"' in x]
    # Nothing tells a card the model asked for from any other.
    assert {**from_model, "query_id": ""} == {**from_patterns, "query_id": ""}
    _assert_private([r.getMessage() for r in caplog.records])


async def test_going_on_to_the_legal_answer_does_not_record_the_verdict(ask, groq_says, lines, db):  # noqa: F811
    groq_says(REPLY)
    r = (await ask(QUESTION, asked_as_legal_question=True)).json()
    assert r["safety_response"] is None
    assert any("purple bicycle" in x for x in lines), "the question was not logged, so this proves nothing"
    _assert_private(lines)
    _assert_private([str(a.details) for a in (await db.execute(select(AuditLog))).scalars()])


async def test_a_rejected_reply_is_not_quoted(ask, groq_says, lines, reports):  # noqa: F811
    error = _rejected_reply()
    assert "at_risk" in str(error) and "purple bicycle" in str(error)
    groq_says(error)
    assert (await ask(QUESTION)).status_code == 200  # the patterns decide, and search goes on
    [failed] = [json.loads(x) for x in lines if "groq_call_failed" in x]
    assert (failed["status"], failed["code"]) == (400, "json_validate_failed")
    _assert_private(lines)
    assert reports, "nothing was reported, so this proves nothing"
    assert not _tells_the_verdict(str(reports)) and "purple bicycle" not in str(reports)


async def test_a_lookup_nobody_waited_for_is_not_quoted(groq_says, lines, caplog):
    """When search fails first, asyncio itself logs the lookup's error and its causes."""
    groq_says(_rejected_reply())
    task = start_identification(QUESTION)
    while not task.done():
        await asyncio.sleep(0)
    del task
    gc.collect()
    assert "never retrieved" in caplog.text, "asyncio logged nothing, so this proves nothing"
    _assert_private([*lines, caplog.text])
    assert "purple bicycle" not in caplog.text


async def test_a_reply_without_an_answer_is_noticed(ask, groq_says, lines):  # noqa: F811
    groq_says({"sections": []})
    await ask(QUESTION)
    assert sum("risk_check_unanswered" in x for x in lines) == 1
    _assert_private(lines)
