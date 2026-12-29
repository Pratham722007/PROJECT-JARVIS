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

## Phase 4 TTS dependencies (installed in `.venv/` / `models/piper/`)
- **`piper-tts==1.9.2`**: `cp39-abi3-win_amd64` wheel (`33.19 MiB`), **`GPL-3.0-or-later`** (separate from model card). Runtime deps: `onnxruntime==1.32.0` (MIT, CPU), `pathvalidate==3.3.1` (MIT), `protobuf==7.37.1`, `flatbuffers==26.12.11`.
- **`vishalrao8/piper-jarvis-high`** (revision `1a5b9a7f2608f68d54599df24a89307d44f42145`): `en_GB-jarvis-high.onnx` (`63,516,687` B, MIT label, publisher-described independent non-commercial fan tribute, SHA-256 verified) + `en_GB-jarvis-high.onnx.json` (`4,860` B).

## Phase 5 Windows automation dependencies (installed in `.venv/`)

| Package | Installed Version | Scope | Purpose | License |
| :--- | :--- | :--- | :--- | :--- |
| `pywinauto` | `0.6.9` | Optional (`automation`) | UIA browser `Tab`/`TabItem` inspection & selection | BSD-3-Clause |
| `pycaw` | `20260927` | Optional (`automation`) | Windows Core Audio endpoint volume & mute control | MIT (upstream; omitted in wheel metadata) |
| `comtypes` | `1.5.1` | Transitive (`pycaw`) | COM bindings for Core Audio | MIT (upstream; omitted in wheel metadata) |
| `pywin32` | `312` | Transitive (`pywinauto`) | Win32 API bindings | PSF |
| `six` | `1.17.0` | Transitive (`pywinauto`) | Compatibility utilities | MIT |

## Phase 6 optional dependencies (installed in `.venv/`)
Install groups are listed in `pyproject.toml`: `voice`, `tts`, `automation`, `skills`, `browser`.

| Package | Installed Version | Scope | Purpose | License |
| :--- | :--- | :--- | :--- | :--- |
| `pypdf` | `7.4.2` | Optional (`skills`) | Bounded local PDF text extraction (no OCR) | BSD-3-Clause (upstream) |
| `playwright` | `1.66.1` | Optional (`browser`) | Isolated ephemeral browser automation API (no duplicate Chromium binary downloaded) | Apache-2.0 (upstream) |
| `greenlet` | `3.5.6` | Transitive (`playwright`) | Lightweight coroutines for Playwright | MIT (upstream) |

## Phase 7 (no new Python packages)
Hands-free mode uses packages already installed: `onnxruntime`, `sounddevice`, `pywin32` and Python's own `tkinter`. The `openwakeword`, `pystray` and `Pillow` packages were not needed.

| File (not in Git) | Size | Licence |
| :--- | ---: | :--- |
| openWakeWord `hey_jarvis` model and its two helper models | 3.7 MB | Pretrained model CC BY-NC-SA 4.0 (**non-commercial**); code Apache-2.0 |
| `silero_vad.onnx` | 1.8 MB | MIT |
| `ggml-base.en.bin` (Whisper Base English) | 148.0 MB | MIT |

## Explicitly excluded from Phase 1
- PyTorch, TensorFlow, Transformers, CUDA / NVIDIA libraries
- LangChain, multi-agent frameworks, vector databases, Docker, Kubernetes
- Whisper models, Piper voices, Playwright browser binaries
- Any paid SDKs (OpenAI, Anthropic, Gemini, Azure, AWS, ElevenLabs)

## External local runtime & model licenses (pre-existing, not bundled)
- **Ollama** (`0.40.26`): MIT (runtime); individual models carry their own terms.
- **Qwen3.5 4B** (`qwen3.5:4b`): Check the official Ollama/Qwen model card before any redistribution. Personal local use only.
- **Planned future tools (not installed):** none. `Piper` is `piper1-gpl` (GPL-3.0; verify individual voice licenses).
