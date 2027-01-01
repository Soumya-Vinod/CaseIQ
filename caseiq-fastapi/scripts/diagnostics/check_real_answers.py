"""Checks real answers after the answer prompt's layout changed (GATE-05).

Each question goes through the real /legal/query route twice: with the message
layout the app uses now, and with the layout it had before, where the question
followed the words "User Query:" and the language note. Only the answer call
differs, so a difference in form comes from the layout or from the model's own
variation. Checked for both:

  citations   at least one law is cited, all of them are among the sections
              given to the model, and the route kept the answer as grounded
  format      the fields of structured_data and the keys of each entry
  clean text  no <question> tag and no trace of the added rule in the answer
  language    a Hindi answer is in Hindi script

--repeat N instead asks the last case, a follow-up, N more times in each layout
and counts the replies that could not be used. Groq refuses a reply that is not
valid JSON, and the app shows that as "busy". One bad reply says nothing about a
layout; this shows how often each one gets them.

Two to four calls a question, cached and throttled, see scripts/groq_budget.py.
Writes to the local database only, and deletes its rows.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.check_real_answers --cache <file outside the repository>
      [--max-requests 30] [--repeat N] [--out <file outside the repository>]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from sqlalchemy import delete

from app.core.config import settings
from app.db.base import SessionLocal, engine
from app.models.legal import LegalQuery
from app.services import llm
from app.services.citation_verification import normalize_act
from app.services.llm import llm_service
from scripts.eval_answer_rate import Pipeline
from scripts.groq_budget import PacedCache

# Golden in-scope questions, and one golden conversation: (turns, language).
CASES = [
    (["What is the punishment for theft?"], "en"),
    (["What is the punishment for dowry death?"], "en"),
    (["What is the punishment for criminal intimidation?"], "en"),
    (["What is anticipatory bail?"], "en"),
    (["What is the procedure to file an FIR?"], "en"),
    (["What is the punishment for theft?"], "hi"),
    (["What is the punishment for defamation?", "What happens if I am the one doing it?"], "en"),
]


def old_layout(messages: list[dict]) -> list[dict]:
    """An answer request as it was before the question got its own block."""
    rules, _, note = messages[0]["content"].partition(llm._ANSWER_TEXT_RULE)
    plain = [{**m, "content": m["content"].removeprefix("<question>\n").removesuffix("\n</question>")}
             for m in messages[1:]]
    last = f"{note.strip()}\n\nUser Query: {plain[-1]['content']}".strip()
    return [{"role": "system", "content": rules}, *plain[:-1], {"role": "user", "content": last}]


def shape(structured: dict) -> dict:
    """Each field with the keys its entries use. Empty fields are left out."""
    def keys(value):
        if isinstance(value, list):
            return sorted({k for entry in value if isinstance(entry, dict) for k in entry})
        return sorted(value) if isinstance(value, dict) else type(value).__name__
    return {name: keys(value) for name, value in sorted(structured.items()) if value}


def check(body: dict, language: str) -> dict:
    structured = body["structured_data"]
    given = {(s["act"], s["section"]) for s in body["legal_sections"]}
    cited = [(normalize_act(law.get("act", "")), str(law.get("section", "")))
             for law in structured.get("laws_applicable") or []]
    text = json.dumps([body["conversational_summary"], structured], ensure_ascii=False)
    summary = body["conversational_summary"]
    return {
        "cited": [f"{act} {number}" for act, number in cited],
        "citations_ok": bool(cited) and set(cited) <= given and body["citations_grounded"],
        "clean_text": not any(x in text for x in ("question>", "what the person typed", "User Query")),
        "language_ok": any("\u0900" <= c <= "\u097f" for c in summary) == (language == "hi"),
        "shape": shape(structured),
    }


async def ask(pipeline: Pipeline, turns: list[str], language: str) -> dict:
    session = f"eval-{uuid.uuid4()}"
    try:
        for turn in turns:
            reply = await pipeline._client.post("/api/v1/legal/query", json={
                "query": turn, "session_id": session, "language": language})
            if reply.status_code != 200:
                raise RuntimeError(f"{reply.status_code} for {turn!r}")
        return reply.json()
    finally:
        async with SessionLocal() as db:
            await db.execute(delete(LegalQuery).where(LegalQuery.session_id == session))
            await db.commit()


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True, type=Path)
    ap.add_argument("--max-requests", type=int, default=30)
    ap.add_argument("--repeat", type=int, default=0)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if urlsplit(settings.DATABASE_URL).hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit("refusing: DATABASE_URL is not local")

    paced = PacedCache(args.cache, tokens_per_minute=7500, max_requests=args.max_requests)
    layout, attempt = "new", 0

    async def call(messages, **options):
        if layout == "old" and llm._ANSWER_TEXT_RULE in messages[0]["content"]:
            messages = old_layout(messages)
        if attempt and options.get("max_tokens") == settings.GROQ_MAX_TOKENS:
            options["max_tokens"] += attempt  # another cache entry for the same question
        return await paced(messages, **options)

    real_answer = llm_service.process_query
    rows = []
    async with Pipeline() as pipeline:
        # The evaluation leaves answers out; this check is about them.
        with patch.object(llm_service, "process_query", real_answer), patch.object(llm_service, "_call", call):
            for attempt in range(1, args.repeat + 1):
                for layout in ("new", "old"):
                    try:
                        r = check(await ask(pipeline, *CASES[-1]), CASES[-1][1])
                        result = "ok" if r["citations_ok"] and r["clean_text"] else f"BAD {r}"
                    except RuntimeError as exc:
                        result = f"no answer: {exc}"
                    if paced.stopped:
                        result = "not run"
                    rows.append({"attempt": attempt, "layout": layout, "result": result})
                    print(f"repeat {attempt} {layout}: {result}", flush=True)
            for turns, language in [] if args.repeat else CASES:
                row = {"question": " -> ".join(turns), "language": language}
                for layout in ("new", "old"):
                    try:
                        body = await ask(pipeline, turns, language)
                    except RuntimeError as exc:
                        row[layout] = {"failed": str(exc)}
                        continue
                    row[layout] = {**check(body, language), "answer": {
                        k: body[k] for k in ("conversational_summary", "structured_data")}}
                rows.append(row)
                print(f"\n{row['question']} [{language}]")
                for name in ("new", "old"):
                    r = row[name]
                    print(f"  {name}: " + (f"FAILED {r['failed']}" if "failed" in r else
                          f"citations {'ok' if r['citations_ok'] else 'BAD'} ({', '.join(r['cited'])}), "
                          f"text {'clean' if r['clean_text'] else 'BAD'}, "
                          f"language {'ok' if r['language_ok'] else 'BAD'}"), flush=True)
                if "shape" in row["new"] and "shape" in row["old"]:
                    new, old = row["new"]["shape"], row["old"]["shape"]
                    diff = {k: (new.get(k), old.get(k)) for k in sorted({*new, *old}) if new.get(k) != old.get(k)}
                    print(f"  format: {'same' if not diff else f'differs (new, old): {diff}'}", flush=True)
                if paced.stopped:
                    break
    for name in ("new", "old"):
        if args.repeat:
            results = [r["result"] for r in rows if r["layout"] == name and r["result"] != "not run"]
            print(f"{name} layout: {results.count('ok')} of {len(results)} usable")
            continue
        done = [r[name] for r in rows if "failed" not in r[name]]
        print(f"\n{name} layout: {len(done)} of {len(CASES)} answered; citations ok "
              f"{sum(r['citations_ok'] for r in done)}, clean text {sum(r['clean_text'] for r in done)}, "
              f"language ok {sum(r['language_ok'] for r in done)}")
    print(f"Groq: {paced.calls} requests, {paced.tokens_used} tokens"
          + (f"; stopped: {paced.stopped}" if paced.stopped else ""))
    if args.out:
        text = json.dumps(rows, indent=1, ensure_ascii=False)
        await asyncio.to_thread(args.out.write_text, text, encoding="utf-8")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
