# CaseIQ full system review, December 2026

Phase 1: review only. Reviewed commit `275f553b` on 2026-12-17. No existing tracked file was changed.

Numbers marked **measured** come from a command run during this review. Anything inferred from code alone says so.

How the checks were run:

- **Local database:** a throwaway Postgres 17 container with a fresh ingest. Its corpus hash, `5745346906fa…`, is identical to the hash in the published evaluation that ran against production.
- **Production:** 10 of the 15 allowed queries were used.
- **Groq:** 61 calls, stopped at the first 429.

---

## 1. Verdict

1. CaseIQ has good parts: exact retrieval on textbook questions, real corpus provenance, 430 passing unit tests. It is not yet reliable for the way real people ask questions.
2. The mass refusals came from a topic classifier that learned **phrasing, not subject**. It accepts "What is the punishment for theft?" and refuses "My phone got stolen on the bus".
3. The golden set could not catch this. Its in-scope questions are all textbook phrasing, and the classifier was trained on the same questions it is scored on.
4. Production no longer uses that classifier for questions. It runs an LLM gate, switched on only in the Render settings. The repo, CI, nightly evaluation and `/health` still describe or test the old one.
5. The LLM gate is far better (26 of 29 realistic questions answered, against 10 of 29). But any Groq failure is shown to the user as "Not confident enough to answer", so it can still refuse in bulk under load.
6. The complaint drafter **still uses the broken classifier** in production. In a local test it dropped the citations from 5 of 8 ordinary complaints.
7. Present-day questions often get answers that cite only **repealed** law (IPC/CrPC), because the new section lookup never names BNS or BNSS.
8. Any logged-out person with a complaint's ID can download it, and re-downloading a complaint after a server restart returns a 500.

---

## 2. Root cause of the abstention problem

### 2.1 What was measured

`scripts/diagnostics/trace_pipeline.py` ran 139 queries through the real functions. Per-query data is in `trace-results.csv`, and the distributions are in `trace-summary.txt`.

| Set | Default config: classifier gate (code, CI, nightly) | Production config: lookup + LLM gate |
|---|---|---|
| Golden in-scope (44) | 43 answered (98%) | not run, see 2.6 |
| Realistic paraphrases (29) | **10 answered (34%)**, 12 if the date prompt is skipped | **26 answered (90%)** |
| Short queries (10) | 8 answered | 4 of 4 run |
| Golden out-of-scope (45) | 44 refused | not run |
| New out-of-scope (10) | 10 refused | 3 of 3 run, all by the similarity floor |

- A 30th paraphrase, about a landlord keeping a deposit, is excluded. The golden set labels a near-identical question out of scope. Both configurations fail to answer it.
- The measured refusal rate on realistic questions is **59–66%**, not the ~90% remembered from the presentation. That gap is not explained. A different question mix or Groq exhaustion could account for it.

### 2.2 The stage that killed each wrong refusal

Default config, date prompt skipped, 20 wrong refusals:

| Signals that fired | Count |
|---|---|
| Classifier only | 8 |
| Classifier + top-hit margin | 4 |
| Top-hit margin only ("What is anticipatory bail?", "bail", "arrest") | 3 |
| Classifier + margin + low similarity | 3 |
| Classifier + low similarity | 2 |

- The classifier fired on all 17 wrongly refused paraphrases.
- In **14 of the 20**, the right section was already in the top 6. Retrieval had worked and the gate threw the result away.

### 2.3 Proof that the classifier reads phrasing

The same subject was asked two ways. The threshold is 0.50.

| Subject | Impersonal | First person |
|---|---|---|
| Theft (in scope) | 0.870 | **0.414** |
| Defamation (in scope) | 0.813 | **0.335** |
| Stalking (in scope) | 0.842 | **0.347** |
| Tax evasion (out of scope) | **0.793** | 0.186 |
| Breach of contract (out of scope) | **0.749** | 0.151 |

- In scope, 7 of 8 first-person versions were refused.
- Out of scope, 7 of 8 impersonal versions would have been accepted.

The cause is the training data. `scripts/train_domain_classifier.py` fits on golden questions where in-scope means "What is…" and out-of-scope mostly means "My landlord…".

### 2.4 Why Recall@5 = 0.909 did not catch it

- Recall@5 measures whether retrieval finds the section. It does not measure whether the user gets an answer.
- The golden set has almost no first-person in-scope questions.
- The classifier's false-positive figure is a check on its own training questions.
- The nightly workflow never sets the two flags, so it tests a pipeline production does not run.

### 2.5 What happened in the presentation

This is the most likely explanation, not a proven one.

- Before commit `5328afa8` (2026-10-12), the refusal card said "below the threshold CaseIQ requires" for **every** refusal, whichever signal fired. That matches the reported wording, so the demo probably ran the classifier pipeline.
- The symptom did **not** reproduce on production today: none of the in-scope questions sent was refused.

