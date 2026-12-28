# PROJECT JARVIS — Phase 3.5 Report (Intelligence Reliability & Resource Optimization)

## 1. Independent Verdicts
| Area | Verdict | Evidence |
| :--- | :--- | :--- |
| **Offline tests & code quality** | **PASS** | `146 passed, 0 failed, 0 skipped` (`pytest -q`, up from `141`), `ruff check` clean, `pip check` clean, `git diff --check` clean. |
| **Device selection, timing & audio integrity** | **PASS (offline + default mic verified)** | `device = "default"` resolves `[1] Microphone Array (Intel® Smart ...)` (`MME`, `4 ch`, `16000 Hz` valid). `on_ready_cue()` fires strictly after the first valid captured frame. |
| **Raw recognition, actionable routing & held-out accuracy** | **PARTIAL (below target on Base)** | Preserved live run (`benchmarks/voice_eval_aggregate_20261228T052717Z.json`): `23/36` exact (`63.89%`), `WER=0.1982`, actionable **`14/24` (`58.33%`)**, held-out **`3/8` (`37.5%`)**, `tab_as_tab=1 / tab_as_step=2`, `step_as_step=3 / step_as_tab=0`, median STT `2.59 s`, worst `4.336 s`. Below `22/24` target; optional `ggml-base.en.bin` candidate recommended for separate approval. |
| **Negative-control validity & quotation handling** | **PARTIAL** | Raw `0/6` preserved from `20261228T052717Z.json` with original silence/noise flagged **invalid** (speech present). Code now handles `"Say the words next tab"` → `QUESTION`, `"See the words next time"` → `QUESTION`, `"How do I switch Dev?"` → `QUESTION`, `"Please."` → `CLARIFICATION`, and adds `--controls-only` with explicit `"DO NOT SPEAK"` cues. Fresh retest pending user run. |
| **Mixed-input arithmetic & incomplete follow-up recovery** | **PASS** | Fixed bare missing-left-operand `"divided by 17"`: computes `23` when `391` is active; returns friendly `"Which number should I divide by 17? Start with a calculation first."` after `/forget`/`/new` instead of `"Unexpected token '/'"`. Zero LLM calls. |
| **RAM guard correctness, savings & lower-memory feasibility** | **PASS — Guard Kept** | Exact-byte **`4.00 GiB` (`4,294,967,296` bytes / `4.29 GB`)** cold-load guard unchanged. Idle CLI `27.2 MiB`, `whisper-cli.exe` `250.7 MiB` peak RSS (`0` stale workers), `qwen3.5:4b` cold drop `2.99–3.27 GiB`. Lowering the guard for `4B` is **not** feasible safely on this laptop. |
| **Real Qwen C01–C10 coverage & model-only accuracy** | **BLOCKED (RAM guard)** | Historical `phase3_conv_eval_20261228T052927Z.json`: `1.48 GiB` free → `C01` blocked (`resource_guard`). **Real conversational accuracy is `N/A` (`0` evaluated, `9` unattempted — NOT `0/10`)**. Schema upgraded to `v2.0` to report `scheduled`, `attempted`, `blocked`, `unattempted`, `answered`, `evaluated`, `accuracy: null ("N/A")`. |
| **Voice-to-model answers, continuity, reset & cancellation** | **NOT TESTED (pending RAM >= 4 GiB + mic session)** | Offline tests pass; live end-to-end run requires RAM `> 4.00 GiB` and user mic session. |
| **Local-only operation, privacy, disabled execution & ₹0 cost** | **PASS** | Loopback Ollama only, zero telemetry, zero audio retained, automation/TTS disabled, **₹0** spent, zero new dependencies. |

