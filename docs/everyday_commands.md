# Everyday commands

Say "Hey JARVIS", wait for "Yes, sir?", then speak normally. Extra words such as "um", "can you" and "please" do not matter. The same sentences work when typed.

| What | Examples |
| :--- | :--- |
| Any installed app | "open WhatsApp", "minimize Telegram", "maximize Word", "bring Chrome to the front", "open Gemini and maximize it" |
| Close an app | "close Spotify", "close Word and Excel", "close this window", "close all Chrome windows" |
| Search | "search weather in Delhi in Chrome", "search lofi music on YouTube", "search Coldplay in Spotify" |
| Music | "play Kesariya on Spotify", "play Believer by Imagine Dragons", "pause the music", "resume" |
| Write your words | "write buy milk tomorrow in Notepad", "write hello in Word" |
| Let the local AI write it | "write a short paragraph about the monsoon in Word" |
| Send in an AI app | "send it", "send it to Gemini", "ask ChatGPT what is gravity and send it" |
| AI prompt boxes | "ask ChatGPT what is photosynthesis", "write make a landing page in Antigravity", "in Gemini write a poem about rain", "ask Claude to explain recursion" |

## Reminders, lists and memory
| What | Examples |
| :--- | :--- |
| Reminders | "remind me at 6 pm to call mom", "remind me in 10 minutes to stretch", "remind me every day at 8 am to take medicine", "what are my reminders", "cancel the 6 pm reminder", "snooze" |
| Alarms | "wake me at 7", "set an alarm for 6:30 tomorrow", "cancel my alarm" |
| To-do list | "add milk to my list", "read my list", "remove milk from my list" |
| Facts | "remember that my exam is on Friday", then "when is my exam?"; "forget about my exam" |
| Your own shortcuts | "when I say study time, open Word, Spotify and Chrome", then "study time" |

- Reminders ring only while JARVIS is running and the laptop is awake. Missed ones are told when it is back.
- An alarm repeats for about 5 minutes. Say "Hey JARVIS, stop" to end it.
- Everything is kept in `data/personal.json` on this laptop only. `/saved` shows it. Erasing all of it, the whole list or all facts asks for a typed `/confirm`.
- Shortcuts can open, arrange and search things, play music, set volume or brightness and read news or weather. They cannot close, send, write or lock.

## Pages, tabs, music and screen
| What | Examples |
| :--- | :--- |
| Page (Chrome, Edge) | "scroll down", "go to the bottom", "go back", "refresh" |
| Tabs | "close this tab", "reopen the closed tab", "switch to the Gmail tab" |
| Songs | "next song", "previous song" |
| YouTube | "play the first video", "pause the video", "play the video" |
| Volume and brightness | "set volume to 40", "make the screen darker", "brightness 70" |
| Windows | "put Chrome on the left and Word on the right", "take a screenshot", "show my screenshots", "lock the laptop" |
| Word and Notepad | "save this", "copy that", "paste it", "undo that", "select all" |

- JARVIS closes only the tab you are looking at, and never the last one.
- "Save this" needs a document that already has a name. Save a new one yourself the first time.
- Screenshots are kept in `data/screenshots` and are not sent anywhere.

## Asking and studying
| What | Examples |
| :--- | :--- |
| Weather | "what is the weather in Delhi?", "will it rain tomorrow?"; once: "my city is Delhi" |
| News | "read the news", "news about cricket" |
| Your day | "what do I have today?", "what do I have tomorrow?" |
| Open page or selected text | "summarize this page", "summarize the selected text" |
| Quiz | "ask me 5 questions from this page", "ask me 5 questions from my biology notes"; then answer, "skip" or "stop the quiz" |
| Dictation | "start dictation in Word", speak, "stop dictation"; "new line" and "new paragraph" work |
| Again, and help | "repeat that", "what can you do?" |

- Summaries and quizzes use the local AI, so they need about 4 GiB of free memory.
- For your own notes, first type `/grant notes <full folder path> read_content`.
- To connect a calendar, copy its private `.ics` address (Google Calendar: Settings, your calendar, "Secret address in iCal format") into `config/local.toml`:
  ```toml
  [calendar]
  source = "https://calendar.google.com/..."
  ```
  JARVIS only reads it. Without it, "what do I have today" lists your reminders.

## WhatsApp
Say "write to Mom on WhatsApp: I will be late". JARVIS writes it and reads it back. Only a separate "send it" within 5 minutes sends it. The name must be exactly the one WhatsApp shows, otherwise nothing is written.

## Hindi and mixed Hindi-English
"Chrome kholo", "gaana bajao", "awaaz kam karo", "neeche scroll karo", "Delhi ka mausam kaisa hai", "shaam 6 baje yaad dilana medicine lena". For Hindi speech say "Hindi mode" first, and "English mode" to go back. Answers stay in English.

## Not tried in real use yet
Tested only with stand-ins: WhatsApp, closing apps, "send it", save/copy/paste/undo, next and previous song, lock, reopening a tab, dictation and Hindi with a real voice, and a real calendar. Page, tab, YouTube and side-by-side control were tried in separate test browsers. Watch the screen the first time you use each one.

## Good to know
- After each answer JARVIS listens for 60 seconds, so you can go on without "Hey JARVIS". Then it says "Standing by, sir." From that moment, say "Hey JARVIS" first.
- "Stop it" pauses Spotify and drops waiting work. "Stop" alone is the emergency stop: desktop control stays off until you type `/control on`.
- "Open Amazon in Chrome" searches Google for Amazon. JARVIS opens only its approved sites directly.
- In ChatGPT, Claude, Antigravity and Gemini the words are put in the prompt box. JARVIS presses Enter **only** when you say "send it". It works in no other app.
- "Send it" means the AI app in front, or the last text JARVIS wrote in one during the past 5 minutes. If two apps are possible, it asks which one.
- "... and send it" sends only the words you just said. If an older draft is in the box, nothing is sent.
- "Ask ChatGPT how to write a letter and send it" is unclear, so JARVIS writes all of it and sends nothing. Say "send it" afterwards.
- A sent message cannot be taken back. In Antigravity it can start work in your project.
- New text is added after what is already there. Nothing is saved until you say "save this".
- "Installed apps" means the apps in your Start menu. `/control apps` lists the original fixed ones only.
- "play ... on YouTube" searches YouTube. Then say "play the first video".
- One request can last 15 seconds. For longer text, use dictation.
- Text the local AI writes takes about 40 seconds and needs about 4 GiB of free memory.
- "don't open Word" and "how do I open Word?" do nothing to Word.
- Closing works like the X button and is never forced. If an app asks whether to save, JARVIS says it is still open and you answer on the screen.
- If an app has several windows, "close Chrome" closes none of them and asks which. Closing a browser window closes all its tabs.
- Some apps, such as Telegram, may keep running next to the clock after their window closes.
- JARVIS does not close terminal windows, and not everything at once.
- Windows may refuse to let it control apps running as administrator.

## How it decides
Fixed rules (`planning/requests.py`, then `planning/spoken.py`) read the sentence first, in a few milliseconds. If they find nothing but an app is named, the local AI may suggest one of the same fixed actions. The suggestion is used only if the app and the words really were in your sentence (`planning/everyday.py`). Every action still goes through `AutomationController`.
