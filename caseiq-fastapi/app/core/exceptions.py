"""Domain exceptions + a single JSON error envelope for the whole API."""
from collections.abc import Sequence
from typing import get_args

import sentry_sdk
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic_core.core_schema import ErrorType

from app.core.logging import logger


class AppError(Exception):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "app_error"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        super().__init__(message)


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


class AuthError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "unauthorized"


class PermissionError_(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "forbidden"


class LLMBusyError(AppError):
    """The language model gave no usable reply. Always a 503, never a refusal:
    the question may be fine, so the person should be told to try again."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "llm_temporarily_unavailable"

    def __init__(self) -> None:
        super().__init__("CaseIQ is busy, please try again in a minute.")


class TooManyLoginsError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "too_many_logins"

    def __init__(self, minutes: int) -> None:
        wait = "1 minute" if minutes == 1 else f"{minutes} minutes"
        super().__init__(f"Too many failed login attempts. Please try again in {wait}.")


class BlockedQueryError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "query_blocked"


def _envelope(code: str, message: str, *, details: object = None) -> dict:
    body: dict = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


# What was wrong, by pydantic error type, in our own words. Pydantic's messages are
# not passed on: some quote what was typed (an email's, or a validator's own
# ValueError text), and the reply must never repeat a password. The values filled
# in here are limits from our schemas, not input.
_REASONS = {
    "missing": "is required",
    "string_type": "must be text",
    "string_too_short": "must be at least {min_length} characters",
    "string_too_long": "must be at most {max_length} characters",
    "enum": "must be one of: {expected}",
    "literal_error": "must be one of: {expected}",
    "int_type": "must be a whole number",
    "int_parsing": "must be a whole number",
    "greater_than": "must be more than {gt}",
    "greater_than_equal": "must be at least {ge}",
    "less_than": "must be less than {lt}",
    "less_than_equal": "must be at most {le}",
    "uuid_parsing": "is not a valid id",
    "date_type": "must be a date, as YYYY-MM-DD",
    "date_parsing": "must be a date, as YYYY-MM-DD",
    "date_from_datetime_parsing": "must be a date, as YYYY-MM-DD",
}
_BUILT_IN_ERRORS = set(get_args(ErrorType))


def _validation_problem(error: dict) -> dict:
    """One pydantic error as {"loc", "type", "msg"}, without the input."""
    kind, ctx = error["type"], error.get("ctx") or {}
    # Under extra="forbid" the last part of the location is a name the client made up.
    loc = [*error["loc"][:-1]] if kind == "extra_forbidden" else [*error["loc"]]
    names = [part for part in loc[1:] if isinstance(part, str)]
    field = names[-1].replace("_", " ").capitalize() if names else "The request"

    if kind == "json_invalid":
        msg = "The request is not valid JSON."
    elif kind in _REASONS:
        msg = f"{field} {_REASONS[kind].format(**ctx)}."
    elif error["msg"].startswith("value is not a valid email address"):
        msg = f"{field} must be a valid email address."
    elif kind not in _BUILT_IN_ERRORS and not ctx:
        # PydanticCustomError from one of our validators. With no ctx its text is
        # fixed, so it is safe to show. This is how a validator gives a reason.
        msg = error["msg"]
    else:
        msg = f"{field} is not valid."
    return {"loc": loc, "type": kind, "msg": msg}


def _validation_body(errors: Sequence[dict]) -> dict:
    problems = [_validation_problem(e) for e in errors]
    message = " ".join(dict.fromkeys(p["msg"] for p in problems))
    return _envelope("validation_error", message or "Invalid request.", details=problems)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_envelope(exc.code, exc.message))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_validation_body(exc.errors()),
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_error", error=str(exc))
        # FIXED 2026-09-16 (docs/evaluation.md, observability entry): this is
        # the ONE seam every truly unhandled exception in the whole app
        # funnels through -- captured explicitly here rather than relied on
        # via Sentry's own automatic exception hook. This handler catches
        # the exception and returns a normal JSONResponse instead of letting
        # it propagate; whether Sentry's FastAPI integration still sees an
        # exception a registered handler already caught isn't something
        # this project verified live (would need a real DSN and a triggered
        # request), so an explicit call here is the version that's certain
        # to work regardless -- a possible duplicate event if the automatic
        # hook also fires is a far smaller problem than a silent gap. No-op
        # when SENTRY_DSN is unset (app.core.sentry).
        sentry_sdk.capture_exception(exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_envelope("internal_error", "Something went wrong."),
        )