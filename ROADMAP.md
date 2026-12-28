# PROJECT JARVIS Roadmap

All phases remain free (₹0), offline-first, and validated incrementally on existing laptop hardware.

| Phase | Scope | Status |
| :--- | :--- | :--- |
| **Phase 0** | Research, hardware inspection, and initial local AI benchmarking | Complete |
| **Phase 1** | Development foundation, `.venv`, config, logging, diagnostics, local Ollama client, text CLI, deterministic simulation router, security policy, benchmarks, tests, and docs | Complete (v0.1.0) |
| **Phase 1.5** | Memory policy investigation (`4.00 GiB` exact-byte guard, warm context check, independent speech thresholds, safe 2048 live study) | **Complete** |
| **Phase 2** | Push-to-talk microphone capture, audio processor, `whisper.cpp` adapter, voice pipeline, CLI voice controls, offline tests *(binary & model downloaded + SHA-256 verified)* | Complete (offline + synthetic) |
| **Phase 2.5** | Default mic `_InputOutputPair` fix, format validation, Whisper decoder options (`-mc 0`, `-l en`), negation & suggestion guards, guided 36-trial eval harness, independent RAM audit | Complete (code + synthetic; full 36-take live pending) |
| **Phase 3** | Volatile session memory, generation fencing, conservative token budgeting, safe zero-LLM utilities (arithmetic, units, clock, RAM), `on_ready_cue` audio timing fix, streaming truncation handling, 10-case conversation eval | Code & offline complete / live Qwen pending RAM |
| **Phase 3.5** | Scoring integrity `v2.0` (`N/A` when 0 evaluated, WER & blank/invalid separation), `"Please."` / quoted-phrase / bare `"divided by 17"` fixes, consolidated `scripts/verify_phase35.py` | **Code & offline complete / live Qwen & clean controls pending** |
| **Phase 3** | Full conversational integration, context trimming, streaming polish, and latency optimization | Planned |
| **Phase 4** | Local text-to-speech (Windows David/Hazel/Zira first, then Piper evaluation) and interruptible playback | Planned |
| **Phase 5** | Approved Windows application opening/focusing and browser tab switching (`pywinauto` / UIA) | Planned |
| **Phase 6** | Bounded browser automation (Playwright) and validated multi-step tasks | Planned |
| **Phase 7** | Optional wake-word detection (`openWakeWord`) and low-resource background operation | Planned |
| **Phase 8** | Performance tuning, reliability, security hardening, and error recovery | Planned |
| **Phase 9** | Optional lightweight GUI, personalization, optional local memory, and modular skills | Planned |
