"""Checks that Groq accepts JSON mode with the real prompts and model, and that
every structured reply can be used. Seven small calls, no database.

Replies are cached on disk, calls are paced, and it stops at the first 429.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.check_json_replies --cache <path outside the repo>
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from app.services.llm import llm_service
from scripts.diagnostics.trace_pipeline import PacedCache

THEFT = {
    "act": "BNS", "section": "303", "title": "Theft",
    "text": "(2) Whoever commits theft shall be punished with imprisonment of either description "
            "for a term which may extend to three years, or with fine, or with both.",
}
CUSTODY = {
    "act": "BNSS", "section": "58", "title": "Person arrested not to be detained over 24 hours",
    "text": "No police officer shall detain in custody a person arrested without warrant for a "
            "period which shall not, in the absence of a special order of a Magistrate, exceed "
            "twenty-four hours.",
}
SECTIONS = [{**s, "snippet": s["text"]} for s in (THEFT, CUSTODY)]
CONTEXT = "RETRIEVED LEGAL SECTIONS:\n" + "\n".join(
    f"{s['act']} {s['section']} ({s['title']}): {s['text']}" for s in SECTIONS)
QUESTION = "What is the punishment for theft?"


def _answer(question: str, language: str = "en", history: list[dict] | None = None):
    return llm_service.process_query(question, language=language, history=history or [],
                                     rag_context=CONTEXT, retrieval_strength=0.6)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True, type=Path, help="keep this outside the repo")
    cache = PacedCache(ap.parse_args().cache, tokens_per_minute=7500)
    llm_service._call = cache

    history = [{"role": "user", "content": QUESTION},
               {"role": "assistant", "content": "Up to three years under BNS 303."}]
    checks = {
        "answer": lambda: _answer(QUESTION),
        "answer in Hindi": lambda: _answer("चोरी की सज़ा क्या है?", "hi"),
        "follow-up": lambda: _answer("Is theft punished with a fine?", history=history),
        "relevance verdict": lambda: llm_service.judge_answerability(QUESTION, SECTIONS),
        "section lookup": lambda: llm_service.identify_sections(QUESTION),
        "timeline": lambda: llm_service.generate_timeline("The police arrested me", [CUSTODY]),
        "related questions": lambda: llm_service.related_questions(QUESTION, "Up to three years."),
    }
    failed = 0
    for name, call in checks.items():
        if cache.stopped:
            print(f"NOT RUN  {name}: {cache.stopped}")
            continue
        try:
            reply = await call()
        except Exception as exc:
            failed += 1
            print(f"FAILED   {name}: {type(exc).__name__}: {exc}")
            continue
        ok = bool(reply)  # related_questions swallows errors and returns an empty list
        failed += not ok
        print(f"{'OK' if ok else 'FAILED':8} {name}: {str(reply)[:160]}")
    tokens = sum(u["prompt"] + u["completion"] for u in cache.usage)
    print(f"{cache.calls} Groq calls, {tokens} tokens, finish reasons "
          f"{[u['finish'] for u in cache.usage]}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    asyncio.run(main())
