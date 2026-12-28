# Phase 5 Report — Controlled, Verifiable Windows Desktop Automation

**Date:** 2026-12-28
**Repository:** `PROJECT-JARVIS` (branch `main`, uncommitted working tree alongside Phase 4 edits)
**Budget:** ₹0 (100% free, local, offline-first)

## Executive summary

Phase 5 adds a narrow, policy-controlled Windows automation package (`src/jarvis/automation/`) inside the existing CLI while preserving Phases 1–4 intact. Cold startup **always** defaults to simulation (`armed = False`), regardless of configuration, CLI flags, model output, or voice transcripts. Mutating live actions require:

1. An explicit, trusted, typed `/control on` for the current interactive session only.
2. A single immutable preview plan bound to a numeric ID (`15 s` expiry) and verified target identity (`HWND`, `PID`, process `create_time`, or Windows Core Audio `endpoint_id`).
3. A separate typed `/confirm <id>` consumed at most once under an execution lock (zero blind retries).

No real desktop actions, microphone recordings, speaker playback, or volume changes were executed during automated implementation, testing, imports, startup, or diagnostics.

## Phase 5 verdict matrix

| # | Area | Verdict | Evidence / notes |
| :--- | :--- | :--- | :--- |
| 1 | Cold-start simulation default & narrow policy gate | **PASS** | `AutomationController` boots `armed = False`; `config/default.toml` keeps `enabled = false`, `dry_run = true`, `allow_shell = false`; voice/model text cannot arm. |
| 2 | Deterministic routing, refusals & zero-LLM isolation | **PASS** | 27-case post-ASR/typed matrix + utility isolation (`17 × 23 = 391`, `divided by 17 = 23` with zero LLM calls) verified in `tests/test_automation.py`. |
| 3 | Single-use `/confirm <id>` lifecycle & stale-target guards | **PASS** | Tested wrong ID, replay, expiry (`FakeClock`), concurrent threads, `/control off`, `/cancel`, `/forget`, PID reuse, duplicate windows, focus failure. |
| 4 | Offline test suite, lint, dependencies & diagnostics | **PASS** | `pytest`: **195 passed**; `ruff`: clean (`0` errors); `pip check`: clean; `verify_phase5.py --mode simulate`: exit `0`; `main.py --doctor`: exit `0` (`4.19 GiB` free, `MONITOR`). |
| 5 | Live Windows app launch / focus / window state | **NOT TESTED** | Pending user-initiated supervised session (`--mode live-apps`). |
| 6 | Live browser tab operations (`a.html` / `b.html` / `c.html`) | **NOT TESTED** | Pending user-initiated supervised session (`--mode live-tabs`). |
| 7 | Live Windows Core Audio volume / mute (`pycaw`) | **NOT TESTED** | Pending user-initiated supervised session (`--mode live-audio`). |
| 8 | Voice-originated preview + typed `/confirm <id>` | **NOT TESTED** | Pending user-initiated supervised session (`--mode voice-preview`). |
| 9 | `show_desktop` & `reopen_closed_tab` live execution | **PARTIAL** | Deliberately gated as `UNSUPPORTED` (simulation-only) because one-way state / history restoration cannot be safely verified without surprising side effects. |

## Support matrix (app × operation × verification method)

| Target / Subsystem | Supported operations | Verification method | Status |
| :--- | :--- | :--- | :--- |
| `notepad` (Notepad) | `open`, `focus`, `minimize`, `maximize`, `restore` | `HWND` / `PID` / `create_time` + `GetForegroundWindow` / `IsIconic` / `IsZoomed` | Offline tested; live pending |
| `calculator` (Calculator) | `open`, `focus`, `minimize`, `maximize`, `restore` | `ApplicationFrameHost.exe` title check in memory only + Win32 state readback | Offline tested; live pending |
| `chrome` (Google Chrome) | App ops + `next_tab`, `previous_tab`, `select_tab`, `new_tab` | `pywinauto` UIA `Tab` / `TabItem` selection & tab-count readback (no URL/page/CDP access) | Offline tested; live pending |
| `edge` (Microsoft Edge) | App ops + `next_tab`, `previous_tab`, `select_tab`, `new_tab` | `pywinauto` UIA `Tab` / `TabItem` selection & tab-count readback | Offline tested; live pending |
| `spotify` (Spotify) | `open`, `focus`, `minimize`, `maximize`, `restore` | `HWND` / `PID` / `create_time` + Win32 readback | Offline tested; live pending |
| Browser (any) | `reopen_closed_tab` | N/A — gated to protect history/closed windows | `UNSUPPORTED` (simulation-only) |
| Windows shell | `show_desktop` | N/A — toggle state unreliable without side effects | `UNSUPPORTED` (simulation-only) |
| Default playback endpoint | `volume_up` / `volume_down` (±5%, clamped `0–100`), `mute`, `unmute` | `pycaw` endpoint ID binding, external-change abort, scalar/mute readback (±2%) | Offline tested; live pending |
| Local battery | `battery_status` (read-only, zero LLM) | `psutil.sensors_battery()` | Verified live (`52%`, on battery) |

