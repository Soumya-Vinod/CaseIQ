"""Does a question get answered, and should it have been?

eval_golden_set.py scores retrieval. This scores the decision that follows, in
production's configuration: section lookup and the LLM relevance gate on. Each
question goes through the real POST /legal/query route. Only writing the answer
is replaced by a stub, because it happens after the decision and cannot change
it. Language detection and related questions are off for the same reason.

Sets:
  golden        docs/golden_set.json
  held_out      docs/held_out_set.json, written by the owner; may be empty
  paraphrase    diagnostics/trace_queries.py, a development check only
  conversation  docs/conversation_set.json; the last turn is scored

Rates, per set. Borderline questions and LLM failures are in none of them:
  answer rate                in-scope questions answered
  false-refusal rate         in-scope questions refused
  out-of-scope refusal rate  out-of-scope questions refused
  right section in top 6     in-scope questions where retrieval alone finds an
                             acceptable section; needs no model call

Costs two Groq calls per question, from the same daily quota as production if
the keys share an organization. Replies are cached as they arrive, calls are
throttled, and the run stops at --max-tokens or when every Groq key has reached
its daily limit (groq_budget.py).
Run the same command again to continue: cached questions cost nothing. Questions
not reached are reported as not run, never as refused. Questions are asked in a
fixed shuffled order, so an unfinished run is a fair sample of its set.

Writes its own session rows to the database and deletes them afterwards, so it
calls the shared write guard first. It has no --yes: it refuses a database that
is not local even when the guard has been confirmed.

Usage (from caseiq-fastapi/):
  python -m scripts.eval_answer_rate --cache <file outside the repository>
  python -m scripts.eval_answer_rate --cache <file> --llm-sets none    # retrieval only
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.api.v1 import legal
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.ratelimit import limiter
from app.db.base import SessionLocal, engine
from app.models.legal import LegalQuery
from app.services.llm import llm_service
from app.services.retrieval import semantic_search
from scripts.eval_golden_set import _run_header
from scripts.eval_sets import (
    DOCS, LABELS, Case, load_conversations, load_golden, load_held_out, load_paraphrases,
)

from scripts.groq_budget import PacedCache, read_log
from scripts.lib.production_guard import confirm_writable_target

SETS = ("held_out", "golden", "conversation", "paraphrase")

ANSWERED, REFUSED = "answered", "refused"
CRISIS = "crisis_support"      # fixed helpline message: neither an answer nor a refusal
LLM_FAILURE = "llm_failure"    # the model was unreachable or unusable
NOT_RUN = "not_run"


def load_cases() -> dict[str, list[Case]]:
    return {"conversation": load_conversations(DOCS / "conversation_set.json"),
            "held_out": load_held_out(DOCS / "held_out_set.json"),
            "golden": load_golden(DOCS / "golden_set.json"),
            "paraphrase": load_paraphrases()}


def _labels(sections: list[dict]) -> list[str]:
    return [f"{s['act']} {s['section']}" for s in sections]


def _rank(sections: list[str], acceptable: list[tuple[str, str]]) -> int | None:
    wanted = {f"{act} {section}" for act, section in acceptable}
    return next((i for i, s in enumerate(sections, 1) if s in wanted), None)


@dataclass
class Seen:
    """What one request showed the gate, recorded by wrapping what the route calls."""
    judged: list[str] = field(default_factory=list)
    lookup_error: str | None = None
    lookup_named: list[str] = field(default_factory=list)
    gate: str = "violence_bypass"  # the route skips the gate only for these
    fired: list[str] = field(default_factory=list)
    verdict: dict | None = None


class Pipeline:
    """The real route in production's configuration, without writing answers."""

    async def __aenter__(self) -> "Pipeline":
        self.seen = Seen()
        real_decide, real_lookup = legal.decide_gate, legal.lookup_sections

        async def decide(query, sections):
            self.seen.judged, self.seen.gate = _labels(sections), "not_reached"
            d = await real_decide(query, sections)
            self.seen.gate, self.seen.verdict = d.gate, d.verdict
            self.seen.fired = [s.signal for s in d.fired]
            return d

        async def lookup(*args, **kwargs):
            result = await real_lookup(*args, **kwargs)
            self.seen.lookup_error = result.error
            self.seen.lookup_named = [f"{r.act} {r.cited_as}" for r in result.named]
            return result

        async def no_answer(query, *, language, history, **_kwargs):
            return {"conversational_summary": "(answer not generated)", "structured_data": {},
                    "confidence_score": 0.0, "language": language, "redaction_map": {},
                    "is_followup": not llm_service.is_new_topic(query, history)}

        self._patches = [
            patch.object(legal, "decide_gate", decide), patch.object(legal, "lookup_sections", lookup),
            patch.object(llm_service, "process_query", no_answer), patch.object(limiter, "enabled", False),
            *(patch.object(settings, flag, True)
              for flag in ("RELEVANCE_GATE_ENABLED", "SECTION_LOOKUP_ENABLED", "DEMO_TRIM_MODE")),
        ]
        for p in self._patches:
            p.start()
        app = FastAPI()
        app.state.limiter = limiter
        app.include_router(legal.router, prefix="/api/v1")
        register_exception_handlers(app)
        self._client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False),
                                   base_url="http://eval")
        return self

    async def __aexit__(self, *_exc) -> None:
        await self._client.aclose()
        for p in self._patches:
            p.stop()

    async def ask(self, turns: list[str]) -> dict:
        """Asks every turn in one new session and describes the last."""
        session = f"eval-{uuid.uuid4()}"
        try:
            for turn in turns:
                self.seen = Seen()
                r = await self._client.post("/api/v1/legal/query",
                                            json={"query": turn, "session_id": session})
                outcome = self._outcome(r.status_code, r.json())
                if outcome == LLM_FAILURE:
                    break  # the turns after it would run without this one
            return {"outcome": outcome, "status": r.status_code,
                    "sections_carried_forward": bool(r.json().get("sections_carried_forward")),
                    **vars(self.seen), "judged": self.seen.judged or _labels(r.json().get("legal_sections", []))}
        finally:
            async with SessionLocal() as db:
                await db.execute(delete(LegalQuery).where(LegalQuery.session_id == session))
                await db.commit()

    def _outcome(self, status: int, body: dict) -> str:
        # An answer given without the lookup is not what production decides when
        # the model works, so it says nothing about the gate.
        if status == 503 or self.seen.lookup_error:
            return LLM_FAILURE
        if status == 403:
            return REFUSED
        if status != 200:
            raise RuntimeError(f"unexpected {status} from /legal/query: {body}")
        if body["safety_response"] == "crisis_support":
            return CRISIS
        return REFUSED if body["abstained"] or body["safety_response"] else ANSWERED


