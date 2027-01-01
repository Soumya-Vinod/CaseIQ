"""SEC-03, through the real app: failed logins are limited per address and per
account, and blocks end by themselves. See app/core/login_limit.py."""
from __future__ import annotations

import asyncio
import time

import pytest

from app.core.login_limit import FAILURES_PER_ACCOUNT, FAILURES_PER_ADDRESS
from app.core.security import hash_password
from app.models.user import User
from tests.integration.test_ratelimit import client  # noqa: F401  (the fixture)

pytestmark = pytest.mark.integration

EMAIL = "person@example.com"
PASSWORD = "correct-password-1"
PER_ADDRESS, PER_ACCOUNT = FAILURES_PER_ADDRESS.amount, FAILURES_PER_ACCOUNT.amount
WINDOW = FAILURES_PER_ACCOUNT.get_expiry()


@pytest.fixture(autouse=True)
async def _person(db):
    db.add(User(email=EMAIL, full_name="A Person", hashed_password=hash_password(PASSWORD)))
    await db.commit()


async def _login(client, password="wrong", *, email=EMAIL, address="203.0.113.1"):  # noqa: F811
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password},
                             headers={"x-forwarded-for": address})


async def _use_up_account(client, email=EMAIL):  # noqa: F811
    for i in range(PER_ACCOUNT):
        r = await _login(client, email=email, address=f"198.51.100.{i}")
        assert r.status_code == 401


async def test_one_address_is_blocked_across_accounts(client):  # noqa: F811
    for i in range(PER_ADDRESS):
        assert (await _login(client, email=f"p{i}@example.com")).status_code == 401
    r = await _login(client, PASSWORD)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "too_many_logins"
    assert "Please try again in 10 minutes." in r.json()["error"]["message"]
    assert 0 < int(r.headers["retry-after"]) <= WINDOW


async def test_one_address_cannot_lock_the_owner_out(client):  # noqa: F811
    for _ in range(PER_ACCOUNT * 2):
        await _login(client, address="203.0.113.66")
    assert (await _login(client, PASSWORD, address="203.0.113.1")).status_code == 200


async def test_an_account_is_blocked_across_addresses(client):  # noqa: F811
    await _use_up_account(client)
    # The right password too, or a guesser would learn that it was right.
    assert (await _login(client, PASSWORD, address="203.0.113.9")).status_code == 429
    r = await _login(client, PASSWORD, address="203.0.113.9", email=EMAIL.upper())
    assert r.status_code == 429


async def test_an_unknown_email_is_blocked_the_same_way(client):  # noqa: F811
    await _use_up_account(client, "nobody@example.com")
    assert (await _login(client, email="nobody@example.com")).status_code == 429


async def test_a_block_ends_by_itself_and_retrying_does_not_extend_it(client, monkeypatch):  # noqa: F811
    real_time = time.time
    await _use_up_account(client)
    monkeypatch.setattr(time, "time", lambda: real_time() + WINDOW - 60)
    for i in range(PER_ACCOUNT):
        r = await _login(client, address=f"192.0.2.{i}")
        assert r.status_code == 429
    assert int(r.headers["retry-after"]) <= 60
    monkeypatch.setattr(time, "time", lambda: real_time() + WINDOW + 1)
    assert (await _login(client, PASSWORD)).status_code == 200


async def test_logging_in_normally_uses_nothing_up(client):  # noqa: F811
    for _ in range(PER_ACCOUNT + 1):
        assert (await _login(client, PASSWORD)).status_code == 200


async def test_parallel_guesses_cannot_slip_past(client):  # noqa: F811
    replies = await asyncio.gather(*(_login(client) for _ in range(PER_ADDRESS * 2)))
    assert [r.status_code for r in replies].count(401) == PER_ADDRESS
