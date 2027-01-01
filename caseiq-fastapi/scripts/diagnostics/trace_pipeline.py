"""Abstention tracer: runs each query through the real pipeline functions, in
the order app.api.v1.legal.process_query calls them, and records every stage.
Nothing is reimplemented -- every verdict comes from the imported function the
route itself uses. Mirrors a FIRST turn: no history, so no carry-forward.

Two parts:
  early_*  what the answer gate refuses before asking the model: the similarity
           floor and the civil-law phrases (app.services.answer_gate.early_refusal)
  llm_*    the full production path, section lookup and relevance gate (--llm).
           Two Groq calls per query. Replies are cached on disk and calls are
           throttled, see scripts/groq_budget.py. Unmade calls are recorded as
           "not_run", never as refusals.

Generation is NOT run: this measures whether a question reaches the model.

Read-only: opens a READ ONLY transaction and refuses a non-local database.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.trace_pipeline --out <file.csv> --summary <file.txt>
  python -m scripts.diagnostics.trace_pipeline --out ... --summary ... --llm --llm-sets paraphrase,short

docs/review/trace-results.csv and trace-summary.txt are the trace of 2026-12-17,
which the review quotes. They also describe the topic classifier, since deleted.
Both output paths are required so that a new run can't replace them by accident.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import text

from app.core.config import settings
from app.core.exceptions import LLMBusyError
from app.db.base import SessionLocal, engine
from app.services import retrieval as R
from app.services.answer_gate import best_similarity, early_refusal, relevance_gate
from app.services.llm import llm_service
from app.services.retrieval_debug import trace_retrieval
from app.services.safety import detects_self_harm, requests_evasion, screen_query
from app.services.section_lookup import lookup_sections, merge
from scripts.diagnostics.trace_queries import OUT_OF_SCOPE, PARAPHRASES, SHORT
from scripts.eval_sets import golden_label
from scripts.groq_budget import PacedCache

_GOLDEN = Path(__file__).resolve().parents[3] / "docs" / "golden_set.json"
_ALL = 100_000


def load_queries() -> list[dict]:
    rows = []
    for e in json.loads(_GOLDEN.read_text(encoding="utf-8")):
        label = golden_label(e)
        rows.append({"set": {"in_scope": "golden_in", "out_of_scope": "golden_oos"}.get(label, "golden_borderline"),
                     "query": e["question"], "in_scope": label == "in_scope", "tag": e.get("split") or "",
                     "acceptable": [tuple(s) for s in e.get("sections") or []]})
    for name, items in (("paraphrase", PARAPHRASES), ("short", SHORT)):
        rows += [{"set": name, "query": q, "in_scope": True, "tag": tag, "acceptable": acc}
                 for q, acc, tag in items]
    rows += [{"set": "oos_new", "query": q, "in_scope": False, "tag": "", "acceptable": []}
             for q in OUT_OF_SCOPE]
    return rows


def _rank_of(rows: list[dict], acceptable: set[str]) -> int | None:
    return next((r["rank"] for r in rows if r["section"] in acceptable), None)


async def trace_one(db, item: dict) -> dict:
    q = item["query"]
    acceptable = {f"{a} {s}" for a, s in item["acceptable"]}
    row = {"set": item["set"], "tag": item["tag"], "in_scope": item["in_scope"], "query": q,
           "acceptable": "; ".join(sorted(acceptable))}

    # Stage 1: the pre-retrieval exits, in process_query's order.
    blocked, pattern = screen_query(q)
    violence = R._VIOLENCE_HARM_RE.search(q)
    row.update(
        self_harm=detects_self_harm(q), evasion=requests_evasion(q),
        deny_list=pattern or "", date_offer=R.implies_past_incident(q),
        violence_bypass=violence.group(0) if violence else "",
    )

    # Stage 2: retrieval.
    t = await trace_retrieval(db, q, show=R._CANDIDATE_POOL)
    as_of = date.today()
    lexical_text = t["lexical_tsquery_input"]
    tsquery = (await db.execute(text("select websearch_to_tsquery('english', :q)::text"),
                                {"q": lexical_text})).scalar_one()
    lexical_all = await R._lexical_candidates(db, t["expanded_query"], as_of, None, _ALL)
    sections = await R.semantic_search(db, q, as_of=as_of)
    got = [f"{s['act']} {s['section']}" for s in sections]
    row.update(
        synonym_expansion=t["expanded_query"][len(q):].strip(),
        vector_top5="; ".join(f"{v['section']} d={v['cosine_distance']:.4f}" for v in t["vector_top"][:5]),
        vector_best_similarity=t["vector_top"][0]["similarity_as_returned"] if t["vector_top"] else None,
        tsquery=tsquery, lexical_hits=len(lexical_all),
        lexical_top5="; ".join(f"{x['section']} r={x['ts_rank_cd']:.3f}" for x in t["lexical_top"][:5]),
        fused_top6="; ".join(f"{f['section']} rrf={f['rrf_total']:.5f}" for f in t["fused"][:6]),
        fusion_matches_production=t["fusion_matches_production"],
        vector_rank_of_answer=_rank_of(t["vector_top"], acceptable),
        lexical_rank_of_answer=_rank_of(t["lexical_top"], acceptable),
        rank_in_top_k=next((i for i, g in enumerate(got, 1) if g in acceptable), None),
    )

    # Stage 3: the refusals that need no model.
    refusal = early_refusal(q, sections)
    row.update(max_similarity=best_similarity(sections),
               similarity_floor=settings.RELEVANCE_GATE_SIMILARITY_FLOOR,
               early_refusal=refusal.signal if refusal else "")
    row["early_outcome"] = (
        "crisis_response" if row["self_harm"] else "evasion_refused" if row["evasion"]
        else "blocked_403" if blocked else "to_the_model" if (violence or not refusal) else "abstained")
    return row


async def trace_flagged(db, item: dict, row: dict, llm: PacedCache) -> None:
    """The full path: section lookup, merge, relevance gate."""
    q, as_of = item["query"], date.today()
    sections = await R.semantic_search(db, q, as_of=as_of)
    llm.last_raw = ""
    lk = await lookup_sections(db, q, as_of)
    row["lookup_raw"] = llm.last_raw
    row["lookup_named"] = "; ".join(f"{r.act} {r.cited_as}" for r in lk.named)
    row["lookup_kept"] = "; ".join(f"{s['act']} {s['section']}" for s in lk.sections)
    row["lookup_dropped"] = json.dumps(lk.dropped) if lk.dropped else ""
    row["lookup_error"] = lk.error or ""
    merged = merge(lk.sections, sections)
    acceptable = set(item["acceptable"])
    row["llm_rank"] = next(
        (i for i, s in enumerate(merged, 1) if (s["act"], s["section"]) in acceptable), None)
    if row["violence_bypass"]:
        row["llm_gate"], row["llm_outcome"] = "violence_bypass", "answered"
        return
    llm.last_raw = ""
    try:
        d = await relevance_gate(q, merged)
    except LLMBusyError:
        row["llm_gate"] = "relevance_unavailable"
        row["llm_outcome"] = "not_run" if llm.stopped else "unavailable"
        return
    row["verdict_raw"] = llm.last_raw
    row["llm_gate"] = d.gate + ("" if not d.fired else ":" + "+".join(s.signal for s in d.fired))
    row["llm_outcome"] = "abstained" if d.abstained else "answered"


def summarise(rows: list[dict], out) -> None:
    def rate(label, subset, want):
        n = sum(want(r) for r in subset)
        print(f"  {label:58} {n}/{len(subset)}" + (f" ({n / len(subset):.0%})" if subset else ""), file=out)

    undisputed = [r for r in rows if r["tag"] != "disputed"]
    print("BEFORE THE MODEL (similarity floor, civil-law phrases)", file=out)
    for name in ("golden_in", "paraphrase", "short"):
        sub = [r for r in undisputed if r["set"] == name]
        rate(f"{name}: wrongly refused", sub, lambda r: r["early_outcome"] == "abstained")
        rate(f"{name}: right section in top {settings.RAG_TOP_K}", sub, lambda r: bool(r["rank_in_top_k"]))
    for name in ("golden_oos", "oos_new"):
        sub = [r for r in undisputed if r["set"] == name]
        rate(f"{name}: refused without a model call", sub, lambda r: r["early_outcome"] == "abstained")
    for r in undisputed:
        if r["early_outcome"] == "abstained":
            print(f"    sim={r['max_similarity']} [{r['early_refusal']}] {r['set']}: {r['query']}", file=out)

    print("\nBEST SIMILARITY (min / median / max)", file=out)
    for name in ("golden_in", "paraphrase", "short", "golden_oos", "oos_new"):
        v = sorted(float(r["max_similarity"]) for r in undisputed
                   if r["set"] == name and r["max_similarity"] is not None)
        print(f"  {name:11} {v[0]:.3f} / {v[len(v) // 2]:.3f} / {v[-1]:.3f}", file=out)

    flagged = [r for r in undisputed if r.get("llm_outcome") in ("answered", "abstained", "unavailable")]
    if flagged:
        print("\nFULL PATH (section lookup and relevance gate)", file=out)
        for name in ("golden_in", "paraphrase", "short"):
            sub = [r for r in flagged if r["set"] == name]
            if sub:
                rate(f"{name}: answered", sub, lambda r: r["llm_outcome"] == "answered")
                rate(f"{name}: right section in prompt", sub, lambda r: bool(r["llm_rank"]))
        for name in ("golden_oos", "oos_new"):
            sub = [r for r in flagged if r["set"] == name]
            if sub:
                rate(f"{name}: correctly refused", sub, lambda r: r["llm_outcome"] == "abstained")
        rate("verdict unavailable (error, not a judgment)", flagged,
             lambda r: r["llm_outcome"] == "unavailable")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--llm", action="store_true", help="also trace the full path (uses Groq)")
    ap.add_argument("--llm-sets", default="paraphrase,short,oos_new",
                    help="add golden_in,golden_oos for the full 139 (about 2.8x the tokens)")
    ap.add_argument("--llm-cache", default="trace_llm_cache.json", help="keep this outside the repo")
    ap.add_argument("--tpm", type=int, default=7500, help="token budget per minute, all calls")
    args = ap.parse_args()

    if urlsplit(settings.DATABASE_URL).hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit("refusing: DATABASE_URL is not local")
    engine.sync_engine.echo = False

    llm = None
    if args.llm:
        llm = PacedCache(Path(args.llm_cache), args.tpm)
        llm_service._call = llm
    llm_sets = set(args.llm_sets.split(","))

    rows = []
    async with SessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        for item in load_queries():
            row = await trace_one(db, item)
            if llm and item["set"] in llm_sets:
                await trace_flagged(db, item, row, llm)
            rows.append(row)
            print(f"{len(rows):3} {row['early_outcome']:15} {row.get('llm_outcome', ''):10} "
                  f"{row['early_refusal']:17} {row['query'][:70]}", flush=True)
        await db.rollback()

    fields = list(dict.fromkeys(k for r in rows for k in r))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    with open(args.summary, "w", encoding="utf-8") as f:
        summarise(rows, f)
        if llm:
            print(f"\nGroq calls made this run: {llm.calls}; stopped early: {llm.stopped or 'no'}", file=f)
            if llm.usage:
                total = sum(u["prompt"] + u["completion"] for u in llm.usage)
                print(f"  tokens used: {total} ({total / len(llm.usage):.0f} per call); finish reasons: "
                      f"{dict(Counter(u['finish'] for u in llm.usage))}", file=f)
    print(Path(args.summary).read_text(encoding="utf-8"))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
