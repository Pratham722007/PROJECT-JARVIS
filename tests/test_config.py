"""Tests for centralized TOML configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.core.config import load_config, validate_loopback_url
from jarvis.core.exceptions import ConfigError, SecurityPolicyError


def test_default_config_loads_safely() -> None:
    cfg = load_config(env={})
    assert cfg.application.name == "JARVIS"
    assert cfg.ollama.model == "qwen3.5:4b"
    assert cfg.ollama.base_url == "http://127.0.0.1:11434"
    assert cfg.automation.enabled is False
    assert cfg.automation.dry_run is True
    assert cfg.automation.allow_shell is False
    assert cfg.privacy.allow_cloud_inference is False
    assert cfg.privacy.telemetry is False
    assert cfg.performance.preload_model is False


def test_missing_default_and_local_fall_back_gracefully(tmp_path: Path) -> None:
    cfg = load_config(project_root=tmp_path, env={})
    assert cfg.ollama.model == "qwen3.5:4b"
    assert cfg.automation.enabled is False


def test_explicit_missing_config_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_config(config_path=tmp_path / "does_not_exist.toml", env={})


def test_invalid_toml_syntax_raises(tmp_path: Path) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text("[ollama\nmodel = 'broken'", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config_path=bad, env={})


def test_incorrect_type_for_int_and_bool_rejected(tmp_path: Path) -> None:
    bad_int = tmp_path / "bad_int.toml"
    bad_int.write_text("[ollama]\ncontext_length = true\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config_path=bad_int, env={})

    bad_bool = tmp_path / "bad_bool.toml"
    bad_bool.write_text("[application]\ndebug = 'yes'\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config_path=bad_bool, env={})


def test_invalid_timeout_and_memory_thresholds_rejected(tmp_path: Path) -> None:
    bad_timeout = tmp_path / "bad_timeout.toml"
    bad_timeout.write_text("[ollama]\nrequest_timeout_seconds = 1\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(config_path=bad_timeout, env={})

    bad_mem = tmp_path / "bad_mem.toml"
    bad_mem.write_text(
        "[performance]\nmemory_warning_mb = 2048\nmemory_critical_mb = 3000\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(config_path=bad_mem, env={})


@pytest.mark.parametrize(
    "remote_url",
    [
        "https://api.openai.com/v1",
        "http://192.168.1.5:11434",
        "http://example.com:11434",
        "http://0.0.0.0:11434",
    ],
)
def test_non_loopback_endpoint_rejected(remote_url: str) -> None:
    with pytest.raises(SecurityPolicyError):
        validate_loopback_url(remote_url)


@pytest.mark.parametrize(
    "local_url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:11434/",
        "http://[::1]:11434",
    ],
)
def test_loopback_endpoints_allowed(local_url: str) -> None:
    assert validate_loopback_url(local_url).startswith("http://")


def test_automation_and_cloud_cannot_be_enabled_in_phase_1() -> None:
    with pytest.raises(SecurityPolicyError):
        load_config(env={"JARVIS_AUTOMATION_ENABLED": "true"})

    with pytest.raises(SecurityPolicyError):
        load_config(env={"JARVIS_ALLOW_CLOUD_INFERENCE": "true"})


def test_env_and_cli_override_precedence() -> None:
    cfg = load_config(
        env={"JARVIS_OLLAMA_MODEL": "qwen2.5-coder:7b", "JARVIS_LOG_LEVEL": "debug"},
        cli_overrides={"ollama": {"model": "qwen3.5:4b"}},
    )
    assert cfg.ollama.model == "qwen3.5:4b"
    assert cfg.logging.level == "DEBUG"
