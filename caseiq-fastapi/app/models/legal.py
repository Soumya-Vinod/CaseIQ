from datetime import date
from enum import StrEnum

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.mixins import Timestamped, UUIDPk


class QueryStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"
    BLOCKED = "blocked"


class LegalSection(UUIDPk, Timestamped, Base):
    """A single section of an Act (BNS/BNSS/BSA/IPC/CrPC), with a real embedding."""

    __tablename__ = "legal_sections"
    __table_args__ = (UniqueConstraint("act", "section_number", name="uq_act_section"),)

    act: Mapped[str] = mapped_column(String(20), index=True)
    section_number: Mapped[str] = mapped_column(String(20), index=True)
    section_title: Mapped[str] = mapped_column(String(500))
    section_text: Mapped[str] = mapped_column(Text)
    simplified_text: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(255), default="", index=True)
    keywords: Mapped[list] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 768, not settings.EMBEDDING_DIM: migration 0009 resized section_versions only
    # and left this unused table as it was.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(768))


class LegalQuery(UUIDPk, Timestamped, Base):
    __tablename__ = "legal_queries"

    user_id: Mapped[PgUUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # NAME IS A LEGACY HOLDOVER, NOT A DESCRIPTION OF WHAT'S IN IT: despite the
    # name, this has held the REDACTED query text (common identifiers replaced
    # with tokens like [NAME_1]) since checklist item 6 Phase A shipped
    # 2026-09-06 -- see app.services.pii_redaction and app.api.v1.legal's own
    # comment on process_query. Verified directly against a live stored row,
    # not assumed from reading the code: querying the DB row for a submitted
    # "My name is Suresh Menon..." shows `[NAME_1]` here, while the live HTTP
    # response (built from a separate, request-scoped restore step) shows the
    # real name. Kept as `original_query` rather than renamed to avoid an
    # unrelated migration churning this column for a naming preference alone;
    # this comment is the actual source of truth on its contents.
    original_query: Mapped[str] = mapped_column(Text)
    detected_language: Mapped[str] = mapped_column(String(10), default="en")
    status: Mapped[QueryStatus] = mapped_column(String(20), default=QueryStatus.PENDING)
    session_id: Mapped[str] = mapped_column(String(100), default="", index=True)
    # FIXED 2026-09-12 (docs/dpdp-compliance.md, alembic/versions/
    # 0011_hash_legal_query_ip.py): used to store the raw client IP -- IP is
    # personal data under India's DPDP Act 2023. Same fix audit_logs already
    # got (0003_hash_audit_ip): a keyed hash (app.core.security.hash_ip),
    # never the raw address. Reusing that exact function, not a new one, so
    # the same visitor's rows here and in audit_logs correlate on the same
    # hash value (both keyed with the same SECRET_KEY) -- useful for abuse
    # investigation, the same property hash_ip was built for.
    ip_hash: Mapped[str | None] = mapped_column(String(45))
    is_followup: Mapped[bool] = mapped_column(Boolean, default=False)
    is_flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    flag_reason: Mapped[str] = mapped_column(String(255), default="")

    response: Mapped["QueryResponse"] = relationship(
        back_populates="query", uselist=False, cascade="all, delete-orphan"
    )


class QueryResponse(UUIDPk, Timestamped, Base):
    __tablename__ = "query_responses"

    query_id: Mapped[PgUUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("legal_queries.id", ondelete="CASCADE"), unique=True
    )
    conversational_summary: Mapped[str] = mapped_column(Text)
    structured_data: Mapped[dict] = mapped_column(JSONB, default=dict)
    retrieved_sections: Mapped[list] = mapped_column(JSONB, default=list)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    response_language: Mapped[str] = mapped_column(String(10), default="en")
    processing_time_ms: Mapped[int] = mapped_column(Integer, default=0)
    is_followup: Mapped[bool] = mapped_column(Boolean, default=False)
    # ADDED (docs/evaluation.md, follow-up-continuity entry): True when THIS turn's own
    # retrieval found nothing (a follow-up with no legal vocabulary of its own, e.g. "what
    # happens if I am the one doing it") and `retrieved_sections` above was instead carried
    # forward from the most recent prior turn in this session that had real sections --
    # deliberately visible, not silent: an answer that looks freshly retrieved but isn't is
    # exactly the failure shape this project keeps finding (see app.api.v1.legal's own
    # carry-forward logic for the trigger condition and app.services.llm.is_new_topic's own
    # comment for the bug this depends on being fixed first).
    sections_carried_forward: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    # Part K / K4: which corpus snapshot was live when this answer was generated,
    # so any past answer can be reproduced/audited. Nullable -- responses
    # generated before Part K landed have no snapshot to point at.
    corpus_version_id: Mapped[PgUUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("corpus_versions.id", ondelete="SET NULL")
    )
    # The date retrieval was filtered as-of (K3/K7) -- an answer must be able to
    # state what date it was computed against, independent of when it was recorded.
    as_of: Mapped[date | None] = mapped_column(Date)

    query: Mapped[LegalQuery] = relationship(back_populates="response")
