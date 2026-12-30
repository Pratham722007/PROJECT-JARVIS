# Changelog

All notable changes to PROJECT JARVIS will be documented in this file.

## [0.7.0-dev] - 2026-12-28 (Phase 7 "Hey JARVIS" & Background Mode)

### Changed by the owner on 2026-12-29
- JARVIS starts with "Hey JARVIS", spoken answers and desktop control on (`[startup]`). `main.py --text` starts with all of it off.
- Everyday actions (approved apps, tabs, volume, websites, folders) run without `/confirm`. File changes, workspaces and notes still need it.
- Tab commands use the browser window in front, or the only one open.
- Unlocking Windows restores control if it was on through the start-up settings.

### Added at the owner's request on 2026-12-29: everyday commands
- Every Start menu app can be opened, focused, minimized, maximized and restored by name (`automation/apps.py`).
- Search in Chrome, Edge, YouTube and Spotify; play, pause and resume songs in Spotify.
- Write dictated text in Notepad, Word, Chrome, Edge, YouTube and Spotify, and in the prompt boxes of ChatGPT, Claude, Antigravity and Gemini without sending it (`automation/writer.py`). The local AI can compose the text.
- "Send it" and "... and send it" press Enter once in the prompt box of ChatGPT, Claude, Antigravity or Gemini (`send_prompt`), added at the owner's request. Not yet tried in the real apps.
- Extra words and politeness are understood (`planning/spoken.py`). For unusual wording the local AI may suggest one of the same fixed actions, checked against the sentence (`planning/everyday.py`).
- The speech hint names common apps: 41 of 42 test sentences understood instead of 38, with synthetic voices.
- Bringing a window to the front is reliable: 30 of 30 in the final live test. Windows often refused it before.
- Guide: `docs/everyday_commands.md`.

### Added at the owner's request on 2026-12-29: closing apps
- "Close Spotify", "close this window" and "close all Chrome windows" work for every installed app, like the X button and never by force. Tested with stand-ins and two test windows, not yet in the owner's apps.
- `docs/future_tasks.md`: suggestions for what JARVIS should learn next.

### Added at the owner's request on 2026-12-29: the list in `docs/future_tasks.md`
- Reminders, alarms, a to-do list, facts, own shortcuts and `/saved` (`personal/`, `planning/requests.py`). Kept in `data/personal.json`.
- Scroll, back, forward, refresh, close, reopen and find tabs; YouTube videos; next and previous song; exact volume; brightness; side by side; screenshots; lock; save, copy, paste and undo (`automation/desktop.py`).
- Weather, news and a read-only calendar (`online/`), with `[online]` and `[calendar]` settings.
- "Summarize this page", quizzes, dictation, "repeat that" and "what can you do?".
- WhatsApp messages, sent only after a separate "send it" (`automation/whatsapp.py`).
- Common Hindi and mixed Hindi-English requests (`planning/hindi.py`), "Hindi mode" and "English mode".
- `[ollama] small_model`: `qwen3.5:2b-q4_K_M` answers when memory is too short for the usual model. Downloaded with the owner's approval and measured: it used 2220 MiB and needs 3 GiB free. The 4 GiB limit of the usual model is unchanged.
- Page, tab, YouTube and side-by-side control were tried in separate Chrome and Edge test browsers, weather and news on the real services, and the quiz with the local model. The rest was tested with stand-ins only.

### Added at the owner's request on 2026-12-29: opening files
- "Open my resume", "open the report from Downloads", "open the physics folder" and "open D drive" work for all local drives (`files/finder.py`, `planning/file_requests.py`, `planning/open_files.py`). Programs and scripts are never started this way.
- "Open DS in it", "there" or "here" looks in the folder that is open, and a plain "open DS" looks there first.
- "B drive" is a usual mishearing of "D drive" and opens D, which JARVIS says.
- Fixed: File Explorer windows were never recognized, so opening it waited 15 seconds and reported that it could not verify the window.

