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


@dataclass(frozen=True)
class PerformanceConfig:
    monitor_resources: bool = True
    memory_monitor_mb: int = 5120
    memory_warning_mb: int = 4096
    memory_critical_mb: int = 2048
    maximum_parallel_requests: int = 1
    preload_model: bool = False
    max_history_messages: int = 10


@dataclass(frozen=True)
class SpeechConfig:
    """Reserved for Phase 2 (STT) and Phase 4 (TTS)."""

    enabled: bool = False
    recognition_engine: str = "whisper.cpp"
    recognition_model: str = "base"
    synthesis_engine: str = "windows"
    voice: str = "Microsoft David Desktop"
    push_to_talk: bool = True
    wake_word_enabled: bool = False


@dataclass(frozen=True)
class AutomationConfig:
    """Desktop automation controls; MUST remain disabled in Phase 1."""

    enabled: bool = False
    dry_run: bool = True
    allow_shell: bool = False
    require_confirmation: bool = True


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
        return data


def _require_bool(section: str, key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"[{section}].{key} must be a boolean, got {type(value).__name__}.")
    return value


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


def _validate_and_build(raw: dict[str, Any], project_root: Path) -> JarvisConfig:
    app_raw = raw.get("application", {})
    ollama_raw = raw.get("ollama", {})
    perf_raw = raw.get("performance", {})
    speech_raw = raw.get("speech", {})
    auto_raw = raw.get("automation", {})
    privacy_raw = raw.get("privacy", {})
    log_raw = raw.get("logging", {})

    for name, section in [
        ("application", app_raw),
        ("ollama", ollama_raw),
        ("performance", perf_raw),
        ("speech", speech_raw),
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
    )

    speech_cfg = SpeechConfig(
        enabled=_require_bool("speech", "enabled", speech_raw.get("enabled", False)),
        recognition_engine=_require_str(
            "speech", "recognition_engine", speech_raw.get("recognition_engine", "whisper.cpp")
        ),
        recognition_model=_require_str(
            "speech", "recognition_model", speech_raw.get("recognition_model", "base")
        ),
        synthesis_engine=_require_str(
            "speech", "synthesis_engine", speech_raw.get("synthesis_engine", "windows")
        ),
        voice=_require_str("speech", "voice", speech_raw.get("voice", "Microsoft David Desktop")),
        push_to_talk=_require_bool("speech", "push_to_talk", speech_raw.get("push_to_talk", True)),
        wake_word_enabled=_require_bool(
            "speech", "wake_word_enabled", speech_raw.get("wake_word_enabled", False)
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
        automation=auto_cfg,
        privacy=privacy_cfg,
        logging=log_cfg,
        project_root=project_root,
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
