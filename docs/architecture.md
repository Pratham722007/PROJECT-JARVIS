# Architecture Overview (Phase 1)

JARVIS Phase 1 is organized as a modular Python 3.12 package under `src/jarvis/` so each concern can be understood, tested, and replaced independently.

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
| `jarvis.speech`, `jarvis.automation`, `jarvis.memory` | Reserved package initializers for future phases (no fake implementations). |

## Future integration points
- **Phase 2 (STT):** `jarvis.speech` will capture push-to-talk audio, run Silero VAD + `whisper.cpp`, and hand plain text to `JarvisAssistant.handle_input()`.
- **Phase 4 (TTS):** Streamed tokens from `on_token` can feed sentence-buffered speech synthesis with immediate interruption via `cancel_active()`.
- **Phase 5–6 (Automation):** A separate executor adapter in `jarvis.automation` will only receive decisions already validated by `CommandValidator` and permitted by `SecurityPolicy`.
