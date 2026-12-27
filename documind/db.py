"""SQLite persistence: workspaces, users and sessions, documents, routing rules and the audit log.

Every document, rule and audit entry belongs to one workspace (a customer organisation); queries take the
workspace id so one organisation can never see another's data.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .routing import DEFAULT_RULES

SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_login_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_users_ws ON users(workspace_id);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS links (
    token_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL,            -- 'invite' or 'reset'
    workspace_id TEXT NOT NULL,
    user_id TEXT,                  -- reset: whose password
    email TEXT,                    -- invite: who is invited
    role TEXT,                     -- invite: their role
    created_by TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);

CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    prefix TEXT NOT NULL,
    created_by TEXT,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    workspace_id TEXT,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    media_type TEXT,
    size_bytes INTEGER,
    sha256 TEXT,
    page_count INTEGER,
    status TEXT NOT NULL,
    doc_type TEXT,
    confidence REAL,
    summary TEXT,
    text TEXT,
    fields TEXT,
    field_confidence TEXT,
    validation TEXT,
    validation_status TEXT,
    queue TEXT,
    routing_rule TEXT,
    engine TEXT,
    notes TEXT,
    error TEXT,
    duplicate_of TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    processed_at TEXT,
    reviewed_by TEXT,
    review_comment TEXT,
    uploaded_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_documents_queue ON documents(queue);
CREATE INDEX IF NOT EXISTS idx_documents_sha ON documents(sha256);

CREATE TABLE IF NOT EXISTS routing_rules (
    id TEXT PRIMARY KEY,
    workspace_id TEXT,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL,
    queue TEXT NOT NULL,
    conditions TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT,
    document_id TEXT,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    user_id TEXT,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_doc ON audit_log(document_id);
"""

# Columns added after the first release; older databases are upgraded in place.
MIGRATIONS = {
    "documents": {"workspace_id": "TEXT", "uploaded_by": "TEXT"},
    "routing_rules": {"workspace_id": "TEXT"},
    "audit_log": {"workspace_id": "TEXT", "user_id": "TEXT"},
}
POST_MIGRATION = """
CREATE INDEX IF NOT EXISTS idx_documents_ws ON documents(workspace_id, created_at);
CREATE INDEX IF NOT EXISTS idx_rules_ws ON routing_rules(workspace_id);
CREATE INDEX IF NOT EXISTS idx_audit_ws ON audit_log(workspace_id, id);
"""

