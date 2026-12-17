"""Reproduces the API findings in docs/review/full-review-2026-12.md by calling
the app in-process. Each line says OPEN (the defect is still there) or FIXED.

Covers COMP-02, COMP-03, SEC-01, SEC-02, SEC-03, SEC-06, API-01, API-02 and
CORP-03.

WRITES test rows, so it only runs against a throwaway database: the host must
be local and the database name must end in "_review". The user and complaints
it creates are deleted at the end; audit and query rows are left behind.
Groq is disabled, and error reports are captured in memory, never sent.

Usage (from caseiq-fastapi/, with POSTGRES_DB pointing at a migrated and
ingested throwaway database):
  python -m scripts.diagnostics.probe_api
"""
from __future__ import annotations

import asyncio
import tempfile
import uuid
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import sentry_sdk
from sentry_sdk.transport import Transport
from sqlalchemy import delete

from app.api.v1 import complaints as complaints_route
from app.core.config import settings
from app.core.security import create_access_token
from app.core.sentry import configure_sentry
from app.db.base import SessionLocal, engine
from app.main import app
from app.models.complaint import Complaint
from app.models.user import User
from app.services.llm import llm_service
from scripts.lib.production_guard import confirm_writable_target

KNOWLEDGE = "/api/v1/knowledge"
SEARCH = f"{KNOWLEDGE}/semantic-search"
QUERY = "/api/v1/legal/query"
LOGIN_ATTEMPTS = 25
MARKER = "punishment for theft"


def report(finding: str, defect_present: bool, detail: str) -> None:
    print(f"{'OPEN' if defect_present else 'FIXED':6} {finding:8} {detail}")


def refuse_unless_throwaway() -> None:
    url = urlsplit(settings.DATABASE_URL)
    if url.hostname not in ("localhost", "127.0.0.1") or not url.path.endswith("_review"):
        raise SystemExit('refusing: needs a local database whose name ends in "_review"')


