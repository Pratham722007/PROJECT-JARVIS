# What JARVIS should learn next

Updated on 2026-12-30. The first list on this page (reminders, page control, weather, WhatsApp, Hindi and more) has been built. See [everyday_commands.md](everyday_commands.md) for what you can say.

## Built, but not proven yet
These were tested with stand-ins only. They need you at the laptop:

1. **WhatsApp messages**: opening chats works. Write to yourself or a friend who knows and say "send it".
2. **Closing apps, "send it" in the AI apps, save, copy, paste and undo, lock**, in your real apps.
3. **Your own voice**: Hindi, dictation, and `scripts\verify_phase7.py --mode live-suite`.

## Waiting for you

| Task | What is missing |
| :--- | :--- |
| Your calendar in "what do I have today" | Your calendar's private address in `config/local.toml`. |
| Interrupting JARVIS while it speaks | A test with your loudspeakers, because JARVIS may hear itself. The setting exists and is off. |

## What I would not add

- Deleting files, installing programs or changing security settings by voice.
- Typing passwords, making payments or placing orders.
- Force-closing programs, which loses unsaved work.
- Sending anything without your own "send it".

A misheard word or a video playing in the room could trigger any of these, and most cannot be undone.
