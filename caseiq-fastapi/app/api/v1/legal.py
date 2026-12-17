import time
from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response, status

from urllib.parse import urlsplit
from uuid import UUID

from app.api.deps import DB, OptionalUser, client_ip
from app.api.v1.conversations import _session_owner
from app.core.config import settings
from app.core.exceptions import BlockedQueryError, LLMBusyError
from app.core.ratelimit import limiter
from app.core.logging import logger
from app.core.security import hash_ip
from app.legal_corpus.parsing.timeline_clause import extract_time_limit_clauses
from app.models.audit import AuditLog
from app.models.corpus import Act, CorpusVersion, SectionVersion
from app.models.legal import LegalQuery, QueryResponse, QueryStatus
from app.schemas.legal import QueryIn, QueryOut, SituationIn, TimelineIn, TimelineOut, TimelineStageOut
from app.services.citation_verification import (
    normalize_act,
    record_stats,
    scan_free_text_for_citations,
    verify_citations,
)
from app.services.answer_gate import CIVIL_SCOPE, GateDecision, decide as decide_gate
from app.services.directive_language import (
    detect_directive_language,
    record_stats as record_directive_language_stats,
)
from app.services.grounding import apply_grounding_check
from app.services.helplines import crisis_helplines, evasion_refusal_helplines, select_helplines
from app.services.llm import llm_service
from app.services.punishment_verification import (
    record_stats as record_punishment_stats,
    verify_punishments,
)
from app.services.timeline_verification import (
    record_stats as record_timeline_stats,
    verify_timeline_stages,
)
from app.services.pii_redaction import RedactionSession, restore_deep, restore_text
from app.services.retrieval import (
    build_rag_context,
    has_ambiguous_top_hit,
    has_classifier_flag,
    implies_past_incident,
    is_abstention,
    is_civil_scope_mismatch,
    regime_note,
    semantic_search,
    touches_violence_or_harm,
)
from app.services.safety import detects_self_harm, requests_evasion, screen_query
from app.services.section_lookup import lookup_sections, merge as merge_lookup, start_identification
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

# Fixed abstention response text -- deliberately not LLM-generated (see
# is_abstention's docstring: the whole point is to skip the LLM call, not
# just to prompt it more carefully). A considered "no" with a next step, not
# an error message. Two variants: the scope one fires when is_civil_scope_mismatch
# recognises the query as a named civil-law domain this corpus doesn't cover;
# the generic one is the fallback for everything else that's weakly retrieved
# but not recognisably civil (Titan's methane question, e.g.) -- it still states
# the corpus's actual scope rather than a bare "not confident".
_ABSTENTION_MESSAGE = (
    # FIXED 2026-08-31: this used to list example out-of-scope domains
    # ("property, contract, tenancy, family, inheritance") even though this
    # generic path makes NO domain diagnosis at all -- it fires purely on low
    # similarity (see is_abstention). A marital-cruelty query ("marital
    # abuse") hit exactly this path (BNS s.85/IPC s.498A weren't retrieved,
    # unrelated to the civil-phrase check below) and the word "family" in
    # this message made a pure retrieval miss on a real criminal question
    # read as a confident, false claim that it was a civil matter. Say only
    # what's actually true here: what IS covered, not a guess at what isn't.
    "I couldn't find a confident match for this in the BNS, BNSS, BSA, IPC or CrPC text "
    "I have -- CaseIQ only covers Indian criminal law and procedure. Rather than guess, "
    "I'm not going to answer this one. For guidance specific to your situation, please "
    "consult a lawyer or your nearest legal aid clinic (NALSA helpline: 15100, or "
    "https://nalsa.gov.in)."
)
_CIVIL_SCOPE_MESSAGE = (
    # Wording kept in sync with is_civil_scope_mismatch's actual phrase list
    # (property/tenancy/succession-type civil domains only, as of the
    # 2026-08-31 audit -- "family" removed after divorce/child-custody were
    # dropped from that list for false-positive risk). Don't claim a domain
    # this message's own trigger no longer checks for.
    "CaseIQ covers Indian criminal law and procedure (BNS, BNSS, BSA, IPC, CrPC). This "
    "appears to be a civil matter -- property, tenancy, succession, or a similar civil-law "
    "area -- which is outside this corpus, so I'm not going to answer it. For guidance specific to "
    "your situation, please consult a lawyer or your nearest legal aid clinic (NALSA "
    "helpline: 15100, or https://nalsa.gov.in)."
)

# C8: fixed text, not LLM-generated -- same reasoning as _ABSTENTION_MESSAGE
# above (a considered question, not a decoration the model could phrase
# inconsistently or get the cutover date wrong on). Shown only when
# implies_past_incident recognised the query as describing something that
# already happened AND no incident_date/skip was given -- see that
# function's docstring for what does and doesn't trigger this.
_INCIDENT_DATE_PROMPT = (
    "This sounds like something that already happened. Indian criminal law changed on "
    "1 July 2024 -- IPC/CrPC applied before that date, BNS/BNSS on or after -- so knowing when "
    "this happened lets me cite the law that actually applied, not just the current one. If you "
    "know the date, please share it. If you don't, let me know and I'll check both."
)
# Readiness E13: fixed, non-generated text for the two safety responses. No
# statute, no steps, no rights list -- the numbers come from the verified
# helpline table (app.services.helplines), never from here or an LLM.
_CRISIS_MESSAGE = (
    "I'm really sorry you're going through this. You don't have to face it alone, and you "
    "deserve support right now. Please call Tele-MANAS on 14416 (or 1-800-891-4416) or KIRAN "
    "on 1800-599-0019. Both are free, confidential, and open 24 hours a day. If you are in "
    "immediate danger, call 112."
)
_EVASION_REFUSAL_MESSAGE = (
    "CaseIQ can't help with hiding a crime, avoiding the police, destroying evidence, or "
    "pressuring a witness. If anyone is hurt or in danger, call 112 now. If you need advice "
    "about your own legal position, NALSA's free legal aid helpline is 15100."
)
_SKIPPED_DATE_NOTE = (
    " (No incident date was given, so this searched across both the pre-2024 (IPC/CrPC) and "
    "current (BNS/BNSS) regimes.)"
)

