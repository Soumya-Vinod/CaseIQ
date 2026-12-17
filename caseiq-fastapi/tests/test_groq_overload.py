"""Groq overload, through the real Groq SDK with a fake network.

Mocking the SDK's own method (tests/test_llm_key_rotation.py) cannot show
whether the SDK itself sleeps and retries before our code sees a 429.
"""
from __future__ import annotations

import groq
import httpx
import pytest

from app.core.config import settings
from app.core.exceptions import LLMBusyError
from app.services import llm
from app.services.llm import LLMService

REPLY = {
    "id": "1", "object": "chat.completion", "created": 0, "model": "m",
    "choices": [{"index": 0, "finish_reason": "stop",
                 "message": {"role": "assistant", "content": "served"}}],
}


@pytest.fixture
def groq_calls(monkeypatch):
    """Keys used, in order. Any key containing "limited" gets a 429."""
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = request.headers["authorization"].removeprefix("Bearer ")
        calls.append(key)
        if "limited" in key:
            return httpx.Response(429, headers={"retry-after": "30"}, json={"error": {}})
        return httpx.Response(200, json=REPLY)

    class FakeNetworkGroq(groq.AsyncGroq):
        def __init__(self, **kwargs) -> None:
            super().__init__(
                http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)), **kwargs
            )

    async def no_sleeping(seconds):
        raise AssertionError(f"slept {seconds}s instead of using the next key")

    monkeypatch.setattr(llm, "AsyncGroq", FakeNetworkGroq)
    monkeypatch.setattr("anyio.sleep", no_sleeping)
    return calls


def _service(monkeypatch, *keys: str) -> LLMService:
    for i in range(1, 10):
        name = "GROQ_API_KEY" if i == 1 else f"GROQ_API_KEY_{i}"
        monkeypatch.setattr(settings, name, keys[i - 1] if i <= len(keys) else None)
    return LLMService()


async def test_one_429_moves_to_the_next_key_without_sleeping(monkeypatch, groq_calls):
    service = _service(monkeypatch, "limited-1", "good-2")
    assert await service._call([{"role": "user", "content": "hi"}]) == "served"
    assert groq_calls == ["limited-1", "good-2"]


async def test_429_on_every_key_is_busy_after_one_try_each(monkeypatch, groq_calls):
    service = _service(monkeypatch, "limited-1", "limited-2", "limited-3")
    with pytest.raises(LLMBusyError) as exc_info:
        await service._call([{"role": "user", "content": "hi"}])
    assert groq_calls == ["limited-1", "limited-2", "limited-3"]
    assert exc_info.value.status_code == 503
    assert exc_info.value.message == "CaseIQ is busy, please try again in a minute."
