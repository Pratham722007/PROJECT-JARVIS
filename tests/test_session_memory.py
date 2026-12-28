"""Offline tests for volatile SessionMemory and conservative context budgeting."""

from __future__ import annotations

import pytest

from jarvis.memory.context import (
    ContextOverflowError,
    estimate_tokens,
    pack_context_messages,
)
from jarvis.memory.session import Exchange, SessionMemory, contains_probable_secret


def test_session_memory_bounds_secrets_and_generation_fencing() -> None:
    mem = SessionMemory(max_exchanges=2)
    gen, _ = mem.begin_request()

    assert mem.commit_exchange(gen, "Turn 1", "Reply 1") is True
    assert mem.commit_exchange(gen, "Turn 2", "Reply 2") is True
    assert mem.commit_exchange(gen, "Turn 3", "Reply 3") is True
    # Only newest 2 complete exchanges retained.
    assert [e.user for e in mem.exchanges] == ["Turn 2", "Turn 3"]

    # Secret-bearing input is refused from session memory.
    assert contains_probable_secret("api_key=abcdef1234567890") is True
    assert mem.commit_exchange(gen, "my password=supersecret", "noted") is False
    assert len(mem.exchanges) == 2

    # Forget increments generation -> stale request CANNOT recreate forgotten turns.
    old_gen = gen
    mem.forget()
    assert mem.exchanges == ()
    assert mem.commit_exchange(old_gen, "stale user", "stale reply") is False
    assert mem.exchanges == ()


def test_unicode_hindi_token_estimate_is_conservative() -> None:
    en = estimate_tokens("Hello world, how are you?")
    hi = estimate_tokens("भारत की राजधानी क्या है?")
    assert en >= 5
    # Devanagari uses conservative higher token estimate per code point.
    assert hi > en


def test_pack_context_drops_oldest_complete_pairs_never_orphans() -> None:
    exchanges = [
        Exchange(user=f"Question number {i} " + ("word " * 20), assistant="Answer " * 20)
        for i in range(6)
    ]
    msgs, report = pack_context_messages(
        "You are JARVIS.",
        "Latest question",
        exchanges,
        context_window=260,
        reserved_output=64,
        safety_margin=16,
    )
    assert msgs[0].role == "system"
    assert msgs[-1].role == "user" and msgs[-1].content == "Latest question"
    # Remaining middle messages must be strictly alternating user/assistant pairs.
    middle = msgs[1:-1]
    assert len(middle) % 2 == 0
    for idx in range(0, len(middle), 2):
        assert middle[idx].role == "user"
        assert middle[idx + 1].role == "assistant"
    assert report.dropped_exchanges > 0
    assert report.sent_exchanges + report.dropped_exchanges == len(exchanges)
    assert report.usage_label == "estimate"


def test_pack_context_overflow_and_blank_question() -> None:
    with pytest.raises(ContextOverflowError):
        pack_context_messages("sys", "   ", ())

    with pytest.raises(ContextOverflowError):
        pack_context_messages(
            "system prompt",
            "x " * 300,
            (),
            context_window=200,
            reserved_output=64,
            safety_margin=32,
        )
