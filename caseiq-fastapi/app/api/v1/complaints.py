from datetime import date
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DB, OptionalUser
from app.core.config import settings
from app.core.exceptions import AppError, LLMBusyError, NotFoundError
from app.core.logging import logger
from app.core.ratelimit import limiter
from app.core.security import create_complaint_download_token, is_complaint_download_token
from app.models.complaint import Complaint, ComplaintStatus
from app.schemas.complaint import ComplaintIn, ComplaintOut, DraftEdit
from app.schemas.legal import HelplineOut
from app.services import complaint_letter
from app.services.answer_gate import CIVIL_SCOPE, GateDecision, decide as decide_gate
from app.services.helplines import crisis_helplines
from app.services.llm import llm_service
from app.services.pdf import generate_complaint_pdf
from app.services.retrieval import semantic_search
from app.services.safety import CRISIS_MESSAGE, detects_self_harm
from app.services.section_lookup import lookup_sections, merge as merge_lookup, start_identification

router = APIRouter(prefix="/complaints", tags=["Complaints"])

MEDIA_ROOT = Path("media")

# Ported from the retired Django backend's seed_disclaimers.py ('complaint'
# context) -- see docs/evaluation.md's disclaimer-language entry for the
# full scoping. English kept as this project's own already-shipped wording
# (shorter than Django's, unchanged here); hi/mr are Django's own real,
# already-written translations, copied verbatim, not newly translated here
# -- this project has no way to independently verify a fresh translation,
# but these were real content that existed and is worth not losing.
#
# ta/te are DELIBERATELY absent, not an oversight: Complaint.language
# (app/models/complaint.py) accepts any value ComplaintPage.tsx's own
# selector offers (en/hi/mr/ta -- see that component), and llm_service.
# detect_language separately supports 5 codes (adds te) -- but Django's
# disclaimers only ever covered 3. Porting closes the hi/mr gap, not the
# ta/te one; _DISCLAIMERS.get() falls back to English for any language
# without a real, verified translation on record, rather than ship no
# disclaimer at all or (worse) a machine-translated one never checked.
_DISCLAIMERS: dict[str, str] = {
    "en": ("DRAFT ONLY: for reference purposes. CaseIQ does not provide legal advice. "
           "Review with a qualified advocate before submission."),
    "hi": "⚠️ केवल मसौदा: यह शिकायत मसौदा केवल संदर्भ के लिए तैयार किया गया है। दाखिल करने से पहले किसी योग्य अधिवक्ता से समीक्षा करवाएं।",
    "mr": "⚠️ केवल मसुदा: हा तक्रार मसुदा केवल संदर्भासाठी तयार केला आहे। सादर करण्यापूर्वी योग्य वकिलाकडून तपासा।",
}


def _out(c: Complaint, *, download_url: str | None) -> ComplaintOut:
    return ComplaintOut(
        id=c.id, complaint_type=c.complaint_type, complainant_name=c.complainant_name,
        status=c.status, generated_draft=c.generated_draft, pdf_available=bool(c.pdf_path),
        download_url=download_url, disclaimer=_DISCLAIMERS.get(c.language, _DISCLAIMERS["en"]),
        legal_sections=c.retrieved_sections, grounded=bool(c.retrieved_sections),
    )


def _may_self_harm(payload: ComplaintIn) -> bool:
    """The same check as the Ask page, on each box the person writes freely in."""
    return any(detects_self_harm(text) for text in (
        payload.incident_description, payload.accused_details, payload.witnesses,
        payload.evidence_description, payload.relief_sought))


async def find_citations(db: DB, narrative: str) -> tuple[list[dict], GateDecision]:
    """The sections a draft may cite, found and judged as /legal/query does it
    (COMP-01). A refusal drops the citations, not the draft. An unreachable
    model is an error, never an uncited draft."""
    identification = start_identification(narrative, ask_risk=False)
    sections = await semantic_search(db, narrative)
    lookup = await lookup_sections(db, narrative, date.today(), identification=identification)
    sections = merge_lookup(lookup.sections, sections)
    gate = await decide_gate(narrative, sections)
    if gate.abstained and lookup.error and not any(s.signal == CIVIL_SCOPE for s in gate.fired):
        raise LLMBusyError()
    return ([] if gate.abstained else sections), gate


