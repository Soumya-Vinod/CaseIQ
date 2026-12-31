# Corpus rebuild plan (PR 6)

Written on 2026-12-31, and updated the same day with the owner's decisions, for main at `4b1bf703`. It details PR 6 from section 5 of `full-review-2026-12.md`.

**How it was measured:** from the source PDFs and the current parsers, with no database and no Groq calls. The counts describe what a fresh ingest produces. Where they overlap with the review's database counts they match: 307 garbled BNSS starts, 105 BNSS page headers, 1,241 sections over the embedding limit. Production was not read. Some of its rows were edited by hand in September, so it may differ in a few places.

**Scripts** (all in `caseiq-fastapi/scripts/diagnostics/`):

- `measure_corpus_defects.py`: section text, titles, dates, embedding window, and a trial of the new reader
- `measure_schedule_columns.py`: First Schedule columns, current split against the proposed one
- `measure_amendment_footnotes.py`: whether amendment footnotes can become dated versions

## 1. Summary

1. **BNSS and BSA can be read cleanly.** Reading by page position gave 531 of 531 BNSS and 170 of 170 BSA sections, each with a title and no page headers. No new source PDF is needed.
2. **BNSS is worse than recorded.** The side heading is mixed into the text of 527 of 531 sections, not 307.
3. **New: eight sections hold the wrong text**, including BNS 4 (Punishments). The ingest checks do not notice.
4. **New: re-ingesting with corrected dates would damage the data** unless the ingest code changes first (section 3, CORP-03).
5. **New: BNS 106(2), hit and run, is served as law in force. It is not.** It will be shown as "enacted, not yet in force".
6. **PR 6 now comes before PR 9b**, so that stored answers are never built on the wrong text.
7. **PR 6 needs no migration**, unless a chapter title column is added. This plan leaves that out.
8. **PR 6 needs one production re-ingest**, which also re-embeds everything.

## 2. Findings at a glance

| Finding | Affected | Three examples | What the fix needs |
|---|---|---|---|
| CORP-01 garbled headings | BNSS 527 of 531; BSA 31 of 170 | BNSS 35, 50, 332 | New reader, re-parse, re-embed, re-ingest |
| CORP-02 page headers in text | BNSS 105; BSA 39 | BNSS 1, 14; BSA 31 | Same |
| CORP-03 wrong start dates | All 1,059 BNS, BNSS and BSA sections | BNS 303, BNSS 173, BSA 26 | Code, re-ingest; no re-embed for dates alone |
| CORP-04 no title | All 1,059 | BNS 303, BNSS 35, BSA 148 | Re-parse, re-embed, re-ingest |
| CORP-06 last section runs on | 4 Acts | BNSS 531, CrPC 484, BSA 170 | Same |
| CORP-09 embedding text built differently | 6 places in code | see section 3 | Code only |
| CORP-11 schedule columns | BNSS 366 of 398 rows; CrPC at least 59 of 479 | BNS 85, 65(1), 173 | Schedule re-parse, re-ingest; no re-embed |
| RET-03 128-token limit | 1,241 of 2,155 | BNS 2, BNSS 359, CrPC 167 | PR 8 decides; re-embed |
| **CORP-12 (new)** wrong text | 8 sections, plus BNSS 151 | BNS 4, IPC 2, BNSS 150 | Re-parse, re-embed, re-ingest |
| **CORP-13 (new)** BNS 106(2) not in force | 1 sub-section and its schedule row | BNS 106(2) | Code only; no re-ingest |
| CORP-05 missing schedule rows | 36 of 434 | BNS 303(2), 356(2), 78(2) | PR 14 |
| CORP-07 state amendments | CrPC 51; IPC 16 | CrPC 1, 2; IPC 103 | PR 14 |
| CORP-08 sleeps | every section | – | Code only; moved here from PR 13 |
| CORP-10 update stub | 1 function | – | PR 16, code only |

CORP-12 and CORP-13 are proposed numbers. They are not in the review yet.

## 3. Causes and fixes

### CORP-01: headings mixed into the text

