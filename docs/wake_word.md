# "Hey JARVIS": wake phrase and hands-free conversation

## Using it
- It starts by itself with JARVIS: `start_jarvis_background.bat` (tray icon, no terminal) or `run_jarvis.bat` (terminal). `main.py --text` starts without it.
- Say **"Hey JARVIS"**, wait for **"Yes, sir?"**, then ask. Or say it in one breath: "Hey JARVIS, what time is it?"
- For 60 seconds after each answer you can keep talking without the wake phrase. Then JARVIS says "Standing by, sir."
- **"That's all"**, "Go to sleep", "Stand by" or "End conversation" ends the conversation. "Go to sleep" never touches Windows.

| You say | What happens |
| :--- | :--- |
| "Stop speaking", "Enough" | Ends the current speech. Waiting approvals stay |
| "Cancel", "Never mind" | Drops the waiting action and plan |
| "Stop" | Drops everything, turns control off, withdraws folder access. Type `/control on` to allow actions again. To only silence JARVIS, say "Stop speaking" |
| "Pause listening" | Closes the microphone until you resume from the icon or `/listening resume` |
| "Mute the microphone" | The same, and only you can undo it. Your voice cannot, because nothing is listening |

Typed controls: `/wake on|off|status`, `/listen`, `/mic mute|unmute`, `/listening pause|resume`, `/session status|end`.

`/listen` without hands-free mode is push-to-talk: it records once, and you do not need the wake phrase. Saying it anyway does no harm.

## How it works
1. One microphone stream is cut into 80 ms pieces.
2. Three small openWakeWord models look for "Hey JARVIS" at three speaking speeds (0.85, 1 and 1.15 times). Whisper and Qwen are not running at this point.
   - **Clear match** (`threshold`, 0.5): JARVIS reacts at once.
   - **Weak match** (`check_threshold`, 0.02): Whisper checks the words first. If they do not start with "Hey JARVIS", JARVIS stays silent and the sound and text are dropped. Sound that arrives during the check is kept in memory (at most 10 seconds) and looked at next, so a call is not lost.
   - After six refused checks in a minute (a phone call, a video) only a stronger match is checked, so Whisper never runs all the time. Steady room noise is never checked.
3. After a hit, Silero VAD finds the end of your sentence and Whisper turns it into text.
4. **Second check:** the text must also start with "Hey JARVIS". "Hello JARVIS", "Okay JARVIS" and "Hey Travis" are dropped. If the opening is garbled, JARVIS says "Yes, sir?" instead of guessing.
5. The request goes through the same router and approval gate as typed text.

The second check is needed because the detector alone also reacts to a bare "Jarvis" and to "Hello/Okay Jarvis". No threshold separates them. Set `verify_phrase = false` to turn the check off; weak matches are then ignored too.

In a noisy room, a very short word run together with the wake phrase ("Hey JARVIS stop") can be missed. JARVIS then asks "Yes, sir?"; say the word again.

## Why weak matches are checked
The published model reacts poorly to some voices. On 2026-12-29 it passed only 3 of the owner's 10 calls and none of 3 one-breath requests at 0.5, while Whisper read every one of them ("Here Jarvis" for one). With the weak-match check, the same 13 recordings gave 26 of 26 correct reactions in two timings, and none of 10 tries with other sentences set it off. The settings were chosen on these recordings, so expect somewhat less in daily use. At 0.6 and 1.8 times the loudness, 5 of 26 were missed because quiet sound was refused before Whisper; quiet speech is now raised first, which has been checked with synthetic voices only.

The recordings were held in memory and never saved.

## While JARVIS is speaking
The microphone is ignored while it speaks and for 0.35 seconds after, so it cannot answer itself. This means **you cannot interrupt it by voice by default**. Use Ctrl+Alt+J (background mode), the tray menu, or type `/stop` or `/cancel`.

`voice_interrupt_enabled = true` lets "Hey JARVIS" cut in. It is experimental and untested with real speakers. JARVIS saying its own name could set it off; headphones avoid that.

## Settings
See [config/hands_free.example.toml](../config/hands_free.example.toml) and the comments in `config/default.toml`. If it says "Yes, sir?" by itself, raise `threshold` towards 0.8. If it misses you, first look at the "Last 10 s" line of `/wake status` while you call it. To turn weak matches off, set `check_threshold` to the same value as `threshold`.

## Model files (`models/wake/`, not in Git)
From the [openWakeWord v0.5.1 release](https://github.com/dscripka/openWakeWord/releases/tag/v0.5.1). JARVIS never downloads them itself and refuses a file whose checksum changed. The project publishes no checksums; these come from the approved download.

| File | Bytes | SHA-256 starts |
| :--- | ---: | :--- |
| `hey_jarvis_v0.1.onnx` | 1,271,370 | `94a13cfe` |
| `melspectrogram.onnx` | 1,087,958 | `ba2b0e0f` |
| `embedding_model.onnx` | 1,326,578 | `70d16429` |
| `silero_vad.onnx` | 1,807,522 | `a35ebf52` |

Licence: the code is Apache-2.0, but the "Hey Jarvis" model is **CC BY-NC-SA 4.0: personal, non-commercial use only**. Silero VAD is MIT.
