"""Cached, throttled Groq calls for measurement scripts.

Wraps llm_service._call so a run can be stopped and continued at no extra cost:

  Cache       every reply is saved as it arrives and never paid for twice
  Throttle    waits, using the x-ratelimit-* headers of the last reply, until
              the next call fits in the per-minute token limit
  Budget      stops before a call that could pass max_tokens for this run, or
              that would use the last of the day's requests
  429s        recorded with their type and retry-after. Per minute: wait for
              the reset and continue. Per day, or not recognised: stop.

Limits belong to the Groq organization, so production shares them. A second key
may be in the same organization, so nothing here moves to another key.

Next to the cache: <name>.usage.jsonl (tokens per call) and <name>.429.jsonl.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from groq import APIConnectionError, RateLimitError

from app.core.config import settings
from app.services.llm import llm_service

# Groq's published limit for this model. No header reports it.
REQUESTS_PER_MINUTE = 10
# Left for production users, as a share of the day's requests.
KEEP_DAILY_REQUESTS = 0.3
MAX_WAITS_IN_A_ROW = 5
MAX_CONNECT_TRIES = 12

_LIMIT_RE = re.compile(r"on ([a-z ]+ per (minute|day)) \(\w+\): Limit (\d+), Used (\d+)")


class Stopped(RuntimeError):
    """No more calls will be made in this run."""


def describe_429(exc: RateLimitError) -> dict:
    """Groq's message also names the account, so only these parts are kept."""
    found = _LIMIT_RE.search(str(exc))
    wait = exc.response.headers.get("retry-after")
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "limit": found[1] if found else "unknown",
        "per": found[2] if found else None,
        "used": int(found[4]) if found else None, "of": int(found[3]) if found else None,
        "retry_after_s": float(wait) if wait else None,
    }


def _append(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def read_log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class PacedCache:
    def __init__(self, path: Path, tokens_per_minute: int, max_tokens: int | None = None) -> None:
        self.path, self.max_tokens = path, max_tokens
        self.usage_path, self.limits_path = path.with_suffix(".usage.jsonl"), path.with_suffix(".429.jsonl")
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.stopped: str | None = None
        self.calls = 0
        self.connect_retries = 0
        self.last_raw = ""
        self.usage: list[dict] = []
        self.limits_hit: list[dict] = []
        self.requests_left_today: str | None = None
        # What the token limit allowed when last heard from; it refills steadily.
        self._cap = self._per_minute = self._left = tokens_per_minute
        self._heard_at = time.monotonic()
        self._last_call = -60.0
        self._need = 0
        self._real = llm_service._call
        for key in llm_service._groq_keys:
            key.client.chat.completions.create = self._throttled(
                key.client.chat.completions.with_raw_response.create)

    @property
    def tokens_used(self) -> int:
        return sum(u["prompt"] + u["completion"] for u in self.usage)

    def _throttled(self, send):
        async def create(**request):
            for _ in range(MAX_WAITS_IN_A_ROW):
                await self._wait_for_room()
                self.calls += 1
                try:
                    raw = await self._connect(send, request)
                except RateLimitError as exc:
                    await self._handle_429(describe_429(exc))
                    continue
                self._read_headers(raw.headers)
                reply = await raw.parse()
                self.usage.append({"prompt": reply.usage.prompt_tokens,
                                   "completion": reply.usage.completion_tokens,
                                   "finish": reply.choices[0].finish_reason})
                _append(self.usage_path, self.usage[-1])
                return reply
            raise self._stop(f"{MAX_WAITS_IN_A_ROW} per-minute 429s in a row")
        return create

    async def _connect(self, send, request: dict):
        """Tries again when no connection was made: nothing was sent, so nothing
        was spent. Antivirus HTTPS scanning can cause this on a local machine by
        showing its own certificate, which the SDK rightly refuses."""
        for attempt in range(MAX_CONNECT_TRIES):
            self._last_call = time.monotonic()  # the try that gets through is the one Groq counts
            try:
                return await send(**request)
            except APIConnectionError as exc:
                if not isinstance(exc.__cause__, httpx.ConnectError) or attempt == MAX_CONNECT_TRIES - 1:
                    raise
                self.connect_retries += 1
                await asyncio.sleep(1)

    def _stop(self, reason: str) -> Stopped:
        self.stopped = reason
        print(f"STOPPED: {reason}", flush=True)
        return Stopped(f"not_run: {reason}")

    async def _handle_429(self, limit: dict) -> None:
        self.limits_hit.append(limit)
        _append(self.limits_path, limit)
        print(f"429: {limit}", flush=True)
        if limit["per"] != "minute":
            raise self._stop(f"429 from Groq, {limit['limit']}, {limit['used']} of {limit['of']} used, "
                             f"retry after {limit['retry_after_s']} s")
        await asyncio.sleep((limit["retry_after_s"] or 60) + 1)

    async def _wait_for_room(self) -> None:
        now = time.monotonic()
        per_second = self._per_minute / 60
        left = min(self._per_minute, self._left + (now - self._heard_at) * per_second)
        for_tokens = (min(self._need, self._per_minute) - left) / per_second
        for_requests = self._last_call + 60 / REQUESTS_PER_MINUTE + 0.5 - now
        if (wait := max(for_tokens, for_requests)) > 0:
            await asyncio.sleep(wait)

    def _read_headers(self, headers) -> None:
        self._heard_at = time.monotonic()
        limit, left = headers.get("x-ratelimit-limit-tokens"), headers.get("x-ratelimit-remaining-tokens")
        if limit and left:
            self._per_minute = min(self._cap, int(limit))
            # Keeping under a cap below Groq's limit leaves the difference free.
            self._left = int(left) - (int(limit) - self._per_minute)
        day, left = headers.get("x-ratelimit-limit-requests"), headers.get("x-ratelimit-remaining-requests")
        if day and left:
            self.requests_left_today = f"{left} of {day}"
            if int(left) < int(day) * KEEP_DAILY_REQUESTS:
                self._stop(f"{left} of {day} requests left today, kept for production")

    async def __call__(self, messages, *, temperature=None, max_tokens=3000, extra_body=None,
                       json_mode=False):
        key = hashlib.sha256(json.dumps(
            [settings.GROQ_MODEL, messages, temperature, max_tokens, extra_body, json_mode]).encode()).hexdigest()
        if key in self.data:
            self.last_raw = self.data[key]
            return self.last_raw
        if self.stopped:
            raise Stopped(f"not_run: {self.stopped}")
        # Groq admits a call on its prompt plus max_tokens; ~4 characters per token.
        self._need = sum(len(m["content"]) for m in messages) // 4 + max_tokens
        if self.max_tokens is not None and self.tokens_used + self._need > self.max_tokens:
            raise self._stop(f"token cap for this run, {self.tokens_used} of {self.max_tokens} used")
        out = await self._real(messages, temperature=temperature, max_tokens=max_tokens,
                               extra_body=extra_body, json_mode=json_mode)
        self.data[key] = self.last_raw = out
        # Replace, not overwrite: an interrupted write must not lose the cache.
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        tmp.replace(self.path)
        return out
