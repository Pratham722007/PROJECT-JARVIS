"""Verify local Ollama connectivity and installed models without downloading anything."""

from __future__ import annotations

import sys

from jarvis.ai.ollama_client import OllamaClient, OllamaServerManager, find_ollama_executable
from jarvis.core.config import load_config
from jarvis.core.exceptions import OllamaError


def main() -> int:
    config = load_config()
    exe = find_ollama_executable()
    print(f"Ollama executable : {exe or 'NOT FOUND'}")
    print(f"Endpoint          : {config.ollama.base_url} (loopback only)")
    print(f"Configured model  : {config.ollama.model}")

    client = OllamaClient(config.ollama)
    manager = OllamaServerManager()

    try:
        version = client.get_version()
    except OllamaError as exc:
        print(f"[UNAVAILABLE] Server unreachable: {exc}")
        print(f"Hint: {manager.startup_hint()}")
        return 1

    print(f"[OK] Server reachable (version {version})")

    try:
        models = client.list_models()
        running = client.list_running_models()
    except OllamaError as exc:
        print(f"[ERROR] Failed querying models: {exc}")
        return 1

    print(f"Installed models ({len(models)}):")
    for m in models:
        print(
            f"  - {m.name} | {m.size_gib:.2f} GiB | {m.parameter_size} | "
            f"{m.quantization_level} | {m.format}"
        )

    found = client.model_exists(config.ollama.model)
    print(
        f"[{'OK' if found else 'ERROR'}] Target model '{config.ollama.model}' "
        f"{'is installed locally.' if found else 'is NOT installed locally.'}"
    )

    if running:
        print(f"Currently loaded models ({len(running)}):")
        for r in running:
            print(f"  - {r.name} | size={r.size_gib:.2f} GiB | vram={r.size_vram_gib:.2f} GiB")
    else:
        print("Currently loaded models: none")

    return 0 if found else 2


if __name__ == "__main__":
    sys.exit(main())
