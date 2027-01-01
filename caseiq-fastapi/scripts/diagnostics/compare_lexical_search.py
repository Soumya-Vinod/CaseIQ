"""Would OR semantics improve lexical search (RET-04)? Compares production's
lexical query with OR versions of it, on the same database and embeddings, at
production depth. No model calls, and nothing is written to the database.

Versions: the OR of the question's words without filler, ranked by ts_rank_cd.
  +legal        also drops words most sections share, such as "punishment"
  norm N        ts_rank_cd's length normalisation flag
  all first     sections matching every word come before the others
  only if none  OR is used only when requiring every word finds nothing

Figures:
  right section in top 6   golden in-scope questions, paraphrases, short queries,
                           and the last question of each conversation on its own
  golden Recall@5 and MRR  at production depth, as in eval_golden_set.py
  no lexical hits          questions that full-text search finds nothing for
  below floor              questions the answer gate's similarity floor refuses

The held-out set is for grading a finished choice, never for making one, so it is
left out unless --held-out is given. Questions are then shown and saved by number
only, so that reading the output doesn't mean reading the set.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.compare_lexical_search --out <file>
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from datetime import date
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import and_, func, select

from app.db.base import SessionLocal, engine
from app.services import retrieval as R
from app.services.answer_gate import SIMILARITY_FLOOR, early_refusal
from scripts.diagnostics.trace_queries import SHORT
from scripts.eval_answer_rate import _labels, _rank, load_cases
from scripts.eval_golden_set import _run_header
from scripts.eval_sets import Case

SETS = ("golden", "paraphrase", "short", "conversation", "held_out")

# Words around a legal question that say nothing about its subject. Postgres
# already drops grammar words such as the, my, what and can.
FILLER = frozenset("""
    or please help tell know want need would could may might get gets getting got
    happen happens happened someone somebody anyone anybody everyone everybody
    something anything thing things people person legal legally law laws illegal
    crime option options keep keeps way also still like
""".split())
LEGAL_FILLER = frozenset("""
    punishment punished punishable offence offences process procedure act section
    india indian under case
