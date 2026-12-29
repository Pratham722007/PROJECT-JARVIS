# Testing Phase 7

## The one command
```powershell
.\.venv\Scripts\python.exe scripts\verify_phase7.py --mode live-suite
```
It runs the automatic checks, then asks you to type `START`. After that you only talk: it shows a sentence, listens, and moves on by itself. About 15 minutes. It opens no app and saves no audio or transcript. Ctrl+C stops it and keeps the finished parts.

Repeat only what did not pass:
```powershell
.\.venv\Scripts\python.exe scripts\verify_phase7.py --mode retry-blocked --report .\benchmarks\phase7_eval_<time>.json
```

## All modes
| Mode | Needs you | What it does |
| :--- | :---: | :--- |
| `offline` (default) | no | The planned A, C, I, R and S cases, each tied to real tests |
| `regression` | no | The whole test suite |
| `doctor` | no | Models, settings, microphone present (not opened) |
| `simulate` | no | JARVIS's own voice through the real wake, speech and routing chain |
| `memory` | no | Memory and processor use in each state, about a minute |
| `wake` | yes | 25 times "Hey JARVIS" at four voice levels, plus 5 full sentences |
| `wake-negative` | yes | Ten phrases that must not start it, silence and typing |
| `speech` | yes | The original 12 phrases x 3 and 12 unseen ones, old and new settings on the same recording |
| `conversation` | yes | Follow-up, end phrase, simulated command, cancel, self-hearing, stop time, mute |
| `stability` | yes | Counts unwanted wakes in ordinary use; `--minutes 15` or `--minutes 60` |
| `browser-retry` | yes | Hands over to the supervised B03–B10 tab checks; you type each confirmation |

Options: `--quick`, `--dry-run`, `--report`, `--report-dir`, `--minutes`, `--confirm-timeout`.
Exit codes: `0` all passed, `1` something failed, `2` wrong options, `3` incomplete.

## Reading the result
- `offline`, `synthetic` and `live` results are marked separately. Synthetic results say nothing certain about your voice.
- A phrase JARVIS did not hear at all is not counted, and a part with too few attempts is `UNVERIFIED`, not passed.
- `--quick` can never pass the speech goals.
- The speech goals use the `new` settings, whose recognition hint contains some of the original phrases. `new_without_hint` and the `unseen` phrases show the result without that advantage.

## Going back
Put this in `config/local.toml` to return to the Phase 6 speech settings:
```toml
[speech]
language = "auto"
english_model_path = ""
english_prompt = ""
fast_short_audio = false
```
To start without listening, speech and desktop control, use `main.py --text`, or set the values under `[startup]` to `false` in the same file.
