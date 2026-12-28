# Security & Privacy Model (Phase 1)

## Core guarantees
- **₹0 / Zero external APIs:** No paid keys, cloud fallbacks, or telemetry exist anywhere in the codebase.
- **Loopback-only AI endpoints:** `validate_loopback_url()` restricts `OllamaClient` strictly to `127.0.0.1`, `localhost`, or `::1`. Non-loopback URLs raise `SecurityPolicyError`.
- **Fail-closed simulation mode:** Phase 1 rejects `enabled = true`, `allow_shell = true`, `dry_run = false`, `allow_cloud_inference = true`, and `telemetry = true` at configuration load time.
- **No automatic model downloads:** `OllamaClient` never calls `/api/pull`.
- **No audio or conversation persistence:** `store_audio = false`, `store_conversations = false`, and `log_conversation_content = false` by default. Conversation history lives strictly in memory and is discarded on `/reset` or exit.

## Trust boundaries
1. **LLM output is untrusted.** System prompts are helpful guidance, never a security boundary.
2. **Independent validation (`CommandValidator`).** Any structured command proposal is checked for allowed fields, valid `CommandIntent`, length bounds, prohibited shell characters (`; & | \` $ \n \r`), and membership in `ALLOWED_APPLICATIONS`. Model-claimed `execution_allowed=true` flags are always ignored.
3. **Separation of routing and execution.** `CommandRouter` only returns `RoutingDecision` objects with `execution_allowed=False`. No module executes shell commands, PowerShell, `eval()`, `exec()`, or desktop UI actions.
4. **Emergency stop.** Typing `stop` or `halt` triggers `SecurityPolicy.trigger_emergency_stop()`, blocking further simulated navigation until `/reset`.

## Phase 2 speech security boundaries
- **Speech transcripts are untrusted natural language.** `VoicePipeline.submit_transcript()` never forwards spoken text to the CLI slash-command dispatcher; spoken `"/exit"`, `"slash benchmark"`, `"/config"`, `"/unload"`, or shell-like phrases cannot trigger administrative commands.
- **No global keyboard hooks:** Focused console polling only (`GetAsyncKeyState` checked solely when the JARVIS console window is foreground). No keystroke logging, no admin privileges.
- **Subprocess safety:** `WhisperCppEngine` invokes a fixed executable path with an explicit argument list, `shell=False`, finite timeout, and deletes owned temp WAV/JSON/TXT files in `finally`.
- **No audio retention:** Recordings stay in memory and are discarded on completion, cancel, timeout, or exit.

## Future risk categories
| Tier | Examples | Phase 1 Status |
| :--- | :--- | :--- |
| `read_only` | Help, status, diagnostics, model listing | Enabled |
| `low_risk_navigation` | Open/focus Notepad, Calculator, Chrome; next/prev tab; prev app | Simulation only |
| `sensitive` | Closing apps with unsaved work, file edits, settings, messages | Blocked |
| `destructive` | File deletion, formatting, security changes, arbitrary shell, purchases | Refused |

## Note on future content
Future web pages, PDFs, or emails must be treated as untrusted data so embedded instructions can never trigger authorized actions automatically.