**A second route to mass refusal is still live.** This is read from code and the Groq SDK source, not load-tested.

1. Each answered question costs about five Groq calls.
2. `llm.py:310` builds the client without `max_retries=0`. The SDK then sleeps and retries a 429 twice on the same key before CaseIQ's key rotation sees it.
3. When the gate call finally fails, `answer_gate.py:137-175` returns a **refusal**.

A room of people asking questions at once can therefore exhaust the quota and see refusals again.

### 2.6 Hypotheses checked

| # | Hypothesis | Result |
|---|---|---|
| 1 | Threshold calibrated for wrong embeddings | **Partly.** 0.35 was re-derived for MiniLM, but only on golden questions. 5 of 30 paraphrases fall below it. |
| 2 | Thresholding on RRF scores | Ruled out |
| 3 | Distance/similarity mix-up | Ruled out; `1 - distance` is correct |
| 4 | Embedding mismatch | No mismatch (384-dim, norm 1.0, none null). But the 128-token limit means **only 48% of corpus text is embedded**. |
| 5 | Vector index recall | Ruled out; there is no vector index, so search is exact |
| 6 | Full-text search too strict | **Confirmed.** 20 of 30 paraphrases had zero lexical hits, because queries of 10 words or fewer are ANDed. |
| 7 | gpt-oss output handling | No parse failure in 61 calls, all finished `stop`. `detect_language` was not exercised (LLM-03). |
| 8 | Swallowed errors becoming refusals | **Confirmed in code** (`relevance_unavailable`) |
| 9 | Title match too strict | Real but not the cause. 12 of 46 named sections were dropped, at least 5 of them relevant (CrPC 438 twice, 437, 439, IPC 468). No answer was lost because of it. |
| 10 | Bitemporal filtering | Ruled out for today's date; 2,153 of 2,155 visible. Past dates are wrong (CORP-03). |
| 11 | Judicial-status filter | Ruled out; 2 rows removed (IPC 303, 497) |
| 12 | Safety detectors over-firing | Ruled out for self-harm and evasion. The **incident-date prompt** does interrupt 6 of 30 paraphrases. |
| 13 | Frontend shows errors as refusals | Ruled out for HTTP errors. A Groq failure does arrive as a 200 refusal. |
| 14 | Local/production drift | **Confirmed.** The gate flags differ. |

**Limit of this trace.** Groq returned a 429 with an 864-second retry-after, after about 67,000 tokens on key 1. The run stopped there as instructed. The 89 golden questions, 6 short and 7 out-of-scope queries were not run through the LLM gate. **Its refusal rate on hard out-of-scope questions is therefore unknown**, and that has to be measured before trusting it.

The three remaining refusals of answerable questions on the production config are:

- "Someone posted my photos online"
- "A man is sending me obscene messages on WhatsApp" (the right section was ranked 2, so this is a wrong verdict)
- "How do I take back a case I filed"

---

## 3. Findings

Severity: **P0** breaks core function, **P1** serious, **P2** should fix, **P3** minor. Effort: S under half a day, M one to two days, L longer. Backend paths are relative to `caseiq-fastapi/`.

### Gate, retrieval and LLM

