"""The spreadsheet converter, on a small made-up workbook."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from scripts.convert_held_out_set import COLUMNS, convert
from scripts.eval_sets import load_held_out

IN_SCOPE = {"question": "Zebra painted my gate blue, is that allowed?", "label": "in scope", "first_person": "yes",
            "acceptable_sections": "IPC 498A, BNS 303", "notes": None, "source": "team", "orig_no": 7, "change": None}
OUT = {"question": "Which form renews a boat permit?", "label": "out of scope", "first_person": "no",
       "acceptable_sections": None, "notes": "REVIEW: scope", "source": "added", "orig_no": None, "change": "New row"}
SAFETY = {"question": "Placeholder for a person in crisis", "label": "safety", "first_person": "yes",
          "acceptable_sections": "BNSS 173", "notes": "other law", "source": "team_reworded", "orig_no": 9,
          "change": "First person"}


@pytest.fixture
def out(tmp_path):
    path = tmp_path / "held_out_set.json"
    path.write_text('{"about": {"purpose": "kept"}, "questions": []}', encoding="utf-8")
    return path


@pytest.fixture
def workbook(tmp_path):
    def build(*rows, columns=COLUMNS, sheet="Questions"):
        book = Workbook()
        book.active.title = sheet
        book.active.append(list(columns))
        for row in rows:
            book.active.append([row.get(c) for c in columns])
        book.save(tmp_path / "set.xlsx")
        return tmp_path / "set.xlsx"
    return build


def test_converts_every_field_and_loads(workbook, out):
    convert(workbook(IN_SCOPE, {}, OUT, SAFETY), out)  # the blank row is skipped
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["about"] == {"purpose": "kept"}
    assert written["questions"] == [
        {**IN_SCOPE, "label": "in_scope", "first_person": True,
         "acceptable_sections": [["IPC", "498A"], ["BNS", "303"]], "review_pending": False},
        {**OUT, "label": "out_of_scope", "first_person": False, "acceptable_sections": [], "review_pending": True},
        {**SAFETY, "label": "safety", "first_person": True, "acceptable_sections": [["BNSS", "173"]],
         "review_pending": False},
    ]
    assert [(c.number, c.label, c.source, c.review_pending) for c in load_held_out(out)] == [
        (1, "in_scope", "team", False), (2, "out_of_scope", "added", True), (3, "safety", "team_reworded", False)]


@pytest.mark.parametrize("change, problem", [
    ({"label": "in_scope"}, "3: label must be one of in scope"),
    ({"first_person": "maybe"}, "3: first_person must be yes or no"),
    ({"orig_no": "7b"}, "3: orig_no must be a whole number"),
    ({"source": "teem"}, "3: source must be one of"),
    ({"acceptable_sections": "IPC 379, BNS303"}, "3: acceptable_sections entry 2 must look like"),
    ({"acceptable_sections": "IEA 3"}, "3: acceptable_sections entry 1 must look like"),
    ({"acceptable_sections": None}, "3: acceptable_sections must be empty for out_of_scope"),
    ({"label": "out of scope"}, "3: acceptable_sections must be empty for out_of_scope"),
    ({"question": OUT["question"].upper()}, "3: the same question appears twice, first at 2"),
    ({"question": "what is the punishment for THEFT"}, "3: matches or nearly matches golden question 1"),
])
def test_a_bad_row_is_named_by_row_and_nothing_is_written(workbook, out, change, problem):
    before = out.read_text(encoding="utf-8")
    bad = {**IN_SCOPE, **change}
    with pytest.raises(SystemExit) as stopped:
        convert(workbook(OUT, bad), out)
    assert problem in str(stopped.value)
    assert bad["question"] not in str(stopped.value)
    assert out.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("build, problem", [
    ({"sheet": "Sheet1"}, 'no "Questions" sheet'),
    ({"columns": COLUMNS[:-1]}, "no column named change"),
    ({}, "has no questions"),
])
def test_a_workbook_of_the_wrong_shape_is_refused(workbook, out, build, problem):
    with pytest.raises(SystemExit, match=problem):
        convert(workbook(**build), out)


def test_the_production_image_does_not_install_the_spreadsheet_reader():
    backend = Path(__file__).resolve().parents[1]
    assert "openpyxl" not in (backend / "requirements.txt").read_text(encoding="utf-8")
    assert "openpyxl==" in (backend / "requirements-dev.txt").read_text(encoding="utf-8")
    dockerfile = (backend / "Dockerfile").read_text(encoding="utf-8")
    assert "requirements-dev" not in dockerfile and "openpyxl" not in dockerfile
