"""Three measurements behind docs/review/full-review-2026-12.md:

  1. RET-03: how much of each Act's text fits inside the embedding model's
     token window, and so can be found by semantic search at all.
  2. COMP-01: whether ordinary complaint narratives keep their citations under
     the route's own code (app/api/v1/complaints.py find_citations). At most two
     Groq calls per narrative; throttled and cached, see scripts/groq_budget.py.
     Skipped without --cache.
  3. COMP-06 to COMP-08: the complaint letter each narrative gets, plus two
     purse thefts from the live site, built as the route builds it. Checked
     for the letter format, the law for the incident date, and third-person
     wording; a second call lists every factual claim in the letter that is
     not in the user's input and says whether each cited section matches the
     offence. Four Groq calls per case at most (lookup, gate, letter parts,
     fact check), cached; --max-requests caps a run (default 40). Skipped
     without --cache. --out saves the letters and verdicts as JSON.

Read-only: opens a READ ONLY transaction and refuses a non-local database.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.measure_retrieval_gaps [--cache <file outside the repository>]
      [--max-requests 40] [--out <file outside the repository>] [--citations-only]
      [--repeat-lookup NARRATIVE]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from sqlalchemy import select, text

from app.api.v1.complaints import find_citations
from app.core.config import settings
from app.db.base import SessionLocal, engine
from app.models.corpus import Act, SectionVersion
from app.services import complaint_letter as letters
from app.services.embeddings import embedder
from app.services.llm import llm_service
from scripts.groq_budget import PacedCache, Stopped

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


# Two purse thefts reported from the live site. The first is the user's own
# text; the live drafts added a phone, cash, documents, a bus stop and times.
PURSE_CASES = [
    ("purse, medical", "My purse was stolen while I was going to the medical"),
    ("purse, travelling", "Someone stole my purse while I was travelling."),
]
# Two incidents before 1 July 2024, so the old-law path is checked too.
OLD_LAW = {"cruelty", "breach of trust"}
PROPERTY = {"theft", "breach of trust", "trespass", "purse, medical", "purse, travelling"}
LETTER_CASES = [
    (label, {"complaint_type": "written_complaint", "complainant_name": "Test Person",
             "complainant_address": "12 Test Street, Pune", "complainant_phone": "",
             "police_station_name": "" if i % 2 else "Shivajinagar Police Station",
             "police_station_address": "", "incident_location": "Pune",
             "incident_date": date(2023, 5, 10) if label in OLD_LAW else date(2026, 12, 10),
             "incident_description": text, "accused_details": "", "witnesses": "",
             "evidence_description": "",
             "relief_sought": "Recover my property" if label in PROPERTY and i % 2 else ""})
    for i, (label, text) in enumerate(NARRATIVES + PURSE_CASES)
]

FORMAT = [r"^To,$", r"^The Station House Officer,$", r"^Date: \d{1,2} \w+ \d{4}$",
          r"^Subject: Complaint regarding .+ on \d{1,2} \w+ \d{4} at .+$",
          r"^Respected Sir/Madam,$", r"^I, .+, residing at .+, wish to report the following\.$",
          r"^This may amount to .+\.$", r"^Thanking you,$", r"^Yours faithfully,$",
          r"^\[Signature\]$", r"^Address: .+$", r"^Enclosures: .+$"]

FACT_CHECK = """Compare a complaint letter with what the person entered on the form.

1. List every factual claim in the letter that the person did not state: any time, date, \
place, object, amount, person, document, action or circumstance not in their input. \
Rewording of what they said is not a new claim. Ignore placeholders in square brackets \
([fill in: ...]), the fixed parts of a letter (addressee, date line, salutation, signature, \
address, enclosures), and requests to the police.
2. For each section the letter cites, say whether its offence matches what the person describes.

Reply with a JSON object only: {"invented": ["<claim>", ...], "citations": [{"section": "<Act> \
<number>", "matches": true or false, "why": "<a few words>"}]}

The person's input:
%s