| ID | Sev | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|
| GATE-01 | P0 | `app/core/config.py:413,424`; `app/assets/classifiers/domain_gate_v1.json` | The code default is still the phrasing classifier. Production is only correct because of two undocumented Render settings. | 34% vs 90% answered; `grep` finds neither flag in `.github`, `.env.example` or deployment docs | One lost env var brings the outage back | Make the LLM gate the only path, delete the classifier, margin gate and flags | M | **Rebuild** (delete the classifier) |
| GATE-02 | P0 | `app/services/answer_gate.py:137-175`; `app/services/llm.py:310` | A Groq failure is returned as a refusal, and the SDK silently retries 429s on the same key | `_unavailable()` returns `GateDecision(True, …)`; groq 0.13.1 `DEFAULT_MAX_RETRIES=2` | Load looks like "not confident" | `max_retries=0`; return 503 with "busy, try again"; show matched sections without an LLM answer | S | Fix |
| GATE-03 | P1 | `app/services/retrieval.py:206`; `app/api/v1/legal.py:429` | The date prompt blocks urgent questions and uses substring matching | Fires on "My husband beats me…" and "Someone broke into my house" | A person in danger is asked for a date before help | Answer under current law first, offer the date as a refinement | S | Fix |
| GATE-04 | P2 | `app/services/retrieval.py:548` | The top-hit margin refuses correct matches | "bail", "arrest", "What is anticipatory bail?" refused by it alone | Adjacent relevant sections look "ambiguous" | Remove with GATE-01 | S | Rebuild |
| GATE-05 | P2 | `app/services/llm.py:841-869` | User text goes straight into the judge and lookup prompts | Code read; no attack was attempted | A prompt injection could steer the verdict | Put the question in a separate, delimited user message; add injection tests | S | Fix |
| RET-01 | P0 | `app/services/section_lookup.py`; `app/services/llm.py:859` | Section lookup names only repealed codes, and its results rank first | 32 lookups named 46 sections: IPC 26, CrPC 18, BSA 2, **BNS 0, BNSS 0** | Production answers on maintenance, bail and FIRs cited only CrPC | Choose by date: current law first, map old numbers to new, show old law as a labelled equivalent | M | Fix |
| RET-02 | P1 | missing | There is no IPC→BNS, CrPC→BNSS or Evidence Act→BSA mapping anywhere | `grep` for mapping terms finds no such table | Needed for RET-01; a core promise of the product | Add a reviewed mapping table with provenance | M | Build new |
| RET-03 | P1 | `app/legal_corpus/ingest.py`; `app/services/embeddings.py` | Long sections are cut at 128 tokens when embedded | 1,241 of 2,155 sections exceed the limit; 48% of tokens embedded (BNSS 39%) | Later sub-sections are invisible to semantic search | Embed overlapping chunks and score a section by its best chunk | M | **Rebuild** the embedding step |
| RET-04 | P1 | `app/services/retrieval.py:442` | Short queries are ANDed and long ones ORed | 20 of 30 paraphrases got 0 hits; "Police won't file my FIR" got 915 | Hybrid search is mostly vector-only for real questions | Always OR with `ts_rank_cd`, drop filler words | S | Fix |
| RET-05 | P2 | `app/services/retrieval.py:831` | Any lexical hit switches the similarity floor off | Switched off for 41 of 45 golden out-of-scope questions | The floor rarely protects anything | Remove with GATE-01, keep the 0.20 floor | S | Fix |
| RET-06 | P2 | `app/services/section_lookup.py` | Title match rejects correct sections | CrPC 438 "Anticipatory bail" scores 0.50 and is dropped | Wasted lookups | Accept common-name aliases, or drop the check when retrieval agrees | S | Fix |
| RET-07 | P2 | `app/services/retrieval.py` synonym map | Nine hand-written entries cover the terminology gap | 9 of 29 paraphrases miss the top 6 without the LLM lookup | Does not scale | Retire once RET-01 and RET-03 land | S | Rebuild |
| LLM-01 | P1 | `app/services/citation_verification.py` | Citations are stripped only from `laws_applicable`; prose is scanned but never corrected | `scan_free_text_for_citations` docstring: "Detection only, not stripping" | The summary can still name a section that was not retrieved | Regenerate once, or drop the sentence | M | Fix |
| LLM-02 | P1 | `app/services/llm.py:40` (schema in the prompt) | The prompt demands "5-7 steps", deadlines and rights that nothing checks | Prompt text; no verifier reads those fields | Invented deadlines are the riskiest legal error | Require a cited section per item and drop those without one | M | Fix |
| LLM-03 | P2 | `app/services/llm.py:678-693` | Language detection gives a reasoning model 5 tokens and returns "en" on any error | Code read, not run | Probably always "en", so Hindi queries may get English answers | Detect by Unicode script locally, saving a call | S | Rebuild |
| LLM-04 | P2 | `app/services/llm.py:611` | Telugu is detectable but has no reply instruction | `lang_note` has hi, mr, ta only | Telugu users get English | Add `te`, or stop offering it | S | Fix |
| LLM-05 | P2 | `app/services/llm.py:627` | A bad JSON reply is shown to the user raw | `summary, structured = raw[:800], {}` | Users may see broken JSON | Use Groq JSON mode, else return 503 | S | Fix |
| LLM-06 | P2 | `app/services/punishment_verification.py:60-145` | Punishments that cannot be checked are kept without a label | `unverifiable` branches append the entry | Looks as trustworthy as a verified one | Label it or drop it | S | Fix |
| LLM-07 | P2 | `app/api/v1/legal.py` `process_query` | About five sequential Groq calls per answer | Production answers took 15–48 s | Slow, and burns the free quota | Remove language detection; merge lookup and judge; load related questions later | M | Fix |

### Complaints