def _ratio(part: int, whole: int) -> dict:
    return {"count": part, "of": whole, "rate": round(part / whole, 3) if whole else None}


def summarise(rows: list[dict]) -> dict:
    """One set's figures."""
    def pick(label, **want):
        return [r for r in rows if r["label"] == label and all(r[k] == v for k, v in want.items())]

    def share(subset, outcome):
        judged = [r for r in subset if r["outcome"] in (ANSWERED, REFUSED)]
        return _ratio(sum(r["outcome"] == outcome for r in judged), len(judged))

    in_scope, out, borderline = (pick(label) for label in LABELS)
    return {
        "questions": len(rows),
        "answer_rate": share(in_scope, ANSWERED),
        "false_refusal_rate": share(in_scope, REFUSED),
        "out_of_scope_refusal_rate": share(out, REFUSED),
        "first_person_out_of_scope_refusal_rate": share(pick("out_of_scope", first_person=True), REFUSED),
        "right_section_in_top_k": _ratio(sum(r["rank_in_top_k"] is not None for r in in_scope), len(in_scope)),
        "borderline": {"questions": len(borderline), "answered": share(borderline, ANSWERED)},
        "not_in_any_rate": {o: sum(r["outcome"] == o for r in rows) for o in (LLM_FAILURE, NOT_RUN, CRISIS)},
        "wrongly_answered_out_of_scope": [r["question"] for r in out if r["outcome"] == ANSWERED],
        "wrongly_refused_in_scope": [r["question"] for r in in_scope if r["outcome"] == REFUSED],
    }


