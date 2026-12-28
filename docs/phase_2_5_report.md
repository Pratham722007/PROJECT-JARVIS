# PROJECT JARVIS — Phase 2.5 Engineering Report

## 1. Verdict Summary
| Area | Verdict | Evidence |
| :--- | :--- | :--- |
| **Default microphone discovery** | **PASS** | Root cause proven (`_InputOutputPair` is not `list`/`tuple`), regression tests failed before fix & pass after, **3/3 fresh CLI launches** resolved `device = "default"` to `[1] Microphone Array (Intel® Smart ...)` (`MME`, `4 ch`, `16000 Hz` valid). |
| **Live capture & audio pipeline** | **PARTIAL** | Read-only format checks, anti-aliased resampling, DC/silence metrics, overflow handling, and cleanup verified offline & synthetically. Fresh user-initiated live mic recording is ready and pending user run. |
| **Speech accuracy (tab vs. step)** | **PARTIAL (live pending)** | Verified `whisper-cli.exe` (`b5907`) flags & profiles on synthetic SAPI WAVs (`-l en` is ~43% faster than `-l auto`, `250.7 MiB` peak RSS). Real-voice 12-phrase × 3-take evaluation (`scripts/eval_voice_live.py --live`) is ready for user participation. |
| **Routing safety** | **PASS** | `"Next browser tab"`, `"Open note pad"`, `"Do not switch tabs"` (CANCEL), `"Next step please"` (CLARIFICATION — never `next_tab`), `"next tap please"` (confirmation-only suggestion), and spoken admin blockers all pass with `0` LLM calls and `0` real actions. |
| **RAM policy verification** | **PASS** | `4.00 GiB` exact-byte cold-load guard independently audited, boundary-tested, and measured live (peak Qwen drop `2.99–3.27 GiB`, Whisper `250.7 MiB` peak RSS, `0` stale workers). Keeping `4.00 GiB` default is **justified**. |

No Phase 3 features, TTS, wake words, persistent memory, or real desktop automation were added. Cost remains **₹0**.

---

## 2. Track A — Confirmed Root Cause of `device = "default"` Failure
- **Observed live probe (`sounddevice 0.5.6`, PortAudio `V19.7.0`):**
  ```text
  pair type: _InputOutputPair repr: [1, 3] isinstance list/tuple: False
  [default input kind=input] {'name': 'Microphone Array (Intel® Smart ', 'index': 1, 'hostapi': 0, ...}
  ```
- **Why it broke:** `_default_query_devices()` in `src/jarvis/speech/microphone.py` checked `isinstance(default_pair, (list, tuple))`. Because `sounddevice.default.device` returns a `_InputOutputPair`, the check returned `False`, leaving `default_idx = None` and reporting `"No default Windows input device is configured."`
- **Fix implemented (`src/jarvis/speech/microphone.py`):**
  - Prefer public `sd.query_devices(kind="input")`.
  - Fallback via indexable `_extract_input_index(sd.default.device)` (accepts any indexable pair including `_InputOutputPair`, rejects booleans/negatives, never treats `0` as falsy).
  - Surface `host_api` name from `sd.query_hostapis()`.
  - Reject ambiguous substring name matches (never silently picks first device).
  - Added `check_capture_format()` using `sd.check_input_settings()` (`16000 Hz → default → 48000 → 44100`), separating device resolution from format validation.
  - Shared by `/mic`, `/mic-test`, `/listen`, `/speech-status`, and `scripts/eval_voice_live.py`.
- **Verification across 3 fresh processes:**
  - `run=1 dev=[1] Microphone Array (Intel® Smart  api=MME ch=4 fmt_rate=16000 valid=True`
  - `run=2 dev=[1] Microphone Array (Intel® Smart  api=MME ch=4 fmt_rate=16000 valid=True`
  - `run=3 dev=[1] Microphone Array (Intel® Smart  api=MME ch=4 fmt_rate=16000 valid=True`
- **Host APIs observed:** `MME` (default input `1`), `Windows DirectSound` (`4`), `Windows WASAPI` (`9`), `Windows WDM-KS` (`18`). No hardcoded device ID is needed (`config/default.toml` remains `device = "default"`).

---

## 3. Track B & C — Audio Metrics & Whisper Profile Comparison (Synthetic SAPI WAVs)
Measured via `scripts/benchmark_memory_phase25.py` (`benchmarks/phase25_ram_study_20261227T122808Z.json`) using `whisper-cli.exe` (`b5907`) and `ggml-base.bin` (multilingual Base, `141.10 MiB`, MIT) on **identical synthetic Windows SAPI WAVs** *(NOT real user voice accuracy!)*:

| Profile | Flags | `S01` (`Next tab please.`) | `S02` (`Next step please.`) | `S03` (`How do I switch tabs?`) | `S04` (`Open Chrome.`) | Silence (`1s` zeros) | Processing (s) | Peak Child RSS |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | ---: | ---: |
| **A (`auto`)** | `-l auto -mc 0 -bs 5 -bo 5` | `Next tab please.` | `Next step please.` | `How do I switch tabs?` | `Open Crow.` | `'you'` | `3.41–3.59 s` | `250.7 MiB` |
| **B (`en`)** | `-l en -mc 0 -bs 5 -bo 5` | `Next tab please.` | `Next step please.` | `How do I switch tabs?` | `Open Crow.` | `'you'` | **`1.96–2.10 s`** | *(missed short poll)* |
| **C (`en` + prompt)** | `-l en --prompt ...` | `Next tab please.` | `Next step please.` | `How do I switch tabs?` | `Open Crow.` | `'you'` | `2.04–2.32 s` | *(missed short poll)* |
| **D (`en` greedy)** | `-l en -bs 1 -bo 1` | `Next tab please.` | `Next step please.` | `How do I switch tabs?` | `Open Crow.` | `'you'` | `1.95–2.37 s` | **`244.8 MiB`** |

