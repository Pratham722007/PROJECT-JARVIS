"""Centralized TOML configuration loading, validation, and path resolution."""

from __future__ import annotations

import ipaddress
import os
import tomllib
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from jarvis.core.exceptions import ConfigError, SecurityPolicyError

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
_VALID_ENVIRONMENTS = frozenset({"development", "testing", "production"})
_VALID_SPEECH_LANGUAGES = frozenset({"auto", "en", "hi"})
_VALID_TTS_MODES = frozenset({"sentence", "complete"})
_VALID_TTS_OVERLAP_MODES = frozenset({"economy", "balanced", "text"})
_VALID_TTS_FALLBACKS = frozenset({"text", "windows"})
_UNSAFE_PATH_CHARS = (";", "&", "|", "`", "$", "\n", "\r")


def find_project_root(start_path: Path | None = None) -> Path:
    """Locate the repository root dynamically without hardcoding absolute paths."""
    if start_path is not None:
        return start_path.resolve()

    candidates = [Path(__file__).resolve().parents[3], Path.cwd().resolve()]
    for base in candidates:
        if (base / "config" / "default.toml").is_file() or (base / "pyproject.toml").is_file():
            return base
    return Path(__file__).resolve().parents[3]


def validate_loopback_url(url: str) -> str:
    """Ensure an AI endpoint strictly targets a local loopback address."""
    if not isinstance(url, str) or not url.strip():
        raise ConfigError("Ollama base_url must be a non-empty URL string.")

    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ConfigError(f"Ollama base_url must use http or https scheme, got: {parsed.scheme!r}")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ConfigError(f"Ollama base_url is missing a hostname: {url!r}")

    is_loopback = hostname in _LOOPBACK_HOSTS
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            is_loopback = False

    if not is_loopback:
        raise SecurityPolicyError(
            f"Refusing non-loopback AI endpoint {url!r}. Phase 1 allows local loopback only."
        )

    if parsed.port is not None and not (1 <= parsed.port <= 65535):
        raise ConfigError(f"Ollama base_url port out of range: {parsed.port}")

    return cleaned


@dataclass(frozen=True)
class ApplicationConfig:
    name: str = "JARVIS"
    version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False


@dataclass(frozen=True)
class OllamaConfig:
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3.5:4b"
    context_length: int = 2048
    temperature: float = 0.0
    max_tokens: int = 128
    thinking: bool = False
    stream: bool = True
    connect_timeout_seconds: int = 5
    request_timeout_seconds: int = 120
    keep_alive: str = "2m"
    auto_start: bool = False
    small_model: str = ""  # Answers when memory is short. Empty means off.


@dataclass(frozen=True)
class PerformanceConfig:
    monitor_resources: bool = True
    memory_monitor_mb: int = 5120
    memory_warning_mb: int = 4096
    memory_critical_mb: int = 2048
    min_warm_headroom_mb: int = 512
    audio_capture_min_available_mb: int = 256
    speech_min_available_mb: int = 768
    tts_min_available_mb: int = 384
    maximum_parallel_requests: int = 1
    preload_model: bool = False
    max_history_messages: int = 10
    small_model_min_free_mb: int = 3072  # An estimate until the small model is measured.


@dataclass(frozen=True)
class SpeechConfig:
    """Phase 2 push-to-talk local STT settings; synthesis reserved for Phase 4."""

    enabled: bool = False
    recognition_engine: str = "whisper.cpp"
    recognition_model: str = "base"
    model_path: str = "models/whisper/ggml-base.bin"
    engine_path: str = ""
    # Used only when the language is English; other languages keep `model_path`.
    english_model_path: str = "models/whisper/ggml-base.en.bin"
    english_prompt: str = ""
    fast_short_audio: bool = True
    language: str = "auto"
    device: str = "default"
    synthesis_engine: str = "windows"
    voice: str = "Microsoft David Desktop"
    push_to_talk: bool = True
    push_to_talk_key: str = "F8"
    min_recording_ms: int = 250
    max_recording_seconds: int = 15
    target_sample_rate_hz: int = 16000
    transcription_timeout_seconds: int = 30
    review_transcript: bool = True
    initial_prompt: str = ""
    beam_size: int = 5
    best_of: int = 5
    max_context: int = 0
    threads: int = 4
    temperature: float = 0.0