### Added at the owner's request on 2026-12-30: more control inside apps
- Chrome profiles by name, also for Classroom, Gmail, Drive and other Google sites (`automation/chrome_profiles.py`). The accounts stand only in the private `data/profile.toml`.
- Spotify: own playlists, liked songs, shuffle, repeat and "like this song". Next and previous use Spotify's own buttons and name the new song (`automation/app_remote.py`).
- "Open Ravi in WhatsApp" searches the name and opens the first chat.
- New chats in ChatGPT, Claude, Gemini and the Antigravity IDE; new projects in ChatGPT and Claude.
- "Antigravity" means the Antigravity IDE.
- Fixed: WhatsApp listed its search box 80 times, so JARVIS could not have used it for messages either.
- Fixed: starting JARVIS again after an update only showed the old version that was still running. The old one is now asked to exit, never forced, and the new one starts (`runtime/lifecycle.py`, `interfaces/tray.py`).
- Google Classroom always opens in one chosen profile (`classroom_profile` in `data/profile.toml`). Subjects, classwork, assignments and to-do lists open by name, and an assignment's files can be downloaded (`automation/classroom.py`).
- Fixed: WhatsApp chats did not open. After one search the search box has no name, the old results stay for a moment, and WhatsApp is slow just after it starts.
- Fixed: cancelling an AI answer halfway could end in an error (`ai/ollama_client.py`).
- Tried live: two WhatsApp chats (5 of 5), subjects and assignments in Classroom, one downloaded PDF, profile switching, Classroom in two profiles, playlist, shuffle, repeat, 8 of 8 song changes, a new chat in all four AI apps, one project each in ChatGPT and Claude.

### Documentation, 2026-12-30
- New `README.md` with architecture, tech stack, working flow, set-up, safety and limits. The original research and first README are kept word for word in `docs/research.md`.

### Changed at the owner's request on 2026-12-30: starting right after sign-in
- JARVIS starts through a sign-in task instead of the Startup folder, which Windows opened two to five minutes late (`runtime/lifecycle.py`). The old shortcut is removed, and used again only if Windows refuses the task.
- The tray icon waits until Windows is ready for lock notices, and the bar moves above the taskbar when it appears.

### Added at the owner's request on 2026-12-29: the JARVIS screen
- Background mode shows a small bar above the taskbar and, after "maximize yourself", a big round display (`interfaces/screen.py`, `screen_art.py`). "Close yourself" answers "Okay sir, closing", cancels everything in progress and hides both, the typed window and the tray icon at once; "Hey JARVIS" brings the bar back. No new packages.
- JARVIS starts with Windows on the owner's laptop, through the existing Startup shortcut.
- JARVIS reserves about 350 MiB less memory (`main.py` limits numpy to one thread for this program).

### Added at the owner's request on 2026-12-29: a private profile
- `data/profile.toml` (ignored by Git) tells JARVIS the owner's name, city and other details. It answers questions such as "where do I study?" without the AI and gives the local AI a short note (`personal/profile.py`). `config/profile.example.toml` is a made-up example.
- Speech recognition expects the names listed under `people`: 12 of 15 test sentences with one name were heard right, in three synthetic voices. Ordinary test commands were still all understood.

### Fixed after the owner's log of 2026-12-29 ("after some commands it stops working")
- JARVIS went back to waiting for "Hey JARVIS" after 20 quiet seconds without a word. It now listens for 60 seconds and says "Standing by, sir." The limits of 20 requests and 10 minutes are now 100 and 60 minutes.
- A video that keeps talking ends the conversation instead of repeating "That was too long for me".
- "Stop it" pauses Spotify; "open Gemini and search for ..." writes the question there; "open Amazon through Chrome" searches Google.
- Unknown apps get one short sentence instead of a 15-second one, during which JARVIS could not hear.
- A spoken "stop" now says that desktop control is off.

