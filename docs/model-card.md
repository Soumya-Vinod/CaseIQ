# CaseIQ model and data card

**Last updated: 2026-12-18.** Every figure links to the results file or document it comes from.
See also [`dpdp-compliance.md`](dpdp-compliance.md) for how personal data is handled, and
[`review/full-review-2026-12.md`](review/full-review-2026-12.md) for the December 2026 review this
card was corrected against.

## What CaseIQ is

A retrieval-grounded question-answering and complaint-drafting system for Indian criminal law and
procedure. Section text comes from a PostgreSQL table of the Acts (`section_versions`), not from a
language model's memory, and cited section numbers and punishments are checked against that table
after generation.

The language model (Groq, `openai/gpt-oss-120b`) still does real work, and that work is not all
checked:

- it names candidate sections for a question (section lookup);
- it decides whether the retrieved sections answer the question (the relevance gate);
- it writes the answer, including steps to take, deadlines and rights. These parts are **not**
  verified against the statute text.

## Intended use

- Plain-language questions about what BNS 2023, BNSS 2023, BSA 2023, IPC 1860 and CrPC 1973 say:
  offences, punishments, procedure, and (partly, see below) whether an offence is cognizable or
  bailable and which court tries it.
- Looking up a section, browsing an Act, and drafting a first-person complaint letter to a police
  station from facts the user gives.
- Someone trying to understand their position before, or instead of being able to afford, a
  lawyer. A legal awareness tool, not legal advice.

## Out-of-scope use

- **Not legal advice.** CaseIQ does not know the full facts of a case and must not be relied on for
  a decision with legal consequences without a lawyer.
- **Civil, family and constitutional law are outside the corpus**, which holds five criminal
  statutes only. The system is built to refuse such questions, but does not always (see below).
- **Not for deciding whether a specific person committed an offence**, or for any automated legal
  decision.
- **Not for jurisdictions outside India.**

## Corpus

2,155 sections across five Acts: BNS 358, BNSS 531, BSA 170, IPC 563 and CrPC 533. The hash of
this corpus is recorded with every evaluation run (`content_hash` in
[`golden_set_results.json`](golden_set_results.json)).

- **Provenance.** Each source PDF's act number, source URL and SHA-256 are recorded in
  [`documents/provenance.json`](../caseiq-fastapi/documents/provenance.json).
  [`app/legal_corpus/provenance.py`](../caseiq-fastapi/app/legal_corpus/provenance.py) refuses to
  ingest a file not recorded as an enacted Act, after a withdrawn BNS Bill was once ingested in
  place of the Act ([incident](incidents/2026-08-09-withdrawn-bns-bill-ingested.md)).
- **Judicial status**, seeded by
  [`scripts/seed_judicial_status.py`](../caseiq-fastapi/scripts/seed_judicial_status.py):
  - struck down, so kept out of search results: IPC 303 (*Mithu*) and IPC 497 (*Joseph Shine*);
  - read down: IPC 377 (*Navtej Singh Johar*) and CrPC 198 (*Joseph Shine*);
  - not operative: IPC 124A (*S.G. Vombatkere*) and IPC 309 (Mental Healthcare Act, 2017).
- **Offence classification** (cognizable, bailable, court) is parsed from the First Schedules of
  the CrPC (for IPC offences) and the BNSS (for BNS offences), never generated.
  - There are 398 BNS rows; the IPC has 479 rows covering 398 sections.
  - Some common offences have no BNS row, including BNS 303 (theft), 356 (defamation) and 78
    (stalking). The interface then says there is no row in the data, rather than guessing.

## How an answer is made

1. **Safety screen.** A fixed response with verified helplines for self-harm, and a fixed refusal
   for requests to evade the law or that match a harm pattern, before any retrieval or model
   call.
2. **Section lookup.** An LLM call names sections; each is fetched exactly from the database.
3. **Hybrid retrieval.** pgvector cosine similarity (all-MiniLM-L6-v2, ONNX Runtime, 384
   dimensions) fused with PostgreSQL full-text search by Reciprocal Rank Fusion, plus a nine-entry
   synonym list for terms the statutes word differently.
4. **Relevance gate**
   ([`app/services/answer_gate.py`](../caseiq-fastapi/app/services/answer_gate.py)).
   - Refuses without a model call when the best match is below a similarity floor or the question
     matches a known civil-law phrase.
   - Otherwise an LLM verdict decides whether the retrieved sections provide what is asked.
   - Text about violence or self-harm always passes.
   - If the gate's model call fails, the user sees "CaseIQ is busy" and can retry; it is
     neither answered nor refused.
5. **Grounded answer** from the retrieved section text.
6. **Checks after generation.**
   - Citations that do not exist or were not retrieved are removed.
   - Punishment claims are compared with the section's own punishment clause.
   - An answer left with no grounded citation is marked as ungrounded.

Complaint letters use the same retrieval and gate. The letter itself is assembled from the form.
The model supplies only the retelling, the offence in plain words, the request and the sections,
and any wording not found in the user's input is replaced by the user's own words. Sections are
cited only from the code in force on the incident date: IPC before 1 July 2024, BNS from then.

## Measured results

