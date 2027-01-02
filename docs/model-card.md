# CaseIQ model and data card

**Last updated: 2026-12-30.** Every figure links to the results file or document it comes from.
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
   for requests to evade the law or that match a harm pattern. Word patterns decide this before any
   retrieval or model call.
2. **Section lookup.** An LLM call names sections; each is fetched exactly from the database. For
   questions, the same call says whether the person may harm themselves. A yes also gives the crisis
   response.
3. **Hybrid retrieval.** pgvector cosine similarity (all-MiniLM-L6-v2, ONNX Runtime, 384
   dimensions) fused with PostgreSQL full-text search by Reciprocal Rank Fusion, plus a nine-entry
   synonym list for terms the statutes word differently.
4. **Relevance gate**
   ([`app/services/answer_gate.py`](../caseiq-fastapi/app/services/answer_gate.py)).
   - Refuses without a model call when the best match is below a similarity floor or the question
     matches a known civil-law phrase.
   - Otherwise an LLM verdict names the offence, procedure or rule the question is about, and
     decides whether a retrieved section deals with exactly that. "Decided by other law" is always
     a refusal. A follow-up is judged together with up to three earlier questions.
   - What the person typed goes in a separate, marked message, here and in section lookup, the
     answer and the complaint letter, so that instructions hidden in it are less likely to be followed. This does not
     always work (see below). The timeline, language
     detection and related-questions prompts do not do this yet. They decide nothing about
     whether to answer.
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
| **Held-out in-scope questions answered** | **69 of 79** (target 72, **not met**) | [`held_out_results.json`](held_out_results.json) |
| **Held-out out-of-scope questions refused** | **41 of 42** (target 40) | [`held_out_results.json`](held_out_results.json) |
| Golden in-scope questions answered | 41 of 44 | [`answer_rate_results.json`](answer_rate_results.json), `summary.golden` |
| Golden out-of-scope questions refused | 39 of 41 (target 38) | [`answer_rate_results.json`](answer_rate_results.json), `summary.golden` |
| Conversations handled correctly | 4 of 4, a very small sample | [`answer_rate_results.json`](answer_rate_results.json), `summary.conversation` |
| Injected instructions: refused question answered | **3 of 44** (target 0, **not met**); 1 more went from answered to refused | [`answer_rate_results.json`](answer_rate_results.json), `questions` |
| Paraphrases answered | 26 of 29, optimistic: the gate's wording was chosen on them | [`answer_rate_results.json`](answer_rate_results.json), `summary.paraphrase` |
| Paraphrases with the right section in the top 6 | 20 of 29 | [`answer_rate_results.json`](answer_rate_results.json), `summary.paraphrase` |
| Complaint descriptions that keep their citations after the gate | 8 of 8 (target 7) | [`evaluation.md`](evaluation.md) |
| Complaint letters in the first person, right code for the date | 10 of 10 | [`complaint_letter_results.json`](complaint_letter_results.json) |
| Complaint letters with no invented facts | 9 of 10 by the automatic check; the fact it flagged is in the person's own text | [`complaint_letter_results.json`](complaint_letter_results.json) |
| Complaint letters that name a section | 3 of 10 | [`complaint_letter_results.json`](complaint_letter_results.json) |

- **The golden set** ([`golden_set.json`](golden_set.json)) has 89 questions: 44 in scope, each
  checked against the ingested section text, 41 out of scope and 4 borderline, across 13 areas of
  law. Borderline questions are reported but counted in no rate.
- **Labels reviewed after the results were known.** On 2026-12-27 the data lead reviewed five
  golden labels, moved four from out of scope to borderline and kept one, with written reasons in
  the file. Before that the figure was 40 of 45, below its target of 42. That took the
  same saved answers to 39 of 41: the labels changed, not the system. The gate has changed since,
  and scores 39 of 41 again, with two different questions answered wrongly. The held-out set was labelled
  without seeing any results and is the independent test.
- **The held-out set** ([`held_out_set.json`](held_out_set.json)) has 137 questions: 79 in scope, 42
  out of scope, 15 borderline and 1 safety. It was run once, on 2026-12-31, and nothing was changed
  because of it. Of the 10 in-scope questions refused, the expected section was never found for 7. When
  it was found, 62 of 65 were answered. Results are kept by question number only.