### Fixed after the owner's first real use (2026-12-29)
- "Hey JARVIS" was not heard: the wake model scored most of the owner's calls far below its limit. It now listens at three speaking speeds, and weak matches are confirmed by speech recognition before JARVIS reacts (`[wake_word] check_threshold`).
- Sound that arrives during that check is no longer lost, so "Hey JARVIS", a short pause and a request works.
- Quiet speech is raised by a bounded amount instead of being refused as too quiet.
- `/wake status` shows how loud the last 10 seconds were and the best match.
- The guided wake test judges a call the way the program does, and counts soft calls as attempts.

### Added
- Hands-free listening for "Hey JARVIS" (`speech/wake.py`, `vad.py`, `audio_stream.py`, `runtime/`) with a second check on the transcript, spoken "Yes, sir?", 20-second follow-ups and end phrases.
- Background mode with tray icon, typed confirmation window, Ctrl+Alt+J stop, lock and sleep handling, single copy, and an optional Start with Windows shortcut (off by default).
- `main.py --wake`, `--background`, `--muted`, `--wake-test`; `/wake`, `/listening`, `/session`, `/mic mute|unmute`, `/resources`, `/diagnostics`.
- `scripts/verify_phase7.py` with one guided live command; `start_jarvis_background.bat`; `config/hands_free.example.toml`.
- Docs: `phase_7_report.md`, `wake_word.md`, `background_mode.md`, `phase_7_testing.md`.

