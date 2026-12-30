"""Lightweight local-only Ollama HTTP client using the Python standard library."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from jarvis.ai.base import AIProvider
from jarvis.core.config import OllamaConfig, validate_loopback_url
from jarvis.core.exceptions import (
    OllamaCancelledError,
    OllamaError,
    OllamaModelNotFoundError,
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from jarvis.core.logging_config import get_logger
from jarvis.core.types import (
    ChatMessage,
    ChatResponse,
    ModelInfo,
    OllamaTiming,
    RunningModelInfo,
)

logger = get_logger("ai.ollama")


def _extract_timing(payload: dict[str, Any]) -> OllamaTiming:
    return OllamaTiming(
        total_duration_ns=int(payload.get("total_duration") or 0),
        load_duration_ns=int(payload.get("load_duration") or 0),
        prompt_eval_count=int(payload.get("prompt_eval_count") or 0),
        prompt_eval_duration_ns=int(payload.get("prompt_eval_duration") or 0),
        eval_count=int(payload.get("eval_count") or 0),
        eval_duration_ns=int(payload.get("eval_duration") or 0),
    )


def _normalize_model_tag(name: str) -> str:
    cleaned = name.strip()
    if ":" not in cleaned:
        return f"{cleaned}:latest"
    return cleaned


class OllamaClient(AIProvider):
    """Local-only Ollama API client.

    Strict guarantees:
    - Enforces loopback URLs (127.0.0.1, localhost, ::1) only.
    - Never pulls/downloads models automatically.
    - Always closes HTTP connections cleanly.
    - Supports explicit streaming cancellation via a threading.Event.
    """

    def __init__(self, config: OllamaConfig) -> None:
        self.config = config
        self.base_url = validate_loopback_url(config.base_url)
        parsed = urlparse(self.base_url)
        self._scheme = parsed.scheme
        self._host = parsed.hostname or "127.0.0.1"
        self._port = parsed.port or (443 if self._scheme == "https" else 80)
        self._base_path = parsed.path.rstrip("/")
        self._active_cancel = threading.Event()
        self._active_conn: http.client.HTTPConnection | None = None
        self._conn_lock = threading.Lock()

    def _open_connection(self, timeout: float) -> http.client.HTTPConnection:
        if self._scheme == "https":
            return http.client.HTTPSConnection(self._host, self._port, timeout=timeout)
        return http.client.HTTPConnection(self._host, self._port, timeout=timeout)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        effective_timeout = (
            float(timeout) if timeout is not None else float(self.config.connect_timeout_seconds)
        )
        full_path = f"{self._base_path}{path}"
        headers = {"Accept": "application/json"}
        encoded: bytes | None = None
        if body is not None:
            encoded = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        conn = self._open_connection(effective_timeout)
        try:
            try:
                conn.connect()
            except (ConnectionRefusedError, TimeoutError, OSError) as exc:
                raise OllamaUnavailableError(
                    f"Could not connect to local Ollama server at {self.base_url}."
                ) from exc
            conn.request(method, full_path, body=encoded, headers=headers)
            response = conn.getresponse()
            raw_bytes = response.read()
        except OllamaUnavailableError:
            raise
        except TimeoutError as exc:
            raise OllamaTimeoutError(
                f"Ollama request to {path} timed out after {effective_timeout:.0f}s."
            ) from exc
        except (ConnectionRefusedError, OSError) as exc:
            raise OllamaUnavailableError(
                f"Could not connect to local Ollama server at {self.base_url}."
            ) from exc
        finally:
            conn.close()

        if response.status == 404:
            detail = raw_bytes.decode("utf-8", errors="replace").strip()
            if "model" in detail.lower() and "not found" in detail.lower():
                raise OllamaModelNotFoundError(f"Requested Ollama model was not found: {detail}")
            raise OllamaResponseError(f"Ollama returned HTTP 404 for {path}: {detail}")

        if response.status >= 400:
            detail = raw_bytes.decode("utf-8", errors="replace").strip()
            raise OllamaResponseError(
                f"Ollama returned HTTP {response.status} for {path}: {detail}"
            )

        if not raw_bytes:
            return {}

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OllamaResponseError(f"Ollama returned malformed JSON for {path}.") from exc

        if not isinstance(parsed, dict):
            raise OllamaResponseError(f"Ollama returned unexpected payload type for {path}.")
        return parsed

    def is_available(self) -> bool:
        try:
            self.get_version()
            return True
        except OllamaError:
            return False

    def get_version(self) -> str:
        payload = self._request_json(
            "GET", "/api/version", timeout=self.config.connect_timeout_seconds
        )
        version = payload.get("version")
        if not isinstance(version, str) or not version.strip():
            raise OllamaResponseError("Ollama /api/version response is missing a version string.")
        return version.strip()

    def list_models(self) -> list[ModelInfo]:
        payload = self._request_json(
            "GET", "/api/tags", timeout=self.config.connect_timeout_seconds
        )
        raw_models = payload.get("models")
        if not isinstance(raw_models, list):
            raise OllamaResponseError("Ollama /api/tags response is missing a 'models' list.")

        models: list[ModelInfo] = []
        for item in raw_models:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            models.append(
                ModelInfo(
                    name=item["name"],
                    size_bytes=int(item.get("size") or 0),
                    parameter_size=str(details.get("parameter_size") or ""),
                    quantization_level=str(details.get("quantization_level") or ""),
                    family=str(details.get("family") or ""),
                    format=str(details.get("format") or ""),
                    modified_at=str(item.get("modified_at") or ""),
                )
            )
        return models

    def list_running_models(self) -> list[RunningModelInfo]:
        payload = self._request_json(
            "GET", "/api/ps", timeout=self.config.connect_timeout_seconds
        )
        raw_models = payload.get("models")
        if not isinstance(raw_models, list):
            raise OllamaResponseError("Ollama /api/ps response is missing a 'models' list.")

        running: list[RunningModelInfo] = []
        for item in raw_models:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            raw_ctx = item.get("context_length")
            ctx_len = int(raw_ctx) if isinstance(raw_ctx, (int, float)) and raw_ctx > 0 else None
            running.append(
                RunningModelInfo(
                    name=item["name"],
                    size_bytes=int(item.get("size") or 0),
                    size_vram_bytes=int(item.get("size_vram") or 0),
                    context_length=ctx_len,
                    expires_at=str(item.get("expires_at") or ""),
                )
            )
        return running

    def model_exists(self, model_name: str) -> bool:
        target = _normalize_model_tag(model_name).lower()
        for model in self.list_models():
            if model.name.lower() == model_name.strip().lower():
                return True
            if _normalize_model_tag(model.name).lower() == target:
                return True
        return False

    def is_model_loaded(self, model_name: str) -> bool:
        target = _normalize_model_tag(model_name).lower()
        for model in self.list_running_models():
            if model.name.lower() == model_name.strip().lower():
                return True
            if _normalize_model_tag(model.name).lower() == target:
                return True
        return False

    def _build_chat_payload(
        self,
        messages: Sequence[ChatMessage],
        *,
        stream: bool,
        model: str | None,
        temperature: float | None,
        max_tokens: int | None,
        context_length: int | None,
        thinking: bool | None,
        keep_alive: str | None,
    ) -> dict[str, Any]:
        selected_model = model or self.config.model
        selected_temp = self.config.temperature if temperature is None else temperature
        selected_max_tokens = self.config.max_tokens if max_tokens is None else max_tokens
        selected_ctx = self.config.context_length if context_length is None else context_length
        selected_think = self.config.thinking if thinking is None else thinking
        selected_keep_alive = self.config.keep_alive if keep_alive is None else keep_alive

        return {
            "model": selected_model,
            "messages": [msg.to_dict() for msg in messages],
            "stream": stream,
            "think": selected_think,
            "keep_alive": selected_keep_alive,
            "options": {
                "num_ctx": selected_ctx,
                "temperature": selected_temp,
                "num_predict": selected_max_tokens,
            },
        }

    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        context_length: int | None = None,
        thinking: bool | None = None,
        keep_alive: str | None = None,
    ) -> ChatResponse:
        payload = self._build_chat_payload(
            messages,
            stream=False,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            context_length=context_length,
            thinking=thinking,
            keep_alive=keep_alive,
        )
        start = time.perf_counter()
        data = self._request_json(
            "POST",
            "/api/chat",
            body=payload,
            timeout=self.config.request_timeout_seconds,
        )
        wall_time = time.perf_counter() - start

        message = data.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise OllamaResponseError("Ollama /api/chat response is missing message.content.")

        return ChatResponse(
            content=message["content"],
            model=str(data.get("model") or payload["model"]),
            done=bool(data.get("done", True)),
            done_reason=data.get("done_reason"),
            timing=_extract_timing(data),
            first_token_s=None,
            wall_time_s=wall_time,
        )

    def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        on_token: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        context_length: int | None = None,
        thinking: bool | None = None,
        keep_alive: str | None = None,
    ) -> ChatResponse:
        payload = self._build_chat_payload(
            messages,
            stream=True,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            context_length=context_length,
            thinking=thinking,
            keep_alive=keep_alive,
        )
        effective_cancel = cancel_event if cancel_event is not None else self._active_cancel
        effective_cancel.clear()

        full_path = f"{self._base_path}/api/chat"
        encoded = json.dumps(payload).encode("utf-8")
        headers = {
            "Accept": "application/x-ndjson",
            "Content-Type": "application/json",
        }

        start = time.perf_counter()
        first_token_s: float | None = None
        chunks: list[str] = []
        final_data: dict[str, Any] = {}

        conn = self._open_connection(float(self.config.request_timeout_seconds))
        with self._conn_lock:
            self._active_conn = conn

        try:
            try:
                conn.connect()
            except (ConnectionRefusedError, TimeoutError, OSError) as exc:
                raise OllamaUnavailableError(
                    f"Could not connect to local Ollama server at {self.base_url}."
                ) from exc
            conn.request("POST", full_path, body=encoded, headers=headers)
            response = conn.getresponse()

            if response.status >= 400:
                detail = response.read().decode("utf-8", errors="replace").strip()
                if response.status == 404 and "not found" in detail.lower():
                    raise OllamaModelNotFoundError(
                        f"Requested Ollama model was not found: {detail}"
                    )
                raise OllamaResponseError(
                    f"Ollama returned HTTP {response.status} for /api/chat: {detail}"
                )

            while True:
                if effective_cancel.is_set():
                    raise OllamaCancelledError("Generation was cancelled.")
                raw_line = response.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise OllamaResponseError(
                        "Ollama returned malformed NDJSON during streaming."
                    ) from exc

                if not isinstance(event, dict):
                    raise OllamaResponseError("Ollama streamed an unexpected JSON value.")
                if "error" in event:
                    raise OllamaResponseError(f"Ollama streaming error: {event['error']}")

                message = event.get("message")
                if isinstance(message, dict):
                    token = message.get("content")
                    if isinstance(token, str) and token:
                        if first_token_s is None:
                            first_token_s = time.perf_counter() - start
                        chunks.append(token)
                        if on_token is not None:
                            on_token(token)

                if event.get("done") is True:
                    final_data = event
                    break
        except (OllamaCancelledError, OllamaUnavailableError):
            raise
        except TimeoutError as exc:
            raise OllamaTimeoutError(
                f"Ollama streaming timed out after {self.config.request_timeout_seconds}s."
            ) from exc
        except (ConnectionRefusedError, OSError) as exc:
            if effective_cancel.is_set():
                raise OllamaCancelledError("Generation was cancelled.") from exc
            raise OllamaUnavailableError(
                f"Lost connection to local Ollama server at {self.base_url}."
            ) from exc
        except (AttributeError, ValueError) as exc:
            # Cancelling closes the connection, and Python's reader can then trip over it.
            if effective_cancel.is_set():
                raise OllamaCancelledError("Generation was cancelled.") from exc
            raise
        finally:
            with self._conn_lock:
                if self._active_conn is conn:
                    self._active_conn = None
            conn.close()

        wall_time = time.perf_counter() - start
        return ChatResponse(
            content="".join(chunks),
            model=str(final_data.get("model") or payload["model"]),
            done=bool(final_data.get("done", True)),
            done_reason=final_data.get("done_reason"),
            timing=_extract_timing(final_data),
            first_token_s=first_token_s,
            wall_time_s=wall_time,
        )

    def cancel_generation(self) -> None:
        self._active_cancel.set()
        with self._conn_lock:
            conn = self._active_conn
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def unload_model(self, model_name: str | None = None) -> bool:
        target = model_name or self.config.model
        body = {"model": target, "keep_alive": 0}
        self._request_json(
            "POST",
            "/api/generate",
            body=body,
            timeout=self.config.connect_timeout_seconds,
        )
        logger.info("Requested unload for model '%s'.", target)
        return True


def find_ollama_executable() -> Path | None:
    """Locate the installed Ollama CLI executable without modifying system state."""
    on_path = shutil.which("ollama")
    if on_path:
        return Path(on_path)

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidate = Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe"
        if candidate.is_file():
            return candidate
    return None


def _tie_to_this_process(process: subprocess.Popen[bytes]) -> Any:
    """Let Windows end `process` and its children when JARVIS ends, even after a crash."""
    try:
        import win32job

        job = win32job.CreateJobObject(None, "")
        kind = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(job, kind)
        limits["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(job, kind, limits)
        win32job.AssignProcessToJobObject(job, int(process._handle))  # type: ignore[attr-defined]
        return job
    except Exception as exc:  # pywin32 missing or refused: closed on a normal exit only.
        logger.warning("Ollama could not be tied to JARVIS: %s", type(exc).__name__)
        return None


def server_manager_for(config: OllamaConfig) -> OllamaServerManager | None:
    """The manager used to start Ollama on demand, or None when that is turned off."""
    if not config.auto_start:
        return None
    return OllamaServerManager(urlparse(config.base_url).netloc)


class OllamaServerManager:
    """Manages an optional temporary loopback-only Ollama server started by this process.

    Never terminates pre-existing Ollama servers started by the user or system.
    """

    def __init__(self, host: str = "127.0.0.1:11434") -> None:
        self.host = host
        self._process: subprocess.Popen[bytes] | None = None
        self._job: Any = None
        self._lock = threading.Lock()

    @property
    def owns_process(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def startup_hint(self) -> str:
        exe = find_ollama_executable()
        if exe is not None:
            return f'Start Ollama locally with: "{exe}" serve'
        return "Install Ollama from https://ollama.com/ and run 'ollama serve'."

    def start_temporary(
        self, *, wait_seconds: float = 10.0, should_abort: Callable[[], bool] | None = None
    ) -> bool:
        """Start a temporary local-only server if none is running. Returns True if started.

        `should_abort` ends the wait early; the server keeps starting for the next request.
        """
        with self._lock:
            return self._start(wait_seconds, should_abort or (lambda: False))

    def _start(self, wait_seconds: float, should_abort: Callable[[], bool]) -> bool:
        client = OllamaClient(OllamaConfig(base_url=f"http://{self.host}"))
        if client.is_available():
            logger.info("Reusing already-running local Ollama server at http://%s.", self.host)
            return False

        if not self.owns_process:
            self._launch()
        process = self._process
        assert process is not None

        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if should_abort():
                raise OllamaCancelledError("Cancelled while Ollama was starting.")
            if client.is_available():
                logger.info("Started temporary local Ollama server (PID %d).", process.pid)
                return True
            if process.poll() is not None:  # It failed, or JARVIS is closing.
                self._process = None
                raise OllamaUnavailableError("Temporary Ollama server exited unexpectedly.")
            time.sleep(0.25)

        self.stop_temporary()
        raise OllamaTimeoutError("Timed out waiting for temporary Ollama server to start.")

    def _launch(self) -> None:
        exe = find_ollama_executable()
        if exe is None:
            raise OllamaUnavailableError("Ollama executable was not found on this machine.")

        env = os.environ.copy()
        env["OLLAMA_HOST"] = self.host
        env["OLLAMA_NO_CLOUD"] = "1"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        self._process = subprocess.Popen(
            [str(exe), "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=creationflags,
        )
        self._job = _tie_to_this_process(self._process)

    def stop_temporary(self) -> None:
        """Stop ONLY the Ollama process started by this manager instance."""
        if self._process is None:
            return
        if self._process.poll() is None:
            logger.info("Stopping temporary Ollama server (PID %d).", self._process.pid)
            if self._job is not None:
                import win32job

                win32job.TerminateJobObject(self._job, 0)  # Also ends its model process.
            else:
                self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._process = None
        self._job = None
