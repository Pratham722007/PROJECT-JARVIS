# PROJECT JARVIS: handoff summary (2026-12-28)

This file tells another assistant what was done, what is proven, and what is not. Please do not treat "implemented" as "verified".

## Project in short
- A free, local-first Windows 11 assistant in Python 3.12, used from a terminal by typing or push-to-talk.
- CPU-only laptop (Intel i5-1335U, 16 GB RAM). No paid APIs, no cloud inference.
- Local parts: Ollama with `qwen3.5:4b`, whisper.cpp (speech to text), Piper (speech output), pywinauto and pycaw (Windows control), Playwright using the installed Chrome or Edge.
- Built by Antigravity up to an uncommitted Phase 6 draft on commit `e7fcf39`. Claude Code then took over, completed Phase 6 and repaired faults.
- Phase 7 ("Hey JARVIS", background mode) was added after this summary; see [phase_7_report.md](phase_7_report.md). A larger GUI and persistent memory have not been started.

## Safety rules that must stay
1. Live control is off at startup. The user types `/control on`, then `/confirm <number>` for every single action.
2. The number is typed by the user. Voice, the AI model, web pages and documents can never approve anything.
3. There is one approval gate: `AutomationController`. New actions go through `propose` or `propose_task`.
4. A failed, expired or unverified step stops the plan. Nothing is repeated blindly.
5. File access is refused until `/grant`. Nothing is ever deleted or overwritten.
6. The 4 GiB free-memory guard for loading the AI model is never bypassed.
7. No shell execution, no keystrokes sent to other windows, no private titles, addresses or transcripts in reports.

## What Claude Code did

### Completed in Phase 6
The draft could mostly only preview. These now run for real, one approved step at a time:
- Plans such as "Open Chrome and search YouTube for Python tutorials"
- Routines (study, coding, entertainment) from a TOML file
- Files in approved folders: find, create folder or note, rename, move, organize, undo, open
- Opening approved sites in Chrome or Edge, checked against the browser's address bar
- A hidden temporary browser (`/page`) that can open, search, scroll, read and summarize approved sites
- Local AI summaries of documents and pages, with a clearly labelled excerpt when memory is low
- Timers that announce when they finish

### Faults found and fixed
| Fault | Effect |
| :--- | :--- |
| "stop" and "cancel" did not clear every waiting action | Safety |
| Plan numbers looked like `/confirm` numbers | Safety |
| Sensitive folders were checked only at the end of a path | Safety |
| "in that order" was refused as a purchase | The AI never saw the sentence. This was the real cause of the old C04 failure, which had been blamed on the model |
| Volume code did not match the installed pycaw version | Volume and mute never worked |
| Browser address bar was looked up the wrong way (Claude's own code) | Opened pages could not be verified |
| Pauses counted as part of loudness | Quiet speech was rejected as silence |
| Long spoken replies dropped their first sentences | Speech output |
| Test scripts returned success when checks were skipped or blocked | Misleading results |
| Windows refused to bring the browser forward from a terminal | Tab switching. **Fix written, not yet proven live** |

## Evidence

| Check | Latest result |
| :--- | :--- |
| Automated offline tests | 333 of 333 passed; ruff and pip check clean |
| Phase 6 live checks `L01`–`L11` | 11 of 11 passed (over several runs on 2026-12-28) |
| Phase 5 live suite, latest result per check | 37 of 45 passed |
| Browser tabs `B03`–`B10` | **Not passed**: `B03`–`B09` failed and `B10` was blocked in the last run |
| AI conversation on local Qwen | 12 of 12 (9 of 12 before the fix) |
| Hidden browser on live Wikipedia | 7 of 7 |
| Speech recognition with JARVIS's own synthetic voice | 9 to 11 of 12, varies per run |

Some passes were recorded before later fixes. The offline tests cover the final code; not every live check was repeated on it.

## Still open
1. **Repeat `B03`–`B10`.** They failed because Windows kept the terminal in front. The likely cause is the Windows focus lock, which is at its maximum on this laptop. The fix is covered by offline tests only.
2. Short spoken words can be misheard ("Stop" as "Stock"). Typing `stop` is reliable.
3. The last measured real-voice accuracy was 23 of 36 exact phrases, before the latest fixes. It has not been measured again.

## Known limits
- Fixed phrases and templates, at most five steps. JARVIS does not invent plans.
- No deleting, closing apps or tabs, typing into apps, or media playback control.
- Approved sites only: YouTube, Google, Wikipedia, GitHub, Ollama documentation.
- AI answers stop at 128 tokens, and conversation history lasts only for the session.

## Where to look
- `docs/phase_6_report.md`: current status and evidence
- `CHANGELOG.md`: list of changes
- `AGENTS.md`: rules for coding assistants
- `docs/security.md`: safety boundaries

## Suggested next step
Finish `B03`–`B10`, then measure real-voice accuracy again. Start Phase 7 only after the owner has reviewed this evidence.
