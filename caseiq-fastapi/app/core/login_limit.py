"""Limits on failed logins (SEC-03).

Only failures are counted, so logging in normally never uses anything up. Two
counters, each covering a fixed ten minutes from its first failure:

  - 10 per client address, whichever accounts were tried
  - 20 per account, whichever addresses were used

The address limit is the lower one on purpose: a single address is stopped
before it can use up an account's allowance, so one person cannot lock another
out. A blocked attempt is not counted, so knocking on a locked door never
extends the block, and every block ends by itself within ten minutes.

Known limit: client_ip() can still be faked (SEC-01). Someone who fakes it gets
past the address limit, but not the account limit. They could also keep one
account blocked for as long as they keep sending guesses. People already logged
in are not affected by that.

Counters live in app.core.ratelimit's in-memory store: right for one instance and
one worker, and a restart clears them.
"""
import math
import time

from fastapi import Request
from limits import RateLimitItemPerMinute

from app.api.deps import client_ip
from app.core.exceptions import TooManyLoginsError
from app.core.logging import logger
from app.core.ratelimit import limiter

FAILURES_PER_ADDRESS = RateLimitItemPerMinute(10, 10)
FAILURES_PER_ACCOUNT = RateLimitItemPerMinute(20, 10)


def _counters(request: Request, email: str):
    # The typed email, whether or not it has an account: otherwise being
    # blocked would reveal which emails are registered.
    return (
        (FAILURES_PER_ADDRESS, "login-address", client_ip(request) or "unknown"),
        (FAILURES_PER_ACCOUNT, "login-account", email.strip().lower()),
    )


def check_login_allowed(request: Request, email: str) -> None:
    """Raises TooManyLoginsError (429) if either counter is used up."""
    for limit, name, key in _counters(request, email):
        if limiter.limiter.test(limit, name, key):
            continue
        # Which limit, never whose: no email or address in the logs.
        logger.warning("login_blocked", limit=name)
        # SlowAPIMiddleware writes Retry-After from this. Left alone, it would
        # describe the route's hourly limit instead.
        request.state.view_rate_limit = (limit, [name, key])
        wait = limiter.limiter.get_window_stats(limit, name, key).reset_time - time.time()
        raise TooManyLoginsError(minutes=max(1, math.ceil(wait / 60)))


def record_failed_login(request: Request, email: str) -> None:
    for limit, name, key in _counters(request, email):
        limiter.limiter.hit(limit, name, key)
