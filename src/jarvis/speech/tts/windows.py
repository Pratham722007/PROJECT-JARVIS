"""Optional offline Windows SAPI fallback (explicitly selected only; never silent)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

from jarvis.speech.audio_processor import safe_remove_files
from jarvis.speech.tts.base import AudioClip, TTSProvider, TTSStatus


class WindowsSAPIBackend(TTSProvider):
    """Offline Windows System.Speech fallback (separate from the target Piper voice)."""

    def __init__(self, voice_name: str = "Microsoft David Desktop") -> None:
        self.voice_name = voice_name
        self._cancelled = threading.Event()

    def get_status(self) -> TTSStatus:
        available = sys.platform == "win32"
        return TTSStatus(
            profile_id="windows_sapi",
            backend_name="windows_sapi",
            runtime_installed=available,
            model_present=available,
            config_present=available,
            hash_verified=False,
            ready=available,
            sample_rate_hz=22050,
            espeak_voice=self.voice_name,
            loaded=False,
            detail=(
                f"Fallback Windows SAPI voice ({self.voice_name}). "
                "NOTE: Fallback does NOT replace the target Piper jarvis_gb_high voice."
                if available
                else "Windows SAPI is only available on Windows."
            ),
        )

    def synthesize(self, text: str, *, speed: float = 1.0) -> AudioClip:
        if sys.platform != "win32" or not text.strip():
            return AudioClip(
                pcm16_bytes=b"",
                sample_rate_hz=22050,
                backend="windows_sapi",
                profile_id="windows_sapi",
            )
        self._cancelled.clear()
        t0 = time.perf_counter()
        fd, raw_path = tempfile.mkstemp(prefix="jarvis_sapi_", suffix=".wav")
        os.close(fd)
        wav_path = Path(raw_path)
        rate_int = max(-10, min(10, int(round((float(speed) - 1.0) * 5))))

        # Pass text via environment variable to avoid any shell/script quoting injection.
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = [int]$env:JARVIS_SAPI_RATE; "
            "try { $s.SelectVoice($env:JARVIS_SAPI_VOICE) } catch { }; "
            "$s.SetOutputToWaveFile($env:JARVIS_SAPI_OUT); "
            "$s.Speak($env:JARVIS_SAPI_TEXT); "
            "$s.Dispose()"
        )
        env = os.environ.copy()
        env["JARVIS_SAPI_RATE"] = str(rate_int)
        env["JARVIS_SAPI_VOICE"] = self.voice_name
        env["JARVIS_SAPI_OUT"] = str(wav_path)
        env["JARVIS_SAPI_TEXT"] = text.strip()

        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=20,
            )
            if self._cancelled.is_set():
                return AudioClip(
                    pcm16_bytes=b"",
                    sample_rate_hz=22050,
                    backend="windows_sapi",
                    profile_id="windows_sapi",
                )
            with wave.open(str(wav_path), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                pcm = wf.readframes(wf.getnframes())
            duration_s = (len(pcm) / max(1, ch * sw)) / max(1, sr)
            return AudioClip(
                pcm16_bytes=pcm,
                sample_rate_hz=sr,
                channels=ch,
                sample_width=sw,
                duration_s=round(duration_s, 3),
                synthesis_s=round(time.perf_counter() - t0, 3),
                backend="windows_sapi",
                profile_id="windows_sapi",
            )
        finally:
            safe_remove_files([wav_path])

    def cancel(self) -> None:
        self._cancelled.set()
