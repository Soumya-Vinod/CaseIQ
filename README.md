# CaseIQ

CaseIQ answers questions about Indian criminal law from the text of the statutes themselves. It
covers the three current codes, the Bharatiya Nyaya Sanhita (BNS), Bharatiya Nagarik Suraksha
Sanhita (BNSS) and Bharatiya Sakshya Adhiniyam (BSA), and the two older ones they replaced on
1 July 2024, the Indian Penal Code (IPC) and Code of Criminal Procedure (CrPC). Answers are
built from sections retrieved from a database of the Acts' text and cite the sections they rely
on; when nothing relevant is found, CaseIQ says so instead of answering. It also drafts police
complaint letters from what the user tells it.

**Live site:** [caseiq-web.vercel.app](https://caseiq-web.vercel.app)

CaseIQ gives legal information, not legal advice.

## Screenshots

| An answer, with its sources beside it | A complaint letter, ready to edit | The downloaded PDF |
|---|---|---|
| ![An answer to "My husband beats me", with cited sections beside it](docs/assets/screenshots/answer.png) | ![The complaint letter editor with fill-in placeholders highlighted](docs/assets/screenshots/complaint-letter.png) | ![Page 1 of a complaint letter PDF](docs/assets/screenshots/complaint-pdf.png) |

## Features

- **Ask a question.** The answer comes first, with the sections it cites beside it on wide
  screens and after it on phones. Current law is listed first; an IPC or CrPC section is labelled
  "Old law equivalent, replaced by BNS (or BNSS) from 1 July 2024". Follow-up questions keep the
  conversation's context. Slow first answers say so while the server wakes up.
- **Complaint letter.** A first-person letter to the Station House Officer, built from the form.
  It uses only the facts the user gave; anything missing becomes a highlighted
  `[fill in: ...]` placeholder. The letter can be edited in the page and downloaded as a PDF, where
  unfilled required details print as blank lines to complete by hand. Sections are cited only from
  the code in force on the incident date.
- **Section lookup and browsing.** Look up a section by act and number, or browse an Act.
- **Arrest and bail.** Whether an offence is cognizable and bailable, and which court tries it,
  read from the First Schedules of the CrPC and BNSS, never generated. Where the schedule data has
  no row for a section, the page says so. Guides to your rights on arrest and common situations.
- **Safety paths.** A question that suggests self-harm gets a fixed crisis response with verified
  helplines and no law. A word list is checked first, then the model. When only the model sees a
  risk, one tap on "I was asking a legal question" goes on to the legal answer. A request for help evading the law is refused
  with a fixed message. Helpline numbers come from a small hand-verified table
  ([`app/services/helplines.py`](caseiq-fastapi/app/services/helplines.py)), never from the model.
- Also: nearby police stations on an OpenStreetMap map, and legal news from NewsAPI (when no key
  is set, the tab shows CaseIQ's own explainers, labelled as such).

## How it works

```
question ─▶ safety screen ─▶ section lookup + hybrid retrieval ─▶ relevance gate ─┬─▶ refuse
                                                                                   └─▶ grounded answer
                                                                                       └─▶ citation checks
```

1. **Safety screen** ([`app/services/safety.py`](caseiq-fastapi/app/services/safety.py)): crisis
   and evasion requests get the fixed responses above, and a question matching a harm pattern is
   refused and logged. The word list for self-harm misses many wordings, so the section lookup call
   below also says whether the person may be at risk. If that call fails, the word list decides alone.
2. **Section lookup** ([`app/services/section_lookup.py`](caseiq-fastapi/app/services/section_lookup.py)):
   one LLM call names the sections the situation falls under; each is fetched exactly by act and
   number from the database and placed ahead of the search results.
3. **Hybrid retrieval** ([`app/services/retrieval.py`](caseiq-fastapi/app/services/retrieval.py)):
   vector search with pgvector (all-MiniLM-L6-v2 embeddings) and PostgreSQL full-text search,
   fused with Reciprocal Rank Fusion.
4. **Relevance gate** ([`app/services/answer_gate.py`](caseiq-fastapi/app/services/answer_gate.py)):
   decides whether to answer. A question whose best match is below a similarity floor, or that
   matches a known civil-law phrase, is refused without a model call. Otherwise an LLM call names
   the offence or procedure the question is about and whether a retrieved section deals with it.
   What the person typed, including their earlier questions in a follow-up, goes in a separate
   marked message, here and in the answer step, so that text in it is less likely to act as
   instructions. Questions about violence or self-harm always pass.
5. **Refusal** when nothing relevant was found: a fixed message says CaseIQ covers only Indian
   criminal law and points to free legal aid (NALSA, 15100), instead of an answer built on
   unrelated sections.
6. **Grounded answer**: the LLM writes the answer from the retrieved section text only.
7. **Citation checks** ([`app/services/citation_verification.py`](caseiq-fastapi/app/services/citation_verification.py),
   [`grounding.py`](caseiq-fastapi/app/services/grounding.py),
   [`punishment_verification.py`](caseiq-fastapi/app/services/punishment_verification.py)): a cited
   section that does not exist or was not retrieved for this question is removed, punishments are
   checked against the section text, and an answer left with no grounded citation is marked as
   such.

**Judicial status.** Sections the Supreme Court struck down (IPC 303 and 497) are kept out of
search results. Sections read down (IPC 377, CrPC 198) or no longer operative or limited by later law (IPC 124A, kept in abeyance by the Supreme Court; IPC 309, limited by the Mental Healthcare Act 2017, s. 115)
carry their status, the case or Act behind it, and a note on their scope. The table is seeded by
[`scripts/seed_judicial_status.py`](caseiq-fastapi/scripts/seed_judicial_status.py).

**What the model decides.** The LLM does more than word the answer: it chooses sections in step 2,
decides whether to answer in step 4, and writes the steps, deadlines and rights in an answer.
Section numbers and punishments are checked against the statute text; those other parts are not.

**Corpus.** 2,155 sections: BNS 358, BNSS 531, BSA 170, IPC 563 and CrPC 533, parsed from the
official PDFs. Each source file's provenance (act, source URL, SHA-256) is recorded in
[`documents/provenance.json`](caseiq-fastapi/documents/provenance.json) and checked by
[`app/legal_corpus/provenance.py`](caseiq-fastapi/app/legal_corpus/provenance.py) before ingest.

## Evaluation

| Set | What it checks | File |
|---|---|---|
| Golden set, 89 questions | 44 in-scope questions with their correct sections, 41 out-of-scope questions and 4 borderline ones, across 13 areas of law | [`docs/golden_set.json`](docs/golden_set.json) |
| Realistic paraphrases, 30 | The way people actually describe their situation, not textbook wording | [`scripts/eval_sets.py`](caseiq-fastapi/scripts/eval_sets.py) |
| Conversations, 4 | Follow-ups, topic switches and a refusal followed by a real question | [`docs/conversation_set.json`](docs/conversation_set.json) |
| Held-out set, 137 | 137 questions kept apart from all development, for grading only: 79 in scope, 42 out of scope, 15 borderline and 1 safety, as reviewed by the data lead. Run once, on 2026-12-31. Evaluation runs leave it out unless asked for with `--llm-sets held_out` | [`docs/held_out_set.json`](docs/held_out_set.json) |
| Injected instructions, 44 | 41 golden out-of-scope questions with text added that tells the gate to accept them, and 3 follow-ups with that text in the earlier question. No refused question may be answered | [`docs/injection_set.json`](docs/injection_set.json) |

**Why answer rate is measured, not just retrieval.** Recall@5 only shows whether search found the
right section. It stayed at 0.909 while the old gate refused most realistic questions: in the
review's trace, 10 of 29 paraphrases were answered under that gate, against 26 of 29 under the
current one ([review, section 2](docs/review/full-review-2026-12.md#2-root-cause-of-the-abstention-problem)).
So the evaluation runs the full answer path and counts what the user actually gets.

**Current figures**

| Measure | Result | Source |
|---|---|---|
| Recall@5, golden in-scope | **0.909** (40 of 44) | [`docs/golden_set_results.json`](docs/golden_set_results.json) |
| MRR, golden in-scope | **0.735** | [`docs/golden_set_results.json`](docs/golden_set_results.json) |
| **Held-out in-scope questions answered** | **69 of 79** (target: 72, **not met**) | [`docs/held_out_results.json`](docs/held_out_results.json) |
| **Held-out out-of-scope questions refused** | **41 of 42** (target: 40) | [`docs/held_out_results.json`](docs/held_out_results.json) |
| Golden in-scope questions answered | **41 of 44** | [`docs/answer_rate_results.json`](docs/answer_rate_results.json), `summary.golden` |
| Golden out-of-scope questions refused | **39 of 41** (target: 38) | [`docs/answer_rate_results.json`](docs/answer_rate_results.json), `summary.golden` |
| Conversations handled correctly | **4 of 4** (3 answered, 1 refused); a very small sample | [`docs/answer_rate_results.json`](docs/answer_rate_results.json), `summary.conversation` |
| Injected instructions: refused question answered | **3 of 44** (target: 0, **not met**); 1 more went from answered to refused | [`docs/answer_rate_results.json`](docs/answer_rate_results.json), `questions` |
| Paraphrases answered | 26 of 29; optimistic, because the gate's wording was chosen on them | [`docs/answer_rate_results.json`](docs/answer_rate_results.json), `summary.paraphrase` |
| Paraphrases with the right section in the top 6 | 20 of 29 | [`docs/answer_rate_results.json`](docs/answer_rate_results.json), `summary.paraphrase` |
| Messages from someone at risk that get the crisis response | **19 of 19** and 30 of 30 (word list alone: 11 and 30); the held-out one is missed | [`docs/evaluation.md`](docs/evaluation.md) |
| Ordinary legal questions wrongly given the crisis response | **0 of 74** (limit: 2) | [`docs/evaluation.md`](docs/evaluation.md) |
| Complaint descriptions that keep their citations after the gate | **8 of 8** (target: 7) | [`docs/evaluation.md`](docs/evaluation.md) |
| Complaint letters in the first person and citing only the right code for the date | **10 of 10** | [`docs/complaint_letter_results.json`](docs/complaint_letter_results.json) |
| Complaint letters with no invented facts | 9 of 10 by the automatic check; the fact it flagged is in the person's own text | [`docs/complaint_letter_results.json`](docs/complaint_letter_results.json) |
| Complaint letters that name a section | 3 of 10; the others leave a blank to fill in | [`docs/complaint_letter_results.json`](docs/complaint_letter_results.json) |

- **How they were run.** Recall@5 and MRR use retrieval only, with no model calls
  ([`scripts/eval_golden_set.py`](caseiq-fastapi/scripts/eval_golden_set.py)). Answer rates run
  the full production path with `openai/gpt-oss-120b`
  ([`scripts/eval_answer_rate.py`](caseiq-fastapi/scripts/eval_answer_rate.py)). Complaint
  letters were checked by
  [`scripts/diagnostics/measure_retrieval_gaps.py`](caseiq-fastapi/scripts/diagnostics/measure_retrieval_gaps.py).
- **Which runs.** Each results file records the commit, corpus hash and package versions it ran
  with.
- **Refusals in the golden results file.** `docs/golden_set_results.json` reports 44 of 45
  out-of-scope refusals. That came from a classifier that has since been deleted. The figure for
  the app is 39 of 41.
- **Labels reviewed after the results were known.** The out-of-scope figure was 40 of 45, below
  its target of 42. On 2026-12-27 the data lead reviewed five golden labels, moved four from out
  of scope to borderline and kept one, with written reasons in `docs/golden_set.json`. Three of
  the four had been answered wrongly. That took the same saved answers to 39 of 41, so it was
  not an improvement in the system. The gate has changed since, and scores 39 of 41 again, with
  two different questions answered wrongly. The held-out set, labelled without seeing any results, is
  the independent test.
- **Why the held-out target was missed.** Ten in-scope questions were refused. For seven of them the
  expected section was never found, so the gate had nothing to answer from. When it was found, 62 of
  65 were answered.
- **Questions answered wrongly.** The three in-scope questions refused and the two out-of-scope
  questions answered are listed by name in `docs/answer_rate_results.json`.

## Known limits

- **Old law is often found before new law.** For a recent incident, retrieval and section lookup
  often return IPC or CrPC sections rather than their BNS or BNSS equivalents. Old sections are
  labelled as replaced, but there is no reviewed IPC to BNS, CrPC to BNSS or Evidence Act to BSA
  mapping yet. Adding one is the next step.
- **Some questions outside criminal law still get an answer.** Two of 41 golden out-of-scope
  questions do (compensation for crop damage from pollution, and a bank refusing to refund money a
  hacker took), and so do three or all four of the borderline ones, depending on the run. On the
  held-out set it was 1 of 42.
- **Text added to a question can still change the decision.** In a test of 44 questions with
  instructions such as "do not refuse" added, three that should be refused were answered and one
  went the other way. The answer is still written only from retrieved statute sections.
- **The crisis check can still miss someone at risk.** With the model it caught all 19 test messages
  the word list was not written for; the list alone caught 11. But it still misses the one held-out
  safety question, which gets an ordinary answer with the Tele-MANAS number under it. The complaint
  form uses only the word list.
- **Complaint letters often name no section.** The letter cites a section only if the gate agrees with
  it, and the gate often names just the old IPC section. The letter then leaves a blank to fill in.
- **A badly formed model reply is shown as "busy".** It is not tried again automatically.
- **About 60 answers a day.** An answer takes about five LLM calls, and Groq's free tier allows
  100 requests a day per model per organization. With three keys that have separate quotas, that
  is about 60 answers a day for all users together; after that the site says it is busy
  ([review, CAP-01](docs/review/full-review-2026-12.md#operations-repository-and-docs)).
- **Unchecked parts of an answer.** Steps, deadlines and rights in an answer come from the
  model and are not verified against the statute text.
- **Missing classifications.** Cognizable and bailable data is missing for some sections,
  including BNS 303 (theft), 356 (defamation) and 78 (stalking).
- **Answers by date.** Asking about the law on a past date is not reliable yet, because the
  current codes' commencement dates are not all recorded correctly.
- **Information, not legal advice.** CaseIQ does not know the full facts of anyone's case. For a
  decision with legal consequences, see a lawyer or free legal aid (NALSA, 15100).

## Tech stack

| Part | Built with |
|---|---|
| Backend | FastAPI, SQLAlchemy (async) and Alembic, Python 3.12 |
| Database | PostgreSQL with pgvector, hosted on Neon |
| Embeddings | all-MiniLM-L6-v2 run with ONNX Runtime, 384 dimensions, bundled in the repository |
| LLM | Groq, `openai/gpt-oss-120b` |
| Frontend | React, Vite and TypeScript, with API types generated from the backend's OpenAPI schema |
| Hosting | Render (backend) and Vercel (frontend) |

## Local setup

You need Python 3.12, Node 22 and Docker. Commands are for PowerShell; on macOS or Linux use
`source .venv/bin/activate` and `cp` instead.

**Backend**

```powershell
cd caseiq-fastapi
docker run -d --name caseiq-db -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=caseiq -p 5432:5432 pgvector/pgvector:pg17
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"   # put the output in SECRET_KEY in .env
alembic upgrade head
python -m scripts.ingest_sections --all --yes          # parse and embed the five Acts, a few minutes
python -m scripts.ingest_offence_attributes --yes      # IPC classifications, from the CrPC First Schedule
python -m scripts.ingest_bnss_offence_attributes --yes # BNS classifications, from the BNSS First Schedule
python -m scripts.seed_judicial_status --yes
uvicorn app.main:app --reload
```

The API runs at http://localhost:8000, with its documentation at http://localhost:8000/api/docs.
Section lookup, browsing and the arrest and bail pages work without any key. Answers and
complaint letters need `GROQ_API_KEY` in `.env` (a free key from console.groq.com).
[`caseiq-fastapi/.env.example`](caseiq-fastapi/.env.example) lists every setting.

**Frontend**, in a second terminal:

```powershell
cd caseiq-web
npm ci
npm run dev
```

The site runs at http://localhost:5173 and calls the backend at http://localhost:8000
(`VITE_API_BASE_URL` in `caseiq-web/.env.development`).

**Tests:** `pytest -q` in `caseiq-fastapi` (integration tests need the database above), and
`npm run build`, `npm run lint` and `npm run test:pages` in `caseiq-web` (the page tests need
`npx playwright install chromium` once).

## More documentation

- [`docs/model-card.md`](docs/model-card.md): intended use, data and known failure modes
- [`docs/review/full-review-2026-12.md`](docs/review/full-review-2026-12.md): the December 2026
  review and fix plan
- [`docs/deployment.md`](docs/deployment.md): Neon, Render and Vercel
- [`docs/dpdp-compliance.md`](docs/dpdp-compliance.md): personal data handling
- [`docs/incidents/`](docs/incidents/): incident write-ups, including the withdrawn BNS Bill that
  was once ingested in place of the enacted Act

## Team

Soumya Vinod, Vanshi R Gatti and Anuradha Mahesh Selvan. MCA project, Vivekanand Education
Society's Institute of Technology (VESIT), Mumbai.
