"""Error reports must not carry what a user typed, or a download token.

Uses the app's own Sentry settings and the real FastAPI integration. Reports
are kept in memory and never sent.
"""
from __future__ import annotations

import asyncpg
import groq
import httpx
import pytest
import sentry_sdk
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from sentry_sdk.transport import Transport
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.sentry import configure_sentry

SECRET = "private-text-123"


class _Body(BaseModel):
    query: str


class _InMemoryTransport(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict] = []

    def capture_envelope(self, envelope) -> None:
        if event := envelope.get_event():
            self.events.append(event)


@pytest.fixture
def reports(monkeypatch):
    monkeypatch.setattr(settings, "SENTRY_DSN", "https://test@localhost/1")
    configure_sentry()
    transport = _InMemoryTransport()
    sentry_sdk.get_client().transport = transport
    yield transport.events
    sentry_sdk.init(dsn=None)


@pytest.fixture
async def client(reports):
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/download")
    async def download(token: str):
        raise RuntimeError("failed")

    @app.post("/question")
    async def question(body: _Body):
        raise RuntimeError("failed")

    @app.post("/database")
    async def database(body: _Body):
        cause = asyncpg.DataError(f"invalid input for query argument $1: {body.query}")
        raise DBAPIError("INSERT INTO t VALUES ($1)", (body.query,), cause) from cause

    @app.post("/groq")
    async def groq_error(body: _Body):
        response = httpx.Response(400, request=httpx.Request("POST", "https://groq.test"))
        raise groq.BadRequestError(f"failed_generation: {body.query}", response=response, body=None)

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_download_token_is_not_reported(client, reports):
    r = await client.get(f"/download?token={SECRET}")
    assert r.status_code == 500
    assert reports, "nothing was captured, so this test would prove nothing"
    assert SECRET not in str(reports)


@pytest.mark.parametrize("path", ["/question", "/database", "/groq"])
async def test_question_text_is_not_reported(client, reports, path):
    r = await client.post(path, json={"query": SECRET})
    assert r.status_code == 500
    assert reports, "nothing was captured, so this test would prove nothing"
    assert SECRET not in str(reports)


async def test_report_still_says_what_failed_and_where(client, reports):
    await client.get("/download?token=x")
    error = reports[0]["exception"]["values"][-1]
    assert (error["type"], error["value"]) == ("RuntimeError", "failed")
    assert any(f["function"] == "download" for f in error["stacktrace"]["frames"])
    assert reports[0]["request"]["url"] == "http://test/download"
