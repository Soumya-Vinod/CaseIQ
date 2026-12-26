"""Writes docs/held_out_set.json from the owner's spreadsheet.

Reads the "Questions" sheet. Nothing is written unless every row passes the same
checks scripts/eval_answer_rate.py makes when it loads the file. Problems are
listed by spreadsheet row, never by question text. The "about" part of the
existing file is kept; its questions are replaced. Don't commit the spreadsheet.

The questions are for grading only: never use them to tune prompts, thresholds,
models or examples.

Usage (from caseiq-fastapi/, after pip install -r requirements-dev.txt):
  python -m scripts.convert_held_out_set <file.xlsx>
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from openpyxl import load_workbook

from scripts.eval_sets import ACTS, DOCS, SECTION_RE, held_out_problems

SHEET = "Questions"
COLUMNS = ("question", "label", "first_person", "acceptable_sections", "notes", "source", "orig_no", "change")
LABELS = {"in scope": "in_scope", "out of scope": "out_of_scope", "borderline": "borderline", "safety": "safety"}
YES_NO = {"yes": True, "no": False}


def read_rows(xlsx: Path) -> list[tuple[int, dict]]:
    """(spreadsheet row number, cells by column name) for every row that isn't blank."""
    book = load_workbook(xlsx, read_only=True, data_only=True)
    try:
        if SHEET not in book.sheetnames:
            raise SystemExit(f'{xlsx.name} has no "{SHEET}" sheet')
        header, *rows = list(book[SHEET].iter_rows(values_only=True)) or [()]
    finally:
        book.close()
    if missing := [c for c in COLUMNS if c not in header]:
        raise SystemExit(f"{xlsx.name} has no column named {', '.join(missing)}")
    cells = [(n, {c: row[header.index(c)] for c in COLUMNS}) for n, row in enumerate(rows, 2)]
    return [(n, {c: v.strip() or None if isinstance(v, str) else v for c, v in row.items()})
            for n, row in cells if any(v is not None for v in row.values())]


def convert_row(row: dict) -> tuple[dict, list[str]]:
    """One question in held_out_set.json's format, and what could not be read."""
    problems, sections = [], []
    if row["label"] not in LABELS:
        problems.append(f"label must be one of {', '.join(LABELS)}")
    if row["first_person"] not in YES_NO:
        problems.append("first_person must be yes or no")
    if row["orig_no"] is not None and not isinstance(row["orig_no"], int):
        problems.append("orig_no must be a whole number or blank")
    entries = str(row["acceptable_sections"]).split(",") if row["acceptable_sections"] is not None else []
    for i, entry in enumerate(entries, 1):
        if match := SECTION_RE.fullmatch(entry.strip()):
            sections.append(list(match.groups()))
        else:
            problems.append(f'acceptable_sections entry {i} must look like "BNS 303", '
                            f"with an act from {', '.join(ACTS)}")
    return {
        "question": row["question"],
        "label": LABELS.get(row["label"]),
        "first_person": YES_NO.get(row["first_person"]),
        "acceptable_sections": sections,
        "notes": row["notes"],
        "source": row["source"],
        "orig_no": row["orig_no"],
        "change": row["change"],
        "review_pending": "REVIEW" in str(row["notes"] or ""),
    }, problems


def convert(xlsx: Path, out: Path) -> list[dict]:
    questions, problems = [], []
    for n, row in read_rows(xlsx):
        question, unread = convert_row(row)
        problems += [f"{n}: {p}" for p in unread]
        # A row that could not be read would only repeat its problems below.
        if not unread:
            questions.append((n, question))
    problems += held_out_problems(questions)
    if problems:
        raise SystemExit(f"{xlsx.name} has problems, by row; nothing was written:\n  " + "\n  ".join(problems))
    if not questions:
        raise SystemExit(f'the "{SHEET}" sheet in {xlsx.name} has no questions; nothing was written')

    about = json.dumps(json.loads(out.read_text(encoding="utf-8"))["about"], indent=2, ensure_ascii=False)
    # One question a line, so a changed question is one changed line.
    lines = ",\n".join("    " + json.dumps(q, ensure_ascii=False) for _, q in questions)
    out.write_text(f'{{\n  "about": {about.replace(chr(10), chr(10) + "  ")},\n  "questions": [\n{lines}\n  ]\n}}\n',
                   encoding="utf-8", newline="\n")
    return [q for _, q in questions]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("xlsx", type=Path)
    ap.add_argument("--out", type=Path, default=DOCS / "held_out_set.json")
    args = ap.parse_args()
    questions = convert(args.xlsx, args.out)
    print(f"{len(questions)} questions written to {args.out.name}")
    for key in ("label", "source"):
        print(f"  by {key}: " + ", ".join(f"{k} {n}" for k, n in Counter(q[key] for q in questions).items()))
    print(f"  review_pending: {sum(q['review_pending'] for q in questions)}")


if __name__ == "__main__":
    main()
