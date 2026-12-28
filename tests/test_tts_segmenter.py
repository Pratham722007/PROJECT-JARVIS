"""Offline tests for speech-friendly text preparation and streaming phrase segmentation."""

from __future__ import annotations

from jarvis.speech.tts.segmenter import (
    PhraseSegmenter,
    contains_unsupported_script_for_english,
    prepare_text_for_speech,
)


def test_prepare_text_strips_code_urls_secrets_and_labels_simulations() -> None:
    sim = prepare_text_for_speech(
        "[SIMULATION] Would switch to next tab.\nNo desktop action was executed."
    )
    assert sim.startswith("Simulation only.")
    assert "No action was executed." in sim

    code = prepare_text_for_speech("Here is the fix:\n```python\nprint(1)\n```")
    assert "print(1)" not in code
    assert "code is available in the terminal" in code.lower()

    url = prepare_text_for_speech("See https://example.com/path for details.")
    assert "https://" not in url

    secret = prepare_text_for_speech("token sk-1234567890abcdefghijklmnop")
    assert "sk-1234567890" not in secret

    units = prepare_text_for_speech("Available 4.44 GiB, 391, 17 × 23, 3.5.")
    assert "4.44 gigabytes" in units
    assert "391" in units
    assert "multiplied by" in units
    assert "3.5" in units


def test_unsupported_hindi_script_kept_text_only_for_english_voice() -> None:
    assert contains_unsupported_script_for_english("भारत की राजधानी क्या है?") is True
    assert prepare_text_for_speech("भारत की राजधानी क्या है?") == ""


def test_segmenter_handles_fragmented_tokens_decimals_abbrevs_and_single_flush() -> None:
    seg = PhraseSegmenter()
    out: list[str] = []
    tokens = ["Dr", ". ", "Smith ", "measured ", "4", ".", "44 ", "GiB. ", "Next ", "sentence"]
    for tok in tokens:
        out.extend(seg.feed(tok))
    assert out == ["Dr. Smith measured 4.44 gigabytes."]
    assert seg.flush() == ["Next sentence"]
    # Second flush must return empty (never duplicate/replay).
    assert seg.flush() == []
