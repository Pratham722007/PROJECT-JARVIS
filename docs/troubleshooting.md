# Troubleshooting

## 1. `py` launches Python 3.13 instead of 3.12
Multiple Python installations exist on this laptop. Always use `.\.venv\Scripts\python.exe` or `.\run_jarvis.bat`. When recreating `.venv`, invoke standalone Python 3.12 directly:
```powershell
& "C:\Users\Prath\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
```

## 2. Ollama is not running
JARVIS starts Ollama by itself when an AI question needs it, which can take 10 to 20 seconds. It closes that copy when it exits and never closes an Ollama you opened yourself.

If JARVIS says Ollama is not reachable, open **Ollama** from the Start menu and ask again. If it says memory is too low, close some apps first; JARVIS does not start Ollama when the model could not load anyway.

To turn this off, put `auto_start = false` under `[ollama]` in `config/local.toml`.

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

## 9. "Hey JARVIS" does not respond
1. Check the tray icon: it should say "Microphone on". Grey means paused or muted.
2. Say "Hey JARVIS", then open **Status** in the tray menu or type `/wake status`, and read the "Last 10 s" line:
   - "almost silent": the microphone delivers nothing. Check that the right microphone is the Windows default and is not muted.
   - A normal sound level but a match below 2%: it hears you but does not recognise the phrase. Say it a little slower.
   - "checked" goes up but "wakes" does not: the words did not start with "Hey JARVIS".
3. Run `.\.venv\Scripts\python.exe main.py --wake-test` for a short guided check.
4. Raise your microphone level in Windows, or lower `check_threshold` in `[wake_word]` to 0.01.

### It stops reacting after a few commands
- It said "Standing by, sir": say "Hey JARVIS" again. To change the 60 seconds, set `follow_up_timeout_seconds` (3 to 120) under `[conversation_session]` in `config/local.toml`.
- It answers "Simulation only": you said "stop", which turns desktop control off. Type `/control on`.
- It is still speaking: it cannot hear you until it has finished.
- Otherwise type `/wake status` before you restart it, and keep the output.

## 10. JARVIS wakes by itself or cuts me off
Raise `[wake_word] threshold` towards 0.8. If it ends your sentence too early, raise `[listening] end_silence_ms` to 1000 or more.

## 11. Nothing happens when I start background mode
Look behind the `^` arrow next to the clock. If a message says JARVIS is already listening, another copy is running. Other causes are in `logs/jarvis.log`.

## 12. A command names the wrong app or does nothing
- Say the app's name as it appears in the Start menu. JARVIS lists apps when it starts; restart it after installing a new one.
- "Windows kept another window active": click the app once and ask again. This can happen with apps running as administrator.
- "could not read it back to check": look at the app before repeating the request, or the text may appear twice.
- The first use of a large app such as Antigravity can take longer than JARVIS waits (15 seconds). Ask again once it is open.