**Key findings:**
1. **`-l en` is ~1.5 s (~43%) faster than `-l auto`** on short commands (skips language detection). Keep `language = "auto"` as default for multilingual capability; recommend `/language en` for English sessions!
2. **Silence hallucination (`'you'`):** All 4 profiles hallucinated `'you'` on pure digital zeros when called directly — confirming why JARVIS's pre-STT silence gate (`assess_audio_quality()`) is mandatory.
3. **`-mc 0`** is now enabled by default so isolated commands never carry over prior utterance text.
4. **Audio processor enhancements:** `AudioQualityReport` now measures `dc_offset`, `leading_silence_ms`, and `trailing_silence_ms` without trimming short consonants or amplifying noise.
5. **Sampling honesty:** `psutil.process_iter` at `100 ms` intervals caught `250.7 MiB` (A) and `244.8 MiB` (D) but missed a few ~2 s subprocess runs (recorded `0.0 MiB` — not zero memory).

---

## 4. Track D — Safe Routing & Suggestion Layer
- Kept `raw_transcript`, `normalized_text`, and confirmation-only `suggestion` distinct on `VoiceRunResult`.
- Added negation guard (`"Do not switch tabs"` → `CANCEL`, `"Understood — no action simulated."`).
- Added `"next browser tab"` exact match → `NEXT_TAB` simulation (0 LLM calls).
- Preserved `"next step please"` → `CLARIFICATION` (NEVER converted to `next_tab`).
- Added `suggest_command_candidate()` (`difflib`, cutoff `0.84`) matching `"next tap please"` → confirmation-only suggestion `"next tab please"` (never auto-executes, strictly blocks any `"step"` → `"tab"` rewrite!).
- Confirmed `"Open note pad"` normalizes to `"notepad"`.

---

## 5. Track F — Independent RAM & Process Audit
- **Idle CLI Python RSS:** **`27.2 MiB`** (no preload, no audio imports).
- **Repeated `whisper-cli.exe` (3× `Next tab please.`):** `4.493 → 4.513 → 4.542 → 4.539 GiB` free, **`0` stale processes** after every exit (`whisper-cli.exe` exits per utterance — no redundant unload logic needed).
- **Sequential `whisper.cpp` → `qwen3.5:4b` (cold load, verified):**
  - Free RAM after Whisper exited: **`4.539 GiB`** (cleared `4.00 GiB` guard cleanly).
  - `qwen3.5:4b` cold load: **`8.491 s`**, wall: **`11.831 s`**, **`10.97 tok/s`**.
  - Free RAM after Qwen loaded: **`1.552 GiB`** (drop of **`2.987 GiB`**).
- **Decision:** **KEEP `4.00 GiB` (`4096 MiB` / `4.29 GB`) cold-load guard.** Lowering it to `2–3 GiB` for cold loads of `qwen3.5:4b` risks exhausting physical RAM on this laptop.

---

## 6. Automated Verification
- **Baseline:** `120 passed` (`pytest -q`).
- **Regression tests added (failed before fix):** `test_list_and_resolve_default_device_with_non_tuple_pair`, `test_default_input_at_index_zero_is_not_treated_as_falsy`, `test_ambiguous_device_name_rejected`, `test_output_only_explicit_index_rejected`, `test_portaudio_exception_handled`, `test_phase25_next_step_negation_browser_tab_and_suggestion`, `test_suggestion_never_auto_executes_and_preserves_raw_transcript`.
- **Final:** **`126 passed, 0 failed, 0 skipped`** (`PYTEST_EXIT=0`), **`ruff check`: All checks passed!**, **`pip check`: No broken requirements found.**
- **Offline scoring harness demo (`scripts/eval_voice_live.py --offline-demo`):** `12/12` exact match, `WER: 0.0`, `8/8` actionable, `8/8` held-out, `0/4` negative false simulations, `0.018 ms` median route time.

---

## 7. Reproduce & Run Guided Live Evaluation
```powershell
# 1. Verify default microphone (no recording)
.\.venv\Scripts\python.exe scripts\check_microphone.py

# 2. Short 3-phrase live sanity pass (no audio retained)
.\.venv\Scripts\python.exe scripts\eval_voice_live.py --live --sanity --language en

# 3. Full 12-phrase x 3-take + 4 negative controls evaluation (no audio retained)
.\.venv\Scripts\python.exe scripts\eval_voice_live.py --live --language en

# 4. Launch JARVIS with device = "default"
.\run_jarvis.bat
# Inside JARVIS: /voice -> /language en -> /listen ("Next tab please") -> /listen ("Next step please")
```
To revert any config change, restore `config/default.toml` (`device = "default"`, `language = "auto"`). No user settings were hardcoded or left modified.
