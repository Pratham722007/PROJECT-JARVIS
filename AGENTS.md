# AGENTS.md — PROJECT JARVIS

Guidance for future AI coding assistants working inside this repository.

## Project identity
- Repository folder: `PROJECT-JARVIS` (use the open workspace root; never create a second copy)
- Application name: `JARVIS` (`0.1.0`, implemented through Phase 7; see `docs/phase_7_report.md` for what is still unverified live)
- Python package: `jarvis` under `src/jarvis/` (never import the hyphenated folder name)
- Platform: Windows 11 Home Single Language, 64-bit (CPU-only, Intel Core i5-1335U, 16 GB RAM, Iris Xe)
- Budget: **₹0** — free, open-source, offline-first. No paid APIs, subscriptions, or cloud inference.

## Environment & models
- Interpreter: standalone Python 3.12.10 (`C:\Users\Prath\AppData\Local\Programs\Python\Python312\python.exe`). Do **not** use Anaconda (`py` defaults to 3.13).
- Virtual environment: `.venv\` at the repo root. Always invoke `.\.venv\Scripts\python.exe` directly.
- Primary AI runtime: Ollama (`0.40.26`) at `http://127.0.0.1:11434` (loopback only).
- Primary model: `qwen3.5:4b` (4.2B, Q4_K_M, ~3.10 GiB stored). Secondary: `qwen2.5-coder:7b` (~4.36 GiB). Backup for low memory: `qwen3.5:2b-q4_K_M` (~1.81 GiB). Do not re-download, delete, or relocate them.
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
- `src/jarvis/security/`: fail-closed `SecurityPolicy`, risk tiers (fixed apps are in `automation/catalog.py`; since 2026-12-29 the owner also allows every Start menu app, found by `automation/apps.py`)
- `src/jarvis/diagnostics/`: `system_info`, `resources` (`InferenceGuard`, `ResourceMonitor`), `health_check`
- `src/jarvis/interfaces/`: terminal `cli.py`, `live_phase6.py` (supervised live checks)
- `src/jarvis/speech/`: Phase 2 push-to-talk local STT (`microphone`, `audio_processor`, `recorder`, `transcriber`, `whisper_engine`, `push_to_talk`, `pipeline`; lazy-loaded)
- `src/jarvis/speech/tts/`: Phase 4 local Piper speech output
- `src/jarvis/speech/wake.py`, `vad.py`, `audio_stream.py`: Phase 7 "Hey JARVIS" detection (weak matches are confirmed by Whisper; Whisper itself must never listen continuously), speech start/end, shared microphone stream
- `src/jarvis/runtime/`: hands-free `VoiceRuntime` (`manager.py`), states, session phrases, single instance and the start at sign-in (`lifecycle.py`: a Task Scheduler task of the owner's account with normal rights, or a Startup shortcut as fallback; tests must never touch the real Task Scheduler)
- `src/jarvis/interfaces/background.py`, `tray.py`, `control_window.py`: background mode; the window types into the same `/confirm <id>` gate
- `src/jarvis/memory/`: volatile session memory only (nothing persisted; conversations are never saved)
- `src/jarvis/automation/`: `AutomationController` (the only `/confirm <id>` gate), window/tab/audio adapters, `launcher.py`, `live_suite.py`
- `src/jarvis/automation/writer.py`: types the owner's words into named apps and plays Spotify songs. It must never save or type into any other app. Only `send_prompt` presses Enter in an AI prompt box, once, and only for the owner's own "send it" (owner decision 2026-12-29); never let the model or a retry trigger it
- Closing apps (`close_application`, owner request 2026-12-29) only sends the normal close request. Never end a process, never pick one of several windows, never close terminals, and never let the model suggest closing
- `src/jarvis/planning/spoken.py`, `everyday.py`: understand free wording; the model may only suggest the same fixed actions, checked by `check_guess`
- `src/jarvis/planning/`: `intents.py` (phrases), `planner.py`, `runner.py`, `workflow.py` (runs one approved step at a time)
- `src/jarvis/files/`, `browser/`, `skills/`, `routines/`: scoped files, approved sites and hidden page session, summaries, TOML routines
- `[ollama] auto_start` lets JARVIS start its own Ollama for an AI question; only entry points in `cli.py`/`background.py` pass a server manager, and only that copy may be closed. Tests must never start the real one (`tests/conftest.py`).
- Owner decision 2026-12-29: `[startup]` in `config/default.toml` starts the real app with "Hey JARVIS", spoken answers and control on, and lets `EVERYDAY_ACTIONS` (`automation/controller.py`) run without `/confirm`. File changes, workspaces and notes still need a typed `/confirm <id>`; speech can never confirm. Only `_run_repl` and `background.py` call `apply_startup()`: tests, diagnostics and `scripts/` must keep control off and must not call it. Do not add file changes to `EVERYDAY_ACTIONS` without the owner's word
- Owner request 2026-12-29 (`docs/future_tasks.md`): `src/jarvis/planning/requests.py` handles reminders, lists, facts, shortcuts, pages, tabs, media, screen, lookups, quiz, dictation and WhatsApp; `automation/desktop.py` and `automation/whatsapp.py` act; `personal/store.py` keeps only what the owner dictates, in `data/personal.json`; `online/fetch.py` is the only door to the internet (fixed hosts, HTTPS); `planning/hindi.py` maps Hindi phrases to English ones. `erase_personal` must stay out of `EVERYDAY_ACTIONS`. A WhatsApp message is sent only by the owner's separate "send it"
- Owner request 2026-12-29: `interfaces/screen.py` is JARVIS's own bar and big display (own thread, never takes focus, shows no spoken words, approves nothing). "Yourself" phrases are in `runtime/phrases.py`. Tests must not open the real window
- Owner request 2026-12-29: `data/profile.toml` holds the owner's private details (`personal/profile.py`). It is ignored by Git and must stay so. Never copy its content into code, tests, docs, commits, reports or logs; tests use the made-up `config/profile.example.toml`. Only `cli.main` loads it
- Owner request 2026-12-29: `open_file` opens any file, folder or drive by name without `/grant` (`files/finder.py` reads names only, `planning/open_files.py` asks when several fit). `launcher.open_file` must never start a program or script. Reading or changing files still needs `/grant`
- Owner request 2026-12-30: `planning/app_requests.py` (sentences), `automation/chrome_profiles.py` and `automation/app_remote.py` (Spotify and AI app buttons, pressed by exact name). "Antigravity" means the Antigravity IDE. Profile accounts and chat names stand only in `data/profile.toml`; never put them in code, tests, docs or commits. `open_chat` must never write; near names count only for opening, never for messages
- Owner request 2026-12-30: `automation/classroom.py` opens Classroom subjects and assignments and downloads their files, always in the profile named by `classroom_profile` in `data/profile.toml`. It may follow links and unfold entries only: never press "Turn in", "Mark as done", "Add or create" or comment, never open a downloaded file, never log names
- `[ollama] small_model` (`qwen3.5:2b-q4_K_M`, approved and measured 2026-12-29, `docs/memory_policy.md` section 6) answers only when the usual model does not fit. Keep its 3072 MiB limit unless it is measured again
- Any new action with side effects must go through `AutomationController.propose`/`propose_task`; never add a second approval path
- `scripts/`: `setup.ps1`, `doctor.py`, `check_ollama.py`, `benchmark.py`, `benchmark_memory_phase15.py`, `check_microphone.py`, `benchmark_speech.py`, `eval_voice_live.py`, `eval_conversation_live.py`, `verify_phase35.py`, `verify_phase4.py`, `verify_phase5.py`, `verify_phase6.py`, `verify_phase7.py` (with `phase7_guided.py`)
- `tests/`: offline pytest suite (mocked/local-only)
- `docs/`: architecture, installation, hardware, benchmarks, security, dependencies, troubleshooting, memory policy, speech recognition, wake word, background mode, phase 1-7 reports

## Commands
- Run CLI: `.\.venv\Scripts\python.exe main.py` or `.\run_jarvis.bat`
- Diagnostics: `.\.venv\Scripts\python.exe main.py --doctor` (add `--json` for structured output)
- Hands-free: `.\.venv\Scripts\python.exe main.py --wake` or `start_jarvis_background.bat`
- Phase 7 checks: `.\.venv\Scripts\python.exe scripts\verify_phase7.py` (offline by default)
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
- Preserve the original research (moved word for word from `README.md` to `docs/research.md` on 2026-12-30) and update documentation when behavior changes. Pictures in `docs/images/` show made-up values, never the owner's screen.
- Verify with pytest, ruff, and diagnostics before reporting completion.
