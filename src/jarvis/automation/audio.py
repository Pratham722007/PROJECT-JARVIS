"""Read-only battery status and bounded Windows Core Audio endpoint controls (pycaw)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class AudioEndpointState:
    """Snapshot of the default Windows playback endpoint (distinct from /tts volume!)."""

    endpoint_id: str
    volume_percent: int
    muted: bool


class AudioEndpointAdapterProtocol(Protocol):
    def get_state(self) -> tuple[AudioEndpointState | None, str]: ...
    def set_volume(
        self, expected_endpoint_id: str, target_percent: int
    ) -> tuple[bool, AudioEndpointState | None, str]: ...
    def set_mute(
        self, expected_endpoint_id: str, mute: bool
    ) -> tuple[bool, AudioEndpointState | None, str]: ...


class RealAudioEndpointAdapter:
    """Core Audio adapter via pycaw (endpoint-bound, readback-verified, COM-safe)."""

    def _get_endpoint(self) -> tuple[object | None, str, str]:
        try:
            from pycaw.pycaw import AudioUtilities
        except ImportError as exc:
            return None, "", f"pycaw/comtypes is not installed: {exc}"

        try:
            dev = AudioUtilities.GetSpeakers()
            if dev is None:
                return None, "", "No default Windows playback endpoint found."
            endpoint_id = str(getattr(dev, "id", "") or "default-speakers")
            return dev.EndpointVolume, endpoint_id, ""
        except Exception as exc:
            return None, "", f"Windows Core Audio unavailable: {exc}"

    def get_state(self) -> tuple[AudioEndpointState | None, str]:
        vol, eid, err = self._get_endpoint()
        if vol is None:
            return None, err
        try:
            pct = int(round(float(vol.GetMasterVolumeLevelScalar()) * 100.0))  # type: ignore[attr-defined]
            muted = bool(vol.GetMute())  # type: ignore[attr-defined]
            return AudioEndpointState(endpoint_id=eid, volume_percent=pct, muted=muted), ""
        except Exception as exc:
            return None, f"Failed reading Windows volume state: {exc}"

    def set_volume(
        self, expected_endpoint_id: str, target_percent: int
    ) -> tuple[bool, AudioEndpointState | None, str]:
        vol, eid, err = self._get_endpoint()
        if vol is None:
            return False, None, err
        if eid != expected_endpoint_id:
            return False, None, "Default playback endpoint changed before confirmation."
        clamped = max(0, min(100, int(target_percent)))
        try:
            vol.SetMasterVolumeLevelScalar(clamped / 100.0, None)  # type: ignore[attr-defined]
            time.sleep(0.05)
            after, r_err = self.get_state()
            if after is None:
                return False, None, r_err or "Readback failed."
            if abs(after.volume_percent - clamped) <= 2:
                return True, after, ""
            return (
                False,
                after,
                f"Expected {clamped}% volume, read back {after.volume_percent}%.",
            )
        except Exception as exc:
            return False, None, f"Failed setting Windows volume: {exc}"

    def set_mute(
        self, expected_endpoint_id: str, mute: bool
    ) -> tuple[bool, AudioEndpointState | None, str]:
        vol, eid, err = self._get_endpoint()
        if vol is None:
            return False, None, err
        if eid != expected_endpoint_id:
            return False, None, "Default playback endpoint changed before confirmation."
        try:
            vol.SetMute(1 if mute else 0, None)  # type: ignore[attr-defined]
            time.sleep(0.05)
            after, r_err = self.get_state()
            if after is None:
                return False, None, r_err or "Readback failed."
            if after.muted == mute:
                return True, after, ""
            return False, after, "Mute state readback did not match requested value."
        except Exception as exc:
            return False, None, f"Failed setting Windows mute state: {exc}"


def read_battery_status() -> str:
    """Read local battery percentage and charging state cleanly via psutil."""
    try:
        import psutil

        batt = psutil.sensors_battery()
    except Exception as exc:
        return f"Battery status could not be read: {exc}"

    if batt is None:
        return "No battery detected on this system."
    pct = int(round(float(batt.percent)))
    plug = "plugged in" if batt.power_plugged else "on battery"
    return f"Battery is at {pct}% ({plug})."


def default_microphone_id() -> str:
    """Windows' id of the current default microphone, or "" when unknown."""
    try:
        from pycaw.pycaw import AudioUtilities

        return str(AudioUtilities.GetMicrophone().GetId())
    except Exception:
        return ""


def read_microphone_setting() -> str:
    """Describe the Windows microphone level and mute state (never records or changes it)."""
    try:
        from pycaw.pycaw import AudioUtilities

        device = AudioUtilities.CreateDevice(AudioUtilities.GetMicrophone())
        volume = device.EndpointVolume
        level = int(round(float(volume.GetMasterVolumeLevelScalar()) * 100.0))
        if volume.GetMute():
            return "Your microphone is muted in Windows."
        return f"Your Windows microphone level is {level}%."
    except Exception:
        return ""
