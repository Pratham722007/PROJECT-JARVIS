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

### Live Ollama Model Benchmark — Initial Run (`benchmark_20261227T111053Z.json`)
| Field | Result |
| :--- | :--- |
| Available RAM at run time | **1.22 GiB / 15.69 GiB (`CRITICAL`)** |
| Live inference status | **`blocked_low_memory`** (safety guard worked as designed) |

### Live Ollama Model Benchmark — Verified Warm Run (`benchmark_20261227T112951Z.json`)
Recorded on 2026-12-27 after background apps were closed and `qwen3.5:4b` was loaded in Ollama (`0.40.26`, CPU-only, `num_ctx=2048`, `temperature=0.0`, `max_tokens=64`, `thinking=false`, streaming enabled).

| Metric | Verified Result |
| :--- | :--- |
| Status / errors | **`completed`**, **0 errors** |
| Questions matched (keyword) | **5/5 (100.0%)** |
| Generation speed | **8.42–10.47 tokens/s** |
| Prompt eval duration (116–137 tokens) | **2.41–2.94 s** |
| Time to first token (wall) | **2.44–13.38 s** *(median: 2.54 s)* |
| Ollama-reported model memory | **2.87 GiB** (`vram: 0.0 GiB`, backend: `cpu`) |
| Available RAM before / min / after | **2.42 / 2.23 / 2.36 GiB** (181 samples) |
| Peak CPU utilization | **99.5%** |

| Question | Wall (s) | TTFT (s) | Prompt Eval (s) | Gen Tokens | tok/s | Match |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| What is the capital of Japan? | 7.01 | 6.25 | 2.46 | 8 | 10.47 | Yes |
| What is 17 multiplied by 23? | 4.20 | 2.54 | 2.51 | 17 | 10.28 | Yes |
| Why does ice float on water? | 8.58 | 2.52 | 2.49 | 59 | 9.74 | Yes |
| Explain artificial intelligence in simple words. | 10.03 | 2.44 | 2.41 | 64 | 8.42 | Yes |
| Summarize meeting reschedule (1 sentence) | 16.03 | 13.38 | 2.94 | 26 | 9.82 | Yes |

*Note: On Q1 and Q5, wall TTFT exceeded Ollama's internal `prompt_eval_duration_s` due to background CPU contention.*

### Re-running later
```powershell
.\.venv\Scripts\python.exe scripts\benchmark.py --live
```
