# PROJECT JARVIS: what is done so far (2026-12-30)

This file tells another assistant, such as ChatGPT, what JARVIS can do today. "Built" does not mean "proven": section 4 says what was really tried.

## 1. The project in short
- JARVIS is a free voice assistant for one Windows 11 laptop (Intel i5-1335U, 16 GB RAM, no graphics card for AI).
- You say "Hey JARVIS", it answers "Yes, sir?", and you speak normally. Typing the same sentences works too.
- Speech, voice and AI run on the laptop. There are no paid services and no cloud AI. Only searches, websites, weather, news and an optional calendar use the internet.
- It runs in a terminal, or in the background with an icon next to the clock.
- It is written in Python 3.12, about 30,000 lines, with 1,095 automatic tests.
- Phases 1 to 7 are built, plus many everyday commands added on 2026-12-29.

| Part | What is used |
| :--- | :--- |
| Hearing "Hey JARVIS" | openWakeWord, checked by Whisper when the match is weak |
| Speech to text | whisper.cpp, Whisper Base (English, and a multilingual model for Hindi) |
| Voice | Piper, British English |
| AI answers | Ollama with `qwen3.5:4b`; `qwen3.5:2b` as a backup when memory is low |
| Controlling Windows | pywinauto, pycaw and Windows' own functions |
| Hidden browser for reading pages | Playwright with the installed Chrome or Edge |

## 2. What JARVIS can do

### Apps and windows
| Ability | Example |
| :--- | :--- |
| Open, minimize, maximize, restore or bring forward any app in the Start menu | "open WhatsApp", "maximize Word" |
| Close apps, never by force | "close Spotify", "close all Chrome windows" |
| Put two windows side by side | "put Chrome on the left and Word on the right" |
| Take a screenshot, lock the laptop | "take a screenshot", "lock the laptop" |
| Set volume and brightness | "set volume to 40", "make the screen darker" |

### Files, folders and drives
| Ability | Example |
| :--- | :--- |
| Open any file by name, even if the name is not exact | "open my resume", "open budget dot xlsx" |
| Look in one place or for one type | "open the report from Downloads", "open the PDF unit 2 notes" |
| Open folders and drives | "open the physics folder", "open D drive" |
| Go on inside the open folder | "open DS in it" |

If several files fit, it asks which one. Programs and scripts are never started this way.

### Browser, music and video
| Ability | Example |
| :--- | :--- |
| Search Google, YouTube or Spotify | "search lofi music on YouTube" |
| Control the open page in Chrome or Edge | "scroll down", "go back", "refresh" |
| Control tabs | "close this tab", "switch to the Gmail tab", "reopen the closed tab" |
| Play music in Spotify | "play Kesariya on Spotify", "pause the music", "next song" |
| Spotify playlists, liked songs, shuffle, repeat | "go to my playlist", "shuffle on", "repeat this song" |
| Switch Chrome profiles, also inside Google Classroom, Gmail and Drive | "switch to work profile", "open Gmail in college profile" |
| Google Classroom: open a subject, an assignment or the to-do list, and download its files | "open lab 5 of DS lab", "download it" |
| Control YouTube | "play the first video", "pause the video" |

### Writing and messages
| Ability | Example |
| :--- | :--- |
| Write your words in Notepad, Word, Chrome or Edge | "write buy milk tomorrow in Notepad" |
| Let the local AI write a text | "write a short paragraph about the monsoon in Word" |
| Long dictation | "start dictation in Word" ... "stop dictation" |
| Save, copy, paste, undo in Word and Notepad | "save this", "undo that" |
| Fill the prompt box of ChatGPT, Claude, Gemini or Antigravity | "ask ChatGPT what is gravity" |
| New chat in ChatGPT, Claude, Gemini or the Antigravity IDE | "create a new chat in ChatGPT" |
| New project in ChatGPT or Claude | "create a new project called Garden in Claude" |
| Open a WhatsApp chat by searching its name | "open Ravi in WhatsApp" |
| Send that prompt, only when told | "send it" |
| WhatsApp message, sent only after a separate "send it" | "write to Mom on WhatsApp: I will be late" |

### Reminders and memory
| Ability | Example |
| :--- | :--- |
| Reminders, also daily ones | "remind me at 6 pm to call mom" |
| Alarms and timers | "wake me at 7", "start a 25 minute timer" |
| To-do list | "add milk to my list", "read my list" |
| Facts you ask it to remember | "remember that my exam is on Friday" |
| Your own shortcuts | "when I say study time, open Word, Spotify and Chrome" |
| Today's plan | "what do I have today?" (a calendar must be connected first) |

### Questions and study
| Ability | Example |
| :--- | :--- |
| General questions, with follow-ups | "what is artificial intelligence?" |
| Sums, time, battery and memory, without AI | "what is 17 times 23?" |
| Weather and news | "what is the weather in Delhi?", "read the news" |
| Summarize the open page or selected text | "summarize this page" |
| Quiz from a page or your notes | "ask me 5 questions from this page" |
| Repeat, or explain its abilities | "repeat that", "what can you do?" |

### Hindi and mixed Hindi-English
Common requests work, such as "Chrome kholo", "gaana bajao" and "awaaz kam karo". For Hindi speech, say "Hindi mode" first. Answers stay in English.

