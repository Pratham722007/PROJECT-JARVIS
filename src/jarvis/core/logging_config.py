"""Centralized rotating logging setup with privacy-safe defaults."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from jarvis.core.config import LoggingConfig

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(
    logging_config: LoggingConfig,
    logs_dir: Path,
    *,
    console_level: str | None = None,
) -> logging.Logger:
    """Configure the 'jarvis' logger with optional rotating file output.

    By default, console logging stays at WARNING so normal CLI chat output remains
    clean, while the rotating file handler records INFO+ operational events without
    conversation content.
    """
    logger = logging.getLogger("jarvis")
    logger.setLevel(getattr(logging, logging_config.level, logging.INFO))
    logger.propagate = False

    # Close and clear existing handlers to avoid duplicate records when reconfigured.
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)

    effective_console = console_level or (
        "DEBUG" if logging_config.level == "DEBUG" else "WARNING"
    )
    if sys.stderr is not None:  # Background mode has no console.
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setLevel(getattr(logging, effective_console, logging.WARNING))
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

    if logging_config.log_to_file:
        try:
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_path = logs_dir / "jarvis.log"
            file_handler = RotatingFileHandler(
                filename=log_path,
                maxBytes=logging_config.max_file_size_mb * 1024 * 1024,
                backupCount=logging_config.backup_count,
                encoding="utf-8",
            )
            file_handler.setLevel(getattr(logging, logging_config.level, logging.INFO))
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError as exc:
            logger.warning("File logging disabled (unable to open log directory): %s", exc)

    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger under 'jarvis'."""
    if name.startswith("jarvis"):
        return logging.getLogger(name)
    return logging.getLogger(f"jarvis.{name}")
