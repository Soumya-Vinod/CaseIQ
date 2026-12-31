import re
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from app.models.complaint import ComplaintType
from app.schemas.common import ORMModel
from app.schemas.legal import HelplineOut, RetrievedSection


class ComplaintIn(BaseModel):
    complaint_type: ComplaintType
    complainant_name: str = Field(max_length=255)
    complainant_address: str
    complainant_phone: str = ""
    police_station_name: str = ""
    police_station_address: str = ""
    incident_date: date
    incident_location: str = Field(max_length=500)
    incident_description: str
    accused_details: str = ""
    witnesses: str = ""
    evidence_description: str = ""
    relief_sought: str = ""
    # FIXED 2026-09-01: `applicable_sections` used to be accepted here as a
    # caller-supplied, free-form list and handed straight to the LLM as fact
    # -- flagged 2026-08-11, never checked against section_versions/
    # judicial_status, so a caller (or a not-yet-rewired frontend) could hand
    # the LLM "IPC 497" and nothing would catch that it's struck down or
    # doesn't exist before it landed in a generated legal complaint PDF. The
    # field is removed from client input entirely: the server now runs the
    # same semantic_search() /legal/query uses against the incident
    # narrative and stores what it actually found (Complaint.retrieved_sections).
    # See docs/caseiq-industry-readiness.md Part C/K.
    language: str = "en"


class ComplaintOut(ORMModel):
    id: UUID
    complaint_type: ComplaintType
    complainant_name: str
    status: str
    generated_draft: str | None = None
    pdf_available: bool = False
    download_url: str | None = None
    disclaimer: str
    # Same treatment as QueryOut.legal_sections -- the sections CaseIQ actually
    # matched against the incident narrative, with their text, so the user can
    # see what law the draft rests on rather than trusting an opaque letter.
    legal_sections: list[RetrievedSection] = []
    # True when retrieval found nothing confidently relevant to the incident
    # narrative -- mirrors QueryOut.abstained. The draft still generates (a
    # complaint form isn't a yes/no legal question), but cites no sections and
    # says so plainly, rather than the LLM inventing a plausible one.
    grounded: bool = True
    # Set when the form's own words suggest the person may harm themselves. The
    # letter is still written: what drove someone to that point is often the very
    # thing they are reporting. The page shows support above the letter.
    safety_response: Literal["crisis_support"] | None = None
    helplines: list[HelplineOut] = []


# About five pages of letter: room for a long account, not for a document dump.
DRAFT_MAX_CHARS = 10_000
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class DraftEdit(BaseModel):
    """The whole letter as the user edited it on the complaint page. It is
    stored and printed, and never sent to the language model."""
    text: str = Field(max_length=DRAFT_MAX_CHARS)
    # The signed link's token, for someone who is not logged in. Same rule as
    # the download: the owner's login or this token.
    token: str = Field(default="", max_length=2000)

    @field_validator("text")
    @classmethod
    def _letter(cls, v: str) -> str:
        v = v.replace("\r\n", "\n").replace("\r", "\n")
        # PydanticCustomError, not ValueError: the error reply is JSON, and a
        # ValueError inside it cannot be written as JSON.
        if _CONTROL.search(v):
            raise PydanticCustomError("letter_unprintable",
                                      "The letter contains characters that cannot be printed.")
        if not v.strip():
            raise PydanticCustomError("letter_empty", "The letter is empty.")
        return v

