"""Measures the open corpus findings on the source PDFs, without a database.

Parses the five Acts with the parsers ingestion uses, then counts each defect
in docs/review/full-review-2026-12.md (CORP-01 to 04, 06, 07 and RET-03), and
looks for sections whose text was read from the wrong place. For
BNSS and BSA it also reads the PDFs by page position, as a trial of the
proposed fix, and compares the two readings.

Reads the PDFs only. Parsing takes one to two minutes, so parser output is
cached in --cache, which must be outside the repository. The cache is keyed by
parser version and PDF hash.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.measure_corpus_defects --cache <folder>
  python -m scripts.diagnostics.measure_corpus_defects --cache <folder> --show BNSS:35
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

import pymupdf

# Importing the act dates loads the settings, which require a key. Nothing here
# signs anything or opens a connection, so a placeholder is enough.
os.environ.setdefault("SECRET_KEY", "offline-measurement-placeholder-not-a-secret")

from app.legal_corpus.acts_seed import ACTS_SEED
from app.legal_corpus.parsing.registry import PARSERS
from app.legal_corpus.provenance import load_manifest
from app.legal_corpus.validate import validate
from app.legal_corpus.versioning import resolve_valid_from

DOCS = Path("documents")
TOKENIZER = Path("app/assets/embeddings/all-MiniLM-L6-v2-onnx/tokenizer.json")
WINDOW = 126  # 128 tokens less the two special ones

# Page geometry of the 2023 Gazette prints, in points.
HEADER_BOTTOM = 75
LEFT_MARGIN_END = 116
RIGHT_MARGIN_START = 484
MARGIN_FONT_MAX = 9
BODY_INDENTS = (112, 150)

_MASTHEAD = re.compile(r"THE GAZETTE OF INDIA|_{5,}|\[Part II|Sec\. ?\d\]", re.I)
_SECTION = re.compile(r"(\d{1,3})\.\s*(?=[(A-Z“\"‘'—]|$)")
_ACT_CITATION = re.compile(r"\d+ of \d{4}\.?$")
_SCHEDULE = re.compile(r"(THE ?)?(FIRST )?SCHEDULE\b")
_STATE = re.compile(r"STATE AMENDMENT", re.I)
_BNS_INLINE = re.compile(r"^\D{0,120}?(\d{1,3})\.\s*(?P<title>.{3,400}?)\s*\.?\s*[—–―]")


def _key(number: str) -> tuple[int, str]:
    return int(re.match(r"\d+", number)[0]), number


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def parse_act(act: str, cache: str) -> tuple[str, dict]:
    pdf = DOCS / load_manifest()[act]["filename"]
    parser = PARSERS[act]
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()[:12]
    saved = Path(cache) / f"parsed-{act}-v{parser.version}-{digest}.json"
    if saved.exists():
        return act, json.loads(saved.read_text(encoding="utf-8"))
    report = parser.parse(pdf)
    result = validate(act, report)
    out = {
        "full_text": report.full_text,
        "flagged": [n for n, _ in result.truncation_flagged],
        "rows": [{"number": s.section_number, "title": s.section_title or "",
                  "text": s.section_text, "start": s.char_start} for s in result.accepted],
    }
    saved.write_text(json.dumps(out), encoding="utf-8")
    return act, out


def read_by_position(pdf: Path) -> dict[str, dict]:
    """{number: {title, body}} using where each line sits on the page.

    Body and margin are separate columns. A margin note ends at its full stop
    and belongs to the section that starts beside it. Notes that only cite
    another Act ("1 of 1871.") are left out.
    """
    sections: dict[str, dict] = {}
    current: dict | None = None
    with pymupdf.open(pdf) as doc:
        for page_no, page in enumerate(doc, start=1):
            body, margin = [], []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = "".join(s["text"] for s in line["spans"]).strip()
                    x0, y0, x1, _ = line["bbox"]
                    if not text or y0 < HEADER_BOTTOM:
                        continue
                    size = max(s["size"] for s in line["spans"])
                    outside = x1 <= LEFT_MARGIN_END or x0 >= RIGHT_MARGIN_START
                    (margin if outside and size < MARGIN_FONT_MAX else body).append((y0, x0, x1, text))
            starts = []
            for y0, x0, x1, text in sorted(body, key=lambda b: (round(b[0] / 3), b[1])):
                if _SCHEDULE.match(text) and x0 > 200:
                    _attach_titles(starts, margin)
                    return _finish(sections)
                m = _SECTION.match(text)
                if m and BODY_INDENTS[0] < x0 < BODY_INDENTS[1] and int(m[1]) == len(sections) + 1:
                    current = sections[m[1]] = {"title": "", "lines": [], "page": page_no}
                    starts.append((y0, current))
                if current is not None:
                    centred = x0 > 160 and abs((x0 + x1) / 2 - 298) < 12
                    current["lines"].append((centred, text))
            _attach_titles(starts, margin)
    return _finish(sections)


def _attach_titles(starts: list[tuple[float, dict]], margin: list[tuple]) -> None:
    notes: list[tuple[float, str]] = []
    for side in (True, False):
        parts: list[str] = []
        top = 0.0
        for y0, x0, _, text in sorted(m for m in margin if (m[1] < 300) is side):
            if _ACT_CITATION.match(text):
                continue
            top = top if parts else y0
            parts.append(text)
            if text.endswith("."):
                notes.append((top, " ".join(parts)))
                parts = []
        if parts:
            notes.append((top, " ".join(parts)))
    for top, note in notes:
        near = [(abs(y - top), i) for i, (y, s) in enumerate(starts) if not s["title"]]
        if near and min(near)[0] < 30:
            starts[min(near)[1]][1]["title"] = note


def _finish(sections: dict[str, dict]) -> dict[str, dict]:
    for s in sections.values():
        lines = s.pop("lines")
        # A centred line without a full stop, or one without small letters, is
        # not part of the section when it comes last: it is the next chapter's
        # heading or the closing rule.
        while lines and ((lines[-1][0] and not lines[-1][1].endswith("."))
                         or not re.search(r"[a-z]", lines[-1][1])):
            lines.pop()
        s["body"] = " ".join(t for _, t in lines)
    return sections


def _show(label: str, numbers: list[str], total: int | None = None) -> None:
    of = f"/{total}" if total else ""
    print(f"  {label}: {len(numbers)}{of}  e.g. {', '.join(numbers[:6]) or '-'}")


def _page_numbers_inside(rows: list[dict], full_text: str) -> list[str]:
    """Sections with a bare page number between two lines of their own text."""
    starts = sorted((r["start"], r["number"], r["text"]) for r in rows if r["start"] >= 0)
    hits = []
    for i, (start, number, text) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(full_text)
        for m in re.finditer(r"([^\n]{12,})\n(\d{1,3})\n([^\n]{12,})", full_text[start:end]):
            joined = re.sub(r"\s+", " ", f"{m[1][-12:]} {m[2]} {m[3][:12]}")
            if joined in text:
                hits.append(number)
                break
    return hits


def _out_of_place(rows: list[dict]) -> list[str]:
    """Sections whose stored text starts where their number does not belong.

    Sections are printed in number order. The longest run of rows in that order
    is taken as right, and a row outside it was read from somewhere else, such
    as a footnote with the same number.
    """
    ordered = sorted((r for r in rows if r["start"] >= 0), key=lambda r: r["start"])
    keys = [_key(r["number"]) for r in ordered]
    best, previous = [1] * len(keys), [-1] * len(keys)
    for i, key in enumerate(keys):
        for j in range(i):
            if keys[j] < key and best[j] + 1 > best[i]:
                best[i], previous[i] = best[j] + 1, j
    at = max(range(len(keys)), key=best.__getitem__)
    right = set()
    while at >= 0:
        right.add(at)
        at = previous[at]
    return [r["number"] for i, r in enumerate(ordered) if i not in right]


def report_act(act: str, parsed: dict) -> None:
    rows = sorted(parsed["rows"], key=lambda r: _key(r["number"]))
    n = len(rows)
    print(f"\n{act}: {n} sections")
    _show("NEW text read from the wrong place", _out_of_place(rows), n)
    _show("CORP-01 text before the section number",
          [r["number"] for r in rows if not re.match(r"\d", r["text"])], n)
    _show("CORP-02 page header or rule in text", [r["number"] for r in rows if _MASTHEAD.search(r["text"])], n)
    _show("   page number inside text", _page_numbers_inside(rows, parsed["full_text"]), n)
    _show("CORP-04 no title", [r["number"] for r in rows if not r["title"]], n)
    _show("   title runs into the text",
          [r["number"] for r in rows if re.search(r"[—–―]\s*\S", r["title"])], n)
    _show("CORP-07 state amendment in text", [r["number"] for r in rows if _STATE.search(r["text"])], n)
    _show("flagged incomplete by the gate, all allowlisted", parsed["flagged"], n)
    last = rows[-1]
    print(f"  CORP-06 last section {last['number']}: {len(last['text']):,} characters, "
          f"ends {last['text'][-50:]!r}")
    if act == "BNS":
        found = {r["number"] for r in rows
                 if (m := _BNS_INLINE.match(r["text"])) and m[1] == r["number"]}
        print(f"  trial: title readable from the text in {len(found)}/{n}; "
              f"not in {[r['number'] for r in rows if r['number'] not in found]}")


def report_position(act: str, parsed: dict) -> dict[str, dict]:
    clean = read_by_position(DOCS / load_manifest()[act]["filename"])
    rows = {r["number"]: r for r in parsed["rows"]}
    titles = [n for n, s in clean.items() if s["title"]]
    print(f"\n{act}, read by position (trial)")
    print(f"  sections {len(clean)}/{len(rows)}, titles {len(titles)}/{len(rows)}, "
          f"without a title {[n for n in clean if n not in titles]}")
    print(f"  page headers left: {sum(bool(_MASTHEAD.search(s['body'])) for s in clean.values())}, "
          f"longest title {max(len(s['title']) for s in clean.values())} characters")
    changed = [n for n, s in clean.items() if _squash(s["body"]) != _squash(rows[n]["text"])]
    _show("stored text differs from the body column", changed, len(rows))
    # Words out of order, or a title mixed in: what is left after page headers.
    mixed = []
    for n in changed:
        body, stored = _squash(clean[n]["body"]), _squash(rows[n]["text"])
        start = stored.find(f"{n}")
        if body not in stored[max(start, 0):]:
            mixed.append(n)
    _show("  of those, body cannot be found whole", mixed, len(rows))
    lost = []
    for n in clean:
        letters = Counter(_squash(clean[n]["body"]))
        letters.subtract(Counter(_squash(rows[n]["text"])))
        missing = sum(c for c in letters.values() if c > 0)
        if missing > 3:
            lost.append((missing, n))
    _show("  law text missing from the stored row",
          [f"{n} ({missing} letters)" for missing, n in sorted(lost, reverse=True)], len(rows))
    return clean


def report_dates() -> None:
    print("\nCORP-03 start dates")
    for act, entry in load_manifest().items():
        content = (entry.get("content_as_on") or {}).get("value")
        commenced = ACTS_SEED[act]["commenced_on"]
        stored = resolve_valid_from(date.fromisoformat(content) if content else None, commenced)
        print(f"  {act}: stored {stored}, commenced {commenced}"
              f"{'' if stored == commenced else '  WRONG'}")


def report_window(parsed: dict[str, dict], clean: dict[str, dict]) -> None:
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(TOKENIZER))
    tok.no_truncation()
    tok.no_padding()

    def count(text: str) -> int:
        return len(tok.encode(text, add_special_tokens=False).ids)

    print(f"\nRET-03 embedding window ({WINDOW} usable tokens)")
    totals = defaultdict(int)
    for act, p in parsed.items():
        now = {r["number"]: count(f"{r['title']}. {r['text']}") for r in p["rows"]}
        over = sorted((n for n in now if now[n] > WINDOW), key=lambda n: -now[n])
        seen = sum(min(c, WINDOW) for c in now.values())
        line = f"  {act}: {len(over)}/{len(now)} over, {seen / sum(now.values()):.1%} embedded, longest {over[:3]}"
        if act in clean:
            after = [count(f"{s['title']} {s['body']}") for s in clean[act].values()]
            line += (f"; after cleaning {sum(c > WINDOW for c in after)} over, "
                     f"{sum(min(c, WINDOW) for c in after) / sum(after):.1%}")
        print(line)
        totals["rows"] += len(now)
        totals["over"] += len(over)
        totals["seen"] += seen
        totals["all"] += sum(now.values())
        for r in p["rows"]:  # the text ingestion passes on, before the tokenizer's own cut
            passed = count(f"{r['title']}. {r['text'][:2000]}")
            totals["passed"] += passed
            totals["passed_seen"] += min(passed, WINDOW)
    print(f"  all: {totals['over']}/{totals['rows']} over, {totals['seen'] / totals['all']:.1%} embedded; "
          f"of the first 2,000 characters of each, {totals['passed_seen'] / totals['passed']:.1%}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True, help="folder outside the repository")
    ap.add_argument("--show", help="print one section both ways, e.g. BNSS:35")
    args = ap.parse_args()
    if Path(args.cache).resolve().is_relative_to(Path(__file__).resolve().parents[3]):
        ap.error("--cache must be outside the repository")
    Path(args.cache).mkdir(parents=True, exist_ok=True)

    with ProcessPoolExecutor(max_workers=5) as pool:
        parsed = dict(pool.map(parse_act, PARSERS, [args.cache] * len(PARSERS)))

    if args.show:
        act, number = args.show.split(":")
        print("STORED:", next(r["text"] for r in parsed[act]["rows"] if r["number"] == number))
        s = read_by_position(DOCS / load_manifest()[act]["filename"])[number]
        print(f"\nBY POSITION, page {s['page']}\nTITLE: {s['title']}\nBODY: {s['body']}")
        return

    for act in PARSERS:
        report_act(act, parsed[act])
    clean = {act: report_position(act, parsed[act]) for act in ("BNSS", "BSA")}
    report_dates()
    report_window(parsed, clean)


if __name__ == "__main__":
    main()
