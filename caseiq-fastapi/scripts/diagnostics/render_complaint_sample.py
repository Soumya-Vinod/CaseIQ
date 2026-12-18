"""Render a sample complaint PDF, and a PNG of each page, to check its layout
by eye: the snatching letter as the server writes it with no model reply,
after a sample edit on the complaint page. Uses no database and no model.

The edit fills in the police station and the time, and leaves the section,
the signature and the two optional placeholders, so the PDF shows both
treatments: blanks to fill in by hand, and optional lines removed.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.render_complaint_sample <folder outside the repository>
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pymupdf

from app.services import complaint_letter
from app.services.pdf import _render

FORM = {
    "complaint_type": "written_complaint", "complainant_name": "Test Person",
    "complainant_address": "12 Test Street, Pune", "complainant_phone": "",
    "police_station_name": "", "police_station_address": "", "incident_location": "Pune",
    "incident_date": date(2026, 12, 10),
    "incident_description": "Two men on a motorcycle snatched my purse near the bus stand.",
    "accused_details": "", "witnesses": "", "evidence_description": "", "relief_sought": "",
}


def sample_edit(draft: str) -> str:
    return (draft
            .replace("[fill in: police station name]", "Shivajinagar Police Station")
            .replace("snatched my purse near the bus stand.",
                     "snatched my purse near the bus stand at about 7 pm. It held my phone "
                     "and about 2,000 rupees."))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    out = ap.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    letter = complaint_letter.build(FORM, None, [], date(2026, 12, 18))
    edited = sample_edit(letter.text)
    (out / "edited-letter.txt").write_text(edited, encoding="utf-8")
    pdf = out / "complaint-sample.pdf"
    _render(SimpleNamespace(language="en", generated_draft=edited), str(pdf))
    with pymupdf.open(pdf) as doc:
        for i, page in enumerate(doc, 1):
            page.get_pixmap(dpi=110).save(out / f"complaint-sample-page{i}.png")
        print(f"{pdf}: {doc.page_count} page(s); "
              f"'[fill in' in the text: {'[fill in' in ''.join(p.get_text() for p in doc)}")


if __name__ == "__main__":
    main()
