"""Offline tests for zero-LLM safe local utilities (arithmetic, units, time, RAM)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from jarvis.commands.utilities import try_handle_utility
from jarvis.core.types import MemorySnapshot, MemoryStatus
from jarvis.memory.session import UtilityState


def test_arithmetic_precedence_spoken_numbers_and_followup() -> None:
    r1 = try_handle_utility("What is 17 multiplied by 23?", UtilityState())
    assert r1.handled is True and r1.text == "391"
    assert r1.new_number == Decimal("391")

    state = UtilityState(last_number=r1.new_number)
    r2 = try_handle_utility("Divide that by 17", state)
    assert r2.handled is True and r2.text == "23"

    r3 = try_handle_utility("What is 12 plus 3 times 4?", UtilityState())
    assert r3.handled is True and r3.text == "24"

    r4 = try_handle_utility("What is five plus seven?", UtilityState())
    assert r4.handled is True and r4.text == "12"

    r5 = try_handle_utility("What is 5 divided by 0?", UtilityState())
    assert r5.handled is True and r5.error is True and r5.invalidate_utility is True
    assert "zero" in r5.text.lower()


def test_unit_conversions_and_followup() -> None:
    r1 = try_handle_utility("Convert 5 km to metres", UtilityState())
    assert r1.handled is True and r1.text == "5,000 m"

    state = UtilityState(
        last_number=r1.new_number,
        last_unit_category=r1.unit_category,
        last_unit=r1.unit_symbol,
        last_quantity=r1.unit_quantity,
    )
    r2 = try_handle_utility("And in centimetres?", state)
    assert r2.handled is True and r2.text == "500,000 cm"

    r_temp = try_handle_utility("Convert 0 C to F", UtilityState())
    assert r_temp.handled is True and r_temp.text == "32 °F"

    r_bad = try_handle_utility("Convert 5 km to kg", UtilityState())
    assert r_bad.handled is True and r_bad.error is True


def test_time_date_and_ram_utilities_use_injected_sources() -> None:
    fixed = datetime(2026, 12, 28, 10, 30, tzinfo=UTC)
    rt = try_handle_utility("What time is it?", UtilityState(), clock=lambda: fixed)
    assert rt.handled is True and "10:30 AM" in rt.text and "UTC" in rt.text

    rd = try_handle_utility("What is today's date?", UtilityState(), clock=lambda: fixed)
    assert rd.handled is True and "28 December 2026" in rd.text

    snap = MemorySnapshot(
        total_bytes=16 * 1024**3,
        available_bytes=int(3.56 * 1024**3),
        used_percent=77.7,
        status=MemoryStatus.WARNING,
    )
    rr = try_handle_utility(
        "How much RAM is available?", UtilityState(), memory_reader=lambda: snap
    )
    assert rr.handled is True and "3.56 GiB" in rr.text


@pytest.mark.parametrize(
    "text",
    [
        "Explain why multiplication works",
        "__import__('os').system('whoami')",
        "What is (1+2+3+4+5+6+7+8+9+10+11+12+13+14+15+16+17+18+19+20+21+22+23+24+25+26)?",
        "What is 10000000000000000000000000 * 10?",
    ],
)
def test_conceptual_and_unsafe_expressions_handled_safely(text: str) -> None:
    res = try_handle_utility(text, UtilityState())
    if text.startswith("Explain"):
        assert res.handled is False
    else:
        assert res.error is True or res.handled is False