## Exact approval & safety flow

- `/control status` — inspect mode, pinned browser, pending plan, expiry, and volume step.
- `/control on` — typed opt-in for this interactive session only.
- `/control off` — immediately disarm, bump session generation, clear pending plans.
- `/control apps` — list approved locally installed app aliases (no private paths exposed).
- `/control target <chrome|edge|clear>` — pin or clear a single browser window for tab actions.
- `/simulate <cmd>` — guaranteed preview with zero side effects even while armed.
- `/confirm <id>` — single-use numeric approval (rejects extra args, non-digits, wrong/expired/replayed/concurrent IDs).
- `/cancel`, `/stop`, `/forget`, `/new`, `/reset`, `/exit` — invalidate pending actions (and disarm on `/stop`, `/forget`, `/new`, `/reset`, `/exit`).

### Privacy guarantees
- Window titles are inspected solely in memory to identify `ApplicationFrameHost.exe`-hosted Calculator and are never stored, printed, or logged.
- Browser tab inspection touches `Tab` / `TabItem` chrome controls only — never page text, URLs, cookies, history, clipboard contents, or CDP debugging ports.
- `RealWindowsAdapter.open_app()` resolves approved executables from fixed OS/vendor paths (`shell=False`, never relative to CWD).
- Voice transcripts and LLM outputs can never invoke `/control`, `/confirm`, or any slash command.
- Out of scope / refused: closing apps or tabs, quitting processes, file edits/deletions, arbitrary typing/credentials, PowerShell/CMD execution, chained multi-action commands, spoken `"confirm <digits>"`, JARVIS voice-vs-system volume ambiguity.

## Installed Phase 5 dependencies (`.venv/`)

| Package | Version | License (metadata) | Purpose |
| :--- | :--- | :--- | :--- |
| `pywinauto` | `0.6.9` | BSD-3-Clause | UIA browser `Tab`/`TabItem` inspection & selection |
| `pycaw` | `20260927` | MIT (upstream; omitted in wheel metadata) | Windows Core Audio endpoint volume & mute read/write |
| `comtypes` | `1.5.1` | MIT (upstream; omitted in wheel metadata) | COM bindings required by `pycaw` |
| `pywin32` | `312` | PSF | Win32 support for `pywinauto` |
| `six` | `1.17.0` | MIT | Dependency of `pywinauto` |

## Defects caught and fixed during verification

1. **Startup lazy-import regression (`src/jarvis/speech/tts/piper.py`):** `is_piper_installed()` previously ran `import piper`, causing `test_cli_does_not_import_piper_on_startup` to fail and emit a deprecation warning. Replaced with `importlib.util.find_spec("piper_tts") / find_spec("piper")`.
2. **Stale window-state metadata on dispatch (`src/jarvis/automation/controller.py`):** `_dispatch_plan()` previously constructed a fresh `WindowIdentity` with default `window_state="normal"`, hiding `already minimized` states. Now refreshes the live matching `WindowIdentity` from `list_windows()` after identity verification.
3. **Previous-app tracking (`src/jarvis/automation/controller.py`):** `focus_application` previously overwrote `_previous_app` with the *newly focused* window instead of the *prior* foreground approved window. Fixed to record `expected_foreground_hwnd`'s matching approved window when distinct from the target.
4. **Ruff formatting:** Wrapped 11 `E501` lines across `catalog.py`, `controller.py`, and `router.py`.

## Rollback

To remove Phase 5 live control behavior without affecting Phases 1–4:
- Simply leave `/control off` (default on every startup) — all commands stay simulation-only.
- To uninstall Phase 5 packages from `.venv/`:
  ```powershell
  .\.venv\Scripts\python.exe -m pip uninstall -y pywinauto pycaw comtypes pywin32 six
  ```

## Supervised live verification instructions (user-initiated)

Prepare only harmless windows before running:
- **Apps:** Calculator and an empty scratch Notepad window.
- **Tabs:** One disposable Chrome or Edge window containing only the 3 local offline fixture tabs from `scripts/fixtures/tabs/`: `a.html`, `b.html`, `c.html`.
- **Audio:** Optional ±5% volume test (restores starting percentage).

Run guides:
```powershell
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode live-apps
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode live-tabs
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode live-audio
.\.venv\Scripts\python.exe scripts\verify_phase5.py --mode voice-preview
```

Quick interactive sequence inside `.\run_jarvis.bat`:
1. `Open Calculator` (confirm `[SIMULATION]` default; nothing opens).
2. `/control on`
3. `Open Calculator` → inspect preview & numeric ID → `/confirm <id>` (Calculator opens/focuses).
4. `Minimize Calculator` → `/confirm <id>` → `Restore Calculator` → `/confirm <id>`.
5. `/control target chrome` (with only the A/B/C fixture window open) → `Next tab please` → `/confirm <id>`.
6. `Next step please` and `How do I switch tabs?` (neither operates the browser).
7. `/control off` (returns immediately to simulation).

## Next steps (not started)

Stop at Phase 5. Do not begin Phase 6 web automation, wake word, persistent memory, GUI, or background startup until live supervised Phase 5 verification completes.