| ID | Sev | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|
| COMP-01 | P0 | `app/api/v1/complaints.py` `create_complaint` | Still uses the classifier gate, whatever the flags say | 5 of 8 ordinary narratives lost all citations, including theft, dowry cruelty and stalking | The drafter's legal basis silently disappears | Call `answer_gate.decide` | S | Fix |
| COMP-02 | P0 | `app/services/pdf.py:152` | Re-creating a PDF crashes: `'str' object has no attribute 'value'` | Reproduced: 500 from the download route | Render's disk is wiped on restart, so older complaints cannot be downloaded | Convert with `ComplaintType(...)`; add a reload test | S | Fix |
| COMP-03 | P1 | `app/api/v1/complaints.py` `download` | Ownership is checked only when the caller is logged in | Reproduced: anonymous request for an owned complaint returned 200 and the PDF | Exposes name, address and phone to anyone with the ID | 404 unless owner; signed link for anonymous complaints | S | Fix |
| COMP-04 | P2 | `app/schemas/complaint.py` | Most free-text fields have no length limit | Schema read | Oversized prompts and database errors | Add `max_length` to every field | S | Fix |
| COMP-05 | P2 | `app/api/v1/complaints.py` | Retrieval for long narratives is poor | Of the 3 that kept citations, the assault one listed BNSS 150 and CrPC 144A | Irrelevant law in a formal complaint | Extract the offence first, then retrieve | M | Fix |

### Corpus

| ID | Sev | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|
| CORP-01 | P1 | `app/legal_corpus/parsing/gazette_parser.py` | BNSS side headings are mixed into the sentences | BNSS 35: "without a When police warrant, arrest any person— may arrest without"; 307 of 531 rows have text before the section number | Users are shown garbled law as official text | Re-source BNSS/BSA from India Code, or split columns by page position | L | **Rebuild** |
| CORP-02 | P1 | same | Page headers are left in section text | "THE GAZETTE OF INDIA EXTRAORDINARY" in 105 BNSS rows; a similar pattern matches 32 BSA rows | Visible junk, polluted search | Strip by page position; fail ingest if found | S | Fix |
| CORP-03 | P1 | `app/legal_corpus/versioning.py`; `documents/provenance.json` | Validity dates use document dates, not commencement | BNS starts 2025-10-06 and BNSS/BSA 2023-12-25; all three commenced 2024-07-01. `as_of=2024-08-01` for theft returned no BNS at all. | "Law on a past date" gives wrong answers | Separate commencement from content date; close IPC/CrPC at 2024-06-30 for new offences | M | Fix |
| CORP-04 | P1 | `app/legal_corpus/parsing/gazette_parser.py` | All 1,059 BNS/BNSS/BSA rows have no title | `marginal_note` empty in every row | Weak embeddings, prompts and source cards for current law | Fill titles as part of CORP-01 | M | Rebuild with CORP-01 |
| CORP-05 | P1 | BNSS First Schedule parser | The "92%" hides key offences | 398 of 434 rows is correct, but BNS **303 theft, 356 defamation, 78 stalking**, 77, 105, 110 have no bail/cognizable data | Missing for the most-asked offences | Transcribe the 36 missing rows by hand with page references | S | Fix |
| CORP-06 | P2 | BNSS 531, CrPC 484 | The last section absorbs the schedules | BNSS 531 is exactly 20,000 characters and contains the First Schedule | Ranks top for unrelated FIR queries | Stop at "THE FIRST SCHEDULE" | S | Fix |
| CORP-07 | P2 | IPC, CrPC rows | State amendments are merged into national text | "STATE AMENDMENT" in 51 CrPC and 16 IPC rows; CrPC 156 ends with a Maharashtra amendment | Reads as all-India law | Store separately and label | M | Fix |
| CORP-08 | P2 | `app/legal_corpus/ingest.py:106,138` | A 0.7 s sleep per section, left from Gemini limits | 2,155 × 0.7 s ≈ 25 minutes | Most of the nightly job is waiting | Delete both sleeps | S | Fix |
| CORP-09 | P2 | `app/api/v1/admin_corpus.py:76` | Admin approval embeds text without the title prefix | Ingest embeds `title. text`, admin embeds `staged_text[:2000]` | Edited rows embed differently | Share one function | S | Fix |
| CORP-10 | P3 | `app/legal_corpus/change_detection.py` | Update detection is a stub | `poll_sources()` returns `[]` | Can be mistaken for a working feature | Remove or label | S | Fix |

**Sample of 20 sections.** A fixed pseudo-random sample was read against the stored text, not compared with the PDFs page by page. Visible defects: garbled headings in all 4 BNSS rows (203, 406, 408, 514), a page footer in BSA 59, editorial footnote text in IPC 11, and a state amendment in CrPC 156. Provenance SHA-256 checks exist and run in ingest and CI. There are no duplicates or empty rows.

### Evaluation, tests and CI

