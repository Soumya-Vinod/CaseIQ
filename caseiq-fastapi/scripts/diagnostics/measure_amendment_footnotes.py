"""Measures whether amendment footnotes can be turned into dated versions.

For PR 7b: reads an India Code consolidated PDF, finds each footnote such as
"Subs. by Act 10 of 2009, s. 2, for "digital signature" (w.e.f. 27-10-2009)."
and reports how many carry a date and how many give enough to rebuild the old
text. Superscript markers are told apart from section numbers by font size.

Reads the PDF only. Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.measure_amendment_footnotes <pdf>
"""
from __future__ import annotations

import argparse
import re
from collections import Counter

import pymupdf

MARKER_FONT_MAX = 8.0

_START = re.compile(r"(\d{1,2})\.\s+(\S.*)")
_AMENDS = re.compile(r"\b(Subs|Sub(?=\. by)|Ins|Omitted|Rep|Added)\b\.?", re.I)
_BY = re.compile(r"\bby\b|\bibid\b", re.I)
_DATE = re.compile(r"w\.e\.f\.?\s*(\d{1,2}[-.]\s?\d{1,2}[-.]\s?\d{4})")
_QUOTED = re.compile(r"[“\"]")
_SECTION = re.compile(r"\[?(\d{1,3}[A-Z]{0,2})\.\s*\[?[A-Z\[]")


def read(pdf: str) -> tuple[list[tuple[int, str]], int, list[tuple[int, str, str]]]:
    """(footnotes, superscript markers in the text, glued section headers)."""
    footnotes: list[tuple[int, str]] = []
    markers = 0
    glued = []
    with pymupdf.open(pdf) as doc:
        for page_no, page in enumerate(doc, start=1):
            open_note = False
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    spans = [s for s in line["spans"] if s["text"].strip()]
                    if not spans:
                        continue
                    text = " ".join("".join(s["text"] for s in line["spans"]).split())
                    size = max(s["size"] for s in spans)
                    small = [s for s in spans if s["size"] < MARKER_FONT_MAX and s["size"] < size - 2
                             and re.fullmatch(r"\s*\d{1,2}\s*", s["text"])]
                    markers += len(small)
                    if spans[0] in small:
                        rest = text[len(spans[0]["text"].strip()):].lstrip()
                        m = _SECTION.match(rest)
                        if m and not rest.startswith("["):
                            glued.append((page_no, text[:12], m[1]))
                    m = _START.match(text)
                    if m and size < 10 and (_AMENDS.search(m[2]) or _BY.search(m[2])):
                        footnotes.append((page_no, m[2]))
                        open_note = True
                    elif open_note and size < 10 and not _START.match(text):
                        footnotes[-1] = (footnotes[-1][0], f"{footnotes[-1][1]} {text}")
                    else:
                        open_note = False
    return footnotes, markers, glued


def classify(note: str) -> str:
    """What the footnote alone lets us rebuild."""
    m = _AMENDS.search(note)
    if not m:
        return "not an amendment"
    verb = m[1].lower()
    if verb in ("ins", "added"):
        return "inserted: remove the marked words to get the old text"
    if verb.startswith("sub"):
        after = re.split(r"\bfor\b", note, maxsplit=1)
        if len(after) == 2 and _QUOTED.search(after[1]) and "heading" not in after[1]:
            return "substituted, old words quoted: swap them back"
        return "substituted, old words not given: needs the earlier text"
    return ("omitted, old words quoted: put them back" if _QUOTED.search(note)
            else "omitted, old words not given: needs the earlier text")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--list", action="store_true", help="print every footnote with its class")
    args = ap.parse_args()
    notes, markers, glued = read(args.pdf)
    amending = [(p, n) for p, n in notes if classify(n) != "not an amendment"]
    dated = [(p, n) for p, n in amending if _DATE.search(n)]
    print(f"amendment footnotes: {len(amending)}, with a w.e.f. date: {len(dated)}")
    print(f"dates: {Counter(_DATE.search(n)[1] for _, n in dated).most_common()}")
    print("no date:")
    for p, n in amending:
        if not _DATE.search(n):
            print(f"  p.{p} {n[:120]}")
    for kind, count in Counter(classify(n) for _, n in amending).most_common():
        print(f"  {count:3} {kind}")
    print(f"refer to an earlier footnote (ibid.): {sum('ibid' in n.lower() for _, n in amending)}")
    print(f"superscript markers in the text: {markers}")
    print(f"marker glued to a section number: {glued}")
    if args.list:
        for p, n in amending:
            print(f"p.{p} [{classify(n)}] {n}")


if __name__ == "__main__":
    main()
