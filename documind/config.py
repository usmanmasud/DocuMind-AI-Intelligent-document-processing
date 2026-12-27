"""Runtime configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DOCUMIND_DATA_DIR", "data")).resolve())
    # "auto" uses Claude when credentials are configured, otherwise the rule engine.
    engine: str = field(default_factory=lambda: _env("DOCUMIND_ENGINE", "auto").lower())
    model: str = field(default_factory=lambda: _env("DOCUMIND_MODEL", "claude-opus-5-5"))
    effort: str = field(default_factory=lambda: _env("DOCUMIND_EFFORT", "medium"))
    # "open": anyone can create a workspace. "invite": only the first account; everyone else needs an invite.
    signup: str = field(default_factory=lambda: _env("DOCUMIND_SIGNUP", "open").lower())
    # Storage each workspace may use for uploaded files.
    workspace_quota_mb: int = field(default_factory=lambda: int(_env("DOCUMIND_WORKSPACE_QUOTA_MB", "200")))
    session_days: int = field(default_factory=lambda: int(_env("DOCUMIND_SESSION_DAYS", "30")))
    max_upload_mb: int = field(default_factory=lambda: int(_env("DOCUMIND_MAX_UPLOAD_MB", "25")))
    # Set on hosts whose disk is wiped on restart (e.g. free tiers): the UI then warns users.
    ephemeral: bool = field(default_factory=lambda: _env("DOCUMIND_EPHEMERAL", "").lower() in {"1", "true", "yes"})
    # Save data to a private Hugging Face dataset (for Hugging Face Spaces, whose disk is wiped on restart).
    hf_dataset: str = field(default_factory=lambda: _env("DOCUMIND_HF_DATASET"))
    hf_token: str = field(default_factory=lambda: _env("DOCUMIND_HF_TOKEN") or _env("HF_TOKEN"))
    sync_interval: float = field(default_factory=lambda: float(_env("DOCUMIND_SYNC_INTERVAL", "60")))

    samples_dir: Path = field(default_factory=lambda: Path(_env("DOCUMIND_SAMPLES_DIR", "samples")).resolve())

    @property
    def db_path(self) -> Path:
        return self.data_dir / "documind.db"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def on_hf_space(self) -> bool:
        return bool(_env("SPACE_ID"))

    def ensure_dirs(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)


def claude_credentials_available() -> bool:
    return bool(_env("ANTHROPIC_API_KEY") or _env("ANTHROPIC_AUTH_TOKEN") or _env("ANTHROPIC_PROFILE"))
