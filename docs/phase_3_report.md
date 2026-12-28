# PROJECT JARVIS — Phase 3 Report (with Phase 2.5 & RAM Status)

## 1. Status Summary
| Area | Status | Evidence |
| :--- | :--- | :--- |
| **Phase 2.5 — Default mic (`device = "default"`)** | **PASS** | 3/3 fresh launches resolved `[1] Microphone Array (Intel® Smart ...)` (`MME`, `4 ch`, `44100 Hz` native, `16000 Hz` valid). |
| **Phase 2.5 — Audio ready-cue timing** | **PASS (offline)** | `AudioRecorder` now fires `on_ready_cue()` **only after** the first valid captured audio frame arrives (monotonic timestamps instrumented; verified in `test_ready_cue_fires_only_after_first_captured_frame`). |
| **Phase 2.5 — Real speech accuracy & 36-take eval** | **PARTIAL (user live run pending)** | Previous user evals preserved separately (`voice_eval_aggregate_20261227T132337Z.json`: sanity `1/1`, `tab_as_tab=1`; `20261227T132756Z.json`: `11` valid trials, `7/11` exact, `WER=0.2778`, `5/8` actionable, `tab_as_tab=1/step_as_step=1`, `0` tab/step confusion, median STT `1.979 s`). Full 36-take + 6 negative-control set ready in `scripts/eval_voice_live.py --live`. |
| **Phase 3 — Volatile session memory & context budget** | **PASS (offline)** | Complete `(user, assistant)` pairs, generation fencing against late callbacks, secret-bearing input rejection, Unicode/Hindi-aware conservative token budgeting, `/history`, `/forget`, `/new`, `/context`, `/stop`, `/clear` distinction, `/voice`↔`/text` continuity (`tests/test_session_memory.py`, `tests/test_assistant_phase3.py`). |
| **Phase 3 — Zero-LLM local utilities (incl. `3.56 GiB` & offline)** | **PASS (offline + live low-RAM)** | Live verified at **`1.47 GiB` free RAM (CRITICAL)**: `What is 17 multiplied by 23?` → `391`, `Convert 5 km to metres` → `5,000 m`, `What time is it?` → local IST time, `How much RAM is available?` → `1.47 GiB (1.57 GB)`. Zero Ollama calls. |
| **Phase 3 — Live 10-case Qwen conversation eval** | **BLOCKED (RAM guard)** | At `1.49 GiB` free RAM (`CRITICAL`), `scripts/eval_conversation_live.py --live` cleanly obeyed the `4.00 GiB` cold-load guard (`[C01] BLOCKED (resource_guard)`). Retry once free RAM > `4.00 GiB`. |
| **Phase 3 — End-to-end voice + keyboard session** | **NOT TESTED (pending RAM + user mic session)** | Requires user approval for live recording + free RAM >= `4.00 GiB` for Qwen. |
| **RAM policy (`4.00 GiB` cold-load guard)** | **PASS — KEPT** | Guard unchanged (`4096 MiB` = `4,294,967,296` bytes = `4.00 GiB` / `4.29 GB`). Zero smaller LLMs downloaded. |

**Is Phase 4 (TTS) ready?** **Not yet** — complete the live 10-case Qwen conversation eval (`scripts/eval_conversation_live.py --live` when RAM > `4 GiB`) and remaining Phase 2.5 negative controls first. No Phase 4 work was started. Cost remains **₹0**.

---

## 2. What Changed in Phase 3
### New modules & scripts
- `src/jarvis/memory/session.py` — volatile `SessionMemory`, `UtilityState`, `Exchange`, generation/request fencing, conservative secret rejection (`sk-`, `ghp_`, `AIza`, `password=`, `api_key=`, private keys).
- `src/jarvis/memory/context.py` — `estimate_tokens()` (explicitly labeled **estimate**; higher weight for Devanagari/Unicode & digits/code), `pack_context_messages()` (complete pairs only, oldest dropped first, never drops system prompt/current question, never negative output budget).
- `src/jarvis/commands/utilities.py` — safe recursive-descent `Decimal` arithmetic (no `eval`/`exec`/`ast`), spoken numbers/operators, follow-up math (`Divide that by 17`), dimensional unit conversion (`length`/`mass`/`temperature` + follow-ups), local clock/date, live RAM query.
- `scripts/eval_conversation_live.py` — predefined 10-case Qwen conversation evaluation saving aggregate pass/fail only.
- `tests/test_session_memory.py`, `tests/test_utilities.py`, `tests/test_assistant_phase3.py`.

### Updated modules & docs
- `src/jarvis/core/assistant.py` — single coordinator: safety/router → zero-LLM utilities → context packing → RAM guard → generation-fenced streaming → explicit `done_reason == "length"` truncation handling (not committed to history).
- `src/jarvis/ai/prompts.py` — compact Phase 3 personality system prompt.
- `src/jarvis/core/types.py`, `src/jarvis/security/policy.py` — added `CommandIntent.UTILITY` (`READ_ONLY`).
- `src/jarvis/speech/recorder.py`, `src/jarvis/speech/pipeline.py` — monotonic timestamps + `on_ready_cue()` fired strictly after first valid captured frame.
- `src/jarvis/interfaces/cli.py` — added `/history`, `/forget`, `/new`, `/context`, `/stop`; clarified `/clear` is screen-only; preserved memory across `/voice` ↔ `/text`.
- `scripts/eval_voice_live.py` — uses `on_ready_cue` and expanded to 6 negative controls (`N01`–`N06`).
- `tests/test_cli.py` — updated reset test to use public `assistant.memory.commit_exchange(...)`.
- `README.md`, `ROADMAP.md`, `CHANGELOG.md`.

### Dependencies added
**None.** All Phase 3 features use Python 3.12 standard library only (`decimal`, `datetime`, `re`, `threading`, `math`).

---

## 3. Exact Verification Commands
```powershell
# Offline tests, lint & diagnostics
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check src tests scripts main.py
.\.venv\Scripts\python.exe main.py --doctor

# Zero-LLM utilities (work even offline or < 4.00 GiB free RAM!)
.\.venv\Scripts\python.exe main.py --ask "What is 17 multiplied by 23?"
.\.venv\Scripts\python.exe main.py --ask "Convert 5 km to metres"
.\.venv\Scripts\python.exe main.py --ask "What time is it?"
.\.venv\Scripts\python.exe main.py --ask "How much RAM is available?"

# Once free RAM > 4.00 GiB: real 10-case Qwen conversation evaluation
.\.venv\Scripts\python.exe scripts\eval_conversation_live.py --live

# Remaining user-initiated Phase 2.5 full 36-take + 6 negative controls
.\.venv\Scripts\python.exe scripts\eval_voice_live.py --live --language en
```

### Rollback
- All changes are uncommitted on `main`.
- Default cold-load guard remains unchanged at `memory_warning_mb = 4096` (`4.00 GiB`) in `config/default.toml`.
- Automation (`enabled = false`, `dry_run = true`, `allow_shell = false`) and TTS remain disabled.
