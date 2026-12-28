"""Read-only microphone discovery, host API info, safe selection, and format validation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class InputDeviceInfo:
    """Metadata for a single audio input device."""

    index: int
    name: str
    max_input_channels: int
    default_sample_rate: float
    host_api: str = ""
    is_default: bool = False
    is_selected: bool = False


@dataclass(frozen=True)
class CaptureFormatResult:
    """Outcome of validating capture format via PortAudio without recording audio."""

    valid: bool
    sample_rate_hz: int
    channels: int
    dtype: str = "float32"
    detail: str = ""


def is_sounddevice_available() -> bool:
    """Return True if optional `sounddevice` package can be imported."""
    try:
        import sounddevice  # noqa: F401

        return True
    except Exception:
        return False


def _extract_input_index(default_obj: Any) -> int | None:
    """Extract input device index from any indexable pair (incl. _InputOutputPair) or int."""
    if isinstance(default_obj, bool) or default_obj is None:
        return None
    if isinstance(default_obj, int):
        return default_obj if default_obj >= 0 else None
    try:
        candidate = default_obj[0]
    except Exception:
        return None
    if isinstance(candidate, bool) or not isinstance(candidate, int):
        return None
    return candidate if candidate >= 0 else None


def _default_query_devices() -> tuple[list[dict[str, Any]], int | None]:
    import sounddevice as sd

    hostapis_raw: list[dict[str, Any]] = []
    try:
        hostapis_raw = [dict(h) for h in sd.query_hostapis()]
    except Exception:
        hostapis_raw = []

    raw_devices = sd.query_devices()
    devices: list[dict[str, Any]] = []
    for dev in raw_devices:
        entry = dict(dev)
        host_idx = entry.get("hostapi")
        if isinstance(host_idx, int) and 0 <= host_idx < len(hostapis_raw):
            entry.setdefault("hostapi_name", str(hostapis_raw[host_idx].get("name") or ""))
        devices.append(entry)

    # Prefer the public default-input query (`kind="input"`).
    default_idx: int | None = None
    try:
        default_dev = sd.query_devices(kind="input")
        if isinstance(default_dev, dict):
            idx = default_dev.get("index")
            if isinstance(idx, int) and not isinstance(idx, bool) and idx >= 0:
                default_idx = idx
    except Exception:
        default_idx = None

    # Fallback: read index 0 from sd.default.device (which is _InputOutputPair, NOT list/tuple).
    if default_idx is None:
        default_idx = _extract_input_index(sd.default.device)

    return devices, default_idx


def list_input_devices(
    *,
    selected_device: str | int = "default",
    query_fn: Callable[[], tuple[list[dict[str, Any]], Any]] | None = None,
) -> list[InputDeviceInfo]:
    """Enumerate available input devices without opening streams or recording audio."""
    loader = query_fn if query_fn is not None else _default_query_devices
    raw_devices, raw_default = loader()
    default_idx = _extract_input_index(raw_default)

    inputs: list[InputDeviceInfo] = []
    for idx, dev in enumerate(raw_devices):
        channels = int(dev.get("max_input_channels") or 0)
        if channels <= 0:
            continue
        is_def = default_idx is not None and idx == default_idx
        is_sel = False
        if selected_device in ("default", "", None):
            is_sel = is_def
        elif isinstance(selected_device, int) and not isinstance(selected_device, bool):
            is_sel = idx == selected_device
        elif isinstance(selected_device, str):
            sel_lower = selected_device.strip().lower()
            if sel_lower.isdigit():
                is_sel = idx == int(sel_lower)
            else:
                is_sel = sel_lower in str(dev.get("name") or "").lower()

        inputs.append(
            InputDeviceInfo(
                index=idx,
                name=str(dev.get("name") or f"Input {idx}"),
                max_input_channels=channels,
                default_sample_rate=float(dev.get("default_samplerate") or 0.0),
                host_api=str(dev.get("hostapi_name") or ""),
                is_default=is_def,
                is_selected=is_sel,
            )
        )
    return inputs


def resolve_input_device(
    selected_device: str | int = "default",
    *,
    query_fn: Callable[[], tuple[list[dict[str, Any]], Any]] | None = None,
) -> tuple[InputDeviceInfo | None, str | None]:
    """Resolve the active microphone safely.

    - Never silently picks device 0 or hardcodes an index.
    - Never silently falls back when an explicitly selected device disappears.
    - Rejects ambiguous substring matches so the wrong microphone is never opened.
    """
    try:
        devices = list_input_devices(selected_device=selected_device, query_fn=query_fn)
    except PermissionError as exc:
        return None, (
            f"Microphone permission denied ({exc}). "
            "Check Windows Settings > Privacy & security > Microphone."
        )
    except Exception as exc:
        return None, (
            f"Audio backend error while querying input devices ({type(exc).__name__}: {exc}). "
            "Check Windows Settings > Privacy & security > Microphone or restart JARVIS."
        )

    if not devices:
        return None, (
            "No microphone input devices detected. Connect a microphone or check "
            "Windows Settings > Privacy & security > Microphone."
        )

    if selected_device in ("default", "", None):
        default_match = next((d for d in devices if d.is_default), None)
        if default_match is not None:
            return default_match, None
        return None, (
            "No default Windows input device is configured. "
            "Use /mic to inspect devices or select one explicitly."
        )

    matches = [d for d in devices if d.is_selected]
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        names = ", ".join(f"[{m.index}] {m.name}" for m in matches)
        return None, (
            f"Ambiguous microphone selector {selected_device!r} matches multiple devices: "
            f"{names}. Specify the numeric device index instead."
        )

    return None, (
        f"Configured microphone {selected_device!r} is unavailable, output-only, or invalid. "
        "Please reselect a microphone with /mic before recording (no silent fallback used)."
    )


def check_capture_format(
    device_index: int | None,
    *,
    preferred_rate_hz: int = 16000,
    fallback_rate_hz: float | None = None,
    channels: int = 1,
    dtype: str = "float32",
    checker_fn: Callable[..., Any] | None = None,
) -> CaptureFormatResult:
    """Validate intended capture settings via PortAudio without opening a recording stream."""
    if checker_fn is None:
        try:
            import sounddevice as sd

            checker_fn = sd.check_input_settings
        except Exception as exc:
            return CaptureFormatResult(
                valid=False,
                sample_rate_hz=preferred_rate_hz,
                channels=channels,
                dtype=dtype,
                detail=f"Audio backend unavailable: {exc}",
            )

    candidates: list[int] = [int(preferred_rate_hz)]
    if fallback_rate_hz and int(round(fallback_rate_hz)) not in candidates:
        candidates.append(int(round(fallback_rate_hz)))
    for std_rate in (48000, 44100):
        if std_rate not in candidates:
            candidates.append(std_rate)

    last_error = ""
    for rate in candidates:
        try:
            checker_fn(
                device=device_index,
                channels=channels,
                dtype=dtype,
                samplerate=rate,
            )
            note = (
                "Native target rate supported."
                if rate == preferred_rate_hz
                else f"{preferred_rate_hz} Hz unsupported; will capture at {rate} Hz and resample."
            )
            return CaptureFormatResult(
                valid=True,
                sample_rate_hz=rate,
                channels=channels,
                dtype=dtype,
                detail=note,
            )
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"

    return CaptureFormatResult(
        valid=False,
        sample_rate_hz=preferred_rate_hz,
        channels=channels,
        dtype=dtype,
        detail=f"Unsupported capture format on device [{device_index}]: {last_error}",
    )


def format_device_list(devices: list[InputDeviceInfo]) -> str:
    """Format enumerated input devices cleanly for terminal display."""
    if not devices:
        return "No microphone input devices found."
    lines = ["Available microphone input devices (no audio recorded):"]
    for d in devices:
        flags = []
        if d.is_default:
            flags.append("default")
        if d.is_selected:
            flags.append("selected")
        flag_str = f" [{', '.join(flags)}]" if flags else ""
        rate = f"{d.default_sample_rate:.0f} Hz" if d.default_sample_rate > 0 else "unknown Hz"
        api = f" | {d.host_api}" if d.host_api else ""
        lines.append(
            f"  [{d.index}] {d.name}{api} | {d.max_input_channels} ch | {rate}{flag_str}"
        )
    return "\n".join(lines)
