"""SQLite persistence for documents, routing rules and the audit log."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .routing import DEFAULT_RULES

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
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
    review_comment TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_documents_queue ON documents(queue);
CREATE INDEX IF NOT EXISTS idx_documents_sha ON documents(sha256);

CREATE TABLE IF NOT EXISTS routing_rules (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL,
    queue TEXT NOT NULL,
    conditions TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_doc ON audit_log(document_id);
"""

JSON_COLUMNS = {"fields", "field_confidence", "validation", "notes"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            if not self.conn.execute("SELECT 1 FROM routing_rules LIMIT 1").fetchone():
                for rule in DEFAULT_RULES:
                    self._insert_rule(rule)
            self.conn.commit()

    def close(self) -> None:
        with self.lock:
            self.conn.close()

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
        doc_id = values.pop("id", None) or uuid.uuid4().hex[:12]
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

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return self._doc(row)

    def list_documents(self, *, status: str | None = None, queue: str | None = None, doc_type: str | None = None,
                       search: str | None = None, limit: int = 100, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        where, params = [], []
        for col, val in (("status", status), ("queue", queue), ("doc_type", doc_type)):
            if val:
                where.append(f"{col} = ?")
                params.append(val)
        if search:
            where.append("(filename LIKE ? OR summary LIKE ? OR fields LIKE ?)")
            params += [f"%{search}%"] * 3
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self.lock:
            total = self.conn.execute(f"SELECT COUNT(*) FROM documents {clause}", params).fetchone()[0]
            rows = self.conn.execute(
                f"SELECT * FROM documents {clause} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?", [*params, limit, offset]
            ).fetchall()
        return [self._doc(r) for r in rows], total  # type: ignore[misc]

    def find_by_sha(self, sha: str, exclude_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM documents WHERE sha256 = ? AND id != ? ORDER BY created_at LIMIT 1", (sha, exclude_id)
            ).fetchone()
        return self._doc(row)

    def find_same_field(self, doc_type: str, field: str, value: Any, exclude_id: str) -> dict[str, Any] | None:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM documents WHERE doc_type = ? AND id != ? AND status != 'failed'", (doc_type, exclude_id)
            ).fetchall()
        for r in rows:
            d = self._doc(r)
            if d and d["fields"].get(field) == value:
                return d
        return None

    def delete_document(self, doc_id: str) -> bool:
        with self.lock:
            cur = self.conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            self.conn.commit()
        return cur.rowcount > 0

    def stats(self) -> dict[str, Any]:
        with self.lock:
            q = lambda sql: {r[0] or "unknown": r[1] for r in self.conn.execute(sql).fetchall()}
            total = self.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            avg_conf = self.conn.execute("SELECT AVG(confidence) FROM documents WHERE confidence IS NOT NULL").fetchone()[0]
            by_status = q("SELECT status, COUNT(*) FROM documents GROUP BY status")
            by_type = q("SELECT doc_type, COUNT(*) FROM documents WHERE doc_type IS NOT NULL GROUP BY doc_type")
            by_queue = q("SELECT queue, COUNT(*) FROM documents WHERE queue IS NOT NULL GROUP BY queue")
            by_validation = q("SELECT validation_status, COUNT(*) FROM documents WHERE validation_status IS NOT NULL GROUP BY validation_status")
            pages = self.conn.execute("SELECT COALESCE(SUM(page_count),0) FROM documents").fetchone()[0]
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

    def _insert_rule(self, rule: dict[str, Any]) -> str:
        rid = rule.get("id") or uuid.uuid4().hex[:10]
        self.conn.execute(
            "INSERT INTO routing_rules (id, name, priority, queue, conditions, enabled, created_at) VALUES (?,?,?,?,?,?,?)",
            (rid, rule["name"], int(rule.get("priority", 100)), rule["queue"], json.dumps(rule["conditions"]),
             1 if rule.get("enabled", True) else 0, now()),
        )
        return rid

    @staticmethod
    def _rule(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["conditions"] = json.loads(d["conditions"])
        d["enabled"] = bool(d["enabled"])
        return d

    def list_rules(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM routing_rules ORDER BY priority, created_at").fetchall()
        return [self._rule(r) for r in rows]

    def get_rule(self, rid: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM routing_rules WHERE id = ?", (rid,)).fetchone()
        return self._rule(row) if row else None

    def create_rule(self, rule: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            rid = self._insert_rule(rule)
            self.conn.commit()
        return self.get_rule(rid)  # type: ignore[return-value]

    def update_rule(self, rid: str, rule: dict[str, Any]) -> dict[str, Any] | None:
        with self.lock:
            self.conn.execute(
                "UPDATE routing_rules SET name=?, priority=?, queue=?, conditions=?, enabled=? WHERE id=?",
                (rule["name"], int(rule.get("priority", 100)), rule["queue"], json.dumps(rule["conditions"]),
                 1 if rule.get("enabled", True) else 0, rid),
            )
            self.conn.commit()
        return self.get_rule(rid)

    def delete_rule(self, rid: str) -> bool:
        with self.lock:
            cur = self.conn.execute("DELETE FROM routing_rules WHERE id = ?", (rid,))
            self.conn.commit()
        return cur.rowcount > 0

    # -- audit -------------------------------------------------------------

    def audit(self, document_id: str | None, action: str, actor: str = "system", detail: Any = None) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO audit_log (document_id, action, actor, detail, created_at) VALUES (?,?,?,?,?)",
                (document_id, action, actor, json.dumps(detail) if detail is not None else None, now()),
            )
            self.conn.commit()

    def audit_for(self, document_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self.lock:
            if document_id:
                rows = self.conn.execute("SELECT * FROM audit_log WHERE document_id = ? ORDER BY id DESC LIMIT ?", (document_id, limit)).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"]) if d["detail"] else None
            out.append(d)
        return out
