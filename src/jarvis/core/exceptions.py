"""Custom exception hierarchy for JARVIS."""

from __future__ import annotations


class JarvisError(Exception):
    """Base exception for all JARVIS-specific errors."""


class ConfigError(JarvisError):
    """Raised when configuration is invalid, malformed, or unsafe."""


class SecurityPolicyError(JarvisError):
    """Raised when an action, endpoint, or request violates security policy."""


class ValidationError(JarvisError):
    """Raised when a proposed command payload fails schema validation."""


class OllamaError(JarvisError):
    """Base exception for local Ollama communication errors."""


class OllamaUnavailableError(OllamaError):
    """Raised when the local Ollama server cannot be reached."""


class OllamaModelNotFoundError(OllamaError):
    """Raised when a requested model is not installed locally."""


class OllamaTimeoutError(OllamaError):
    """Raised when an Ollama request exceeds its configured timeout."""


class OllamaResponseError(OllamaError):
    """Raised when Ollama returns an HTTP error or malformed response."""


class OllamaCancelledError(OllamaError):
    """Raised when streaming generation is cancelled by the user."""


class InsufficientMemoryError(JarvisError):
    """Raised when available system RAM is too low to safely load a model."""


class ConcurrencyLimitError(JarvisError):
    """Raised when a second AI generation is attempted while one is active."""
