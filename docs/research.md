> This is the project's first README, kept word for word on 2026-12-30: the original research, the Phase 1 notes and the test runner commands. Only the links were adapted to this folder. The current overview is the [README](../README.md).

# Project JARVIS: free local voice assistant research

Status (2026-12-28): a working local assistant with typed, push-to-talk and hands-free "Hey JARVIS" use, implemented through Phase 7. Checks with the owner's own voice and some browser tab checks are still open; see [docs/phase_7_report.md](phase_7_report.md). The research below predates the implementation and is kept for reference. It collects free-to-read references and a practical path for a Windows voice assistant that answers questions, switches apps or tabs, and carries out bounded tasks in applications.

## Goal and constraints

The first version should listen on push-to-talk, transcribe speech, answer with a local language model, speak the answer, and run a small set of explicit desktop or browser actions. A movie-level JARVIS is a long-term goal, not a realistic first milestone. No paid API or subscription is required by the proposed local path.

Local operation still needs a microphone, speakers, Windows, storage, RAM and compute. Models and voices must be downloaded once; web tasks need network access. Latency and accuracy depend on hardware, model size, language, noise and task. Check each model and voice license separately. (This paragraph describes the original research; installed components are listed in [docs/dependencies.md](dependencies.md).)

## Proposed architecture

Microphone and push-to-talk -> voice activity detection -> local speech-to-text -> local LLM -> either a spoken answer or a structured tool request -> policy and approval gate -> desktop or browser adapter -> result -> spoken response. Keep transcription, reasoning, execution and speech output as replaceable modules.

## Core free components

Speech-to-text: whisper.cpp is an MIT-licensed local Whisper port. Start with a small model, then measure on the user's accent and languages: https://github.com/ggml-org/whisper.cpp. Voice activity detection: Silero VAD detects speech boundaries, not a wake word: https://github.com/snakers4/silero-vad.

Local language model: Ollama runs models locally on Windows and exposes a local API; tool calling lets a model propose structured calls, which the application must validate and execute. Choose a small model that fits available RAM or VRAM, supports tools well enough, and has suitable license terms. Local inference need not use a paid cloud API. Windows requirements and model support vary: https://docs.ollama.com/windows and https://docs.ollama.com/capabilities/tool-calling.

Speech output: Piper is a local neural text-to-speech engine. The current project is GPL-3.0, and individual voice assets can have their own terms. Test intelligibility and latency before choosing a voice: https://github.com/OHF-Voice/piper1-gpl.

Windows actions: pywinauto supports Win32 and Microsoft UI Automation (UIA). Prefer stable accessible controls to coordinates; not all apps expose them. A focused app's shortcut may suffice for tab switching. Sources: https://pywinauto.readthedocs.io/en/latest/getting_started.html and https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32.

Browser actions: Playwright drives pages using locators. Prefer role or label locators; it does not automatically control every existing browser session. See https://playwright.dev/python/docs/intro and https://playwright.dev/python/docs/locators.

Optional wake word: start with push-to-talk to limit accidental activation. openWakeWord is an option later; its code is Apache-2.0, but included pretrained models are CC BY-NC-SA 4.0. Check model terms and false activations: https://github.com/dscripka/openWakeWord.

## Similar projects to study

https://github.com/Badal2706/voice-ai-assistant is a small MIT example combining Faster Whisper, Ollama and pyttsx3 for voice-to-voice interaction. It is illustrative, not vetted here as an app-control solution.

https://github.com/openinterpreter/openinterpreter is an Apache-2.0 coding-agent reference, not a complete voice JARVIS. It can use open models, but some provider options cost money; study local configuration and review its execution risks rather than assuming every setup is free.

## Suggested build roadmap

First, inventory Windows version, RAM/VRAM, disk space, microphone and speaker; select compatible local models and voices. Download only from official sources after checking their requirements and licenses. Build push-to-talk transcription with a visible transcript and cancel control; test quiet speech, accents and background noise.

Next, connect the transcript to the local LLM and Piper for a spoken answer. Show text as well as audio, support interruption, and measure time to transcript, first answer and speech on this PC. Keep the local runtime separate from any optional online search.

Then add a small allowlist of structured actions, such as focus a named app and switch to the next tab. Validate arguments, resolve the intended window, check focus before and after the action, and report failure instead of guessing. Add browser actions separately and test them in a disposable page.