| ID | Sev | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|
| EVAL-01 | P1 | `.github/workflows/nightly-eval.yml` | Tests a pipeline production does not run | Flags never set | It could not have caught this outage | One config everywhere; run a small cached LLM set nightly | M | Fix |
| EVAL-02 | P1 | `scripts/eval_golden_set.py` | No answer-rate metric and no realistic phrasing | 98% golden vs 34% paraphrase | The key failure is invisible | Add answer rate and false refusals; add ≥100 real-style questions written by someone else | M | Fix |
| EVAL-03 | P1 | `scripts/train_domain_classifier.py` | Scored on its own training data | Same golden questions in both | Inflated confidence | Delete with GATE-01; keep a held-out set | S | Rebuild |
| EVAL-04 | P2 | `.github/workflows/nightly-eval.yml:246` | `eval \| tee` has no `pipefail` in that step | Workflow read | A crash in the eval can pass that step | Add `set -o pipefail` | S | Fix |
| EVAL-05 | P2 | `scripts/eval_golden_set.py` | Uses top 10 while production uses 6 | Code read | Different candidate set | Use `RAG_TOP_K` | S | Fix |
| EVAL-06 | P2 | missing | No citation-accuracy, faithfulness or latency gate | Not in the nightly workflow | Quality can fall silently | Add to the nightly set | M | Build new |
| TEST-01 | P1 | `tests/` | Nothing covers complaint gating, PDF regeneration or download ownership | COMP-01 to COMP-03 all pass CI | User-facing bugs go unseen | Add one integration test for each | S | Fix |
| TEST-02 | P2 | `tests/integration/test_ratelimit.py` | `test_middleware_actually_enforces_a_limit` did not finish here | Two runs hung (over 10 minutes, then at the 4-minute limit); the other 113 passed | May be specific to Windows or having no Groq key. Not diagnosed. | Stub the LLM and shorten the loop | S | Fix |
| TEST-03 | P2 | `app/models/__init__.py` | Four stats models are not registered | `alembic check` fails and proposes **dropping** four live tables | An autogenerated migration could delete production data | Import all models; run `alembic check` in CI | S | Fix |
| TEST-04 | P2 | `caseiq-web/package.json` | No frontend tests | No test script | UI regressions go unseen | Vitest for cards, one Playwright flow | M | Build new |
| TEST-05 | P3 | `.github/workflows/backend-ci.yml` | Ruff cannot fail the build | `\|\| true`; 702 findings, 562 of them line length | Real warnings are buried | Ignore line length, then enforce | S | Fix |

### Security, privacy and backend

| ID | Sev | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|
| SEC-01 | P1 | `app/api/deps.py:64` | Trusts the first `X-Forwarded-For` value | Local test: changing the header reset the limit each time. Not tried on production. | Rate limits and the Groq budget can be bypassed | Use the address Render's proxy adds | S | Fix |
| SEC-02 | P1 | `app/api/v1/auth.py` | Changing a password does not end old sessions | Old access and refresh tokens still worked afterwards | A stolen token survives the fix | Add a token version to the user row | S | Fix |
| SEC-03 | P1 | `app/api/v1/auth.py` `login` | No login-specific rate limit | 25 wrong passwords, all 401, none blocked | Password guessing, worse with SEC-01 | 5 per minute per IP and per account | S | Fix |
| SEC-04 | P1 | `requirements.txt` | Known-vulnerable packages | pip-audit: starlette 0.41.3, pyjwt 2.10.1, python-multipart 0.0.20, anyio 4.7.0, pillow 12.3.0, pdfminer-six 20231228 | Several sit on the request path | Upgrade FastAPI/Starlette together, then the rest | M | Fix |
| SEC-05 | P1 | `app/api/v1/legal.py:365` (evasion path) | Raw query text is stored in the audit log | Code read; `LegalQuery` is redacted, the audit row is not | Breaks the privacy promise | Store the redacted text | S | Fix |
| SEC-06 | P1 | `app/core/sentry.py` | Error reports can contain the user's question | Local test: a database error event contained the query text | Sends legal questions to a third party | `include_local_variables=False` and a `before_send` scrubber | S | Fix |
| SEC-07 | P2 | `app/middleware/request_context.py` | The audit log hashes the proxy's IP | Uses `request.client.host`, not `client_ip` | Abuse cannot be traced | Share one helper with SEC-01 | S | Fix |
| SEC-08 | P3 | `app/main.py` | `/health` publishes environment, origins and key count; docs are configured as public | Seen on production `/health` | Small information leak | Reduce to status and commit | S | Fix |
| API-01 | P1 | `app/schemas/legal.py`; `app/api/v1/knowledge.py` | Bad input returns 500 | 200-character `session_id`, `top_k="abc"`, bad `as_of` and `limit=-1` all gave 500 | Looks broken, fills Sentry | Typed bodies with limits | S | Fix |
| API-02 | P2 | `app/schemas/legal.py` | A blank question is processed | `"    "` returned 200 with a refusal | Wastes work | Strip, then require 3 characters | S | Fix |
| API-06 | P1 | `app/api/v1/legal.py:380-392`; `app/db/base.py` `get_db` | Blocked queries are probably never recorded | Code read, not run: the audit and query rows are added, then an exception is raised, and `get_db` rolls back on any exception. The failed-complaint status is lost the same way. | The abuse log is empty when it matters | Commit before raising, and store the redacted text | S | Fix |
| API-03 | P2 | `app/api/v1/auth.py` `delete_account` | Questions asked before login in the same session are kept | Deletes only rows with `user_id` | Incomplete erasure | Delete by owned session too | S | Fix |
| API-04 | P3 | `app/core/config.py` | `DEBUG=True` by default; `RAG_MIN_SIMILARITY` and `SYNC_DATABASE_URL` unused by the app | grep | Confusing, unsafe default | Default false, delete the rest | S | Fix |
| API-05 | P3 | `app/models/legal.py`; `app/services/embeddings.py`; `app/tasks/worker.py` | Dead code: `legal_sections`, Gemini and hash embedders, the undeployed worker | No live caller; the worker docstring says it was never deployed | More to maintain | Delete | S | Rebuild |

