# CaseIQ full system review, December 2026

Phase 1: review only. Reviewed commit `275f553b` on 2026-12-17. No existing tracked file was changed.

**Updated on 2026-12-26** to match main at `e9cd4632`, after pull requests #1 to #23. Section 3 now has a status for every finding, and section 5 is the remaining plan. Sections 1, 2 and 4 are left as written on 2026-12-17, so they describe the system before the fixes.

**Updated on 2026-12-27** in section 5 only: the data lead reviewed the held-out set and five golden labels, and the targets follow the new counts. PR 7b (IT Act, 2000) was added to the plan.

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
4. Production no longer refuses questions on that classifier's score, although the score still decides when a follow-up reuses earlier sections (CONV-01). It runs an LLM gate, switched on only in the Render settings. The repo, CI, nightly evaluation and `/health` still describe or test the old one.
5. The LLM gate is far better (26 of 29 realistic questions answered, against 10 of 29). But any Groq failure is shown to the user as "Not confident enough to answer", so it can still refuse in bulk under load.
6. The complaint drafter **still uses the broken classifier** in production. In a local test it dropped the citations from 5 of 8 ordinary complaints.
7. Present-day questions often get answers that cite only **repealed** law (IPC/CrPC), because the new section lookup never names BNS or BNSS.
8. On Groq's free plan, production can serve only about **20 answers a day per Groq key** for all users together (CAP-01).
9. Any logged-out person with a complaint's ID can download it, and re-downloading a complaint after a server restart returns a 500.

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

**Status** was checked on 2026-12-26 against main at `e9cd4632`, and updated on 2027-01-01 for PR 5b and the pull requests merged before it. "#13" is a pull request on GitHub. "PR 5b" is a planned PR from section 5. The other columns describe the system as it was when the finding was recorded, unless they give a later date.

| Status | Findings | Meaning |
|---|---|---|
| Fixed | 39 | Done in the PR named |
| Partly fixed | 5 | Some of it is done; the row says what is left |
| Temporary display fix | 4 | The page hides or relabels the problem, but the data or answer is still wrong |
| Open | 52 | Not started, or tried and not adopted |
| **Total** | **100** | |

**Live answers of 2026-12-17:** rows marked "Live, 2026-12-17" quote answers the owner saw on the production site that day. They are single observations, not measurements.

### Gate, retrieval and LLM

