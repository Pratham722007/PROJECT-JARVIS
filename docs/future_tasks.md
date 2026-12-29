# What JARVIS should learn next

Written on 2026-12-29 by the AI assistant that works on this project. These are suggestions, not promises: nothing in the tables below works yet, unless a row says so. Everything can stay free and run on this laptop. For what works today, see [everyday_commands.md](everyday_commands.md).

**Size** is a rough guess: S = small, M = medium, L = large.

## My top 5

| # | Task | You would say | Why it matters | Size |
| :--- | :--- | :--- | :--- | :--- |
| 1 | Reminders and alarms | "remind me at 6 pm to call mom", "wake me at 7" | The most useful thing a voice assistant does. Today there is only a timer, and it is lost when JARVIS closes. | M |
| 2 | Answer when memory is low | any question | JARVIS refuses AI questions when less than about 4 GiB of memory is free, which happened in your own sessions. A smaller model for short answers could fix this. | M |
| 3 | Control the page you are looking at | "scroll down", "go back", "refresh", "close this tab" | You search by voice today, but then need the mouse. | M |
| 4 | Better music and video control | "next song", "previous song", "play the first video", "pause the video" | Only play, pause and resume work now, and only in Spotify. | M |
| 5 | Exact volume and brightness | "set volume to 40", "make the screen darker" | Volume only moves in 5% steps now. | S |

## Everyday help

| Task | You would say | Size |
| :--- | :--- | :--- |
| Say the last answer again | "repeat that" | S |
| Spoken list of abilities | "what can you do?" | S |
| Weather, from a free service | "what is the weather in Delhi?" | S |
| News headlines | "what is the news today?" | M |
| To-do list | "add milk to my list", "read my list" | M |
| Remember facts you choose | "remember that my exam is on Friday" | M |

## Windows and apps

| Task | You would say | Size |
| :--- | :--- | :--- |
| Place windows side by side | "put Chrome on the left and Word on the right" | S |
| Take a screenshot | "take a screenshot" | S |
| Lock the laptop | "lock the laptop" | S |
| Save, copy, paste and undo in Word and Notepad | "save this", "copy that" | M |
| Switch to a tab by its name | "switch to the Gmail tab" | M |
| Reopen a closed tab (only a preview now) | "reopen the closed tab" | S |

## Study and work

| Task | You would say | Size |
| :--- | :--- | :--- |
| Summarize the open page or selected text | "summarize this page" | M |
| Your own shortcuts | "when I say study time, open Word, Spotify and Chrome" | M |
| Quiz from your notes | "ask me 5 questions from my biology notes" | M |
| Long dictation | "start dictation" ... "stop dictation" | L |
| Hindi and mixed Hindi-English | "Chrome kholo", "gaana bajao" | L |

## Messages

| Task | You would say | Size |
| :--- | :--- | :--- |
| WhatsApp: write a message, send only after "send it" | "write to Mom on WhatsApp: I will be late" | L |
| Calendar: read today's plan | "what do I have today?" | L |

## Make these solid first

New abilities are worth less if the present ones are not reliable. I would do these before the top 5:

1. **Try closing apps and "send it" in the real apps.** Both are tested only with stand-ins and test windows.
2. **Finish the test with your own voice** (`scripts\verify_phase7.py --mode live-suite`). Most speech tests used computer voices.
3. **Let you interrupt JARVIS while it speaks.** It cannot hear you then. The setting exists but is off, because on loudspeakers JARVIS may hear itself. It needs testing.

## Needs your decision

| Task | What you would be agreeing to |
| :--- | :--- |
| Reminders, to-do list, remembered facts | Saving that text on this laptop. Today JARVIS saves no personal content. |
| Smaller AI model, Hindi speech | A free download. Name, size and licence would be shown first. |
| Weather and news | Sending the place or topic to a website. |
| WhatsApp, calendar | Letting JARVIS work in an app that holds private messages. |
| Copy and paste | Letting JARVIS use the clipboard, which can hold passwords. |

## What I would not add

- Deleting files, installing programs or changing security settings by voice.
- Typing passwords, making payments or placing orders.
- Force-closing programs, which loses unsaved work.
- Sending anything without your own "send it".

A misheard word or a video playing in the room could trigger any of these, and most cannot be undone.