### Frontend

| ID | Sev | Where (`caseiq-web/src/`) | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|
| FE-01 | P1 | `pages/QueryPage.tsx:123` | Rate limit, overload and blocked questions show one generic error | All API errors take the same branch | Users cannot tell "wait" from "broken" | Show the server message by status code | S | Fix |
| FE-02 | P1 | `pages/QueryPage.tsx:149` | The question is erased on submit and lost if it fails | `setQuery("")` runs before the request; no retry button | Distressed users must retype | Clear on success only; add Retry | S | Fix |
| FE-03 | P1 | `pages/QueryPage.tsx` loading text | No message for slow starts | Cold start took 38.5 s; only "Searching the corpus…" shows | Looks frozen | Staged messages at 5 s and 20 s; ping `/health` on page load | S | Fix |
| FE-04 | P2 | `components/SourcesPanel.tsx` | Every retrieved section is labelled "Cited sections" | Renders all of `legal_sections` | Overstates the evidence | Split into "Cited" and "Also found" | S | Fix |
| FE-05 | P2 | `contexts/AuthContext.tsx` `login` | Any login failure says "Incorrect email or password" | One branch for all errors | Misleading during an outage | Use the status code | S | Fix |
| FE-06 | P2 | `index.css` `--text-dim` | Dim text fails WCAG AA | 3.74, 3.41 and 3.17 to 1 against the 4.5 minimum, used in 65 places. Gold passes at 9.41. | Hard to read | Lighten to about `#8a8a92` | S | Fix |
| FE-07 | P2 | `pages/QueryPage.tsx:252` | The question box has no label, and loading and errors are not announced | No `<label>`, `aria-live` or `role="alert"` there | Screen-reader users get no feedback | Add them | S | Fix |
| FE-08 | P3 | `App.tsx:43`; `pages/QueryPage.tsx:178` | Nested `<main>` elements | Both render one | Invalid landmarks | Use `<div>` or `<section>` inside | S | Fix |
| FE-09 | P3 | `App.tsx` | No URLs for pages | Tabs are React state | Back button and links do not work | Add a small router | M | Fix |
| FE-10 | P3 | build output | One 493 kB bundle (150 kB gzip) including Leaflet for one tab | `npm run build` | Slower on mobile | Lazy-load the stations page | S | Fix |
| FE-11 | P3 | `api/client.ts` | Falls back to `127.0.0.1:8000` if the variable is missing | Code read | A bad build fails confusingly | Fail the build instead | S | Fix |

The TypeScript build passes and lint gives 6 warnings. `npm audit` found no production vulnerabilities and 5 in dev tools. The 360px layout was **not** re-tested in a browser.

### Operations, repository and docs

| ID | Sev | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|
| OPS-01 | P1 | `app/main.py` `/health` | Does not show the gate mode or LLM model | Response read | The config drift stayed hidden | Add both | S | Fix |
| OPS-02 | P2 | `Dockerfile`; `requirements.txt` | Test, training and unused packages ship to production | pytest, scikit-learn, arq, google-generativeai; `build-essential` in a single stage; a 4-month-old local image is 1.16 GB | Slow deploys, larger attack surface | Split requirements; multi-stage build | M | Fix |
| OPS-03 | P2 | `requirements.txt` | Indirect dependencies are not locked | A clean install gave numpy 2.5.5; the published eval used 1.26.4 | Builds and scores drift | Use a lock file | S | Fix |
| OPS-04 | P2 | `app/api/v1/legal.py:327`, `complaints.py` | The demo rate limit of 40/hour is still in place | The comment says to revisit it downward | One user can drain the quota | Set from measured tokens per query | S | Fix |
| OPS-05 | P3 | repository | Tracked clutter | About 50 image files in `caseiq-web`, including a folder literally named `$SDIR`; `docs/logs_102819446422.zip` | Looks unprofessional, slow clones | Delete and ignore | S | Fix |
| DOC-01 | P2 | `README.md`, `docs/model-card.md` | Several numbers and claims are out of date | See section 4 | Reviewers will check | Generate the numbers from eval output | S | Fix |
| DOC-02 | P3 | `docs/evaluation.md` | 625 kB diary format | File size | Nobody can find the current truth | One-page current results plus an archive | S | Rebuild |
| DOC-03 | P2 | `caseiq-fastapi/.env.example` | Wrong starting settings | Llama 3.3 model, `local` embedder at 768 dimensions, gate flags missing | A new setup starts mismatched | Regenerate from `config.py` | S | Fix |

