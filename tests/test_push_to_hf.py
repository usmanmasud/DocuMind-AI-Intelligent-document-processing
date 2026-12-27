"""The Hugging Face publish script, against a fake account."""

from __future__ import annotations

import sys
from pathlib import Path

import huggingface_hub

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy"))
import push_to_hf  # noqa: E402


class FakeApi:
    instances: list["FakeApi"] = []
    existing: set[str] = set()

    def __init__(self, token=None):
        self.token, self.repos, self.secrets, self.variables, self.commits = token, [], {}, {}, []
        FakeApi.instances.append(self)

    def whoami(self):
        return {"name": "Ada_Lab"}

    def repo_exists(self, repo_id, repo_type=None):
        return repo_id in self.existing

    def create_repo(self, repo_id, repo_type=None, space_sdk=None, private=None, exist_ok=False):
        self.repos.append((repo_id, repo_type, space_sdk, private))

    def add_space_secret(self, repo_id, key, value, description=None):
        self.secrets[key] = value

    def add_space_variable(self, repo_id, key, value, description=None):
        self.variables[key] = value

    def list_repo_files(self, repo_id, repo_type=None):
        return [".gitattributes", "README.md", "old_file.py"]

    def create_commit(self, repo_id, operations, repo_type=None, commit_message=""):
        self.commits.append((repo_id, list(operations)))


def run(monkeypatch, *args):
    FakeApi.instances.clear()
    monkeypatch.setattr(huggingface_hub, "HfApi", FakeApi)
    assert push_to_hf.main(["--token", "hf_secret", *args]) == 0
    return FakeApi.instances[-1]


def test_first_deploy_creates_space_dataset_and_settings(monkeypatch, capsys):
    FakeApi.existing = set()
    api = run(monkeypatch)
    assert ("Ada_Lab/documind", "space", "docker", False) in api.repos
    assert ("Ada_Lab/documind-data", "dataset", None, True) in api.repos
    assert len(api.secrets["DOCUMIND_API_KEY"]) == 32 and api.secrets["DOCUMIND_HF_TOKEN"] == "hf_secret"
    assert api.variables == {"DOCUMIND_HF_DATASET": "Ada_Lab/documind-data", "DOCUMIND_ENGINE": "rules"}

    (space, ops), = api.commits
    added = {op.path_in_repo: op for op in ops if type(op).__name__ == "CommitOperationAdd"}
    deleted = {op.path_in_repo for op in ops if type(op).__name__ == "CommitOperationDelete"}
    assert {"Dockerfile", "requirements.txt", "run.py", "documind/main.py", "documind/persist.py",
            "documind/static/app.js", "README.md"} <= set(added)
    assert any(p.startswith("samples/") for p in added)
    assert not any("__pycache__" in p or p.startswith(("tests/", "data/", ".venv/")) for p in added)
    assert deleted == {"old_file.py"}
    assert b"\r\n" not in added["Dockerfile"].path_or_fileobj
    assert isinstance(next(op for p, op in added.items() if p.endswith(".png")).path_or_fileobj, str)
    readme = added["README.md"].path_or_fileobj.decode()
    assert readme.startswith("---\n") and "sdk: docker" in readme and "app_port: 8000" in readme

    out = capsys.readouterr().out
    assert "https://ada-lab-documind.hf.space" in out and api.secrets["DOCUMIND_API_KEY"] in out


def test_update_keeps_the_api_key(monkeypatch, capsys):
    FakeApi.existing = {"Ada_Lab/documind"}
    api = run(monkeypatch)
    assert "DOCUMIND_API_KEY" not in api.secrets and "unchanged" in capsys.readouterr().out
    assert run(monkeypatch, "--new-api-key").secrets["DOCUMIND_API_KEY"]
