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

## Good to know
- After each answer JARVIS listens for 60 seconds, so you can go on without "Hey JARVIS". Then it says "Standing by, sir." From that moment, say "Hey JARVIS" first.
- "Stop it" pauses Spotify and drops waiting work. "Stop" alone is the emergency stop: desktop control stays off until you type `/control on`.
- "Open Amazon in Chrome" searches Google for Amazon. JARVIS opens only its approved sites directly.
- In ChatGPT, Claude, Antigravity and Gemini the words are put in the prompt box. JARVIS presses Enter **only** when you say "send it". It works in no other app.
- "Send it" means the AI app in front, or the last text JARVIS wrote in one during the past 5 minutes. If two apps are possible, it asks which one.
- "... and send it" sends only the words you just said. If an older draft is in the box, nothing is sent.
- "Ask ChatGPT how to write a letter and send it" is unclear, so JARVIS writes all of it and sends nothing. Say "send it" afterwards.
- A sent message cannot be taken back. In Antigravity it can start work in your project.
- New text is added after what is already there. Nothing is saved for you.
- "Installed apps" means the apps in your Start menu. `/control apps` lists the original fixed ones only.
- "play ... on YouTube" searches YouTube; you choose the video.
- One request can last 15 seconds. For longer text, continue with another request.
- Text the local AI writes takes about 40 seconds and needs about 4 GiB of free memory.
- "don't open Word" and "how do I open Word?" do nothing to Word.
- Closing works like the X button and is never forced. If an app asks whether to save, JARVIS says it is still open and you answer on the screen.
- If an app has several windows, "close Chrome" closes none of them and asks which. Closing a browser window closes all its tabs.
- Some apps, such as Telegram, may keep running next to the clock after their window closes.
- JARVIS does not close single tabs or terminal windows, and not everything at once.
- Windows may refuse to let it control apps running as administrator.

## How it decides
Fixed rules (`planning/spoken.py`) read the sentence first, in a few milliseconds. If they find nothing but an app is named, the local AI may suggest one of the same fixed actions. The suggestion is used only if the app and the words really were in your sentence (`planning/everyday.py`). Every action still goes through `AutomationController`.