### Checked and fine

- Every secret pattern searched for in git history came back clean (Groq, Google, Neon, Postgres URLs, GitHub, Sentry, private keys). The search was not tested against a planted secret. No real `.env` was ever committed.
- Admin routes are guarded, and CORS uses a configured origin list.
- The Docker user is non-root, the ONNX model is baked in, and a health check exists.
- The vector-distance conversion and RRF are correct.

### Not checked

- UptimeRobot settings, live Sentry settings and a real backup restore.
- Full load testing.
- A page-by-page comparison of sections with the PDFs.
- The leftover state of all five reverted "fixes" beyond the active retrieval path.

---

## 4. Claims that did not hold up

| Claim | Where | Reality |
|---|---|---|
| Recall@5 0.909 | README, evaluation | **Holds** (40/44), but only for textbook phrasing |
| MRR 0.730 | README, model card | Re-run gave **0.740** on an identical corpus hash |
| Out-of-scope refusal 5/10 (50%) | README | Stale; the current classifier gate gives 44/45 |
| "106 passed" | README | 430 unit tests pass, plus 113 of 114 integration tests |
| `scripts/provenance.py` guards ingest | README | The file is `app/legal_corpus/provenance.py` |
| Helplines are "stripped from LLM output" | README | A verified helpline table now exists |
| IPC classification 222/395 (56%) | README, model card | Now 398 distinct IPC sections; stale |
| BNS classification 398/434 (92%) | README, model card | Count is right, but theft, defamation and stalking are missing |
| The LLM is "a formatter, not a source of law" | README | Steps, deadlines and rights are unverified model output. The LLM now also chooses sections and decides whether to answer. |
| Refuses *before* the LLM is ever called | README | Production makes LLM calls to decide whether to refuse |
| "As of" a past date returns the law then | README | No BNS at all on 2024-08-01 |
| Complaint PDFs are "safe to regenerate on demand" | comment in `complaints.py` | Returns a 500 |
| The gate flags are "default off" | readiness doc | True in code, but both are on in production |
| Failures fall back to the classifier | comment in `answer_gate.py` | They refuse |

---

## 5. Fix plan

Small PRs, each mergeable alone, in this order.

### PR 1: `fix/gate-single-pipeline`

**Title:** `fix: use one answer gate in every environment`

**Goal:** GATE-01, GATE-04, RET-05, EVAL-03, OPS-01.

**Acceptance:** at least 26 of 29 paraphrases answered; golden out-of-scope refusal measured on the LLM gate and at least 42 of 45; `/health` shows the gate mode.

**Precondition:** the golden set must first be run through the LLM gate. If it misses 42 of 45, fix the judge prompt before deleting anything.

- `test: add realistic paraphrase set for answer rate`
- `feat: report gate mode and llm model in health`
- `refactor: make relevance gate the only answer gate`
- `refactor: remove domain classifier and margin gate`
- `docs: document gate settings in env example`

### PR 2: `fix/groq-overload`

**Title:** `fix: stop showing groq failures as refusals`

**Goal:** GATE-02, LLM-05, FE-01, FE-02.

**Acceptance:** a simulated 429 on every key returns 503 with a clear message; the question stays in the box; one 429 moves to the next key without sleeping.

- `fix: disable silent groq sdk retries`
- `fix: return 503 when the relevance check is unavailable`
- `fix(web): show overload and rate limit messages`
- `fix(web): keep the question after a failed request`
- `test: cover key rotation on 429`

### PR 3: `fix/complaint-drafts`

**Title:** `fix: repair complaint citations and downloads`

**Goal:** COMP-01 to COMP-04, TEST-01.

**Acceptance:** at least 7 of the 8 test narratives keep citations; a reloaded complaint downloads; another person gets 404.

- `fix: use the shared answer gate for complaints`
- `fix: regenerate complaint pdf from stored type`
- `fix: restrict complaint downloads to their owner`
- `fix: limit complaint field lengths`
- `test: cover complaint gating download and ownership`

