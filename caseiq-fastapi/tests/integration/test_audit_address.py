"""SEC-07, through the real app: the audit log hashes the forwarded address, not
the proxy's, so its rows match the ones the limits and legal_queries use."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.security import hash_ip
from app.models.audit import AuditLog
from tests.integration.test_ratelimit import client  # noqa: F401  (the fixture)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("headers", "address"), [
    ({"x-forwarded-for": "203.0.113.7, 10.0.0.1"}, "203.0.113.7"),
    ({}, "testclient"),  # no proxy: the connection's own address
])
async def test_the_audit_log_hashes_the_forwarded_address(client, db, headers, address):  # noqa: F811
    await client.get("/api/v1/auth/me", headers=headers)
    row = (await db.execute(select(AuditLog))).scalar_one()
    assert row.ip_hash == hash_ip(address)
