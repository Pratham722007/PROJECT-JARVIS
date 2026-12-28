# Dependencies & Licenses (Phase 1)

JARVIS Phase 1 minimizes external dependencies and relies heavily on the Python 3.12 standard library (`tomllib`, `http.client`, `urllib.parse`, `logging`, `dataclasses`, `enum`, `re`, `json`, `pathlib`, `threading`, `unittest`/`subprocess`).

## Direct dependencies (installed in `.venv/`)

| Package | Installed Version | Scope | Purpose | License |
| :--- | :--- | :--- | :--- | :--- |
| `psutil` | `7.2.2` | Runtime | Cross-platform RAM, CPU, and process resource monitoring | BSD-3-Clause |
| `sounddevice` | `0.5.6` | Optional (`voice`) | Local microphone enumeration and bounded audio capture | MIT |
| `numpy` | `2.5.5` | Optional (`voice`) | Mono downmix, anti-aliased resampling, and signal checks | BSD-3-Clause |
| `pytest` | `9.2.0` | Dev | Offline automated unit test runner | MIT |
| `ruff` | `0.17.8` | Dev | Fast Python linter and style verification | MIT |
| `setuptools` | `84.2.1` | Build/Dev | PEP 517 editable package installation for `src/jarvis/` | MIT |

Transitive packages installed automatically: `colorama` (BSD-3-Clause), `iniconfig` (MIT), `packaging` (Apache-2.0 / BSD-2-Clause), `pluggy` (MIT), `pygments` (BSD-2-Clause), `cffi` (MIT), `pycparser` (BSD-3-Clause).

## Explicitly excluded from Phase 1
- PyTorch, TensorFlow, Transformers, CUDA / NVIDIA libraries
- LangChain, multi-agent frameworks, vector databases, Docker, Kubernetes
- Whisper models, Piper voices, Playwright browser binaries
- Any paid SDKs (OpenAI, Anthropic, Gemini, Azure, AWS, ElevenLabs)

## External local runtime & model licenses (pre-existing, not bundled)
- **Ollama** (`0.40.26`): MIT (runtime); individual models carry their own terms.
- **Qwen3.5 4B** (`qwen3.5:4b`): Check the official Ollama/Qwen model card before any redistribution. Personal local use only.
- **Planned future tools (not installed):** `whisper.cpp` (MIT), `Silero VAD` (MIT), `Piper` (`piper1-gpl`, GPL-3.0; verify individual voice licenses), `pywinauto` (BSD-3-Clause), `Playwright` (Apache-2.0), `openWakeWord` (code Apache-2.0, pretrained models CC BY-NC-SA 4.0).
