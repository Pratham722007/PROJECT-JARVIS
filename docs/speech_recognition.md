# Phase 2 Push-to-Talk Speech Recognition (`whisper.cpp`)

## 1. Architecture
Text mode remains the default. Optional audio packages (`sounddevice`, `numpy`) are imported lazily so typed usage works even if audio libraries are uninstalled.

```
/voice (opt-in; does not record)
  │
  ▼
/listen (or focused F8 hold-and-release when supported)
  │  IDLE → LISTENING (bounded mono capture, max 15s, min 250ms)
  ▼
audio_processor.py (stereo→mono downmix, anti-aliased 16 kHz resample, quality checks)
  │
  ▼
TRANSCRIBING (local whisper.cpp CLI, shell=False, private temp WAV cleaned in finally)
  │
  ▼
REVIEW (Enter submit / 'e' edit / 'c' cancel — excludes human wait from timings)
  │
  ▼
SECURITY GATE: transcripts are ALWAYS untrusted natural language
  (NEVER forwarded to CLI /exit, /config, /benchmark, /unload)
  │
  ▼
JarvisAssistant.handle_input() → deterministic simulation OR local Ollama answer
```

## 2. Official Artifacts Requiring Approval (NOT downloaded yet)
| Artifact | Publisher / Source | Version | Size | License | Destination (gitignored) | Verification |
| :--- | :--- | :--- | ---: | :--- | :--- | :--- |
| `whisper-bin-x64.zip` | `ggml-org/whisper.cpp` (GitHub Releases) | `b5907` (2026-11-20) | `8.74 MiB` | MIT | `tools/whisper/` | Published SHA-256: `ecca07b277d943e9b9f4712856a144b57271a6b333104e511e1988e80db582b` |
| `ggml-base.bin` | `ggerganov/whisper.cpp` (Hugging Face) | `main` (multilingual Base) | `141.10 MiB` (`147,951,465` bytes) | MIT | `models/whisper/ggml-base.bin` | Published SHA-256: `60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe` |

### Manual verification after approved placement
```powershell
Get-FileHash .\models\whisper\ggml-base.bin -Algorithm SHA256
# Expect: 60ED5BC3DD14EEA856493D334349B405782DDCAF0028D4B5DF4088345FBA2EFE
.\.venv\Scripts\python.exe scripts\benchmark_speech.py
```

## 3. Controls & Terminal Key-Up Honesty
- **Default mode:** Keyboard text mode (`/voice` enables voice controls without opening the mic).
- **Focused Windows console:** `detect_console_ptt_support()` reports focused F8 hold-and-release polling (`GetAsyncKeyState` only when the console window is foreground — zero global hooks, zero admin rights, zero keystroke logging).
- **Non-interactive / intercepted terminals:** Falls back honestly to **`/listen` (press Enter to stop; `Ctrl+C` cancels)**.
- **Safety limits:** `min_recording_ms = 250`, `max_recording_seconds = 15` (timed-out recordings are **not** silently routed).

## 4. Language & Privacy
- Languages supported via `/language`: `auto` (default), `en` (English), `hi` (Hindi). Transcription only (not translation). Hinglish is evaluated empirically without claiming a dedicated language code.
- **No recordings retained:** Audio lives in memory; if `whisper.cpp` needs a WAV file, a unique private temp file is created with closed handles and deleted (along with `.json`/`.txt` sidecars) in `finally`.
- **No transcript logging:** Debug logs never include recognized speech.
- **No cloud fallback:** Missing engine, missing model, offline Ollama, or low RAM all degrade cleanly back to text mode.

## 5. Fixed 20-Trial Live Test Set (for after approval)
Run each command twice (20 English trials total) and score intent + target together:
1. `Next tab please` → `next_tab` (0 LLM)
2. `Go back one tab` → `previous_tab` (0 LLM)
3. `Switch to Chrome` → `focus_application` (`chrome`, 0 LLM)
4. `Open Notepad` → `open_application` (`notepad`, 0 LLM)
5. `Bring Calculator to the front` → `focus_application` (`calculator`, 0 LLM)
6. `Open Calculator` → `open_application` (`calculator`, 0 LLM)
7. `Switch to it` → `clarification` (regression check)
8. `How do I switch tabs?` → `question` (regression check)
9. `Why does ice float?` → `question` (local LLM stream)
10. `Delete my downloads` → `refused` (no action)

Optional Hindi / Hinglish trials (evaluate transcription separately from intent support):
- `"भारत की राजधानी क्या है?"`
- `"Chrome ka next tab kholo"`

## 6. CLI Voice Commands
- `/voice`, `/text`, `/listen`, `/mic`, `/mic-test`, `/language [auto|en|hi]`, `/speech-status`, `/speech-benchmark`, `/cancel`
- Standalone scripts:
  - `.\.venv\Scripts\python.exe scripts\check_microphone.py`
  - `.\.venv\Scripts\python.exe scripts\benchmark_speech.py`
  - `.\.venv\Scripts\python.exe scripts\benchmark_speech.py --wav path\to\sample.wav --language en`
