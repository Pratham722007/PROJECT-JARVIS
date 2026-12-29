# Architecture Overview (Phase 1)

JARVIS Phase 1 is organized as a modular Python 3.12 package under `src/jarvis/` so each concern can be understood, tested, and replaced independently.

## Hands-free flow (Phase 7)
```
speech/audio_stream.py  one microphone stream, 80 ms pieces, bounded queue
        ▼
runtime/manager.py      audio thread: wake phrase (speech/wake.py), speech start/end (speech/vad.py)
        ▼               worker thread: one request at a time, numbered so late results are dropped
speech/pipeline.py      Whisper, transcript check, then the same router, session and approval gate
        ▼
speech/tts/             spoken answer, then follow-up listening or standby
```
`runtime/state.py` holds the allowed state changes. `interfaces/background.py` joins the runtime with `tray.py` and the typed `control_window.py`. While hands-free is on, typed commands take turns with spoken ones on the worker thread; stop, cancel and mute never wait.

## High-level request flow

```
User (terminal CLI)
        │
        ▼
  interfaces/cli.py
   ├── Slash commands (/help, /doctor, /models, /memory, /config, /reset, /unload, /exit)
   └── Text input ──► core/assistant.py (JarvisAssistant)
                            │
                            ▼
                  commands/router.py (CommandRouter)
                   ├── Control (help, status, stop, cancel)
                   ├── Clarification (ambiguous input)
                   ├── Refusal (unsafe / unallowlisted)
                   ├── Simulation (open/focus allowlisted app, tabs, prev app)
                   └── Question ──► security/policy.py (checked)
                                        │
                                        ▼
                                diagnostics/resources.py (InferenceGuard)
                                        │
                                        ▼
                                ai/ollama_client.py (OllamaClient, loopback only)
                                        │
                                        ▼
                                Local Ollama (qwen3.5:4b, CPU)
```

## Module responsibilities

| Module | Responsibility |
| :--- | :--- |
| `jarvis.core.config` | Loads `config/default.toml`, optional `config/local.toml`, `JARVIS_*` env vars, and CLI overrides; validates types, ranges, loopback URLs, and Phase 1 safety invariants. |
| `jarvis.core.logging_config` | Rotating file + console logging under `logs/jarvis.log`; excludes conversation text by default. |
| `jarvis.core.types` | Shared typed enums (`DiagnosticStatus`, `MemoryStatus`, `CommandIntent`, `RiskCategory`, `RoutingSource`) and dataclasses. |
| `jarvis.core.exceptions` | Clear custom exception hierarchy (`ConfigError`, `SecurityPolicyError`, `ValidationError`, `Ollama*Error`, `InsufficientMemoryError`, `ConcurrencyLimitError`). |
| `jarvis.core.assistant` | Orchestrates deterministic routing, emergency stop, bounded in-memory history, memory/concurrency guards, and local AI calls. |
| `jarvis.ai.base` | Abstract `AIProvider` interface so inference backends can be mocked or swapped. |
| `jarvis.ai.ollama_client` | Lightweight stdlib HTTP client strictly restricted to loopback endpoints (`127.0.0.1`, `localhost`, `::1`). Includes separate `OllamaServerManager` that never terminates pre-existing servers. |
| `jarvis.ai.prompts` | Concise spoken-friendly system prompt and bounded message assembly. |
| `jarvis.commands.router` | Bounded-regex deterministic router that handles common commands without calling Ollama, keeps questions as questions, requests clarification on ambiguity, and refuses unsafe inputs. |
| `jarvis.commands.validator` | Independent validator for structured JSON command proposals (rejects unknown actions, unexpected fields, shell metacharacters, and unallowlisted targets). |
| `jarvis.security.policy` | Centralized fail-closed permission policy, explicit app allowlist (`notepad`, `calculator`, `chrome`), risk tiers, and emergency stop state. |
| `jarvis.diagnostics.system_info` | Read-only OS, CPU, Python, disk, Ollama, and optional CLI tool discovery (no usernames or secrets). |
| `jarvis.diagnostics.resources` | `psutil`-based RAM/CPU snapshots, conservative memory thresholds, `ResourceMonitor` sampler, and single-request `InferenceGuard`. |
| `jarvis.diagnostics.health_check` | Builds the structured `[OK]/[WARNING]/[ERROR]/[UNAVAILABLE]/[DISABLED]` doctor report. |
| `jarvis.interfaces.cli` | Lightweight terminal REPL and CLI flags (`--version`, `--doctor`, `--json`, `--ask`, `--simulate`, `--benchmark`). |
| `jarvis.speech`, `jarvis.speech.tts` | Push-to-talk capture, whisper.cpp transcription and Piper speech output. |
| `jarvis.memory` | Volatile session history and calculator state. |
| `jarvis.automation` | The single approval gate (`AutomationController`), Windows/browser/audio adapters and `launcher`. |
| `jarvis.planning` | Phrase parsing, fixed plan templates, step tracking and the workflow that runs approved steps. |
| `jarvis.files`, `jarvis.browser`, `jarvis.skills`, `jarvis.routines` | Scoped files, approved sites and page session, local summaries, TOML routines. |

## Request order
1. Stop and cancel words. 2. Phase 6 phrases and routine names. 3. App, tab, volume and battery commands. 4. Local utilities. 5. The local language model, for questions only. Its output can never start an action.