### PR 4: `feat/current-law-first`

**Title:** `feat: prefer current codes over repealed ones`

**Goal:** RET-01, RET-02, RET-06, GATE-03.

**Acceptance:** every present-day in-scope test answer cites BNS, BNSS or BSA; "My husband beats me" is answered without a date prompt.

- `feat: add reviewed old to new section mapping`
- `feat: map looked up sections to current law`
- `fix: answer urgent questions before asking for a date`
- `test: require current law for undated questions`

### PR 5: `fix/security-hardening`

**Title:** `fix: close session rate limit and logging gaps`

**Goal:** SEC-01 to SEC-03, SEC-05 to SEC-07, API-01 to API-03, API-06, TEST-03.

**Acceptance:** rotating the header does not reset the limit; old tokens fail after a password change; bad input returns 422; `alembic check` passes.

- `fix: derive client ip from the trusted proxy`
- `fix: revoke tokens on password change`
- `fix: rate limit login attempts`
- `fix: redact queries in audit logs and sentry`
- `fix: persist audit rows for blocked queries`
- `fix: validate knowledge and query inputs`
- `fix: register all models for alembic`

### PR 6: `chore/dependency-upgrades`

**Title:** `chore: upgrade vulnerable dependencies and lock versions`

**Goal:** SEC-04, OPS-02, OPS-03.

**Acceptance:** pip-audit shows no fixable runtime issue; all tests pass; the image is smaller.

- `build: split runtime and development requirements`
- `chore: upgrade fastapi and starlette`
- `chore: upgrade pyjwt multipart and pdf packages`
- `build: use a multi stage docker image`

### PR 7: `ci/eval-production-path`

**Title:** `ci: evaluate the pipeline production runs`

**Goal:** EVAL-01, EVAL-02, EVAL-04 to EVAL-06, CORP-08.

**Acceptance:** putting the old classifier back makes the nightly job fail.

- `perf: remove leftover ingest sleeps`
- `test: add answer rate and false refusal metrics`
- `ci: fail nightly eval on low answer rate`
- `ci: set pipefail for golden set step`

### PR 8: `refactor/corpus-v2`

**Title:** `refactor: rebuild bnss and bsa parsing`

**Goal:** CORP-01 to CORP-07, CORP-09. Split it if it grows.

**Acceptance:** no page headers or mixed headings; every row has a title; 20 of 20 sampled sections match the source; `as_of=2024-08-01` returns BNS 303.

- `refactor: parse bnss and bsa by page position`
- `fix: strip page headers and trailing schedules`
- `feat: store section titles for the new codes`
- `fix: use commencement dates for validity`
- `feat: transcribe missing bnss schedule rows`
- `refactor: separate state amendments from national text`

### PR 9: `feat/chunked-retrieval`

**Title:** `feat: embed full section text in chunks`

**Goal:** RET-03, RET-04, RET-07.

**Acceptance:** 100% of corpus tokens embedded; right section in the top 6 for at least 26 of 29 paraphrases without the LLM lookup (20 today); golden Recall@5 no lower than 0.909.

- `feat: add section chunk table and migration`
- `feat: embed sections in overlapping chunks`
- `fix: use or semantics for lexical search`
- `refactor: remove manual synonym map`

### PR 10: `feat/grounded-guidance`

**Title:** `feat: verify guidance and reduce llm calls`

**Goal:** GATE-05, LLM-01 to LLM-04, LLM-06, LLM-07, OPS-04.

**Acceptance:** every step, deadline and right shown has a retrieved section; median answer time under 12 s; at most three Groq calls per answer.

- `feat: require citations for steps and deadlines`
- `fix: remove unverified sections from summaries`
- `perf: detect language locally`
- `fix: isolate user text in judge prompts`

### PR 11: `fix/web-accessibility`

**Title:** `fix: improve loading states and accessibility`

**Goal:** FE-03 to FE-11, TEST-04.

**Acceptance:** AA contrast everywhere; loading and errors announced; slow-start message after 5 s.

- `fix(web): explain slow starts`
- `fix(web): raise dim text contrast`
- `fix(web): label inputs and announce status`
- `fix(web): separate cited and retrieved sections`
- `test(web): add card and query flow tests`

### PR 12: `docs/refresh-claims`

**Title:** `docs: correct outdated claims and remove clutter`

**Goal:** DOC-01 to DOC-03, OPS-05, API-04, API-05, CORP-10, TEST-02, TEST-05, SEC-08.

**Acceptance:** every README number links to a current result file; no screenshots or log archives are tracked.

- `docs: update readme and model card numbers`
- `docs: split current results from evaluation history`
- `chore: remove tracked screenshots and logs`
- `refactor: delete unused embedders and worker`