- **Examples:** BNSS 35 ("without a When police warrant, arrest any person"), BNSS 50 ("may, Power to seize immediately after"), BNSS 332.
- **Cause:** `GazetteParser._extract_text` in `parsing/gazette_parser.py` reads each printed line across the whole page, so the narrow margin column is joined to the body. `_HEADER_RE` then accepts a stray heading fragment before the number (its `pfx` group).
- **BSA:** it uses another PDF library, so words are not mixed. Whole headings land in the wrong row instead: BSA 31 ends with its own heading and four others.
- **Real law text is also lost or moved.** BNSS 151 keeps 355 of about 1,390 characters, and the rest sits in BNSS 150. BNSS 150's own text is not in its row. The end of the illustration in BSA 18 is missing.
- **Fix:** a new reader for BNSS and BSA. Body text sits between 118 and 478 points across the page in 10-point type. Margin notes sit outside it in 8-point type. A section starts at its number at the left of the body, in strict number order. A note belongs to the section it starts beside, and notes that only cite an Act ("1 of 1871.") are dropped.
- **Trial result:** `read_by_position` in the measuring script does this. It is a trial, not production code.

### CORP-02: page headers

- **Examples:** BNSS 1, BNSS 14, BSA 31. BSA's 39 includes leftovers such as "[Part II"; the review counted 32 with a narrower pattern.
- **Also found:** bare page numbers inside sentences, in 68 BNS, 23 IPC and 60 CrPC sections (BNS 2, IPC 55, CrPC 24).
- **Cause:** `trim_trailing_furniture` in `parsing/section_boundary.py` only cleans the end of a section, so anything at a page break in the middle stays.
- **Fix:** drop the page header and page number by position, before sections are split. Fail the ingest if a header pattern is still found.

### CORP-03: start dates

| Act | Stored start | Commenced |
|---|---|---|
| BNS | 2025-10-06 | 2024-07-01 |
| BNSS, BSA | 2023-12-25 | 2024-07-01 |
| IPC | 1862-01-01 | 1862-01-01 |
| CrPC | 1974-04-01 | 1974-04-01 |

- **Cause:** `resolve_valid_from` in `versioning.py` prefers `content_as_on`, the date the PDF was consolidated, over the commencement date. `acts_seed.py` already holds the right dates.
- **Fix:** use the commencement date for the start. Keep `content_as_on` as the record of how current the text is. A test in `tests/integration/test_corpus.py` expects the old order and must change with it.
- **Do this first: the ingest code would damage the data.** `ingest_act` treats any changed start date as a new version of the law.
  - BNS moves back in time, so each old row would end on 2024-07-01, before its own start, and a second version would be added.
  - BNSS and BSA would keep their garbled rows as the law from 2023-12-25 to 2024-07-01, and all 701 sections would get a second version, as if amended.
  - **Fix:** when the stored row came from the same PDF (same `source_sha256`), correct its date in place. The same document read better is not a new law. This needs an integration test.
- **IPC and CrPC stay searchable (decided by the owner on 2026-12-31).** An end date would hide them from every undated question, so they get none. They are labelled from `repealed_on`, which the `acts` table already has. The incident date filter already picks the right codes. This replaces the review's proposal to close them at 2024-06-30.
  - **IPC label:** "repealed from 1 July 2024; still applies to offences committed before then (BNS 358)".
  - **CrPC label:** "repealed from 1 July 2024; still applies to appeals, applications, trials, inquiries and investigations already pending then (BNSS 531)". **The data lead must confirm this wording.**
  - **Why they differ:** BNS 358(2) keeps the IPC for offences committed before the repeal. BNSS 531(2)(a) keeps the CrPC for proceedings pending on 1 July 2024, whatever the date of the offence.
- **Limit that remains:** a past date still returns today's IPC and CrPC text, amendments included. The review does not ask PR 6 to fix that.
- **Date source:** three notifications dated 23 February 2024, all appointing 1 July 2024, in Gazette CG-DL-E-24022024-252353.

| Act | Notification | Exception |
|---|---|---|
| BNSS | S.O. 848(E) | The First Schedule entry for BNS 106(2) |
| BSA | S.O. 849(E) | None given |
| BNS | S.O. 850(E) | Section 106(2) |