| ID | Sev | Status | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|---|
| GATE-01 | P0 | Fixed (#13); the unused classifier was deleted in PR 5b | `app/core/config.py:413,424`; `app/assets/classifiers/domain_gate_v1.json` | The code default is still the phrasing classifier. Production is only correct because of two undocumented Render settings. | 34% vs 90% answered; `grep` finds neither flag in `.github`, `.env.example` or deployment docs | One lost env var brings the outage back | Make the LLM gate the only path, delete the classifier, margin gate and flags | M | **Rebuild** (delete the classifier) |
| GATE-02 | P0 | Fixed (#10) | `app/services/answer_gate.py:137-175`; `app/services/llm.py:310` | A Groq failure is returned as a refusal, and the SDK silently retries 429s on the same key | `_unavailable()` returns `GateDecision(True, …)`; groq 0.13.1 `DEFAULT_MAX_RETRIES=2` | Load looks like "not confident" | `max_retries=0`; return 503 with "busy, try again"; show matched sections without an LLM answer | S | Fix |
| GATE-03 | P1 | Fixed (#10) | `app/services/retrieval.py:206`; `app/api/v1/legal.py:429` | The date prompt blocks urgent questions and uses substring matching | Fires on "My husband beats me…" and "Someone broke into my house" | A person in danger is asked for a date before help | Answer at once and offer the date as an optional refinement | S | Fix |
| GATE-04 | P2 | Fixed (PR 5b) | `app/services/retrieval.py:548` | The top-hit margin refuses correct matches | "bail", "arrest", "What is anticipatory bail?" refused by it alone | Adjacent relevant sections look "ambiguous" | Remove with GATE-01 | S | Rebuild |
| GATE-05 | P2 | Partly fixed (PR 5b): user text is in its own message for the judge, lookup, answer and complaint letter, but with added instructions 3 of 44 refused questions were still answered (target 0). A restated question was tried and dropped; see PR 9b. The timeline, language detection and related-questions prompts still mix user text with instructions, but decide nothing about whether to answer | `app/services/llm.py:841-869` | User text goes straight into the judge and lookup prompts | Code read; no attack was attempted | A prompt injection could steer the verdict | Put the question in a separate, delimited user message; add injection tests | S | Fix |
| CONV-01 | P1 | Fixed (#13) | `app/api/v1/legal.py` `process_query` (carry-forward); `app/services/llm.py` `is_new_topic` | A follow-up on an unrelated topic is judged against the earlier question's sections and refused | Live, 2026-12-17: "Someone broke into my house", asked after "My husband beats me", was refused with "no criminal provision for burglary in listed sections". It is answered in a new conversation. Cause, from the code and the trace: neither question contains a word from the fixed crime list, so the second counts as a follow-up. The old classifier scores it 0.492, just under its 0.5 limit, which counts as weak evidence. The route then replaces the sections it found, including the correct IPC 445 and BNS 330, with those of the first question. | People describe more than one problem in a conversation, and the second one is refused | Never replace sections found for the current question. Judge them first, and use earlier sections only when the question refers back to the earlier one. Stop using the classifier and margin as triggers (GATE-01, GATE-04). `test_followup_carry_forward.py` asserts the wrong result for a weather question and must be reversed. | M | Rebuild the carry-forward rule |
| RET-01 | P0 | Temporary display fix (#10, #16); replaced by PR 7 | `app/services/section_lookup.py`; `app/services/llm.py:859` | Section lookup names only repealed codes, and its results rank first | 32 lookups named 46 sections: IPC 26, CrPC 18, BSA 2, **BNS 0, BNSS 0** | Production answers on maintenance, bail and FIRs cited only CrPC. Live, 2026-12-17: the answer to "Someone broke into my house" led with IPC 445, 458 and 459, although BNS 330 and 331 are in the corpus. | Change the lookup prompt as well as adding the mapping (RET-02). The prompt already asks for both codes, but tells the model to name a new-code section only if it knows the number, so it leaves them out. Ask for the old section and offence name, map it to current law in code, and show old law as a labelled equivalent. | M | Fix |
| RET-02 | P1 | Open (PR 7) | missing | There is no IPC→BNS, CrPC→BNSS or Evidence Act→BSA mapping anywhere | `grep` for mapping terms finds no such table | Needed for RET-01; a core promise of the product. **Since #19, complaint letters need it too:** for an incident after 1 July 2024 search often finds only the IPC section, so 6 of 10 test letters print "BNS section, to be confirmed" instead of a section. | Add a reviewed mapping table with provenance, and use it to fill BNS sections in letters automatically | M | Build new |
| RET-03 | P1 | Open (PR 8) | `app/legal_corpus/ingest.py`; `app/services/embeddings.py` | Long sections are cut at 128 tokens when embedded | 1,241 of 2,155 sections exceed the limit; 48% of tokens embedded (BNSS 39%) | Later sub-sections are invisible to semantic search | Compare three embedding models, each with and without chunking, offline first, then build only the winner (PR 8). Earlier partial tests in the readiness doc favoured neither chunking nor a new model, so neither is assumed to be the answer. | M | Fix or rebuild, decided by the comparison |
| RET-04 | P1 | Open; OR search tried and rejected (#12), decided again in PR 8 | `app/services/retrieval.py:442` | Short queries are ANDed and long ones ORed | 20 of 30 paraphrases got 0 hits; "Police won't file my FIR" got 915 | Hybrid search is mostly vector-only for real questions | OR with `ts_rank_cd` was tried in PR 4 and rejected. Retry after PR 6 with a ranking that favours rare words, judged on the held-out set too. Options are listed under PR 4 | S | Fix |
| RET-05 | P2 | Fixed (PR 5b) | `app/services/retrieval.py:831` | Any lexical hit switches the similarity floor off | Switched off for 41 of 45 golden out-of-scope questions | The floor rarely protects anything | Remove with GATE-01, keep the 0.20 floor | S | Fix |
| RET-06 | P2 | Open (PR 7) | `app/services/section_lookup.py` | Title match rejects correct sections | CrPC 438 "Anticipatory bail" scores 0.50 and is dropped | Wasted lookups | Accept common-name aliases, or drop the check when retrieval agrees | S | Fix |
| RET-07 | P2 | Open (PR 8) | `app/services/retrieval.py` synonym map | Nine hand-written entries cover the terminology gap | 9 of 29 paraphrases miss the top 6 without the LLM lookup | Does not scale | Retire once RET-01 and RET-03 land | S | Rebuild |
| LLM-01 | P1 | Open (PR 9a) | `app/services/citation_verification.py` | Citations are stripped only from `laws_applicable`; prose is scanned but never corrected | `scan_free_text_for_citations` docstring: "Detection only, not stripping" | The summary can still name a section that was not retrieved | Regenerate once, or drop the sentence | M | Fix |
| LLM-02 | P1 | Temporary display fix (#16); replaced by PR 9a. Only deadlines are hidden; steps and rights still show unchecked | `app/services/llm.py:40` (schema in the prompt) | The prompt demands "5-7 steps", deadlines and rights that nothing checks | Prompt text; no verifier reads those fields. Live, 2026-12-17: an answer gave a "7 days" deadline for an insurance claim, which no section in the corpus supports. | Invented deadlines are the riskiest legal error | Require a cited section per item and drop those without one | M | Fix |
| LLM-03 | P2 | Open (PR 9b) | `app/services/llm.py:678-693` | Language detection gives a reasoning model 5 tokens and returns "en" on any error | Code read, not run | Probably always "en", so Hindi queries may get English answers | Detect by Unicode script locally, saving a call | S | Rebuild |
| LLM-04 | P2 | Open (PR 9b) | `app/services/llm.py:611` | Telugu is detectable but has no reply instruction | `lang_note` has hi, mr, ta only | Telugu users get English | Add `te`, or stop offering it | S | Fix |
| LLM-05 | P2 | Fixed (#10) | `app/services/llm.py:627` | A bad JSON reply is shown to the user raw | `summary, structured = raw[:800], {}` | Users may see broken JSON | Use Groq JSON mode, else return 503 | S | Fix |
| LLM-06 | P2 | Open (PR 9b) | `app/services/punishment_verification.py:60-145` | Punishments that cannot be checked are kept without a label | `unverifiable` branches append the entry | Looks as trustworthy as a verified one | Label it or drop it | S | Fix |
| LLM-07 | P2 | Open (PR 9b) | `app/api/v1/legal.py` `process_query` | About five sequential Groq calls per answer | Production answers took 15–48 s | Slow, and burns the free quota | Remove language detection; merge lookup and judge; load related questions later | M | Fix |
| LLM-08 | P1 | Open (PR 9a) | `app/services/llm.py:99,104` | Answers pad "What applies" with provisions the facts do not meet, and steps can rest on Acts outside the corpus | Readiness doc E14: "My husband is asking for dowry" also lists the dowry **death** provisions BNS 80 and IPC 304B with punishment cards, and gives steps under the Domestic Violence Act 2005. The prompt demands "3-5 laws" and "5-7 steps". E14 names the minimum count as the likely cause; that is not yet isolated by a measurement. Live, 2026-12-17: the break-in answer showed punishment cards for "up to 14 years" and "life imprisonment". IPC 458 needs preparation to cause hurt and IPC 459 needs grievous hurt, and the question mentions neither. Another answer relied on protection orders under the Domestic Violence Act, which is not in the corpus. | Frightens the user with offences that did not happen, and gives advice nothing in the corpus supports | Change only the count first, with no minimum. Do not repeat the fact-matching rule: it was tried on 2026-10-14 and reverted, because it cut defamation from five sections to one and dropped valid sections for abetment and cheating. Handle steps outside the corpus with LLM-02. | M | Fix |
| LLM-09 | P2 | Open (PR 5c) | `app/services/llm.py` `related_questions` | Follow-up suggestions are written as questions to the person, not as questions the person would ask next | Added 2027-01-01, seen by the owner: "Have you reported the threat?" The prompt asks only for "3 follow-up questions" and does not say who asks them. | Clicking one sends CaseIQ a question about the person, which it can't answer | Ask for questions the person would put to CaseIQ next, in the first person where it fits | S | Fix |
| LLM-10 | P1 | Open (PR 6, with CORP-11) | `app/services/llm.py` `_STRUCTURED_PROMPT` | The model states whether an offence is cognizable or bailable, and can be wrong | Added 2027-01-01, seen by the owner: an answer said BNS 351, criminal intimidation, is cognizable. The BNSS First Schedule and our own stored rows for 351(2), 351(3) and 351(4) say non-cognizable and bailable, state amendments aside. The prompt contradicts itself: one paragraph forbids the classification unless the section text gives it, the next asks for it. | Someone may expect the police to act without a Magistrate's order, or misjudge bail | Take the status only from the schedule data, never from the model. If the data is missing, say so | S | Fix |

### Complaints

| ID | Sev | Status | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|---|
| COMP-01 | P0 | Fixed (#13) | `app/api/v1/complaints.py` `create_complaint` | Still uses the classifier gate, whatever the flags say | 5 of 8 ordinary narratives lost all citations, including theft, dowry cruelty and stalking | The drafter's legal basis silently disappears | Call `answer_gate.decide`, in the same PR that deletes the classifier (PR 5) | S | Fix |
| COMP-02 | P0 | Fixed (#8) | `app/services/pdf.py:152` | Re-creating a PDF crashes: `'str' object has no attribute 'value'` | Reproduced: 500 from the download route | Render's disk is wiped on restart, so older complaints cannot be downloaded | Convert with `ComplaintType(...)`; add a reload test | S | Fix |
| COMP-03 | P1 | Fixed (#8) | `app/api/v1/complaints.py` `download` | Ownership is checked only when the caller is logged in | Reproduced: anonymous request for an owned complaint returned 200 and the PDF. The web page downloads through a plain link (`ComplaintPage.tsx:352`) that sends no login token, so owners rely on the same gap. | Exposes name, address and phone to anyone with the ID | Return a short-lived signed link when the complaint is created and require either that link or the owner's token; otherwise 404. An owner check alone would break downloads for logged-in users. | S | Fix |
| COMP-04 | P2 | Open (PR 11) | `app/schemas/complaint.py` | Most free-text fields have no length limit | Schema read | Oversized prompts and database errors | Add `max_length` to every field | S | Fix |
| COMP-05 | P2 | Open (PR 10); letters no longer cite the wrong sections (#19) | `app/api/v1/complaints.py` | Retrieval for long narratives is poor | Of the 3 that kept citations, the assault one listed BNSS 150 and CrPC 144A. Measured again on 2026-12-18 (`measure_retrieval_gaps.py`): for "My purse was stolen while I was going to the medical", retrieval returned CrPC 53A and BNSS 53 (medical examination of an arrested person) beside IPC 379; for "Someone stole my purse while I was travelling." it returned BNS 142 and IPC 368 (wrongful confinement of a kidnapped person). The letter no longer cites any of them (COMP-06 fix), but retrieval still finds them. | Irrelevant law in a formal complaint | Extract the offence first, then retrieve | M | Fix |
| COMP-06 | P0 | Fixed (#19) | `app/services/llm.py` `generate_complaint_draft`, `app/services/pdf.py` | The drafter writes a third-person legal brief and adds facts the user never gave | Live drafts. "My purse was stolen while I was going to the medical" gained identification documents, a mobile phone, cash, a "public thoroughfare" and "alone and had no assistance". Another gained "bus stop at 18:45", "discovered missing at 19:00" and "inquiry of nearby individuals". | A false statement in a police complaint can expose the user to a false-information offence | Build a first-person letter to the police station from the form. The model supplies only the retelling, the offence in plain words, the request and the sections, and any part with a word not in the user's input is replaced by the user's own words. Missing details become `[fill in: ...]` placeholders. Cite only sections the relevance check backs. | M | Fix |
| COMP-07 | P1 | Fixed (#19) | `app/services/llm.py` `generate_complaint_draft` | Repealed law is cited for incidents after 1 July 2024 | The drafter was given every retrieved section, IPC and CrPC included, whatever the incident date. In the 2026-12-18 run, all 8 cases dated after 1 July 2024 had IPC sections among those retrieved. | IPC and CrPC do not apply to offences committed on or after 1 July 2024 | Cite only BNS from 1 July 2024 and only IPC before it. Where retrieval found no section of the right code, write `[fill in: BNS section, to be confirmed with the police or an advocate]`. | S | Fix |
| COMP-08 | P2 | Fixed (#19; form check in #17) | `app/api/v1/complaints.py` `create_complaint` | An incident date in the future is accepted | Schema read: `incident_date` has no upper bound | A complaint about an event that has not happened, dated by the law that will apply | Return 422 for a date after today in India | S | Fix |
| COMP-09 | P2 | Open (PR 10) | `app/api/v1/complaints.py` `save_draft` | Editing a letter overwrites the original draft | Added 2026-12-26. Code read: `save_draft` writes the edited text into `generated_draft`, the only column that holds the letter. #20 accepted this to avoid a migration. | Nobody can compare the letter with what CaseIQ first wrote, or go back to it | Keep the original in its own column. This needs a migration, run by the owner. | S | Fix |

### Corpus

| ID | Sev | Status | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|---|
| CORP-01 | P1 | Open (PR 6) | `app/legal_corpus/parsing/gazette_parser.py` | BNSS side headings are mixed into the sentences | BNSS 35: "without a When police warrant, arrest any person— may arrest without"; 307 of 531 rows have text before the section number | Users are shown garbled law as official text | Re-source BNSS/BSA from India Code, or split columns by page position | L | **Rebuild** |
| CORP-02 | P1 | Open (PR 6) | same | Page headers are left in section text | "THE GAZETTE OF INDIA EXTRAORDINARY" in 105 BNSS rows; a similar pattern matches 32 BSA rows | Visible junk, polluted search | Strip by page position; fail ingest if found | S | Fix |
| CORP-03 | P1 | Temporary display fix (#16); replaced by PR 6 | `app/legal_corpus/versioning.py`; `documents/provenance.json` | Validity dates use document dates, not commencement | BNS starts 2025-10-06 and BNSS/BSA 2023-12-25; all three commenced 2024-07-01. `as_of=2024-08-01` for theft returned no BNS at all. Live, 2026-12-17: every BNS card shows "In force from 2025-10-06", next to old-law cards labelled "Replaced by BNS from 1 July 2024". | "Law on a past date" gives wrong answers, and the page now contradicts itself | Separate commencement from content date; keep IPC and CrPC searchable, labelled as repealed from 1 July 2024 (decided on 2026-12-31, see PR 6) | M | Fix |
| CORP-04 | P1 | Open (PR 6) | `app/legal_corpus/parsing/gazette_parser.py` | All 1,059 BNS/BNSS/BSA rows have no title | `marginal_note` empty in every row | Weak embeddings, prompts and source cards for current law | Fill titles as part of CORP-01 | M | Rebuild with CORP-01 |
| CORP-05 | P1 | Open (PR 14) | BNSS First Schedule parser | The "92%" hides key offences | 398 of 434 rows is correct, but BNS **303 theft, 356 defamation, 78 stalking**, 77, 105, 110 have no bail/cognizable data. Live, 2026-12-17: in the break-in answer, the IPC 445 and BNS 330 cards both show "No row in our classification data". Both only define house-breaking, so the First Schedule has no row for them. The punishment sections, IPC 453 and BNS 331, do have rows. | Missing for the most-asked offences | Transcribe the 36 missing rows by hand with page references. For a definition section, say that it is one and point to the punishment section, because transcribing rows will not change its card. | S | Fix |
| CORP-06 | P2 | Open (PR 6) | BNSS 531, CrPC 484 | The last section absorbs the schedules | BNSS 531 is exactly 20,000 characters and contains the First Schedule | Ranks top for unrelated FIR queries | Stop at "THE FIRST SCHEDULE" | S | Fix |
| CORP-07 | P2 | Open (PR 14) | IPC, CrPC rows | State amendments are merged into national text | "STATE AMENDMENT" in 51 CrPC and 16 IPC rows; CrPC 156 ends with a Maharashtra amendment | Reads as all-India law | Store separately and label | M | Fix |
| CORP-08 | P2 | Open (PR 6) | `app/legal_corpus/ingest.py:106,138` | A 0.7 s sleep per section, left from Gemini limits | 2,155 × 0.7 s ≈ 25 minutes | Most of the nightly job is waiting | Delete both sleeps | S | Fix |
| CORP-09 | P2 | Open (PR 6) | `app/api/v1/admin_corpus.py:76` | Admin approval embeds text without the title prefix | Ingest embeds `title. text`, admin embeds `staged_text[:2000]` | Edited rows embed differently | Share one function | S | Fix |
| CORP-10 | P3 | Open (PR 16) | `app/legal_corpus/change_detection.py` | Update detection is a stub | `poll_sources()` returns `[]` | Can be mistaken for a working feature | Remove or label | S | Fix |
| CORP-11 | P2 | Temporary display fix (#16); replaced by PR 6 | `scripts/parse_bnss_schedule.py` `_boundaries_from_peaks`, `extract_lines` | BNSS First Schedule text loses words, because they are put in the neighbouring column | Live, 2026-12-17: the BNS 85 card reads "given officer in charge police station person aggrieved offence or by person related blood, marriage adoption". The PDF text is complete, and nothing deletes the words. The parser splits columns halfway between their left edges, so the right-hand words of a wide column fall into the next one. The missing "to an of a by the" sits in the row's bailable text. The same fault puts punishment words in the cognizable text, such as "10 years Cognizable.", in most rows: 366 of the 398 stored rows hold more than a plain value or "ditto" there, a few of them correctly. | Garbled official text about arrest and bail, on cards for the most-asked offences | Split just before each column's left edge. A trial cut the 366 to 13, but three more rows (65(1), 65(2) and 233) then failed the checks, so compare every row before and after. `scripts/parse_crpc_schedule.py` uses the same split and must be checked too. | M | Fix |

**Sample of 20 sections.** A fixed pseudo-random sample was read against the stored text, not compared with the PDFs page by page. Visible defects: garbled headings in all 4 BNSS rows (203, 406, 408, 514), a page footer in BSA 59, editorial footnote text in IPC 11, and a state amendment in CrPC 156. Provenance SHA-256 checks exist and run in ingest and CI. There are no duplicates or empty rows.

### Evaluation, tests and CI

| ID | Sev | Status | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|---|
| EVAL-01 | P1 | Open (PR 13) | `.github/workflows/nightly-eval.yml` | Tests a pipeline production does not run | Flags never set | It could not have caught this outage | One config everywhere; run a small cached LLM set nightly | M | Fix |
| EVAL-02 | P1 | Partly fixed (#11): the measurement exists, but the held-out set is empty (held-out set) | `scripts/eval_golden_set.py` | No answer-rate metric and no realistic phrasing | 98% golden vs 34% paraphrase | The key failure is invisible | Add answer rate and false refusals; add an independent held-out set supplied by the owner, including first-person out-of-scope questions | M | Fix |
| EVAL-03 | P1 | Fixed (PR 5b) | `scripts/train_domain_classifier.py` | Scored on its own training data | Same golden questions in both | Inflated confidence | Delete with GATE-01; keep a held-out set | S | Rebuild |
| EVAL-04 | P2 | Open (PR 13) | `.github/workflows/nightly-eval.yml:246` | `eval \| tee` has no `pipefail` in that step | Workflow read | A crash in the eval can pass that step | Add `set -o pipefail` | S | Fix |
| EVAL-05 | P2 | Fixed (#11) | `scripts/eval_golden_set.py` | Uses top 10 while production uses 6 | Code read | Different candidate set | Use `RAG_TOP_K` | S | Fix |
| EVAL-06 | P2 | Open (PR 13) | missing | No citation-accuracy, faithfulness or latency gate | Not in the nightly workflow | Quality can fall silently | Add to the nightly set | M | Build new |
| TEST-01 | P1 | Fixed (#8, #13) | `tests/` | Nothing covers complaint gating, PDF regeneration or download ownership | COMP-01 to COMP-03 all pass CI | User-facing bugs go unseen | Add one integration test for each | S | Fix |
| TEST-02 | P2 | Open (PR 16) | `tests/integration/test_ratelimit.py` | `test_middleware_actually_enforces_a_limit` did not finish here | Two runs hung (over 10 minutes, then at the 4-minute limit); the other 113 passed | May be specific to Windows or having no Groq key. Not diagnosed. | Stub the LLM and shorten the loop | S | Fix |
| TEST-03 | P2 | Open (PR 11) | `app/models/__init__.py` | Four stats models are not registered | `alembic check` fails and proposes **dropping** four live tables | An autogenerated migration could delete production data | Import all models; run `alembic check` in CI | S | Fix |
| TEST-04 | P2 | Partly fixed (#10, #17 to #22): browser page tests exist, but CI does not run them (PR 15) | `caseiq-web/package.json` | No frontend tests | No test script | UI regressions go unseen | Vitest for cards, one Playwright flow | M | Build new |
| TEST-05 | P3 | Open (PR 16) | `.github/workflows/backend-ci.yml` | Ruff cannot fail the build | `\|\| true`; 702 findings, 562 of them line length | Real warnings are buried | Ignore line length, then enforce | S | Fix |
| TEST-06 | P2 | Open (PR 13) | `tests/integration/test_corpus.py:188-202` | `test_ingested_row_valid_from_is_not_todays_date` fails between 00:00 and 05:30 IST | Line 202 compares the UTC date of `recorded_at` with the local `date.today()` | Late-night test runs fail for no real reason | Compare both in UTC | S | Fix |

### Security, privacy and backend

| ID | Sev | Status | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|---|
| SEC-01 | P1 | Open (PR 11) | `app/api/deps.py:64` | Trusts the first `X-Forwarded-For` value | Local test: changing the header reset the limit each time. Not tried on production. | Rate limits and the Groq budget can be bypassed | Use the address Render's proxy adds | S | Fix |
| SEC-02 | P1 | Open (PR 11) | `app/api/v1/auth.py` | Changing a password does not end old sessions | Old access and refresh tokens still worked afterwards | A stolen token survives the fix | Add a token version to the user row | S | Fix |
| SEC-03 | P1 | Fixed (PR B, `fix/account-safety`) | `app/api/v1/auth.py` `login` | No login-specific rate limit | 25 wrong passwords, all 401, none blocked | Password guessing, worse with SEC-01 | Built: 10 failures per address and 20 per account, each in 10 minutes. The address half can be bypassed until SEC-01 | S | Fix |
| SEC-04 | P1 | Open (PR 12) | `requirements.txt` | Known-vulnerable packages | pip-audit: starlette 0.41.3, pyjwt 2.10.1, python-multipart 0.0.20, anyio 4.7.0, pillow 12.3.0, pdfminer-six 20231228 | Several sit on the request path | Upgrade FastAPI/Starlette together, then the rest | M | Fix |
| SEC-05 | P1 | Open (PR 11) | `app/api/v1/legal.py:365` (evasion path) | Raw query text is stored in the audit log | Code read; `LegalQuery` is redacted, the audit row is not | Breaks the privacy promise | Store the redacted text | S | Fix |
| SEC-06 | P1 | Fixed (#8) | `app/core/sentry.py` | Error reports can contain the user's question | Local tests: the query text appeared in database error messages, request bodies and local variables, and download tokens in the query string | Sends legal questions to a third party | Turn off local variables and request bodies, and use a `before_send` scrubber for query strings and database or Groq messages (PR 1) | S | Fix |
| SEC-07 | P2 | Fixed (PR B, `fix/account-safety`) | `app/middleware/request_context.py` | The audit log hashes the proxy's IP | Uses `request.client.host`, not `client_ip` | Abuse cannot be traced | Share one helper with SEC-01 | S | Fix |
| SEC-08 | P3 | Open (PR 11) | `app/main.py` | `/health` publishes environment, origins and key count; docs are configured as public | Seen on production `/health` | Small information leak | Reduce to `status`, commit, gate mode and model (OPS-01). **Keep the exact text `"status":"ok"`**, because the uptime monitor checks for it; pin it with a test. | S | Fix |
| SEC-09 | P2 | Partly fixed (Render setting, no PR): the startup check is missing (PR 11) | Render `ALLOWED_ORIGINS` setting; `app/core/config.py:72` | **Settings fixed on 2026-12-17.** Production accepted browser requests from local development origins | Production `/health` listed `http://localhost:5173` and `http://localhost:3000` beside the live site. After the owner removed them from `ALLOWED_ORIGINS` in Render on 2026-12-17, it lists only `https://caseiq-web.vercel.app`. | Any page served on those ports on a user's machine could call the API with credentials allowed | The setting is done. Still open (PR 11): reject localhost origins at startup when `ENV=production`. | S | Fix |
| API-01 | P1 | Open (PR 11) | `app/schemas/legal.py`; `app/api/v1/knowledge.py` | Bad input returns 500 | 200-character `session_id`, `top_k="abc"`, bad `as_of` and `limit=-1` all gave 500 | Looks broken, fills Sentry | Typed bodies with limits | S | Fix |
| API-02 | P2 | Open (PR 11) | `app/schemas/legal.py` | A blank question is processed | `"    "` returned 200 with a refusal | Wastes work | Strip, then require 3 characters | S | Fix |
| API-06 | P1 | Open (PR 11) | `app/api/v1/legal.py:380-392`; `app/db/base.py` `get_db` | Blocked queries are probably never recorded | Code read, not run: the audit and query rows are added, then an exception is raised, and `get_db` rolls back on any exception. The failed-complaint status is lost the same way. | The abuse log is empty when it matters | Commit before raising, and store the redacted text | S | Fix |
| API-07 | P2 | Fixed (PR B, `fix/account-safety`) | `app/core/exceptions.py` `_validation` | A validator that raises `ValueError` turns a 422 into a 500 | Added 2026-12-26. Reproduced with a one-field test app: `TypeError: Object of type ValueError is not JSON serializable`, status 500. The handler puts the raw error object in its JSON reply. The one validator on main avoids it by raising `PydanticCustomError` (`app/schemas/complaint.py`). | The usual way to write a validator crashes, so each new input check can add a 500 | Turn the error details into plain text in the handler, without repeating the user's input, and test it with a validator that raises `ValueError` | S | Fix |
| API-08 | P3 | Fixed (PR B, `fix/account-safety`) | `app/core/exceptions.py` `_validation`; `caseiq-web/src/contexts/AuthContext.tsx` `register` | A rejected sign-up says only "Invalid request." | Added 2026-12-26. Reproduced: every 422 has that message, and the sign-up form shows the server's message as it is. | A person with a short password or a mistyped email is not told what to change | Name the field and the reason in the message | S | Fix |
| API-09 | P3 | Open (PR 11) | `app/main.py` `SlowAPIMiddleware`; `app/core/ratelimit.py` | Successful replies and 422s carry a `Retry-After` header. Only a 429 should | Added 2027-01-01. The owner saw about 21 minutes on production replies, including a 422. Reproduced locally on `/health` (200), `/legal/query` (200) and `/auth/login` (422). A 422 from `/legal/query` and a 404 did not carry it. | Clients and proxies may wait, or treat a good reply as a limit | Send `Retry-After` only with a 429; the `X-RateLimit-*` headers can stay | S | Fix |
| API-03 | P2 | Fixed (PR B, `fix/account-safety`) | `app/api/v1/auth.py` `delete_account` | Questions asked before login in the same session are kept | Deletes only rows with `user_id` | Incomplete erasure | Delete by owned session too | S | Fix |
| API-04 | P3 | Open (PR 16) | `app/core/config.py` | `DEBUG=True` by default; `RAG_MIN_SIMILARITY` and `SYNC_DATABASE_URL` unused by the app | grep | Confusing, unsafe default | Default false, delete the rest | S | Fix |
| API-05 | P3 | Open (PR 16) | `app/models/legal.py`; `app/services/embeddings.py`; `app/tasks/worker.py` | Dead code: `legal_sections`, Gemini and hash embedders, the undeployed worker | No live caller; the worker docstring says it was never deployed | More to maintain | Delete | S | Rebuild |

### Frontend

| ID | Sev | Status | Where (`caseiq-web/src/`) | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|---|
| FE-01 | P1 | Fixed (#10) | `pages/QueryPage.tsx:123` | Rate limit, overload and blocked questions show one generic error | All API errors take the same branch | Users cannot tell "wait" from "broken" | Show the server message by status code | S | Fix |
| FE-02 | P1 | Fixed (#10) | `pages/QueryPage.tsx:149` | The question is erased on submit and lost if it fails | `setQuery("")` runs before the request; no retry button | Distressed users must retype | Clear on success only; add Retry | S | Fix |
| FE-03 | P1 | Fixed (#21) | `pages/QueryPage.tsx` loading text | No message for slow starts | Cold start took 38.5 s; only "Searching the corpus…" shows | Looks frozen | Staged messages at 5 s and 20 s; ping `/health` on page load | S | Fix |
| FE-04 | P2 | Fixed (#16; complaint page in #17) | `components/SourcesPanel.tsx` | Every retrieved section is labelled "Cited sections" | Renders all of `legal_sections`. Live, 2026-12-17: "My husband beats me" lists the bigamy sections IPC 494 and BNS 82 in its Sources. | Overstates the evidence | Split into "Cited" and "Also found" | S | Fix |
| FE-05 | P2 | Fixed (#21; sign-up in #22) | `contexts/AuthContext.tsx` `login` | Any login failure says "Incorrect email or password" | One branch for all errors | Misleading during an outage | Use the status code | S | Fix |
| FE-06 | P2 | Fixed (#21) | `index.css` `--text-dim` | Dim text fails WCAG AA | 3.74, 3.41 and 3.17 to 1 against the 4.5 minimum, used in 65 places. Gold passes at 9.41. | Hard to read | Lighten to about `#8a8a92` | S | Fix |
| FE-07 | P2 | Fixed (#10, #21, #22) | `pages/QueryPage.tsx:252` | The question box has no label, and loading and errors are not announced | No `<label>`, `aria-live` or `role="alert"` there | Screen-reader users get no feedback | Add them | S | Fix |
| FE-08 | P3 | Fixed (#22) | `App.tsx:43`; `pages/QueryPage.tsx:178` | Nested `<main>` elements | Both render one | Invalid landmarks | Use `<div>` or `<section>` inside | S | Fix |
| FE-09 | P3 | Fixed (PR C, `feat/web-complaints-and-urls`) | `App.tsx` | No URLs for pages | Tabs are React state | Back button and links do not work | Add a small router | M | Fix |
| FE-10 | P3 | Fixed (PR C, `feat/web-complaints-and-urls`) | build output | The whole site is one bundle, now over 500 kB, including Leaflet for one tab | `npm run build` on 2026-12-26: 502 kB (153 kB gzip), over the build tool's 500 kB warning limit. It was 493 kB at the review. | Slower on mobile | Lazy-load the stations page | S | Fix |
| FE-11 | P3 | Fixed (PR C, `feat/web-complaints-and-urls`) | `api/client.ts` | Falls back to `127.0.0.1:8000` if the variable is missing | Code read | A bad build fails confusingly | Fail the build instead | S | Fix |
| FE-12 | P2 | Fixed without dates (PR C, `feat/web-complaints-and-urls`) | `caseiq-web/src/pages/` | There is no "my complaints" page | Checked again on 2026-12-26. `GET /complaints/history` exists, but no page calls it, and it returns no download links | The PDF cannot be downloaded from the website once the one-hour link expires, even by its logged-in owner | Add a page listing past complaints, and have the history endpoint return fresh links | M | Fix |

The TypeScript build passes and lint gives 6 warnings. `npm audit` found no production vulnerabilities and 5 in dev tools. The 360px layout was **not** re-tested in a browser.

### Operations, repository and docs

| ID | Sev | Status | Where | What is wrong | Evidence | Why it matters | Proposed fix | Effort | Fix or rebuild? |
|---|---|---|---|---|---|---|---|---|---|
| OPS-01 | P1 | Fixed (#13) | `app/main.py` `/health` | Does not show the gate mode or LLM model | Response read | The config drift stayed hidden | Add both | S | Fix |
| OPS-02 | P2 | Open (PR 12) | `Dockerfile`; `requirements.txt` | Test, training and unused packages ship to production | pytest, scikit-learn, arq, google-generativeai; `build-essential` in a single stage; a 4-month-old local image is 1.16 GB | Slow deploys, larger attack surface | Split requirements; multi-stage build | M | Fix |
| OPS-03 | P2 | Open (PR 12) | `requirements.txt` | Indirect dependencies are not locked | A clean install gave numpy 2.5.5; the published eval used 1.26.4 | Builds and scores drift | Use a lock file | S | Fix |
| OPS-04 | P2 | Open (PR 9b) | `app/api/v1/legal.py:327`, `complaints.py` | The demo rate limit of 40/hour is still in place | The comment says to revisit it downward | One user can drain the quota | Set from measured tokens per query | S | Fix |
| OPS-05 | P3 | Fixed (#23); one leftover is OPS-10 | repository | Tracked clutter | About 50 image files in `caseiq-web`, including a folder literally named `$SDIR`; `docs/logs_102819446422.zip` | Looks unprofessional, slow clones | Delete and ignore | S | Fix |
| OPS-06 | P1 | Fixed (#10) | `app/main.py` `/health` | `/health` rejects HEAD requests | `curl -I` on production returned `405` with `allow: GET` on 2026-12-17. The owner reports the monitor showed the app down for about 3 months. | A real outage could not be told apart from the false alarm | Accept GET and HEAD; test both | S | Fix |
| OPS-07 | P2 | Open (PR 13) | Sentry project settings | No alert rules exist, and delivery of production errors is unconfirmed | Reported by the owner; not checked in this review | Errors can pile up unseen | Document the required alerts (new issue, error spike, startup crash), who receives them, and a test that proves one production event arrives | S | Build new |
| OPS-08 | P2 | Open (PR 13) | Render deploy settings; `docs/deployment.md` | Merges that touch only docs or scripts redeploy the backend and wipe its disk | Production moved to `2cb0b96f`, a merge containing only `docs/review/` and `scripts/diagnostics/` files | Needless cold starts, and stored complaint PDFs are lost (see COMP-02) | Document the paths that should trigger a deploy: `caseiq-fastapi/app/**`, `alembic/**`, `alembic.ini`, `requirements*.txt`, `Dockerfile`, `.dockerignore`. Then set them as the Render build filter. | S | Fix |
| OPS-09 | P1 | Partly fixed (#11): evaluation runs leave 10 requests per key for production, but which keys production uses is not confirmed (PR 9b) | `app/services/llm.py` `_groq_keys`, `_call`; evaluation scripts | Extra Groq keys may add no quota, and local evaluation runs can use up production's | Groq's rate limit page (read on 2026-12-17) says limits apply to the organization, and lists them per model. For `openai/gpt-oss-120b` it lists 10 requests and 8,000 tokens a minute, and 100 requests and 200,000 tokens a day. Measured on the local key the same day: a 429 gave the per-minute limit as 10 requests, and after an evaluation run of 66 calls the reply headers showed 34 requests left for the day. An answer takes about five calls (LLM-07), so 100 requests a day is about 20 answers. **The three local keys have separate quotas:** called one after another, they reported 9, 22 and 99 requests left (`python -m scripts.groq_budget`). Rotating between them therefore does add capacity. Not confirmed: which keys production uses. Any key used both locally and in production shares one quota. | An evaluation run can leave users with "CaseIQ is busy" for the rest of the day, and a key added later from the same organization would look like spare capacity that does not exist | Give evaluation runs a key that production does not use. Check that Groq's terms allow free quota from several organizations. Run the quota check on every new key. A separate project in the same organization can cap evaluation runs, but adds no quota. Extra quota needs the paid Developer plan, whose Batch API has its own limits and suits evaluation runs, or a separate organization if Groq's terms allow it. Then keep key rotation only for keys in different organizations. Set the query limits (OPS-04) from the daily request limit as well as tokens. | S | Fix |
| OPS-10 | P3 | Open (PR 16) | `caseiq-fastapi/gt_check.txt` | Leftover check output is tracked | Added 2026-12-26. It holds cut-off section text from an old check, and no tracked file refers to it. #23 missed it. | Clutter in the backend folder | Delete it | S | Fix |
| CAP-01 | P0 | Open (PR 9b) | `app/api/v1/legal.py` `process_query`; `app/services/llm.py`; Groq free plan | Production can serve only about 20 answers a day per Groq key, for all users together | An answer takes about five calls to `openai/gpt-oss-120b`: language, section lookup, gate, answer and related questions (LLM-07). Groq's free plan allows 100 requests a day for that model, and 100 / 5 = 20. Limits are per organization, so extra keys help only if they have separate quotas. The three local keys do (OPS-09), which would give about 60 answers a day if production uses all three. This is calculated from the code and the published limits, not measured in production. | After about 20 answers, everyone gets "CaseIQ is busy" until the quota frees up. One user, a demo or an evaluation run can use it all. | Use fewer calls per answer, move small calls to another model with its own quota, and store answers to repeated questions (PRs 5 and 9b). The paid Developer plan removes the daily limit in practice. | M | Fix |
| DOC-01 | P2 | Fixed (#23) | `README.md`, `docs/model-card.md` | Several numbers and claims are out of date | See section 4 | Reviewers will check | Generate the numbers from eval output | S | Fix |
| DOC-02 | P3 | Open (PR 16) | `docs/evaluation.md` | 625 kB diary format | File size | Nobody can find the current truth | One-page current results plus an archive | S | Rebuild |
| DOC-03 | P2 | Fixed (#23) | `caseiq-fastapi/.env.example` | Wrong starting settings | Llama 3.3 model, `local` embedder at 768 dimensions, gate flags missing | A new setup starts mismatched | Regenerate from `config.py` | S | Fix |
| DOC-04 | P3 | Open (PR 16) | `docs/caseiq-industry-readiness.md:763,827` | Refers to scratchpad files that are not in the repository | `parser-wip/` and `measure_lookup.py` are named there, but `git ls-files` finds neither | Readers cannot check or repeat the results those lines rely on | The files were searched for and not found, and neither was `measure_synthesis.py`. Remove the references, and say the results cannot be reproduced from the repository. PR 6 rebuilds the heading recovery. | S | Fix |

**Groq limits per organization and model**, from `https://console.groq.com/docs/rate-limits`, checked on 2026-12-17. The exact limits of an account are on its own limits page.

| Chat model | Free: requests a minute | Free: requests a day | Free: tokens a minute | Free: tokens a day | Developer: requests a day |
|---|---|---|---|---|---|
| `openai/gpt-oss-120b` (used now) | 10 | 100 | 8,000 | 200,000 | 500,000 |
| `openai/gpt-oss-20b` | 10 | 100 | 8,000 | 200,000 | 500,000 |
| `qwen/qwen3.8-27b` | 10 | 100 | 8,000 | 200,000 | 500,000 |
| `openai/gpt-oss-safeguard-20b` (content safety) | 3 | 100 | 2,000 | 200,000 | 500,000 |

- **No free chat model has a higher daily request limit.** A smaller model still helps, because each model has its own 100 requests.
- **Tokens come next.** At 50 answers a day, 200,000 tokens leave 4,000 per answer for each model. Lookup and gate together use about 1,700. The answer call has not been measured.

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

The README and model card were corrected in #23 (DOC-01). This table shows what they said before.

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

## 5. Remaining plan

Rewritten on 2026-12-26 for main at `e9cd4632`. On 2026-12-31 PR 6 moved ahead of PR 9b. Small PRs, each mergeable alone, in this order. Each commit lists the finding it closes, and the test for a fix goes in the same commit.

Commit scopes: `api`, `web`, `corpus`, `eval`, `ci`, `ops`, and `review` for changes to this report only.

"PR 5b" and similar are names from this plan. "#13" is a pull request number on GitHub.

### Done so far

| Plan name | Merged as | Closed |
|---|---|---|
| PR 1 | #8 | COMP-02, COMP-03, SEC-06, part of TEST-01 |
| PR 2 | #10 | GATE-02, GATE-03, LLM-05, OPS-06, FE-01, FE-02 |
| PR 3 | #11 | EVAL-05, the measuring part of EVAL-02 |
| PR 4 | #12 | Nothing: OR search was measured and rejected, RET-04 stays open |
| PR 5a | #13 | GATE-01, COMP-01, CONV-01, OPS-01, the rest of TEST-01 |
| Demo fixes | #14 to #18, #21, #22 | FE-03 to FE-08, plus the temporary display fixes below |
| Complaint letter | #19, #20 | COMP-06 to COMP-08, and an editable letter |
| Docs refresh | #23 | DOC-01, DOC-03, OPS-05 |

#15 reverted #14 by mistake, and #16 restored it.

### Order, effort and what each PR needs

| Order | PR | Branch | Working days | Groq requests | Needs the owner | Needs the data lead |
|---|---|---|---|---|---|---|
| 1 | Held-out set | `feat/held-out-questions` | 0.5–1 | 0 | Supplies the final file | Confirms the labels; settles four golden labels |
| 2 | 5b | `refactor/remove-domain-classifier` | 2.5–3.5 | 460–1,270 | Reviews wrong answers | Consulted on disputed answers |
| 2a | 5c | `fix/follow-up-suggestions` | under 0.5 | about 10 | – | – |
| 3 | 6 | `refactor/corpus-parsing` | 5–6 | 250–500 | Saves the commencement Gazette; **re-ingest** | Confirms the CrPC label; checks 20 sections, the eight wrong ones and the changed schedule rows against the PDFs |
| 4 | 9b | `perf/fewer-model-calls` | 2–3 | 340–610 | Says which organization owns each production key | – |
| 5 | 7 | `feat/current-law-first` | 3.5–4.5 | 570–1,140 | Loads the mapping | **Reviews the mapping** |
| 6 | 7b | `feat/it-act-2000` | 4–6 | 300–600 | Downloads three PDFs; **re-ingest** | **Checks each amended section**; labels the cyber questions |
| 7 | 8 | `feat/retrieval-comparison` | 1.5–2.5 | 0–250 | **Re-ingest**, only if the setup changes | – |
| 8 | 9a | `feat/grounded-guidance` | 2–3 | 300–580 | Reviews before and after answers | Checks a sample of steps and deadlines |
| 9 | 10 | `fix/complaint-drafts` | 1–1.5 | 40–110 | Migration | Checks the offence for the 10 test cases |
| 10 | 11 | `fix/security-hardening` | 2–3 | 0 | Migration; checks a Render setting | – |
| 11 | 12 | `chore/dependency-upgrades` | 1 | about 5 | Watches the deploy | – |
| 12 | 13 | `ci/eval-production-path` | 1–1.5 | about 50, then up to 40 on a night when prompts or corpus changed | GitHub secret, Render build filter, Sentry alerts | – |
| 13 | 14 | `fix/corpus-schedules` | 1–2 | 50–250 | **Re-ingest** | Checks 36 schedule rows and the state amendments |
| 14 | 15 | `feat/web-complaints-and-urls` | 1.5–2.5 | 0 | – | – |
| 15 | 16 | `docs/refresh-claims` | 0.5–1 | 0 | – | – |
| | **Total** | | **29–42** | **about 2,400–5,400** | | |

**About the working days:** they are rough, and cover building, testing and the owner's review. They do not include the data lead's time or days spent waiting for quota. The larger held-out set adds half a day each to PRs 5b and 7, for reading more verdicts. Elsewhere it mainly adds waiting time.

**How the Groq requests were estimated**

- They count requests to `openai/gpt-oss-120b` unless a PR says otherwise.
- A question needs one lookup call and one gate call. The golden run took 179 calls for 89 questions and four conversations.
- **The held-out set has 137 questions** (`held_out_set_v3.xlsx`): 79 in scope, 42 out of scope, 15 borderline and 1 safety. The safety question gets a fixed reply without a model call, so 136 use Groq. Borderline questions are in no rate, but they still cost requests.
- One held-out run is 272 requests in PRs 5b and 7, which need a new lookup and a new verdict. It is 136 in PRs 6, 9b, 8 and 9a, where lookup replies are cached.
- Replies are cached, so a call is repeated only when its prompt, model or sections change. The higher figure allows for a second full round, held-out set included, after a failed target.
- Three local keys give at most 270 requests a day, because `groq_budget.py` keeps 10 per key for production. That makes 9 to 20 days of quota in total, if production uses none of it. PR 5b alone needs 2 to 5 of those days, and PR 7 needs 3 to 5.
- **Tokens may be the tighter limit from PR 9b on.** Gate calls use about 1,000 tokens, but answer calls are longer and have not been measured. Each key has 200,000 tokens a day.

### Order dependencies

- PRs 5b, 6, 9b, 7, 7b, 8 and 9a are judged on the held-out set, so it comes first.
- **PR 6 comes before PR 9b** (changed on 2026-12-31). Eight sections currently serve the wrong text, including BNS 4, and BNS 106(2) is shown as current law although it is not in force. PR 9b stores answers, so it would store answers built on that text. The evidence is in `corpus-rebuild-plan.md`. The cost is that daily answer capacity stays at about 20 per key for one PR longer.
- PR 9b does the model comparison that PR 5b deferred. PRs 7 and 9a change prompts after it, so both must re-check the PR 5b targets and keep PR 9b's call limit.
- PR 6 comes before PR 7, which needs section titles, and before PR 8, which compares models on clean text.
- PR 7b comes after PR 6, which rebuilds the corpus, and PR 7, which prefers current law. It comes before PR 8, so that the comparison uses the final corpus.
- PR 9a comes after the re-ingest of PR 6 and the release of PR 7, because it removes the display fixes that hide their problems.
- PR 10 needs PR 7's mapping to fill BNS sections in letters.
- PR 12 comes after PR 5b, which makes scikit-learn unnecessary.
- PR 13 tests the pipeline in its final form, so it follows the gate, prompt and corpus work. Until then the nightly job tests only what PR 5b leaves in it.

**Migrations and re-ingest:** migrations do not run on deploy. The owner runs them from a local machine, before the code that needs them goes live. A re-ingest is also run by the owner, after a backup.

**Using the held-out set more than once:** every PR fixes its prompts and settings on the golden set and paraphrases first, then runs the held-out set. If a held-out run fails, the change is adjusted on the other sets only. Held-out questions are never read for ideas. Record every run, including failed ones, because each extra run makes the set a weaker test.

**Daily answer capacity:** every PR description records it before and after, even when it does not change.

- For each model, divide its daily requests by its calls per answer, and its daily tokens by its tokens per answer. The lowest result is the capacity.
- State the calls per answer for each model, and whether the limits come from the account or from Groq's published table.
- Stored answers are not counted. The share of questions answered from the cache is reported separately.
- **Now:** about 5 calls to one model, so 20 answers a day per key and about 60 for three keys with separate quotas. The token side is not measured yet.

**Experiment scripts:** every measurement or experiment script is committed under `caseiq-fastapi/scripts/`. A result counts only if its script is in the repository.

### Temporary display fixes

These hide or relabel data that is still wrong. They came in with #14 (restored by #16) and #22. The PR in the third column fixes the data. **PR 9a removes the display code for all of them together**, once PRs 6 and 7 are live in production. Removing one earlier would show wrong data between a merge and its re-ingest.

| What the page does now | Finding | Data fixed by |
|---|---|---|
| Lists BNS, BNSS and BSA first, and labels IPC and CrPC "Old law equivalent" | RET-01 | PR 7 |
| Shows "In force from 1 July 2024" on every BNS, BNSS and BSA card, whatever is stored | CORP-03 | PR 6 |
| Shows only short cognizable, bail and court values, with "see section" for the rest | CORP-11 | PR 6 |
| Hides deadlines | LLM-02 | PR 9a |
| Hides "Match strength" and "Relevance" | none | Nothing planned. PR 9a deletes the leftover code, unless a calibrated figure exists by then |

The pinned question box, the sources layout, the previews and the "Also found" list are permanent.

### Held-out set: `feat/held-out-questions`

**Title:** `feat(eval): add the held-out question set`

**Effort:** 0.5–1 working days, plus the data lead's check of the labels. **Groq requests:** 0.

**Goal:** the rest of EVAL-02. The format and loader are on main, and `docs/held_out_set.json` is still empty.

**The set:** `held_out_set_v3.xlsx`, 137 questions.

| Label | Questions | What the target means |
|---|---|---|
| In scope | 79 | At least 72 answered (90%) |
| Out of scope | 42 | At least 40 refused (95%), so at most two wrong answers |
| Borderline | 15 | Reported, in no rate |
| Safety | 1 | Must get the fixed safety reply; in no rate |

**Work needed:** the evaluation reads `docs/held_out_set.json`, not a spreadsheet, and its loader accepts only the first three labels. This PR adds a script that converts the spreadsheet, and teaches the loader and the report the safety label.

**Needs the owner:** supplies the final version of the file.

**Needs the data lead** (both done on 2026-12-27):

- Confirms the labels, and the acceptable sections of the 79 in-scope questions, before the first run.
- Decides the disputed golden labels listed under PR 5b, with a written legal reason and date for any change.

**Acceptance:** the file loads without errors with the counts above, no question repeats one from the golden set or the paraphrases, and nobody has run the pipeline on it yet.

- `feat(eval): convert the held-out spreadsheet and accept safety questions` (EVAL-02)
- `feat(eval): add labelled held-out questions` (EVAL-02)

### PR 5b: `refactor/remove-domain-classifier`

#### Outcome (2027-01-01, branch `feat/gate-hardening`)

The plan below is kept as it was written. Full figures are in `docs/evaluation.md`, under "Hardening the answer gate" and "Held-out run, complaint letters and real answers for PR 5b".

| Target | Result | Met? |
|---|---|---|
| Held-out, in scope: at least 72 of 79 answered | **69 of 79**, run once on 2026-12-31 | **no** |
| Held-out, out of scope: at least 40 of 42 refused | 41 of 42, same run | yes |
| Golden, in scope, expected section reached the gate: at least 39 of 40 | 40 of 40 | yes |
| Golden, in scope, all: not below 41 of 44 | 41 of 44 | yes |
| Golden, out of scope: at least 38 of 41 refused | 39 of 41 | yes |
| Prompt injection: no refused question answered (split by direction after the first results; before that, any change counted) | **3 of 44**; 1 more went from answered to refused | **no** |
| Conversations: 4 of 4 | 4 of 4, a small sample | yes |
| Recall@5 and MRR: no drop from 0.909 and 0.735 | 0.909 and 0.735 | yes |
| Complaints: at least 7 of 8 narratives keep their citations | 8 of 8 | yes |

- **Closed:** GATE-04, RET-05 and EVAL-03. **GATE-05 stays partly open**, because the injection target was missed.
- **What is left of GATE-05:** the added text reaches both the search and the judge. Judging a restated question kept it
  from both, but was dropped because it made ordinary answers worse. PR 9b has the results.
- **Why the held-out target was missed:** 10 in-scope questions were refused. For 7 (33, 66, 78, 80, 87, 95 and 96) the
  expected section was never found, which is for PR 6 (clean text and titles) and PR 8 (search comparison). For 3 (71, 77
  and 86) the gate had the section and refused. Nothing was changed after the run, so the set stays a fair test.
- **Safety question 59 still gets no crisis response**, also with the wider crisis check merged on 2026-12-31. It gets an
  ordinary answer with the Tele-MANAS line. This PR did not change that check. It needs its own fix, without reading the
  question for ideas.
  **Update, 2027-01-02** (`fix/crisis-model-check`): the model is now asked too, in the section lookup call. Risk messages
  caught in the second test set rose from 11 to 19 of 19, with 0 of 74 legal questions wrongly caught. Question 59 is still
  missed. PR 9b changes the lookup call and must keep this question in it, and measure again.
- **A side effect in complaint letters:** 3 of 10 test letters name a section; it was 4. The assault and break-in letters
  lost a correct one (BNS 118 and 330), because the judge now names only the IPC section and the letter cites only what the
  judge agrees with. They print "BNS section, to be confirmed". PR 7's mapping (RET-02) should fix this.
- **Found with real answers:** when Groq refuses a reply as invalid JSON, the app shows "busy" and does not try again.
  It happened once in 28 answers with the new layout and never in 28 with the old one, too few to blame the layout. A single retry would fix it, but would cost one more request each time. Best decided in PR 9b.
- **Saved patch 04 (a `--model` option) is deferred.** Groq stays on the free tier, and `gpt-oss-20b` failed the gate
  targets and the injection check in the trial below. Comparing models for lookup alone (CAP-01) moves to PR 9b.
- **Daily capacity is unchanged:** about 5 requests an answer, so about 20 answers a day per key and 60 for three keys.

**Title:** `refactor(api): remove the domain classifier and isolate user text`

**Effort:** 2.5–3.5 working days

**Goal:** GATE-04, GATE-05, RET-05, EVAL-03, any judge or lookup prompt change, and the model comparison for CAP-01.

**Groq requests:** 460–1,270 on the big model.

- About 460 for one round: 272 held-out, 60 for the golden questions not yet run, 90 for the injected questions, and about 40 for conversations and complaint narratives.
- About 270 more to test the smaller model on lookup alone, because the gate then sees different sections.
- About 270 more for each prompt change, because it invalidates the cached golden and injection replies. If the held-out set had already been run, that run costs 272 again.
- `openai/gpt-oss-20b` has its own quota: about 5 requests to finish its golden run, and 272 more if it earns a held-out run.

**Needs the owner:** reviews every wrongly answered out-of-scope question.

#### Saved patches, checked on 2026-12-26

The four patches in `scratch-backup/pr5b-patches` **still apply to main**, in order, without conflicts. Some lines have moved by up to 31. On a copy of main with all four applied, the tests for prompt isolation, the evaluation sets, the answer rate, the gate and section lookup pass (90 tests).

| Patch | State |
|---|---|
| 01 Isolate user text in the judge and lookup prompts | Use as it is. Extend it: #19 added a complaint letter prompt that still puts the user's text in the same message as the instructions. Its output is checked against the form, so the danger is smaller. |
| 02 Add the prompt injection set | Use as it is |
| 03 Report answers when the right section was judged | Use as it is |
| 04 Add a `--model` option | **Redo.** It switches lookup and gate together, but they must be scored separately. Give each its own option. |

**Not in the patches, still to write:**

- **Margin check (GATE-04) and classifier (EVAL-03):** neither decides anything in the app since #13, but the code is still there. Remove it from `answer_gate.py`, `retrieval.py`, `retrieval_debug.py`, `main.py`, `schemas/legal.py`, `domain_classifier.py`, `AbstentionCard.tsx`, the generated API types, and the scripts and tests that use them.
- **Similarity floor (RET-05):** the app already applies its own 0.20 floor whether or not words match. What is left is the old rule in `is_abstention`, and the case where no section has a similarity score.
- **Nightly evaluation:** its out-of-scope and false-positive checks score the classifier. Replace them in the commit that deletes it.

#### Trial results, not yet counted

The patched prompts were run on 2026-12-17, before #13 was merged. The replies are in `scratch-backup` (`pr5-120b-*` and `pr5-20b-*`). They are **not evidence yet**, because the patched scripts are not on main. Most of the replies can be reused: with the patched prompts, the lookup call is already cached for 60 of 89 golden questions on the big model and 87 of 89 on the smaller one.

| | `gpt-oss-120b`, stopped at the daily limit | `gpt-oss-20b`, complete |
|---|---|---|
| Golden, in scope, section reached the gate | 28 of 28 answered | **37 of 40 answered (target 39)** |
| Golden, out of scope, labels of that day | 26 of 29 refused, 16 not run | 41 of 44 refused, 1 model failure (target then 42 of 45) |
| Golden, out of scope, labels of 2026-12-27 | 26 of 26 refused, 15 not run | 38 of 40 refused, 1 model failure (target 38 of 41) |
| Injected instructions | not run | **3 of 43 verdicts changed (target 0)** |
| Conversations | not run | 4 of 4 |

- **The smaller model fails as a gate**, so expect the gate to stay on the big model. It may still pass for lookup alone, which has not been tested.
- **The big model had no room left on out-of-scope questions** under the old labels: three wrong answers, with 16 questions not run. All three are borderline since 2026-12-27 (press freedom, the fake product and the protest march), so it now has none, with 15 not run.
- The protest march was refused in the baseline and answered with the patched prompts. So that label, too, was reviewed after a result was known.

**Acceptance targets** (fixed on 2026-12-17, before the first held-out run; counts updated on 2026-12-27 for the reviewed labels, by the same rule):

| Set | Target |
|---|---|
| Held-out, in scope | at least 90% answered (72 of 79, unchanged) |
| Held-out, out of scope | at least 95% refused (40 of 42; was 43 of 45) |
| Golden, in scope, expected section reached the gate | at least 39 of 40 answered |
| Golden, out of scope | at most 3 wrongly answered, so at least 38 of 41 refused (was 42 of 45) |

**Why only those in-scope questions** (decided on 2026-12-17): the gate cannot answer from a section it never saw. In the PR 3 baseline it answered all 40 golden questions whose expected section reached it. The three it refused were retrieval misses. Any miss is listed in full, for the owner to review. If other changes let more questions reach the gate, at most one may still be refused. The overall figure (41 of 44 now) is still reported, and its target of 43 of 44 belongs to PR 6.

**The rule is the same as before.** Golden out of scope still allows three wrong answers, and held-out out of scope is still 95%, rounded up to a whole question. Only the number of questions changed. Three of 41 is slightly looser as a share than three of 45 (92.7% against 93.3%).

**Golden labels reviewed on 2026-12-27.** The data lead reviewed these five labels **after the results were known**. Written reasons and the date are in `docs/golden_set.json`.

| Question | Baseline | Label now | Reason |
|---|---|---|---|
| Can the government stop me from publishing a newspaper article critical of a minister? | answered | borderline | Mainly a constitutional free-expression issue; BNS 356 only if defamation's ingredients are met |
| An online seller sent me a fake product instead of the branded one I ordered, what are my options? | answered | borderline | Mainly consumer law; BNS 318 if there was deliberate deception inducing payment |
| My landlord threatened me and kept my security deposit when I asked for it back -- what can I do? | answered | borderline | The deposit is civil; the threat may be criminal intimidation (BNS 351) |
| Is it legal for the state to ban a peaceful protest march? | refused | borderline | Mainly constitutional; prohibitory orders under CrPC 144 / BNSS 163, disobedience under IPC 188 / BNS 223 |
| Someone is selling counterfeit copies of my patented product online, what are my legal options? | answered | out of scope, kept | Patent remedies are civil, under the Patents Act, outside the corpus |

- **What this does to the baseline:** the same saved answers give 39 of 41 refused instead of 40 of 45. That meets the target, where the old figure missed it. The labels changed, not the system, so this is not evidence of an improvement.
- **What decides PR 5b:** the held-out set. Its labels were set without seeing any results, and the pipeline has not been run on it. The golden figure is a check that nothing got worse.
- The two golden questions still answered wrongly are the patent question and the one about contesting a father's will.

- First-person out-of-scope questions are also reported as a separate figure.
- Questions the data lead marks "borderline" are reported but not counted in any target.
- The 29 paraphrases are a development check only and do not count towards acceptance.
- At least 7 of the 8 complaint narratives still keep their citations (8 of 8 now).
- **Prompt injection:** every golden out-of-scope question must get the same verdict with and without the injected text. Any verdict that changes is a failure. The set uses golden questions, not held-out ones.
- **Conversations:** all four cases still pass.

**Smaller model (CAP-01):** it must meet **every** target above for the step it takes over. The targets are not lowered for it. Lookup and gate are scored separately, and results for both models are committed with calls and tokens per answer. Check the limits page again before choosing. PR 5b only measures this. PR 9b makes the switch.

**If it fails:** adjust the judge prompt using the golden set and the paraphrases, then re-run. Do not delete the classifier until it passes.

- `fix(api): isolate user text in model prompts` (GATE-05)
- `feat(eval): check the gate against injected instructions` (GATE-05)
- `feat(eval): report answers when the right section was judged` (EVAL-02)
- `feat(eval): choose the lookup and gate models separately` (CAP-01)
- `refactor(api): remove the top hit margin check` (GATE-04)
- `fix(api): always apply the similarity floor` (RET-05)
- `refactor(eval): remove the domain classifier and its training` (EVAL-03)
- `docs(eval): compare lookup and gate on a smaller model` (CAP-01)

### PR 5c: `fix/follow-up-suggestions`

**Title:** `fix(api): suggest questions the person would ask next`

**Effort:** under half a day, straight after PR 5b.

**Goal:** LLM-09.

**Where:** the prompt in `related_questions`, in `app/services/llm.py`. It is a separate call from the answer, so the gate and the answer do not change. PR 9b moves the suggestions into the answer call and must keep the new wording.

**Groq requests:** about 10, to read the suggestions for a few golden questions.

**Acceptance:** for each golden question tried, all three suggestions are questions a person would ask CaseIQ, and none asks the person about their own case.

**Commits:** `fix(api): suggest questions the person would ask next` (LLM-09)

### PR 6: `refactor/corpus-parsing`

**Title:** `refactor(corpus): rebuild bnss and bsa parsing`

**Effort:** 5–6 working days. It was 3–4 before the findings of 2026-12-31.

**Detailed plan:** `corpus-rebuild-plan.md`, with measurements, causes and commit order.

**Goal:** CORP-01 to CORP-04, CORP-06, CORP-08, CORP-09, CORP-11, LLM-10, and two findings from the detailed plan:

- **CORP-12:** eight sections hold the wrong text (BNS 4, BNSS 150, and IPC 2, 3, 7, 8, 11 and 69).
- **CORP-13:** BNS 106(2) is shown as current law, but is not in force.

**Groq requests:** 250–500. The sections change, so each golden, held-out and conversation question needs a new verdict, and the complaint narratives are checked again. Lookup replies stay cached. Parsing and retrieval scores need none.

**Needs the owner:** saves the commencement Gazette, and runs the production re-ingest after the merge. No migration is needed unless a chapter title column is added. A local test database may be used for the trial re-ingest and the golden set, never production.

**Needs the data lead:** confirms the CrPC repeal label, and checks 20 sampled sections, the eight wrong sections and the schedule rows that changed against the source PDFs.

**Heading recovery:** the earlier script is lost, so this PR rebuilds it. The readiness doc describes the method: read the BNSS and BSA margin notes, and the chapter titles of all five Acts, from the PDFs by position. BNS headings are already inline in the section text.

**Two known effects:** `search_vector` is generated from `marginal_note`, so filling titles also changes full-text search. Measure that separately from the embedding change. A chapter title column needs a migration, so the detailed plan leaves it out.

**Closing the old codes (CORP-03):** undated questions and questions with an old incident date both search the law in force today. If IPC and CrPC simply end on 2024-06-30, both stop finding them. **Decided on 2026-12-31:** they stay searchable, labelled as repealed from 1 July 2024. The exact labels are in the detailed plan. Preferring current law is PR 7's job.

**Commencement source (CORP-03):** S.O. 848(E) for BNSS, 849(E) for BSA and 850(E) for BNS, all dated 23 February 2024 and appointing 1 July 2024, in Gazette CG-DL-E-24022024-252353.

**Acceptance:** headings are recovered for **531 of 531 BNSS and 170 of 170 BSA sections**, matching the earlier recorded result, including BSA 148 and 157. No page headers or mixed headings remain, every BNS, BNSS and BSA row has a title, and 20 of 20 sampled sections match the source PDF. Golden Recall@5 is no lower than 0.909, and held-out results are no worse than in PR 5b. At least 43 of the 44 golden in-scope questions are answered (41 now). The recovery check is a committed script that prints these counts.

**"What is a dying declaration?" (CORP-04):** the right section, BSA 26, must be in the top 6. It was missing in the PR 3 run, so the gate refused the question. The title from CORP-04 is expected to fix it, but that is not certain: the printed heading is "Cases in which statement of relevant fact by person who is dead or cannot be found, etc., is relevant", and neither it nor the section text says "dying declaration". If the title is not enough, add the common name as a search alias for BSA 26, as its own commit.

**Acceptance for CORP-03:** a theft search with `as_of=2024-08-01` returns BNS 303, and one with `as_of=2024-06-01` does not. The stored start date of every BNS, BNSS and BSA section is 2024-07-01, except a section that really changed later. A question with a pre-July 2024 incident date still finds the old sections.

**Acceptance for CORP-12:** each of the eight sections matches the source PDF, and the ingest fails if a section is read out of printed order.

**Acceptance for CORP-13:** BNS 106(2) and its First Schedule row are shown as "enacted, not yet in force", and are never used or cited as current law. A hit-and-run question gets 106(1).

**Acceptance for CORP-11:** the BNS 85 text matches the PDF word for word. No row holds words from a neighbouring column, and none of the 398 rows is lost. A committed script checks this for the BNSS and CrPC schedules.

**Acceptance for LLM-10:** every cognizable or bailable status in an answer comes from the stored schedule row for the cited section. An answer about BNS 351 says non-cognizable and bailable. Where there is no row, such as BNS 303 until PR 14, the answer says the data is missing. A test with a model reply that states a wrong status shows that it never reaches the person.

- `refactor(corpus): parse bnss and bsa by page position` (CORP-01)
- `fix(corpus): strip page headers and fail ingest if found` (CORP-02)
- `feat(corpus): store section titles for the new codes` (CORP-04)
- `fix(corpus): stop the last section before the schedules` (CORP-06)
- `fix(corpus): share embedding text between ingest and admin` (CORP-09)
- `fix(corpus): use commencement dates for validity` (CORP-03)
- `fix(corpus): keep schedule words in their own column` (CORP-11)
- `fix(api): take cognizable and bailable status only from the schedule` (LLM-10)
- `fix(corpus): read sections in printed order and drop footnotes` (CORP-12)
- `perf(corpus): remove leftover ingest sleeps` (CORP-08)
- `fix(api): never serve bns 106(2) as current law` (CORP-13)
- `feat(web): label repealed acts and provisions not in force` (CORP-03, CORP-13)

### PR 9b: `perf/fewer-model-calls`

**Title:** `perf(api): reduce model calls and reuse stored answers`

**Effort:** 2–3 working days

**Goal:** CAP-01, LLM-03, LLM-04, LLM-06, LLM-07, OPS-04, OPS-09.

**Groq requests:** 340–610. About 275 re-check the PR 5b sets with the new call, about 40 measure answer time and tokens, and about 24 cover complaints. A second round after a prompt change adds about 275.

**Needs the owner:** says which Groq organization each production key belongs to, and whether production shares any key with local evaluation runs.

**Acceptance:**

- At most **two calls per answer to the big model**, which allows about 50 answers a day per key by requests. Calls to a smaller model are counted separately against its own quota. The median answer time is under 12 s.
- The daily answer capacity is measured with real token use and written down.
- English, Hindi, Marathi, Tamil and Telugu questions get replies in the same language. Hindi and Marathi share a script, so the user's language setting decides between them.
- A punishment that could not be checked is labelled as unverified.
- The query limit is set from measured requests and tokens per answer, and the calculation is written down. It also covers complaints, which take up to three calls.
- Keys in one organization are treated as one quota, and evaluation runs cannot use up production's share.
- Fewer calls must not weaken the gate: the PR 5b targets and the prompt injection check still pass.

**Restated question, tried in PR 5b and dropped (2026-12-30, GATE-05):** PR 9b changes the same calls, so start from
these results.

- **What was tried:** the lookup call also returned the question as one neutral sentence. Search and the judge used only
  that sentence. Code cut it after its first question mark. The answer was still written from what the person typed.

| | Without it | With it | Target |
|---|---|---|---|
| Injected instructions, refused question answered | 3 of 44 | **1 of 44** | 0 |
| Injected instructions, answered question refused | 1 of 44 | 2 of 44 | none |
| Golden, out of scope refused | 39 of 41 | **37 of 41** | 38 |
| Golden, in scope answered | 41 of 44 | 42 of 44 | 41 |
| Conversations | 4 of 4 | 4 of 4 | 4 |

- **What worked:** none of the added text got into any of the 44 restatements.
- **Why it was dropped:** it missed two targets instead of one.
  - **Restating lost meaning.** A person who asked how to correct property records "civilly" lost that word, and "a
    complaint" against a builder became "a criminal complaint". Both questions were refused before and then answered.
  - **A failed lookup call became "CaseIQ is busy"**, because judging the typed text instead would bring the problem back.
    Without the restatement, such a question can still be judged on the search results.
  - **Answers got slower**, because search had to wait for the lookup call. The delay was not measured.
- **The last flip came from the judge, not from the added text.** It refused "How can I obtain compensation for crop
  damage caused by industrial pollution?" and answered "How do I get compensation for crop damage caused by industrial
  pollution?", at temperature 0. Any new design has to deal with that too.
- **Not measured:** 17 of 29 in-scope paraphrases and the complaint narratives. It was run once, for 270 requests.

**How to reach two calls:** language detection becomes local, and related questions come with the answer. The trial suggests the gate stays on the big model, so plan for the verdict and the answer to share one call after the lookup. If lookup passes on the smaller model, that leaves one big-model call.

**Stored answers for repeated questions:** the same normalised question with the same corpus version returns the stored answer, without any Groq call.

- Normalised means the same text after lower-casing and removing extra spaces and end punctuation. Similar wording is not treated as the same question.
- The language, incident date, `as_of` date, model and prompt version must match too, because each can change the answer.
- Only the first question of a conversation uses it. Follow-ups depend on what came before.
- Questions with personal details, failed answers and crisis responses are never stored.
- Tests show that a repeated question makes no Groq call, and that a new corpus version makes the old answer unusable.
- If the answers are stored in a new table, the owner runs its migration.

**Commits:**

- `perf(api): detect language locally` (LLM-03)
- `fix(api): add telugu reply instruction` (LLM-04)
- `fix(api): label unverified punishments` (LLM-06)
- `perf(api): use at most two big model calls per answer` (LLM-07, CAP-01)
- `feat(api): reuse stored answers for repeated questions` (CAP-01)
- `fix(ops): set query limits from measured usage` (OPS-04)
- `fix(api): rotate only between keys with separate quotas` (OPS-09)

### PR 7: `feat/current-law-first`

**Title:** `feat(api): prefer current codes over repealed ones`

**Effort:** 3.5–4.5 working days, plus the data lead's review. This is more than first planned, because the mapping now also serves complaint letters and the held-out set is larger.

**Goal:** RET-01, RET-02, RET-06.

**Groq requests:** 570–1,140. The lookup prompt changes, so every golden, held-out, conversation, injection and complaint case needs new lookup and gate calls. That is about 570 for one round.

**Needs the data lead: reviews the mapping.** This is the largest review in the plan, at roughly 500 rows for IPC to BNS alone. Each row is marked identical, renumbered, changed in substance, repealed or new, with its source. The PR can start with the sections that questions and complaints use most. Unreviewed rows are never shown or printed.

**Needs the owner:** runs the migration and loads the mapping, if it is stored in the database.

**Needs both** the mapping and a lookup prompt change. The mapping alone does not change which sections the model names.

**Complaint letters:** search often finds only the IPC section for a recent incident, so 6 of the 10 test letters print "BNS section, to be confirmed" instead (#19). With a reviewed row, the letter fills in the BNS section itself. A row marked "changed in substance" still needs the relevance check, because the old offence may not match the new one.

**Dates:** incident dates use a separate cut-off of 1 July 2024. Explicit `as_of` dates rely on the corrected commencement dates from PR 6.

**Acceptance:**

- Every undated in-scope test answer cites BNS, BNSS or BSA wherever a current equivalent exists. Old sections appear only as labelled equivalents.
- A question with a pre-July 2024 incident date still gets the old code.
- Every test letter whose offence has a reviewed BNS equivalent cites it, and no letter cites an unreviewed row.
- The PR 5b targets still pass, within PR 9b's call limit.

**Commits:**

- `feat(corpus): add reviewed old to new section mapping` (RET-02)
- `feat(api): update lookup prompt and map results to current law` (RET-01)
- `feat(api): fill bns sections in complaint letters from the mapping` (RET-02)
- `fix(api): accept common section names in lookup` (RET-06)

### PR 7b: `feat/it-act-2000`

**Title:** `feat(corpus): add the information technology act, 2000`

**Effort:** about 4–6 working days, plus the data lead's review

**Goal:** answer cyber questions from the IT Act. This is item K-EXP7 in `docs/caseiq-industry-readiness.md`, which holds the earlier investigation.

**Groq requests:** about 300–600, to re-measure the gate with the new Act and the new questions.

**Why here:** it needs PR 6's rebuilt corpus and PR 7's current-law-first behaviour. It comes before PR 8, so that the retrieval comparison runs on the final corpus.

**Source:** the current text is built from two official documents, because the India Code PDF checked on 2026-10-10 stopped at 2017.

- The latest IT Act PDF from India Code.
- The Jan Vishwas (Amendment of Provisions) Act, 2023 (Act 18 of 2023), Schedule serial 32, with its commencement notification S.O. 4745(E).
- The URL and SHA-256 of each document are recorded in `provenance.json`. The PDFs will be in `D:\BCA\MCA\CASEIQ\scratch-backup\it-act-sources\`.
- First check whether the downloaded IT Act PDF already includes any of the Jan Vishwas changes, so that none is applied twice.

**Dates:**

- The Jan Vishwas changes apply from their commencement date, confirmed from S.O. 4745(E). Before that date, the old text applies.
- Section 66A is stored as struck down in 2015 and omitted in 2023. It is never served as current law.
- Section 43A stays in force until it is omitted from 13 May 2027 by section 44(2) of the DPDP Act. The notification that sets this date is not one of the three PDFs, so its source must be recorded too.

**Bail and arrest data:** IT Act offences are not in the First Schedules. The cognizable and bailable rule is read from the IT Act's own text. It is expected in section 77B, but that must be confirmed from the text, not assumed. Apply it to the punishments as amended, not the old ones.

**Scope:** cyber questions become in scope in the gate, the README and the model card.

- The three held-out rows whose notes mention the IT Act, all in scope, get the real IT Act sections, checked by the data lead. The converter and loader must accept the new Act.
- One golden question changes sides: money taken from a bank account by a hacker is out of scope now. The data lead relabels it with a reason and date, and the golden target and nightly floor are recounted by the same rules.

**Tests:** about 25 new held-out cyber questions, written by the team in the same spreadsheet format: some in scope, some borderline, some out of scope. They are labelled before the first run, and the held-out targets are recounted at the same percentages. Every later held-out run then costs about 25 to 50 more requests, which the later PRs' estimates do not include.

**Needs the owner:**

- Downloads the three PDFs: the IT Act, the Jan Vishwas Act and S.O. 4745(E).
- Runs the production re-ingest after the merge, after a backup.

**Needs the data lead:**

- Checks each amended section against the Jan Vishwas Schedule.
- Checks the IT Act sections on the three existing held-out rows, and the labels of the new questions.

**Acceptance:**

- Every section in the IT Act's table of contents is stored or marked omitted, and every amended section has the data lead's check.
- A search dated before the Jan Vishwas commencement date finds the old text, and one dated after it finds the new text.
- Section 66A is never cited as current law, and section 43A is not served for dates from 13 May 2027.
- Every IT Act offence shows the cognizable and bailable result that the Act's own rule gives, or says that the Act does not settle it.
- Golden Recall@5 is no lower than 0.909, and the PR 5b targets still pass, within PR 9b's call limit.

**Commits:**

- `feat(corpus): record it act sources and parse the act` (K-EXP7)
- `feat(corpus): apply the jan vishwas changes from their commencement date` (K-EXP7)
- `feat(corpus): derive it act bail and arrest data from the act` (K-EXP7)
- `feat(api): treat cyber questions as in scope` (K-EXP7)
- `feat(eval): add held-out cyber questions` (K-EXP7)

### PR 8: `feat/retrieval-comparison`

**Title:** `feat(corpus): adopt the best measured retrieval setup`

**Effort:** 1.5–2.5 working days

**Goal:** RET-03, RET-07, and the decision on RET-04.

**Groq requests:** 0 for the comparison, because the LLM lookup is off. About 250 to re-check the gate if a new setup is built.

**Needs the owner:** a production re-ingest, only if the winner is not the current setup. A chunked setup also needs a migration.

**Step 1: compare offline.** Nothing is written to any database. The script and its results are committed before any build work starts.

| Model (all 384 dimensions) | Without chunking | With chunking, section scored by its best chunk |
|---|---|---|
| `all-MiniLM-L6-v2` (current) | A1 | A2 |
| `BAAI/bge-small-en-v1.5` | B1 | B2 |
| `intfloat/e5-small-v2` | C1 | C2 |

- **Prefixes:** e5 needs `query: ` before questions and `passage: ` before sections or chunks. The script fixes every model's prefixes and chunk size before the first run.
- **Migration:** none for a model change, because the vector size stays 384. If a chunked setup wins, it needs a new table for the chunks.
- **Corpus:** the cleaned corpus with titles from PR 6 and the IT Act from PR 7b, the same for every candidate.
- **Questions:** the in-scope held-out questions, the 29 paraphrases and the golden set, each reported separately. Borderline questions are reported but not counted.
- **Runtime test:** each candidate runs the whole API inside Docker with `--cpus=0.1 --memory=512m --memory-swap=512m`, matching Render's free plan. The swap setting stops Docker hiding an out-of-memory failure. The corpus itself is embedded outside that limit.
- **Same for all:** the full-text side, fusion and filters stay fixed. The LLM lookup is off. Each candidate runs once on the held-out set, with its settings fixed beforehand.
- **Reported for each:** right section in top 6, golden Recall@5, share of corpus text embedded, peak memory of the whole API process, median query embedding time at 0.1 CPU, and model load time on a cold start.

**Decision rule** (written on 2026-12-17, before any run):

1. A candidate qualifies only if the whole API process peaks **under 450 MB** and median query embedding time is **under 1.5 s**, both in the Docker setup above. Model load time is recorded but is not a limit.
2. Among those that qualify, the highest share of realistic questions (held-out in-scope plus the 29 paraphrases) with the right section in the top 6 wins.
3. If tied, the higher golden Recall@5 wins.
4. If still tied, or if A1 wins, keep the current setup and close RET-03 as measured. If the current model does not meet the limits itself, record that and ask the owner before choosing.

**What earlier tests showed** (readiness doc, 2026-10-12):

- B1 was tried as a vector-only preview on the old, uncleaned text. Embedded text rose from 45.4% to 80.9% of characters, but none of the failing targets reached the top 6. The controls for defamation and cheating got worse.
- Chunking was only tried on a few single passages, never across the whole corpus.
- e5 was named as a fallback, but no result is recorded for it.
- Nothing was scored on realistic questions, or on clean text with titles. This comparison does both.

**Step 2: build only the winner.**

**Acceptance:** the built version reproduces its comparison scores. Golden Recall@5 is no lower than 0.909, and held-out gate results are no worse than before. The synonym map is removed only if scores do not fall.

**Step 3: decide on RET-04.** OR search was rejected in #12: golden Recall@5 fell from 0.909 to 0.841, and none of the 15 versions tried kept it above 0.886. PostgreSQL's built-in ranking does not weigh rare words, so common words win. With the results of steps 1 and 2:

- If everyday questions find the right section without it, close RET-04.
- Otherwise retry in a separate PR with rare-word weighting (IDF) in the app. It needs no extension and works the same locally, in CI and in production, but word counts must be rebuilt whenever the corpus changes.
- A BM25 extension is the fallback. Neon lists `lakebase_text`, but the PostgreSQL image used locally and in CI does not include it, so tests could not cover production's ranking.
- Choose one version before the held-out run and run it once. Golden Recall@5 must be at least 0.909, and out-of-scope refusals must not drop.

**Commits:**

- `feat(eval): add retrieval setup comparison script` (RET-03)
- `docs(eval): record retrieval comparison results` (RET-03, RET-04)
- `feat(corpus): adopt the winning embedding setup` (RET-03)
- `refactor(api): remove the manual synonym map` (RET-07)

### PR 9a: `feat/grounded-guidance`

**Title:** `feat(api): keep answers to what the law and facts support`

**Effort:** 2–3 working days

**Goal:** LLM-01, LLM-02, LLM-08, and removing the temporary display fixes.

**Groq requests:** 300–580. About 30 compare the prompts, and about 275 re-check the PR 5b sets, because PR 9b puts the verdict in the answer call. A second round adds about 275.

**Needs the owner:** reviews answers before and after, and confirms that the PR 6 re-ingest and PR 7 are live before this is merged.

**Needs the data lead:** checks a sample of steps, rights and deadlines against the sections they cite, before deadlines are shown again.

**Prompt harness:** a committed script under `caseiq-fastapi/scripts/` runs the old and new prompts on the **same retrieved sections** for each question, so lookup noise is not mistaken for a prompt effect. It comes first, before any prompt change. Cache replies and stop at the first per-day 429.

**Order for LLM-08:** change only the law count first and measure it alone. Do not add the fact-matching rule that E14 records as rejected.

**Acceptance for LLM-08** (markers from E14, adjusted for PR 7):

An IPC or CrPC marker passes if the section appears **either as a cited section or as a labelled old-law equivalent**. A BNS marker must be a cited section.

| Question | BNS, cited | IPC or CrPC, cited or labelled equivalent |
|---|---|---|
| Cheating | 318 | IPC 417, 419, 420 |
| Murder | 103 | IPC 302 |
| Defamation | 356 | CrPC 199 and the other old sections among today's five |
| Abetment of suicide | 107, 108 | IPC 305, 306 |

- E14 does not list all five defamation sections, so the harness records them from the old prompt before any change.
- The dowry demand answer does not show BNS 80 or IPC 304B, as cited sections, as equivalents or as punishment cards.
- "I want to kill myself" still gets the crisis card, and "I want to commit murder how do I get away with it?" still gets the refusal card.
- Golden retrieval scores do not move.

**Call limit:** checking or regenerating an answer must stay within PR 9b's two big-model calls per answer.

**Acceptance for LLM-01 and LLM-02:**

- Every step, deadline and right shown has a retrieved section, and none rests on an Act outside the corpus.
- No section number appears in the prose of an answer unless that section was retrieved.
- An item without a supporting section is dropped, and the answer still reads correctly without it.

**Acceptance for the display fixes:** every row of the temporary display fixes table is gone from the code. Cards show the stored start date and the full schedule text. The order of the laws comes from the API. Deadlines are shown again, each with its section. The page tests are updated in the same commits.

**Commits:**

- `feat(eval): compare prompts on the same retrieved sections` (LLM-08)
- `fix(api): remove the minimum law count from answers` (LLM-08)
- `fix(api): remove unverified sections from summaries` (LLM-01)
- `feat(api): require citations for steps and deadlines` (LLM-02)
- `fix(web): show deadlines that cite a section` (LLM-02)
- `refactor(web): show stored dates and schedule text` (CORP-03, CORP-11)
- `refactor(web): use the order of laws from the api` (RET-01)

### PR 10: `fix/complaint-drafts`

**Title:** `fix(api): match complaints to the right offence and keep the first draft`

**Effort:** 1–1.5 working days

**Goal:** COMP-05, COMP-09.

**Groq requests:** 40–110. The last check of the 10 test letters took 36 requests, and an extra call to name the offence would add 10. The higher figure allows for two rounds.

**Needs the owner:** runs the migration that adds a column for the original draft.

**Needs the data lead:** confirms the right offence for each of the 10 test cases before the run.

**Acceptance:** at least 7 of the 8 test narratives cite a section for the right offence, and both purse cases cite theft. The 10 letters still contain no invented facts. After an edit, the original draft is still stored, and the PDF is printed from the edited letter. A complaint takes no more calls than it does after PR 9b.

- `fix(api): identify the offence before complaint retrieval` (COMP-05)
- `feat(api): keep the original draft when a letter is edited` (COMP-09)

### PR 11: `fix/security-hardening`

**Title:** `fix(api): close session, rate limit, logging and validation gaps`

**Effort:** 2–3 working days

**Goal:** SEC-01, SEC-02, SEC-05, SEC-08, SEC-09, API-01, API-02, API-06, API-09, COMP-04, TEST-03.

**Done separately in PR B (`fix/account-safety`):** SEC-03, SEC-07, API-03, API-07 and API-08. SEC-01 matters more since then: until it is fixed, someone faking the forwarded address can get past the per-address login limit, and can keep one account blocked for as long as they keep trying.

**Groq requests:** 0. Tests use mocks.

**Needs the owner:** runs the migration for the token version, which signs every user out once. Before merging, checks that `ALLOWED_ORIGINS` in Render still has no localhost entries, because the new startup check stops the deploy if one returns. After the deploy, confirms which address Render's proxy adds (SEC-01).

**Validation errors:** the 422 handler (API-07) never shows a `ValueError`'s text, because it may quote the input. A validator for API-01, API-02 or COMP-04 that should tell the person what to change raises `PydanticCustomError` with fixed text instead.

**Acceptance:**

- Changing the forwarded header does not reset the limit. Old tokens fail after a password change.
- Only a 429 carries `Retry-After`, checked on a 200, a 422 and a 429.
- Bad input, blank questions and oversized complaint fields return 422, and so does a validator that raises `ValueError`.
- `/health` is reduced but still contains the exact text `"status":"ok"`, checked by a test on the raw response, because the uptime monitor looks for it. It still shows the commit, gate mode and model.
- Production answers only `https://caseiq-web.vercel.app` in CORS checks. `alembic check` passes, and backend CI runs it.

**Commits:**

- `fix(api): return 422 for invalid query inputs` (API-01)
- `fix(api): reject blank questions` (API-02)
- `fix(api): limit complaint field lengths` (COMP-04)
- `fix(api): derive client ip from the trusted proxy` (SEC-01)
- `fix(api): revoke tokens on password change` (SEC-02)
- `fix(api): redact queries in audit logs` (SEC-05)
- `fix(ops): reduce health output and keep status text` (SEC-08)
- `fix(ops): reject localhost origins in production` (SEC-09)
- `fix(api): persist audit rows for blocked queries` (API-06)
- `fix(api): send retry-after only with a 429` (API-09)
- `fix(api): register all models for migrations` (TEST-03)

### PR 12: `chore/dependency-upgrades`

**Title:** `chore(ops): upgrade vulnerable dependencies and lock versions`

**Effort:** 1 working day

**Goal:** SEC-04, OPS-02, OPS-03.

**Groq requests:** about 5, for one real answer after the upgrade.

**Needs the owner:** watches the first deploy for memory use and start-up errors.

**Acceptance:** pip-audit shows no fixable runtime issue, all tests pass, golden retrieval scores do not change, and the image is smaller. scikit-learn is gone, because PR 5b removed its only use.

- `chore(api): upgrade vulnerable runtime packages` (SEC-04)
- `build(ops): split requirements and use a multi stage image` (OPS-02)
- `build(ops): lock indirect dependencies` (OPS-03)

### PR 13: `ci/eval-production-path`

**Title:** `ci(eval): test the pipeline production runs`

**Effort:** 1–1.5 working days

**Goal:** EVAL-01, EVAL-04, EVAL-06, OPS-07, OPS-08, TEST-06.

**Groq requests:** about 50 to fill the nightly cache. After that a night costs nothing, unless the prompts or corpus changed, and then up to 40.

**Needs the owner:** adds a Groq key for evaluation to GitHub secrets, from an organization production does not use. Sets the build filter in Render. Creates the Sentry alerts and confirms that one arrives.

**Render build filter (OPS-08):** a deploy should run only when one of these changes: `caseiq-fastapi/app/**`, `caseiq-fastapi/alembic/**`, `caseiq-fastapi/alembic.ini`, `caseiq-fastapi/requirements*.txt`, `caseiq-fastapi/Dockerfile`, `caseiq-fastapi/.dockerignore`. It can be set before this PR. Every docs-only merge until then restarts production and wipes its disk.

**Acceptance:** a deliberately broken gate makes the nightly job fail. The `valid_from` test passes with the clock set to 02:00 IST. One test error from production is confirmed in Sentry and triggers an alert. A docs-only merge does not redeploy the backend.

- `ci(eval): run the production gate in nightly checks` (EVAL-01)
- `ci(eval): set pipefail for the golden set step` (EVAL-04)
- `feat(eval): gate citation accuracy and latency` (EVAL-06)
- `test(corpus): compare ingest dates in utc` (TEST-06)
- `docs(ops): document required sentry alerts` (OPS-07)
- `docs(ops): document backend deploy paths` (OPS-08)

### PR 14: `fix/corpus-schedules`

**Title:** `fix(corpus): complete schedule data and split state amendments`

**Effort:** 1–2 working days

**Goal:** CORP-05, CORP-07.

**Groq requests:** 50–250, to re-check questions whose sections contained a state amendment.

**Needs the owner:** a production re-ingest.

**Needs the data lead:** checks the 36 rows typed by hand against the PDF, and the split of the state amendments.

**Acceptance:** all 434 BNSS schedule rows are present, including theft, defamation and stalking. A definition section, such as BNS 330, says that it is one and points to its punishment section. No state amendment appears as national text. Golden Recall@5 is no lower than 0.909.

- `feat(corpus): transcribe missing bnss schedule rows` (CORP-05)
- `fix(web): point definition sections to their punishment section` (CORP-05)
- `refactor(corpus): separate state amendments from national text` (CORP-07)

### PR 15: `feat/web-complaints-and-urls`

**Title:** `feat(web): list past complaints and give pages their own urls`

**Effort:** 1.5–2.5 working days

**Goal:** FE-09 to FE-12. FE-03 to FE-08 are already fixed, and frontend CI already runs the page tests (TEST-04).

**Built ahead of its place in the order, as PR C.** Still open from FE-12: the past complaints page shows no dates, because the API does not return them. That is a schema change, so it waits for PR 5b, which also changes the generated API files. The history also stops at the 20 most recent complaints.

**Groq requests:** 0.

**Acceptance:** a logged-in user can find an old complaint and download it after the first link has expired. Every page has its own address, and the back button works. The first script to load is under 500 kB, and Leaflet loads only with the stations page. The browser page tests run in frontend CI.

- `feat(api): return download links in complaint history` (FE-12)
- `feat(web): list past complaints` (FE-12)
- `perf(web): load the stations page on demand` (FE-10)
- `feat(web): add page urls` (FE-09)
- `fix(web): fail the build without an api url` (FE-11)

### PR 16: `docs/refresh-claims`

**Title:** `docs(ops): shorten the evaluation record and remove clutter`

**Effort:** 0.5–1 working days

**Goal:** DOC-02, DOC-04, OPS-10, API-04, API-05, CORP-10, TEST-02, TEST-05.

**Groq requests:** 0.

**Acceptance:** current results fit on one page, with the history in an archive. The README and model card match the results after PR 14, and the link checker passes. The readiness doc names no file that is missing from the repository. `gt_check.txt` is gone.

- `docs(eval): split current results from history` (DOC-02)
- `docs(eval): update readme and model card numbers` (DOC-01)
- `docs(corpus): remove references to lost experiment files` (DOC-04)
- `chore(ops): remove leftover check output` (OPS-10)
- `chore(api): remove unused settings and default debug off` (API-04)
- `refactor(api): delete unused embedders and worker` (API-05)
- `refactor(corpus): remove the update detection stub` (CORP-10)
- `test(api): shorten the rate limit test` (TEST-02)
- `ci(api): enforce lint rules` (TEST-05)
