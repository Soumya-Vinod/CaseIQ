"""scripts/groq_budget.py through the real Groq SDK, with a fake network and clock."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core.config import settings
from app.core.exceptions import LLMBusyError
from app.services import llm
from scripts import groq_budget
from scripts.groq_budget import CallCounter, PacedCache, Stopped, read_log

REPLY = {"id": "1", "object": "chat.completion", "created": 0, "model": "m",
         "choices": [{"index": 0, "finish_reason": "stop",
                      "message": {"role": "assistant", "content": "reply"}}],
         "usage": {"prompt_tokens": 600, "completion_tokens": 400, "total_tokens": 1000}}


def ok(*, tokens_left=7000, requests_left=90, resets_in="21h36m0s"):
    return httpx.Response(200, json=REPLY, headers={
        "x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": str(tokens_left),
        "x-ratelimit-limit-requests": "100", "x-ratelimit-remaining-requests": str(requests_left),
        "x-ratelimit-reset-requests": resets_in})


def limited(per, retry_after="20"):
    return httpx.Response(429, headers={"retry-after": retry_after}, json={"error": {"message": (
        f"Rate limit reached for model `m` in organization `org_secret` on tokens per {per} (TPX): "
        "Limit 200000, Used 199500, Requested 900. Please try again.")}})


@pytest.fixture
def groq(monkeypatch, tmp_path):
    """groq(replies) -> a cache over two keys. .keys: key used per request; .waits: sleeps."""
    real_client, clock = llm.AsyncGroq, [1000.0]

    class Groq:
        keys: list[str] = []
        waits: list[float] = []

        def __call__(self, *replies, max_tokens=None, max_requests=None) -> PacedCache:
            queue = list(replies)

            def respond(request):
                self.keys.append(request.headers["authorization"])
                reply = queue.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

            monkeypatch.setattr(llm, "AsyncGroq", lambda **kw: real_client(
                http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)), **kw))
            service = llm.LLMService()
            monkeypatch.setattr(groq_budget, "llm_service", service)
            return PacedCache(tmp_path / "cache.json", 8000, max_tokens, max_requests)

    fake = Groq()
    fake.keys, fake.waits, fake.dir = [], [], tmp_path

    async def sleep(seconds):
        fake.waits.append(round(seconds, 1))
        clock[0] += seconds

    monkeypatch.setattr(groq_budget.asyncio, "sleep", sleep)
    monkeypatch.setattr(groq_budget.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(settings, "GROQ_API_KEY", "one")
    monkeypatch.setattr(settings, "GROQ_API_KEY_2", "two")
    for n in range(3, 10):  # a local .env may hold more
        monkeypatch.setattr(settings, f"GROQ_API_KEY_{n}", None)
    return fake


def ask(cache, text, max_tokens=1000):
    return cache([{"role": "user", "content": text}], max_tokens=max_tokens)


async def test_waits_until_the_headers_say_the_next_call_fits(groq):
    cache = groq(ok(tokens_left=200), ok())
    await ask(cache, "a")
    await ask(cache, "b")
    # 1,000 needed, 200 left, refilling at 8,000 a minute: 800 / 133.3 = 6.0 s.
    # Ten requests a minute asks for 6.5 s, which is longer.
    assert groq.waits == [6.5]
    cache = groq(ok(tokens_left=200), ok())
    await ask(cache, "c", max_tokens=4200)
    groq.waits.clear()
    await ask(cache, "d", max_tokens=4200)
    assert groq.waits == [30.0]


async def test_a_per_minute_429_waits_and_continues_on_the_same_key(groq):
    cache = groq(limited("minute"), ok())
    assert await ask(cache, "a") == "reply"
    assert groq.waits[0] == 21 and groq.keys == ["Bearer one"] * 2
    assert cache.stopped is None
    [hit] = read_log(groq.dir / "cache.429.jsonl")
    assert (hit["limit"], hit["retry_after_s"]) == ("tokens per minute", 20.0)


async def test_a_per_day_429_stops_the_run_without_trying_the_next_key(groq):
    cache = groq(ok(requests_left=70), limited("day"))
    assert await ask(cache, "a") == "reply"
    with pytest.raises(Stopped, match="daily limit reached on GROQ_API_KEY: 429, tokens per day"):
        await ask(cache, "b")
    with pytest.raises(Stopped):
        await ask(cache, "c")
    assert groq.keys == ["Bearer one", "Bearer one"]
    assert await ask(cache, "a") == "reply"  # what was paid for is still there
    [hit] = read_log(groq.dir / "cache.429.jsonl")
    assert hit["key"] == "GROQ_API_KEY"
    [call] = read_log(groq.dir / "cache.usage.jsonl")
    assert (call["key"], call["requests_left"]) == ("GROQ_API_KEY", 70)
    logs = "".join(p.read_text() for p in groq.dir.glob("*.jsonl"))
    assert "org_secret" not in logs


async def test_the_counter_sends_nothing_and_counts_only_what_is_not_cached(groq):
    await ask(groq(ok()), "a")
    counter = CallCounter(groq.dir / "cache.json")
    assert await ask(counter, "a") == "reply"
    assert counter.missing == set()
    assert await ask(counter, "b") == await ask(counter, "b") == CallCounter.REPLY
    await ask(counter, "c")
    assert len(counter.missing) == 2 and len(groq.keys) == 1


async def test_an_unknown_429_stops_without_trying_the_second_key(groq):
    cache = groq(httpx.Response(429, json={"error": {"message": "slow down"}}))
    with pytest.raises(Stopped):
        await ask(cache, "a")
    with pytest.raises(Stopped):
        await ask(cache, "b")
    assert groq.keys == ["Bearer one"] and "unknown" in cache.stopped


async def test_tries_again_only_when_no_connection_was_made(groq):
    cache = groq(httpx.ConnectError("certificate"), httpx.ConnectError("certificate"), ok(),
                 httpx.ReadError("cut off"))
    assert await ask(cache, "a") == "reply"
    assert cache.connect_retries == 2 and len(cache.usage) == 1
    groq.waits.clear()
    # The request may have been counted by Groq, so it is not sent again.
    with pytest.raises(LLMBusyError):
        await ask(cache, "b")
    assert len(groq.keys) == 4
    # Spaced from the try that got through, not from the first one.
    assert groq.waits == [6.5]


async def test_gives_up_on_endless_per_minute_429s(groq):
    cache = groq(*[limited("minute")] * 5)
    with pytest.raises(Stopped):
        await ask(cache, "a")


async def test_stops_before_the_token_cap_and_resumes_from_the_cache(groq):
    cache = groq(ok(), max_tokens=1500)
    assert await ask(cache, "a") == "reply"
    with pytest.raises(Stopped, match="1000 of 1500 used"):
        await ask(cache, "b")
    resumed = groq(ok(), max_tokens=1500)
    assert await ask(resumed, "a") == await ask(resumed, "b") == "reply"
    assert len(groq.keys) == 2 and len(read_log(groq.dir / "cache.usage.jsonl")) == 2


async def test_stops_at_the_request_cap_counting_retries_but_not_cache_hits(groq):
    cache = groq(limited("minute"), ok(), max_requests=2)
    assert await ask(cache, "a") == "reply"  # a 429, then the reply: two requests sent
    assert await ask(cache, "a") == "reply"  # from the cache: none sent
    with pytest.raises(Stopped, match="2 of 2 sent"):
        await ask(cache, "b")
    assert len(groq.keys) == 2


async def test_leaves_ten_requests_on_each_key_for_production(groq):
    cache = groq(ok(requests_left=11), ok(requests_left=10), ok(requests_left=9))
    for text in "abc":
        assert await ask(cache, text) == "reply"
    with pytest.raises(Stopped, match="10 of 100 requests left.*9 of 100 requests left"):
        await ask(cache, "d")
    assert groq.keys == ["Bearer one", "Bearer one", "Bearer two"]
    # The second key starts where the first ended, so they share a quota.
    assert [(k["left_at_first_reply"], k["left_at_last_reply"]) for k in cache.key_report()] == [(11, 10), (9, 9)]


async def test_every_reply_saves_what_is_left_and_when_it_resets(groq):
    cache = groq(ok(requests_left=70, resets_in="7h12m0.5s"), limited("minute"), ok(requests_left=69))
    await ask(cache, "a")
    await ask(cache, "b")
    [first, second] = read_log(groq.dir / "cache.usage.jsonl")
    assert (first["requests_left"], second["requests_left"]) == (70, 69)
    in_time = datetime.fromisoformat(first["requests_reset_at"]) - datetime.now(UTC)
    assert timedelta(hours=7, minutes=11) < in_time <= timedelta(hours=7, minutes=12, seconds=1)
    [hit] = read_log(groq.dir / "cache.429.jsonl")
    assert hit["requests_left"] is None and hit["requests_reset_at"] is None  # that reply had no headers
    assert cache.key_report()[0]["requests_reset_at"] == second["requests_reset_at"]


@pytest.mark.parametrize("first, next_keys", [
    (ok(requests_left=10, resets_in="21h36m0s"), ["Bearer two"] * 2),  # at the reserve, not reset yet
    (ok(requests_left=11, resets_in="21h21m36s"), ["Bearer two"] * 2),  # the other key has more left
    (ok(requests_left=10, resets_in="0ms"), ["Bearer one"] * 2),       # at the reserve, but reset since
])
async def test_a_new_run_chooses_keys_from_the_last_saved_reply(groq, first, next_keys):
    await ask(groq(first), "a")
    cache = groq(ok(), ok())
    await ask(cache, "b")
    await ask(cache, "c")
    assert groq.keys == ["Bearer one", *next_keys]


async def test_a_key_at_its_reserve_is_never_asked_again_before_its_reset(groq):
    await ask(groq(ok(requests_left=10)), "a")
    cache = groq(ok(requests_left=10))
    await ask(cache, "b")
    with pytest.raises(Stopped, match="kept for production"):
        await ask(cache, "c")
    with pytest.raises(Stopped):
        await ask(groq(), "c")
    assert groq.keys == ["Bearer one", "Bearer two"]
