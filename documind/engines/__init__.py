"""Engine selection."""

from __future__ import annotations

import logging

from ..config import Settings, claude_credentials_available
from .base import Analysis, Engine, EngineError
from .rule_engine import RuleEngine

__all__ = ["Analysis", "Engine", "EngineError", "RuleEngine", "build_engine"]


def build_engine(settings: Settings) -> Engine:
    choice = settings.engine
    if choice == "claude" or (choice == "auto" and claude_credentials_available()):
        try:
            from .claude_engine import ClaudeEngine

            return ClaudeEngine(model=settings.model, effort=settings.effort)
        except ImportError:
            # The Claude SDK is optional (pip install anthropic); without it, run fully offline.
            logging.getLogger("documind").warning("anthropic package not installed; using the offline rule engine")
    return RuleEngine()
