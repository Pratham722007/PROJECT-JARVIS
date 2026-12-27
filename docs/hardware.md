# Hardware & Software Inventory

Recorded during the Phase 1 live read-only audit on 2026-12-27.

## Hardware
| Component | Historical Reference | Verified Live |
| :--- | :--- | :--- |
| Laptop | Dell Inspiron 14 5430 | Windows 11 Home Single Language (64-bit) |
| OS Build | Build 26300.10251 | `26H2`, Build `26300.10251` |
| CPU | 13th Gen Intel Core i5-1335U (10C/12T) | 13th Gen Intel Core i5-1335U (10 physical / 12 logical) |
| RAM | 16 GB (~15.69 GiB usable) | 15.69 GiB total (~0.96 GiB free during initial audit — multitasking pressure!) |
| GPU | Intel Iris Xe (shared memory, no CUDA) | Intel Iris Xe Graphics (shared system memory) |
| C: drive | 465.7 GiB total, ~51.8 GiB free | 465.67 GiB total, **46.89 GiB free** (-4.91 GiB vs. prior) |
| D: drive | 465.5 GiB total, ~361.7 GiB free | 465.50 GiB total, **361.70 GiB free** |
| Audio | Intel Smart Sound Mic Array / Realtek | Intel SST Digital Microphones, Realtek Audio (OK) |

## Software & local AI runtime
| Component | Verified Value |
| :--- | :--- |
| Standalone Python | `3.12.10` (`C:\Users\Prath\AppData\Local\Programs\Python\Python312\python.exe`) |
| Other Pythons (unused) | Python 3.13 (default for `py` launcher), CPython 3.14 (via `uv`) |
| Git | `2.47.1.windows.2` |
| Ollama | `0.40.26` (`C:\Users\Prath\AppData\Local\Programs\Ollama\ollama.exe`), running on `127.0.0.1:11434` |
| Primary model | `qwen3.5:4b` (`3.10 GiB` / `3,324,173,934` bytes, 4.2B, `Q4_K_M`, `qwen35`, `gguf`) |
| Secondary model | `qwen2.5-coder:7b` (`4.36 GiB` / `4,683,087,561` bytes, 7.6B, `Q4_K_M`, `qwen2`, `gguf`) |
| Windows speech voices | Microsoft David Desktop (en-US), Microsoft Hazel Desktop (en-GB), Microsoft Zira Desktop (en-US) |
| Optional tools on PATH | `whisper-cli`: no, `whisper`: no, `piper`: no, `ffmpeg`: no |

## Engineering implications
- **CPU-only inference:** No CUDA or NVIDIA packages are installed or assumed.
- **RAM headroom is the main constraint:** Because free RAM drops below 2 GiB during normal multitasking, JARVIS enforces conservative cold-load guards and never preloads the model.
- **Keep C: clean:** Project files and `.venv/` live on `D:\` (`361.7 GiB` free). Existing Ollama models remain in place without duplication.