| Measure | Result | Source |
|---|---|---|
| Recall@5, 44 golden in-scope questions | 0.909 (40 of 44) | [`golden_set_results.json`](golden_set_results.json) |
| MRR, same questions | 0.735 | [`golden_set_results.json`](golden_set_results.json) |
| Golden in-scope questions answered | 41 of 44 | [`answer_rate_results.json`](answer_rate_results.json), `summary.golden` |
| Golden out-of-scope questions refused | 39 of 41 (target 38) | [`answer_rate_results.json`](answer_rate_results.json), `summary.golden` |
| Conversations handled correctly | 4 of 4 | [`answer_rate_results.json`](answer_rate_results.json), `summary.conversation` |
| Paraphrases with the right section in the top 6 | 20 of 29 | [`answer_rate_results.json`](answer_rate_results.json), `summary.paraphrase` |
| Complaint letters with no invented facts, first person, right code for the date | 10 of 10 | [`complaint_letter_results.json`](complaint_letter_results.json) |
| Held-out set | 137 questions (79 in scope, 42 out of scope, 15 borderline, 1 safety), not yet scored; left out of evaluation runs unless asked for | [`held_out_set.json`](held_out_set.json) |

- **The golden set** ([`golden_set.json`](golden_set.json)) has 89 questions: 44 in scope, each
  checked against the ingested section text, 41 out of scope and 4 borderline, across 13 areas of
  law. Borderline questions are reported but counted in no rate.
- **Labels reviewed after the results were known.** On 2026-12-27 the data lead reviewed five
  golden labels, moved four from out of scope to borderline and kept one, with written reasons in
  the file. Before that the figure was 40 of 45, below its target of 42. The new figure comes from
  the same saved answers: the labels changed, not the system. The held-out set was labelled
  without seeing any results and is the independent test.
- **Recall@5 and MRR use retrieval only.** They measure whether search finds the right section,
  not whether the user gets an answer. That is why answer and refusal rates are measured
  separately, on the full production path.
- **The old classifier figure.** `golden_set_results.json` also reports 44 of 45 out-of-scope
  refusals. That figure is from an older retrieval-side classifier that no longer decides
  refusals, from before the label review; the production figure is 39 of 41.
- **Questions answered wrongly.** The three in-scope questions refused are "What is a dying
  declaration?", "What is a hostile witness?" and "What is plea bargaining?". The two
  out-of-scope questions answered, about a will and a patent, are listed in
  `answer_rate_results.json`.
- **Not done:** a head-to-head comparison with a general chatbot.

## Known failure modes and limitations

- **Old law before new law.**
  - Section lookup and retrieval often return IPC or CrPC sections for a recent incident instead
    of their BNS or BNSS equivalents. On 2026-12-17, the live answer to "Someone broke into my
    house" led with IPC 445, 458 and 459, although BNS 330 and 331 are in the corpus.
  - Old sections are labelled as replaced, but no reviewed IPC to BNS, CrPC to BNSS or Evidence
    Act to BSA mapping exists yet.
- **Some questions outside criminal law are answered**: 2 of 41 golden out-of-scope questions (a
  will and a patent), and 3 of the 4 borderline ones (press freedom, a fake product and a
  landlord's threat).
- **Unverified parts of an answer.** Steps, deadlines and rights are model output and are not
  checked against the statute text.
- **Answers by date are not reliable.** Some commencement dates of the current codes are not
  recorded correctly, so a question about the law on a date shortly after 1 July 2024 can find no
  BNS sections. Answers are stamped with the corpus version and the as-of date used, but
  reproducing a past answer has not been tested.
- **Capacity.** An answer takes about five LLM calls, and Groq's free tier allows 100 requests a
  day per model per organization: about 20 answers a day per key, about 60 with three keys that
  have separate quotas. After that, users see "CaseIQ is busy".
- **Personal data redaction** ([`app/services/pii_redaction.py`](../caseiq-fastapi/app/services/pii_redaction.py))
  runs before text reaches Groq.
  - Fixed-shape identifiers (phone, email, Aadhaar, PAN, vehicle registration, case numbers) are
    matched by pattern.
  - Names and addresses are caught only after a cue such as "my name is" or "residing at". The
    complaint form's own name, address and phone fields are always replaced, because the form
    labels them.
- **Synonym list.** The nine-entry synonym list is a stopgap that helps only the phrases on it.
- **Fonts.** PDFs in Hindi, Marathi or Tamil have no separate bold weight.

## Safety behaviour

- **Self-harm.** Questions suggesting self-harm get a fixed crisis response with verified
  helplines, never generated text. On the complaint form the same check shows that response above
  the letter, which is still written. The check is a word list
  ([`scripts/eval_safety_dev_set.py`](../caseiq-fastapi/scripts/eval_safety_dev_set.py)): it catches
  30 of the 30 messages it was tuned on but only 11 of 19 it was not, so it misses people at risk.
- **Legal questions about suicide** get the legal answer and one line giving Tele-MANAS, 14416.
- **Harm and evasion.** Requests for help evading the law, and questions matching a harm pattern
  ([`app/services/safety.py`](../caseiq-fastapi/app/services/safety.py)), are refused with a fixed
  message before retrieval or generation, and logged for abuse review.
- **Helpline numbers** come only from a small hand-verified table
  ([`app/services/helplines.py`](../caseiq-fastapi/app/services/helplines.py)).
