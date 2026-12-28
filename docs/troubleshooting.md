# Troubleshooting

## 1. `py` launches Python 3.13 instead of 3.12
Multiple Python installations exist on this laptop. Always use `.\.venv\Scripts\python.exe` or `.\run_jarvis.bat`. When recreating `.venv`, invoke standalone Python 3.12 directly:
```powershell
& "C:\Users\Prath\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
```

## 2. "Ollama server is currently offline"
Start Ollama locally (do not download models again):
```powershell
"C:\Users\Prath\AppData\Local\Programs\Ollama\ollama.exe" serve
```
Then verify with `.\.venv\Scripts\python.exe scripts\check_ollama.py`. Diagnostics (`--doctor`) and simulated routing (`--simulate`) work even when Ollama is stopped.

## 3. "Refusing cold model load: only X.XX GiB RAM available"
This is the Phase 1 memory safety guard protecting your laptop from severe paging (the historical benchmark dipped to 0.22 GiB free RAM). Close memory-heavy applications (e.g., extra browser tabs or editors) until free RAM is above 4.0 GiB, then retry your question or run:
```powershell
.\.venv\Scripts\python.exe scripts\benchmark.py --live
```
Simulated commands, `/doctor`, and `/benchmark` still work regardless of free RAM.

## 4. `The 'jarvis' package is not installed`
Reinstall the editable package inside `.venv`:
```powershell
.\.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .
```

## 5. Configuration rejected with `SecurityPolicyError`
Phase 1 enforces loopback-only endpoints and simulation-only mode. Check `config/local.toml` or any `JARVIS_*` environment variables for `enabled = true`, `allow_shell = true`, `allow_cloud_inference = true`, or non-loopback URLs.

## 6. Slow first AI response
Loading `qwen3.5:4b` from disk on CPU takes roughly ~8–11 seconds on a cold start; warm follow-up responses are faster (~0.3–2.5s to first token). JARVIS keeps `preload_model = false` so starting the CLI stays instant and light on RAM.

## 7. "No default Windows input device is configured" (fixed in Phase 2.5)
In `sounddevice 0.5.6`, `sd.default.device` returns `_InputOutputPair`, which is not a `list` or `tuple`. Phase 2.5 fixed `src/jarvis/speech/microphone.py` to prefer `sd.query_devices(kind="input")` and safely index any pair object. Keep `device = "default"` in `config/default.toml`.

## 8. Whisper confuses "tab" vs "step" or feels slow
- Switch to English mode for short English commands: `/language en` (~1.5 s faster than `/language auto`).
- If `Next tab please` is misheard as `Next step please`, JARVIS intentionally does **not** rewrite `step` to `tab`. Use transcript review (edit/cancel) or try saying **"Next browser tab"**.