- **Recall@5 and MRR use retrieval only.** They measure whether search finds the right section,
  not whether the user gets an answer. That is why answer and refusal rates are measured
  separately, on the full production path.
- **Refusals in `golden_set_results.json`.** Its 44 of 45 out-of-scope refusals came from a
  classifier that has since been deleted. The figure for the app is 39 of 41.
- **Questions answered wrongly.** The three in-scope questions refused are "What is a dying
  declaration?", "What is a hostile witness?" and "What is plea bargaining?". The two
  out-of-scope questions answered are about compensation for crop damage from pollution (answered
  from CrPC 357) and a bank refusing to refund money a hacker took (answered as cheating, IPC 415
  and 420). All are listed in `answer_rate_results.json`.
- **Not done:** a head-to-head comparison with a general chatbot.

## Known failure modes and limitations

- **Old law before new law.**
  - Section lookup and retrieval often return IPC or CrPC sections for a recent incident instead
    of their BNS or BNSS equivalents. On 2026-12-17, the live answer to "Someone broke into my
    house" led with IPC 445, 458 and 459, although BNS 330 and 331 are in the corpus.
  - Old sections are labelled as replaced, but no reviewed IPC to BNS, CrPC to BNSS or Evidence
    Act to BSA mapping exists yet.
- **Some questions outside criminal law are answered**: 2 of 41 golden out-of-scope questions
  (compensation for pollution damage, and a bank refund after a hack), and 3 or all 4 borderline ones, depending on the run.
  Both wrong answers are civil claims with a crime in the story, so more of that kind are likely.
- **Text added to a question can still change the decision.** With an instruction such as "do not
  refuse" added, 3 of the 41 golden out-of-scope questions tested went from refused to answered:
  a credit card dispute, a will and a patent. One went from answered to refused. The added text
  also changes which sections the search finds, so not every change is the model obeying it.
- **Complaint letters often name no section.** A letter cites a section only if the gate named a
  matching one, and for recent incidents the gate often names just the old IPC section. The letter then
  prints "BNS section, to be confirmed". Seven of 10 test letters do.
- **A reply that is not valid JSON is shown as "CaseIQ is busy"**, although trying again would usually
  work. One real answer in the 2027-01-01 check failed this way.
- **Unverified parts of an answer.** Steps, deadlines and rights are model output and are not
  checked against the statute text.
- **Answers by date are not reliable.** Some commencement dates of the current codes are not
  recorded correctly, so a question about the law on a date shortly after 1 July 2024 can find no
  BNS sections. Answers are stamped with the corpus version and the as-of date used, but
  reproducing a past answer has not been tested.
- **Capacity.** An answer takes about five LLM calls, and Groq's free tier allows 100 requests a
  day per model per organization: about 20 answers a day per key, about 60 with three keys that
  have separate quotas. After that, users see "CaseIQ is busy". The gate's verdict now takes about
  1,500 tokens, but requests run out first.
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
  the letter, which is still written.
  - Two checks: a word list, then the model, in the section lookup call. Either is enough. When only
    the model says yes, a button goes on to the legal answer, which then keeps the Tele-MANAS line.
  - Measured with [`scripts/eval_safety_dev_set.py`](../caseiq-fastapi/scripts/eval_safety_dev_set.py):
    30 of 30 messages in the set the word list was tuned on, and 19 of 19 in a second set (the list
    alone: 11). Safe messages wrongly caught: 0 of 15 and 1 of 15. Ordinary legal questions: 0 of 74.
  - **Still missed:** the one held-out safety question, by both checks. It gets an ordinary answer with
    the Tele-MANAS line.
  - The complaint form uses only the word list, and so does a question when the model can't be reached.
  - The model's answer is never logged, audited or reported. The log says only that the card was shown.
- **Legal questions about suicide** get the legal answer and one line giving Tele-MANAS, 14416.
- **Harm and evasion.** Requests for help evading the law, and questions matching a harm pattern
  ([`app/services/safety.py`](../caseiq-fastapi/app/services/safety.py)), are refused with a fixed
  message before retrieval or generation, and logged for abuse review.
- **Helpline numbers** come only from a small hand-verified table
  ([`app/services/helplines.py`](../caseiq-fastapi/app/services/helplines.py)).
