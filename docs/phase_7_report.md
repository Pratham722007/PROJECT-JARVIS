# Phase 7 report: "Hey JARVIS" and background mode (2026-12-28)

**In short:** hands-free JARVIS is built and passes every automatic check. It has **not yet been tested with the owner's voice, microphone or speakers**. Nothing below claims otherwise.

Tested on commit `6854f8f` plus uncommitted Phase 7 changes, Windows 11, i5-1335U, 16 GB RAM.

## Update 2026-12-29: first test with the owner's voice
The owner reported that JARVIS did not react. Two short recordings (held in memory, never saved) showed why: the wake model passed 3 of 10 calls and none of 3 one-breath requests. Synthetic voices had scored near 1.0, so the tests below had not shown it.

- **Fixed:** three listening speeds, a speech-recognition check of weak matches, and a bounded lift of quiet speech. See [wake_word.md](wake_word.md).
- **Recorded voice through the changed program:** 26 of 26 calls and requests, 0 of 10 false reactions. The settings were tuned on the same 13 recordings.
- **Still open:** the changed version has not yet been used live, and false reactions per hour are unknown.
- Standby now uses 1.26 % of the processor and +44 MiB (`phase7_memory_20261229_051127`). 472 of 472 tests and 59 of 59 offline checks pass.

The rest of this report describes 2026-12-28.

## Status
| Feature | Offline tests | Synthetic voice | Live with owner |
| :--- | :--- | :--- | :--- |
| Wake phrase and second check | Pass | Pass | Not run |
| One-breath requests | Pass | Pass, with limits in noise | Not run |
| Follow-ups, end phrases, 20 s window | Pass | Pass | Not run |
| Pause, mute, cancel, stop | Pass | Pass | Not run |
| JARVIS not waking itself | Pass | Pass (3 tries, no real loudspeaker) | Not run |
| Interrupting by voice | Pass | Not tested | Not run; off by default |
| Tray icon, single copy, lock handling | Pass | Real app run muted; lock notices were simulated | Not run |
| Typed confirmation window | Pass | Not tested | Not run |
| Start with Windows | Pass (temporary folder) | - | Not run; off by default |
| Real local AI answer and follow-up | - | Pass (1 conversation) | Not run |
| Browser tabs `B03`–`B10` | Pass | - | **Still failing or blocked in the last live run**; not retried since the fix |

Automatic results: 417 of 417 tests (429 of 429 on 2026-12-29, after a fix for "Hey JARVIS" in typed and `/listen` requests), 7 of 7 simulated conversations, 7 of 7 memory checks. Reports: `phase7_eval_20261228_113523`, `phase7_eval_20261228_113547`, `phase7_memory_20261228_113623` in `benchmarks/` (not in Git).

## Wake phrase (synthetic voices)
- The detector found "Hey Jarvis" in 12 of 12 clips.
- Alone, it also reacted to "Jarvis" (9 of 12), "Hello Jarvis" (12 of 12), "Okay Jarvis" (12 of 12), "Wake up Jarvis" (4 of 12) and "Hey Travis" (4 of 12). This is why the transcript is checked too. In a rehearsal of the guided test, 0 of 12 other phrases got through both steps.
- Unwanted wakes per hour in a real room: **unknown** until the stability check is run.

## Speech recognition
72 synthetic clips with added noise: 24 phrases in 3 voices.

| Setting | Exact | Word errors | Same meaning | Average time |
| :--- | ---: | ---: | ---: | ---: |
| Before (multilingual, automatic language) | 48 | 15.1 % | 51 | 4.77 s |
| New model, no hint | 54 | 12.7 % | 58 | 1.19 s |
| **New model with hint (default)** | **66** | **3.2 %** | **70** | **1.27 s** |

- The hint lists typical commands, including some test phrases, so its score is flattering. On 69 other clips, including unlisted phrases, "same meaning" was 61 with the hint and 48 without.
- Measured alone, one request went from about 4.2 s to 1.7 s.
- The owner's real-voice baseline is 23 of 36 exact and 14 of 24 commands. The new figure is **not measured yet**. Goals: 32 of 36, 22 of 24, under 2.0 s.

## Memory and processor
| State | Result |
| :--- | :--- |
| Waiting for "Hey JARVIS" | +43 MiB, 0.57 % of the laptop's processor |
| Whisper while recognising | 288 MiB in its own process, gone afterwards |
| Voice loaded / after release | 129 MiB / 7 MiB |
| 24 answers in a row | No growth between answer 12 and 24 |
| Background app, muted, after a minute | 81 MiB, 0 % |

**AI answers are the heavy part.** With 4.14 GiB free at the start, loading Qwen left 0.79 GiB free. The first answer took 21.9 s in total and the follow-up 12.4 s. If less than 2 GiB is free when a conversation ends, JARVIS now unloads Qwen; free memory returned to 4.27 GiB. The next AI question then starts slowly again. The 4 GiB guard is unchanged.

## Faults found and fixed late
- A request in the same breath could be lost in background noise, so JARVIS answered "Yes, sir?" and forgot the question.
- Qwen stayed loaded after a spoken conversation and left the laptop under 1 GiB free.
- The voice model stayed in memory after start, and a second copy briefly showed a tray icon.
- A confirmation typed while a request was being recognised could leave JARVIS in the wrong state.

## Known limits
- One very short word run together with the wake phrase ("Hey JARVIS stop") can still be missed in noise. JARVIS then asks "Yes, sir?"; say the word again.
- You cannot interrupt speech by voice by default. Use Ctrl+Alt+J, the tray, or type `/stop`.
- "Stock prices" was still heard as "Stop prices" in the synthetic test.
- The "Hey Jarvis" model is licensed for personal, non-commercial use only.

## Verdict
| Part | Verdict |
| :--- | :--- |
| Wake phrase, conversation, speech recognition | Implemented, live verification pending |
| Background mode and tray | Implemented, live verification pending |
| Voice interruption | Partially implemented (experimental, off) |
| Memory and processor in standby | Implemented; verified on this laptop without an open microphone |
| Browser tabs `B03`–`B10` | Implemented, live verification pending |

Next steps: [phase_7_testing.md](phase_7_testing.md).
