# Installation & Setup

All commands run from the existing `PROJECT-JARVIS` repository root without modifying global `PATH` or PowerShell execution policy.

## Prerequisites
- Windows 11 (64-bit)
- Standalone Python **3.12** (do **not** use Anaconda)
- Git (already installed in this workspace)
- Ollama for Windows with `qwen3.5:4b` installed locally (no cloud account required)

## Automated setup (PowerShell)
```powershell
.\scripts\setup.ps1
```
This script:
1. Reuses an existing Python 3.12 `.venv\` or creates one using standalone Python 3.12.
2. Installs the minimal dependencies from `requirements-dev.txt`.
3. Installs the local `jarvis` package in editable mode (`--no-build-isolation --no-deps -e .`).
4. Runs `pip check` to confirm zero dependency conflicts.

## Manual setup
```powershell
& "C:\Users\Prath\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .
.\.venv\Scripts\python.exe -m pip check
```

## Launching JARVIS
- Double-click or run `.\run_jarvis.bat` (works from any working directory or path with spaces).
- Or run directly with the virtual environment interpreter:
  ```powershell
  .\.venv\Scripts\python.exe main.py
  ```
- Or run as a module:
  ```powershell
  .\.venv\Scripts\python.exe -m jarvis
  ```

## Common commands
```powershell
.\.venv\Scripts\python.exe main.py --version
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py --doctor --json
.\.venv\Scripts\python.exe main.py --simulate "Switch to Chrome"
.\.venv\Scripts\python.exe main.py --ask "What is artificial intelligence?"
.\.venv\Scripts\python.exe main.py --benchmark
.\.venv\Scripts\python.exe scripts\check_ollama.py
.\.venv\Scripts\python.exe scripts\benchmark.py
.\.venv\Scripts\python.exe scripts\benchmark.py --live
.\.venv\Scripts\python.exe -m pytest -v
```
