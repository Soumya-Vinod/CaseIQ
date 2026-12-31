"""Column defaults behave the same whether the app or the database fills them.

The models declare the server defaults the migrations created, so that
`alembic check` can compare the two. That must not change what the app writes:
an ORM insert still sends its own value for every one of these columns, and the
database's own default, used only when a column is left out, is the same value.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import bindparam, event, select, text
from sqlalchemy.exc import IntegrityError

from app.models.citation_stats import CitationVerificationStats
from app.models.complaint import Complaint, ComplaintType
from app.models.corpus import Act
from app.models.directive_language_stats import DirectiveLanguageStats
from app.models.grounding_stats import GroundingStats
from app.models.legal import LegalQuery, QueryResponse
from app.models.offence_attributes import OffenceAttributes
from app.models.punishment_stats import PunishmentVerificationStats
from app.models.timeline_stats import TimelineVerificationStats

pytestmark = pytest.mark.integration

COMPLAINT = {
    "complaint_type": ComplaintType.FIR, "complainant_name": "A", "complainant_address": "B",
    "incident_date": date(2026, 1, 1), "incident_location": "C", "incident_description": "D",
}
OFFENCE = {
    "act": "IPC", "section_number": "379", "offence_description": "Theft",
    "cognizable_raw": "Cognizable", "bailable_raw": "Non-bailable",
    "triable_by": "Any Magistrate", "source": "test",
}
# model, the values it cannot do without, and the columns with a default on both sides
CASES = [
    (CitationVerificationStats, {}, {
        "citations_total": 0, "citations_stripped_nonexistent": 0,
        "citations_stripped_not_retrieved": 0}),
    (GroundingStats, {}, {
        "responses_total": 0, "responses_ungrounded_never_cited": 0,
        "responses_ungrounded_stripped_to_zero": 0, "responses_grounded": 0}),
    (PunishmentVerificationStats, {}, {
        "punishments_total": 0, "punishments_suppressed_mismatch": 0,
        "punishments_unverifiable": 0, "punishments_grounded": 0}),
    (DirectiveLanguageStats, {}, {
        "responses_total": 0, "responses_flagged": 0, "hits_total": 0}),
    (TimelineVerificationStats, {}, {
        "stages_proposed_total": 0, "stages_grounded": 0,
        "stages_dropped_unverifiable": 0, "stages_dropped_mismatch": 0}),
    (Complaint, COMPLAINT, {"retrieved_sections": []}),
    (OffenceAttributes, OFFENCE, {
        "punishment_text": "", "source_sha256": "", "parser_version": ""}),
    (QueryResponse, {"conversational_summary": "S"}, {"sections_carried_forward": False}),
]


async def _required(db, model, values):
    if model is not QueryResponse:
        return dict(values)
    query = LegalQuery(original_query="Q")
    db.add(query)
    await db.flush()
    return {**values, "query_id": query.id}


async def _stored(db, model, columns):
    row = (await db.execute(select(*(getattr(model, c) for c in columns)))).one()
    return dict(row._mapping)


@pytest.mark.parametrize(("model", "required", "defaults"), CASES,
                         ids=[c[0].__name__ for c in CASES])
async def test_the_app_still_sends_its_own_default(db, model, required, defaults):
    values = await _required(db, model, required)
    statements = []

    def record(_conn, _cursor, statement, *_):
        statements.append(statement)

    engine = db.bind.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        db.add(model(**values))
        await db.flush()
    finally:
        event.remove(engine, "before_cursor_execute", record)

    [sent] = [s for s in statements if s.startswith("INSERT")]
    named = sent.split("(", 1)[1].split(")", 1)[0].split(", ")
    assert set(defaults) <= set(named)
    assert await _stored(db, model, defaults) == defaults


@pytest.mark.parametrize(("model", "required", "defaults"), CASES,
                         ids=[c[0].__name__ for c in CASES])
async def test_the_database_default_is_the_same_value(db, model, required, defaults):
    values = await _required(db, model, required)
    # Plain SQL, so none of the model's own defaults for these columns apply.
    table = model.__table__
    # The app-side defaults the row still needs, minus the ones under test.
    others = {
        c.name: c.default.arg(None) if c.default.is_callable else c.default.arg
        for c in table.columns
        if c.default is not None and c.name not in defaults and c.name not in values
    }
    row = {**others, **values}
    types = {c.name: c.type for c in table.columns}
    stmt = text(
        f"INSERT INTO {table.name} ({', '.join(row)}) VALUES ({', '.join(':' + k for k in row)})"
    ).bindparams(*(bindparam(k, v, type_=types[k]) for k, v in row.items()))
    await db.execute(stmt)
    assert await _stored(db, model, defaults) == defaults


async def test_a_repeated_act_code_is_still_refused(db):
    db.add(Act(act_code="BNS", short_title="One"))
    await db.flush()
    db.add(Act(act_code="BNS", short_title="Two"))
    with pytest.raises(IntegrityError, match="uq_acts_act_code"):
        await db.flush()
