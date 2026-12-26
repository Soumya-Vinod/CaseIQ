"""scripts/diagnostics/compare_lexical_search.py keeps the held-out set out of
its comparisons, and never shows its questions. No database."""
from __future__ import annotations

import json
import sys

import pytest

from scripts.diagnostics import compare_lexical_search as compare
from scripts.eval_sets import DOCS, load_held_out


class _Session:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_exc):
        return None


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    """Runs the script with made-up results in which every question changes."""
    async def look(_db, case, version):
        found = version is not compare.VERSIONS["production"]
        return {"top": ["BNS 1"] if found else [], "rank": 1 if found else None,
                "below_floor": False, "lexical_hits": True}

    async def header(_db):
        return {}

    async def run(*flags):
        out = tmp_path / "out.json"
        monkeypatch.setattr(sys, "argv", ["compare_lexical_search", "--out", str(out), *flags])
        await compare.main()
        return capsys.readouterr().out, out.read_text(encoding="utf-8")

    monkeypatch.setattr(compare, "look", look)
    monkeypatch.setattr(compare, "_run_header", header)
    monkeypatch.setattr(compare, "SessionLocal", _Session)
    return run


async def test_the_held_out_set_is_left_out_by_default(run):
    printed, saved = await run()
    assert {r["set"] for r in json.loads(saved)["questions"]} == {"golden", "paraphrase", "short", "conversation"}
    assert "held_out" not in printed
    assert "GAINED golden: What is the punishment for theft?" in printed


async def test_with_the_held_out_set_questions_are_shown_by_number_only(run):
    printed, saved = await run("--held-out")
    held_out = load_held_out(DOCS / "held_out_set.json")
    assert sum(r["set"] == "held_out" for r in json.loads(saved)["questions"]) == len(held_out)
    first = next(c.number for c in held_out if c.label == "in_scope")
    assert f"GAINED held_out: question {first} " in printed
    everything = [case.question for _, case in compare.cases_to_compare(held_out=True)]
    # Counted, not listed, so a failure doesn't show the questions either.
    assert sum(q in printed or json.dumps(q, ensure_ascii=False) in saved for q in everything) == 0