Finally, test misheard commands, wrong focus, unavailable apps, interrupted speech and model errors. Measure transcription accuracy, task success and end-to-end latency on representative requests. Ask for clarification on ambiguity and approval before sending, deleting, purchasing or changing settings; never give the model unrestricted shell access. Treat webpage content as untrusted data, minimize retained audio and logs, and provide an obvious stop control.

---

## Phase 1 implementation (v0.1.0)

Status: **Phase 1 development foundation implemented** inside this existing `PROJECT-JARVIS` repository. Budget remains **₹0** (100% free, local-first, no paid APIs or cloud fallbacks).

### What works now (Phase 1)
- Isolated Python **3.12.10** virtual environment at `.venv/` with minimal dependencies (`psutil` runtime; `pytest`, `ruff`, `setuptools` dev).
- Centralized, validated TOML configuration (`config/default.toml`, optional gitignored `config/local.toml`, `JARVIS_*` env vars, CLI precedence).
- Rotating privacy-safe logging (`logs/jarvis.log`, conversation content excluded by default).
- Hardware, RAM, disk, Python, and Ollama diagnostics (`--doctor`, `--doctor --json`, `/doctor`, `scripts/doctor.py`).
- Conservative RAM policy and single-request concurrency guard (`InferenceGuard`) preventing heavy paging on low available memory.
- Local-only Ollama HTTP client (`127.0.0.1:11434`, no auto-downloads, streaming + cancellation + explicit unload).
- Deterministic command router (`CommandRouter`) with **simulation-only** output, independent payload validator (`CommandValidator`), and fail-closed security policy (`SecurityPolicy`).
- Lightweight terminal CLI (`main.py`, `run_jarvis.bat`, `python -m jarvis`) with slash commands (`/help`, `/status`, `/doctor`, `/models`, `/memory`, `/config`, `/clear`, `/reset`, `/unload`, `/benchmark`, `/version`, `/exit`).
- Repeatable benchmarking script (`scripts/benchmark.py`) and **87 offline automated unit tests** (`pytest`).

### Intentionally excluded in Phase 1
Microphone capture, push-to-talk audio, Whisper/Piper installation, spoken output, wake words, real desktop/browser automation, shell execution, persistent memory, GUI, and cloud inference.

### Quick start

1. **Setup (already completed in this workspace):**
   ```powershell
   .\scripts\setup.ps1
   ```
2. **Launch JARVIS CLI:**
   ```powershell
   .\run_jarvis.bat
   ```
   (or `.\.venv\Scripts\python.exe main.py`)
3. **Common CLI commands:**
   ```powershell
   .\.venv\Scripts\python.exe main.py --doctor
   .\.venv\Scripts\python.exe main.py --doctor --json
   .\.venv\Scripts\python.exe main.py --simulate "Switch to Chrome"
   .\.venv\Scripts\python.exe main.py --ask "What is artificial intelligence?"
   .\.venv\Scripts\python.exe main.py --benchmark
   .\.venv\Scripts\python.exe main.py --version
   ```
4. **Diagnostics, tests, and benchmarks:**
   ```powershell
   .\.venv\Scripts\python.exe scripts\check_ollama.py
   .\.venv\Scripts\python.exe -m pytest -v
   .\.venv\Scripts\python.exe scripts\benchmark.py
   .\.venv\Scripts\python.exe scripts\benchmark.py --live
   ```