**Phase 4 (TTS) Readiness Recommendation:** **Do NOT start Phase 4 yet.** First:
1. Run `.\.venv\Scripts\python.exe scripts\eval_conversation_live.py --live` once free RAM > `4.00 GiB` (target ≥ `9/10`).
2. Re-run `.\.venv\Scripts\python.exe scripts\eval_voice_live.py --live --controls-only --language en` for clean negative controls.
3. Optionally approve testing `ggml-base.en.bin` (~`142 MiB`, MIT, English-only) to evaluate whether it raises actionable accuracy above `14/24` toward `22/24` (multilingual `ggml-base.bin` stays intact).

---

## 2. Historical Artifacts Preserved Unchanged
- `benchmarks/voice_eval_aggregate_20261228T052717Z.json` — **aggregate only** (no per-trial transcripts or WAVs). Preserved verbatim: `23/36` exact, `WER=0.1982`, `14/24` actionable, `3/8` held-out, `0/6` false simulations *(silence & ambient-noise controls flagged invalid)*, `tab_as_tab=1 / tab_as_step=2`, `step_as_step=3 / step_as_tab=0`, median STT `2.59 s`, worst `4.336 s`, median route `0.11 ms`.
- `benchmarks/phase3_conv_eval_20261228T052927Z.json` — preserved verbatim: `C01` blocked (`resource_guard` at `1.48 GiB`), `0` model answers evaluated (`N/A`).
- Note: Historical `1/3` early-cue sanity run (`"Please."`, `"Next step please"`, `"How do I switch Dev?"`) and separate delayed retry (`"Next tab please"` → `next_tab` in `1.99 s`) remain separate from the 36-take run.

---

## 3. Defects Fixed in Phase 3.5
1. **`"divided by 17"` parser regression** (`src/jarvis/commands/utilities.py`): added narrow `_BARE_FOLLOWUP_MATH_RE` handling missing left operand when `utility_state.last_number` is valid (`391 / 17 = 23`), and returning a friendly `"Which number should I divide by 17? Start with a calculation first."` prompt after `/forget`/`/new` instead of `"Unexpected token '/'"`.
2. **`"Please."` misrouted as LLM question** (`src/jarvis/commands/router.py`): added `_POLITE_ONLY_RE` returning `CLARIFICATION` (`"Please repeat or clarify what you'd like me to do."`), zero LLM calls.
3. **Quoted command phrases** (`src/jarvis/commands/router.py`): added `_QUOTED_PHRASE_RE` so `"Say the words next tab"` stays `QUESTION` (never simulates a tab).
4. **Evaluation schema v2.0** (`scripts/eval_voice_live.py`, `scripts/eval_conversation_live.py`):
   - `eval_conversation_live.py`: added `build_summary()` outputting `scheduled`, `attempted`, `blocked`, `unattempted`, `answered`, `evaluated`, `passed`, `failed`, `accuracy: null`, `accuracy_display: "N/A"` when `evaluated == 0`.
   - `eval_voice_live.py`: added `blank_count`, `invalid_stimuli`, `cancelled_count`, `skipped_count`, `technical_failures`, `total_edits`, `total_ref_words`, and `--controls-only` with explicit `"DO NOT SPEAK"` cues.
5. **Consolidated entry point** (`scripts/verify_phase35.py`): single runner supporting `--mode offline|replay|preflight|conv|controls|voice|ram` (default: `offline`, zero mic/downloads/LLM).

---

## 4. Reproduce & Resume Live Checks
```powershell
# Offline verification (default — zero mic, zero downloads, zero LLM)
.\.venv\Scripts\python.exe scripts\verify_phase35.py

# Clean negative controls retest (stay silent during N01 & N02!)
.\.venv\Scripts\python.exe scripts\verify_phase35.py --mode controls

# Once free RAM > 4.00 GiB — real 10-case Qwen conversation eval
.\.venv\Scripts\python.exe scripts\verify_phase35.py --mode conv

# Full 36-take voice eval (freeze settings before running)
.\.venv\Scripts\python.exe scripts\verify_phase35.py --mode voice
```