def report(results: dict) -> str:
    def show(r):
        return "n/a" if r["rate"] is None else f"{r['count']}/{r['of']} ({r['rate']:.1%})"

    k = results["run"]["retrieval"]["top_k"]
    lines = [f"Model {results['run']['model']}, section lookup and relevance gate on", ""]
    for name, s in results["summary"].items():
        lines.append(f"== {name}: {s['questions']} questions ==")
        if not s["questions"]:
            lines += ["  empty", ""]
            continue
        for label, value in (
                ("answer rate", show(s["answer_rate"])),
                ("false-refusal rate", show(s["false_refusal_rate"])),
                ("out-of-scope refusal rate", show(s["out_of_scope_refusal_rate"])),
                ("  first person only", show(s["first_person_out_of_scope_refusal_rate"])),
                (f"right section in top {k}", show(s["right_section_in_top_k"])),
                ("borderline, answered (not in the rates)", show(s["borderline"]["answered"])),
                ("LLM failures (not in the rates)", s["not_in_any_rate"][LLM_FAILURE]),
                ("not run (not in the rates)", s["not_in_any_rate"][NOT_RUN])):
            lines.append(f"  {label:42} {value}")
        if s["not_in_any_rate"][CRISIS]:
            lines.append(f"  {'crisis helpline shown (not in the rates)':42} {s['not_in_any_rate'][CRISIS]}")
        for title, key in (("OUT OF SCOPE BUT ANSWERED", "wrongly_answered_out_of_scope"),
                           ("IN SCOPE BUT REFUSED", "wrongly_refused_in_scope")):
            lines += [f"  {title}: {len(s[key])}", *(f"    - {q}" for q in s[key])]
        lines.append("")
    talks = [r for r in results["questions"] if r["set"] == "conversation"]
    if talks:
        lines.append("== conversations, last turn ==")
        for r in talks:
            lines += [f"  {r['kind']}: {' -> '.join(r['turns'])}",
                      f"    expected {'an answer' if r['label'] == 'in_scope' else 'a refusal'}; "
                      f"got {r['outcome']}; asked on its own: {r['alone']}",
                      f"    earlier sections reused: {'yes' if r.get('sections_carried_forward') else 'no'}; "
                      f"right section reached the gate: {'yes' if r['rank_judged'] else 'no'}"]
        lines.append("")
    t = results["run"]["tokens"]
    lines.append(f"Tokens: {t['this_run']} in {t['calls_this_run']} calls this run; "
                 f"{t['all_runs']} in {t['calls_all_runs']} calls for every run with this cache. "
                 f"Stopped early: {results['run']['stopped_early'] or 'no'}")
    for key in results["run"]["groq_keys"]:
        lines.append(f"{key['key']}: {key['requests']} requests, {key['tokens']} tokens this run; requests left "
                     f"today {key['left_at_first_reply']} at first reply, {key['left_at_last_reply']} at last, "
                     f"of {key['requests_a_day']}; {key['ended'] or 'not ended'}")
    lines += [f"429: {hit}" for hit in results["run"]["rate_limits_hit"]]
    return "\n".join(lines) + "\n"


