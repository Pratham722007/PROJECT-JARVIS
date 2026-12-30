<div align="center">

<img src="docs/images/jarvis_display.png" alt="The JARVIS display with a glowing ring and the words: Say Hey JARVIS" width="520">

# JARVIS

**A free, local-first voice assistant for Windows 11.**
Say "Hey JARVIS" and control your apps, browser, music, files and college work by voice.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Windows 11](https://img.shields.io/badge/Windows-11-0078D4)
![Local AI](https://img.shields.io/badge/AI-runs%20locally-14b8a6)
![Cost](https://img.shields.io/badge/cost-%E2%82%B90-22c55e)
![Tests](https://img.shields.io/badge/tests-1%2C095%20passing-22c55e)

[What it can do](#what-it-can-do) · [How it works](#how-it-works) · [Architecture](#architecture) · [Tech stack](#tech-stack) · [Set-up](#set-up) · [Safety](#safety-and-privacy) · [Limits](#known-limits)

</div>

---

## Overview

JARVIS runs in the background and waits for its name. Speech recognition, language understanding, the AI model and the voice all run **on the laptop itself**, without a graphics card, a subscription or a cloud AI.

| | |
| :--- | :--- |
| **Hands-free** | "Hey JARVIS", then keep talking for 60 seconds without repeating it |
| **Private** | Recordings and conversations are never saved |
| **Fast for commands** | Fixed rules understand everyday commands, so no AI model is needed for them |
| **Careful** | One gate checks every action, and the AI can never act on its own |
| **Light** | About 1 % of the processor while waiting |
| **Free** | ₹0: local models and free tools only |

<div align="center">
<img src="docs/images/jarvis_bar.png" alt="The small JARVIS bar while listening" width="420">
<br><sub>The small bar above the taskbar. Both pictures are drawn by JARVIS itself, with example values.</sub>
</div>

## What it can do

| Area | Say |
| :--- | :--- |
| **Apps and windows** | "open Notepad" · "maximize Word" · "put Chrome on the left and Word on the right" |
| **Web and tabs** | "search exam dates on Google" · "scroll down" · "switch to the Gmail tab" |
| **YouTube and Spotify** | "play the first video" · "play Kesariya on Spotify" · "next song" · "shuffle on" |
| **Writing** | "write buy milk in Notepad" · "start dictation in Word" |
| **Google Classroom** | "open machine learning classroom" · "open lab 5 of DS lab" · "download it" |
| **Chrome profiles** | "switch to work profile" |
| **AI apps** | "create a new chat in ChatGPT" · "ask Claude what is gravity" · "send it" |
| **WhatsApp** | "open Ravi in WhatsApp" · "write to Mom on WhatsApp: I will be late" · "send it" |
| **Files** | "open my resume" · "open D drive" · "open the report from Downloads" |
| **Reminders and lists** | "remind me at 6 pm to call mom" · "add milk to my shopping list" |
| **Looking things up** | "what is the weather in Delhi?" · "read the news" · "summarize this page" |
| **The laptop** | "set volume to 40" · "brightness 70" · "take a screenshot" · "lock the laptop" |
| **Hindi** | "Hindi mode", then "Chrome kholo" or "awaaz kam karo" |
| **JARVIS itself** | "maximize yourself" · "minimize yourself" · "close yourself" |

Every phrase with examples: [docs/everyday_commands.md](docs/everyday_commands.md). Some of these were tested only with stand-ins so far, see [What is tested](#what-is-tested).

## How it works

What happens between "Hey JARVIS, open Notepad" and the spoken answer:

```mermaid
sequenceDiagram
    actor You
    participant Ears as Wake phrase and VAD
    participant STT as Whisper
    participant Brain as Router and rules
    participant Gate as AutomationController
    participant Win as Windows
    participant Voice as Piper voice

    You->>Ears: "Hey JARVIS, open Notepad"
    Note over Ears: Small models only. Whisper and the AI are not running yet
    Ears->>STT: Your sentence, held in memory
    STT->>Brain: "Hey JARVIS, open Notepad"
    Note over Brain: Must start with "Hey JARVIS", otherwise dropped
    Brain->>Gate: Proposed action: open_application
    Note over Gate: Allowed? Control on? Right window?
    Gate->>Win: Run it once
    Win-->>Gate: Look again: is Notepad in front?
    Gate-->>Voice: Verified result
    Voice-->>You: Says what was done
    Note over You,Ears: Listens 60 seconds for a follow-up
```

1. **Listen.** One microphone stream is cut into 80 ms pieces. Small openWakeWord models look for "Hey JARVIS" at three speaking speeds. A weak match is confirmed by Whisper before JARVIS reacts.
2. **Find the end of the sentence.** Silero VAD waits for 0.8 seconds of silence.
3. **Turn speech into text.** whisper.cpp runs as a short separate process, so its memory is free again afterwards.
4. **Understand.** Fixed rules come first. The local AI is asked only when they do not fit.
5. **Check.** Every action goes through one gate, `AutomationController`.
6. **Act and verify.** Windows is checked afterwards. JARVIS says so when it could not verify the result.
7. **Answer.** Piper speaks the answer, and JARVIS listens for a follow-up.

### How a sentence is understood

The first step that fits wins:

```mermaid
flowchart TD
    A([Spoken or typed sentence]) --> B{Stop or cancel?}
    B -- yes --> B1[Drop all waiting work]
    B -- no --> C{Known request?<br/>reminders, pages, Classroom,<br/>WhatsApp, Spotify}
    C -- no --> D{App, writing, music<br/>or search?}
    D -- no --> E{Plan, file task<br/>or routine?}
    E -- no --> F{Name of a file<br/>or folder?}
    F -- no --> G{Can the local AI match it<br/>to a fixed action?}
    G -- no --> H[Time and sums by fixed rules,<br/>other questions by the local AI]
    C -- yes --> Z[[AutomationController]]
    D -- yes --> Z
    E -- yes --> Z
    F -- yes --> Z
    G -- "yes, and the check passes" --> Z
    Z --> R([Spoken answer])
    H --> R
    B1 --> R
```

The AI may only suggest one of the same fixed actions. The suggestion is dropped unless the app and the words are in your sentence.

### Working states

```mermaid
stateDiagram-v2
    [*] --> STANDBY
    STANDBY --> WAKE_DETECTED: Hey JARVIS
    WAKE_DETECTED --> LISTENING
    LISTENING --> TRANSCRIBING: you stop talking
    TRANSCRIBING --> ROUTING
    ROUTING --> THINKING
    THINKING --> SPEAKING
    SPEAKING --> FOLLOW_UP
    FOLLOW_UP --> TRANSCRIBING: next request
    FOLLOW_UP --> STANDBY: 60 s of silence
```

Further states exist for a typed confirmation, a paused or muted microphone, and errors ([state.py](src/jarvis/runtime/state.py)).

## Architecture

```mermaid
flowchart TB
    subgraph UI["Interfaces"]
        BG["Background mode<br/>bar, display, tray icon"]
        CLI["Terminal"]
    end
    subgraph Speech["Speech"]
        WAKE["Wake phrase<br/>openWakeWord"]
        VAD["Speech start and end<br/>Silero VAD"]
        STT["Speech to text<br/>whisper.cpp"]
        TTS["Voice<br/>Piper"]
    end
    subgraph Core["Understanding"]
        RT["VoiceRuntime<br/>one request at a time"]
        ROUTE["CommandRouter<br/>and planning rules"]
        AST["JarvisAssistant"]
    end
    subgraph Safe["Safety"]
        GATE["AutomationController<br/>the only gate"]
        GUARD["InferenceGuard<br/>memory limits"]
    end
    subgraph Act["Actions"]
        WIN["Windows, apps, volume"]
        WEB["Chrome, Edge, Classroom"]
        APPS["Spotify, WhatsApp, AI apps"]
        FILES["Files and folders"]
    end
    AI["Ollama on this laptop<br/>Qwen 3.5"]
    NET["Weather, news, calendar<br/>fixed HTTPS hosts"]

    BG --> RT
    CLI --> ROUTE
    WAKE --> VAD --> STT --> RT
    RT --> ROUTE
    ROUTE --> GATE
    ROUTE --> AST --> GUARD --> AI
    ROUTE --> NET
    GATE --> WIN & WEB & APPS & FILES
    RT --> TTS
```

**Design rules**
- **One gate.** There is no second way to run an action.
- **Rules before AI.** Common commands work even when there is too little memory for the model.
- **Late results are dropped.** Requests are numbered, so a cancelled one cannot act later.
- **Replaceable parts.** Adapters have interfaces with offline stand-ins for tests.

### Project structure

```text
PROJECT-JARVIS/
├── main.py                       Start (terminal, background, diagnostics)
├── run_jarvis.bat                Start in a terminal
├── start_jarvis_background.bat   Start in the background
├── config/                       Settings and made-up example files
├── src/jarvis/
│   ├── core/          Settings, logging, the assistant
│   ├── speech/        Microphone, wake phrase, VAD, Whisper; tts/ is the Piper voice
│   ├── runtime/       Hands-free loop, states, start at sign-in
│   ├── commands/      Command router and validator
│   ├── planning/      Understanding sentences, multi-step plans, Hindi
│   ├── automation/    The gate, and control of Windows, browsers and apps
│   ├── security/      Risk levels and policy
│   ├── ai/            Local Ollama client and prompts
│   ├── files/         Finding files, folders with permission
│   ├── browser/       Approved sites, hidden page reader
│   ├── personal/      Private profile, reminders, lists
│   ├── online/        Weather, news, calendar
│   ├── skills/        Summaries and quizzes
│   ├── routines/      Your own routines (TOML)
│   ├── memory/        Conversation memory for the session only
│   ├── diagnostics/   Health check, memory guard
│   └── interfaces/    Terminal, bar and display, tray icon, typed window
├── tests/                        Offline tests
├── scripts/                      Set-up, checks and measurements
└── docs/                         Guides and phase reports
```

About 33,000 lines of source code and 10,000 lines of tests.

## Tech stack

| Part | Technology | Why |
| :--- | :--- | :--- |
| Language | Python 3.12 | Good Windows and AI support |
| Wake phrase | openWakeWord `hey_jarvis` on ONNX Runtime | Small enough to listen all day |
| Speech start and end | Silero VAD | Ignores steady room noise |
| Speech to text | whisper.cpp with Whisper Base (English, and multilingual for Hindi) | Fast without a graphics card |
| Local AI | Ollama with `qwen3.5:4b`; `qwen3.5:2b-q4_K_M` when memory is short | Runs on 16 GB RAM |
| Voice | Piper, British English voice | Natural and offline |
| Windows control | pywin32, pywinauto and comtypes (UI Automation) | Presses real buttons by name, not by position |
| Volume | pycaw | Windows Core Audio |
| Bar and display | Win32 windows and GDI+ | No heavy interface framework |
| Page reading | Playwright, hidden and temporary browser | Reads approved sites separately from yours |
| PDF text | pypdf | Local summaries |
| Audio, resources | sounddevice, NumPy, psutil | Microphone and memory checks |
| Quality | pytest, Ruff | Offline tests and style checks |

Exact versions and licences: [docs/dependencies.md](docs/dependencies.md).

## Set-up

**You need:** Windows 11 (64-bit), Python 3.12, [Ollama](https://ollama.com/download), a microphone, 16 GB RAM recommended, and about 8 GB of free disk space.

**1. Get the code and create the environment**
```powershell
git clone https://github.com/Pratham722007/PROJECT-JARVIS.git
```
```powershell
cd PROJECT-JARVIS
```
```powershell
.\scripts\setup.ps1
```

If Windows blocks the script, allow it for this one run only:
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

**2. Install the voice, desktop control and page features**
```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[voice,tts,automation,skills,browser]"
```

**3. Download the AI models**
```powershell
ollama pull qwen3.5:4b
```
```powershell
ollama pull qwen3.5:2b-q4_K_M
```

**4. Put the speech files in place.** They are not in Git, and JARVIS never downloads them by itself.

| File | From | Put it in |
| :--- | :--- | :--- |
| whisper.cpp for Windows (`whisper-bin-x64.zip`, unpacked) | [whisper.cpp releases](https://github.com/ggml-org/whisper.cpp/releases) | `tools/whisper/` |
| `ggml-base.en.bin`, and `ggml-base.bin` for Hindi | [ggerganov/whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp) | `models/whisper/` |
| `hey_jarvis_v0.1.onnx`, `melspectrogram.onnx`, `embedding_model.onnx`, `silero_vad.onnx` | [openWakeWord v0.5.1](https://github.com/dscripka/openWakeWord/releases/tag/v0.5.1) | `models/wake/` |
| `en_GB-jarvis-high.onnx` and its `.json` | [piper-jarvis-high](https://huggingface.co/vishalrao8/piper-jarvis-high) | `models/piper/jarvis_gb_high/` |

**5. Check that everything is ready**
```powershell
.\.venv\Scripts\python.exe main.py --doctor
```

**6. Start JARVIS**
```powershell
.\start_jarvis_background.bat
```
The small bar appears above the taskbar. Say **"Hey JARVIS"**.

> [!NOTE]
> With the supplied settings, JARVIS starts listening with desktop control **on**. To try it first with typing only and control off, run `.\.venv\Scripts\python.exe main.py --text`.

### Make it yours

| File (never in Git) | For |
| :--- | :--- |
| `data/profile.toml` | Your name, Chrome profiles and WhatsApp chats. Start from [config/profile.example.toml](config/profile.example.toml) |
| `config/local.toml` | Your own settings. They replace those in [config/default.toml](config/default.toml) |
| `config/local_routines.toml` | Your routines. Start from [config/routines.example.toml](config/routines.example.toml) |

Start with Windows: right-click the tray icon and choose **Start with Windows**. It adds one sign-in task with your normal rights.

### Useful commands

| Goal | Command |
| :--- | :--- |
| See what a sentence would do, without doing it | `.\.venv\Scripts\python.exe main.py --simulate "Switch to Chrome"` |
| Ask one question by typing | `.\.venv\Scripts\python.exe main.py --ask "What is gravity?"` |
| Run all tests | `.\.venv\Scripts\python.exe -m pytest` |
| Check the style | `.\.venv\Scripts\python.exe -m ruff check src tests scripts main.py` |
| Offline check of the voice features | `.\.venv\Scripts\python.exe scripts\verify_phase7.py` |

## Safety and privacy

| Level | Examples | What it needs |
| :--- | :--- | :--- |
| **Everyday action** | Open an app, play a song, write text | Your request |
| **Sending** | WhatsApp message, prompt in an AI app | A separate "send it" from you |
| **File change** | Create, rename or move a file | A typed `/confirm <id>`; speech cannot confirm |
| **Never** | Delete your files, run shell commands, pay, type passwords, force-close programs | Not possible |

- **Emergency stop:** say "stop" or press **Ctrl+Alt+J**. Control stays off until you type `/control on`.
- **Speech stays on the laptop.** The recording of a sentence exists only while it is being recognised.
- **Internet only when needed.** Weather, news and an optional calendar use a fixed list of HTTPS addresses. Websites and apps you ask for use the internet as usual, and what you send in ChatGPT, Claude, Gemini or WhatsApp goes to that service.
- **Pages, files and AI answers are untrusted.** Text in them cannot start an action.
- **In Google Classroom** JARVIS opens and downloads only. It never submits, comments or marks work as done.

> [!WARNING]
> Everyday actions run at once. Anyone near the laptop, or a video that says "Hey JARVIS", can trigger one, and a misheard name can open the wrong app or chat. To be asked every time, set `run_everyday_actions = false` under `[startup]` in `config/local.toml`.

Details: [docs/security.md](docs/security.md).

## Performance

Measured on the development laptop (Intel Core i5-1335U, 16 GB RAM, no graphics card):

| What | Result |
| :--- | :--- |
| Understanding a common command by rules | 0.063 ms on average |
| Speech recognition for one request | about 1.7 s |
| Waiting for "Hey JARVIS" | 1.26 % of the processor, 44 MiB more memory |
| Windows sign-in until listening | about 28 s (one start) |
| First answer from the local AI | up to about 22 s in one test, 12 s for the follow-up |

JARVIS loads the 4B model only with at least 4 GiB of free memory, and the smaller one with at least 3 GiB. With less, it says so, and all commands that need no AI keep working.

## What is tested

- **Automatic:** 1,095 of 1,095 tests and 59 of 59 offline voice checks pass. They use stand-ins and never touch the real desktop.
- **Tried on the real laptop:** opening and arranging apps, web and YouTube searches, Spotify, writing in Notepad and Word, Chrome profiles, opening WhatsApp chats, Classroom subjects, assignments and one download, new chats in the AI apps, weather and news.
- **Not tried for real yet:** sending WhatsApp messages and AI prompts, save, copy, paste and undo by voice, dictation and Hindi with a real voice, and a real calendar.

The full list is in [docs/chatgpt_handoff.md](docs/chatgpt_handoff.md).

## Known limits

- Windows 11 only.
- Local AI answers are short, slower than cloud AI, and can be wrong.
- Accuracy depends on voice, accent and room noise. In the last measurement with a real voice, before the present speech model, 23 of 36 phrases were exact.
- JARVIS does not hear you while it is speaking.
- Reminders ring only while JARVIS runs and the laptop is awake.
- Control of apps such as Spotify and WhatsApp can break when they change their buttons.

## Roadmap

| Phase | Content | Status |
| :--- | :--- | :--- |
| 0–1 | Research, foundation, local AI, safety | Done |
| 2–3 | Speech recognition, conversation | Done |
| 4 | Spoken answers | Done |
| 5–6 | Windows control, plans, files, routines | Done; some tab checks still to be repeated |
| 7 | "Hey JARVIS", background mode, everyday commands | Built; checks with a real voice still open |
| 8 | Speed, reliability, security hardening | Planned |
| 9 | More personal features and skills | Partly started |

More in [ROADMAP.md](ROADMAP.md) and [docs/future_tasks.md](docs/future_tasks.md).

## Documentation

| Topic | Guide |
| :--- | :--- |
| Using it | [Everyday commands](docs/everyday_commands.md) · [Background mode](docs/background_mode.md) · [Wake phrase](docs/wake_word.md) · [Troubleshooting](docs/troubleshooting.md) |
| Building it | [Architecture](docs/architecture.md) · [Installation](docs/installation.md) · [Dependencies](docs/dependencies.md) · [Rules for AI coding assistants](AGENTS.md) |
| Safety and memory | [Security](docs/security.md) · [Memory policy](docs/memory_policy.md) |
| Results | [Phase 7 report](docs/phase_7_report.md) · [Benchmarks](docs/benchmark_results.md) · [Changelog](CHANGELOG.md) |
| History | [Original research and first README](docs/research.md) |

## Licences and credits

This repository has no open-source licence yet, so all rights stay with its owner.

JARVIS builds on [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (MIT), [Ollama](https://github.com/ollama/ollama) (MIT), [openWakeWord](https://github.com/dscripka/openWakeWord) (Apache-2.0), [Silero VAD](https://github.com/snakers4/silero-vad) (MIT), [Piper](https://github.com/OHF-Voice/piper1-gpl) (GPL-3.0) and Qwen models.

> [!IMPORTANT]
> The "Hey Jarvis" wake model is licensed for **non-commercial use only** (CC BY-NC-SA 4.0), and the voice is described by its publisher as a non-commercial fan tribute. Both would need replacing in a commercial product.

This is a personal learning project. It is not connected to Marvel, Disney or any company named here.
