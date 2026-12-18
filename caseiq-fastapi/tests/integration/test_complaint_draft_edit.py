"""Editing the letter on the complaint page: who may save it, what is
accepted, and that the PDF prints the edit with no placeholder text."""
from __future__ import annotations

import io

import pdfplumber
import pytest

from app.api.v1 import complaints
from app.schemas.complaint import DRAFT_MAX_CHARS
from app.services.complaint_letter import BLANK
from tests.integration.test_complaint_downloads import _create, _user, client  # noqa: F401

pytestmark = pytest.mark.integration


def _token(complaint: dict) -> str:
    return complaint["download_url"].split("token=")[1]


def _draft_path(complaint: dict) -> str:
    return f"/api/v1/complaints/{complaint['id']}/draft"


async def _pdf_text(client, complaint: dict) -> str:  # noqa: F811
    r = await client.get(complaint["download_url"])
    assert r.status_code == 200, r.text
    with pdfplumber.open(io.BytesIO(r.content)) as doc:
        return "\n".join(page.extract_text() for page in doc.pages)


def _edit(draft: str) -> str:
    return (draft.replace("[fill in: police station name]", "Shivajinagar Police Station")
            .replace("wish to report the following.",
                     "wish to report the following.\nTwo men on a motorcycle snatched my purse."))


async def test_the_pdf_prints_the_edited_letter_and_no_placeholder(client):  # noqa: F811
    complaint = await _create(client)
    edited = _edit(complaint["generated_draft"])
    r = await client.put(_draft_path(complaint), json={"text": edited, "token": _token(complaint)})
    assert r.status_code == 200, r.text
    assert r.json()["generated_draft"] == edited

    text = await _pdf_text(client, r.json())
    assert "Shivajinagar Police Station" in text
    assert "Two men on a motorcycle snatched my purse." in text
    assert "[fill in" not in text and "fill in:" not in text


async def test_unfilled_needed_details_are_blanks_and_optional_ones_are_gone(client):  # noqa: F811
    complaint = await _create(client)
    assert "[fill in: police station name]" in complaint["generated_draft"]
    text = await _pdf_text(client, complaint)
    assert "[fill in" not in text
    assert text.count(BLANK) == 3  # police station, section, signature
    assert "any other details" not in text and "Enclosures" not in text


async def test_the_owner_can_save_with_their_login_alone(client, db):  # noqa: F811
    headers = await _user(db)
    complaint = await _create(client, headers)
    r = await client.put(_draft_path(complaint), json={"text": "My own letter."}, headers=headers)
    assert r.status_code == 200, r.text
    assert "My own letter." in await _pdf_text(client, r.json())


async def test_no_one_else_can_save(client, db):  # noqa: F811
    owner = await _user(db)
    complaint, other = await _create(client, owner), await _create(client)
    token = _token(complaint)
    altered = ("B" if token[0] != "B" else "C") + token[1:]
    attempts = [({}, None), ({}, await _user(db)), ({"token": _token(other)}, None),
                ({"token": altered}, None), ({"token": owner["authorization"][7:]}, None)]
    for extra, headers in attempts:
        r = await client.put(_draft_path(complaint), json={"text": "Changed.", **extra},
                             headers=headers)
        assert r.status_code == 404, (extra, r.text)
        assert r.json()["error"]["code"] == "not_found"
    assert "Changed." not in await _pdf_text(client, complaint)


BAD = ["x" * (DRAFT_MAX_CHARS + 1), "   \n  ", "A letter\x00 with a null"]


@pytest.mark.parametrize("text", BAD)
async def test_a_bad_edit_is_refused_and_nothing_changes(client, text):  # noqa: F811
    complaint = await _create(client)
    r = await client.put(_draft_path(complaint), json={"text": text, "token": _token(complaint)})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"
    assert "Test description" in await _pdf_text(client, complaint)


async def test_saving_an_edit_calls_no_model(client, monkeypatch):  # noqa: F811
    complaint = await _create(client)

    async def no_model(*_args, **_kwargs):
        raise AssertionError("the edited letter must not be sent to the model")

    monkeypatch.setattr(complaints.llm_service, "_call", no_model)
    monkeypatch.setattr(complaints.llm_service, "complaint_letter_parts", no_model)
    r = await client.put(_draft_path(complaint),
                         json={"text": "My letter.\r\nSecond line.", "token": _token(complaint)})
    assert r.status_code == 200, r.text
    assert r.json()["generated_draft"] == "My letter.\nSecond line."
