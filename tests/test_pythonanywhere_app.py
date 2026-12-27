"""The PythonAnywhere entry point reads its settings file and builds the app."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy"))


def test_entry_point_uses_settings_file(tmp_path, monkeypatch):
    env = tmp_path / "documind.env"
    env.write_text(f"# settings\nDOCUMIND_API_KEY=pa-key\nDOCUMIND_DATA_DIR={tmp_path / 'data'}\n"
                   "DOCUMIND_ENGINE=rules\n", encoding="utf-8")
    monkeypatch.setenv("DOCUMIND_ENV_FILE", str(env))
    for key in ("DOCUMIND_API_KEY", "DOCUMIND_DATA_DIR", "DOCUMIND_ENGINE"):
        monkeypatch.delenv(key, raising=False)
    sys.modules.pop("pythonanywhere_app", None)
    module = importlib.import_module("pythonanywhere_app")
    try:
        with TestClient(module.app) as client:
            assert client.get("/api/health").json()["storage"] == "disk"
            assert client.get("/api/stats").status_code == 401
            assert client.get("/api/stats", headers={"X-API-Key": "pa-key"}).status_code == 200
        assert (tmp_path / "data" / "documind.db").exists()
    finally:
        module.app.state.db.close()
        sys.modules.pop("pythonanywhere_app", None)
