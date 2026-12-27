# Benchmark Results

This document clearly separates **historical Phase 0 measurements** (provided prior to Phase 1) from **new verified Phase 1 measurements** recorded in this workspace on 2026-12-27.

## Historical Phase 0 benchmark (reference only)
Configuration: `qwen3.5:4b` (`Q4_K_M`, CPU only, `num_ctx=2048`, thinking disabled, `temperature=0`, max 64 tokens, 1 parallel request, cloud disabled).

| Metric | Historical Result |
| :--- | :--- |
| Initial model loading | 11.31 s |
| First complete response (incl. load) | 13.30 s |
| Warm time to first token | 1.04–1.49 s |
| Generation speed | 7.4–9.3 tokens/s |
| Average structured command interpretation (LLM) | 4.62 s |
| Ollama-reported model memory | 2.87 GiB |
| Available RAM before benchmark | 2.99 GiB |
| Lowest observed available RAM | **0.22 GiB** |
| Available RAM after benchmark | 4.85 GiB |
| General knowledge accuracy | 4/4 |
| LLM command interpretation accuracy | 6/8 |

## New Phase 1 benchmark (`benchmarks/benchmark_20261227T111053Z.json`)
Recorded on 2026-12-27 using `.\.venv\Scripts\python.exe scripts\benchmark.py --live`.

### Deterministic Command Router (new verified measurement)
| Metric | Result |
| :--- | :--- |
| Cases tested | 14 (commands, ambiguity, refusals, questions) |
| Accuracy | **14/14 (100.0%)** |
| Average latency | **0.063 ms** |
| Maximum latency | **0.360 ms** |
| LLM calls required | **0** |
| Desktop actions executed | **0** (simulation only) |

Compared to the historical average of **4.62 seconds** for LLM-based command interpretation, deterministic routing handles frequent commands ~73,000× faster with zero RAM pressure and 100% accuracy on the tested set.

### Live Ollama Model Benchmark (blocked by safety guard)
| Field | Result |
| :--- | :--- |
| Ollama server | Reachable (`0.40.26`, `http://127.0.0.1:11434`) |
| Model installed | `qwen3.5:4b` (3.10 GiB, `Q4_K_M`) — confirmed installed, **not loaded** |
| Available RAM at run time | **1.22 GiB / 15.69 GiB (`CRITICAL`)** |
| Live inference status | **`blocked_low_memory`** (intentionally skipped to prevent heavy paging) |

### How to run the live AI benchmark once RAM > 4 GiB
Close memory-heavy background apps until `--doctor` shows more than 4.0 GiB free RAM, then run:
```powershell
.\.venv\Scripts\python.exe scripts\benchmark.py --live
```
No fabricated results are recorded for the skipped live run.
