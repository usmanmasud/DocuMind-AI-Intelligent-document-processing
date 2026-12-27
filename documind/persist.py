"""Keep DocuMind's data in a private Hugging Face dataset repository.

Free Hugging Face Spaces wipe their disk whenever the Space restarts or wakes from sleep. When
DOCUMIND_HF_DATASET and a token are set, DocuMind restores the database and uploaded files from that
dataset at startup, then saves changes back every DOCUMIND_SYNC_INTERVAL seconds and at shutdown.

Repository layout: ``documind.db`` (a consistent SQLite backup) and ``uploads/<file>``.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("documind.persist")

DB_NAME = "documind.db"
UPLOADS = "uploads"


def _describe(exc: Exception) -> str:
    """A short, readable reason for the UI banner."""
    text = str(exc)
    if "401" in text or "403" in text:
        return "the Hugging Face token was rejected; it needs Write access"
    first = text.strip().splitlines()[0] if text.strip() else type(exc).__name__
    return first[:200]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _default_api(token: str) -> Any:
    from huggingface_hub import HfApi  # imported lazily: only needed when syncing is configured

    return HfApi(token=token)


class HubSync:
    """Restore from and save to a Hugging Face dataset repository."""

    def __init__(self, repo_id: str, token: str, data_dir: Path, interval: float = 60, api: Any = None):
        self.repo_id = repo_id
        self.data_dir = Path(data_dir)
        self.interval = max(10.0, float(interval))
        self.api = api if api is not None else _default_api(token)
        self.db: Any = None
        self.enabled = False          # becomes True only after a successful restore
        self.last_sync: float | None = None
        self.last_error: str | None = None
        self._db_hash: str | None = None
        self._remote_uploads: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- startup -----------------------------------------------------------

    def restore(self, attempts: int = 3, delay: float = 5) -> bool:
        """Download saved data into data_dir. Returns False (and leaves syncing off) if it fails.

        Syncing stays off after a failed restore so an empty database can never overwrite saved data.
        """
        for attempt in range(1, attempts + 1):
            try:
                self._restore_once()
                self.enabled = True
                self.last_error = None
                return True
            except Exception as exc:  # network errors, bad token, ...
                self.last_error = f"restore failed: {_describe(exc)}"
                log.warning("Restoring data from %s failed (attempt %d/%d): %s", self.repo_id, attempt, attempts, exc)
                if attempt < attempts:
                    time.sleep(delay)
        log.error("Could not restore data from %s; changes will NOT be saved this run.", self.repo_id)
        return False

    def _restore_once(self) -> None:
        self.api.create_repo(self.repo_id, repo_type="dataset", private=True, exist_ok=True)
        files = set(self.api.list_repo_files(self.repo_id, repo_type="dataset"))
        uploads_dir = self.data_dir / UPLOADS
        uploads_dir.mkdir(parents=True, exist_ok=True)
        wanted = [f for f in files if f == DB_NAME or (f.startswith(UPLOADS + "/") and f.count("/") == 1)]
        for name in wanted:
            target = self.data_dir / name
            if name != DB_NAME and target.exists():
                continue  # uploads never change once stored
            downloaded = self.api.hf_hub_download(self.repo_id, name, repo_type="dataset")
            tmp = target.with_name(target.name + ".part")
            shutil.copyfile(downloaded, tmp)
            if name == DB_NAME:
                for suffix in ("-wal", "-shm"):  # stale WAL files would not match the restored database
                    target.with_name(target.name + suffix).unlink(missing_ok=True)
            tmp.replace(target)
        self._remote_uploads = {f.split("/", 1)[1] for f in wanted if f != DB_NAME}
        restored_db = self.data_dir / DB_NAME
        self._db_hash = _sha256(restored_db) if DB_NAME in files and restored_db.exists() else None
        log.info("Restored %s from %s (%d uploaded files)", "database" if self._db_hash else "nothing",
                 self.repo_id, len(self._remote_uploads))

    # -- saving ------------------------------------------------------------

    def attach(self, db: Any) -> None:
        self.db = db

    def sync(self) -> bool:
        """Save changes now. Returns True when a commit was made."""
        if not self.enabled or self.db is None:
            return False
        from huggingface_hub import CommitOperationAdd, CommitOperationDelete

        with self._lock, tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / DB_NAME
            with self.db.lock:
                target = sqlite3.connect(str(snapshot))
                try:
                    self.db.conn.backup(target)
                finally:
                    target.close()
            db_hash = _sha256(snapshot)

            uploads_dir = self.data_dir / UPLOADS
            local = {p.name for p in uploads_dir.iterdir() if p.is_file() and not p.name.endswith(".part")} \
                if uploads_dir.exists() else set()
            added = sorted(local - self._remote_uploads)
            removed = sorted(self._remote_uploads - local)

            ops: list[Any] = [CommitOperationAdd(f"{UPLOADS}/{n}", str(uploads_dir / n)) for n in added]
            ops += [CommitOperationDelete(f"{UPLOADS}/{n}") for n in removed]
            if db_hash != self._db_hash:
                ops.append(CommitOperationAdd(DB_NAME, str(snapshot)))
            if not ops:
                return False
            try:
                self.api.create_commit(self.repo_id, ops, repo_type="dataset",
                                       commit_message=f"DocuMind data: {len(added)} added, {len(removed)} removed")
            except Exception as exc:
                self.last_error = f"save failed: {_describe(exc)}"
                log.warning("Saving data to %s failed (will retry): %s", self.repo_id, exc)
                return False
            self._db_hash = db_hash
            self._remote_uploads = local
            self.last_sync = time.time()
            self.last_error = None
            log.info("Saved data to %s (%d files added, %d removed)", self.repo_id, len(added), len(removed))
            return True

    # -- background loop ---------------------------------------------------

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="documind-hub-sync", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.sync()
            except Exception:  # keep the loop alive whatever happens
                log.exception("Unexpected error while saving data")

    def stop(self) -> None:
        """Stop the loop and save one last time."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        try:
            self.sync()
        except Exception:
            log.exception("Final save failed")

    def status(self) -> dict[str, Any]:
        return {"repo": self.repo_id, "active": self.enabled, "last_sync": self.last_sync,
                "error": self.last_error}
