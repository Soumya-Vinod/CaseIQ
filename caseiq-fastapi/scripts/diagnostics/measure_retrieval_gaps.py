"""Two measurements behind docs/review/full-review-2026-12.md:

  1. RET-03: how much of each Act's text fits inside the embedding model's
     token window, and so can be found by semantic search at all.
  2. COMP-01: whether ordinary complaint narratives keep their citations under
     the route's own code (app/api/v1/complaints.py find_citations). At most two
     Groq calls per narrative; throttled and cached, see scripts/groq_budget.py.
     Skipped without --cache.

Read-only: opens a READ ONLY transaction and refuses a non-local database.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.measure_retrieval_gaps [--cache <file outside the repository>]
"""
from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from sqlalchemy import select, text

from app.api.v1.complaints import find_citations
from app.core.config import settings
from app.db.base import SessionLocal, engine
from app.models.corpus import Act, SectionVersion
from app.services.embeddings import embedder
from app.services.llm import llm_service
from scripts.groq_budget import PacedCache

NARRATIVES = [
    ("theft", "Yesterday at around 6 pm my motorcycle was stolen from outside the railway station. "
              "I had locked it and parked it near the ticket counter. The lock was found broken."),
    ("cruelty", "My husband and his mother have been beating me and demanding a car and five lakh "
                "rupees from my parents since our wedding. Last week they locked me out of the house."),
    ("cheating", "A man who said he was a recruiter took forty thousand rupees from me for a job "
                 "abroad. The job does not exist and he has switched off his phone."),
    ("intimidation", "My neighbour came to my house with a knife and said he would kill me if I did "
                     "not withdraw my complaint against him."),
    ("stalking", "A man from my office follows me home every day and keeps sending me messages even "
                 "after I told him to stop."),
    ("assault", "Three men stopped me on the road, hit me with sticks and fractured my left arm."),
    ("breach of trust", "I gave my gold jewellery to a friend for safe keeping and he sold it and "
                        "refuses to return the money."),
    ("trespass", "Two people broke the lock of my house at night, entered the house and took a "
                 "laptop and cash."),
]


async def measure_window(db) -> None:
    # fastembed exposes no public tokenizer. Read the limit, then lift it on
    # this process's copy only, so full lengths can be counted.
    tokenizer = embedder._model.model.tokenizer
    limit = tokenizer.truncation["max_length"]
    tokenizer.no_truncation()
    try:
        rows = (await db.execute(
            select(Act.act_code, SectionVersion.marginal_note, SectionVersion.section_text)
            .join(Act, SectionVersion.act_id == Act.id)
        )).all()
        lengths: dict[str, list[int]] = defaultdict(list)
        for act, note, body in rows:
            lengths[act].append(len(tokenizer.encode(f"{note}. {body}").ids))
    finally:
        tokenizer.enable_truncation(max_length=limit)

    print(f"EMBEDDING WINDOW: {limit} tokens ({embedder.model_id})")
    lengths["all"] = [n for act in list(lengths) for n in lengths[act]]
    for act, ns in lengths.items():
        seen = sum(min(n, limit) for n in ns) / sum(ns)
        print(f"  {act:5} {sum(n > limit for n in ns):5}/{len(ns):<5} sections cut; "
              f"{seen:.0%} of tokens embedded")


async def measure_complaints(db) -> None:
    print("\nCOMPLAINT CITATIONS")
    kept = 0
    for label, narrative in NARRATIVES:
        sections, gate = await find_citations(db, narrative)
        kept += not gate.abstained
        why = gate.gate if not gate.abstained else "+".join(s.signal for s in gate.fired)
        found = ", ".join(f"{s['act']} {s['section']}" for s in sections)
        print(f"  {'DROPPED' if gate.abstained else 'kept':8} {label:16} {why:18} {found}", flush=True)
    print(f"  {kept}/{len(NARRATIVES)} narratives keep their citations")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path)
    cache = ap.parse_args().cache
    if urlsplit(settings.DATABASE_URL).hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit("refusing: DATABASE_URL is not local")
    async with SessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        await measure_window(db)
        if cache:
            with patch.object(llm_service, "_call", PacedCache(cache, tokens_per_minute=7500)):
                await measure_complaints(db)
        await db.rollback()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