@router.post("", response_model=ComplaintOut, status_code=status.HTTP_201_CREATED)
# FIXED 2026-09-08 (docs/evaluation.md): second Groq-backed endpoint on the
# same shared TPM budget as /legal/query -- the retrieval+drafting call a
# few lines below runs through the identical llm_service. Provisional
# number, same as /legal/query's -- no real traffic history to calibrate
# against yet. Keyed by app.core.ratelimit's rate_limit_key, not slowapi's
# IP-only default -- see that module's own docstring for why.
#
# RAISED 8 -> 40/hour, 2026-09-20 (docs/evaluation.md): same live-demo
# reasoning as legal.py's process_query -- a single presenter, ~120 queries
# across a multi-hour session, all from one IP, would otherwise be blocked
# from the ninth query on. Still provisional, no more calibrated against
# real traffic than 8 was -- raised for a specific known event, not a
# general capacity judgment. Real cost: a single abusive anonymous client
# can now burn up to 40/hour of the shared Groq TPD budget before slowapi
# stops it, instead of 8 -- a real, accepted tradeoff for this one event,
# not a permanent security stance. Revisit downward after the demo unless
# real traffic gives a reason to keep it here.
#
# The `response: Response` parameter is required here too -- see the
# matching comment on app.api.v1.legal.process_query for why slowapi
# crashes on every request (not just a 429) without it, found only by
# actually triggering a live request against /legal/query first.
@limiter.limit("40/hour")
async def create_complaint(
    payload: ComplaintIn, db: DB, user: OptionalUser, request: Request, response: Response,
):
    # COMP-08: checked here, not in the schema, so the reply says why. India's
    # date, not the server's: just after midnight in India it is still the
    # day before in UTC.
    if payload.incident_date > complaint_letter.today_in_india():
        raise AppError("The incident date can't be in the future.", code="incident_date_in_future",
                       status_code=status.HTTP_422_UNPROCESSABLE_ENTITY)
    at_risk = _may_self_harm(payload)
    if at_risk:
        logger.info("safety_response", kind="crisis_support", endpoint="complaint")
    c = Complaint(user_id=user.id if user else None, **payload.model_dump())
    db.add(c)
    await db.flush()
    try:
        # GROUNDING: same retrieval /legal/query uses, run against the
        # incident narrative -- never client-supplied section numbers (see
        # app/schemas/complaint.py and the 0006_complaint_grounding migration
        # for why `applicable_sections` was removed from ComplaintIn). What
        # the drafting LLM is allowed to cite is decided here, before it ever
        # sees the incident text, not by trusting its own output afterward.
        # FIXED 2026-09-01, found testing against the real corpus (not
        # assumed): relief_sought describes the remedy being asked for
        # ("Registration of FIR and protection order"), not the underlying
        # offense. Its words ("FIR" -> expand_query_synonyms -> "information
        # in cognizable cases") systematically outranked the actual offense
        # sections for a real dowry-cruelty narrative, surfacing CrPC 154/155
        # (FIR filing procedure) instead of BNS 85/86 (cruelty) -- confirmed
        # by comparing retrieval with/without this field. Retrieval must run
        # on what happened, not on what the complainant is asking for.
        narrative = " ".join(filter(None, [payload.incident_description, payload.accused_details]))
        sections: list[dict] = []
        confirmed = None
        if narrative.strip():
            sections, gate = await find_citations(db, narrative)
            gate.log()
            confirmed = complaint_letter.confirmed_by(gate.verdict, sections)
        c.retrieved_sections = sections

        # COMP-06/07: the letter is built from the form; the model only
        # supplies parts, each checked against the form (complaint_letter).
        # It may name only offence sections of the Act in force on the
        # incident date, and only the ones that match the offence.
        form = payload.model_dump()
        allowed = complaint_letter.citable(sections, payload.incident_date)
        try:
            parts = await llm_service.complaint_letter_parts(
                form, [{**s, "title_plain": complaint_letter.plain_title(s)} for s in allowed])
        except LLMBusyError:
            parts = None  # the user's own words, and the law left to confirm
        letter = complaint_letter.build(form, parts, allowed, complaint_letter.today_in_india(),
                                        confirmed)
        if letter.replaced:
            # Which parts said something the user did not; never the words themselves.
            logger.info("complaint_letter_part_replaced", parts=sorted(letter.replaced))
        c.generated_draft = letter.text
        c.applicable_sections = [complaint_letter.label(s) for s in letter.cited]
        c.status = ComplaintStatus.GENERATED

        pdf_rel = f"complaints/complaint_{c.id}.pdf"
        ok = await generate_complaint_pdf(c, str(MEDIA_ROOT / pdf_rel))
        if ok:
            c.pdf_path = pdf_rel
    except Exception as exc:
        c.status = ComplaintStatus.DRAFT
        logger.exception("complaint_generation_failed", error=str(exc))
        if at_risk:
            # Never just "busy, try again" to someone who may be in danger.
            raise AppError(
                f"{CRISIS_MESSAGE} Your letter could not be written just now. What you typed is "
                "still here, and you can try again later.",
                code="crisis_support", status_code=status.HTTP_503_SERVICE_UNAVAILABLE) from exc
        raise

    out = _out(c, download_url=_download_url(c))
    if at_risk:
        out.safety_response = "crisis_support"
        out.helplines = [HelplineOut(**h) for h in crisis_helplines()]
    return out