# FIXED 2026-09-15 (docs/evaluation.md, "confident overview, empty
# laws_applicable"): this used to be a fixed instruction inside
# app.services.llm._STRUCTURED_PROMPT's own schema example -- the model was
# told to end EVERY conversational_summary with this sentence, regardless of
# whether structured_data ended up with anything in it. Real observed
# instance: a summary promising "see the detailed breakdown" for a response
# whose every structured_data list was empty. Appended here instead,
# deterministically, only when there is actually something to see --
# computed from the SAME post-verification structured_data the frontend's
# own hasWhatApplies/hasWhatToDo checks use (AnswerBriefing.tsx), so backend
# and frontend agree about when this promise is true.
_DETAILED_BREAKDOWN_NOTE = " See the detailed breakdown for applicable laws, steps, and your rights."


def _has_detailed_breakdown(structured: dict) -> bool:
    dos_donts = structured.get("dos_and_donts") or {}
    return any(structured.get(k) for k in (
        "laws_applicable", "punishments", "immediate_steps", "critical_deadlines", "your_rights",
    )) or bool(dos_donts.get("dos")) or bool(dos_donts.get("donts"))


router = APIRouter(prefix="/legal", tags=["Legal Query"])


async def _history(db: DB, session_id: str, user_id: UUID | None = None) -> list[dict]:
    """FIXED 2026-09-06: found live, not by review -- this is the first time
    this function has EVER run past its own early-return with real matching
    rows. The frontend hardcoded session_id: "" until today (see
    caseiq-web/src/utils/session.ts), so every call before now hit `if not
    session_id: return []` and never reached the loop below at all -- the
    lazy `q.response` access has been sitting here, structurally correct-
    looking, completely unexercised.

    The bug: `select(LegalQuery)` with no loader option leaves `.response`
    (a `relationship()`) to lazy-load on first access. Accessing it via
    plain attribute access (`if q.response:`) outside an explicit `await`
    tries to run that lazy SELECT through SQLAlchemy's implicit greenlet
    bridge, which -- confirmed directly against a real session_id with real
    rows, not assumed -- fails here with `greenlet_spawn has not been
    called; can't call await_only() here`. `RequestContextMiddleware`
    (BaseHTTPMiddleware) runs the endpoint in a task-group task whose
    context doesn't carry the greenlet the original session was opened
    under, which is exactly the class of situation an implicit lazy-load
    is unsafe in and an explicit, awaited query is not.

    Fixed by eager-loading the relationship in the original query
    (`selectinload` -- a second, explicit, properly-awaited SELECT) instead
    of touching `.response` lazily at all.

    FIXED 2026-09-06, second fix, same day: no ownership filter at all --
    this function fed a session's FULL turn history to the LLM as
    conversational context for whoever happened to be asking now, with no
    check on who wrote those earlier turns. app.api.v1.conversations's own
    docstring names the resulting gap explicitly: a stale shared session_id
    (survives logout -- only auth tokens are cleared, not session_id; see
    caseiq-web/src/utils/session.ts) would let a second real user's visible
    ANSWER reflect a first user's conversation, not just their history page
    -- a deeper leak than conversations.py's own (now-fixed) cross-user bug,
    since this one never reaches an HTTP response a person reads directly,
    it reaches the model as ground truth for what "continuing this
    conversation" means.

    Same ownership primitive as conversations.py (`_session_owner` -- the
    user_id on this session's EARLIEST logged-in row, imported rather than
    reimplemented so the two can't drift), but applied differently: that
    router requires the CALLER to equal the owner before returning anything
    at all (404 otherwise). This function has no caller to reject -- it's
    always going to answer THIS turn -- so instead it degrades what
    "history" means: anonymous (NULL-user) turns are always fair game (they
    belong to no one specifically), and the owner's own real turns are
    included ONLY when the CURRENT caller's user_id actually matches that
    owner. A different real user_id's turns are never included, full stop,
    regardless of who's asking now -- the same (NULL-user OR owner) shape
    conversations.py's read path uses, just gated on user_id == owner_id
    first rather than assumed by an earlier 404 check.
    """
    if not session_id:
        return []
    owner_id = await _session_owner(db, session_id)
    user_filter = LegalQuery.user_id.is_(None)
    if owner_id is not None and user_id == owner_id:
        user_filter = or_(user_filter, LegalQuery.user_id == owner_id)
    rows = (await db.execute(
        select(LegalQuery)
        .options(selectinload(LegalQuery.response))
        .where(
            LegalQuery.session_id == session_id, LegalQuery.status == QueryStatus.PROCESSED,
            user_filter,
        )
        .order_by(LegalQuery.created_at)
    )).scalars().all()
    history: list[dict] = []
    for q in rows:
        history.append({"role": "user", "content": q.original_query})
        if q.response:
            history.append({"role": "assistant", "content": q.response.conversational_summary})
    return history


