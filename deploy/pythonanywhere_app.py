"""Entry point for PythonAnywhere: loads settings from ~/.documind.env, then builds the app.

PythonAnywhere starts it with:
    uvicorn --app-dir ~/documind/deploy --uds $DOMAIN_SOCKET pythonanywhere_app:app
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = Path(os.environ.get("DOCUMIND_ENV_FILE", Path.home() / ".documind.env"))


def load_env_file(path: Path) -> None:
    """Read KEY=VALUE lines; values already in the environment win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_env_file(ENV_FILE)
os.environ.setdefault("DOCUMIND_DATA_DIR", str(Path.home() / "documind-data"))
os.environ.setdefault("DOCUMIND_SAMPLES_DIR", str(ROOT / "samples"))
sys.path.insert(0, str(ROOT))

from documind.main import create_app  # noqa: E402

app = create_app()
