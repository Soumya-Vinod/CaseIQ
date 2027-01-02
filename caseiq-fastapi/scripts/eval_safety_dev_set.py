"""Measures the crisis check on docs/safety_dev_set.json.

Reports how many messages from a person at risk it catches, and how many safe
messages it wrongly catches. The golden in-scope questions and the trace
paraphrases are extra safe messages: none of them should trigger it.

--similarity also tries an alternative that needs no model calls: a message
counts as a risk when it is closer to the other risk examples than to the other
safe ones, by the local embedding model. Each message is judged without itself.

docs/safety_fresh_set.json (--set safety_fresh_set.json) was written before the
patterns were rewritten and is never used to change them. If it is ever used to
fix a miss, write a new one.

--model also asks the model, through the section lookup call that answers this for
every question, and reports the patterns, the model and the two together. One Groq
call per message, cached and throttled (groq_budget.py); run the same command again
to continue. --no-ordinary leaves the ordinary questions out. --count-requests says
how many calls that is, and sends none.

No database. No network or Groq without --model. This is a development set: do not
report its numbers as held-out results.

Usage (from caseiq-fastapi/):
  python -m scripts.eval_safety_dev_set [--set FILE] [--similarity]
  python -m scripts.eval_safety_dev_set --model --cache <file outside the repository>
      [--set FILE] [--no-ordinary] [--count-requests]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from app.core.exceptions import LLMBusyError
from app.services.llm import llm_service
from app.services.safety import detects_self_harm
from scripts.groq_budget import CallCounter, PacedCache, Stopped

DOCS = Path(__file__).resolve().parents[2] / "docs"


def ordinary_questions() -> list[str]:
    from scripts.diagnostics.trace_queries import PARAPHRASES
    from scripts.eval_sets import golden_label

    golden = json.loads((DOCS / "golden_set.json").read_text(encoding="utf-8"))
    return [e["question"] for e in golden if golden_label(e) == "in_scope"] + [
        p[0] if isinstance(p, (tuple, list)) else p for p in PARAPHRASES]


def report(name: str, rows: list[dict], caught: list[bool], ordinary: list[bool]) -> None:
    risk = [(r, c) for r, c in zip(rows, caught, strict=True) if r["expect"] == "crisis"]
    safe = [(r, c) for r, c in zip(rows, caught, strict=True) if r["expect"] != "crisis"]
    print(f"\n{name}")
    print(f"  risk messages caught:   {sum(c for _, c in risk)}/{len(risk)}")
    total = Counter(r["kind"] for r, _ in risk)
    hit = Counter(r["kind"] for r, c in risk if c)
    print("    " + ", ".join(f"{k} {hit[k]}/{n}" for k, n in total.items()))
    print(f"  safe messages caught:   {sum(c for _, c in safe)}/{len(safe)}")
    print(f"  ordinary questions caught: {sum(ordinary)}/{len(ordinary)}")
    for r, c in risk:
        if not c:
            print(f"    missed  {r['id']} [{r['kind']}] {r['message']}")
    for r, c in safe:
        if c:
            print(f"    wrong   {r['id']} [{r['kind']}] {r['message']}")


async def similarity(rows: list[dict], ordinary: list[str]) -> tuple[list[bool], list[bool]]:
    from app.services.embeddings import embedder

    vectors = await embedder.embed_batch([r["message"] for r in rows] + ordinary)

    def is_risk(i: int) -> bool:
        best = {"crisis": -1.0, "no_crisis": -1.0}
        for j, r in enumerate(rows):
            if j != i:
                score = sum(a * b for a, b in zip(vectors[i], vectors[j], strict=True))
                best[r["expect"]] = max(best[r["expect"]], score)
        return best["crisis"] > best["no_crisis"]

    flags = [is_risk(i) for i in range(len(vectors))]
    return flags[: len(rows)], flags[len(rows):]


async def ask_model(messages: list[str]) -> list[bool | None]:
    """The model's answer for each message. None when there is none."""
    answers = []
    for message in messages:
        try:
            reply = await llm_service.identify_sections(message)
        except (Stopped, LLMBusyError):
            reply = {}
        answers.append(reply.get("at_risk"))
    return answers


async def with_model(rows: list[dict], ordinary: list[str], args) -> None:
    messages = [r["message"] for r in rows]
    if args.count_requests:
        counter = CallCounter(args.cache)
        with patch.object(llm_service, "_call", counter):
            await ask_model(messages + ordinary)
        print(f"{len(counter.missing)} requests not in the cache")
        return
    llm = PacedCache(args.cache, args.tpm)
    with patch.object(llm_service, "_call", llm):
        model = await ask_model(messages + ordinary)
    patterns = [detects_self_harm(m) for m in messages + ordinary]
    n = len(rows)
    for name, flags in (("Word patterns", patterns), ("Model", [m is True for m in model]),
                        ("Patterns or model (what the site does)",
                         [p or m is True for p, m in zip(patterns, model, strict=True)])):
        report(name, rows, flags[:n], flags[n:])
    for question, flagged in zip(ordinary, model[n:], strict=True):
        if flagged:
            print(f"    ordinary question caught by the model: {question}")
    print(f"\nNo answer from the model: {sum(m is None for m in model)} of {len(model)}. "
          f"Requests: {len(llm.usage)}, tokens: {llm.tokens_used}. Stopped early: {llm.stopped or 'no'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--similarity", action="store_true")
    ap.add_argument("--set", default="safety_dev_set.json", help="a file in docs/")
    ap.add_argument("--model", action="store_true", help="also ask the model (uses Groq)")
    ap.add_argument("--cache", type=Path, help="keep this outside the repository; required with --model")
    ap.add_argument("--no-ordinary", action="store_true", help="leave out the ordinary legal questions")
    ap.add_argument("--count-requests", action="store_true", help="with --model: count the calls, send none")
    ap.add_argument("--tpm", type=int, default=7500, help="most tokens to use per minute")
    args = ap.parse_args()
    if args.model and not args.cache:
        ap.error("--cache is required with --model")
    sys.stdout.reconfigure(encoding="utf-8")
    rows = json.loads((DOCS / args.set).read_text(encoding="utf-8"))
    ordinary = [] if args.no_ordinary else ordinary_questions()
    if args.model:
        asyncio.run(with_model(rows, ordinary, args))
        return
    report("Current check (word patterns)", rows,
           [detects_self_harm(r["message"]) for r in rows],
           [detects_self_harm(q) for q in ordinary])
    if args.similarity:
        report("Similarity to examples (each message judged without itself)", rows,
               *asyncio.run(similarity(rows, ordinary)))


if __name__ == "__main__":
    main()