def _download_url(c: Complaint) -> str | None:
    if not c.pdf_path:
        return None
    return (f"{settings.API_V1_PREFIX}/complaints/{c.id}/download"
            f"?token={create_complaint_download_token(c.id)}")


async def _accessible(db: DB, complaint_id: UUID, user, token: str) -> Complaint:
    """The complaint, for its owner's login or a signed link: the one returned
    at creation, or one from the owner's history. Every refusal is a 404, so an
    ID alone does not reveal that a complaint exists."""
    c = await db.get(Complaint, complaint_id)
    is_owner = c is not None and user is not None and c.user_id == user.id
    if c is None or not (is_owner or is_complaint_download_token(token, complaint_id)):
        raise NotFoundError("Complaint not found.")
    return c


@router.put("/{complaint_id}/draft", response_model=ComplaintOut)
@limiter.limit("60/hour")
async def save_draft(complaint_id: UUID, payload: DraftEdit, db: DB, user: OptionalUser,
                     request: Request, response: Response):
    """Store the letter as the user edited it and rebuild the PDF from it, so a
    download always prints the edited text. No model call: the edit is the
    user's own and is stored as written."""
    c = await _accessible(db, complaint_id, user, payload.token)
    c.generated_draft = payload.text
    pdf_rel = f"complaints/complaint_{c.id}.pdf"
    if await generate_complaint_pdf(c, str(MEDIA_ROOT / pdf_rel)):
        c.pdf_path = pdf_rel
    # The length only: the letter holds the user's name, address and phone.
    logger.info("complaint_draft_saved", complaint_id=str(c.id), chars=len(payload.text))
    return _out(c, download_url=_download_url(c))


@router.get("/{complaint_id}/download")
async def download(complaint_id: UUID, db: DB, user: OptionalUser, token: str = ""):
    # The web page fetches this link with its token, which needs no login.
    c = await _accessible(db, complaint_id, user, token)
    if not c.pdf_path or not (MEDIA_ROOT / c.pdf_path).exists():
        # Render's disk is ephemeral (docs/deployment.md) -- a container
        # restart between create and download wipes media/ entirely. Safe to
        # regenerate on demand because everything the PDF needs (draft text,
        # retrieved_sections, complaint fields) is already persisted on this
        # row -- no re-run of retrieval or the LLM required.
        await generate_complaint_pdf(c, str(MEDIA_ROOT / f"complaints/complaint_{c.id}.pdf"))
        c.pdf_path = f"complaints/complaint_{c.id}.pdf"
    c.status = ComplaintStatus.DOWNLOADED
    return FileResponse(MEDIA_ROOT / c.pdf_path, media_type="application/pdf",
                        filename=f"CaseIQ_Complaint_{c.id}.pdf")


@router.get("/history", response_model=list[ComplaintOut])
async def history(user: CurrentUser, db: DB):
    rows = (await db.execute(
        select(Complaint).where(Complaint.user_id == user.id)
        .order_by(Complaint.created_at.desc()).limit(20)
    )).scalars().all()
    # A new link each time: the one returned at creation lasts an hour, and
    # this is how the owner gets the PDF after that (FE-12).
    return [_out(c, download_url=_download_url(c)) for c in rows]
