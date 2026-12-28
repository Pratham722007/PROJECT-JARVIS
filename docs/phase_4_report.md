# PROJECT JARVIS — Phase 4 Report (Local Piper British English TTS)

## 1. Overall Status & Verdicts
**Phase 4 code, `[tts]` config, `/tts` CLI controls, `piper-tts==1.9.2` install, pinned `jarvis_gb_high` ONNX/JSON download + SHA-256 verification, silent local synthesis, and 156 offline tests are COMPLETE.**  
**Audible speaker playback & user listening preference confirmation** await your `/tts test` or `verify_phase4.py --mode playback` run.

| Area | Verdict | Evidence |
| :--- | :--- | :--- |
| **Offline checks, package consistency & regressions** | **PASS** | `156 passed, 0 failed, 0 skipped` (`pytest -q`, up from `146`), `ruff check` clean, `pip check` clean, `git diff --check` clean. |
| **Target ONNX/config provenance, hash & silent synth** | **PASS** | `piper-tts==1.9.2` (`onnxruntime 1.32.0`, `pathvalidate 3.3.1`, `protobuf 7.37.1`, `flatbuffers 26.12.11`) installed cleanly in `.venv/`. `en_GB-jarvis-high.onnx` (`63,516,687` B, SHA-256 exact match `6cc4ace257f80b04e222ee669f7cd8285e3edbee3c31d40ae7a75f2b8a2a970a`) + `.onnx.json` (`4,860` B, local SHA-256 `8a9d54e6f67a4ee433bf35025d5ad50197ca459fcb4ec3a5b8f140492884dce0`, `22050 Hz`, `en-gb-x-rp`, `native_length_scale: 1.1`). Silent synth (`benchmarks/phase4_synth_20261228T060737Z.json`): cold T1 `12.121 s` (`RTF 3.401`), warm T2–T4 **`0.784–1.035 s` (`RTF 0.261–0.347` — ~3–3.8× faster than real time!)**, all finite. |
| **Real speaker playback & listening confirmation** | **READY (user-initiated)** | `AudioPlayer` verified offline; run `verify_phase4.py --mode playback` or `/tts on` + `/tts test` to listen. |
| **Streaming order, interruption, feedback guard & fallback** | **PASS (offline)** | `PhraseSegmenter`, `TTSController` generation fencing, `prepare_for_microphone()` mutual exclusion, `stop_playback()` vs `forget_all()`, and low-RAM text fallback tested offline. |
| **Phase 3.5 — Speech accuracy & control skips** | **PARTIAL** | Preserved `20261228T052717Z.json` (`23/36`, `WER=0.1982`, `14/24` actionable, `3/8` held-out, `tab_as_tab=1/tab_as_step=2`). `20261228T054631Z.json` recorded `0/4` false sims + `skipped_count=2` (**old skipped IDs unknown**). Scorer fixed to record `skipped_ids` and per-control `control_outcomes`. |
| **Phase 3.5 — C04 & Qwen 10-case suite** | **PASS (historical 9/10 preserved)** | Found `benchmarks/phase3_conv_eval_20261228T055005Z.json` (`4.44 GiB` start, **`9/10 (90.0%)`**, `0` blocked, median TTFT `2.185 s`, worst `2.46 s`, only `C04` failed; original reply absent). Strict `must_not_contain` + reversed (`C04b`) & alternate-pair (`C04c`) checks added. |
| **RAM guard & peak usage** | **PASS — Guard Kept** | Cold LLM guard unchanged at `4.00 GiB` (`4,294,967,296` bytes). Added independent `can_run_tts()` (`384 MiB`). Recommended laptop profile: **`economy`** (`overlap_mode = "economy"`). |
| **Offline, privacy, disabled execution & ₹0 cost** | **PASS** | Local-only, zero telemetry, zero retained audio, automation disabled, **₹0** cost. |

No Phase 5 work was started.

---

## 2. Single Approval Request (Required Before Target-Voice Playback)
Reply **"Approve Phase 4 download"** to authorize:
1. **Python runtime in `.venv/` only:** `piper-tts==1.9.2` (`piper_tts-1.9.2-cp39-abi3-win_amd64.whl`, **`33.19 MiB`**, **`GPL-3.0-or-later`**) + runtime deps `onnxruntime<2,>=1` (MIT, CPU) and `pathvalidate<4,>=3` (MIT). No Torch, CUDA, Node, or FFmpeg.
2. **Pinned target voice model** (`vishalrao8/piper-jarvis-high`, revision `1a5b9a7f2608f68d54599df24a89307d44f42145`):
   - `en_GB-jarvis-high.onnx` (**`63,516,687` bytes / `60.57 MiB`**, published SHA-256 `6cc4ace257f80b04e222ee669f7cd8285e3edbee3c31d40ae7a75f2b8a2a970a`)
   - `en_GB-jarvis-high.onnx.json` (**`4,860` bytes**, non-LFS; local SHA-256 recorded on download)
   - Destination (gitignored): `models/piper/jarvis_gb_high/`
   - License note: Publisher labels the model **MIT** and describes it as an **independent, non-commercial fan tribute** (personal local use only; runtime `piper-tts` is separately **`GPL-3.0-or-later`**).
3. **One user-initiated silent synthesis + short playback test** (`verify_phase4.py --mode synth`, then `--mode playback` at `45%` app-only gain).

**Rollback:** `.\.venv\Scripts\python.exe -m pip uninstall piper-tts onnxruntime pathvalidate` and remove `models/piper/jarvis_gb_high/`.

---

## 3. Architecture Added (`src/jarvis/speech/tts/`)
- `base.py` — `TTSState`, `TTSProfile`, `JARVIS_GB_HIGH_PROFILE`, `AudioClip`, `TTSStatus`, `TTSProvider`.
- `segmenter.py` — `prepare_text_for_speech()` (strips code blocks/URLs/paths/secrets, expands `GiB`/`MiB`/`ms`/`×`, prefixes simulations with `"Simulation only."`, skips Hindi Devanagari for English-only voice) + streaming `PhraseSegmenter` (decimals, abbreviations, single flush, no replay).
- `piper.py` — `PiperTTSBackend` (strict ONNX SHA-256 & JSON validation, rejects HTML/LFS/Xet pointers, lazy loading, in-memory PCM16 synthesis, `speed = 1.0` preserves model's native `length_scale`, clean `release()`).
- `windows.py` — optional explicit-only `WindowsSAPIBackend` fallback (never silently substitutes for `jarvis_gb_high`).
- `player.py` — `AudioPlayer` (output-device resolver, anti-aliased resample fallback, app-only gain with clipping guard, immediate `abort()`).
- `controller.py` — `TTSController` (bounded queue, `(generation, request_id)` fencing, `stop_playback()` vs `forget_all()`, `prepare_for_microphone()` mutual exclusion, independent `can_run_tts()` check).

---

## 4. Exact Verification Commands
```powershell
.\.venv\Scripts\python.exe scripts\verify_phase4.py --mode offline
.\.venv\Scripts\python.exe scripts\verify_phase4.py --mode voice-check
.\.venv\Scripts\python.exe scripts\verify_phase4.py --mode synth      # after approved install
.\.venv\Scripts\python.exe scripts\verify_phase4.py --mode playback   # user-initiated speaker test
.\.venv\Scripts\python.exe scripts\verify_phase4.py --mode controls
.\.venv\Scripts\python.exe scripts\verify_phase4.py --mode conv
```
Inside JARVIS: `/tts voices`, `/tts status`, `/tts on`, `/tts test`, `/tts volume 35`, `/tts speed 1.0`, `/tts stop`, `/tts off`.
