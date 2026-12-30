"""Cached, throttled Groq calls for measurement scripts.

Wraps llm_service._call so a run can be stopped and continued at no extra cost:

  Cache       every reply is saved as it arrives and never paid for twice
  Throttle    waits, using the x-ratelimit-* headers of the last reply, until
              the next call fits in the per-minute token limit
  Budget      stops before a call that could pass max_tokens for this run, and
              before a request past max_requests (every request sent counts,
              a retry after a per-minute 429 included; cache hits do not)
  Keys        one at a time. Moves to the next when only KEEP_REQUESTS_PER_KEY of
              the day's requests are left, and stops when no key is left. Both numbers
              are Groq's own: every reply says how many requests are left and when
              they reset, and both are saved. A run starts with the key that has
              the most left. A key whose last reply was at the reserve is skipped
              until the reset time in that reply
  429s        recorded with their key, type and retry-after. Per minute: wait
              for the reset and continue. Per day, or not recognised: stop the
              run. No other key is tried, because a daily limit is not worked
              around; run again another day

Limits belong to the Groq organization, so production shares them, and keys in
one organization share them too. To tell, `keys` keeps each key's count of
requests left at its first and last reply: a new key that starts where the last
one ended has the same quota.

Next to the cache: <name>.usage.jsonl (one line per call) and <name>.429.jsonl,
both with requests_left and requests_reset_at.
Keys are named by their setting, never by value.

CallCounter stands in for PacedCache to count the requests a run would send.

Usage, one small call on every key to see which of them share a quota:
  python -m scripts.groq_budget
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from groq import APIConnectionError, RateLimitError

from app.core.config import settings
from app.services.llm import llm_service

# Groq's published limit for this model. No header reports it.
REQUESTS_PER_MINUTE = 10
KEEP_REQUESTS_PER_KEY = 10  # of the day's requests, left for production users
MAX_WAITS_IN_A_ROW = 5
MAX_CONNECT_TRIES = 12

_DURATION_RE = re.compile(r"([\d.]+)(ms|[dhms])")
_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001}
_LIMIT_RE = re.compile(r"on ([a-z ]+ per (minute|day)) \(\w+\): Limit (\d+), Used (\d+)")


class Stopped(RuntimeError):
    """No more calls will be made in this run. llm_service._call lets it through."""


@dataclass
class KeyUse:
    key: str
    requests: int = 0
    tokens: int = 0
    requests_a_day: int | None = None
    left_at_first_reply: int | None = None
    left_at_last_reply: int | None = None
    requests_reset_at: str | None = None
    ended: str | None = None


def requests_left(headers) -> dict:
    """What a reply says about the day's requests. Groq gives the reset as the
    time still to go, such as 2m59.56s; it is saved as a time of day."""
    left, wait = headers.get("x-ratelimit-remaining-requests"), headers.get("x-ratelimit-reset-requests")
    seconds = sum(float(n) * _SECONDS[unit] for n, unit in _DURATION_RE.findall(wait or ""))
    return {"requests_left": int(left) if left else None,
            "requests_reset_at": (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(timespec="seconds")
            if wait else None}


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
        **requests_left(exc.response.headers),
    }


def reply_key(messages, temperature, max_tokens, extra_body, json_mode) -> str:
    return hashlib.sha256(json.dumps(
        [settings.GROQ_MODEL, messages, temperature, max_tokens, extra_body, json_mode]).encode()).hexdigest()


def _append(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def read_log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class PacedCache:
    def __init__(self, path: Path, tokens_per_minute: int, max_tokens: int | None = None,
                 max_requests: int | None = None) -> None:
        self.path, self.max_tokens, self.max_requests = path, max_tokens, max_requests
        self.usage_path, self.limits_path = path.with_suffix(".usage.jsonl"), path.with_suffix(".429.jsonl")
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.stopped: str | None = None
        self.calls = 0
        self.connect_retries = 0
        self.last_raw = ""
        self.usage: list[dict] = []
        self.limits_hit: list[dict] = []
        self._tokens_per_minute = tokens_per_minute
        self._last_call = -60.0  # across keys, in case they share a quota
        self._need = 0
        self._real = llm_service._call
        self._keys = list(llm_service._groq_keys)
        self.keys = [KeyUse(key.label) for key in self._keys]
        for key, use in zip(self._keys, self.keys, strict=True):
            key.client.chat.completions.create = self._throttled(
                key.client.chat.completions.with_raw_response.create, use)
        # The last reply that carried the headers, whichever log it is in.
        last = {u["key"]: u for u in sorted(read_log(self.usage_path) + read_log(self.limits_path),
                                            key=lambda u: u["at"]) if u.get("requests_reset_at")}
        now = datetime.now(UTC)
        live = {key: u for key, u in last.items() if u["requests_left"] is not None
                and now < datetime.fromisoformat(u["requests_reset_at"])}
        # A key with no count, or one that has reset since, comes first.
        by_most_left = sorted(zip(self._keys, self.keys, strict=True), key=lambda pair: -(
            live[pair[1].key]["requests_left"] if pair[1].key in live else math.inf))
        self._keys, self.keys = [key for key, _ in by_most_left], [use for _, use in by_most_left]
        for use in self.keys:
            if (seen := live.get(use.key)) and seen["requests_left"] <= KEEP_REQUESTS_PER_KEY:
                self._end(use, f"{seen['requests_left']} requests left at {seen['at']}, kept for production "
                               f"until the reset at {seen['requests_reset_at']}")
        self._new_key()

    def _new_key(self) -> None:
        # What the token limit allowed when last heard from; it refills steadily.
        self._cap = self._per_minute = self._left = self._tokens_per_minute
        self._heard_at = time.monotonic()

    def key_report(self) -> list[dict]:
        return [asdict(use) for use in self.keys]

    @property
    def tokens_used(self) -> int:
        return sum(u["prompt"] + u["completion"] for u in self.usage)

    def _throttled(self, send, use: KeyUse):
        async def create(**request):
            for _ in range(MAX_WAITS_IN_A_ROW):
                if self.max_requests is not None and self.calls >= self.max_requests:
                    raise self._stop(
                        f"request cap for this run, {self.calls} of {self.max_requests} sent")
                await self._wait_for_room()
                self.calls += 1
                try:
                    raw = await self._connect(send, request)
                except RateLimitError as exc:
                    await self._handle_429({"key": use.key, **describe_429(exc)}, use)
                    continue
                self._read_headers(raw.headers, use)
                reply = await raw.parse()
                use.requests += 1
                use.tokens += reply.usage.prompt_tokens + reply.usage.completion_tokens
                self.usage.append({"at": datetime.now(UTC).isoformat(timespec="seconds"), "key": use.key,
                                   **requests_left(raw.headers),
                                   "prompt": reply.usage.prompt_tokens,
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

    async def _handle_429(self, limit: dict, use: KeyUse) -> None:
        self.limits_hit.append(limit)
        _append(self.limits_path, limit)
        print(f"429: {limit}", flush=True)
        if limit["per"] == "day":
            self._end(use, f"429, {limit['limit']}, {limit['used']} of {limit['of']} used")
            raise self._stop(f"daily limit reached on {use.key}: {use.ended}")
        if limit["per"] != "minute":
            raise self._stop(f"429 from Groq, {limit['limit']}, {limit['used']} of {limit['of']} used, "
                             f"retry after {limit['retry_after_s']} s")
        await asyncio.sleep((limit["retry_after_s"] or 60) + 1)

    def _end(self, use: KeyUse, reason: str) -> None:
        use.ended = reason
        print(f"{use.key} ended: {reason}", flush=True)

    async def _wait_for_room(self) -> None:
        now = time.monotonic()
        per_second = self._per_minute / 60
        left = min(self._per_minute, self._left + (now - self._heard_at) * per_second)
        for_tokens = (min(self._need, self._per_minute) - left) / per_second
        for_requests = self._last_call + 60 / REQUESTS_PER_MINUTE + 0.5 - now
        if (wait := max(for_tokens, for_requests)) > 0:
            await asyncio.sleep(wait)

    def _read_headers(self, headers, use: KeyUse) -> None:
        self._heard_at = time.monotonic()
        limit, left = headers.get("x-ratelimit-limit-tokens"), headers.get("x-ratelimit-remaining-tokens")
        if limit and left:
            self._per_minute = min(self._cap, int(limit))
            # Keeping under a cap below Groq's limit leaves the difference free.
            self._left = int(left) - (int(limit) - self._per_minute)
        day, left = headers.get("x-ratelimit-limit-requests"), headers.get("x-ratelimit-remaining-requests")
        if day and left:
            use.requests_a_day, use.left_at_last_reply = int(day), int(left)
            use.requests_reset_at = requests_left(headers)["requests_reset_at"]
            if use.left_at_first_reply is None:
                use.left_at_first_reply = int(left)
                print(f"{use.key}: {left} of {day} requests left after its first call", flush=True)
            if int(left) <= KEEP_REQUESTS_PER_KEY:
                self._end(use, f"{left} of {day} requests left today, kept for production")

    async def _on_next_free_key(self, messages, **options) -> str:
        for key, use in zip(self._keys, self.keys, strict=True):
            if use.ended:
                continue
            if llm_service._keys != [key]:
                llm_service._keys = [key]  # the only one _call can choose
                self._new_key()
            return await self._real(messages, **options)
        raise self._stop("every key has used its requests for today: "
                         + "; ".join(f"{use.key}: {use.ended}" for use in self.keys))

    async def __call__(self, messages, *, temperature=None, max_tokens=3000, extra_body=None,
                       json_mode=False):
        key = reply_key(messages, temperature, max_tokens, extra_body, json_mode)
        if key in self.data:
            self.last_raw = self.data[key]
            return self.last_raw
        if self.stopped:
            raise Stopped(f"not_run: {self.stopped}")
        # Groq admits a call on its prompt plus max_tokens; ~4 characters per token.
        self._need = sum(len(m["content"]) for m in messages) // 4 + max_tokens
        if self.max_tokens is not None and self.tokens_used + self._need > self.max_tokens:
            raise self._stop(f"token cap for this run, {self.tokens_used} of {self.max_tokens} used")
        out = await self._on_next_free_key(messages, temperature=temperature, max_tokens=max_tokens,
                                           extra_body=extra_body, json_mode=json_mode)
        self.data[key] = self.last_raw = out
        # Replace, not overwrite: an interrupted write must not lose the cache.
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        tmp.replace(self.path)
        return out


class CallCounter:
    """Answers from the cache and counts the replies that are missing, without
    sending anything. The stand-in reply names no section and refuses, so a gate
    call whose lookup is missing is counted as missing too: it would be sent."""

    REPLY = '{"sections": [], "answerable": false}'
    stopped = None

    def __init__(self, path: Path) -> None:
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.missing: set[str] = set()

    async def __call__(self, messages, *, temperature=None, max_tokens=3000, extra_body=None,
                       json_mode=False) -> str:
        key = reply_key(messages, temperature, max_tokens, extra_body, json_mode)
        if key not in self.data:
            self.missing.add(key)
        return self.data.get(key, self.REPLY)


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cache = PacedCache(Path(tmp) / "cache.json", tokens_per_minute=7500)
        for key in cache._keys:
            try:
                await key.client.chat.completions.create(
                    model=settings.GROQ_MODEL, max_tokens=50, messages=[{"role": "user", "content": "Say ok."}])
            except Stopped:
                break


if __name__ == "__main__":
    asyncio.run(main())
