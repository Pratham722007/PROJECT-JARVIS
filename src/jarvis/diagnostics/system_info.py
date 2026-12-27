"""Read-only hardware, OS, Python, and optional tool inventory."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from jarvis.ai.ollama_client import find_ollama_executable
from jarvis.core.config import PerformanceConfig
from jarvis.diagnostics.resources import get_disk_usage, get_memory_snapshot

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


def _get_windows_build_string() -> str:
    base = f"{platform.system()} {platform.release()} ({platform.version()})"
    if sys.platform != "win32":
        return base
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
        ) as key:
            display_ver, _ = winreg.QueryValueEx(key, "DisplayVersion")
            build, _ = winreg.QueryValueEx(key, "CurrentBuild")
            ubr, _ = winreg.QueryValueEx(key, "UBR")
            product, _ = winreg.QueryValueEx(key, "ProductName")
            product_str = str(product)
            # Windows 11 retains "Windows 10" in Registry ProductName for compatibility.
            try:
                if int(build) >= 22000 and product_str.startswith("Windows 10"):
                    product_str = product_str.replace("Windows 10", "Windows 11", 1)
            except ValueError:
                pass
            return f"{product_str} {display_ver} (Build {build}.{ubr})"
    except OSError:
        return base


def _get_cpu_counts() -> tuple[int | None, int | None]:
    logical = os.cpu_count()
    physical: int | None = None
    if psutil is not None:
        try:
            physical = psutil.cpu_count(logical=False)
            logical = psutil.cpu_count(logical=True) or logical
        except OSError:
            pass
    return physical, logical


def collect_system_info(
    project_root: Path,
    performance_config: PerformanceConfig | None = None,
) -> dict[str, Any]:
    """Collect privacy-safe hardware and runtime diagnostics (no usernames or secrets)."""
    physical_cores, logical_cores = _get_cpu_counts()
    memory = get_memory_snapshot(performance_config)
    project_disk = get_disk_usage(project_root)
    ollama_exe = find_ollama_executable()

    optional_tools = {
        tool: shutil.which(tool) is not None
        for tool in ("whisper-cli", "whisper", "piper", "ffmpeg")
    }

    return {
        "os": _get_windows_build_string(),
        "architecture": platform.machine(),
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "in_venv": sys.prefix != sys.base_prefix,
        "cpu_physical_cores": physical_cores,
        "cpu_logical_processors": logical_cores,
        "memory": memory.to_dict(),
        "project_disk": project_disk,
        "ollama_installed": ollama_exe is not None,
        "ollama_path": str(ollama_exe) if ollama_exe is not None else None,
        "psutil_available": psutil is not None,
        "optional_tools": optional_tools,
    }
