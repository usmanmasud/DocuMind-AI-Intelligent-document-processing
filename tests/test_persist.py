"""Saving to and restoring from a Hugging Face dataset (with an in-memory stand-in for the Hub)."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import login, signup, upload
from documind.engines import RuleEngine
from documind.main import create_app
from documind.persist import HubSync


class FakeHub:
    """Implements the few HfApi calls HubSync uses, storing files in memory."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.commits = 0
        self.private = None
        self.fail = False
        self._downloads = Path(tempfile.mkdtemp())

    def create_repo(self, repo_id, repo_type=None, private=None, exist_ok=False):
        if self.fail:
            raise ConnectionError("network unreachable")
        assert repo_type == "dataset"
        self.private = private

    def list_repo_files(self, repo_id, repo_type=None):
        return list(self.files)

    def hf_hub_download(self, repo_id, filename, repo_type=None):
        path = self._downloads / filename.replace("/", "__")
        path.write_bytes(self.files[filename])
        return str(path)

    def create_commit(self, repo_id, operations, repo_type=None, commit_message=""):
        if self.fail:
            raise ConnectionError("network unreachable")
        for op in operations:
            if type(op).__name__ == "CommitOperationDelete":
                del self.files[op.path_in_repo]
            else:
                self.files[op.path_in_repo] = Path(op.path_or_fileobj).read_bytes()
        self.commits += 1


def make_app(settings, hub_api):
    hub = HubSync("someone/documind-data", "token", settings.data_dir, api=hub_api)
    return create_app(settings, engine=RuleEngine(), hub=hub), hub


def test_data_survives_a_wiped_disk(settings, samples):
    remote = FakeHub()
    app, hub = make_app(settings, remote)
    assert remote.private is True
    with TestClient(app) as client:
        signup(client)
        assert client.get("/api/health").json()["storage"] == "huggingface"
        doc_id = upload(client, samples / "invoice_acme_INV-2041.pdf").json()["documents"][0]["id"]
        client.patch(f"/api/documents/{doc_id}", json={"fields": {"vendor_name": "Acme Edited"}})
        assert hub.sync() is True
        assert hub.sync() is False  # nothing changed since
    app.state.db.close()
    assert "documind.db" in remote.files
    assert sum(f.startswith("uploads/") for f in remote.files) == 1

    # The Space restarts: the disk is wiped and a new process starts.
    shutil.rmtree(settings.data_dir)
    app2, hub2 = make_app(settings, remote)
    with TestClient(app2) as client:
        login(client)
        doc = client.get(f"/api/documents/{doc_id}").json()
        assert doc["fields"]["vendor_name"] == "Acme Edited"
        original = client.get(f"/api/documents/{doc_id}/file")
        assert original.status_code == 200
        assert original.content == (samples / "invoice_acme_INV-2041.pdf").read_bytes()
        audit = client.get(f"/api/documents/{doc_id}/audit").json()
        assert {"uploaded", "fields_updated"} <= {e["action"] for e in audit}

        # Deleting a document removes its file from the saved copy too.
        assert client.delete(f"/api/documents/{doc_id}").status_code in (200, 204)
        assert hub2.sync() is True
    app2.state.db.close()
    assert not any(f.startswith("uploads/") for f in remote.files)


def test_shutdown_saves_pending_changes(settings, samples):
    remote = FakeHub()
    app, _ = make_app(settings, remote)
    with TestClient(app) as client:  # leaving the block runs the app's shutdown
        signup(client)
        upload(client, samples / "receipt_officemart.txt")
        assert remote.commits == 0  # the timer has not fired yet
    app.state.db.close()
    assert remote.commits == 1 and sum(f.startswith("uploads/") for f in remote.files) == 1


def test_failed_restore_never_overwrites_saved_data(settings, samples, monkeypatch):
    remote = FakeHub()
    remote.files["documind.db"] = b"previously saved database"
    remote.fail = True
    monkeypatch.setattr("documind.persist.time.sleep", lambda s: None)
    app, hub = make_app(settings, remote)
    assert hub.enabled is False
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["ephemeral_storage"] is True and health["storage"] == "temporary"
        assert "restore failed" in health["storage_error"]
        signup(client)
        upload(client, samples / "receipt_officemart.txt")
        remote.fail = False
        assert hub.sync() is False
    app.state.db.close()
    assert remote.files == {"documind.db": b"previously saved database"} and remote.commits == 0


def test_failed_save_is_retried(settings, samples):
    remote = FakeHub()
    app, hub = make_app(settings, remote)
    with TestClient(app) as client:
        signup(client)
        upload(client, samples / "receipt_officemart.txt")
        remote.fail = True
        assert hub.sync() is False and "save failed" in hub.last_error
        remote.fail = False
        assert hub.sync() is True and hub.last_error is None
    app.state.db.close()


def test_hf_space_without_saving_warns_users(settings, monkeypatch):
    monkeypatch.setenv("SPACE_ID", "someone/documind")
    app = create_app(settings, engine=RuleEngine())
    with TestClient(app) as client:
        health = client.get("/api/health").json()
    app.state.db.close()
    assert health["ephemeral_storage"] is True and health["storage"] == "temporary"


@pytest.mark.parametrize("token", ["", "hf_x"])
def test_settings_read_hf_env(monkeypatch, token):
    from documind.config import Settings

    monkeypatch.setenv("DOCUMIND_HF_DATASET", "someone/data")
    monkeypatch.delenv("DOCUMIND_HF_TOKEN", raising=False)
    monkeypatch.setenv("HF_TOKEN", token)
    s = Settings()
    assert s.hf_dataset == "someone/data" and s.hf_token == token