JSON_COLUMNS = {"fields", "field_confidence", "validation", "notes"}
USER_PUBLIC = ("id", "workspace_id", "email", "name", "role", "active", "created_at", "last_login_at")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def later(**delta: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat(timespec="seconds")


def _new_id(n: int = 12) -> str:
    return uuid.uuid4().hex[:n]


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript(SCHEMA)
            for table, cols in MIGRATIONS.items():
                have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                for col, decl in cols.items():
                    if col not in have:
                        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            self.conn.executescript(POST_MIGRATION)
            self.conn.commit()

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def _one(self, sql: str, params: Any = ()) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(sql, params).fetchone()

    def _all(self, sql: str, params: Any = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def _run(self, sql: str, params: Any = ()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur.rowcount

    # -- workspaces and users ----------------------------------------------

    def create_workspace_with_owner(self, workspace_name: str, name: str, email: str,
                                    password_hash: str) -> tuple[dict[str, Any], dict[str, Any]]:
        ws_id, user_id, ts = _new_id(), _new_id(), now()
        with self.lock:
            first = self.conn.execute("SELECT 1 FROM workspaces LIMIT 1").fetchone() is None
            self.conn.execute("INSERT INTO workspaces (id, name, created_at) VALUES (?,?,?)", (ws_id, workspace_name, ts))
            self.conn.execute(
                "INSERT INTO users (id, workspace_id, email, name, role, password_hash, created_at) VALUES (?,?,?,?,?,?,?)",
                (user_id, ws_id, email, name, "owner", password_hash, ts))
            if first:
                # Data created before accounts existed belongs to the first workspace.
                for table in ("documents", "routing_rules", "audit_log"):
                    self.conn.execute(f"UPDATE {table} SET workspace_id = ? WHERE workspace_id IS NULL", (ws_id,))
            if not self.conn.execute("SELECT 1 FROM routing_rules WHERE workspace_id = ? LIMIT 1", (ws_id,)).fetchone():
                for rule in DEFAULT_RULES:
                    self._insert_rule(ws_id, rule)
            self.conn.commit()
        return self.get_workspace(ws_id), self.get_user(user_id)  # type: ignore[return-value]

    def get_workspace(self, ws_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM workspaces WHERE id = ?", (ws_id,))
        return dict(row) if row else None

    def rename_workspace(self, ws_id: str, name: str) -> None:
        self._run("UPDATE workspaces SET name = ? WHERE id = ?", (name, ws_id))

    def count_workspaces(self) -> int:
        return self._one("SELECT COUNT(*) FROM workspaces")[0]  # type: ignore[index]

    def add_user(self, ws_id: str, name: str, email: str, role: str, password_hash: str) -> dict[str, Any]:
        user_id = _new_id()
        self._run("INSERT INTO users (id, workspace_id, email, name, role, password_hash, created_at) VALUES (?,?,?,?,?,?,?)",
                  (user_id, ws_id, email, name, role, password_hash, now()))
        return self.get_user(user_id)  # type: ignore[return-value]

    @staticmethod
    def _user(row: sqlite3.Row | None, secret: bool = False) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["active"] = bool(d["active"])
        return d if secret else {k: d[k] for k in USER_PUBLIC}

    def get_user(self, user_id: str, secret: bool = False) -> dict[str, Any] | None:
        return self._user(self._one("SELECT * FROM users WHERE id = ?", (user_id,)), secret)

    def get_user_by_email(self, email: str, secret: bool = False) -> dict[str, Any] | None:
        return self._user(self._one("SELECT * FROM users WHERE email = ?", (email,)), secret)

    def list_users(self, ws_id: str) -> list[dict[str, Any]]:
        rows = self._all("SELECT * FROM users WHERE workspace_id = ? ORDER BY active DESC, created_at", (ws_id,))
        return [self._user(r) for r in rows]  # type: ignore[misc]

    def update_user(self, user_id: str, **values: Any) -> dict[str, Any] | None:
        allowed = {"name", "role", "password_hash", "active", "last_login_at"}
        values = {k: (int(v) if k == "active" else v) for k, v in values.items() if k in allowed}
        if values:
            sets = ", ".join(f"{k} = ?" for k in values)
            self._run(f"UPDATE users SET {sets} WHERE id = ?", [*values.values(), user_id])
        return self.get_user(user_id)

    def count_owners(self, ws_id: str) -> int:
        return self._one("SELECT COUNT(*) FROM users WHERE workspace_id = ? AND role = 'owner' AND active = 1",
                         (ws_id,))[0]  # type: ignore[index]

    # -- sessions ----------------------------------------------------------

    def create_session(self, token_hash: str, user_id: str, days: int = 30) -> None:
        self._run("INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                  (token_hash, user_id, now(), later(days=days)))

    def session_user(self, token_hash: str) -> dict[str, Any] | None:
        row = self._one(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.expires_at > ? AND u.active = 1", (token_hash, now()))
        return self._user(row)

    def delete_session(self, token_hash: str) -> None:
        self._run("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def delete_user_sessions(self, user_id: str, keep: str | None = None) -> None:
        self._run("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (user_id, keep or ""))

    def purge_expired(self) -> None:
        ts = now()
        self._run("DELETE FROM sessions WHERE expires_at <= ?", (ts,))
        self._run("DELETE FROM links WHERE expires_at <= ? AND used_at IS NULL", (ts,))

    # -- invite and password-reset links -----------------------------------

    def create_link(self, token_hash: str, kind: str, ws_id: str, *, created_by: str, user_id: str | None = None,
                    email: str | None = None, role: str | None = None, days: float = 7) -> None:
        if kind == "reset" and user_id:
            self._run("DELETE FROM links WHERE kind = 'reset' AND user_id = ? AND used_at IS NULL", (user_id,))
        if kind == "invite" and email:
            self._run("DELETE FROM links WHERE kind = 'invite' AND workspace_id = ? AND email = ? AND used_at IS NULL",
                      (ws_id, email))
        self._run("INSERT INTO links (token_hash, kind, workspace_id, user_id, email, role, created_by, created_at, expires_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (token_hash, kind, ws_id, user_id, email, role, created_by, now(), later(days=days)))

    def get_link(self, token_hash: str, kind: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM links WHERE token_hash = ? AND kind = ? AND used_at IS NULL AND expires_at > ?",
                        (token_hash, kind, now()))
        return dict(row) if row else None

    def use_link(self, token_hash: str) -> bool:
        return self._run("UPDATE links SET used_at = ? WHERE token_hash = ? AND used_at IS NULL", (now(), token_hash)) > 0

    def pending_invites(self, ws_id: str) -> list[dict[str, Any]]:
        rows = self._all("SELECT email, role, created_at, expires_at, created_by, substr(token_hash, 1, 12) AS id FROM links "
                         "WHERE kind = 'invite' AND workspace_id = ? AND used_at IS NULL AND expires_at > ? "
                         "ORDER BY created_at DESC", (ws_id, now()))
        return [dict(r) for r in rows]

    def cancel_invite(self, ws_id: str, short_id: str) -> bool:
        return self._run("DELETE FROM links WHERE kind = 'invite' AND workspace_id = ? AND used_at IS NULL "
                         "AND substr(token_hash, 1, 12) = ?", (ws_id, short_id)) > 0

    # -- API keys ----------------------------------------------------------

    def create_api_key(self, ws_id: str, name: str, key_hash: str, prefix: str, created_by: str) -> dict[str, Any]:
        kid = _new_id(10)
        self._run("INSERT INTO api_keys (id, workspace_id, name, key_hash, prefix, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
                  (kid, ws_id, name, key_hash, prefix, created_by, now()))
        return self.list_api_keys(ws_id, kid)[0]

    def list_api_keys(self, ws_id: str, kid: str | None = None) -> list[dict[str, Any]]:
        sql = ("SELECT id, name, prefix, created_by, created_at, last_used_at FROM api_keys "
               "WHERE workspace_id = ? AND revoked_at IS NULL")
        params: list[Any] = [ws_id]
        if kid:
            sql += " AND id = ?"
            params.append(kid)
        return [dict(r) for r in self._all(sql + " ORDER BY created_at DESC", params)]

    def api_key_lookup(self, key_hash: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM api_keys WHERE key_hash = ? AND revoked_at IS NULL", (key_hash,))
        if row is None:
            return None
        self._run("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now(), row["id"]))
        return dict(row)

    def revoke_api_key(self, ws_id: str, kid: str) -> bool:
        return self._run("UPDATE api_keys SET revoked_at = ? WHERE id = ? AND workspace_id = ? AND revoked_at IS NULL",
                         (now(), kid, ws_id)) > 0

    # -- documents ---------------------------------------------------------

    @staticmethod
    def _doc(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        for col in JSON_COLUMNS:
            d[col] = json.loads(d[col]) if d.get(col) else ({} if col in {"fields", "field_confidence"} else [])
        return d

    def create_document(self, **values: Any) -> dict[str, Any]:
        doc_id = values.pop("id", None) or _new_id()
        ts = now()
        record = {"id": doc_id, "status": "queued", "created_at": ts, "updated_at": ts, **values}
        cols = ", ".join(record)
        marks = ", ".join("?" for _ in record)
        with self.lock:
            self.conn.execute(f"INSERT INTO documents ({cols}) VALUES ({marks})", [self._enc(k, v) for k, v in record.items()])
            self.conn.commit()
        return self.get_document(doc_id)  # type: ignore[return-value]

    @staticmethod
    def _enc(key: str, value: Any) -> Any:
        return json.dumps(value) if key in JSON_COLUMNS and value is not None else value

    def update_document(self, doc_id: str, **values: Any) -> dict[str, Any] | None:
        values["updated_at"] = now()
        sets = ", ".join(f"{k} = ?" for k in values)
        with self.lock:
            self.conn.execute(f"UPDATE documents SET {sets} WHERE id = ?", [*(self._enc(k, v) for k, v in values.items()), doc_id])
            self.conn.commit()
        return self.get_document(doc_id)

    def get_document(self, doc_id: str, ws_id: str | None = None) -> dict[str, Any] | None:
        if ws_id is None:
            return self._doc(self._one("SELECT * FROM documents WHERE id = ?", (doc_id,)))
        return self._doc(self._one("SELECT * FROM documents WHERE id = ? AND workspace_id = ?", (doc_id, ws_id)))

    def list_documents(self, ws_id: str, *, status: str | None = None, queue: str | None = None,
                       doc_type: str | None = None, search: str | None = None, limit: int = 100,
                       offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        where, params = ["workspace_id = ?"], [ws_id]
        for col, val in (("status", status), ("queue", queue), ("doc_type", doc_type)):
            if val:
                where.append(f"{col} = ?")
                params.append(val)
        if search:
            where.append("(filename LIKE ? OR summary LIKE ? OR fields LIKE ?)")
            params += [f"%{search}%"] * 3
        clause = f"WHERE {' AND '.join(where)}"
        with self.lock:
            total = self.conn.execute(f"SELECT COUNT(*) FROM documents {clause}", params).fetchone()[0]
            rows = self.conn.execute(
                f"SELECT * FROM documents {clause} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?", [*params, limit, offset]
            ).fetchall()
        return [self._doc(r) for r in rows], total  # type: ignore[misc]

    def find_by_sha(self, ws_id: str | None, sha: str, exclude_id: str) -> dict[str, Any] | None:
        return self._doc(self._one(
            "SELECT * FROM documents WHERE workspace_id IS ? AND sha256 = ? AND id != ? ORDER BY created_at LIMIT 1",
            (ws_id, sha, exclude_id)))

    def find_same_field(self, ws_id: str | None, doc_type: str, field: str, value: Any,
                        exclude_id: str) -> dict[str, Any] | None:
        rows = self._all("SELECT * FROM documents WHERE workspace_id IS ? AND doc_type = ? AND id != ? AND status != 'failed'",
                         (ws_id, doc_type, exclude_id))
        for r in rows:
            d = self._doc(r)
            if d and d["fields"].get(field) == value:
                return d
        return None

    def delete_document(self, doc_id: str) -> bool:
        return self._run("DELETE FROM documents WHERE id = ?", (doc_id,)) > 0

    def storage_used(self, ws_id: str) -> int:
        return self._one("SELECT COALESCE(SUM(size_bytes), 0) FROM documents WHERE workspace_id = ?", (ws_id,))[0]  # type: ignore[index]

    def stats(self, ws_id: str) -> dict[str, Any]:
        w = "workspace_id = ?"
        with self.lock:
            q = lambda sql: {r[0] or "unknown": r[1] for r in self.conn.execute(sql, (ws_id,)).fetchall()}  # noqa: E731
            total = self.conn.execute(f"SELECT COUNT(*) FROM documents WHERE {w}", (ws_id,)).fetchone()[0]
            avg_conf = self.conn.execute(f"SELECT AVG(confidence) FROM documents WHERE {w} AND confidence IS NOT NULL",
                                         (ws_id,)).fetchone()[0]
            by_status = q(f"SELECT status, COUNT(*) FROM documents WHERE {w} GROUP BY status")
            by_type = q(f"SELECT doc_type, COUNT(*) FROM documents WHERE {w} AND doc_type IS NOT NULL GROUP BY doc_type")
            by_queue = q(f"SELECT queue, COUNT(*) FROM documents WHERE {w} AND queue IS NOT NULL GROUP BY queue")
            by_validation = q(f"SELECT validation_status, COUNT(*) FROM documents WHERE {w} "
                              "AND validation_status IS NOT NULL GROUP BY validation_status")
            pages = self.conn.execute(f"SELECT COALESCE(SUM(page_count),0) FROM documents WHERE {w}", (ws_id,)).fetchone()[0]
        auto = by_status.get("processed", 0) + by_status.get("approved", 0)
        done = sum(v for k, v in by_status.items() if k not in {"queued", "processing"})
        return {
            "total_documents": total,
            "total_pages": pages,
            "average_confidence": round(avg_conf, 3) if avg_conf is not None else None,
            "straight_through_rate": round(by_status.get("processed", 0) / done, 3) if done else None,
            "completed": auto,
            "needs_review": by_status.get("needs_review", 0),
            "by_status": by_status,
            "by_type": by_type,
            "by_queue": by_queue,
            "by_validation": by_validation,
            # Assumes ~6 minutes of manual keying and checking per page processed automatically.
            "estimated_hours_saved": round(pages * 6 / 60, 1),
        }

    # -- routing rules -----------------------------------------------------

    def _insert_rule(self, ws_id: str | None, rule: dict[str, Any]) -> str:
        rid = _new_id(10)
        self.conn.execute(
            "INSERT INTO routing_rules (id, workspace_id, name, priority, queue, conditions, enabled, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (rid, ws_id, rule["name"], int(rule.get("priority", 100)), rule["queue"], json.dumps(rule["conditions"]),
             1 if rule.get("enabled", True) else 0, now()),
        )
        return rid

    @staticmethod
    def _rule(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["conditions"] = json.loads(d["conditions"])
        d["enabled"] = bool(d["enabled"])
        d.pop("workspace_id", None)
        return d

    def list_rules(self, ws_id: str | None) -> list[dict[str, Any]]:
        rows = self._all("SELECT * FROM routing_rules WHERE workspace_id IS ? ORDER BY priority, created_at", (ws_id,))
        return [self._rule(r) for r in rows]

    def get_rule(self, ws_id: str, rid: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM routing_rules WHERE id = ? AND workspace_id = ?", (rid, ws_id))
        return self._rule(row) if row else None

    def create_rule(self, ws_id: str, rule: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            rid = self._insert_rule(ws_id, rule)
            self.conn.commit()
        return self.get_rule(ws_id, rid)  # type: ignore[return-value]

    def update_rule(self, ws_id: str, rid: str, rule: dict[str, Any]) -> dict[str, Any] | None:
        self._run("UPDATE routing_rules SET name=?, priority=?, queue=?, conditions=?, enabled=? WHERE id=? AND workspace_id=?",
                  (rule["name"], int(rule.get("priority", 100)), rule["queue"], json.dumps(rule["conditions"]),
                   1 if rule.get("enabled", True) else 0, rid, ws_id))
        return self.get_rule(ws_id, rid)

    def delete_rule(self, ws_id: str, rid: str) -> bool:
        return self._run("DELETE FROM routing_rules WHERE id = ? AND workspace_id = ?", (rid, ws_id)) > 0

    # -- audit -------------------------------------------------------------

    def audit(self, ws_id: str | None, document_id: str | None, action: str, actor: str = "System",
              detail: Any = None, user_id: str | None = None) -> None:
        self._run("INSERT INTO audit_log (workspace_id, document_id, action, actor, user_id, detail, created_at) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (ws_id, document_id, action, actor, user_id, json.dumps(detail) if detail is not None else None, now()))

    def audit_for(self, ws_id: str, document_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        if document_id:
            rows = self._all("SELECT * FROM audit_log WHERE workspace_id = ? AND document_id = ? ORDER BY id DESC LIMIT ?",
                             (ws_id, document_id, limit))
        else:
            rows = self._all("SELECT * FROM audit_log WHERE workspace_id = ? ORDER BY id DESC LIMIT ?", (ws_id, limit))
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"]) if d["detail"] else None
            d.pop("workspace_id", None)
            out.append(d)
        return out