""".split())


def or_text(query: str, drop: frozenset[str] = FILLER) -> str:
    words = [re.split("['\u2019]", w)[0] for w in re.findall(r"\w+(?:['\u2019]\w+)*", query.lower())
             if not re.search("n['\u2019]t$", w)]
    return " or ".join(dict.fromkeys(w for w in words if w not in drop))


def lexical(drop=FILLER, norm: int = 0, *, all_first: bool = False, only_if_none: bool = False):
    """A stand-in for _lexical_candidates with the same filters and tie-breaks."""
    production = R._lexical_candidates

    async def candidates(db, query, as_of, incident_date, k):
        if only_if_none and (hits := await production(db, query, as_of, incident_date, k)):
            return hits
        vector = R.SectionVersion.search_vector
        tsquery = func.websearch_to_tsquery("english", or_text(query, drop))
        order = [func.ts_rank_cd(vector, tsquery, norm).desc(), *R._content_key_order()]
        if all_first:
            every = func.websearch_to_tsquery("english", R._lexical_query_text(query))
            order.insert(0, vector.op("@@")(every).desc())
        status, section = R.JudicialStatus, R.SectionVersion
        rows = await db.execute(
            select(section, R.Act.act_code, *R._judicial_cols())
            .join(R.Act, section.act_id == R.Act.id)
            .outerjoin(status, and_(status.act_id == section.act_id,
                                    status.section_number == section.section_number))
            .where(R.in_force(as_of), R.not_struck_down(), vector.op("@@")(tsquery))
            .order_by(*order).limit(k))
        return [((sv.act_id, sv.section_number), sv, act, R.judicial_status_dict(*judicial))
                for sv, act, *judicial in rows.all()]
    return candidates


BOTH = FILLER | LEGAL_FILLER
PLANNED = "or"
VERSIONS = {
    "production": R._lexical_candidates,
    PLANNED: lexical(),
    "or +legal": lexical(BOTH),
    **{f"or, norm {n}": lexical(norm=n) for n in (1, 2, 4, 32)},
    **{f"or +legal, norm {n}": lexical(BOTH, n) for n in (1, 2)},
    "or, all first": lexical(all_first=True),
    "or +legal, all first": lexical(BOTH, all_first=True),
    "or +legal, all first, norm 1": lexical(BOTH, 1, all_first=True),
    "or, only if none": lexical(only_if_none=True),
    "or +legal, only if none": lexical(BOTH, only_if_none=True),
    "or, only if none, norm 1": lexical(norm=1, only_if_none=True),
    "or +legal, only if none, norm 1": lexical(BOTH, 1, only_if_none=True),
}


def _below_floor(question: str, sections: list[dict]) -> bool:
    refusal = early_refusal(question, sections)
    return refusal is not None and refusal.signal == SIMILARITY_FLOOR


async def look(db, case: Case, candidates) -> dict:
    with patch.object(R, "_lexical_candidates", candidates):
        sections = await R.semantic_search(db, case.question)
    top = _labels(sections)
    return {"top": top, "rank": _rank(top, case.acceptable), "below_floor": _below_floor(case.question, sections),
            "lexical_hits": bool(await candidates(db, R.expand_query_synonyms(case.question), date.today(), None, 1))}


def summarise(rows: list[dict], name: str) -> dict:
    def count(test, only=lambda r: True):
        return {s: [sum(bool(test(r)) for r in group), len(group)]
                for s in SETS if (group := [r for r in rows if r["set"] == s and only(r)])}

    golden = [r[name]["rank"] for r in rows if r["set"] == "golden" and r["label"] == "in_scope"]
    return {
        "right_section_in_top_6": count(lambda r: r[name]["rank"], lambda r: r["label"] == "in_scope"),
        "golden_recall_at_5": round(sum(k is not None and k <= 5 for k in golden) / len(golden), 3),
        "golden_mrr": round(sum(1 / k for k in golden if k) / len(golden), 3),
        "no_lexical_hits": count(lambda r: not r[name]["lexical_hits"]),
        "top_6_changed": count(lambda r: r[name]["top"] != r["production"]["top"]),
        "golden_out_of_scope_changed": sum(r[name]["top"] != r["production"]["top"] for r in rows
                                           if r["set"] == "golden" and r["label"] == "out_of_scope"),
        "below_floor": sum(r[name]["below_floor"] for r in rows),
    }


def raised(old: list[str], new: list[str]) -> list[str]:
    return [s for s in new if s not in old or new.index(s) < old.index(s)]


def cases_to_compare(held_out: bool) -> list[tuple[str, Case]]:
    """Each question with the name it goes by in the output."""
    groups = load_cases(held_out=held_out)
    groups["short"] = [Case("short", [q], "in_scope", False, sections) for q, sections, _tag in SHORT]
    return [(f"question {n}" if held_out else case.question, case)
            for group in groups.values() for n, case in enumerate(group, 1)]


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--held-out", action="store_true",
                    help="also score the held-out set, for grading only; questions are shown by number")
    args = ap.parse_args()
    engine.sync_engine.echo = False
    rows = []
    async with SessionLocal() as db:
        for name_shown, c in cases_to_compare(args.held_out):
            rows.append({"set": c.set, "question": name_shown, "label": c.label,
                         "acceptable": [f"{a} {s}" for a, s in c.acceptable],
                         **{name: await look(db, c, version) for name, version in VERSIONS.items()}})
        header = await _run_header(db)
    await engine.dispose()

    summary = {name: summarise(rows, name) for name in VERSIONS}
    for name, s in summary.items():
        found = ", ".join(f"{k} {a}/{b}" for k, (a, b) in s["right_section_in_top_6"].items())
        print(f"{name:32} {found}; Recall@5 {s['golden_recall_at_5']}, MRR {s['golden_mrr']}; "
              f"out of scope changed {s['golden_out_of_scope_changed']}; below floor {s['below_floor']}")
    print(f"\nPlanned version ({PLANNED}) against production")
    for name in ("production", PLANNED):
        print(f"  no lexical hits, {name}: {summary[name]['no_lexical_hits']}")
    print(f"  top 6 changed: {summary[PLANNED]['top_6_changed']}")
    for r in rows:
        old, new = r["production"], r[PLANNED]
        if r["label"] == "in_scope" and bool(old["rank"]) != bool(new["rank"]):
            print(f"  {'GAINED' if new['rank'] else 'LOST'} {r['set']}: {r['question']} "
                  f"(rank {old['rank']} -> {new['rank']})")
        if r["set"] == "golden" and r["label"] == "out_of_scope" and (up := raised(old["top"], new["top"])):
            print(f"  OUT OF SCOPE, raised: {r['question']} {', '.join(up)}")

    for r in rows:  # full lists for two versions, the rank alone for the rest
        for name in VERSIONS.keys() - {"production", PLANNED}:
            r[name] = r[name]["rank"]
    args.out.write_text(json.dumps({"run": header, "summary": summary, "questions": rows},
                                   indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