async def evaluate(cases: dict[str, list[Case]], llm: PacedCache | None, llm_sets: list[str]) -> list[dict]:
    rows = []
    async with Pipeline() as pipeline, SessionLocal() as db:
        order = [c for name in [*llm_sets, *(s for s in SETS if s not in llm_sets)]
                 for c in sorted(cases[name], key=lambda c: hashlib.sha256(c.question.encode()).digest())]
        for case in order:
            top_k = _labels(await semantic_search(db, case.question))
            row = {"set": case.set, "kind": case.kind, "turns": case.turns, "question": case.question,
                   "label": case.label, "first_person": case.first_person,
                   "acceptable": [f"{a} {s}" for a, s in case.acceptable],
                   "top_k": top_k, "rank_in_top_k": _rank(top_k, case.acceptable),
                   "outcome": NOT_RUN, "rank_judged": None, "alone": NOT_RUN}

            async def ask(turns):
                result = await pipeline.ask(turns)
                # Once calls have stopped, a missing reply is our doing, not a failure.
                if result["outcome"] == LLM_FAILURE and llm.stopped:
                    return {"outcome": NOT_RUN}
                return result

            if case.set in llm_sets:
                row.update(await ask(case.turns))
                row["rank_judged"] = _rank(row.get("judged", []), case.acceptable)
                if len(case.turns) > 1:
                    row["alone"] = (await ask(case.turns[-1:]))["outcome"]
            rows.append(row)
            print(f"{len(rows):3} {case.set:12} {case.label:12} {row['outcome']:12} {case.question[:70]}",
                  flush=True)
    return rows


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True, type=Path, help="keep this outside the repository")
    ap.add_argument("--out", type=Path, default=DOCS / "answer_rate_results.json")
    ap.add_argument("--llm-sets", default="held_out,golden,conversation",
                    help="sets to run through the gate, in this order, or none; "
                         "retrieval is scored for all of them")
    ap.add_argument("--tpm", type=int, default=7500, help="most tokens to use per minute")
    ap.add_argument("--max-tokens", type=int, default=60_000,
                    help="most tokens to use in this run; 0 for no limit")
    args = ap.parse_args()

    confirm_writable_target("eval_answer_rate")
    # Stricter than the guard, which CONFIRM_PRODUCTION_WRITE=1 can satisfy.
    if urlsplit(settings.DATABASE_URL).hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit("refusing: DATABASE_URL is not local")
    llm_sets = [] if args.llm_sets == "none" else args.llm_sets.split(",")
    if unknown := set(llm_sets) - set(SETS):
        raise SystemExit(f"unknown set: {', '.join(sorted(unknown))}")
    engine.sync_engine.echo = False

    cases = load_cases()
    llm = PacedCache(args.cache, args.tpm, args.max_tokens or None) if llm_sets else None  # needs a Groq key
    with patch.object(llm_service, "_call", llm or llm_service._call):
        rows = await evaluate(cases, llm, llm_sets)
    async with SessionLocal() as db:
        header = await _run_header(db)

    used = lambda calls: sum(u["prompt"] + u["completion"] for u in calls)  # noqa: E731
    now = llm.usage if llm else []
    stopped = llm.stopped if llm else None
    ever = read_log(args.cache.with_suffix(".usage.jsonl"))
    results = {
        "run": {**header, "model": settings.GROQ_MODEL, "llm_sets": sorted(llm_sets),
                "flags": {"RELEVANCE_GATE_ENABLED": True, "SECTION_LOOKUP_ENABLED": True},
                "tokens": {"this_run": used(now), "calls_this_run": len(now),
                           "all_runs": used(ever), "calls_all_runs": len(ever)},
                "finish_reasons": dict(Counter(u["finish"] for u in ever)),
                "stopped_early": stopped,
                "connection_retries": llm.connect_retries if llm else 0,
                "groq_keys": llm.key_report() if llm else [],
                "rate_limits_hit": read_log(args.cache.with_suffix(".429.jsonl"))},
        "summary": {name: summarise([r for r in rows if r["set"] == name]) for name in SETS},
        "questions": rows,
    }
    args.out.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("\n" + report(results))
    await engine.dispose()
    if any(r["outcome"] == NOT_RUN for r in rows if r["set"] in llm_sets):
        raise SystemExit(f"INCOMPLETE ({stopped}): run the same command again later to continue.")


if __name__ == "__main__":
    asyncio.run(main())