### Changed
- English speech now uses the Whisper Base English model, a shorter audio window and a command hint. `[speech] language` defaults to `en` instead of `auto`; use `/language auto` for Hindi.
- `[speech] wake_word_enabled` was removed; use `[wake_word] enabled`.
- The voice model is released when idle. Qwen is released after a spoken conversation if less than 2 GiB is free.
- "Hey JARVIS" at the start of a typed or `/listen` request is now ignored, so time, sums and similar requests no longer go to the AI by mistake. "Hey JARVIS" alone gets a reply without the AI (found by the owner on 2026-12-29).
- JARVIS starts the local Ollama server when an AI question needs it (`[ollama] auto_start`, on by the owner's choice) and closes only the copy it started, also after a crash. It is not started when memory is too low for the model, nor by diagnostics or tests.
- The message shown when Ollama cannot be started says how to start it.
- The 12-phrase voice benchmark no longer gives Whisper any hint.

### Not verified yet
- Everything that needs the owner's voice, microphone or speakers, and the browser tab checks `B03`–`B10`.

## [0.6.0-dev] - 2026-12-28 (Phase 6 Browser, Scoped Files, Multi-Step Plans & Routines)

### Added
- **Phase 6.1A (`src/jarvis/automation/browser.py`, `live_suite.py`):** Marker classification (`A`/`B`/`C`/`OTHER`/`UNREADABLE`) at any tab count, `extra_positions`, `raw_tab_items`/`eligible_tab_items` deduplication, and enhanced B02 diagnosis output.
- **Phase 6.1B (`src/jarvis/browser/`, `scripts/fixtures/pages/`):** Strict HTTPS destination registry (`youtube`, `google`, `wikipedia`, `github`, `ollama_docs`), encoded search URL builders, offline HTML fixture page backend (zero network, hostile-page inertness), and optional lazy `PlaywrightPageBackend`.
- **Phase 6.2 (`src/jarvis/files/`):** Deny-by-default `ScopedFileSandbox` (default empty, Windows canonicalization, ADS/UNC/drive-relative/reserved-name/reparse-point rejection) and `ScopedFileService` (bounded metadata search, no-clobber create/note/rename/move, dry-run organize, session `OperationJournal` undo).
- **Phase 6.3 (`src/jarvis/skills/`):** Capability registry (`explorer`, `chrome_edge_tabs`, `controlled_page`, `notepad_note`, `pdf_text`, `editor_workspace`, `media_playback` honestly unavailable) and bounded local document summarizer (tool dispatch disabled; honest excerpt fallback; optional `pypdf`).
- **Phase 6.4 (`src/jarvis/planning/`):** Immutable `ExecutionPlan` (`max 5` steps), quoted literal safety, whole-plan rejection on prohibited steps, single-lock `MultiStepRunner`, and in-process monotonic `FocusTimer`.
- **Phase 6.5 (`src/jarvis/routines/`, `config/routines.example.toml`):** Strict declarative TOML routines (`study`, `coding`, `entertainment`), recursion/shell/env rejection, missing-alias prompts, and SHA-256 hash invalidation.
- **Phase 6.6 (`src/jarvis/interfaces/cli.py`):** Lazy CLI commands `/permissions`, `/grant`, `/revoke`, `/files`, `/plan`, `/routines`, `/routine`, `/timer`, `/skills`; cleared on `/forget`, `/new`, `/reset`, `/stop`, and `/exit`.
- Evaluation runner `scripts/verify_phase6.py` (`offline`, `preflight`, `simulate`, `live-suite`, `browser`, `files`, `apps`, `workflows`, `routines`, `permissions`) and offline suite `tests/test_phase6.py`.
- Report: `docs/phase_6_report.md`.

### Completed after the first Phase 6 draft
- Plans, routines and file changes now really run, one step at a time, through the existing `/confirm <id>` gate (`planning/workflow.py`, `planning/intents.py`, `automation/launcher.py`). Previously they could only be previewed.
- `/files` can create, note, rename, move, organize, open and undo; `/page` controls a hidden temporary browser on approved sites; `/plan run`, `/routine run`, natural-language timers, file search and summaries added.
- Local summaries use Qwen when memory allows and otherwise show a labelled excerpt with the reason.
- `scripts/verify_phase6.py`: working `live-suite` (`L01–L11`, `--only`), `voice-loop` and `page-check`. `scripts/verify_phase5.py --mode open-test-browser` opens a throwaway window with tabs A, B, C.

### Fixed
- Spoken or typed "stop", "cancel" and "do not ..." now clear the waiting action and plan; `/stop` also withdraws folders, the timer and the page session.
- Plan numbers (`P3`) can no longer be confused with `/confirm` numbers.
- Sensitive or hidden folders are blocked anywhere in a path, and an approved folder itself cannot be renamed or moved.
- `/grant` keeps quotes and double spaces in paths.
- Long spoken replies no longer lose their first sentences.
- Pressing Enter to stop `/listen` can no longer swallow the next typed line; Esc cancels. The console F8 key was advertised but never connected, so it is no longer mentioned.
- Verification scripts return a non-zero code when checks were blocked, skipped, cancelled or unverified; the last B02 reading is kept when setup is ended early; tab checks fail if the fixture tabs changed.
- Found by the owner's live run:
  - "in that order" was refused as a purchase, so the model never saw the sentence. This caused the long-standing C04 conversation failure, which earlier reports blamed on the model. The evaluation now reports a setup sentence that never reaches the model.
  - Windows volume and mute failed with the installed pycaw version.
  - Pages opened in Chrome or Edge could never be verified, because the address bar was looked up the wrong way.
  - Timers accept seconds ("start a 10s timer"), and "search for YouTube for ..." and more battery phrases are understood.
  - `/grant` says when a folder does not exist instead of calling it a link.
  - Quiet speech with pauses around it was rejected as silence. Loudness is now taken from the loudest 160 ms, and the message shows the Windows microphone level.
  - Windows refused to bring the browser forward from a terminal, so tab actions stopped. The focus request now joins the front window's input queue for one call, and a refusal is explained. Not yet confirmed live (`B03–B10`).
  - Tab setup can select tab A for you after a typed `/confirm`, rejects unknown answers, and reuses a test window that is already open.
  - The tab checks mark the test window, `--open-test-browser` opens it, and the voice check explains failures and retries.
- "Open Chrome, please", "Could you ...", "I want to ...", battery, RAM and "12% of 450" are answered without the language model.

## [0.5.1-dev] - 2026-12-28 (Phase 5.1 Automated Supervised Live Evaluation)

### Added
- `src/jarvis/automation/live_suite.py`: automated supervised evaluation runner implementing all **45 test cases** — live apps (`A01–A12`), disposable browser tab fixtures (`B01–B10`), read-only/zero-LLM utilities (`C01–C08`), and isolated offline safety tests (`D01–D15`) — with continuous RAM/CPU sampling, duplicate-worker detection, strict timing separation (human confirmation wait excluded), safety stops, automatic disarm on exit/abort, and timestamped privacy-safe `benchmarks/phase5_live_suite_YYYYMMDD_HHMMSS.{json,md}` reports.
- `scripts/verify_phase5.py --mode live-suite` (optional `--report-dir`), preserving all 7 existing modes.
- Additive helpers: `AutomationController.pin_browser_window()`, `AutomationController.pinned_browser`, and `inspect_browser_tab_state()` in `browser.py` (integer counts/indices only; no private titles or URLs).
- Regression tests in `tests/test_live_suite.py` (`5` comprehensive tests; `201` total pytest tests).

## [0.5.0-dev] - 2026-12-28 (Phase 5 Supervised Windows Automation)

### Added
- Narrow policy-controlled `src/jarvis/automation/` subsystem (`results.py`, `catalog.py`, `targets.py`, `windows.py`, `browser.py`, `audio.py`, `controller.py`) with cold-start simulation default (`armed = False`), single-use `/confirm <id>` (`15 s` expiry, `_exec_lock`, zero blind retries), and HWND/PID/create-time/endpoint-ID revalidation.
- Expanded allowlist to `notepad`, `calculator`, `chrome`, `edge`, and `spotify` (read-only discovery, no private paths or window titles persisted).
- Phase 5 `CommandIntent` members, `SecurityPolicy` rules, and `CommandRouter` patterns for window state (`minimize`/`maximize`/`restore`), `show_desktop` (honestly gated `UNSUPPORTED`), browser tabs (`next`/`previous`/`select`/`new_tab`, `reopen_closed_tab` gated `UNSUPPORTED`), bounded Windows Core Audio (`±5%`, clamped `0–100`, `mute`/`unmute`), read-only battery status, and refusal guards for closing apps/tabs, credentials, chained commands, and spoken `"confirm <digits>"`.
- CLI commands: `/control status|on|off|apps|target <chrome|edge|clear>`, `/simulate <cmd>`, `/confirm <id>`; `/cancel`, `/stop`, `/forget`, `/new`, `/reset`, and `/exit` invalidate pending actions.
- Disposable offline tab fixtures (`scripts/fixtures/tabs/{a,b,c}.html`), consolidated runner (`scripts/verify_phase5.py`), and offline regression suite (`tests/test_automation.py`, `195` total pytest tests).
- Installed in `.venv/`: `pywinauto==0.6.9`, `pycaw==20260927`, `comtypes==1.5.1`, `pywin32==312`, `six==1.17.0`.
- Report: `docs/phase_5_report.md`.

### Fixed
- `src/jarvis/speech/tts/piper.py`: `is_piper_installed()` now uses `importlib.util.find_spec` instead of `import piper`, keeping startup lazy and eliminating the deprecation warning.
- `src/jarvis/automation/controller.py`: refresh live `WindowIdentity` metadata before `set_window_state` so `ALREADY_SATISFIED` states are detected accurately; record prior foreground approved window as `_previous_app` instead of overwriting with the newly focused app.

## [0.4.0-dev] - 2026-12-28 (Phase 4 Local Piper TTS Foundation)

### Added
- Modular lazy-loaded `src/jarvis/speech/tts/` subsystem (`base.py`, `segmenter.py`, `piper.py`, `windows.py`, `player.py`, `controller.py`) targeting pinned `vishalrao8/piper-jarvis-high` (`1a5b9a7f2608f68d54599df24a89307d44f42145`, SHA-256 verified before load, separate GPL-3.0-or-later runtime note).
- `[tts]` configuration block in `config/default.toml`, `TTSConfig` validation in `config.py`, independent `can_run_tts()` (`384 MiB`) in `resources.py`, and `--doctor` TTS status check.
- CLI controls: `/tts on`, `/tts off`, `/tts status`, `/tts voices`, `/tts voice <id>`, `/tts test`, `/tts volume <0-100>`, `/tts speed <0.5-2.0>`, `/tts stop`, with strict mic/speaker mutual exclusion and streamed-phrase playback.
- Phase 3.5 evaluation updates: `skipped_ids` & per-control `control_outcomes` in `eval_voice_live.py`; strict C04 + reversed (`C04b`) & alternate-pair (`C04c`) checks in `eval_conversation_live.py`.
- Consolidated runner `scripts/verify_phase4.py` and offline tests (`tests/test_tts_segmenter.py`, `tests/test_tts_piper_and_controller.py`).
- Report: `docs/phase_4_report.md`.

### Pending Approval
- Installing `piper-tts==1.9.2` (`33.19 MiB`, GPL-3.0-or-later) + `onnxruntime`/`pathvalidate` in `.venv/` and downloading `en_GB-jarvis-high.onnx` (`60.57 MiB`) & `.onnx.json` (`4.86 kB`) to `models/piper/jarvis_gb_high/`.

## [0.3.5-dev] - 2026-12-28 (Phase 3.5 Reliability & Scoring Integrity)

### Fixed
- Bare missing-left-operand follow-up math (`"divided by 17"` in `utilities.py`): computes from valid recent numeric result (`391 -> 23`) and returns a friendly missing-number prompt after `/forget`/`/new` instead of `"Unexpected token '/'"`.
- Bare politeness fragments (`"Please."` in `router.py`): now return `CLARIFICATION` instead of calling the LLM.
- Quoted/meta phrases (`"Say the words next tab"` in `router.py`): now stay `QUESTION` and never simulate a command.

### Added
- `v2.0` eval scoring schemas (`eval_conversation_live.py`: `scheduled`/`attempted`/`blocked`/`unattempted`/`answered`/`evaluated`/`accuracy: null ("N/A")`; `eval_voice_live.py`: `blank_count`/`invalid_stimuli`/`total_edits`/`total_ref_words` + `--controls-only`).
- Consolidated runner `scripts/verify_phase35.py` (default `offline`).
- Regression tests in `tests/test_phase35_regressions.py` (`146` total passing).
- Report: `docs/phase_3_5_report.md`.

## [0.3.0-dev] - 2026-12-28 (Phase 3 Session Memory, Utilities & Cue Fix)

### Added
- Volatile per-session memory (`src/jarvis/memory/session.py`) shared across typed and approved voice turns, with generation/request fencing so late callbacks cannot recreate forgotten history, secret-bearing input exclusion, and bounded turn/char limits.
- Conservative Unicode/Hindi-aware context budgeting (`src/jarvis/memory/context.py`) packing newest complete `(user, assistant)` pairs first, never dropping system prompt/current question, never returning negative output budgets, and comparing estimates against Ollama `prompt_eval_count`.
- Safe zero-LLM local utilities (`src/jarvis/commands/utilities.py`): bounded `Decimal` recursive-descent arithmetic (no `eval`/`exec`/`ast`), spoken numbers/operators, follow-ups (`Divide that by 17`), dimensional unit conversion (`length`, `mass`, `temperature` + follow-ups), local clock/date, and live RAM query — all working offline and below the `4.00 GiB` cold-load guard.
- CLI session commands: `/history`, `/forget`, `/new`, `/context`, `/stop`; `/clear` clarified as screen-only; `/voice` ↔ `/text` preserves conversation memory.
- Compact Phase 3 personality system prompt (`src/jarvis/ai/prompts.py`) and explicit truncation handling (`done_reason == "length"` not committed to history).
- Phase 2.5 cue timing fix: `AudioRecorder` records monotonic timestamps and fires `on_ready_cue()` **only after** the first valid captured audio frame arrives (shared by CLI and `scripts/eval_voice_live.py`).
- Guided 10-case local Qwen conversation evaluation harness (`scripts/eval_conversation_live.py`) and expanded Phase 2.5 negative controls (`6` controls).
- New offline tests: `tests/test_session_memory.py`, `tests/test_utilities.py`, `tests/test_assistant_phase3.py`.
- Report: `docs/phase_3_report.md`.

## [0.2.5-dev] - 2026-12-27 (Phase 2.5 Mic Fix, Safety & RAM Audit)

### Fixed
- Fixed `device = "default"` failing on Windows when `sounddevice.default.device` returns `_InputOutputPair` (not `list`/`tuple`). Resolver now prefers `sd.query_devices(kind="input")`, supports index `0`, surfaces host API names, rejects ambiguous substring matches, and validates capture format via `sd.check_input_settings()`.

### Added
- `AudioQualityReport` diagnostics: `dc_offset`, `leading_silence_ms`, `trailing_silence_ms`.
- Validated `[speech]` Whisper options (`initial_prompt`, `beam_size`, `best_of`, `max_context = 0`, `threads`, `temperature`).
- Router negation guard (`"Do not switch tabs"` → `CANCEL`), `"next browser tab"` support, explicit `"next step please"` clarification guard, and confirmation-only `suggest_command_candidate()` (never rewrites `"step"` to `"tab"`).
- Guided local live evaluation harness (`scripts/eval_voice_live.py`) and independent RAM/process benchmark (`scripts/benchmark_memory_phase25.py`).
- 6 new regression tests (126 total offline tests passing).
- Phase 2.5 report (`docs/phase_2_5_report.md`).

## [0.2.0-dev] - 2026-12-27 (Phase 1.5 + Phase 2 Offline Foundation)

### Added
- **Phase 1.5 separated memory policy** (`jarvis.diagnostics.resources`): exact-byte comparisons (`GiB`/`GB`/`MiB`), independent `can_run_lightweight()`, `can_capture_audio()` (`256 MiB`), `can_load_speech_engine()` (`768 MiB`), warm context-compatibility checks via `/api/ps` `context_length`, warm headroom reserve (`512 MiB`), fail-closed `UNKNOWN` memory handling, and stale-snapshot re-reads.
- **Duplicate CLI warning fix** in `JarvisAssistant._ask_ai()`.
- **Phase 2 modular speech subsystem** (`src/jarvis/speech/`): lazy-loaded `microphone.py`, `audio_processor.py` (anti-aliased 16 kHz resampling, quality checks, private temp WAV cleanup), `recorder.py`, `transcriber.py`, `whisper_engine.py` (`shell=False`), `push_to_talk.py`, and `pipeline.py` (explicit state machine + untrusted-transcript security gate).
- **CLI voice controls** (`/voice`, `/text`, `/listen`, `/mic`, `/mic-test`, `/language`, `/speech-status`, `/speech-benchmark`, `/cancel`) with text mode preserved as default.
- **Helper scripts**: `scripts/check_microphone.py`, `scripts/benchmark_speech.py`, `scripts/benchmark_memory_phase15.py`.
- **Optional voice dependencies**: `sounddevice 0.5.6`, `numpy 2.5.5` (with `cffi`, `pycparser`).
- **Docs**: `docs/memory_policy.md`, `docs/speech_recognition.md`, `docs/phase_2_report.md`.
- **Ignore rule**: `tools/whisper/` added to `.gitignore`.

### Pending Approval
- Downloading `whisper.cpp` (`b5907`, `whisper-bin-x64.zip`, `8.74 MiB`) and `ggml-base.bin` (`141.10 MiB`).
- User-initiated live microphone capture and 20-trial voice accuracy test.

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
