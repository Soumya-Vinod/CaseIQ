"""Abstention tracer: runs each query through the real pipeline functions, in
the order app.api.v1.legal.process_query calls them, and records every stage.
Nothing is reimplemented -- every verdict comes from the imported function the
route itself uses. Mirrors a FIRST turn: no history, so no carry-forward.

Both gate configurations are traced from one run:
  default_*  the old classifier gate, which the nightly eval still scores:
             app.services.answer_gate.classifier_gate
  llm_*      section lookup and relevance gate, what production
             runs (--llm). Two Groq calls per
             query. Replies are cached on disk and calls are throttled, see
             scripts/groq_budget.py. Unmade calls are recorded as "not_run", never as refusals.

Generation is NOT run: this measures whether a question reaches the model.

Read-only: opens a READ ONLY transaction and refuses a non-local database.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.trace_pipeline --out ../docs/review/trace-results.csv
  python -m scripts.diagnostics.trace_pipeline --llm --llm-sets paraphrase,short,oos_new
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
from app.services.answer_gate import classifier_gate, relevance_gate
from app.services.domain_classifier import DOMAIN_GATE_THRESHOLD, in_scope_probability
from app.services.embeddings import embedder
from app.services.llm import llm_service
from app.services.retrieval_debug import trace_retrieval
from app.services.safety import detects_self_harm, requests_evasion, screen_query
from app.services.section_lookup import lookup_sections, merge
from scripts.diagnostics.trace_queries import (
    OUT_OF_SCOPE, PARAPHRASES, SHORT, STYLE_PAIRS_IN_SCOPE, STYLE_PAIRS_OUT_OF_SCOPE,
)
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

    # Stage 3: the code-default gate.
    gate = classifier_gate(q, sections)
    by = {s.signal: s for s in gate.observed}
    fired = [s.signal for s in gate.fired]
    row.update(
        max_similarity=by["low_similarity"].value, similarity_threshold=settings.ABSTENTION_SIMILARITY_THRESHOLD,
        similarity_floor_skipped_by_lexical_hit=bool(by["low_similarity"].detail),
        top_hit_margin=by["ambiguous_top_hit"].value, margin_threshold=R.AMBIGUOUS_TOP_HIT_MARGIN,
        classifier_prob=by["domain_classifier"].value, classifier_threshold=DOMAIN_GATE_THRESHOLD,
        default_gate_fired="+".join(fired),
    )
    row["default_outcome"] = (
        "crisis_response" if row["self_harm"] else "evasion_refused" if row["evasion"]
        else "blocked_403" if blocked else "answered" if (violence or not fired) else "abstained")
    return row


async def trace_flagged(db, item: dict, row: dict, llm: PacedCache) -> None:
    """The flags-on path: section lookup, merge, relevance gate."""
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
    print("OLD CONFIG (classifier gate, no section lookup)", file=out)
    for name in ("golden_in", "paraphrase", "short"):
        sub = [r for r in undisputed if r["set"] == name]
        rate(f"{name}: answered", sub, lambda r: r["default_outcome"] == "answered")
        rate(f"{name}: right section in top {settings.RAG_TOP_K}", sub, lambda r: bool(r["rank_in_top_k"]))
    for name in ("golden_oos", "oos_new"):
        sub = [r for r in undisputed if r["set"] == name]
        rate(f"{name}: correctly refused", sub, lambda r: r["default_outcome"] == "abstained")

    wrong = [r for r in undisputed if r["in_scope"] and r["default_outcome"] == "abstained"]
    print(f"\nWRONG ABSTENTIONS: {len(wrong)}, by signal combination that fired", file=out)
    for combo, n in Counter(r["default_gate_fired"] for r in wrong).most_common():
        print(f"  {n:3}  {combo}", file=out)
    print(f"  of these, right section WAS in top {settings.RAG_TOP_K}: "
          f"{sum(bool(r['rank_in_top_k']) for r in wrong)}/{len(wrong)}", file=out)
    for r in wrong:
        print(f"    p={r['classifier_prob']:.3f} margin={r['top_hit_margin']:.3f} sim={r['max_similarity']} "
              f"rank={r['rank_in_top_k']} [{r['default_gate_fired']}] {r['query']}", file=out)

    print("\nSCORE DISTRIBUTIONS (min / median / max)", file=out)
    for field in ("classifier_prob", "vector_best_similarity", "top_hit_margin"):
        for name in ("golden_in", "paraphrase", "short", "golden_oos", "oos_new"):
            v = sorted(float(r[field]) for r in undisputed if r["set"] == name and r[field] is not None)
            print(f"  {field:24} {name:11} {v[0]:.3f} / {v[len(v) // 2]:.3f} / {v[-1]:.3f}", file=out)

    flagged = [r for r in undisputed if r.get("llm_outcome") in ("answered", "abstained", "unavailable")]
    if flagged:
        print("\nPRODUCTION CONFIG (section lookup + LLM relevance gate)", file=out)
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


async def style_probe(out) -> None:
    print("\nCLASSIFIER STYLE PROBE: same subject, impersonal vs first-person", file=out)
    for label, pairs in (("in scope", STYLE_PAIRS_IN_SCOPE), ("out of scope", STYLE_PAIRS_OUT_OF_SCOPE)):
        for a, b in pairs:
            pa, pb = [in_scope_probability(await embedder.embed(R.expand_query_synonyms(x))) for x in (a, b)]
            print(f"  {label:12} {pa:.3f} {a:58} | {pb:.3f} {b}", file=out)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="../docs/review/trace-results.csv")
    ap.add_argument("--summary", default="../docs/review/trace-summary.txt")
    ap.add_argument("--llm", action="store_true", help="also trace the flags-on path (uses Groq)")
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
            print(f"{len(rows):3} {row['default_outcome']:15} {row.get('llm_outcome', ''):10} "
                  f"{row['default_gate_fired']:40} {row['query'][:70]}", flush=True)
        await db.rollback()

    fields = list(dict.fromkeys(k for r in rows for k in r))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    with open(args.summary, "w", encoding="utf-8") as f:
        summarise(rows, f)
        await style_probe(f)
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