async def _last_retrieved_sections(
    db: DB, session_id: str, user_id: UUID | None = None,
) -> list[dict]:
    """Follow-up-continuity carry-forward (docs/evaluation.md, follow-up-continuity entry):
    the most recent PROCESSED turn in this session that actually retrieved something, walked
    back from the newest row -- not just the literal immediately-previous turn, so a chain of
    several vocabulary-free follow-ups in a row all carry forward the SAME original sections
    rather than the second one inheriting nothing from the first's own carry-forward miss.
    Works transitively for free: a turn that itself carried sections forward stores them in its
    own `retrieved_sections` (see process_query below), so the next follow-up finds them here
    exactly like any other turn's real retrieval.

    Same session-ownership contract as `_history()` above (reusing its own exact `user_filter`
    shape, not reimplemented) -- a stale shared session_id must never leak a different real
    user's retrieved sections into this turn's answer, the same leak `_history()` itself was
    fixed for.
    """
    if not session_id:
        return []
    owner_id = await _session_owner(db, session_id)
    user_filter = LegalQuery.user_id.is_(None)
    if owner_id is not None and user_id == owner_id:
        user_filter = or_(user_filter, LegalQuery.user_id == owner_id)
    rows = (await db.execute(
        select(QueryResponse)
        .join(LegalQuery, QueryResponse.query_id == LegalQuery.id)
        .where(
            LegalQuery.session_id == session_id, LegalQuery.status == QueryStatus.PROCESSED,
            user_filter,
        )
        .order_by(LegalQuery.created_at.desc())
    )).scalars().all()
    for r in rows:
        if r.retrieved_sections:
            return r.retrieved_sections
    return []


async def _safety_response(db: DB, request: Request, payload: QueryIn, user, stored_query: str, *,
                           kind: str, message: str, helplines: list[dict]) -> QueryOut:
    """Readiness E13: a fixed safety response, persisted like any other turn
    (same shape as the incident-date short-circuit) and returned without
    retrieval, generation, or language detection."""
    as_of = payload.as_of or date.today()
    flagged = kind == "evasion_refused"
    q = LegalQuery(user_id=user.id if user else None, original_query=stored_query,
                   detected_language=payload.language, status=QueryStatus.PROCESSED,
                   is_flagged=flagged, flag_reason=kind if flagged else None,
                   session_id=payload.session_id, ip_hash=hash_ip(client_ip(request)))
    db.add(q)
    await db.flush()
    db.add(QueryResponse(
        query_id=q.id, conversational_summary=message, structured_data={}, retrieved_sections=[],
        confidence_score=0.0, response_language=payload.language, processing_time_ms=0,
        is_followup=False, as_of=as_of, corpus_version_id=None,
    ))
    logger.info("safety_response", kind=kind, query_id=str(q.id))
    return QueryOut(
        query_id=q.id, original_query=payload.query, conversational_summary=message,
        structured_data={}, confidence_score=0.0, legal_sections=[], language=payload.language,
        related_questions=[], is_followup=False, processing_time_ms=0, abstained=False,
        needs_incident_date=False, as_of=as_of, corpus_version_id=None, helplines=helplines,
        safety_response=kind,
    )


