"""Structured logging setup for the application."""

from __future__ import annotations

import logging
import sys
from app.config import settings


def configure_logging(level: str | None = None) -> logging.Logger:
    target_level = getattr(logging, (level or settings.log_level).upper(), logging.INFO)
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        root.addHandler(handler)
    root.setLevel(target_level)
    return logging.getLogger("resume_screener")


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)
