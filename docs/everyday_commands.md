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

## JARVIS itself
"maximize yourself", "minimize yourself", "close yourself" (it keeps listening) and "Hey JARVIS" to bring it back. This works when JARVIS runs in the background, see [background mode](background_mode.md).

## About you
| What | Examples |
| :--- | :--- |
| Yourself | "who am I?", "what do you know about me?", "where do I live?" |
| Your details | "where do I study?", "who is my best friend?", "what are my projects?" |

- These answers come from `data/profile.toml`, a private file that Git ignores. They need no AI, so they also work when memory is low. `config/profile.example.toml` shows how to write one.
- JARVIS still says "Yes, sir?". It uses your city for the weather and a short part of the file for AI answers. The AI runs on this laptop.
- After changing the file, restart JARVIS.

## Files, folders and drives
| What | Examples |
| :--- | :--- |
| A file | "open my resume", "open the file biology notes", "open budget dot xlsx" |
| In one place | "open the report from Downloads", "open lecture 3 in the physics folder", "open D drive and open the physics folder" |
| By type | "open the PDF unit 2 notes", "open project report in Word", "open the photo beach" |
| A folder or drive | "open Downloads", "open the physics folder", "open D drive" |

- It opens in the app you normally use for that kind of file. You do not need the exact name.
- If several files fit, JARVIS lists up to four. Answer "the second one", "the one in Downloads" or "the newest".
- After opening a folder or drive you can go on inside it: "open D drive", then "open DS in it" or just "open DS". "It" is the folder in front in File Explorer, or the last one JARVIS opened in the past 15 minutes.
- Saying "file" or "folder" helps when an app has a similar name.
- The first search takes a few seconds, because JARVIS reads the file names on all drives.
- It never starts programs or scripts this way. Programs and shortcuts are shown in their folder, scripts open as text.
- Hidden items, Windows' own folders and installed programs are not searched.

## Pages, tabs, music and screen
| What | Examples |
| :--- | :--- |
| Page (Chrome, Edge) | "scroll down", "go to the bottom", "go back", "refresh" |
| Tabs | "close this tab", "reopen the closed tab", "switch to the Gmail tab" |
| Songs | "next song", "previous song", "shuffle on", "repeat this song", "like this song" |
| Your playlists | "go to my playlist", "play my workout playlist", "play my liked songs" |
| Chrome profiles | "switch to work profile", "open Gmail in college profile", "search exam dates in college profile" |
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

- Summaries and quizzes use the local AI, so they need about 3 GiB of free memory. Between 3 and 4 GiB a smaller, less accurate model answers.
- For your own notes, first type `/grant notes <full folder path> read_content`.
- To connect a calendar, copy its private `.ics` address (Google Calendar: Settings, your calendar, "Secret address in iCal format") into `config/local.toml`:
  ```toml
  [calendar]
  source = "https://calendar.google.com/..."
  ```
  JARVIS only reads it. Without it, "what do I have today" lists your reminders.

### Chrome profiles
The names come from `[chrome_profiles]` in `data/profile.toml`: what you say = the account that profile is signed in with. `config/profile.example.toml` shows the form.

- If Classroom, Gmail, Drive or another Google page is in front, "switch to work profile" opens the same site there. Otherwise it brings that profile's window to the front, or opens one.
- While one of these profiles is in front, "open Gmail" or another Google site stays in it.
- JARVIS opens the site's start page. For Classroom it can go further, see below.

### Google Classroom
"Open Classroom" always opens in the profile named by `classroom_profile` in `data/profile.toml`, whatever is in front. "Open Classroom in work profile" still opens another one.

| What | Examples |
| :--- | :--- |
| A subject | "open machine learning classroom", "open DS lab in Classroom" |
| Its classwork or people | "show the assignments of DS lab", "open people in DS lab" |
| An assignment | "open lab 5 of DS lab", "open the latest assignment of machine learning" |
| Its files | "download lab 5 of DS lab"; with the assignment open: "open the file", "download it" |
| Your work | "show my pending assignments", "show my missing assignments" |

- While Classroom is in front, "open machine learning" and "open lab 5" are enough.
- Short forms work: "ML lab", "HCI". If several names fit, JARVIS asks which one.
- Files go to that profile's download folder and are not opened. Up to 10 files at once. Google Docs, Sheets and Slides are saved as Word, Excel and PowerPoint files. Videos, web links and programs are skipped, and JARVIS says so.
- If Chrome is set to ask where to save each file, JARVIS cannot finish the download.
- JARVIS never submits, comments, or marks anything as done.

### New chats and projects
"Create a new chat in ChatGPT", "new chat in Gemini", "open Claude and start a new chat", "create a new project called Garden in Claude". Without a name JARVIS asks what to call it. With the app in front you can leave its name out.

- ChatGPT and Claude make a project. In Gemini this is called a notebook. In the Antigravity IDE a new window opens, because a project there is a folder you choose.
- "Antigravity" always means the Antigravity IDE when it is installed.
- Nothing is sent. The new project is created in your account with that app.

## WhatsApp
"Open Ravi in WhatsApp" searches the name and opens the first chat, nothing more. While WhatsApp is in front, "open Ravi" is enough. Chats listed under `[whatsapp_chats]` in `data/profile.toml` open from anywhere, also under a nickname. Write the chat's name there exactly as WhatsApp shows it, in the same letters (Hindi letters if it is saved in Hindi).

Say "write to Mom on WhatsApp: I will be late". JARVIS writes it and reads it back. Only a separate "send it" within 5 minutes sends it. The name must be exactly the one WhatsApp shows, otherwise nothing is written.

## Hindi and mixed Hindi-English
"Chrome kholo", "gaana bajao", "awaaz kam karo", "neeche scroll karo", "Delhi ka mausam kaisa hai", "shaam 6 baje yaad dilana medicine lena". For Hindi speech say "Hindi mode" first, and "English mode" to go back. Answers stay in English.

## Not tried in real use yet
Opening a drive was confirmed by you; other files and folders were found on the real drives but not yet opened on your screen. Tested only with stand-ins: WhatsApp messages, creating a Gemini notebook, a new Antigravity window, "like this song", closing apps, "send it", save/copy/paste/undo, lock, reopening a tab, dictation and Hindi with a real voice, and a real calendar. Page, tab, YouTube and side-by-side control were tried in separate test browsers. Watch the screen the first time you use each one.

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
- Text the local AI writes takes about 40 seconds and needs about 3 GiB of free memory.
- "don't open Word" and "how do I open Word?" do nothing to Word.
- Closing works like the X button and is never forced. If an app asks whether to save, JARVIS says it is still open and you answer on the screen.
- If an app has several windows, "close Chrome" closes none of them and asks which. Closing a browser window closes all its tabs.
- Some apps, such as Telegram, may keep running next to the clock after their window closes.
- JARVIS does not close terminal windows, and not everything at once.
- Windows may refuse to let it control apps running as administrator.

## How it decides
Fixed rules (`planning/requests.py`, then `planning/spoken.py`) read the sentence first, in a few milliseconds. If they find nothing but an app is named, the local AI may suggest one of the same fixed actions. The suggestion is used only if the app and the words really were in your sentence (`planning/everyday.py`). Every action still goes through `AutomationController`.