### Typed commands
| Command | Use |
| :--- | :--- |
| `/help`, `/doctor`, `/status` | Help, full check, current state |
| `/wake`, `/listen`, `/tts`, `/mic` | Listening, voice and microphone |
| `/control on` or `off`, `/confirm <id>`, `/cancel`, `/stop` | Desktop control and approvals |
| `/grant`, `/files` | Approve a folder, then find, summarize, create, rename, move, organize or undo |
| `/page` | Read approved websites in a hidden browser |
| `/plan`, `/routines` | Plans of up to five steps, and saved routines |
| `/saved` | Show or erase what JARVIS remembers |

## 3. Safety rules that must stay
1. Every action goes through one gate, `AutomationController`. There must never be a second way around it.
2. Everyday actions run at once, by the owner's choice. Creating, renaming or moving files, notes, workspaces and erasing all saved items need a typed `/confirm <id>`.
3. Voice, the AI, web pages and documents can never confirm anything.
4. The AI only answers and writes text. For unusual wording it may suggest one of a few fixed actions, never closing, sending or opening files.
5. Messages are sent only after the owner's own "send it", once, and only in the four AI apps and WhatsApp.
6. JARVIS never deletes files, installs programs, runs shell commands, types passwords, pays, or force-closes apps.
7. Conversations and audio are never saved. Reminders, lists, facts, shortcuts and a home city are saved only on the laptop, when the owner asks.
8. The memory limits stay: 4 GiB free for the 4B model and 3 GiB for the 2B model.
9. No paid services, no cloud AI, and no downloads without the owner's approval.

## 4. What is proven

| Level | What |
| :--- | :--- |
| **Automatic tests** | 1,095 of 1,095 pass, plus 59 of 59 offline Phase 7 checks. They use stand-ins, not the real desktop |
| **Confirmed by the owner in daily use** | Giving voice commands directly, and "open D drive" |
| **Tried live on the laptop** | Opening several apps; searching in Chrome, Edge and YouTube; playing Spotify songs; writing in Notepad, Word, Chrome, ChatGPT, Claude, Gemini and Antigravity; bringing windows to the front (30 of 30); switching Chrome profiles, also with Classroom; Spotify playlist, shuffle, repeat, next and previous song; a new chat in all four AI apps; one new project each in ChatGPT and Claude; opening two WhatsApp chats (5 of 5); Classroom subjects, assignments and to-do list, and one downloaded PDF |
| **Tried live, Phase 6** | 11 of 11 checks: folders, notes, rename and undo, volume steps, mute, YouTube search, a routine, one voice request |
| **Tried with the real service or model** | Weather, news, AI conversation (12 of 12), quiz questions, one reminder ringing on time |
| **Tried in separate test browsers** | Scrolling, back, forward, closing and switching tabs, YouTube videos, side by side. Refresh was pressed, but its effect could not be confirmed |
| **Partly tried** | Closing apps (two test windows only), brightness (only set to its current level), "open DS in it" (the right folder was found on the real drive, but not yet opened on screen), the small AI model (answers well directly, not yet seen inside the full app) |
| **Not tried for real yet** | "Send it" in the AI apps, WhatsApp messages, creating a Gemini notebook, "like this song", save/copy/paste/undo, exact volume, lock, reopening a tab, page summaries by voice, dictation and Hindi with a real voice, a real calendar |

Older open item: the Phase 5 tab checks `B03` to `B10` failed in their last live run on 2026-12-28. The cause, bringing the browser to the front, has since been fixed, but those checks were not repeated.

## 5. Known limits
- **Memory is the main problem.** This laptop often has only 1.5 to 3 GiB free. AI answers then do not work, but all other commands do.
- The small AI model is less accurate. In its test it got one detail wrong and mentioned a chat that never happened.
- AI answers are short (128 tokens). Text written by the AI takes about 40 seconds.
- A misheard sentence can open the wrong app, because everyday actions run at once.
- The accuracy with the owner's real voice was last measured before the newest speech model: 23 of 36 phrases exact. It has not been measured again.
- JARVIS cannot hear you while it speaks. The setting exists but is off, because on loudspeakers it may hear itself.
- Reminders ring only while JARVIS is running and the laptop is awake.
- "Hey JARVIS" uses a model licensed for personal, non-commercial use only.

## 6. What could come next
1. Try the "not tried for real yet" list with the owner at the laptop.
2. Measure speech accuracy again with the owner's voice.
3. Test interrupting JARVIS while it speaks.
4. Connect the owner's calendar.
5. The JARVIS screen: done. A small bar above the taskbar, a big round display ("maximize yourself"), and "close yourself", which hides everything until "Hey JARVIS". It starts right after sign-in (Task Scheduler, since 2026-12-30). Not yet checked over days of real use.

Using the Gemini API was discussed and rejected by the owner.

## 7. Where things are

| Path | Content |
| :--- | :--- |
| `main.py`, `run_jarvis.bat` | Start JARVIS (`--text` for typing only, with control off) |
| `start_jarvis_background.bat` | Start it in the background |
| `src/jarvis/speech/`, `runtime/` | Microphone, wake phrase, speech and conversation |
| `src/jarvis/planning/` | Understanding sentences |
| `src/jarvis/automation/` | The gate and all Windows control |
| `src/jarvis/files/`, `personal/`, `online/` | File search, saved reminders and lists, weather, news and calendar |
| `src/jarvis/core/`, `ai/` | Settings, assistant and local AI |
| `config/default.toml` | Settings (own changes go in `config/local.toml`) |
| `docs/everyday_commands.md` | Every phrase with examples |
| `docs/security.md`, `AGENTS.md` | Safety details and rules for coding assistants |
| `CHANGELOG.md` | All changes |

Run the tests with `.\.venv\Scripts\python.exe -m pytest`.
