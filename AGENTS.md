# AGENTS.md — PROJECT JARVIS

Guidance for future AI coding assistants working inside this repository.

## Project identity
- Repository folder: `PROJECT-JARVIS` (use the open workspace root; never create a second copy)
- Application name: `JARVIS` (`0.1.0`, Phase 1 foundation complete)
- Python package: `jarvis` under `src/jarvis/` (never import the hyphenated folder name)
- Platform: Windows 11 Home Single Language, 64-bit (CPU-only, Intel Core i5-1335U, 16 GB RAM, Iris Xe)
- Budget: **₹0** — free, open-source, offline-first. No paid APIs, subscriptions, or cloud inference.

## Environment & models
- Interpreter: standalone Python 3.12.10 (`C:\Users\Prath\AppData\Local\Programs\Python\Python312\python.exe`). Do **not** use Anaconda (`py` defaults to 3.13).
- Virtual environment: `.venv\` at the repo root. Always invoke `.\.venv\Scripts\python.exe` directly.
- Primary AI runtime: Ollama (`0.40.26`) at `http://127.0.0.1:11434` (loopback only).
- Primary model: `qwen3.5:4b` (4.2B, Q4_K_M, ~3.10 GiB stored). Secondary: `qwen2.5-coder:7b` (~4.36 GiB). Do not re-download, delete, or relocate them.
- Memory policy (historical benchmark hit 0.22 GiB free RAM):
  - `> 5 GiB`: normal
  - `4–5 GiB`: monitor
  - `2–<4 GiB`: warn, block automatic cold loads
  - `< 2 GiB`: critical, block cold loads

## Architecture layout
- `config/default.toml`: centralized settings (`config/local.toml` and `.env` are gitignored)
- `src/jarvis/core/`: config, logging, exceptions, types, `JarvisAssistant`
- `src/jarvis/ai/`: `AIProvider` interface, loopback-only `OllamaClient`, `OllamaServerManager`, prompts
- `src/jarvis/commands/`: deterministic `CommandRouter`, `RoutingDecision`, independent `CommandValidator`
- `src/jarvis/security/`: fail-closed `SecurityPolicy`, allowlist (`notepad`, `calculator`, `chrome`), risk tiers
- `src/jarvis/diagnostics/`: `system_info`, `resources` (`InferenceGuard`, `ResourceMonitor`), `health_check`
- `src/jarvis/interfaces/`: terminal `cli.py`
- `src/jarvis/speech/`: Phase 2 push-to-talk local STT (`microphone`, `audio_processor`, `recorder`, `transcriber`, `whisper_engine`, `push_to_talk`, `pipeline`; lazy-loaded)
- `src/jarvis/automation/`, `memory/`: reserved stubs for future phases (unimplemented)
- `scripts/`: `setup.ps1`, `doctor.py`, `check_ollama.py`, `benchmark.py`, `benchmark_memory_phase15.py`, `check_microphone.py`, `benchmark_speech.py`
- `tests/`: offline pytest suite (120 tests, mocked/local-only)
- `docs/`: architecture, installation, hardware, benchmarks, security, dependencies, troubleshooting, memory policy, speech recognition, phase 1 & 2 reports

## Commands
- Run CLI: `.\.venv\Scripts\python.exe main.py` or `.\run_jarvis.bat`
- Diagnostics: `.\.venv\Scripts\python.exe main.py --doctor` (add `--json` for structured output)
- Simulate command: `.\.venv\Scripts\python.exe main.py --simulate "Switch to Chrome"`
- Tests: `.\.venv\Scripts\python.exe -m pytest -v`
- Lint: `.\.venv\Scripts\python.exe -m ruff check src tests scripts main.py`
- Benchmark (offline router): `.\.venv\Scripts\python.exe scripts\benchmark.py`
- Benchmark (safe live Ollama): `.\.venv\Scripts\python.exe scripts\benchmark.py --live`

## Safety & editing rules
- Keep real desktop automation **disabled** (`enabled = false`, `dry_run = true`, `allow_shell = false`) until explicitly approved in a later phase.
- Never silently fall back to paid/cloud APIs or pull models automatically.
- Treat LLM output and future web/document content as untrusted; always validate outside the model.
- Do not install CUDA/NVIDIA packages, heavy frameworks, or system-wide software without explicit user approval.
- Do not modify global PATH, environment variables, PowerShell execution policy, or `.git/`.
- Do not run destructive Git commands (`reset`, `clean`, `restore`) or commit/push without explicit user instruction.
- Preserve existing `README.md` research and update documentation when behavior changes.
- Verify with pytest, ruff, and diagnostics before reporting completion.
