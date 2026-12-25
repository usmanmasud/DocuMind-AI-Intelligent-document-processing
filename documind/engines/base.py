"""Engine interface shared by the Claude engine and the offline rule engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass
class Analysis:
    doc_type: str
    confidence: float
    summary: str
    fields: dict[str, Any]
    field_confidence: dict[str, float] = field(default_factory=dict)
    engine: str = ""
    notes: list[str] = field(default_factory=list)


class EngineError(RuntimeError):
    """Raised when an engine cannot analyse a document."""


class Engine(Protocol):
    name: str

    def analyze(self, text: str, file_path: Path | None = None, media_type: str | None = None) -> Analysis: ...
