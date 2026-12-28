"""Offline regression tests for microphone discovery, host APIs, and format checks."""

from __future__ import annotations

from typing import Any

from jarvis.speech.microphone import format_device_list, list_input_devices, resolve_input_device


class _FakeInputOutputPair:
    """Mimics sounddevice._InputOutputPair (indexable, NOT a list or tuple)."""

    def __init__(self, inp: int | None, out: int | None) -> None:
        self._items = [inp, out]

    def __getitem__(self, idx: int) -> int | None:
        return self._items[idx]

    def __repr__(self) -> str:
        return repr(self._items)


def _fake_devices() -> tuple[list[dict[str, object]], Any]:
    return (
        [
            {"name": "Speakers (Realtek)", "max_input_channels": 0, "default_samplerate": 48000.0},
            {"name": "Intel Mic Array", "max_input_channels": 2, "default_samplerate": 48000.0},
            {"name": "USB Headset Mic", "max_input_channels": 1, "default_samplerate": 16000.0},
        ],
        _FakeInputOutputPair(1, 0),
    )


def test_list_and_resolve_default_device_with_non_tuple_pair() -> None:
    """Regression test: sounddevice.default.device is _InputOutputPair, not list/tuple."""
    devices = list_input_devices(selected_device="default", query_fn=_fake_devices)
    assert len(devices) == 2  # Output-only speaker excluded
    assert devices[0].is_default is True
    assert devices[0].is_selected is True

    dev, err = resolve_input_device("default", query_fn=_fake_devices)
    assert err is None
    assert dev is not None and dev.index == 1 and dev.name == "Intel Mic Array"
    assert "Intel Mic Array" in format_device_list(devices)


def test_default_input_at_index_zero_is_not_treated_as_falsy() -> None:
    def _zero_default() -> tuple[list[dict[str, object]], Any]:
        return (
            [
                {"name": "Primary Mic", "max_input_channels": 2, "default_samplerate": 44100.0},
                {"name": "Speakers", "max_input_channels": 0, "default_samplerate": 48000.0},
            ],
            _FakeInputOutputPair(0, 1),
        )

    dev, err = resolve_input_device("default", query_fn=_zero_default)
    assert err is None
    assert dev is not None and dev.index == 0 and dev.name == "Primary Mic"


def test_explicit_missing_device_does_not_silently_fallback() -> None:
    dev, err = resolve_input_device("Missing BT Mic", query_fn=_fake_devices)
    assert dev is None
    assert err is not None
    assert "no silent fallback" in err.lower()


def test_ambiguous_device_name_rejected() -> None:
    def _dup_names() -> tuple[list[dict[str, object]], Any]:
        return (
            [
                {
                    "name": "Microphone Array (MME)",
                    "max_input_channels": 2,
                    "default_samplerate": 44100.0,
                },
                {
                    "name": "Microphone Array (WASAPI)",
                    "max_input_channels": 2,
                    "default_samplerate": 48000.0,
                },
            ],
            _FakeInputOutputPair(0, -1),
        )

    dev, err = resolve_input_device("Microphone Array", query_fn=_dup_names)
    assert dev is None
    assert err is not None and "ambiguous" in err.lower()


def test_output_only_explicit_index_rejected() -> None:
    dev, err = resolve_input_device(0, query_fn=_fake_devices)
    assert dev is None
    assert err is not None


def test_missing_default_and_permission_error_handled() -> None:
    def _no_devices() -> tuple[list[dict[str, object]], Any]:
        return [], _FakeInputOutputPair(-1, -1)

    dev, err = resolve_input_device("default", query_fn=_no_devices)
    assert dev is None and err is not None

    def _denied() -> tuple[list[dict[str, object]], Any]:
        raise PermissionError("Microphone access denied")

    dev2, err2 = resolve_input_device("default", query_fn=_denied)
    assert dev2 is None
    assert err2 is not None and "privacy" in err2.lower()


def test_portaudio_exception_handled() -> None:
    def _boom() -> tuple[list[dict[str, object]], Any]:
        raise RuntimeError("PortAudioError: backend unavailable")

    dev, err = resolve_input_device("default", query_fn=_boom)
    assert dev is None
    assert err is not None and "audio" in err.lower()