@dataclass(frozen=True)
class TTSConfig:
    """Phase 4 local speech output (Piper target voice; text fallback by default)."""

    enabled: bool = False
    profile: str = "jarvis_gb_high"
    model_path: str = "models/piper/jarvis_gb_high/en_GB-jarvis-high.onnx"
    config_path: str = "models/piper/jarvis_gb_high/en_GB-jarvis-high.onnx.json"
    output_device: str = "default"
    gain: float = 0.45
    speed: float = 1.0
    mode: str = "sentence"
    overlap_mode: str = "economy"
    fallback: str = "text"
    max_queued_segments: int = 2
    idle_release_seconds: int = 60


@dataclass(frozen=True)
class WakeWordConfig:
    """Hands-free listening for "Hey JARVIS" (off until the owner starts it)."""

    enabled: bool = False
    keyword: str = "Hey JARVIS"
    provider: str = "openwakeword"
    model_dir: str = "models/wake"
    threshold: float = 0.5
    check_threshold: float = 0.02
    cooldown_seconds: float = 2.0
    acknowledgement: str = "spoken"
    acknowledgement_text: str = "Yes, sir?"
    acknowledgement_delay_ms: int = 700
    verify_phrase: bool = True


@dataclass(frozen=True)
class ListeningConfig:
    vad: str = "silero"
    speech_threshold: float = 0.5
    pre_roll_ms: int = 500
    end_silence_ms: int = 800
    initial_timeout_seconds: float = 7.0
    max_command_seconds: float = 15.0


@dataclass(frozen=True)
class ConversationSessionConfig:
    follow_up_enabled: bool = True
    follow_up_timeout_seconds: float = 60.0
    max_session_seconds: int = 3600
    max_turns: int = 100
    reset_on_end: bool = True


@dataclass(frozen=True)
class InterruptionConfig:
    voice_interrupt_enabled: bool = False
    voice_interrupt_threshold: float = 0.8
    stop_hotkey_enabled: bool = True


@dataclass(frozen=True)
class BackgroundConfig:
    start_muted: bool = False
    confirmation_timeout_seconds: int = 30


@dataclass(frozen=True)
class AutomationConfig:
    """Desktop automation controls; MUST remain disabled in Phase 1."""

    enabled: bool = False
    dry_run: bool = True
    allow_shell: bool = False
    require_confirmation: bool = True


@dataclass(frozen=True)
class StartupConfig:
    """What the owner wants switched on when JARVIS starts.

    Only the real terminal and background mode apply this. Tests, diagnostics and the
    verification scripts always begin with everything off.
    """

    hands_free: bool = False
    speak: bool = False
    control: bool = False
    run_everyday_actions: bool = False


@dataclass(frozen=True)
class OnlineConfig:
    """Weather and news lookups. Only the place or topic asked about is sent."""

    enabled: bool = False
    city: str = ""


@dataclass(frozen=True)
class CalendarConfig:
    """An .ics file, or the calendar's private https address (works like a password)."""

    source: str = ""


@dataclass(frozen=True)
class PrivacyConfig:
    store_audio: bool = False
    store_conversations: bool = False
    allow_cloud_inference: bool = False
    telemetry: bool = False


@dataclass(frozen=True)
class LoggingConfig:
    level: str = "INFO"
    log_to_file: bool = True
    log_conversation_content: bool = False
    max_file_size_mb: int = 5
    backup_count: int = 3


