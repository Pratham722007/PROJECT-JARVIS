# Background mode

Double-click `start_jarvis_background.bat`, or run:
```powershell
.\.venv\Scripts\pythonw.exe main.py --background
```
Add `--muted` to start with the microphone closed. Only one JARVIS can listen at a time.

## The screen
A small bar sits above the taskbar and shows what JARVIS is doing. The wave follows your voice while it listens.

| Say or click | What happens |
| :--- | :--- |
| "maximize yourself" or the arrows | The big round display opens |
| "minimize yourself" or the arrows | Back to the small bar |
| "close yourself" or X | It says "Okay sir, closing" (X is silent), stops what it was doing, and everything disappears: bar, big display, typed window and tray icon |
| "Hey JARVIS" | The small bar comes back |

- On the big display: keyboard = type to JARVIS, microphone = listen now or unmute, pause = stop or start listening, gear = the menu.
- Drag it with the mouse to move it. It is back in its usual place after a restart.
- It never takes the keyboard from the app you are using. The big display may be covered by other windows; "maximize yourself" brings it to the front.
- While closed it only waits for "Hey JARVIS". Saved reminders, alarms and timers are still spoken, without a window. Starting `start_jarvis_background.bat` again also brings it back.
- The tray icon stays if the microphone is muted, paused or has a problem, because "Hey JARVIS" cannot be heard then.
- "Close yourself" does not end JARVIS. To end it, say "Hey JARVIS" and choose "Exit JARVIS" in the menu.
- It is drawn with Windows' own graphics. The resting bar uses no processor time; the big display used about 0.5 % while waiting and 1.7 % while listening.

## The tray icon
The symbol, colour and tooltip change with the state. If the microphone is open, the tooltip says so. Windows may hide new icons behind the `^` arrow; drag it out to keep it visible.

| Symbol | Meaning |
| :--- | :--- |
| Gold ring, small dot | Microphone on, waiting for "Hey JARVIS" |
| Green disc | Listening to you |
| Blue dots | Working or thinking |
| Gold bars | Speaking |
| Gold `!` | Waiting for your typed confirmation |
| Grey, two bars or a slash | Paused or muted: microphone closed |
| Red `!` | Problem; it retries by itself |

Click it to show the screen. Right-click for: type to JARVIS, show or close the screen, listen now, stop speaking, cancel, stop everything, pause, mute, status, Start with Windows, exit. **Ctrl+Alt+J** stops everything.

## What runs at once and what asks
Control is on when JARVIS starts. Installed apps, tabs, volume, searches, music, writing text, approved websites and approved folders run as soon as you say them. See [everyday commands](everyday_commands.md).

Creating, renaming or moving files, opening a workspace and opening a note still ask:
1. The window opens and shows the action, its number and the seconds left (30).
2. Type `/confirm <number>` and press Enter.

No spoken word can confirm. The window's text is kept in memory only and is cleared when Windows locks.

To be asked every time again, put this in `config/local.toml`:
```toml
[startup]
run_everyday_actions = false
```

## Locking and sleep
When Windows locks or sleeps, JARVIS closes the microphone, stops talking, drops waiting actions and turns live control off. After unlocking it listens again only if it was listening before. Control comes back if it was on when you locked. After "stop" or Ctrl+Alt+J it stays off until you type `/control on`.

## Start with Windows
Switched on for the owner on 2026-12-29. "Start with Windows" in the menu adds or removes one task called **JARVIS** in Windows Task Scheduler. It runs only when you sign in, with your normal rights. No service, registry setting or administrator rights.

Until 2026-12-30 this was a shortcut in the Startup folder. Windows opens that folder last, after all other start-up programs, so JARVIS came two to five minutes late. The task does not wait for them. If Windows refuses the task, JARVIS uses the shortcut again and says so. `main.py --doctor` shows which one is in use.

If the microphone is not ready in the first seconds, JARVIS tries again by itself.

## If something goes wrong
- **Microphone unplugged or changed:** it retries after 2, 5, 15, then every 30 seconds, and follows a new Windows default microphone.
- **Little free memory:** listening, time, battery, sums and commands still work. AI questions get a short spoken explanation. An AI conversation needs about 3 GiB; if less than 2 GiB is free when it ends, JARVIS unloads the AI model, so the next AI question starts slowly.
- **A crash:** Windows frees the single-copy lock, so you can start it again.
- Details without any conversation text are in `logs/jarvis.log`.

## After an update
Run `start_jarvis_background.bat` again. If JARVIS or its settings changed since the running copy started, that copy is asked to exit and the new one takes its place. It is never forced; if it does not close, a message says so. If nothing changed, the running copy only shows itself.
