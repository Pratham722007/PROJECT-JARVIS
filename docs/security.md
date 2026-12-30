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

## Phase 5 supervised Windows automation boundaries
- **Cold start defaults to simulation:** `AutomationController` always initializes with `armed = False`, ignoring persisted config, CLI flags, voice text, and LLM output. Persisted `config/default.toml` remains `enabled = false`, `dry_run = true`, `allow_shell = false`.
- **Session opt-in + single-use typed confirmation:** Live execution requires typed `/control on` for the current interactive session followed by typed `/confirm <id>` matching the exact numeric ID of the single immutable pending `ActionPlan` (`15 s` expiry, consumed under `_exec_lock`, zero blind retries). `/simulate` never dispatches even when armed.
- **Target & identity verification:** Window operations recheck `HWND`, `PID`, and process `create_time` (preventing handle reuse); audio operations bind `endpoint_id` and abort on external volume changes; browser tab actions inspect `Tab`/`TabItem` chrome controls only (never URLs, page content, cookies, history, or CDP ports).
- **Privacy & allowlist (widened on 2026-12-29, see Phase 7 below):** In Phase 5, approved apps were strictly `notepad`, `calculator`, `chrome`, `edge`, and `spotify`, resolved from fixed OS/vendor paths (`shell=False`). Window titles are read in memory only to identify `ApplicationFrameHost.exe`-hosted Calculator and never stored or logged.
- **Explicit refusals (Phase 5; apps and the tab in front can be closed since 2026-12-29, see Phase 7):** Closing tabs, force-quitting processes, deleting files, typing credentials, PowerShell/CMD execution, chained requests outside the fixed Phase 6 plan templates, and spoken `"confirm <digits>"` are refused. `show_desktop` and `reopen_closed_tab` are honestly gated `UNSUPPORTED` (simulation-only).
- **Immediate disarm:** `/control off`, `/stop`, `/forget`, `/new`, `/reset`, and `/exit` disarm live control and invalidate pending plans. `/cancel` discards the pending plan.

## Phase 6 boundaries
- **One gate:** every file change, app launch, folder or page opening is a separate `/confirm <id>` in the same controller. A failed, unverified or expired step stops the plan; finished steps are never repeated.
- **Files:** nothing is reachable until `/grant`. Changes need the `write` scope, never overwrite and never delete. Hidden, system and credential folders are refused at every level. Grants end with the session and on `/stop`.
- **Web:** only registered HTTPS sites can be opened, with one URL argument and no shell. After opening a page in Chrome or Edge, JARVIS reads that window's address bar once, in memory, to check the site; it is not logged or shown. `/page` uses a hidden temporary profile without your cookies or logins, blocks form posts and leaves if redirected to another site.
- **Untrusted text:** pages and documents are data. Summaries run with no tools and cannot start an action.
- **Routines:** each step is validated against a fixed list; the preview shows the real effect even if the file's description says otherwise.

