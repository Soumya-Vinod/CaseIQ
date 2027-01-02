"""Complaint PDF downloads, over real HTTP requests.

Each request gets its own database session, so complaints are reloaded from
Postgres the way a later request sees them in production.
"""
from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import complaints
from app.core import security
from app.core.exceptions import register_exception_handlers
from app.core.ratelimit import limiter
from app.core.security import create_access_token
from app.db.base import get_db
from app.models.complaint import Complaint
from app.models.user import User

pytestmark = pytest.mark.integration

PAYLOAD = {
    "complaint_type": "fir",
    "complainant_name": "Test Person",
    "complainant_address": "Test address",
    "incident_date": "2026-01-01",
    "incident_location": "Test location",
    "incident_description": "Test description",
}


@pytest.fixture
async def client(db, monkeypatch, tmp_path):
    sessions = async_sessionmaker(db.bind, expire_on_commit=False, class_=AsyncSession)

    async def session_per_request():
        async with sessions() as session:
            yield session
            await session.commit()

    async def no_sections(*_args, **_kwargs):
        return []

    async def names_nothing(_narrative, **_kwargs):
        return {"sections": []}

    async def no_parts(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(complaints, "MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(complaints, "semantic_search", no_sections)
    monkeypatch.setattr(complaints.llm_service, "identify_sections", names_nothing)
    monkeypatch.setattr(complaints.llm_service, "complaint_letter_parts", no_parts)
    monkeypatch.setattr(limiter, "enabled", False)

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(complaints.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = session_per_request
    register_exception_handlers(app)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _user(db) -> dict[str, str]:
    """A saved user's login header."""
    user = User(email=f"{uuid4().hex}@example.com", full_name="Test User", hashed_password="x")
    db.add(user)
    await db.commit()
    return {"authorization": f"Bearer {create_access_token(str(user.id))}"}


async def _create(client, headers=None) -> dict:
    r = await client.post("/api/v1/complaints", json=PAYLOAD, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _path(complaint: dict) -> str:
    return f"/api/v1/complaints/{complaint['id']}/download"


def _assert_pdf(response) -> None:
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF")


async def test_pdf_is_rebuilt_after_its_file_is_lost(client, tmp_path):
    complaint = await _create(client)
    pdf = tmp_path / "complaints" / f"complaint_{complaint['id']}.pdf"
    pdf.unlink()

    _assert_pdf(await client.get(complaint["download_url"]))
    assert pdf.exists()


async def test_owner_downloads_with_login_only(client, db):
    headers = await _user(db)
    _assert_pdf(await client.get(_path(await _create(client, headers)), headers=headers))


async def test_id_alone_is_not_enough(client, db):
    owned = await _create(client, await _user(db))
    anonymous = await _create(client)
    someone_else = await _user(db)

    for complaint in (owned, anonymous):
        for headers in (None, someone_else, {"authorization": "Bearer invalid"}):
            r = await client.get(_path(complaint), headers=headers)
            assert r.status_code == 404
            assert r.json()["error"]["code"] == "not_found"


async def test_creation_link_works_without_a_login_header(client, db):
    # The web page opens the link in a new tab, which sends no login header.
    for headers in (None, await _user(db)):
        complaint = await _create(client, headers)
        _assert_pdf(await client.get(complaint["download_url"]))


async def test_altered_or_borrowed_link_is_refused(client, db):
    headers = await _user(db)
    first, second = await _create(client, headers), await _create(client, headers)
    token = first["download_url"].split("token=")[1]
    access_token = headers["authorization"].removeprefix("Bearer ")

    altered = ("B" if token[0] != "B" else "C") + token[1:]
    attempts = ((first, altered), (first, ""), (first, access_token), (second, token))
    for complaint, bad_token in attempts:
        r = await client.get(_path(complaint), params={"token": bad_token})
        assert r.status_code == 404


async def test_expired_link_is_refused(client, db, monkeypatch):
    monkeypatch.setattr(security, "DOWNLOAD_LINK_LIFETIME", timedelta(seconds=-1))
    headers = await _user(db)
    complaint = await _create(client, headers)

    assert (await client.get(complaint["download_url"])).status_code == 404
    # The owner is not locked out by an expired link.
    _assert_pdf(await client.get(complaint["download_url"], headers=headers))


async def test_history_gives_the_owner_a_new_link(client, db, monkeypatch):
    headers = await _user(db)
    with monkeypatch.context() as expired:
        expired.setattr(security, "DOWNLOAD_LINK_LIFETIME", timedelta(seconds=-1))
        first, second = await _create(client, headers), await _create(client, headers)
    assert (await client.get(first["download_url"])).status_code == 404

    r = await client.get("/api/v1/complaints/history", headers=headers)
    assert r.status_code == 200
    assert [c["id"] for c in r.json()] == [second["id"], first["id"]]  # newest first
    for complaint in r.json():
        assert complaint["download_url"].startswith(_path(complaint) + "?token=")
        _assert_pdf(await client.get(complaint["download_url"]))


async def test_history_has_only_your_own_complaints(client, db):
    await _create(client)
    await _create(client, await _user(db))
    r = await client.get("/api/v1/complaints/history", headers=await _user(db))
    assert r.json() == []
    assert (await client.get("/api/v1/complaints/history")).status_code == 401


async def test_history_has_no_link_without_a_pdf(client, db):
    headers = await _user(db)
    complaint = await _create(client, headers)
    row = await db.get(Complaint, UUID(complaint["id"]))
    row.pdf_path = None
    await db.commit()
    (only,) = (await client.get("/api/v1/complaints/history", headers=headers)).json()
    assert (only["pdf_available"], only["download_url"]) == (False, None)


async def test_download_link_is_not_a_login(client):
    token = (await _create(client))["download_url"].split("token=")[1]
    r = await client.get("/api/v1/complaints/history", headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 401


async def test_unknown_complaint_is_not_found(client, db):
    missing = {"id": uuid4()}
    r = await client.get(_path(missing), headers=await _user(db))
    assert r.status_code == 404


async def test_download_marks_the_complaint_downloaded(client, db):
    complaint = await _create(client)
    await client.get(complaint["download_url"])
    row = await db.get(Complaint, UUID(complaint["id"]))
    assert row.status == "downloaded"
