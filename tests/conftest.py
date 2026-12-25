from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from documind.config import Settings  # noqa: E402
from documind.engines import RuleEngine  # noqa: E402
from documind.main import create_app  # noqa: E402


@pytest.fixture(scope="session")
def samples(tmp_path_factory) -> Path:
    from make_samples import generate

    out = tmp_path_factory.mktemp("samples")
    generate(out)
    return out


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings()
    s.data_dir = tmp_path / "data"
    s.engine = "rules"
    s.api_key = ""
    return s


@pytest.fixture
def client(settings):
    from fastapi.testclient import TestClient

    app = create_app(settings, engine=RuleEngine())
    with TestClient(app) as c:
        yield c
    app.state.db.close()


def upload(client, *paths: Path):
    files = [("files", (p.name, p.read_bytes())) for p in paths]
    return client.post("/api/documents", files=files)
