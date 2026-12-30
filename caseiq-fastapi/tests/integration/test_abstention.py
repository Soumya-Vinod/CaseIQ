"""The answer gate's checks that need no model (app.services.answer_gate.
early_refusal), on real retrieval: real DB, real embedding computation.

Written 2026-08-30 after finding the previous behaviour live: a query about
Titan's methane boiling point returned confidence_score=0.709 and 6
irrelevant citations alongside the LLM's own refusal text -- worse than no
abstention path at all, since it looked like a confident, cited answer.

Everything these checks let through is still judged by the model. The full
decision is covered by tests/test_answer_gate.py and test_legal_query_flow.py.
"""
from __future__ import annotations

from datetime import date

import pytest

from app.services.answer_gate import SIMILARITY_FLOOR, early_refusal
from app.services.embeddings import embedder
from app.services.retrieval import is_civil_scope_mismatch, semantic_search
from tests.integration.test_corpus import _make_act, _make_version

pytestmark = pytest.mark.integration

# FIXED 2026-09-06: this used to be a synthetic paraphrase of theft's
# definition alone -- a plausible-looking fixture that quietly never
# mentioned punishment at all. That's exactly what made
# test_on_topic_query_against_seeded_section_does_not_abstain fail for a
# reason that had nothing to do with the gate: "what is the punishment
# for theft of property" AND-searches punishment & theft & property, and no
# paraphrase missing the word "punished" can ever satisfy that, no matter
# how correct the retrieval/abstention logic is. Two verbatim excerpts of
# real BNS 303 (definition + the punishment subsection), not a paraphrase --
# verified directly against the live corpus, same discipline already used
# for _CRUELTY_SECTION_TEXT below.
_SECTION_TEXT = (
    "Theft.--(1) Whoever, intending to take dishonestly any movable property out of the "
    "possession of any person without that person's consent, moves that property in order "
    "to such taking, is said to commit theft. ... (2) Whoever commits theft shall be "
    "punished with imprisonment of either description for a term which may extend to three "
    "years, or with fine, or with both."
)

# Real BNS s.85 text (Husband or relative of husband of a woman subjecting
# her to cruelty), verified against the live corpus. Used here, not a
# paraphrase, so this test seeds the actual provision the bug was about.
_CRUELTY_SECTION_TEXT = (
    "Husband or relative of husband of a woman subjecting her to cruelty.--Whoever, being "
    "the husband or the relative of the husband of a woman, subjects such woman to cruelty "
    "shall be punished with imprisonment for a term which may extend to three years and "
    "shall also be liable to fine."
)


async def _seed_one_theft_section(db):
    act = await _make_act(db, "TESTABSTAIN", commenced_on=date(2023, 1, 1))
    sv = await _make_version(db, act, "1", _SECTION_TEXT, date(2023, 1, 1))
    sv.embedding = await embedder.embed(f"Theft. {_SECTION_TEXT}")
    await db.commit()
    return act, sv


class TestEarlyRefusal:
    async def test_gibberish_for_this_corpus_is_refused_by_the_floor(self, db):
        await _seed_one_theft_section(db)

        query = "What is the boiling point of methane on Saturn's moon Titan?"
        refusal = early_refusal(query, await semantic_search(db, query))

        assert refusal.signal == SIMILARITY_FLOOR and refusal.value < refusal.threshold

    async def test_empty_corpus_is_refused(self, db):
        # No section seeded at all -- nothing for either the vector or the
        # keyword-fallback path to find.
        query = "What is the punishment for theft?"
        sections = await semantic_search(db, query)
        assert sections == []
        assert early_refusal(query, sections).signal == SIMILARITY_FLOOR

    async def test_on_topic_query_against_seeded_section_goes_to_the_model(self, db):
        await _seed_one_theft_section(db)

        query = "What is the punishment for theft of property?"
        sections = await semantic_search(db, query)

        assert sections != []
        assert early_refusal(query, sections) is None


class TestMaritalAbuseNotCivil:
    """Regression test for a real bug, found live 2026-08-31: a marital-abuse
    query was told this "falls under family law, outside the scope of the
    criminal statutes" -- factually wrong, BNS s.85 / IPC s.498A (cruelty by
    husband or relatives) are criminal provisions squarely on point and are
    in the corpus. Two distinct causes, both covered here:
      1. is_civil_scope_mismatch's phrase list must never match a marital/
         domestic-cruelty query (it didn't, even before the fix -- the false
         claim came from the generic abstention message's own wording,
         fixed separately in app/api/v1/legal.py).
      2. the similarity gate of that time ignored a real full-text match
         (BNS 85/IPC 498A) because unrelated vector-only candidates scored
         below its threshold. The floor now is far lower, so a question like
         this always reaches the model.
    """

    async def _seed_cruelty_section(self, db):
        act = await _make_act(db, "TESTCRUELTY", commenced_on=date(2023, 1, 1))
        sv = await _make_version(db, act, "85", _CRUELTY_SECTION_TEXT, date(2023, 1, 1))
        sv.embedding = await embedder.embed(f"Cruelty. {_CRUELTY_SECTION_TEXT}")
        await db.commit()
        return act, sv

    async def test_marital_abuse_query_is_not_civil_scope_mismatch(self, db):
        for query in [
            "What can I do about marital abuse?",
            "My husband abuses me, what are my legal options?",
            "What is the punishment for marital abuse?",
        ]:
            assert is_civil_scope_mismatch(query) is False, query

    async def test_marital_abuse_query_retrieves_cruelty_section_and_goes_to_the_model(self, db):
        await self._seed_cruelty_section(db)

        query = "What can I do about marital abuse?"
        sections = await semantic_search(db, query)

        assert sections != []
        assert ("TESTCRUELTY", "85") in {(s["act"], s["section"]) for s in sections}
        assert early_refusal(query, sections) is None