class CapturingTransport(Transport):
    """Keeps error reports in memory instead of sending them."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict] = []

    def capture_envelope(self, envelope) -> None:
        event = envelope.get_event()
        if event:
            self.events.append(event)


def probe_error_reports() -> None:
    # Uses the app's own Sentry settings, so a scrubber added there shows up here.
    settings.SENTRY_DSN = "https://probe@localhost/1"
    configure_sentry()
    transport = CapturingTransport()
    sentry_sdk.get_client().transport = transport

    def fail(question: str) -> None:
        raise RuntimeError("probe")

    try:
        fail(f"What is the {MARKER}?")
    except RuntimeError as exc:
        sentry_sdk.capture_exception(exc)
    if not transport.events:
        raise SystemExit("SEC-06 probe captured no error report, so it proves nothing")
    report("SEC-06", MARKER in str(transport.events), "question text held in a local variable reaches the error report")


async def probe_validation(c: httpx.AsyncClient) -> None:
    requests = {
        "session_id of 200 characters": ("POST", QUERY, {"query": f"What is the {MARKER}?", "session_id": "s" * 200}),
        "top_k='abc'": ("POST", SEARCH, {"query": "theft", "top_k": "abc"}),
        "as_of='x'": ("POST", SEARCH, {"query": "theft", "as_of": "x"}),
        "limit=-1": ("GET", f"{KNOWLEDGE}/sections?limit=-1", None),
    }
    for label, (method, url, body) in requests.items():
        r = await c.request(method, url, json=body)
        report("API-01", r.status_code >= 500, f"{label}: {r.status_code}")
    r = await c.post(QUERY, json={"query": "    "})
    report("API-02", r.status_code == 200, f"blank question: {r.status_code}")


async def probe_past_date(c: httpx.AsyncClient) -> None:
    r = await c.post(SEARCH, json={"query": MARKER, "as_of": "2024-08-01", "top_k": 10})
    acts = sorted({s["act"] for s in r.json()})
    report("CORP-03", "BNS" not in acts, f"theft as of 2024-08-01 returns only: {', '.join(acts)}")


async def probe_rate_limit_key(c: httpx.AsyncClient) -> None:
    async def remaining(addresses: list[str]) -> list[str | None]:
        out = []
        for ip in addresses:
            r = await c.post(SEARCH, json={"query": ""}, headers={"x-forwarded-for": ip})
            out.append(r.headers.get("x-ratelimit-remaining"))
        return out

    rotating = await remaining([f"203.0.113.{i}" for i in range(1, 4)])
    fixed = await remaining(["198.51.100.1"] * 3)
    report("SEC-01", len(set(rotating)) == 1, f"remaining with a changing header {rotating}, same header {fixed}")


async def probe_sessions(c: httpx.AsyncClient, email: str, tokens: dict) -> None:
    headers = {"authorization": f"Bearer {tokens['access']}"}
    r = await c.post("/api/v1/auth/change-password", headers=headers,
                     json={"old_password": "password123", "new_password": "password456"})
    r.raise_for_status()
    access = (await c.get("/api/v1/auth/me", headers=headers)).status_code
    refresh = (await c.post("/api/v1/auth/refresh", json={"refresh": tokens["refresh"]})).status_code
    report("SEC-02", 200 in (access, refresh),
           f"after a password change, old access token: {access}, old refresh token: {refresh}")

    codes = [(await c.post("/api/v1/auth/login", json={"email": email, "password": "wrong"})).status_code
             for _ in range(LOGIN_ATTEMPTS)]
    report("SEC-03", 429 not in codes, f"{LOGIN_ATTEMPTS} wrong passwords: statuses {sorted(set(codes))}")


async def probe_complaints(c: httpx.AsyncClient, user_id: uuid.UUID, media: Path) -> None:
    async def add(pdf_path: str | None) -> uuid.UUID:
        async with SessionLocal() as db:
            row = Complaint(
                user_id=user_id, complaint_type="fir", complainant_name="Probe", complainant_address="Probe",
                incident_date=date(2026, 1, 1), incident_location="Probe", incident_description="Probe",
                generated_draft="Probe draft", pdf_path=pdf_path,
            )
            db.add(row)
            await db.commit()
            return row.id

    (media / "complaints").mkdir(parents=True)
    (media / "complaints" / "probe.pdf").write_bytes(b"%PDF-1.4 probe")
    owned = await add("complaints/probe.pdf")
    r = await c.get(f"/api/v1/complaints/{owned}/download")
    report("COMP-03", r.status_code == 200, f"logged-out download of another user's complaint: {r.status_code}")

    # Same as a restart on a host whose disk is wiped: the row is there, the file is not.
    headers = {"authorization": f"Bearer {create_access_token(str(user_id))}"}
    missing = await add(None)
    r = await c.get(f"/api/v1/complaints/{missing}/download", headers=headers)
    report("COMP-02", r.status_code >= 500, f"owner's download when the file is missing: {r.status_code}")


async def main() -> None:
    refuse_unless_throwaway()
    confirm_writable_target("probe_api")
    llm_service._groq_keys.clear()

    probe_error_reports()

    email = f"probe-{uuid.uuid4().hex[:8]}@example.com"
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    with tempfile.TemporaryDirectory() as tmp:
        complaints_route.MEDIA_ROOT = Path(tmp)
        async with httpx.AsyncClient(transport=transport, base_url="http://probe") as c:
            await probe_validation(c)
            await probe_past_date(c)
            await probe_rate_limit_key(c)

            r = await c.post("/api/v1/auth/register",
                             json={"email": email, "full_name": "Probe User", "password": "password123"})
            r.raise_for_status()
            user_id = uuid.UUID(r.json()["user"]["id"])
            try:
                await probe_complaints(c, user_id, Path(tmp))
                await probe_sessions(c, email, r.json()["tokens"])
            finally:
                async with SessionLocal() as db:
                    await db.execute(delete(Complaint).where(Complaint.user_id == user_id))
                    await db.execute(delete(User).where(User.id == user_id))
                    await db.commit()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
