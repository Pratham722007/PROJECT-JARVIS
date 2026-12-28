"""Phase 4 local text-to-speech subsystem (Piper target voice + explicit fallbacks).

All heavy/optional audio and ONNX dependencies are imported lazily so default
text-only CLI startup never loads Piper, ONNX Runtime, or audio streams.
"""

from jarvis.speech.tts.base import (
    JARVIS_GB_HIGH_PROFILE,
    AudioClip,
    TTSProfile,
    TTSProvider,
    TTSState,
    TTSStatus,
)
from jarvis.speech.tts.segmenter import (
    PhraseSegmenter,
    prepare_text_for_speech,
)

__all__ = [
    "AudioClip",
    "JARVIS_GB_HIGH_PROFILE",
    "PhraseSegmenter",
    "TTSProfile",
    "TTSProvider",
    "TTSState",
    "TTSStatus",
    "prepare_text_for_speech",
]