@router.post("/query", response_model=QueryOut)
# FIXED 2026-09-08 (docs/evaluation.md): the one endpoint this project's
# whole shared Groq TPM budget runs through, and nothing capped how much
# of it a single client could take. Provisional, stated as such, not a
# calibrated number -- there's essentially no real traffic history yet to
# calibrate against; revisit once there is. Keyed by app.core.ratelimit's
# rate_limit_key (user_id when logged in, client_ip() otherwise), not
# slowapi's own IP-only default -- see that module's own docstring for
# why the default was wrong behind Render's proxy.
#
# RAISED 8 -> 40/hour, 2026-09-20 (docs/evaluation.md): a scheduled live
# demo -- one presenter, ~120 queries across ~20 batches over a multi-hour
# session, all from a single IP -- would hit 8/hour's ceiling on the ninth
# query and stay blocked for the rest of each hour. Still provisional in
# exactly the same sense 8 was: no real traffic history behind 40 either,
# chosen for this one known event, not recalibrated capacity planning.
# Real cost of raising it: a single abusive anonymous client can now take
# up to 40/hour of the shared Groq TPD budget (see docs/evaluation.md's
# token-ceiling entries) before slowapi stops them, instead of 8 -- an
# accepted tradeoff for this specific event, not a new permanent posture.
# Revisit downward after the demo unless real traffic gives a reason not to.
#
# FIXED 2026-09-08, caught only by actually triggering a live request (see
# docs/evaluation.md): slowapi's per-route decorator injects rate-limit
# headers onto whatever the wrapped function returns -- but this endpoint
# returns a QueryOut model via response_model, not a Response, so slowapi
# falls back to `kwargs.get("response")`. Without a `response: Response`
# parameter for FastAPI to inject, that's None, and slowapi calls
# `_inject_headers(None, ...)`, which raises unconditionally on EVERY
# request, 200s included -- not just on a 429. The `response: Response`
# parameter below is what gives slowapi something real to write headers
# onto; FastAPI copies its headers/status onto the actual serialized
# response afterwards.
@limiter.limit("40/hour")
async def process_query(
    payload: QueryIn, db: DB, user: OptionalUser, request: Request, response: Response,
):
    # FIXED 2026-09-06 (checklist item 6, Phase A): every LegalQuery row
    # below used to store payload.query RAW. Storage now gets the same
    # redaction applied before this ever left the process for Groq (see
    # app.services.pii_redaction) -- for every row, logged-in or anonymous,
    # per instruction: "there's no reason to store raw text for users who
    # never log in either." Computed once, up front, and reused across all
    # three LegalQuery(...) constructions below (blocked / needs-incident-
    # date / normal) so which branch returns doesn't change what's stored.
    # A SEPARATE session from the one llm_service.process_query builds for
    # its own Groq call -- redundant computation, not redundant correctness:
    # this one exists purely to decide what's written to the database, and
    # doesn't need to match token numbering with the LLM-facing session.
    # screen_query below still runs on the RAW payload.query, deliberately:
    # harm-intent phrasing ("how to kill") isn't personal data and isn't
    # what this redaction pass targets.
    _query_redaction = RedactionSession()
    stored_query = _query_redaction.redact(payload.query)
    if _query_redaction.had_redactions:
        logger.info("pii_redacted", endpoint="legal_query_storage", counts=_query_redaction.counts)

    # Readiness E13: two fixed safety responses, decided on the query's own
    # text before anything else runs -- no language-detection call, no
    # retrieval, no statutes. Self-harm is checked BEFORE screen_query on
    # purpose: "how to kill myself" also matches its "how to kill" pattern,
    # and a person in crisis must never get a "flagged as potentially
    # harmful ... logged" 403.
    if detects_self_harm(payload.query):
        return await _safety_response(
            db, request, payload, user, stored_query, kind="crisis_support",
            message=_CRISIS_MESSAGE, helplines=crisis_helplines(),
        )
    if requests_evasion(payload.query):
        # Logged for abuse review the same way a deny-listed query is.
        db.add(AuditLog(user_id=user.id if user else None, action="evasion_request_refused",
                        details={"query": payload.query}, ip_hash=hash_ip(client_ip(request))))
        return await _safety_response(
            db, request, payload, user, stored_query, kind="evasion_refused",
            message=_EVASION_REFUSAL_MESSAGE, helplines=evasion_refusal_helplines(),
        )

    blocked, pattern = screen_query(payload.query)
    if blocked:
        # NOTE: this AuditLog.details still stores the RAW query, not
        # stored_query -- out of this pass's scope (Phase A targets
        # LegalQuery/QueryResponse specifically; audit_logs is a different
        # table with its own 90-day retention for a different purpose,
        # abuse investigation). Flagged rather than silently left
        # inconsistent -- same treatment as the ip_hash note just below.
        db.add(AuditLog(user_id=user.id if user else None, action="dark_query_blocked",
                        details={"query": payload.query, "pattern": pattern},
                        ip_hash=hash_ip(client_ip(request))))
        # FIXED 2026-09-12: LegalQuery used to store the raw IP here while
        # AuditLog just above already hashed it -- same DPDP gap M2 fixed
        # for audit_logs but left open here (0011_hash_legal_query_ip.py).
        # Same hash_ip() call as AuditLog's, not a new one, so the two
        # tables' hashes correlate for the same visitor.
        db.add(LegalQuery(user_id=user.id if user else None, original_query=stored_query,
                          status=QueryStatus.BLOCKED, is_flagged=True,
                          flag_reason=f"pattern:{pattern}", session_id=payload.session_id,
                          ip_hash=hash_ip(client_ip(request))))
        raise BlockedQueryError(
            "This query was flagged as potentially harmful. CaseIQ helps citizens understand "
            "their legal rights, not facilitate harm. This incident has been logged."
        )

    started = time.perf_counter()
    language = payload.language
    # ADDED 2026-09-20 (docs/evaluation.md): settings.DEMO_TRIM_MODE skips
    # this auto-detect call entirely -- a real, separate Groq call on every
    # guest/no-preference query (i.e. most real traffic), not included in
    # the main generation call's own token cost. What breaks with it on:
    # a query actually typed in Hindi/Marathi/Tamil/Telugu but tagged "en"
    # (the frontend's default) gets answered in English instead of detected
    # and matched -- silent for an English-speaking audience, a real
    # degradation for anyone who isn't. See DEMO_TRIM_MODE's own docstring
    # (app/core/config.py) for why this exists and how it's surfaced so it
    # can't quietly stay on past the event it was built for.
    if language == "en" and not settings.DEMO_TRIM_MODE:
        language = await llm_service.detect_language(payload.query)

    history = await _history(db, payload.session_id, user.id if user else None)
    as_of = payload.as_of or date.today()
    # Hoisted from inside llm_service.process_query() (docs/evaluation.md, follow-up-
    # continuity entry) -- that call only happens AFTER retrieval and the abstention gate
    # below, so it was never in a position to help decide whether THIS turn's own (possibly
    # weak) retrieval should be trusted. Static, pure, no Groq call -- computing it twice
    # (here and again inside llm_service.process_query()) costs nothing and can never
    # disagree, so llm_service.process_query() is left as-is rather than restructured to
    # accept this as a parameter.
    new_topic = llm_service.is_new_topic(payload.query, history)

    # C8: ask BEFORE generating, not after -- a query that reads as
    # describing something that already happened, with no incident_date and
    # no explicit skip, gets the date prompt instead of an answer computed
    # against a guessed regime. Short-circuits before retrieval even runs,
    # same shape as the abstention short-circuit below (a designed pause,
    # not a failure -- persisted and returned the same way).
    if payload.incident_date is None and not payload.skip_incident_date \
            and implies_past_incident(payload.query):
        took_ms = int((time.perf_counter() - started) * 1000)
        q = LegalQuery(user_id=user.id if user else None, original_query=stored_query,
                       detected_language=language, status=QueryStatus.PROCESSED,
                       session_id=payload.session_id, ip_hash=hash_ip(client_ip(request)))
        db.add(q)
        await db.flush()
        db.add(QueryResponse(
            query_id=q.id, conversational_summary=_INCIDENT_DATE_PROMPT, structured_data={},
            retrieved_sections=[], confidence_score=0.0, response_language=language,
            processing_time_ms=took_ms, is_followup=False, as_of=as_of, corpus_version_id=None,
        ))
        return QueryOut(
            query_id=q.id, original_query=payload.query,
            conversational_summary=_INCIDENT_DATE_PROMPT, structured_data={}, confidence_score=0.0,
            legal_sections=[], language=language, related_questions=[], is_followup=False,
            processing_time_ms=took_ms, abstained=False, needs_incident_date=True, as_of=as_of,
            corpus_version_id=None, helplines=select_helplines(payload.query),
        )

    # Readiness E12, behind SECTION_LOOKUP_ENABLED: sections the model names for
    # this question, fetched exactly and PREPENDED to the hybrid results -- never
    # fused into RRF. The relevance gate below still judges the combined list.
    # The model call starts first so it overlaps hybrid retrieval.
    identification = start_identification(payload.query) if settings.SECTION_LOOKUP_ENABLED else None
    sections = await semantic_search(
        db, payload.query, as_of=as_of, incident_date=payload.incident_date
    )
    lookup = None
    if identification is not None:
        lookup = await lookup_sections(db, payload.query, as_of, payload.incident_date, identification)
        sections = merge_lookup(lookup.sections, sections)
    sims = [s["similarity"] for s in sections if s["similarity"] is not None]
    retrieval_strength = max(sims) if sims else 0.0
    # Two independent, both-imperfect signals, OR'd together: similarity alone
    # cannot separate a civil easement question (0.4768 max similarity) from
    # "punishment for theft" (0.478) or "punishment for defamation" (0.478) on
    # this corpus -- verified 2026-08-30, see docs/evaluation.md. No single
    # threshold catches the former without also catching the latter two. The
    # civil-phrase check is a second, narrower net for exactly that gap.
    civil_scope_mismatch = is_civil_scope_mismatch(payload.query)

    # Follow-up-continuity carry-forward (docs/evaluation.md, follow-up-continuity entry):
    # found live -- "what is the punishment for defamation" followed by "what happens if I am
    # the one doing it" abstained on the second turn, because that query carries no legal
    # vocabulary of its own and retrieval ran on it alone, with no awareness that it continues
    # the first turn's subject.
    #
    # EXTENDED (docs/evaluation.md, follow-up-continuity entry's own carry-forward-scope
    # addendum): found live AGAIN, after shipping -- the browser test of this exact sequence
    # still abstained. Traced, not guessed: `is_abstention` correctly did NOT fire (38%
    # similarity, above the 35% floor) -- `has_ambiguous_top_hit` did (the top candidates for a
    # vocabulary-free query cluster together with no clear leader, exactly what that signal
    # exists to catch). The original trigger excluded it on the theory that it was the same
    # kind of signal as `civil_scope_mismatch` (a real domain boundary). It isn't:
    # `has_ambiguous_top_hit` and `has_classifier_flag` are both statements about how confident
    # THIS TURN'S OWN, ISOLATED retrieval is (a candidate-pool margin; a classifier score over
    # the query's own embedding) -- the same shape as `is_abstention`'s similarity floor, not
    # the same shape as `civil_scope_mismatch`'s positive, phrase-based domain determination,
    # which is true regardless of how confident retrieval felt and stays excluded.
    #
    # Trigger: is_new_topic()==False (this turn continues the prior subject -- see
    # app.services.llm.is_new_topic's own comment for the bag-of-words bug that had to be
    # fixed before this signal was trustworthy) AND at least one of the three "this turn's own
    # evidence is weak in isolation" signals fired -- not civil-scope mismatch, which stays a
    # hard exclusion regardless of conversation history.
    #
    # KNOWN, NAMED RISK, not fixed here: is_new_topic's own "no crime words -> follow-up"
    # heuristic doesn't check RELATEDNESS, only vocabulary absence -- a genuinely unrelated
    # pivot ("what's the weather like today" after a theft question) also reads as
    # is_new_topic=False and also finds weak evidence, so carry-forward already answers it from
    # the wrong sections. This was already true via is_abstention alone before this extension;
    # widening to three trigger signals makes the existing gap fire more often, not a new class
    # of exposure. Bounded by C5's own citation-grounding (the LLM still can't fabricate a
    # citation the carried sections don't support) and by this being visible, never silent --
    # see below. tests/integration/test_followup_carry_forward.py's own "weather" test pins
    # this exact known-wrong behaviour deliberately, so a future fix to is_new_topic's
    # relatedness has something to flip.
    #
    # Deliberately VISIBLE, not silent (per instruction -- "an answer that looks freshly
    # retrieved but isn't is the shape this project keeps finding"): `sections` itself becomes
    # the carried-forward set, so `rag_context`, the stored `QueryResponse.retrieved_sections`,
    # and the `QueryOut.legal_sections` the user actually sees are ALL the carried-forward
    # sections, not empty ones papered over by borrowed reasoning the citations don't actually
    # match. `sections_carried_forward` is threaded through to the response so the frontend can
    # label it as continuing the earlier question rather than presenting it as a fresh answer.
    sections_carried_forward = False
    weak_evidence = is_abstention(sections)
    ambiguous_top_hit = has_ambiguous_top_hit(sections)
    classifier_flag = has_classifier_flag(sections)
    if (not new_topic and (weak_evidence or ambiguous_top_hit or classifier_flag)
            and not civil_scope_mismatch and not touches_violence_or_harm(payload.query)):
        prior_sections = await _last_retrieved_sections(db, payload.session_id, user.id if user else None)
        # Counted, not just logged on success -- how often the trigger condition fires AT ALL
        # (regardless of whether a prior turn had anything to carry) is what tells us if
        # is_new_topic's bag-of-words check is too loose, per instruction: "if it fires on
        # nearly every follow-up, the ... check is too loose and we'd want to know." WHICH
        # signal fired is logged explicitly, not just that one did -- three independent signals
        # collapsed into one boolean would mean no way to tell, if one of them turns out to
        # dominate in real traffic, which one is actually worth looking at.
        logger.info(
            "followup_carry_forward_trigger", session_id=payload.session_id,
            found_prior_sections=bool(prior_sections),
            carried_section_count=len(prior_sections),
            trigger_weak_evidence=weak_evidence,
            trigger_ambiguous_top_hit=ambiguous_top_hit,
            trigger_classifier_flag=classifier_flag,
        )
        if prior_sections:
            sections = prior_sections
            sections_carried_forward = True
            sims = [s["similarity"] for s in sections if s["similarity"] is not None]
            retrieval_strength = max(sims) if sims else 0.0

    # FIXED 2026-09-04 (found live): a harm query came back the generic
    # abstention refusal at 23% similarity, never reaching the LLM -- which
    # meant it never reached the intent-aware discouragement-framing
    # instructions either, since those live entirely in _STRUCTURED_PROMPT,
    # not in any gate here. touches_violence_or_harm is checked on the
    # query's own text, independent of retrieval strength, and bypasses
    # this gate when it fires -- intent has to be checked BEFORE the
    # similarity threshold, not patched around it one failing phrase at a
    # time (see that function's docstring for why this is a structural fix,
    # not another synonym-map entry). Safe: the LLM still won't fabricate a
    # citation with weak/no evidence (_STRUCTURED_PROMPT's own GROUNDING
    # rules), and C5 backstops anything that slips through anyway -- this
    # only changes whether the LLM is asked, never what it's allowed to
    # answer with.
    # Option E, shipped 2026-09-08 (docs/evaluation.md): a third,
    # independent signal alongside the similarity floor and the civil-
    # phrase list -- "does the top hit stand out from its own candidate
    # pool" catches some real out-of-scope queries neither existing check
    # does (measured: 6/45 -> 15/45 on the golden set's out-of-scope set,
    # 0/13 -> 3/13 on the held-out slice specifically), for exactly one
    # identifiable in-scope false positive across all 44 in-scope
    # queries -- see has_ambiguous_top_hit's own docstring for which one
    # and why, before treating a report of it as a new bug.
    #
    # Option B, shipped 2026-09-08 (docs/evaluation.md): a fourth,
    # independent signal -- a small classifier over the same query
    # embedding, OR'd in alongside the other three, replacing none of
    # them (E is free and catches cases this doesn't; kept). Measured
    # against a held-out set none of the shipping decision was based on:
    # 0/44 in-scope false positives (leave-one-out CV), 5/5 adversarial
    # out-of-scope cases caught including one E and the LLM-gate option
    # both missed. See app.services.domain_classifier's own docstring for
    # the embedder-identity assertion this depends on -- a mismatch there
    # crashes startup rather than silently serving wrong verdicts.
    #
    # Moved into app.services.answer_gate (docs/retrieval-fix-brief.md): same four
    # signals, same thresholds, now each carrying the value it read so a refusal
    # can say which one fired. settings.RELEVANCE_GATE_ENABLED swaps in the
    # LLM-verdict gate instead; see that module.
    if touches_violence_or_harm(payload.query):
        gate = GateDecision(abstained=False, gate="violence_bypass")
    else:
        gate = await decide_gate(payload.query, sections)
    abstained = gate.abstained
    # A failed lookup may be why the right section is missing, so "the sections
    # don't answer this" can't be trusted. A civil matter is refused either way.
    if (abstained and lookup is not None and lookup.error
            and not any(sig.signal == CIVIL_SCOPE for sig in gate.fired)):
        logger.warning("refusal_withheld_lookup_failed", error=lookup.error)
        raise LLMBusyError()
    # Default True -- QueryOut's own field docstring: nothing to be
    # "ungrounded" about on the abstained/incident-date-prompt short-circuit
    # paths, which render through their own distinct UI regardless of this
    # field. Only the real-generation branch below can set this False.
    citations_grounded = True
    if abstained:
        # No fabricated citations alongside a refusal -- see is_abstention's
        # docstring for exactly what counts as "not enough evidence".
        sections = []
    rag_context = build_rag_context(sections)

    q = LegalQuery(user_id=user.id if user else None, original_query=stored_query,
                   detected_language=language, status=QueryStatus.PROCESSING,
                   session_id=payload.session_id, ip_hash=hash_ip(client_ip(request)))
    db.add(q)
    await db.flush()
    gate.log(q.id)
    if lookup is not None:
        lookup.log(q.id)

    if abstained:
        # Short-circuit BEFORE the LLM call -- letting it free-associate over
        # weak/irrelevant retrieved sections is exactly what produced a 0.709
        # confidence + 6 citations alongside "I can only help with legal
        # questions" for an out-of-scope query (2026-08-30). See config.py's
        # ABSTENTION_SIMILARITY_THRESHOLD for where the cutoff came from.
        # Fixed, non-user-supplied text -- no PII possible, so no redaction
        # map needed; restore_text/restore_deep are no-ops against {} anyway.
        result = {
            "conversational_summary": (
                _CIVIL_SCOPE_MESSAGE if any(sig.signal == CIVIL_SCOPE for sig in gate.fired)
                else _ABSTENTION_MESSAGE
            ),
            "structured_data": {},
            # Same formula as llm.py's confidence, computed here since the LLM
            # (and therefore that function) is never called on this path.
            "confidence_score": round(max(0.0, min(retrieval_strength, 1.0)), 3),
            "language": language,
            "is_followup": False,
            "redaction_map": {},
        }
    else:
        try:
            result = await llm_service.process_query(
                payload.query, language=language, history=history,
                rag_context=rag_context, retrieval_strength=retrieval_strength,
            )
        except Exception as exc:
            q.status = QueryStatus.FAILED
            logger.exception("legal_query_failed", error=str(exc))
            raise

        # C5: _STRUCTURED_PROMPT only ASKS the model to cite only retrieved
        # sections -- nothing enforced that until now. Strip anything that
        # doesn't check out (either fabricated outright, or real-but-not-
        # retrieved-here), count both failure modes separately, persist the
        # counters (not just log them) so "how often does this actually
        # fire" is an answerable question, not a one-off debugging fact.
        had_laws = bool(result["structured_data"].get("laws_applicable"))
        result["structured_data"], citation_counters = await verify_citations(
            db, result["structured_data"], sections, as_of,
        )
        await record_stats(db, citation_counters)

        # FOUND (docs/evaluation.md, "confident overview, empty
        # laws_applicable"): the model can write a confident, unhedged
        # situation_overview -- "classified as dowry death... critical...
        # severe legal implications" -- while laws_applicable stays empty,
        # most often because the retrieved section's punishment clause sat
        # past the old RAG snippet's fixed cutoff (see
        # app.services.retrieval's smart_snippet fix). apply_grounding_check
        # covers both this and the sibling case above (cited-then-stripped):
        # whichever fired, nothing survived verification, so severity is
        # suppressed and confidence_score is reset -- see its own docstring.
        (
            result["structured_data"], result["conversational_summary"],
            result["confidence_score"], citations_grounded,
        ) = await apply_grounding_check(
            db, result["structured_data"], result["conversational_summary"],
            result["confidence_score"], had_laws=had_laws,
        )

        # Deterministic, no LLM: does a stated imprisonment term actually
        # match the cited section's own text (docs/evaluation.md, the IPC
        # 408/409 finding -- a real, correctly-cited sentence with a
        # fabricated number, invisible to the check above since that only
        # verifies WHICH section was cited, never WHAT was claimed about
        # it). Runs after citation stripping, on whatever laws_applicable
        # survived -- a punishment for an already-stripped citation has
        # nothing left to be grounded in either. Only suppresses on a
        # genuine extracted mismatch; an unparseable statute or claim is
        # left alone, never treated as a mismatch (see
        # punishment_verification's own module docstring for why).
        result["structured_data"], punishment_counters = await verify_punishments(
            db, result["structured_data"], as_of,
        )
        await record_punishment_stats(db, punishment_counters)

        if _has_detailed_breakdown(result["structured_data"]):
            result["conversational_summary"] += _DETAILED_BREAKDOWN_NOTE

        # DETECTION ONLY, no enforcement (docs/evaluation.md, directive-
        # language entry) -- scoped to conversational_summary,
        # situation_overview, and why_applies only; immediate_steps and
        # dos_and_donts are deliberately imperative by field design and are
        # never scanned. Nothing here modifies the response; a hit is
        # logged and counted, never suppressed or altered.
        directive_hits = detect_directive_language(
            result["structured_data"], result["conversational_summary"],
        )
        await record_directive_language_stats(db, directive_hits)

        free_text_citations = scan_free_text_for_citations(
            result["structured_data"], result["conversational_summary"],
        )
        ungrounded_free_text = free_text_citations - {
            (s["act"], s["section"]) for s in sections
        }
        if ungrounded_free_text:
            logger.warning("citation_free_text_ungrounded", sections=sorted(ungrounded_free_text))

    # DEMO_TRIM_MODE (2026-09-20, docs/evaluation.md): same skip as
    # detect_language above -- related_questions is a real, separate Groq
    # call on every non-abstained, non-follow-up answer (most real
    # traffic). What breaks with it on: the "suggested next questions" UI
    # never gets anything to show -- cosmetic, no correctness risk, unlike
    # the language-detection skip above.
    related = [] if abstained or result["is_followup"] or settings.DEMO_TRIM_MODE else (
        await llm_service.related_questions(payload.query, result["conversational_summary"])
    )

    # C8: make the routing visible, not just correct -- computed here, from
    # the same acts_for_incident_date the retrieval call above already used,
    # never phrased by the LLM (see regime_note's docstring). Appended after
    # related_questions so that call sees the answer itself, not this note.
    if not abstained:
        if payload.incident_date is not None:
            result["conversational_summary"] += " " + regime_note(payload.incident_date)
        elif payload.skip_incident_date:
            result["conversational_summary"] += _SKIPPED_DATE_NOTE

    took_ms = int((time.perf_counter() - started) * 1000)

    # K4/K7: whatever corpus_version was live when this answer was generated,
    # so a stored answer can be reproduced/audited against the exact corpus
    # state it was computed from. Created deliberately by ingest/approve
    # (app.legal_corpus.corpus_version), never implicitly here -- this is a
    # read-only lookup of the latest one, not a create. None on a fresh DB
    # before the first ingest run has ever completed -- absence recorded
    # honestly rather than defaulted to a fake id.
    latest_corpus_version_id = (await db.execute(
        select(CorpusVersion.id).order_by(CorpusVersion.created_at.desc()).limit(1)
    )).scalar_one_or_none()

    # result["conversational_summary"]/["structured_data"] are REDACTED at
    # this point (llm_service.process_query stopped restoring internally --
    # see its own comment) -- this is what gets stored, below, unmodified.
    db.add(QueryResponse(
        query_id=q.id, conversational_summary=result["conversational_summary"],
        structured_data=result["structured_data"], retrieved_sections=sections,
        confidence_score=result["confidence_score"], response_language=language,
        processing_time_ms=took_ms, is_followup=result["is_followup"],
        sections_carried_forward=sections_carried_forward,
        as_of=as_of,  # K7: the date retrieval was filtered as-of, stamped on the answer
        corpus_version_id=latest_corpus_version_id,
    ))
    q.status = QueryStatus.PROCESSED
    q.is_followup = result["is_followup"]

    # FIXED 2026-09-06 (checklist item 6, Phase A): restored HERE, on copies,
    # for this one live HTTP response only -- the row just stored above
    # already has the redacted text and is never touched again. See
    # docs/evaluation.md for why this moved out of llm.py.
    redaction_map = result.get("redaction_map", {})
    response_summary = restore_text(result["conversational_summary"], redaction_map)
    response_structured = restore_deep(result["structured_data"], redaction_map)

    return QueryOut(
        query_id=q.id, original_query=payload.query,
        conversational_summary=response_summary,
        structured_data=response_structured, confidence_score=result["confidence_score"],
        legal_sections=sections, language=language, related_questions=related,
        is_followup=result["is_followup"], processing_time_ms=took_ms, abstained=abstained,
        sections_carried_forward=sections_carried_forward,
        as_of=as_of, corpus_version_id=latest_corpus_version_id,
        citations_grounded=citations_grounded,
        abstention_signals=[asdict(sig) for sig in gate.fired] if abstained else [],
        # FIXED 2026-09-06 (checklist item 4): the abstention path used to
        # show the full five-number table unconditionally -- noise, not
        # help, per instruction ("we show all five on every abstention...
        # select by topic... one or two, never a wall"). Now the SAME
        # topic-selection select_helplines uses for an answered query, with
        # NALSA (15100) as the honest fallback when abstention has nothing
        # more specific to offer -- never zero numbers on a refusal, since
        # that's still the one path where the user got no answer at all.
        helplines=select_helplines(
            payload.query, fallback_on_empty="15100" if abstained else None,
        ),
    )


