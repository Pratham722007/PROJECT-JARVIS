# PROJECT JARVIS — Phase 1.5 & Phase 2 Report

## 1. Overall Status
- **Phase 1.5 (Memory Investigation):** **COMPLETE** — exact-byte separated policy implemented, safe live `num_ctx=2048` benchmark verified, and evidence supports keeping the default **`4.00 GiB` (`4096 MiB` / `4.29 GB`)** cold-load guard for `qwen3.5:4b`.
- **Phase 2 (Push-to-Talk Local STT):** **Engine, model, code, offline tests, and synthetic WAV transcription VERIFIED; live user microphone test ready to run!** `whisper.cpp` (`b5907`, `8.74 MiB`) + `ggml-base.bin` (`141.10 MiB`) are downloaded, SHA-256 verified, and tested end-to-end offline.

No Phase 3 work has been started. Budget remains **₹0**.

---

## 2. Baseline & Environment Changes
- **Existing Git state preserved:** branch `main...origin/main`; prior edits in `docs/benchmark_results.md` and `docs/phase_1_report.md` preserved untouched.
- **Python venv:** `.venv/` (`Python 3.12.10`, `isolated: True`, `pip check` clean).
- **Packages installed into `.venv/` (optional `voice` group):**
  - `sounddevice 0.5.6` (MIT)
  - `numpy 2.5.5` (BSD-3-Clause)
  - transitive: `cffi 2.1.1` (MIT), `pycparser 3.12` (BSD-3-Clause)
- **Artifacts downloaded (SHA-256 verified, gitignored):**
  - `whisper-bin-x64.zip` (`b5907`, `8.74 MiB`, MIT) → extracted to `tools/whisper/Release/whisper-cli.exe` (`ecca07b277d943e9b9f4712856a144b57271a6b333104e511e1988e80db582b` matched)
  - `ggml-base.bin` (`141.10 MiB` / `147,951,465` bytes, MIT) → `models/whisper/ggml-base.bin` (`60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe` matched)
- **Real microphone recordings made:** **None yet** (ready for user-initiated `/mic-test` and `/listen`).

---

## 3. Phase 1.5 Memory Policy Summary
See [memory_policy.md](memory_policy.md) for full details.
- **Before:** single `4096 MiB` (`4.00 GiB`) check, MiB labeled as `*_mb`, `UNKNOWN` failed open, warm check ignored `context_length`, duplicate CLI warning line.
- **After:** exact-byte comparisons, separated `can_run_lightweight()` / `can_capture_audio()` (`256 MiB`) / `can_load_speech_engine()` (`768 MiB`) / `evaluate_llm_policy()` (cold `4.00 GiB`, warm compatible `512 MiB` with `context_length` match), fail-closed `UNKNOWN`, stale-snapshot re-read (`5.0 s`), single clean CLI warning.
- **Live measurement (`benchmark_memory_phase15.py`, `200 ms` sampling):**
  - Cold `qwen3.5:4b` at `num_ctx=2048`: `5.61 GiB` → min `2.34 GiB` (**`3.27 GiB` peak drop** vs `2.866 GiB` Ollama-reported), load `8.163 s`, warm median TTFT `2.436 s`, median `9.79 tok/s`, `3/3` accuracy.
  - `num_ctx=1024`: cleanly skipped (`skipped_policy_guard`) because switching context at `2.52 GiB` free would force a reload.
- **Decision:** Keep default `4.00 GiB` cold-load threshold (`3.27 GiB` demand + `0.75–1.00 GiB` Windows reserve). No smaller LLM downloaded or recommended for automatic switching.

---

## 4. Verification Matrix
| Requirement | Status | Evidence |
| :--- | :--- | :--- |
| Existing repo preserved & text CLI works | PASS | `main` preserved, `test_cli.py` + `main.py --doctor` |
| Memory guard located, exact bytes verified, boundary tests pass | PASS | `test_memory_policy.py` (6/6), `memory_policy.md` |
| Diagnostics work with no mic recording or Ollama | PASS | `main.py --doctor`, `test_diagnostics.py` |
| Approved `whisper.cpp` & `ggml-base.bin` loaded locally | **PASS** | Downloaded, SHA-256 verified, `--doctor` shows `[OK] Voice I/O ... Ready` |
| Real local transcription (synthetic WAV, no mic) | **PASS** | `"Next tab please."` (`2.33s`), `"Why does ice float?"` (`1.68s`) |
| Real microphone capture, visible status & stop controls | **READY (user-run)** | Read-only enumeration works (`check_microphone.py`); user runs `/mic-test` / `/listen` |
| Spoken questions reach local model & return text | **PASS (mocked) / PENDING (live)** | `test_voice_pipeline.py` (15/15) |
| Deterministic voice commands simulate without LLM | PASS | Spy verified `0` LLM calls across commands, regressions & admin blockers |
| Low-memory, missing-model, offline & device-failure recovery | PASS | Verified in `test_memory_policy.py`, `test_microphone.py`, `test_transcriber.py`, `test_voice_pipeline.py` |
| Escape/Ctrl+C cleanup; no retained recordings | PASS | `finally` cleanup verified in `test_recorder.py` & `test_transcriber.py` |
| No cloud inference, paid deps, or real desktop actions | PASS | `shell=False`, simulation enforced, ₹0 cost |
| Existing + new offline tests & lint | PASS | **120 passed, 0 failed**, `ruff` clean |

---

## 5. Offline Speech Signal Check (`benchmarks/speech_benchmark_20261227T114315Z.json`)
- `44.1 kHz stereo → 16 kHz mono`: `16000` samples, `-11.0 dBFS`, **`3.44 ms`**
- `48.0 kHz stereo → 16 kHz mono`: `16000` samples, `-11.0 dBFS`, **`2.78 ms`**
- Read-only device enumeration (`check_microphone.py`): detected Intel SST Digital Microphones (`[1]`, `[5]`, `[9]`, `[18]`, `[19]`, `[20]`) and Realtek Mic input (`[10]`).

---

## 6. Pending Approval Request (Single Request)
1. **`whisper.cpp` Windows x64 CPU binary** — `ggml-org/whisper.cpp`, tag `b5907` (2026-11-20), `whisper-bin-x64.zip` (`8.74 MiB`, MIT), SHA-256 `ecca07b277d943e9b9f4712856a144b57271a6b333104e511e1988e80db582b`, destination `tools/whisper/` (gitignored).
2. **Multilingual Whisper Base model** — `ggerganov/whisper.cpp` on Hugging Face, `ggml-base.bin` (`141.10 MiB` / `147,951,465` bytes, MIT), SHA-256 `60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe`, destination `models/whisper/ggml-base.bin` (gitignored).
3. **Permission for one user-initiated live microphone test** (`/mic-test` or `/listen`; starts only on your explicit action, stops on Enter / F8 release / 15s cap, discards audio immediately).

---

## 7. Suggested Commit Message (Not Committed)
```text
feat: complete Phase 1.5 memory policy and Phase 2 offline speech pipeline

Separate lightweight, audio-capture, speech-engine, warm-compatible LLM,
and cold-load LLM memory decisions using exact byte comparisons and
context_length verification. Keep the default 4.00 GiB cold-load guard
based on measured qwen3.5:4b peak demand (3.27 GiB at num_ctx=2048).

Add modular lazy-loaded src/jarvis/speech/ package (microphone discovery,
anti-aliased 16 kHz resampling, bounded recorder, whisper.cpp CLI wrapper,
focused F8 PTT controller, untrusted-transcript security gate, CLI voice
commands, helper scripts, 33 new offline tests, and docs).
```
