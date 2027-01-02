"""The model's side of scripts/eval_safety_dev_set.py, without a model."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.exceptions import LLMBusyError
from app.services.llm import llm_service
from scripts import eval_safety_dev_set as ev


async def test_a_failed_or_missing_answer_is_not_a_yes_or_a_no(monkeypatch):
    replies = {"a": {"at_risk": True}, "b": {"at_risk": False}, "c": {"sections": []}, "d": None}

    async def identify(message, **_kwargs):
        if replies[message] is None:
            raise LLMBusyError()
        return replies[message]

    monkeypatch.setattr(llm_service, "identify_sections", identify)
    assert await ev.ask_model(list("abcd")) == [True, False, None, None]


async def test_counting_sends_nothing(monkeypatch, tmp_path, capsys):
    async def call(*_args, **_kwargs):
        pytest.fail("asked the model")

    monkeypatch.setattr(llm_service, "_call", call)
    args = SimpleNamespace(cache=tmp_path / "none.json", count_requests=True)
    await ev.with_model([{"message": "one"}, {"message": "two"}], ["three", "one"], args)
    assert capsys.readouterr().out.startswith("3 requests")