The letter's subject, account of what happened, and request:
%s"""


def judged_label(citation: dict) -> str | None:
    """ "Section 303 of the Bharatiya Nyaya Sanhita, 2023" or "BNS 303" -> "BNS 303"."""
    text = str(citation.get("section", ""))
    act = ("BNS" if re.search(r"Nyaya|\bBNS\b", text)
           else "IPC" if re.search(r"Penal|\bIPC\b", text) else None)
    number = re.search(r"\b(\d+[A-Z]*)\b", text)
    return f"{act} {number[1]}" if act and number else None


def told(letter: letters.Letter) -> str:
    """The parts of a letter that can state facts: the subject, the account of
    what happened, the request and the sections cited. Its fixed parts come
    from the form, so the fact check does not judge them."""
    lines = letter.text.splitlines()
    start = next(i for i, x in enumerate(lines) if x.endswith("wish to report the following."))
    law = next(i for i, x in enumerate(lines) if x.startswith("This may amount to"))
    end = lines.index("Thanking you,")
    subject = next(x for x in lines if x.startswith("Subject: "))
    return "\n".join([subject, *lines[start + 1:law], *lines[law + 1:end],
                      f"(The sections cited, not a factual claim: {lines[law]})"]).strip()


def check_letter(form: dict, letter: letters.Letter) -> dict:
    """The checks that need no model."""
    lines = letter.text.splitlines()
    missing = [p for p in FORMAT if not any(re.match(p, line) for line in lines)]
    code = letters.offence_code(form["incident_date"])
    other = "Indian Penal Code" if code == "BNS" else "Bharatiya Nyaya Sanhita"
    law_ok = (all(letters.act_code(s["act"]) == code for s in letter.cited)
              and other not in letter.text)
    return {"format_missing": missing, "law_for_date": law_ok,
            "third_person": "complainant" in letter.text.lower()}


async def measure_letters(db, out: Path | None) -> None:
    print("\nCOMPLAINT LETTERS")
    results = []
    for label, form in LETTER_CASES:
        narrative = form["incident_description"]
        sections, gate = await find_citations(db, narrative)
        allowed = letters.citable(sections, form["incident_date"])
        parts = await llm_service.complaint_letter_parts(
            form, [{**s, "title_plain": letters.plain_title(s)} for s in allowed])
        letter = letters.build(form, parts, allowed, date(2026, 12, 18),
                               letters.confirmed_by(gate.verdict, sections))
        given = {k: str(v) for k, v in form.items() if v and k != "complaint_type"}
        verdict = await llm_service._call_json([{"role": "user", "content": FACT_CHECK % (
            json.dumps(given, indent=1), told(letter))}], temperature=0.0, max_tokens=800)
        checks = check_letter(form, letter)
        # Only the sections the letter cites: the check also comments on placeholders.
        cited = {letters.label(s) for s in letter.cited}
        judged = [c for c in verdict.get("citations", []) if judged_label(c) in cited]
        irrelevant = [c for c in judged if not c.get("matches")]
        results.append({"case": label, "incident_date": form["incident_date"].isoformat(),
                        "retrieved": [letters.label(s) for s in sections],
                        "offered": [letters.label(s) for s in allowed],
                        "cited": [letters.label(s) for s in letter.cited],
                        "parts_replaced": letter.replaced, **checks,
                        "invented": verdict.get("invented", []),
                        "citations": judged, "letter": letter.text})
        r = results[-1]
        layout = "ok" if not r["format_missing"] else r["format_missing"]
        replaced = f"  replaced {sorted(letter.replaced)}" if letter.replaced else ""
        print(f"  {label:18} {r['incident_date']}  cited {', '.join(r['cited']) or 'none':18} "
              f"invented {len(r['invented'])}  format {layout}  "
              f"law {'ok' if r['law_for_date'] else 'WRONG'}  "
              f"irrelevant {len(irrelevant)}{replaced}",
              flush=True)
        for claim in r["invented"]:
            print(f"      invented: {claim}")
        for c in irrelevant:
            print(f"      irrelevant: {c.get('section')} ({c.get('why')})")
    n = len(results)
    print(f"  no invented facts {sum(not r['invented'] for r in results)}/{n}; "
          f"letter format {sum(not r['format_missing'] for r in results)}/{n}; "
          f"law for the date {sum(r['law_for_date'] for r in results)}/{n}; "
          f"no third person {sum(not r['third_person'] for r in results)}/{n}; "
          f"no irrelevant citation "
          f"{sum(all(c.get('matches') for c in r['citations']) for r in results)}/{n}")
    if out:
        text = json.dumps(results, indent=1, ensure_ascii=False)
        await asyncio.to_thread(out.write_text, text, encoding="utf-8")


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
        print(f"  {'':8} the judge would use: {', '.join((gate.verdict or {}).get('sections', [])) or '-'}")
    print(f"  {kept}/{len(NARRATIVES)} narratives keep their citations")


async def repeat_lookup(label: str, paced: PacedCache) -> None:
    """Asks the section lookup about one narrative twice, without the question about
    self-harm (as for a complaint) and with it (as on the Ask page), to tell its
    effect from ordinary variation."""
    narrative = dict(NARRATIVES)[label]
    for ask_risk in (False, True):
        for attempt in (1, 2):
            async def call(messages, *, max_tokens, **options):
                # Another token limit is another cache entry for the same question.
                return await paced(messages, max_tokens=max_tokens + attempt, **options)

            with patch.object(llm_service, "_call", call):
                reply = await llm_service.identify_sections(narrative, ask_risk=ask_risk)
            print(f"  {'with' if ask_risk else 'without'} the at-risk question, {attempt}: " + ", ".join(f"{s['act']} {s['section']}" for s in reply["sections"]))


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--max-requests", type=int, default=40)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--citations-only", action="store_true", help="only part 2, at most 16 Groq calls")
    ap.add_argument("--repeat-lookup", metavar="NARRATIVE",
                    help="only ask the lookup about this narrative again, 4 Groq calls")
    args = ap.parse_args()
    if args.repeat_lookup:
        await repeat_lookup(args.repeat_lookup, PacedCache(args.cache, 7500, max_requests=args.max_requests))
        return
    cache = args.cache
    if urlsplit(settings.DATABASE_URL).hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit("refusing: DATABASE_URL is not local")
    async with SessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        if not args.citations_only:
            await measure_window(db)
        if cache:
            paced = PacedCache(cache, tokens_per_minute=7500, max_requests=args.max_requests)
            with patch.object(llm_service, "_call", paced):
                try:
                    await measure_complaints(db)
                    if not args.citations_only:
                        await measure_letters(db, args.out)
                except Stopped as exc:
                    print(f"stopped: {exc}")
            print(f"Groq: {paced.calls} requests sent, {paced.tokens_used} tokens; "
                  f"keys {[(k['key'], k['requests']) for k in paced.key_report()]}")
        await db.rollback()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
