"""The complaint PDF: nothing drawn over anything else, no placeholder text,
and only the app's own colours on a white page."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pdfplumber
import pymupdf
import pytest

from app.services import complaint_letter as cl
from app.services import pdf as complaint_pdf
from app.services.pdf import _render

LETTER = """To,
The Station House Officer,
[fill in: police station name],
Pune.

Date: 18 December 2026

Subject: Complaint regarding snatching of my purse on 10 December 2026 at Pune

Respected Sir/Madam,

I, Test Person, residing at 12 Test Street, Pune, wish to report the following.

Two men on a motorcycle snatched my purse near the bus stand. """ + "It held my keys. " * 30 + """
[fill in: any other details, such as the time and what was taken or damaged, if any]

This may amount to an offence under [fill in: BNS section, to be confirmed].

I request you to register my complaint and take action as per law.

Thanking you,
Yours faithfully,
Test Person
[Signature]

Address: 12 Test Street, Pune
Enclosures: [fill in: documents attached, if any]"""


@pytest.fixture
def pdf(tmp_path):
    def render(draft: str = LETTER):
        path = tmp_path / "letter.pdf"
        _render(SimpleNamespace(language="en", generated_draft=draft), str(path))
        with pdfplumber.open(path) as doc:
            return [page.extract_words(keep_blank_chars=False) for page in doc.pages], \
                "\n".join(page.extract_text() for page in doc.pages)
    return render


def test_no_text_is_drawn_over_other_text(pdf):
    pages, _ = pdf()
    for words in pages:
        for i, a in enumerate(words):
            for b in words[i + 1:]:
                across = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
                down = min(a["bottom"], b["bottom"]) - max(a["top"], b["top"])
                assert across <= 0.5 or down <= 0.5, f"{a['text']!r} overlaps {b['text']!r}"


def test_the_name_sits_above_the_line_below_it(pdf):
    (words, *_), _ = pdf()
    name = next(w for w in words if w["text"] == "CaseIQ")
    below = [w for w in words if w["top"] > name["top"] and w["text"] != "CaseIQ"]
    assert name["bottom"] <= min(w["top"] for w in below)


def test_the_pdf_holds_no_placeholder_text(pdf):
    _, text = pdf()
    assert "[fill in" not in text and "fill in:" not in text
    assert "[Signature]" not in text
    # Needed details are blanks to fill in by hand; optional ones are gone.
    assert text.count(cl.BLANK) == 3  # police station, section, signature
    assert "any other details" not in text
    assert "documents attached" not in text and "Enclosures" not in text


def test_the_pdf_prints_the_text_it_is_given(pdf):
    edited = LETTER.replace("[fill in: police station name]", "Shivajinagar Police Station")
    _, text = pdf(edited)
    assert "Shivajinagar Police Station" in text
    assert "snatched my purse near the bus stand" in text


def test_the_pdf_uses_only_the_apps_colours(tmp_path):
    path = tmp_path / "letter.pdf"
    _render(SimpleNamespace(language="en", generated_draft=LETTER), str(path))
    hex_of = {c: c.lower() for c in (complaint_pdf.GOLD, complaint_pdf.CHARCOAL,
                                    complaint_pdf.GREY, complaint_pdf.INK)}
    text, lines = {}, set()
    with pymupdf.open(path) as doc:
        for page in doc:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        if span["text"].strip():
                            text.setdefault(f"#{span['color']:06x}", []).append(span["text"])
            for drawing in page.get_drawings():
                for rgb in (drawing.get("color"), drawing.get("fill")):
                    if rgb:
                        lines.add("#" + "".join(f"{round(v * 255):02x}" for v in rgb))
    assert set(text) <= set(hex_of.values()), text.keys()
    assert lines <= set(hex_of.values()), lines
    # The name in charcoal and gold, a gold line under the header, the letter
    # in black and the footer in grey.
    assert text[complaint_pdf.CHARCOAL.lower()] == ["Case"]
    assert text[complaint_pdf.GOLD.lower()] == ["IQ"]
    assert complaint_pdf.GOLD.lower() in lines
    assert any("Respected Sir/Madam" in t for t in text[complaint_pdf.INK.lower()])
    assert any("DISCLAIMER" in t for t in text[complaint_pdf.GREY.lower()])


def test_the_gold_is_the_apps_gold():
    css = (Path(__file__).resolve().parents[2] / "caseiq-web" / "src" / "index.css").read_text()
    assert f"--gold: {complaint_pdf.GOLD};" in css

