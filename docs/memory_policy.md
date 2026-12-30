# Phase 1.5 Memory Policy Investigation

## 1. Where the 4 GB restriction actually lived
- `config/default.toml`: `memory_warning_mb = 4096`, `memory_critical_mb = 2048`, `memory_monitor_mb = 5120`.
- `src/jarvis/diagnostics/resources.py`: `classify_memory()` converted `psutil.virtual_memory().available` by dividing by `1024**2` (binary **MiB**, not decimal MB).
- Therefore, the real cold-load cutoff was **`4,294,967,296` bytes (`4.00 GiB` / `4.29 GB`)** of *available physical RAM* — not total RAM and not a cap on the JARVIS process.

## 2. Gaps fixed in Phase 1.5
1. **Exact byte comparisons:** All internal thresholds and snapshots now compare integer bytes and report `GiB`, `GB`, and `MiB` explicitly.
2. **Separated decisions:**
   - `can_run_lightweight()`: CLI startup, `/help`, `/status`, deterministic simulation → **zero LLM, zero speech threshold**.
   - `can_capture_audio()`: bounded mono capture → independent **`256 MiB`** reserve.
   - `can_load_speech_engine()`: `whisper.cpp` Base → independent **`768 MiB`** reserve (works even when the 4.00 GiB LLM cold-load guard blocks Ollama).
   - `evaluate_llm_policy()`: distinguishes **cold load** (`4.00 GiB` / `4096 MiB`) vs. **warm-compatible request** (`min_warm_headroom_mb = 512 MiB` when both model name AND `context_length` match `/api/ps`).
3. **Context-mismatch reload guard:** `RunningModelInfo` now captures `context_length` from `/api/ps`. A context change (e.g., `2048 → 1024`) forces a reload, so it is safely treated as **cold**.
4. **Fail-closed unknown memory & stale snapshots:** `MemoryStatus.UNKNOWN` now blocks LLM/speech loads instead of failing open; `InferenceGuard.acquire()` re-reads snapshots older than `5.0 s`.
5. **No duplicate CLI warning:** Blocked resource-guard messages log at `INFO` to `logs/jarvis.log` and print once cleanly in the CLI.

## 3. Verified safe live measurements (`benchmarks/phase15_memory_study_20261227T114138Z.json`)
Measured on 2026-12-27 with `qwen3.5:4b` (`Q4_K_M`, CPU-only, `thinking=false`, `temperature=0.0`, `max_tokens=64`, 1 parallel request, `200 ms` RAM sampling, 124 samples):

| Case | `num_ctx` | Status | Before Free | Min Free | Peak Drop | Model Reported | Cold Load | Warm Median TTFT | Warm Median tok/s | Accuracy |
| :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| **B** | `2048` | Completed | `5.61 GiB` | **`2.34 GiB`** | **`3.27 GiB`** | `2.866 GiB` (`2935 MiB`) | `8.163 s` | `2.436 s` | `9.79` (worst `9.76`) | `3/3` |
| **C** | `1024` | `skipped_policy_guard` | `2.518 GiB` | — | — | — | — | — | — | — |

- Note: System RAM dropped by **`3.27 GiB`** while Ollama reported **`2.866 GiB`** — roughly **`0.40 GiB`** of runtime overhead/scratch buffers is not reflected in Ollama's model-size figure alone.
- Case C (`num_ctx=1024`) was intentionally skipped without evicting the loaded `2048`-context model or lowering the `4.00 GiB` guard because switching context would trigger a reload at only `2.52 GiB` free.

## 4. Decision rule & recommendation
$$\text{Required free RAM} = \text{Measured peak demand} + \text{Windows/app reserve} = 3.27\text{ GiB} + 0.75\text{–}1.00\text{ GiB} = 4.02\text{–}4.27\text{ GiB}$$

**Decision: KEEP the default `4.00 GiB` (`4096 MiB` / `4.29 GB`) cold-load threshold.**
- Lowering the default to `2–3 GiB` for cold loads of `qwen3.5:4b` would risk dropping free RAM below `0 GiB` and causing heavy paging (as seen in the Phase 0 dip to `0.22 GiB`).
- Meanwhile, **warm compatible requests** work smoothly down to `512 MiB` headroom (verified during our `2.42 → 2.23 min → 2.36 GiB` warm benchmark), and **lightweight commands + audio capture + speech recognition** remain usable independently.

## 5. Rollback / override
To test a different cold-load threshold experimentally for a single PowerShell session (not recommended below 4 GiB for `qwen3.5:4b`):
```powershell
$env:JARVIS_MEMORY_WARNING_MB = "4096"   # default / rollback value
```
For permanent personal overrides, place `[performance]` keys in gitignored `config/local.toml`.

## 6. Small model for times of little memory (on since 2026-12-29)
`[ollama] small_model = "qwen3.5:2b-q4_K_M"` answers only when the usual model is not loaded and its 4 GiB limit refuses it. The 4 GiB limit of the usual model is unchanged. The owner approved the download (Ollama library, 1.95 GB, Apache 2.0).

Measured on 2026-12-29 with eight short questions, one run, context 2048:

| | Result |
| :--- | :--- |
| Free memory before | 3150 MiB |
| Most memory used | 2220 MiB |
| Lowest free memory | 930 MiB |
| First answer, with loading | 12.9 s |
| Later answers | 1.9 to 8.3 s, first word after 1 s |

Its own limit is `[performance] small_model_min_free_mb = 3072`. That leaves about 850 MiB for Windows. It can never be set below `memory_critical_mb`. Below 3 GiB of free memory, AI questions are still refused.

It is less reliable than the usual model. In this test it gave a wrong detail about Shakespeare and mentioned an earlier chat that never happened.

To turn it off, set `small_model = ""` under `[ollama]` in `config/local.toml`. To remove it from the laptop: `ollama rm qwen3.5:2b-q4_K_M`.
