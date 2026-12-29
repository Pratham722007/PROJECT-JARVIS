# PROJECT JARVIS Roadmap

All phases remain free (₹0), offline-first, and validated incrementally on existing laptop hardware.

| Phase | Scope | Status |
| :--- | :--- | :--- |
| **Phase 0** | Research, hardware inspection, and initial local AI benchmarking | Complete |
| **Phase 1** | Development foundation, `.venv`, config, logging, diagnostics, local Ollama client, text CLI, deterministic simulation router, security policy, benchmarks, tests, and docs | Complete (v0.1.0) |
| **Phase 1.5** | Memory policy investigation (`4.00 GiB` exact-byte guard, warm context check, independent speech thresholds, safe 2048 live study) | **Complete** |
| **Phase 2** | Push-to-talk microphone capture, audio processor, `whisper.cpp` adapter, voice pipeline, CLI voice controls, offline tests *(binary & model downloaded + SHA-256 verified)* | Complete (offline + synthetic) |
| **Phase 2.5** | Default mic `_InputOutputPair` fix, format validation, Whisper decoder options (`-mc 0`, `-l en`), negation & suggestion guards, guided 36-trial eval harness, independent RAM audit | Complete (code + synthetic; full 36-take live pending) |
| **Phase 3** | Volatile session memory, generation fencing, conservative token budgeting, safe zero-LLM utilities (arithmetic, units, clock, RAM), `on_ready_cue` audio timing fix, streaming truncation handling, 10-case conversation eval | Code complete (`9/10` Qwen eval passed on `2026-12-28`) |
| **Phase 3.5** | Scoring integrity `v2.0` (`N/A` when 0 evaluated, WER & blank/invalid separation), `"Please."` / quoted-phrase / bare `"divided by 17"` fixes, `skipped_ids` & C04b/c checks | Code complete; clean controls & C04b/c pending |
| **Phase 4** | Local British English Piper TTS (`jarvis_gb_high`), streaming phrase segmenter, abortable playback, mic/speaker mutual exclusion, `/tts` controls, `scripts/verify_phase4.py` | **Installed & verified (silent synth + user speech-to-speech confirmed)** |
| **Phase 5** | Narrow policy-controlled Windows app ops, pinned UIA browser tab switching, bounded Core Audio volume/mute (`pycaw`), battery readout, `/control` & `/confirm <id>` gate | **Code & offline tests complete; app launch on `/confirm` confirmed live** |
| **Phase 5.1** | Automated supervised live evaluation framework (`scripts/verify_phase5.py --mode live-suite`, 45 checks `A01–A12`, `B01–B10`, `C01–C08`, `D01–D15`, timestamped JSON/MD reports) | **Code & offline tests complete (`201` pytest); supervised live run ready** |
| **Phase 6** | Bounded browser destination registry & fixtures, deny-by-default scoped file skills, app capability registry & local summarizer, multi-step planner (`max 5`), declarative TOML routines, CLI controls, `scripts/verify_phase6.py` | **Code & offline tests complete; live checks `L01–L11` passed. Browser tab checks `B03–B10` still to pass** |
| **Phase 7** | "Hey JARVIS" wake phrase, spoken follow-ups, background mode with tray icon and typed confirmation window, faster English speech recognition, `scripts/verify_phase7.py` | **Code, offline and synthetic-voice tests complete; checks with the owner's voice still to run** |
| **Phase 8** | Performance tuning, reliability, security hardening, and error recovery | Planned |
| **Phase 9** | Optional lightweight GUI, personalization, optional local memory, and modular skills | Planned |
