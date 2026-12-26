"""The committed held-out set, and that the app never sees it: if it did, it
could be tuned on it."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from scripts.eval_sets import DOCS, load_held_out, normalise

APP = Path(__file__).resolve().parents[1] / "app"
# The file, the converter, and the scripts that load the set.
FORBIDDEN = re.compile(r"held_out_set|load_held_out|\beval_sets\b|\beval_answer_rate\b")


def test_the_committed_set_has_the_expected_questions():
    cases = load_held_out(DOCS / "held_out_set.json")
    assert Counter(c.label for c in cases) == {"in_scope": 79, "out_of_scope": 45, "borderline": 12, "safety": 1}
    assert Counter(c.source for c in cases) == {"team": 70, "team_reworded": 23, "added": 44}
    assert sum(c.review_pending for c in cases) == 4


def _app_files() -> dict[str, str]:
    return {str(p.relative_to(APP)): p.read_text(encoding="utf-8")
            for p in APP.rglob("*") if p.suffix in (".py", ".json", ".txt", ".yml", ".yaml", ".toml", ".md")}


def test_no_app_module_refers_to_the_held_out_set():
    files = _app_files()
    assert len(files) > 30  # the scan really covered the app
    assert [name for name, text in files.items() if FORBIDDEN.search(text)] == []


@pytest.mark.parametrize("line", [
    'open("docs/held_out_set.json")', "from scripts.convert_held_out_set import convert",
    "from scripts import eval_sets", "from scripts.eval_answer_rate import load_cases",
])
def test_the_guard_recognises_a_reference(line):
    assert FORBIDDEN.search(line)


def test_no_held_out_question_is_copied_into_the_app():
    app_text = " ".join(normalise(text) for text in _app_files().values())
    # Numbers only, so a failure doesn't show the questions.
    assert [c.number for c in load_held_out(DOCS / "held_out_set.json") if normalise(c.question) in app_text] == []