## Phase 7 boundaries (hands-free and background)
- **Listening is opt-in.** The microphone opens only after `/wake on`, `--wake`, `--background`, the owner's own `[wake_word] enabled = true`, or the sign-in task (or Startup shortcut) they add. The tray icon shows it. Mute and pause really close the device.
- **What is turned into text:** speech after a clear "Hey JARVIS", follow-ups, and since 2026-12-29 also short speech that weakly resembles the phrase, to check it. This happens on the laptop, is limited to six refused checks a minute before a stronger match is needed, and other speech is dropped without being shown, logged or stored.
- **Speech can ask or cancel, never approve.** Where a confirmation is needed, `/confirm <id>` must be typed in the terminal or the JARVIS window, which use the same `AutomationController`. The window fills in nothing, extends no expiry and cannot be reached from a network.
- **Live control** starts on in the real app since 2026-12-29, by the owner's choice (`[startup]` in `config/default.toml`), and everyday actions run without `/confirm`: approved apps, tabs, volume, approved websites and approved folders. They use the same single gate, checks and verification; only the typing is skipped.
- **What this exposes:** anyone near the laptop, or a video that says "Hey JARVIS", can trigger everyday actions, and a misheard command runs at once. Creating, renaming or moving files, opening workspaces and opening notes still need a typed `/confirm <id>`. Nothing can delete files, run a shell or buy anything. Messages can be sent only in four AI apps and WhatsApp, see below.
- **All installed apps and writing (owner's request, 2026-12-29):** every Start menu app can be opened, focused, minimized, maximized or restored, started by the ID Windows lists for it, never by a command line. JARVIS can type the owner's words only into Notepad, Word, Chrome, Edge, YouTube, Spotify, ChatGPT, Claude, Antigravity and Gemini. It checks the right window is in front between pieces of text, never saves, and refuses short requests that mention a password or similar secret. (Since later that day it saves in Word and Notepad when told "save this", see below.) This is a word check, not a guarantee: do not dictate passwords.
- **Sending (owner's request, 2026-12-29):** "send it" presses Enter once in the prompt box of ChatGPT, Claude, Antigravity or Gemini, and nowhere else. It goes through the same gate as `send_prompt`. Nothing is sent if the box holds other text than expected, the text could not be read back, another window is in front, or the sentence is a question, a negation or about the owner's own plans. It is never repeated, and the local model cannot ask for it.
- **What sending exposes:** the text goes to that app's online service and cannot be taken back. A misheard "send it" can send a draft that is in the AI app in front. In Antigravity a sent prompt can start changes in a project, under Antigravity's own settings.
- **Closing apps (owner decision, 2026-12-29):** `close_application` runs without `/confirm`. It sends the normal close request once to windows bound to the plan and never ends a process. Several windows need the word "all" or "this window". Terminal windows, the Windows desktop and JARVIS's own process are refused, and the local AI cannot suggest closing. A misheard command can still close an app that does not ask to save.
- **Longer listening (2026-12-29):** after an answer JARVIS listens for 60 seconds instead of 20, so talk in the room or a video can be taken as a request for longer. It ends earlier after two unclear or overlong sounds in a row.
- **Added exposure:** a misheard sentence can put wrong words in one of those apps, or open the wrong app. Searches go to Google, YouTube or Spotify, like typing them there.
- **AI suggestions:** for unusual wording the local model may suggest one of the same fixed actions. It is dropped unless the app and the words are in the owner's sentence.
- **Turning it off:** locking, sleep, "stop", the tray stop, Ctrl+Alt+J, `/control off` and exit. Unlocking turns it back on only if it was on through the owner's start-up setting. After a stop it stays off until `/control on` is typed.
- **More everyday actions (owner's request, 2026-12-29):** page and tab control, exact volume, brightness, window layout, screenshots, locking, save/copy/paste/undo, reminders and lists, and WhatsApp messages run without `/confirm`, through the same gate. They act on the window in front or on a named app, press no key into a window that is not in front, and refuse questions and negations. The local AI cannot trigger any of them.
- **Saved personal text:** only reminders, list items, facts, shortcuts and a city that the owner dictates, in plain text in the git-ignored `data/personal.json`. Conversations and audio are still never saved. Facts that mention passwords, codes or card and account numbers are refused by a word check. Erasing everything (`erase_personal`) is not an everyday action and needs a typed `/confirm`.
- **Your profile:** `data/profile.toml` is plain text, ignored by Git, and only read by the real app. A short part goes to the local AI on this laptop; the other local AI jobs (page summaries, quizzes, choosing an app) never get it, and texts it writes get only the name. The city is sent to the weather service when no other city is named. The profile can never start or confirm an action.
- **WhatsApp:** a message is typed only into a chat whose header shows exactly the spoken name. Sending is always a separate "send it" within 5 minutes, and only if the box still holds exactly that text. A sent message cannot be taken back. Not yet tried in the real app.
- **Inside apps (owner's request, 2026-12-30):** `switch_profile`, `open_chat`, `new_chat` and `new_project` run without `/confirm`, through the same gate. They press only buttons with fixed names, refuse questions and negations, and the local AI cannot trigger them. A Chrome profile is started by its folder, found from an account in the private profile file; only fixed Google, YouTube and GitHub addresses can be opened in it, plus a Google search. Passwords and sign-ins are never touched.
- **Google Classroom (owner's request, 2026-12-30):** `open_classroom` and `download_file` run without `/confirm`, through the same gate. JARVIS follows only Classroom's own links and unfolds entries of the classwork page. It never presses "Turn in", "Mark as done", "Add or create" or a comment button. A download needs the owner's words and uses only a Google Drive or Docs address built from the file's ID. Programs and scripts are refused by name, and nothing is opened after the download. Names of subjects and files are never logged.
- **What downloading exposes:** a file from a teacher or classmate can still be harmful. Chrome's own checks apply; look before you open it.
- **What this exposes:** a misheard name can open the wrong WhatsApp chat, which can mark its messages as read. Nothing is written there. A near spelling is accepted only for opening; a message still needs the exact chat. A new project is created in your account with that app and must be deleted there by hand.
- **Internet lookups (`[online]`):** HTTPS only, to Open-Meteo, Google News and, if set, the owner's calendar at Google or Outlook. Only the place or topic is sent, without cookies or personal details. Redirects to other sites are refused. Turn off with `enabled = false`.
- **Calendar address:** it works like a password. Keep it in `config/local.toml`. `/config` hides it, and it is never logged or read out.
- **Clipboard:** "copy that" and "paste it" use it, and "paste it" can paste a password you copied earlier. JARVIS never reads the clipboard's content itself.
- **Screenshots** hold whatever is on the screen. They stay in the git-ignored `data/screenshots` until the owner deletes them.
- **Dictation:** until "stop dictation", what is heard is typed into the one chosen app, so a video in the room can be typed too. It ends by itself after 30 quiet seconds.
- **Opening files by name (owner's request, 2026-12-29):** "open <file, folder or drive>" runs without `/confirm` through the same gate (`open_file`, `open_folder`) and needs no `/grant`. It covers all local drives. Only names are read, kept in memory for about two minutes, and never logged. File contents are not read.
- **What it never opens:** hidden and system items, `AppData`, Windows and program folders, and known key or password files such as `.env` are not found. Programs, installers and shortcuts are not started, and scripts are shown in Notepad. A document can still contain harmful content, as with a double-click, so be careful with downloads you do not trust. Several matches are asked about, and the local AI cannot open files.
- **To confirm everything again:** set `run_everyday_actions = false` under `[startup]` in `config/local.toml`. `main.py --text` starts once with microphone, speech and control off.
- **Late results are dropped.** Each request has a number; cancelling, muting or locking raises it, and older work can no longer speak or act.
- **Audio** stays in short memory buffers. Only a detected request reaches Whisper, through a private temporary file that is deleted at once. No recording or transcript is kept or logged.
- **Ollama** may be started by JARVIS, only for an AI question, only on this computer (loopback) and with its cloud features off. That copy ends with JARVIS. An Ollama that was already running is never closed.
- **Ctrl+Alt+J** is a single registered shortcut, not a keyboard hook.
- **Models** are checked against recorded checksums before loading and are never downloaded by JARVIS.

## Future risk categories
| Tier | Examples | Phase 1 Status |
| :--- | :--- | :--- |
| `read_only` | Help, status, diagnostics, model listing | Enabled |
| `low_risk_navigation` | Open/focus Notepad, Calculator, Chrome; next/prev tab; prev app | Simulation only |
| `sensitive` | File edits, settings, messages | Blocked |
| `destructive` | File deletion, formatting, security changes, arbitrary shell, purchases | Refused |

## Note on future content
Future web pages, PDFs, or emails must be treated as untrusted data so embedded instructions can never trigger authorized actions automatically.