@dataclass(frozen=True)
class JarvisConfig:
    """Validated top-level JARVIS configuration object."""

    application: ApplicationConfig = field(default_factory=ApplicationConfig)
    ollama: OllamaConfig = field(default_factory=OllamaConfig)
    performance: PerformanceConfig = field(default_factory=PerformanceConfig)
    speech: SpeechConfig = field(default_factory=SpeechConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    wake_word: WakeWordConfig = field(default_factory=WakeWordConfig)
    listening: ListeningConfig = field(default_factory=ListeningConfig)
    conversation_session: ConversationSessionConfig = field(
        default_factory=ConversationSessionConfig
    )
    interruption: InterruptionConfig = field(default_factory=InterruptionConfig)
    background: BackgroundConfig = field(default_factory=BackgroundConfig)
    startup: StartupConfig = field(default_factory=StartupConfig)
    online: OnlineConfig = field(default_factory=OnlineConfig)
    calendar: CalendarConfig = field(default_factory=CalendarConfig)
    automation: AutomationConfig = field(default_factory=AutomationConfig)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    project_root: Path = field(default_factory=find_project_root)

    @property
    def logs_dir(self) -> Path:
        return self.project_root / "logs"

    @property
    def data_dir(self) -> Path:
        return self.project_root / "data"

    @property
    def benchmarks_dir(self) -> Path:
        return self.project_root / "benchmarks"

    def to_safe_dict(self) -> dict[str, Any]:
        """Serialize configuration for display without exposing absolute paths unnecessarily."""
        data = asdict(self)
        data["project_root"] = str(self.project_root)
        if data["calendar"]["source"]:
            data["calendar"]["source"] = "(set, not shown)"
        return data


def _require_bool(section: str, key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"[{section}].{key} must be a boolean, got {type(value).__name__}.")
    return value


def _optional_text(section: str, key: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"[{section}].{key} must be text.")
    return value.strip()


def _require_int(section: str, key: str, value: Any, *, minimum: int, maximum: int) -> int:
    # bool is a subclass of int in Python; reject booleans explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"[{section}].{key} must be an integer, got {type(value).__name__}.")
    if not (minimum <= value <= maximum):
        raise ConfigError(
            f"[{section}].{key} must be between {minimum} and {maximum}, got {value}."
        )
    return value


def _require_float(
    section: str, key: str, value: Any, *, minimum: float, maximum: float
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"[{section}].{key} must be a number, got {type(value).__name__}.")
    result = float(value)
    if not (minimum <= result <= maximum):
        raise ConfigError(
            f"[{section}].{key} must be between {minimum} and {maximum}, got {result}."
        )
    return result


def _require_str(section: str, key: str, value: Any, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"[{section}].{key} must be a string, got {type(value).__name__}.")
    stripped = value.strip()
    if not allow_empty and not stripped:
        raise ConfigError(f"[{section}].{key} must not be empty.")
    return stripped


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _read_toml_file(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML syntax in {path.name}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Unable to read configuration file {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Configuration file {path.name} must contain a TOML table.")
    return data


def _parse_bool_env(name: str, raw: str) -> bool:
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"Environment variable {name} must be a boolean, got {raw!r}.")


def _parse_int_env(name: str, raw: str) -> int:
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"Environment variable {name} must be an integer, got {raw!r}.") from exc


def _apply_env_overrides(raw: dict[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    overrides: dict[str, dict[str, Any]] = {}

    def _set(section: str, key: str, value: Any) -> None:
        overrides.setdefault(section, {})[key] = value

    if "JARVIS_ENV" in env:
        _set("application", "environment", env["JARVIS_ENV"])
    if "JARVIS_DEBUG" in env:
        _set("application", "debug", _parse_bool_env("JARVIS_DEBUG", env["JARVIS_DEBUG"]))
    if "JARVIS_OLLAMA_BASE_URL" in env:
        _set("ollama", "base_url", env["JARVIS_OLLAMA_BASE_URL"])
    if "JARVIS_OLLAMA_MODEL" in env:
        _set("ollama", "model", env["JARVIS_OLLAMA_MODEL"])
    if "JARVIS_LOG_LEVEL" in env:
        _set("logging", "level", env["JARVIS_LOG_LEVEL"].upper())
    if "JARVIS_MEMORY_WARNING_MB" in env:
        _set(
            "performance",
            "memory_warning_mb",
            _parse_int_env("JARVIS_MEMORY_WARNING_MB", env["JARVIS_MEMORY_WARNING_MB"]),
        )
    if "JARVIS_MEMORY_CRITICAL_MB" in env:
        _set(
            "performance",
            "memory_critical_mb",
            _parse_int_env("JARVIS_MEMORY_CRITICAL_MB", env["JARVIS_MEMORY_CRITICAL_MB"]),
        )
    if "JARVIS_AUTOMATION_ENABLED" in env:
        _set(
            "automation",
            "enabled",
            _parse_bool_env("JARVIS_AUTOMATION_ENABLED", env["JARVIS_AUTOMATION_ENABLED"]),
        )
    if "JARVIS_ALLOW_CLOUD_INFERENCE" in env:
        _set(
            "privacy",
            "allow_cloud_inference",
            _parse_bool_env(
                "JARVIS_ALLOW_CLOUD_INFERENCE", env["JARVIS_ALLOW_CLOUD_INFERENCE"]
            ),
        )

    return _deep_merge(raw, overrides)


def _build_hands_free(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate the Phase 7 sections. Missing sections keep safe defaults."""

    def _table(name: str) -> Mapping[str, Any]:
        section = raw.get(name, {})
        if not isinstance(section, Mapping):
            raise ConfigError(f"Section [{name}] must be a TOML table.")
        return section

    def _flag(sec: str, key: str, default: bool) -> bool:
        return _require_bool(sec, key, _table(sec).get(key, default))

    def _num(sec: str, key: str, default: float, low: float, high: float) -> float:
        return _require_float(
            sec, key, _table(sec).get(key, default), minimum=low, maximum=high
        )

    def _whole(sec: str, key: str, default: int, low: int, high: int) -> int:
        return _require_int(sec, key, _table(sec).get(key, default), minimum=low, maximum=high)

    def _choice(sec: str, key: str, default: str, allowed: set[str]) -> str:
        value = _require_str(sec, key, _table(sec).get(key, default)).lower()
        if value not in allowed:
            raise ConfigError(f"[{sec}].{key} must be one of {sorted(allowed)}, got {value!r}.")
        return value

    def _optional(sec: str, key: str) -> str:
        return _optional_text(sec, key, _table(sec).get(key, ""))

    wake = _table("wake_word")
    keyword = _require_str("wake_word", "keyword", wake.get("keyword", "Hey JARVIS"))
    if keyword.lower() != "hey jarvis":
        # Renaming the setting would not change what the trained model listens for.
        raise ConfigError('[wake_word].keyword must be "Hey JARVIS"; the model knows no other.')
    model_dir = _require_str("wake_word", "model_dir", wake.get("model_dir", "models/wake"))
    if any(ch in model_dir for ch in _UNSAFE_PATH_CHARS):
        raise SecurityPolicyError("[wake_word].model_dir contains prohibited characters.")
    return {
        "wake_word": WakeWordConfig(
            enabled=_flag("wake_word", "enabled", False),
            keyword="Hey JARVIS",
            provider=_choice("wake_word", "provider", "openwakeword", {"openwakeword"}),
            model_dir=model_dir,
            threshold=_num("wake_word", "threshold", 0.5, 0.1, 0.99),
            check_threshold=_num("wake_word", "check_threshold", 0.02, 0.01, 0.99),
            cooldown_seconds=_num("wake_word", "cooldown_seconds", 2.0, 0.0, 30.0),
            acknowledgement=_choice(
                "wake_word", "acknowledgement", "spoken", {"spoken", "sound", "silent"}
            ),
            acknowledgement_text=_require_str(
                "wake_word", "acknowledgement_text", wake.get("acknowledgement_text", "Yes, sir?")
            )[:80],
            acknowledgement_delay_ms=_whole(
                "wake_word", "acknowledgement_delay_ms", 700, 300, 3000
            ),
            verify_phrase=_flag("wake_word", "verify_phrase", True),
        ),
        "listening": ListeningConfig(
            vad=_choice("listening", "vad", "silero", {"silero", "energy"}),
            speech_threshold=_num("listening", "speech_threshold", 0.5, 0.1, 0.95),
            pre_roll_ms=_whole("listening", "pre_roll_ms", 500, 80, 2000),
            end_silence_ms=_whole("listening", "end_silence_ms", 800, 300, 3000),
            initial_timeout_seconds=_num(
                "listening", "initial_timeout_seconds", 7.0, 2.0, 30.0
            ),
            max_command_seconds=_num("listening", "max_command_seconds", 15.0, 3.0, 28.0),
        ),
        "conversation_session": ConversationSessionConfig(
            follow_up_enabled=_flag("conversation_session", "follow_up_enabled", True),
            follow_up_timeout_seconds=_num(
                "conversation_session", "follow_up_timeout_seconds", 60.0, 3.0, 120.0
            ),
            max_session_seconds=_whole(
                "conversation_session", "max_session_seconds", 3600, 30, 7200
            ),
            max_turns=_whole("conversation_session", "max_turns", 100, 1, 200),
            reset_on_end=_flag("conversation_session", "reset_on_end", True),
        ),
        "interruption": InterruptionConfig(
            voice_interrupt_enabled=_flag("interruption", "voice_interrupt_enabled", False),
            voice_interrupt_threshold=_num(
                "interruption", "voice_interrupt_threshold", 0.8, 0.3, 0.99
            ),
            stop_hotkey_enabled=_flag("interruption", "stop_hotkey_enabled", True),
        ),
        "background": BackgroundConfig(
            start_muted=_flag("background", "start_muted", False),
            confirmation_timeout_seconds=_whole(
                "background", "confirmation_timeout_seconds", 30, 10, 60
            ),
        ),
        "startup": StartupConfig(
            hands_free=_flag("startup", "hands_free", False),
            speak=_flag("startup", "speak", False),
            control=_flag("startup", "control", False),
            run_everyday_actions=_flag("startup", "run_everyday_actions", False),
        ),
        "online": OnlineConfig(
            enabled=_flag("online", "enabled", False),
            city=_optional("online", "city")[:60],
        ),
        "calendar": CalendarConfig(source=_optional("calendar", "source")),
    }


def _validate_and_build(raw: dict[str, Any], project_root: Path) -> JarvisConfig:
    app_raw = raw.get("application", {})
    ollama_raw = raw.get("ollama", {})
    perf_raw = raw.get("performance", {})
    speech_raw = raw.get("speech", {})
    tts_raw = raw.get("tts", {})
    auto_raw = raw.get("automation", {})
    privacy_raw = raw.get("privacy", {})
    log_raw = raw.get("logging", {})

    for name, section in [
        ("application", app_raw),
        ("ollama", ollama_raw),
        ("performance", perf_raw),
        ("speech", speech_raw),
        ("tts", tts_raw),
        ("automation", auto_raw),
        ("privacy", privacy_raw),
        ("logging", log_raw),
    ]:
        if not isinstance(section, Mapping):
            raise ConfigError(f"Section [{name}] must be a TOML table.")

    environment = _require_str(
        "application", "environment", app_raw.get("environment", "development")
    ).lower()
    if environment not in _VALID_ENVIRONMENTS:
        raise ConfigError(
            f"[application].environment must be one of {sorted(_VALID_ENVIRONMENTS)}, "
            f"got {environment!r}."
        )

    app_cfg = ApplicationConfig(
        name=_require_str("application", "name", app_raw.get("name", "JARVIS")),
        version=_require_str("application", "version", app_raw.get("version", "0.1.0")),
        environment=environment,
        debug=_require_bool("application", "debug", app_raw.get("debug", False)),
    )

    ollama_cfg = OllamaConfig(
        base_url=validate_loopback_url(ollama_raw.get("base_url", "http://127.0.0.1:11434")),
        model=_require_str("ollama", "model", ollama_raw.get("model", "qwen3.5:4b")),
        context_length=_require_int(
            "ollama", "context_length", ollama_raw.get("context_length", 2048),
            minimum=256, maximum=32768,
        ),
        temperature=_require_float(
            "ollama", "temperature", ollama_raw.get("temperature", 0.0),
            minimum=0.0, maximum=2.0,
        ),
        max_tokens=_require_int(
            "ollama", "max_tokens", ollama_raw.get("max_tokens", 128),
            minimum=1, maximum=4096,
        ),
        thinking=_require_bool("ollama", "thinking", ollama_raw.get("thinking", False)),
        stream=_require_bool("ollama", "stream", ollama_raw.get("stream", True)),
        connect_timeout_seconds=_require_int(
            "ollama", "connect_timeout_seconds", ollama_raw.get("connect_timeout_seconds", 5),
            minimum=1, maximum=60,
        ),
        request_timeout_seconds=_require_int(
            "ollama", "request_timeout_seconds", ollama_raw.get("request_timeout_seconds", 120),
            minimum=5, maximum=600,
        ),
        keep_alive=_require_str("ollama", "keep_alive", ollama_raw.get("keep_alive", "2m")),
        auto_start=_require_bool("ollama", "auto_start", ollama_raw.get("auto_start", False)),
        small_model=_optional_text("ollama", "small_model", ollama_raw.get("small_model", "")),
    )

    mem_monitor = _require_int(
        "performance", "memory_monitor_mb", perf_raw.get("memory_monitor_mb", 5120),
        minimum=512, maximum=65536,
    )
    mem_warning = _require_int(
        "performance", "memory_warning_mb", perf_raw.get("memory_warning_mb", 4096),
        minimum=256, maximum=65536,
    )
    mem_critical = _require_int(
        "performance", "memory_critical_mb", perf_raw.get("memory_critical_mb", 2048),
        minimum=128, maximum=65536,
    )
    if mem_critical >= mem_warning:
        raise ConfigError(
            "[performance].memory_critical_mb must be lower than memory_warning_mb."
        )
    if mem_warning > mem_monitor:
        raise ConfigError(
            "[performance].memory_warning_mb must be less than or equal to memory_monitor_mb."
        )

    perf_cfg = PerformanceConfig(
        monitor_resources=_require_bool(
            "performance", "monitor_resources", perf_raw.get("monitor_resources", True)
        ),
        memory_monitor_mb=mem_monitor,
        memory_warning_mb=mem_warning,
        memory_critical_mb=mem_critical,
        min_warm_headroom_mb=_require_int(
            "performance",
            "min_warm_headroom_mb",
            perf_raw.get("min_warm_headroom_mb", 512),
            minimum=128,
            maximum=8192,
        ),
        audio_capture_min_available_mb=_require_int(
            "performance",
            "audio_capture_min_available_mb",
            perf_raw.get("audio_capture_min_available_mb", 256),
            minimum=64,
            maximum=4096,
        ),
        speech_min_available_mb=_require_int(
            "performance",
            "speech_min_available_mb",
            perf_raw.get("speech_min_available_mb", 768),
            minimum=128,
            maximum=8192,
        ),
        tts_min_available_mb=_require_int(
            "performance",
            "tts_min_available_mb",
            perf_raw.get("tts_min_available_mb", 384),
            minimum=128,
            maximum=4096,
        ),
        maximum_parallel_requests=_require_int(
            "performance", "maximum_parallel_requests",
            perf_raw.get("maximum_parallel_requests", 1),
            minimum=1, maximum=4,
        ),
        preload_model=_require_bool(
            "performance", "preload_model", perf_raw.get("preload_model", False)
        ),
        max_history_messages=_require_int(
            "performance", "max_history_messages", perf_raw.get("max_history_messages", 10),
            minimum=0, maximum=100,
        ),
        small_model_min_free_mb=_require_int(
            "performance", "small_model_min_free_mb",
            perf_raw.get("small_model_min_free_mb", max(3072, mem_critical)),
            minimum=mem_critical, maximum=65536,
        ),
    )

    language = _require_str(
        "speech", "language", speech_raw.get("language", "auto")
    ).lower()
    if language not in _VALID_SPEECH_LANGUAGES:
        raise ConfigError(
            f"[speech].language must be one of {sorted(_VALID_SPEECH_LANGUAGES)}, "
            f"got {language!r}."
        )

    model_path = _require_str(
        "speech", "model_path", speech_raw.get("model_path", "models/whisper/ggml-base.bin")
    )
    if any(ch in model_path for ch in _UNSAFE_PATH_CHARS):
        raise SecurityPolicyError("[speech].model_path contains prohibited characters.")

    engine_path = _require_str(
        "speech", "engine_path", speech_raw.get("engine_path", ""), allow_empty=True
    )
    if engine_path and any(ch in engine_path for ch in _UNSAFE_PATH_CHARS):
        raise SecurityPolicyError("[speech].engine_path contains prohibited characters.")

    english_model = _require_str(
        "speech", "english_model_path",
        speech_raw.get("english_model_path", "models/whisper/ggml-base.en.bin"),
        allow_empty=True,
    )
    if english_model and any(ch in english_model for ch in _UNSAFE_PATH_CHARS):
        raise SecurityPolicyError("[speech].english_model_path contains prohibited characters.")

    min_rec_ms = _require_int(
        "speech", "min_recording_ms", speech_raw.get("min_recording_ms", 250),
        minimum=50, maximum=5000,
    )
    max_rec_s = _require_int(
        "speech", "max_recording_seconds", speech_raw.get("max_recording_seconds", 15),
        minimum=1, maximum=60,
    )
    if min_rec_ms >= max_rec_s * 1000:
        raise ConfigError(
            "[speech].min_recording_ms must be smaller than max_recording_seconds * 1000."
        )

    speech_cfg = SpeechConfig(
        enabled=_require_bool("speech", "enabled", speech_raw.get("enabled", False)),
        recognition_engine=_require_str(
            "speech", "recognition_engine", speech_raw.get("recognition_engine", "whisper.cpp")
        ),
        recognition_model=_require_str(
            "speech", "recognition_model", speech_raw.get("recognition_model", "base")
        ),
        model_path=model_path,
        engine_path=engine_path,
        english_model_path=english_model,
        english_prompt=_require_str(
            "speech", "english_prompt", speech_raw.get("english_prompt", ""), allow_empty=True
        )[:400],
        fast_short_audio=_require_bool(
            "speech", "fast_short_audio", speech_raw.get("fast_short_audio", True)
        ),
        language=language,
        device=_require_str("speech", "device", speech_raw.get("device", "default")),
        synthesis_engine=_require_str(
            "speech", "synthesis_engine", speech_raw.get("synthesis_engine", "windows")
        ),
        voice=_require_str("speech", "voice", speech_raw.get("voice", "Microsoft David Desktop")),
        push_to_talk=_require_bool("speech", "push_to_talk", speech_raw.get("push_to_talk", True)),
        push_to_talk_key=_require_str(
            "speech", "push_to_talk_key", speech_raw.get("push_to_talk_key", "F8")
        ).upper(),
        min_recording_ms=min_rec_ms,
        max_recording_seconds=max_rec_s,
        target_sample_rate_hz=_require_int(
            "speech",
            "target_sample_rate_hz",
            speech_raw.get("target_sample_rate_hz", 16000),
            minimum=8000,
            maximum=48000,
        ),
        transcription_timeout_seconds=_require_int(
            "speech",
            "transcription_timeout_seconds",
            speech_raw.get("transcription_timeout_seconds", 30),
            minimum=5,
            maximum=180,
        ),
        review_transcript=_require_bool(
            "speech", "review_transcript", speech_raw.get("review_transcript", True)
        ),
        initial_prompt=_require_str(
            "speech", "initial_prompt", speech_raw.get("initial_prompt", ""), allow_empty=True
        ),
        beam_size=_require_int(
            "speech", "beam_size", speech_raw.get("beam_size", 5), minimum=1, maximum=16
        ),
        best_of=_require_int(
            "speech", "best_of", speech_raw.get("best_of", 5), minimum=1, maximum=16
        ),
        max_context=_require_int(
            "speech", "max_context", speech_raw.get("max_context", 0), minimum=-1, maximum=256
        ),
        threads=_require_int(
            "speech", "threads", speech_raw.get("threads", 4), minimum=1, maximum=32
        ),
        temperature=_require_float(
            "speech", "temperature", speech_raw.get("temperature", 0.0), minimum=0.0, maximum=1.0
        ),
    )

    tts_model_path = _require_str(
        "tts",
        "model_path",
        tts_raw.get("model_path", "models/piper/jarvis_gb_high/en_GB-jarvis-high.onnx"),
    )
    tts_config_path = _require_str(
        "tts",
        "config_path",
        tts_raw.get("config_path", "models/piper/jarvis_gb_high/en_GB-jarvis-high.onnx.json"),
    )
    if any(ch in tts_model_path for ch in _UNSAFE_PATH_CHARS) or any(
        ch in tts_config_path for ch in _UNSAFE_PATH_CHARS
    ):
        raise SecurityPolicyError("[tts] model/config path contains prohibited characters.")

    tts_mode = _require_str("tts", "mode", tts_raw.get("mode", "sentence")).lower()
    if tts_mode not in _VALID_TTS_MODES:
        raise ConfigError(
            f"[tts].mode must be one of {sorted(_VALID_TTS_MODES)}, got {tts_mode!r}."
        )
    tts_overlap = _require_str(
        "tts", "overlap_mode", tts_raw.get("overlap_mode", "economy")
    ).lower()
    if tts_overlap not in _VALID_TTS_OVERLAP_MODES:
        raise ConfigError(
            f"[tts].overlap_mode must be one of {sorted(_VALID_TTS_OVERLAP_MODES)}, "
            f"got {tts_overlap!r}."
        )
    tts_fallback = _require_str("tts", "fallback", tts_raw.get("fallback", "text")).lower()
    if tts_fallback not in _VALID_TTS_FALLBACKS:
        raise ConfigError(
            f"[tts].fallback must be one of {sorted(_VALID_TTS_FALLBACKS)}, got {tts_fallback!r}."
        )

    tts_cfg = TTSConfig(
        enabled=_require_bool("tts", "enabled", tts_raw.get("enabled", False)),
        profile=_require_str("tts", "profile", tts_raw.get("profile", "jarvis_gb_high")),
        model_path=tts_model_path,
        config_path=tts_config_path,
        output_device=_require_str("tts", "output_device", tts_raw.get("output_device", "default")),
        gain=_require_float("tts", "gain", tts_raw.get("gain", 0.45), minimum=0.0, maximum=1.0),
        speed=_require_float("tts", "speed", tts_raw.get("speed", 1.0), minimum=0.5, maximum=2.0),
        mode=tts_mode,
        overlap_mode=tts_overlap,
        fallback=tts_fallback,
        max_queued_segments=_require_int(
            "tts", "max_queued_segments", tts_raw.get("max_queued_segments", 2),
            minimum=1, maximum=16,
        ),
        idle_release_seconds=_require_int(
            "tts", "idle_release_seconds", tts_raw.get("idle_release_seconds", 60),
            minimum=0, maximum=600,
        ),
    )

    auto_enabled = _require_bool("automation", "enabled", auto_raw.get("enabled", False))
    allow_shell = _require_bool("automation", "allow_shell", auto_raw.get("allow_shell", False))
    dry_run = _require_bool("automation", "dry_run", auto_raw.get("dry_run", True))
    if auto_enabled:
        raise SecurityPolicyError(
            "Real desktop automation cannot be enabled in Phase 1 ([automation].enabled = true)."
        )
    if allow_shell:
        raise SecurityPolicyError(
            "Shell execution is prohibited in Phase 1 ([automation].allow_shell = true)."
        )
    if not dry_run:
        raise SecurityPolicyError(
            "Phase 1 requires simulation mode ([automation].dry_run = true)."
        )

    auto_cfg = AutomationConfig(
        enabled=auto_enabled,
        dry_run=dry_run,
        allow_shell=allow_shell,
        require_confirmation=_require_bool(
            "automation", "require_confirmation", auto_raw.get("require_confirmation", True)
        ),
    )

    allow_cloud = _require_bool(
        "privacy", "allow_cloud_inference", privacy_raw.get("allow_cloud_inference", False)
    )
    if allow_cloud:
        raise SecurityPolicyError(
            "Cloud inference is prohibited in Phase 1 ([privacy].allow_cloud_inference = true)."
        )
    telemetry = _require_bool("privacy", "telemetry", privacy_raw.get("telemetry", False))
    if telemetry:
        raise SecurityPolicyError("Telemetry is prohibited ([privacy].telemetry = true).")

    privacy_cfg = PrivacyConfig(
        store_audio=_require_bool("privacy", "store_audio", privacy_raw.get("store_audio", False)),
        store_conversations=_require_bool(
            "privacy", "store_conversations", privacy_raw.get("store_conversations", False)
        ),
        allow_cloud_inference=allow_cloud,
        telemetry=telemetry,
    )

    log_level = _require_str("logging", "level", log_raw.get("level", "INFO")).upper()
    if log_level not in _VALID_LOG_LEVELS:
        raise ConfigError(
            f"[logging].level must be one of {sorted(_VALID_LOG_LEVELS)}, got {log_level!r}."
        )

    log_cfg = LoggingConfig(
        level=log_level,
        log_to_file=_require_bool("logging", "log_to_file", log_raw.get("log_to_file", True)),
        log_conversation_content=_require_bool(
            "logging", "log_conversation_content", log_raw.get("log_conversation_content", False)
        ),
        max_file_size_mb=_require_int(
            "logging", "max_file_size_mb", log_raw.get("max_file_size_mb", 5),
            minimum=1, maximum=100,
        ),
        backup_count=_require_int(
            "logging", "backup_count", log_raw.get("backup_count", 3),
            minimum=0, maximum=20,
        ),
    )

    return JarvisConfig(
        application=app_cfg,
        ollama=ollama_cfg,
        performance=perf_cfg,
        speech=speech_cfg,
        tts=tts_cfg,
        automation=auto_cfg,
        privacy=privacy_cfg,
        logging=log_cfg,
        project_root=project_root,
        **_build_hands_free(raw),
    )


def load_config(
    config_path: Path | None = None,
    *,
    project_root: Path | None = None,
    env: Mapping[str, str] | None = None,
    cli_overrides: Mapping[str, Mapping[str, Any]] | None = None,
) -> JarvisConfig:
    """Load, merge, and validate JARVIS configuration.

    Precedence: CLI overrides > environment variables > config/local.toml > config/default.toml.
    Missing default or local config files fall back gracefully to built-in defaults.
    """
    root = find_project_root(project_root)
    merged: dict[str, Any] = {}

    if config_path is not None:
        if not config_path.is_file():
            raise ConfigError(f"Specified configuration file does not exist: {config_path}")
        merged = _read_toml_file(config_path)
    else:
        default_path = root / "config" / "default.toml"
        if default_path.is_file():
            merged = _deep_merge(merged, _read_toml_file(default_path))

        local_path = root / "config" / "local.toml"
        if local_path.is_file():
            merged = _deep_merge(merged, _read_toml_file(local_path))

    effective_env = os.environ if env is None else env
    merged = _apply_env_overrides(merged, effective_env)

    if cli_overrides:
        merged = _deep_merge(merged, cli_overrides)

    return _validate_and_build(merged, root)
