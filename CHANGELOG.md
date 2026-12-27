# Changelog

All notable changes to PROJECT JARVIS will be documented in this file.

## [0.1.0] - 2026-12-27 (Phase 1 Foundation)

### Added
- Established modular `src/jarvis/` package layout inside the existing `PROJECT-JARVIS` Git repository.
- Created isolated Python 3.12 virtual environment (`.venv/`) with minimal dependencies (`psutil` runtime; `pytest`, `ruff`, `setuptools` dev).
- Centralized TOML configuration (`config/default.toml` + `jarvis.core.config`) with strict type/range validation, loopback-only endpoint enforcement, environment overrides, and CLI precedence.
- Rotating file + console logging (`jarvis.core.logging_config`) with conversation content excluded by default.
- Hardware, software, and Ollama diagnostics (`jarvis.diagnostics`) exposed via `--doctor`, `--doctor --json`, `/doctor`, and `scripts/doctor.py`.
- Conservative memory monitoring and single-request `InferenceGuard` (`jarvis.diagnostics.resources`).
- Local-only stdlib `OllamaClient` and separate `OllamaServerManager` (`jarvis.ai.ollama_client`) supporting version checks, model listing, running model inspection, chat, streaming, cancellation, and explicit unload without auto-downloads.
- Deterministic `CommandRouter` (`jarvis.commands.router`), structured `RoutingDecision` schema, independent `CommandValidator`, and fail-closed `SecurityPolicy` (`jarvis.security.policy`) enforcing simulation-only mode.
- Lightweight terminal CLI (`jarvis.interfaces.cli` + `main.py` + `run_jarvis.bat`) with slash commands and flags (`--version`, `--help`, `--doctor`, `--ask`, `--simulate`, `--benchmark`).
- Repeatable benchmarking script (`scripts/benchmark.py`) with memory-safe live Ollama mode and timestamped JSON output.
- PowerShell setup script (`scripts/setup.ps1`) and Ollama check script (`scripts/check_ollama.py`).
- Comprehensive offline unit test suite (`tests/`, 87 tests) passing with zero network or Ollama requirements.
- Project documentation (`docs/`, `AGENTS.md`, `ROADMAP.md`, extended `README.md`).

### Notes
- Voice capture, speech synthesis, wake word, persistent memory, GUI, and real desktop automation remain intentionally disabled and unimplemented in Phase 1.