- Record the notification, Gazette number, date and file hash for each Act in `provenance.json`, as a new commencement field beside `content_as_on`.
- The owner is saving the PDF to `scratch-backup\criminal-law-sources\`. It was not there when this was written. The details above come from the owner; only S.O. 850(E) could be checked, against the footnote in the BNS PDF. Check all three against the Gazette before using them.

### CORP-04: missing titles

- **Cause:** `GazetteParser._find_candidates` always sets `section_title=None`.
- **Fix for BNSS and BSA:** the margin notes from the new reader. The longest is 158 characters, and the column holds 500.
- **Fix for BNS:** titles are printed in the text. They can be read for 355 of 358 sections. BNS 336 and 338 only miss because of text before the number, and BNS 4 is CORP-12. The table of contents can check all 358.
- **Also:** 434 IPC and 514 CrPC titles run on into the law text (IPC 4, CrPC 1, CrPC 2), because `LegacyActParser` takes the rest of the line. Cut them at the dash.
- **Do not expect better search.** An earlier test found that headings did not bring the failing questions into the top 6. This fixes what users read. `search_vector` includes the title, so measure full-text and embedding changes separately.

### CORP-06: the last section runs on

- **BNSS 531** is cut at 20,000 characters, inside the First Schedule. **CrPC 484** also contains the schedule. **BSA 170** contains the certificate form and the printer's digital signature. **BNS 358** ends with the Bill's Statement of Objects and Reasons.
- **Cause:** both parsers run the last section to the end of the file. `exclude_schedule_region` removes rows that start inside a schedule, but does not cut the section before it. BSA prints "THESCHEDULE" without a space, so it is not recognised.
- **Fix:** end the body at the first schedule heading or statement of objects, for all five Acts.

### CORP-09: embedding text

- **Cause:** the text to embed is built separately in `ingest.py` (twice), `admin_corpus.py`, `tasks/worker.py`, `scripts/reembed_corpus.py` and `retrieval_debug.py`. Only `admin_corpus.py` leaves out the title.
- **Fix:** one shared function. Leave out the title when the text already starts with it, as in BNS, IPC and CrPC.

### CORP-11: First Schedule columns

- **Cause:** `_boundaries_from_peaks` in `parse_bnss_schedule.py` splits halfway between two columns, so the last words of a wide column fall into the next one.
- **BNSS trial, splitting 3 points before each column:**

| | Now | Trial |
|---|---|---|
| Rows with more than a plain value in the cognizable column | 366 | 13 |
| Rows whose punishment lost its number | 97 | 0 |
| Rows stored | 398 | 395 |

- Of the 13, four are genuine conditions (BNS 67, 85, 238(a), 259(a)). The other nine hold two offences in one row, such as 106(1), and belong with CORP-05.
- **The three rows that drop out (65(1), 65(2), 233) are correct in the trial.** `complete_rows` rejects them: two are now longer than its 250-character limit, and 233 properly says "bailable or non-bailable". Measure the offence and punishment separately, and accept "According as…" values. All 398 are then kept.
- BNS 85 comes out complete in the trial. BNS 173 changes from unknown to non-cognizable, which matches the PDF.
- **CrPC has the fault too.** IPC 379 reads "Imprisonment for or fine", without "3 years". So do IPC 420 and 323.
- **The BNSS fix does not work for CrPC:** stored rows fall from 479 to 440. A second trial, which finds each column from the gaps between words, kept 472 and cut lost numbers from 59 to 12, but dropped 7 sections. CrPC also has hand-made corrections that match on the old text, so each must be checked again.
- **Recommendation:** fix BNSS in PR 6. Do CrPC as its own commit, and move it to PR 14 if any row is lost.

### CORP-12 (new): wrong text stored

| Section | What is stored instead |
|---|---|
| BNS 4, Punishments | Paragraph 4 of the Bill's Statement of Objects and Reasons |
| BNSS 150 | Part of section 151 |
| IPC 2, 3, 7, 8, 11 | Page footnotes with the same number, and text that follows them |
| IPC 69 | A state amendment (292-A) |

- **Cause:** `_dedupe_keep_longest`, in both parsers, keeps the longest text found for a number. A long footnote beats a short section. `is_footnote_shaped` misses footnotes that do not start in a known way.
- **Why nothing noticed:** the ingest gate checks that each number exists and that its text ends properly. It does not check that the text belongs to that number.
- **Fix:** accept sections only in printed order, and drop footnotes at the foot of the page before splitting. In the IPC, type size alone is not enough: too much of its text is 9-point for that to be footnotes only. Add the order check from the measuring script to the ingest gate.
- No golden or held-out question lists these sections as its answer, so no score would have shown it.

### CORP-13 (new): BNS 106(2)

**Status, confirmed by the owner on 2026-12-31:** BNS 106(2) is not in force. S.O. 850(E) of 23 February 2024 leaves it out of the 1 July 2024 commencement. The matching entry in the BNSS First Schedule (page 163 of the PDF) is not in force either.

**Decision:** show it as **"enacted, not yet in force"**, never as current law. A hit-and-run question gets 106(1).

- **Cause:** the database stores whole sections, so 106(2) is served as part of BNS 106. Its schedule row is stored as an ordinary row: 10 years, cognizable, non-bailable.
- **Fix, with no migration:** one recorded list of provisions not in force, with the source and date. These places use it:
  - **Section text and cards:** the text stays complete, and 106(2) carries the label.
  - **Text given to the model:** 106(2) is left out, so it cannot be used in an answer.
  - **Section lookup:** a lookup that names "106(2)" returns 106(1).
  - **Citation check:** an answer citing 106(2) as current law loses that citation.
  - **Punishment check:** 106(2)'s ten years cannot confirm a claimed punishment. Today it can, because the check reads the whole section.
  - **Bail and arrest data:** the 106(2) row is labelled and never used as the result for BNS 106.
- **Tests:** one for each place above, with mocked model replies. No golden or held-out question expects BNS 106, so add a hit-and-run question as a development check.
- When 106(2) is brought into force, its entry gets a start date instead of being deleted, so past dates stay right.

### RET-03: the 128-token limit

- **Cause:** the bundled model's tokenizer stops at 128 tokens, 126 of them usable. The `[:2000]` cut in the code comes later than that, so it changes nothing.
- **Measured:** 1,241 of 2,155 sections exceed it, and 44.1% of all text is embedded. The review says 48%, but its method is not recorded, so it could not be repeated. Counting only the first 2,000 characters of each section gives 53.0%.

| Act | Over the limit | Embedded now | After cleaning |
|---|---|---|---|
| BNS | 194 of 358 | 48.7% | – |
| BNSS | 325 of 531 | 34.6% | 47.8% |
| BSA | 83 of 170 | 37.6% | 53.1% |
| IPC | 274 of 563 | 61.7% | – |
| CrPC | 365 of 533 | 42.3% | – |

- Cleaning helps because the schedules and junk go, but 318 BNSS sections still exceed the limit. The fix stays in PR 8, which compares models and chunking on the clean text.

### Findings that stay in other PRs

- **CORP-05 (PR 14):** easier after CORP-11. In the trial, most of the 36 rows have clean text but hold more than one cognizable value, often because a second offence has no number of its own. Split them on the second cognizable value, then type only what is left.
- **CORP-07 (PR 14):** `find_and_exclude` in `state_amendments.py` only removes whole added sections, not notes at the end of a national section.
- **CORP-08:** two `asyncio.sleep(0.7)` calls in `ingest.py`. Delete them here, because they add about 25 minutes to the production re-ingest.
- **CORP-10 (PR 16):** no change to the plan.

## 4. Can the parser read IT Act footnotes into dated versions? (PR 7b)

**Not as proposed for PR 6. Footnotes alone are not enough either, but the PDFs already downloaded are.**

**The source is better than expected.** The new India Code PDF in `it-act-sources` is "As on the 27th June, 2025" and already includes the Jan Vishwas changes, with 66A shown as omitted. PR 7b's plan to apply them by hand should be dropped.

**What the footnotes give:** there are 115 amendment footnotes. 108 have a "w.e.f." date, and the other 7 are for the Schedules.

| Footnote type | Count | Can the old text be rebuilt? |
|---|---|---|
| Substituted, old words quoted | 44 | Yes |
| Inserted | 28 | Yes, by removing the marked words |
| Omitted, old words quoted | 6 | Yes |
| Substituted, old words not given | 30 | No |
| Omitted, old words not given | 7 | No |

Of the 14 footnotes dated 30-11-2023, 5 do not give the old words. So footnotes supply dates, and earlier PDFs supply the text.

**Recommended method:**

- From 30-11-2023: the text of the 2025 PDF.
- Before that: the text of `documents/it_act_2000_updated.pdf`, already in the repository, which stops at 2017.
- Store two versions only for sections with a 30-11-2023 footnote, and for 66A. Do not rebuild 2009 or older versions unless someone needs them.
- Check each pair against the Jan Vishwas Schedule.

**What the parser needs:**

1. **Small raised numbers read as footnote marks.** Today "²66A." is read as section "266A", so 66A keeps only its contents-page line. Marks are 7-point and text is 11-point, so size tells them apart. The IPC has the same case at 138A.
2. **A footnote reader** that joins wrapped lines, follows "ibid." (45 footnotes) and links each mark to its `[…]`.
3. **Contents page support.** `toc.py` cannot find where this one ends, so the ingest gate would block the Act.
4. **Longer repeal notes.** Section 50 is not marked as omitted.
5. **Several versions from one ingest.** `ingest_act` gives a whole Act one start date. PR 6 should pass the start date per section, so PR 7b does not have to change the ingest again.

**Check the 43A date.** The DPDP notification takes effect eighteen months from its publication. It is dated 13 November 2025, but its gazette number and signature are dated 14 November. The end date could be 13 or 14 May 2027.

## 5. Order of work

One commit each, with its tests. Steps 1 to 3 come first because later steps rely on them.

1. `fix(corpus): correct dates in place when the source is unchanged` (CORP-03, ingest)
2. `refactor(corpus): parse bnss and bsa by page position` (CORP-01, CORP-04)
3. `fix(corpus): read sections in printed order and drop footnotes` (CORP-12)
4. `fix(corpus): strip page headers and numbers and fail ingest if found` (CORP-02)
5. `fix(corpus): stop the last section before the schedules` (CORP-06)
6. `feat(corpus): store clean titles for all five acts` (CORP-04)
7. `fix(corpus): use commencement dates for validity` (CORP-03)
8. `fix(corpus): share embedding text between ingest and admin` (CORP-09)
9. `fix(corpus): keep bnss schedule words in their own column` (CORP-11)
10. `fix(corpus): keep crpc schedule words in their own column` (CORP-11, may move to PR 14)
11. `perf(corpus): remove leftover ingest sleeps` (CORP-08)
12. `fix(api): never serve bns 106(2) as current law` (CORP-13)
13. `feat(web): label repealed acts and provisions not in force` (CORP-03, CORP-13)

`KNOWN_TRUNCATION_EXCEPTIONS` in `ingest_sections.py` lets 50 flagged sections through. It should be empty for BNSS and BSA afterwards, and shorter for the rest.

**Effort:** 5 to 6 working days. The review planned 3 to 4. The extra time is for CORP-12, the ingest change, the CrPC schedule, and the 106(2) and repeal labels.

## 6. How each part is checked

**Offline, with no database and no Groq:**

- Section and title counts, page headers, order, last sections and dates, from the measuring scripts
- No law text lost: every line of the PDF ends up in a body, a title, or the list of dropped lines
- IPC, CrPC and BNS: list every changed section and explain each change
- Schedule rows: compare all BNSS and CrPC rows before and after
- 20 sections and the changed schedule rows against the PDFs, by the data lead

**Needs a local test database, still no Groq.** The owner allowed this on 2026-12-31 for the trial re-ingest and the golden set. Never production: use the local test container, with no `.env` present.

- A trial re-ingest over a copy of today's rows, to prove the dates are corrected in place
- Golden Recall@5 (0.909) and MRR (0.735), and the trace
- BSA 26 for "What is a dying declaration?"
- The `as_of` theft searches in PR 6's acceptance
- BNS 106: 106(2) is labelled on the card, and is not in the text given to the model

**Needs Groq:** about 250 requests, or 500 with a second round. This matches the plan.

| Set | Requests for one round |
|---|---|
| Held-out questions | 136 |
| Golden questions and conversations | about 90 |
| Complaint narratives | about 24 |

Section names come from PR 5b's cached replies, so each question costs one new gate call. Running before PR 9b does not change this. The hit-and-run check adds a few requests, within the same range. Three keys allow 270 requests a day, so one round takes a day.

**Daily answer capacity:** not changed by PR 6. It stays at about 20 answers a day per key until PR 9b, which now comes one PR later. Clean text may change tokens per answer, so measure that in the same run.

## 7. What the owner must do

**Before the work starts:**

- Save the Gazette PDF to `scratch-backup\criminal-law-sources\`

**Decided on 2026-12-31:** BNS 106(2) is not in force; IPC and CrPC stay searchable with a label; a local test database may be used; the commencement source is recorded above.

**After the merge, in this order:**

1. Back up production.
2. Check that the `acts` rows hold the right `commenced_on` and `repealed_on`. Ingest does not update an existing row.
3. Run the ingest **without** `--resume`. That option skips a section whose text is unchanged, even if its title is new.

   ```
   python -m scripts.ingest_sections --all
   python -m scripts.ingest_offence_attributes
   python -m scripts.ingest_bnss_offence_attributes
   ```

4. Check that there are still 2,155 current sections, that every BNS, BNSS and BSA row starts on 2024-07-01, and that none has a second version.
5. Open a few source cards, including BNS 4 and BNS 106. Do not run the golden set against production.

The ingest saves every 50 sections, so users can see a mix of old and new text while it runs. Choose a quiet time. The page's temporary fixes for dates and schedule text stay until PR 9a.

**From the data lead:** the CrPC label (section 3, CORP-03), the 20 sections, the changed schedule rows, and the eight sections in CORP-12.