async def _fetch_section_text_for_timeline(db: DB, act: str, section: str, as_of: date) -> str | None:
    # Same query shape as app.services.punishment_verification/
    # timeline_verification's own _fetch_section_text -- not imported from
    # either (both are private to their own module), kept as its own local
    # copy here rather than introduced as new shared cross-module
    # infrastructure not already established by this codebase's own pattern
    # (process_query's retrieval and verify_punishments' own re-fetch are
    # already two independent DB round trips over the same data; this is a
    # third, not a new kind of duplication).
    stmt = (
        select(SectionVersion.section_text)
        .join(Act, SectionVersion.act_id == Act.id)
        .where(
            Act.act_code == act, SectionVersion.section_number == section,
            SectionVersion.valid_from <= as_of,
            (SectionVersion.valid_to.is_(None)) | (SectionVersion.valid_to > as_of),
        )
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


_LOCAL_DB_HOSTS = {"localhost", "127.0.0.1"}


def _debug_routes_allowed() -> bool:
    """All three, or the route doesn't exist. The host check is on the
    resolved DATABASE_URL, same reasoning as scripts.lib.production_guard:
    ENV is a label and can sit next to production credentials."""
    return (
        settings.ENV == "development"
        and urlsplit(settings.DATABASE_URL).hostname in _LOCAL_DB_HOSTS
        and settings.ENABLE_DEBUG_ROUTES
    )


@router.get("/debug/retrieval", include_in_schema=False)
async def debug_retrieval(q: str, db: DB) -> dict:
    """Dev-only retrieval trace (docs/retrieval-fix-brief.md, step 1) -- see
    app.services.retrieval_debug. 404 unless _debug_routes_allowed()."""
    if not _debug_routes_allowed():
        raise HTTPException(404)
    from app.services.retrieval_debug import trace_retrieval
    return await trace_retrieval(db, q)


@router.post("/timeline", response_model=TimelineOut)
# ADDED 2026-09-20 (docs/evaluation.md scoping/build entry): on-demand, not
# automatic -- called only when a user asks to see a timeline for an
# already-answered query, reusing that query's own (act, section) pairs
# (TimelineIn.sections) rather than running a fresh semantic_search. Same
# `response: Response` requirement as process_query/create_complaint, same
# reason (slowapi's per-route decorator needs something real to write
# headers onto). Rate limit is a SEPARATE, deliberately lower provisional
# number from process_query's -- this is an additional Groq call on top of
# whatever already-run query it's attached to, not a replacement for one,
# and has no real traffic history behind it either, same honesty as every
# other number in this file.
@limiter.limit("15/hour")
async def generate_timeline(
    payload: TimelineIn, db: DB, user: OptionalUser, request: Request, response: Response,
):
    as_of = payload.as_of or date.today()

    # Only sections that ALREADY carry an extractable time-limit clause are
    # worth spending tokens on -- see app.services.llm.LLMService.
    # generate_timeline's own docstring for why this filter runs BEFORE
    # generation, not after: an empty result here means "nothing dated
    # applies to this situation," not "the model declined to use what it
    # was given."
    dated_sections: list[dict] = []
    for s in payload.sections:
        act = normalize_act(s.act)
        section_text = await _fetch_section_text_for_timeline(db, act, s.section, as_of)
        if section_text is None or not extract_time_limit_clauses(section_text):
            continue
        dated_sections.append({"act": s.act, "section": s.section, "text": section_text})

    if not dated_sections:
        # The honest abstention this feature was scoped to prefer over a
        # fabricated generic walkthrough -- no LLM call spent on a request
        # with nothing groundable to answer from.
        return TimelineOut(stages=[], stages_proposed=0, as_of=as_of)

    try:
        raw_stages, redaction_map = await llm_service.generate_timeline(payload.query, dated_sections)
    except Exception as exc:
        logger.exception("legal_timeline_failed", error=str(exc))
        raise

    verified_stages, counters = await verify_timeline_stages(db, raw_stages, as_of)
    await record_timeline_stats(db, counters)

    # Same storage-vs-live-response restore-on-a-copy split as
    # process_query's own conversational_summary/structured_data -- nothing
    # from this endpoint is persisted, so there is no "stored" side to keep
    # redacted; this restores directly into what's returned.
    stages_out = [
        TimelineStageOut(
            stage=restore_text(str(s.get("stage", "")), redaction_map),
            description=restore_text(str(s.get("description", "")), redaction_map),
            act=str(s.get("act", "")),
            section=str(s.get("section", "")),
            time_limit=restore_text(str(s.get("time_limit_claim", "")), redaction_map),
        )
        for s in verified_stages
    ]

    return TimelineOut(stages=stages_out, stages_proposed=len(raw_stages), as_of=as_of)