### Documentation index
- [AGENTS.md](../AGENTS.md) — context and rules for future AI coding assistants
- [ROADMAP.md](../ROADMAP.md) — phased plan from Phase 0 to Phase 9
- [CHANGELOG.md](../CHANGELOG.md) — version history starting at `0.1.0`
- [docs/architecture.md](architecture.md) — modules, request flow, and future extension points
- [docs/installation.md](installation.md) — setup and launch instructions
- [docs/hardware.md](hardware.md) — verified laptop specifications and runtime inventory
- [docs/benchmark_results.md](benchmark_results.md) — historical vs. new Phase 1 measurements
- [docs/security.md](security.md) — trust boundaries, simulation mode, and privacy guarantees
- [docs/dependencies.md](dependencies.md) — installed packages, purposes, and licenses
- [docs/troubleshooting.md](troubleshooting.md) — common errors and fixes
- [docs/phase_1_report.md](phase_1_report.md) — full Phase 1 completion report
- [docs/memory_policy.md](memory_policy.md) — Phase 1.5 separated memory policy and safe live measurements
- [docs/speech_recognition.md](speech_recognition.md) — Phase 2 `whisper.cpp` setup, verification, and voice test script
- [docs/phase_2_report.md](phase_2_report.md) — Phase 1.5 + Phase 2 status, evidence matrix, and verified downloads
- [docs/phase_2_5_report.md](phase_2_5_report.md) — Phase 2.5 default-mic fix, Whisper profile benchmarks, routing safety & RAM audit
- [docs/phase_3_report.md](phase_3_report.md) — Phase 3 volatile session memory, token budgeting, zero-LLM utilities, cue timing & eval status
- [docs/phase_3_5_report.md](phase_3_5_report.md) — Phase 3.5 scoring integrity (`v2.0`), routing/utility fixes, RAM & readiness verdicts
- [docs/phase_4_report.md](phase_4_report.md) — Phase 4 local Piper British English TTS architecture, verification matrix & approval request
- [docs/phase_5_report.md](phase_5_report.md) — Phase 5 controlled Windows desktop automation, approval flow, support matrix & live test guide (updated for Phase 5.1 `--mode live-suite`)
- [docs/phase_6_report.md](phase_6_report.md) — Phase 6 browser registry, scoped file skills, app capabilities, multi-step plans, routines & support matrix
- [docs/phase_7_report.md](phase_7_report.md) — Phase 7 status, measurements, limits and open checks
- [docs/wake_word.md](wake_word.md) — using "Hey JARVIS", how it decides, settings and model licence
- [docs/background_mode.md](background_mode.md) — tray icon, typed confirmation window, locking, Start with Windows
- [docs/phase_7_testing.md](phase_7_testing.md) — the guided test and every test mode
- [docs/everyday_commands.md](everyday_commands.md) — everything you can say, with examples
- [docs/future_tasks.md](future_tasks.md) — suggestions for what JARVIS should learn next
- [docs/chatgpt_handoff.md](chatgpt_handoff.md) — everything JARVIS can do, what is proven and what is open; made to give to ChatGPT

### Hands-free "Hey JARVIS" (Phase 7)
Double-click `start_jarvis_background.bat` for the small bar, the big display ("maximize yourself") and no terminal. Or use the terminal:
```powershell
.\run_jarvis.bat
```
It starts listening, speaking and with desktop control on. Everyday actions run at once; file changes ask for `/confirm`. Add `--text` for typing only.
Say "Hey JARVIS", wait for "Yes, sir?", then ask. [What you can say](everyday_commands.md): open or close any installed app, open your files and folders, search, play a song, write text, set reminders, control the open page, ask for the weather. Test it with your own voice:
```powershell
.\.venv\Scripts\python.exe scripts\verify_phase7.py --mode live-suite
```

### Phase 6 verification runner
```powershell
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode offline
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode preflight
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode simulate
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode live-suite --dry-run
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode voice-loop
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode page-check
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode live-suite --confirm-timeout 30
.\.venv\Scripts\python.exe scripts\verify_phase6.py --mode live-suite --only L04,L05 --confirm-timeout 30
```
`voice-loop` feeds JARVIS's own voice to its speech recognition (no microphone). `page-check` visits Wikipedia in a hidden temporary browser. `live-suite` acts on the desktop and asks for `START` and a typed `/confirm <id>` for every step. Exit codes: `0` all passed, `1` something failed, `2` wrong options, `3` incomplete (skipped, blocked, cancelled or unverified).

### Phase 5.1 automated supervised live evaluation & targeted retry
Run preflight, targeted subsets, or retry only unresolved IDs from a historical report without repeating passed checks (never auto-confirms; asks for `START` and typed `/confirm <id>` per mutating action; writes timestamped JSON + Markdown reports under `benchmarks/`):
```powershell
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode preflight
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode apps-only
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode tabs-only
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode retry-blocked --report .\benchmarks\phase5_live_suite_20261228_075004.json --dry-run
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode retry-blocked --report .\benchmarks\phase5_live_suite_20261228_075004.json --confirm-timeout 30
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode live-suite
```
