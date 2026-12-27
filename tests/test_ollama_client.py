"""Offline tests for OllamaClient using an ephemeral local mock HTTP server."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from jarvis.ai.ollama_client import OllamaClient
from jarvis.core.config import OllamaConfig
from jarvis.core.exceptions import (
    OllamaCancelledError,
    OllamaModelNotFoundError,
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
    SecurityPolicyError,
)
from jarvis.core.types import ChatMessage


class _MockState:
    def __init__(self) -> None:
        self.last_chat_payload: dict[str, Any] = {}
        self.last_generate_payload: dict[str, Any] = {}
        self.requested_paths: list[str] = []
        self.mode: str = "ok"


def _make_server(state: _MockState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            state.requested_paths.append(self.path)
            if self.path == "/api/version":
                self._send_json(200, {"version": "0.40.26"})
            elif self.path == "/api/tags":
                if state.mode == "bad_json":
                    self._send_raw(200, b"{not json")
                    return
                self._send_json(
                    200,
                    {
                        "models": [
                            {
                                "name": "qwen3.5:4b",
                                "size": 3324173934,
                                "details": {
                                    "parameter_size": "4.2B",
                                    "quantization_level": "Q4_K_M",
                                    "family": "qwen35",
                                    "format": "gguf",
                                },
                            }
                        ]
                    },
                )
            elif self.path == "/api/ps":
                self._send_json(
                    200,
                    {
                        "models": [
                            {
                                "name": "qwen3.5:4b",
                                "size": 3080000000,
                                "size_vram": 0,
                                "expires_at": "2099-01-01T00:00:00Z",
                            }
                        ]
                    },
                )
            else:
                self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            state.requested_paths.append(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/api/generate":
                state.last_generate_payload = body
                self._send_json(200, {"done": True})
                return

            if self.path != "/api/chat":
                self._send_json(404, {"error": "not found"})
                return

            state.last_chat_payload = body
            if state.mode == "timeout":
                time.sleep(2.5)
                return
            if state.mode == "missing_model":
                self._send_json(404, {"error": "model 'missing:1b' not found"})
                return
            if state.mode == "bad_json":
                self._send_raw(200, b"corrupted")
                return

            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                chunks = [
                    {
                        "model": "qwen3.5:4b",
                        "message": {"role": "assistant", "content": "Tok"},
                        "done": False,
                    },
                    {
                        "model": "qwen3.5:4b",
                        "message": {"role": "assistant", "content": "yo."},
                        "done": False,
                    },
                    {
                        "model": "qwen3.5:4b",
                        "message": {"role": "assistant", "content": ""},
                        "done": True,
                        "done_reason": "stop",
                        "total_duration": 1_200_000_000,
                        "load_duration": 0,
                        "prompt_eval_count": 12,
                        "prompt_eval_duration": 200_000_000,
                        "eval_count": 2,
                        "eval_duration": 250_000_000,
                    },
                ]
                for idx, chunk in enumerate(chunks):
                    if state.mode == "slow_stream" and idx > 0:
                        time.sleep(0.15)
                    self.wfile.write((json.dumps(chunk) + "\n").encode("utf-8"))
                    self.wfile.flush()
            else:
                self._send_json(
                    200,
                    {
                        "model": "qwen3.5:4b",
                        "message": {"role": "assistant", "content": "Tokyo."},
                        "done": True,
                        "done_reason": "stop",
                        "eval_count": 2,
                        "eval_duration": 200_000_000,
                    },
                )

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self._send_raw(code, raw)

        def _send_raw(self, code: int, raw: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def test_ollama_client_rejects_remote_url() -> None:
    with pytest.raises(SecurityPolicyError):
        OllamaClient(OllamaConfig(base_url="https://example.com"))


def test_ollama_discovery_and_metadata() -> None:
    state = _MockState()
    server, url = _make_server(state)
    try:
        client = OllamaClient(OllamaConfig(base_url=url))
        assert client.is_available() is True
        assert client.get_version() == "0.40.26"
        models = client.list_models()
        assert len(models) == 1
        assert models[0].name == "qwen3.5:4b"
        assert client.model_exists("qwen3.5:4b") is True
        assert client.model_exists("nonexistent:9b") is False
        assert client.is_model_loaded("qwen3.5:4b") is True
        assert "/api/pull" not in state.requested_paths
    finally:
        server.shutdown()
        server.server_close()


def test_ollama_chat_sends_expected_parameters() -> None:
    state = _MockState()
    server, url = _make_server(state)
    try:
        client = OllamaClient(
            OllamaConfig(
                base_url=url,
                model="qwen3.5:4b",
                context_length=2048,
                temperature=0.0,
                max_tokens=64,
                thinking=False,
                keep_alive="2m",
            )
        )
        resp = client.chat([ChatMessage(role="user", content="Capital of Japan?")])
        assert resp.content == "Tokyo."
        assert state.last_chat_payload["think"] is False
        assert state.last_chat_payload["stream"] is False
        assert state.last_chat_payload["options"] == {
            "num_ctx": 2048,
            "temperature": 0.0,
            "num_predict": 64,
        }
        assert state.last_chat_payload["keep_alive"] == "2m"
    finally:
        server.shutdown()
        server.server_close()


def test_ollama_stream_chat_and_unload() -> None:
    state = _MockState()
    server, url = _make_server(state)
    try:
        client = OllamaClient(OllamaConfig(base_url=url))
        tokens: list[str] = []
        resp = client.stream_chat(
            [ChatMessage(role="user", content="Capital of Japan?")],
            on_token=tokens.append,
        )
        assert "".join(tokens) == "Tokyo."
        assert resp.content == "Tokyo."
        assert resp.first_token_s is not None
        assert resp.timing.eval_count == 2
        assert resp.timing.tokens_per_second == pytest.approx(8.0)

        assert client.unload_model("qwen3.5:4b") is True
        assert state.last_generate_payload == {"model": "qwen3.5:4b", "keep_alive": 0}
    finally:
        server.shutdown()
        server.server_close()


def test_ollama_stream_cancellation() -> None:
    state = _MockState()
    state.mode = "slow_stream"
    server, url = _make_server(state)
    try:
        client = OllamaClient(OllamaConfig(base_url=url))
        cancel = threading.Event()

        def _on_first(_: str) -> None:
            cancel.set()

        with pytest.raises(OllamaCancelledError):
            client.stream_chat(
                [ChatMessage(role="user", content="Hi")],
                on_token=_on_first,
                cancel_event=cancel,
            )
    finally:
        server.shutdown()
        server.server_close()


def test_ollama_errors_offline_missing_timeout_malformed() -> None:
    offline = OllamaClient(OllamaConfig(base_url="http://127.0.0.1:1", connect_timeout_seconds=1))
    assert offline.is_available() is False
    with pytest.raises(OllamaUnavailableError):
        offline.get_version()

    state = _MockState()
    server, url = _make_server(state)
    try:
        client = OllamaClient(
            OllamaConfig(base_url=url, request_timeout_seconds=1, connect_timeout_seconds=1)
        )
        state.mode = "missing_model"
        with pytest.raises(OllamaModelNotFoundError):
            client.chat([ChatMessage(role="user", content="Hi")], model="missing:1b")

        state.mode = "bad_json"
        with pytest.raises(OllamaResponseError):
            client.list_models()
        with pytest.raises(OllamaResponseError):
            client.chat([ChatMessage(role="user", content="Hi")])

        state.mode = "timeout"
        with pytest.raises(OllamaTimeoutError):
            client.chat([ChatMessage(role="user", content="Hi")])
    finally:
        server.shutdown()
        server.server_close()
