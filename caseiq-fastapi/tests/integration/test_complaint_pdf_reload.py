"""A complaint reloaded from Postgres can still be rendered as a PDF."""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.complaint import Complaint, ComplaintType
from app.services.pdf import generate_complaint_pdf

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("complaint_type", list(ComplaintType))
async def test_reloaded_complaint_renders(db, tmp_path, complaint_type):
    complaint = Complaint(
        complaint_type=complaint_type, complainant_name="Test Person",
        complainant_address="Test address", incident_date=date(2026, 1, 1),
        incident_location="Test location", incident_description="Test description",
    )
    db.add(complaint)
    await db.commit()

    pdf = tmp_path / "complaint.pdf"
    async with async_sessionmaker(db.bind, class_=AsyncSession)() as fresh:
        reloaded = await fresh.get(Complaint, complaint.id)
        await generate_complaint_pdf(reloaded, str(pdf))

    assert pdf.read_bytes().startswith(b"%PDF")
