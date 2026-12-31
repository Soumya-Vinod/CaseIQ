"""The crisis check on the complaint form: support is shown with the letter,
never instead of it, and still reaches the person if the letter fails."""
from __future__ import annotations

import pytest

from app.api.v1 import complaints
from app.core.exceptions import LLMBusyError
from tests.integration.test_complaint_downloads import PAYLOAD, client  # noqa: F401

pytestmark = pytest.mark.integration

URL = "/api/v1/complaints"
BOXES = ["incident_description", "accused_details", "witnesses", "evidence_description", "relief_sought"]


@pytest.mark.parametrize("box", BOXES)
async def test_support_comes_with_the_letter(client, box):  # noqa: F811
    r = await client.post(URL, json={**PAYLOAD, box: "They harass me daily. I don't want to live anymore."})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["safety_response"] == "crisis_support"
    assert [h["number"] for h in body["helplines"]] == ["14416", "112"]
    assert body["generated_draft"] and body["pdf_available"]


async def test_an_ordinary_complaint_has_no_crisis_card(client):  # noqa: F811
    text = "My tenant left a suicide note naming me. I don't want to live with him nearby."
    r = await client.post(URL, json={**PAYLOAD, "incident_description": text})
    assert r.status_code == 201, r.text
    assert r.json()["safety_response"] is None and r.json()["helplines"] == []


@pytest.mark.parametrize(("text", "code"), [
    ("I want to end my life because of them.", "crisis_support"),
    ("They stole my phone.", "llm_temporarily_unavailable"),
])
async def test_a_failed_letter_still_gives_support(client, monkeypatch, text, code):  # noqa: F811
    async def busy(*_args, **_kwargs):
        raise LLMBusyError()

    monkeypatch.setattr(complaints, "find_citations", busy)
    r = await client.post(URL, json={**PAYLOAD, "incident_description": text})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == code
    assert ("14416" in r.json()["error"]["message"]) == (code == "crisis_support")
