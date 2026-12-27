"""Accounts, workspaces, roles, invitations, password resets, API keys and security checks."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from conftest import PASSWORD, login, signup, upload
from documind.engines import RuleEngine
from documind.main import create_app


@pytest.fixture
def app(settings):
    application = create_app(settings, engine=RuleEngine())
    yield application
    application.state.db.close()


def new_client(app):
    return TestClient(app)


def token_from(link: str) -> str:
    return link.rsplit("/", 1)[1]


def invite(owner, email, role):
    res = owner.post("/api/team/invites", json={"email": email, "role": role})
    assert res.status_code == 201, res.text
    return token_from(res.json()["link"])


def join(app, token, name):
    c = new_client(app)
    res = c.post(f"/api/links/invite/{token}", json={"name": name, "password": PASSWORD})
    assert res.status_code == 201, res.text
    return c


# ---------------------------------------------------------------- sign-up and sign-in

def test_signup_creates_workspace_with_owner(app):
    c = new_client(app)
    me = signup(c, name="Ada Owner", email="Ada@Example.com", workspace="Acme Insurance")
    assert me["user"]["email"] == "ada@example.com" and me["role"] == "owner" and me["can"]["admin"]
    assert me["workspace"]["name"] == "Acme Insurance"
    assert "password_hash" not in me["user"]
    assert c.get("/api/me").json()["user"]["name"] == "Ada Owner"
    assert len(c.get("/api/rules").json()["rules"]) == 10  # default rules for the new workspace
    cookie = next(h for h in c.cookies.jar)
    assert cookie.name == "documind_session" and cookie.has_nonstandard_attr("HttpOnly")


@pytest.mark.parametrize("body, status, message", [
    ({"email": "not-an-email"}, 422, "valid email"),
    ({"password": "short"}, 422, "8 characters"),
    ({"password": "12345678"}, 422, "easy to guess"),
])
def test_signup_validation(app, body, status, message):
    c = new_client(app)
    data = {"name": "A", "email": "a@example.com", "workspace": "W", "password": PASSWORD, **body}
    res = c.post("/api/auth/signup", json=data)
    assert res.status_code == status and message in res.json()["detail"]


def test_duplicate_email_and_login_errors(app):
    c = new_client(app)
    signup(c)
    other = new_client(app)
    assert other.post("/api/auth/signup", json={"name": "B", "email": "ADA@example.com", "workspace": "W2",
                                                "password": PASSWORD}).status_code == 409
    bad = other.post("/api/auth/login", json={"email": "ada@example.com", "password": "wrong password"})
    assert bad.status_code == 401 and bad.json()["detail"] == "Email or password is incorrect."
    unknown = other.post("/api/auth/login", json={"email": "nobody@example.com", "password": PASSWORD})
    assert unknown.status_code == 401 and unknown.json()["detail"] == bad.json()["detail"]
    assert login(other, "ADA@EXAMPLE.COM")["user"]["name"] == "Ada Owner"


def test_password_guessing_is_rate_limited(app):
    signup(new_client(app))
    c = new_client(app)
    for _ in range(10):
        assert c.post("/api/auth/login", json={"email": "ada@example.com", "password": "guess"}).status_code == 401
    blocked = c.post("/api/auth/login", json={"email": "ada@example.com", "password": PASSWORD})
    assert blocked.status_code == 429  # even the right password is refused while blocked


def test_logout_ends_the_session(app):
    c = new_client(app)
    signup(c)
    stolen = dict(c.cookies)
    assert c.post("/api/auth/logout").status_code == 204
    assert c.get("/api/me").status_code == 401
    replay = new_client(app)
    replay.cookies.update(stolen)
    assert replay.get("/api/me").status_code == 401


def test_invite_only_mode(settings):
    settings.signup = "invite"
    application = create_app(settings, engine=RuleEngine())
    c = new_client(application)
    assert c.get("/api/health").json()["signup_open"] is True  # the first account is always allowed
    signup(c)
    assert c.get("/api/health").json()["signup_open"] is False
    res = new_client(application).post("/api/auth/signup", json={"name": "B", "email": "b@example.com",
                                                                 "workspace": "W", "password": PASSWORD})
    assert res.status_code == 403 and "invite" in res.json()["detail"]
    application.state.db.close()


# ---------------------------------------------------------------- isolation between workspaces

def test_workspaces_cannot_see_each_other(app, samples):
    a, b = new_client(app), new_client(app)
    signup(a, email="a@example.com", workspace="Alpha")
    signup(b, email="b@example.com", workspace="Beta")
    assert a.post("/api/rules", json={"name": "Alpha only", "queue": "alpha-q", "priority": 1,
                                      "conditions": [{"field": "doc_type", "op": "eq", "value": "invoice"}]}).status_code == 201
    doc_id = upload(a, samples / "invoice_acme_INV-2041.pdf").json()["documents"][0]["id"]

    for path in (f"/api/documents/{doc_id}", f"/api/documents/{doc_id}/file", f"/api/documents/{doc_id}/audit",
                 f"/api/documents/{doc_id}/export"):
        assert b.get(path).status_code == 404, path
    assert b.patch(f"/api/documents/{doc_id}", json={"fields": {}}).status_code == 404
    assert b.post(f"/api/documents/{doc_id}/approve", json={}).status_code == 404
    assert b.delete(f"/api/documents/{doc_id}").status_code == 404
    assert b.get("/api/documents").json()["total"] == 0
    assert b.get("/api/stats").json()["total_documents"] == 0
    assert "Alpha only" not in {r["name"] for r in b.get("/api/rules").json()["rules"]}
    assert not [e for e in b.get("/api/audit").json() if e.get("document_id") == doc_id]
    assert "acme" not in b.get("/api/export.csv").text.lower()
    assert b.post("/api/compare", json={"a": doc_id, "b": doc_id + "x"}).status_code == 404

    # The same invoice uploaded by Beta is not a duplicate of Alpha's.
    beta_doc = upload(b, samples / "invoice_acme_INV-2041.pdf").json()["documents"][0]["id"]
    assert b.get(f"/api/documents/{beta_doc}").json()["duplicate_of"] is None
    # Alpha's rule doesn't route Beta's documents.
    assert b.get(f"/api/documents/{beta_doc}").json()["queue"] == "accounts-payable"
    assert a.get(f"/api/documents/{doc_id}").json()["queue"] == "alpha-q"


# ---------------------------------------------------------------- team and roles

def test_invite_and_roles(app, samples):
    owner = new_client(app)
    signup(owner)
    token = invite(owner, "rita@example.com", "reviewer")
    info = new_client(app).get(f"/api/links/invite/{token}").json()
    assert info["workspace"] == "Acme Insurance" and info["role"] == "reviewer" and info["invited_by"] == "Ada Owner"

    reviewer = join(app, token, "Rita Reviewer")
    me = reviewer.get("/api/me").json()
    assert me["role"] == "reviewer" and me["workspace"]["name"] == "Acme Insurance"
    assert new_client(app).post(f"/api/links/invite/{token}", json={"name": "X", "password": PASSWORD}).status_code == 404

    doc_id = upload(reviewer, samples / "invoice_acme_INV-2041.pdf").json()["documents"][0]["id"]
    assert reviewer.post(f"/api/documents/{doc_id}/approve", json={}).json()["reviewed_by"] == "Rita Reviewer"
    assert owner.get(f"/api/documents/{doc_id}").json()["uploaded_by"] == "Rita Reviewer"
    # Reviewers can't delete, change rules, invite or see API keys.
    assert reviewer.delete(f"/api/documents/{doc_id}").status_code == 403
    assert reviewer.post("/api/rules", json={"name": "x", "queue": "q", "conditions": []}).status_code == 403
    assert reviewer.post("/api/team/invites", json={"email": "z@example.com", "role": "viewer"}).status_code == 403
    assert reviewer.get("/api/api-keys").status_code == 403
    assert reviewer.get("/api/team").json()["invites"] == []

    viewer = join(app, invite(owner, "vic@example.com", "viewer"), "Vic Viewer")
    assert viewer.get(f"/api/documents/{doc_id}").status_code == 200
    assert viewer.get(f"/api/documents/{doc_id}/export?format=csv").status_code == 200
    denied = upload(viewer, samples / "receipt_officemart.txt")
    assert denied.status_code == 403 and "Viewer" in denied.json()["detail"]
    assert viewer.patch(f"/api/documents/{doc_id}", json={"fields": {}}).status_code == 403
    assert viewer.post(f"/api/documents/{doc_id}/reject", json={"comment": "no"}).status_code == 403
    assert viewer.post("/api/samples/load").status_code == 403

    members = {m["email"]: m for m in owner.get("/api/team").json()["members"]}
    assert set(members) == {"ada@example.com", "rita@example.com", "vic@example.com"}
    actions = [e["action"] for e in owner.get("/api/audit").json()]
    assert "member_invited" in actions and "member_joined" in actions


def test_invite_rules(app):
    owner = new_client(app)
    signup(owner)
    assert owner.post("/api/team/invites", json={"email": "ada@example.com", "role": "viewer"}).status_code == 409
    assert owner.post("/api/team/invites", json={"email": "x@example.com", "role": "boss"}).status_code == 422
    admin = join(app, invite(owner, "al@example.com", "admin"), "Al Admin")
    assert admin.post("/api/team/invites", json={"email": "o2@example.com", "role": "owner"}).status_code == 403
    pending_token = invite(admin, "later@example.com", "reviewer")
    pending = owner.get("/api/team").json()["invites"]
    assert [i["email"] for i in pending] == ["later@example.com"]
    assert owner.delete(f"/api/team/invites/{pending[0]['id']}").status_code == 204
    assert new_client(app).get(f"/api/links/invite/{pending_token}").status_code == 404
    # Someone with an account elsewhere can't be invited (one workspace per email).
    signup(new_client(app), email="elsewhere@example.com", workspace="Other Co")
    res = owner.post("/api/team/invites", json={"email": "elsewhere@example.com", "role": "viewer"})
    assert res.status_code == 409 and "another workspace" in res.json()["detail"]


def test_member_management_guards(app):
    owner = new_client(app)
    signup(owner)
    admin = join(app, invite(owner, "al@example.com", "admin"), "Al Admin")
    reviewer = join(app, invite(owner, "rita@example.com", "reviewer"), "Rita Reviewer")
    ids = {m["email"]: m["id"] for m in owner.get("/api/team").json()["members"]}

    assert owner.patch(f"/api/team/members/{ids['ada@example.com']}", json={"role": "viewer"}).status_code == 422
    assert admin.patch(f"/api/team/members/{ids['ada@example.com']}", json={"active": False}).status_code == 403
    assert admin.patch(f"/api/team/members/{ids['rita@example.com']}", json={"role": "owner"}).status_code == 403
    assert admin.patch(f"/api/team/members/{ids['rita@example.com']}", json={"role": "viewer"}).json()["role"] == "viewer"
    assert reviewer.get("/api/me").json()["role"] == "viewer"  # takes effect immediately

    # Promote Al to owner, then the original owner can step down, but the last owner can't.
    assert owner.patch(f"/api/team/members/{ids['al@example.com']}", json={"role": "owner"}).status_code == 200
    assert admin.patch(f"/api/team/members/{ids['ada@example.com']}", json={"role": "admin"}).status_code == 200
    assert owner.patch(f"/api/team/members/{ids['al@example.com']}", json={"role": "admin"}).status_code == 403
    outsider = new_client(app)
    signup(outsider, email="out@example.com", workspace="Other")
    assert outsider.patch(f"/api/team/members/{ids['rita@example.com']}", json={"role": "admin"}).status_code == 404


def test_deactivated_member_is_locked_out(app):
    owner = new_client(app)
    signup(owner)
    rita = join(app, invite(owner, "rita@example.com", "reviewer"), "Rita Reviewer")
    rid = next(m["id"] for m in owner.get("/api/team").json()["members"] if m["email"] == "rita@example.com")
    assert owner.patch(f"/api/team/members/{rid}", json={"active": False}).json()["active"] is False
    assert rita.get("/api/me").status_code == 401
    res = new_client(app).post("/api/auth/login", json={"email": "rita@example.com", "password": PASSWORD})
    assert res.status_code == 403 and "deactivated" in res.json()["detail"]
    owner.patch(f"/api/team/members/{rid}", json={"active": True})
    login(new_client(app), "rita@example.com")


def test_password_reset_link(app):
    owner = new_client(app)
    signup(owner)
    rita = join(app, invite(owner, "rita@example.com", "reviewer"), "Rita Reviewer")
    rid = next(m["id"] for m in owner.get("/api/team").json()["members"] if m["email"] == "rita@example.com")
    res = owner.post(f"/api/team/members/{rid}/reset-link")
    assert res.status_code == 201 and "#/reset/" in res.json()["link"]
    token = token_from(res.json()["link"])
    assert rita.post(f"/api/team/members/{rid}/reset-link").status_code == 403

    anon = new_client(app)
    assert anon.get(f"/api/links/reset/{token}").json()["email"] == "rita@example.com"
    assert anon.post(f"/api/links/reset/{token}", json={"password": "short"}).status_code == 422
    assert anon.post(f"/api/links/reset/{token}", json={"password": "a brand new phrase"}).status_code == 200
    assert anon.get("/api/me").json()["user"]["email"] == "rita@example.com"  # signed straight in
    assert rita.get("/api/me").status_code == 401  # old sessions ended
    assert new_client(app).post(f"/api/links/reset/{token}", json={"password": "another phrase!"}).status_code == 404
    assert new_client(app).post("/api/auth/login", json={"email": "rita@example.com", "password": PASSWORD}).status_code == 401
    login(new_client(app), "rita@example.com", "a brand new phrase")


def test_change_password_and_profile(app):
    c = new_client(app)
    signup(c)
    other_device = new_client(app)
    login(other_device)
    assert c.post("/api/me/password", json={"current_password": "wrong", "new_password": "new phrase here"}).status_code == 422
    assert c.post("/api/me/password", json={"current_password": PASSWORD, "new_password": "new phrase here"}).status_code == 204
    assert c.get("/api/me").status_code == 200  # this device stays signed in
    assert other_device.get("/api/me").status_code == 401
    login(new_client(app), password="new phrase here")
    assert c.patch("/api/me", json={"name": "Ada Lovelace"}).json()["user"]["name"] == "Ada Lovelace"
    assert c.patch("/api/workspace", json={"name": "Acme Re"}).json()["workspace"]["name"] == "Acme Re"


# ---------------------------------------------------------------- API keys

def test_api_keys(app, samples):
    owner = new_client(app)
    signup(owner)
    created = owner.post("/api/api-keys", json={"name": "ERP import"})
    assert created.status_code == 201
    key = created.json()["key"]
    assert key.startswith("dm_") and "key" not in owner.get("/api/api-keys").json()[0]

    system = new_client(app)
    headers = {"X-API-Key": key}
    res = system.post("/api/documents", headers=headers,
                      files=[("files", ("receipt.txt", (samples / "receipt_officemart.txt").read_bytes()))])
    assert res.status_code == 202
    doc_id = res.json()["documents"][0]["id"]
    assert system.get(f"/api/documents/{doc_id}", headers=headers).json()["uploaded_by"] == "API key “ERP import”"
    assert system.get("/api/team", headers=headers).status_code == 403
    assert system.post("/api/api-keys", headers=headers, json={"name": "x"}).status_code == 403
    assert system.delete(f"/api/documents/{doc_id}", headers=headers).status_code == 403
    assert owner.get("/api/api-keys").json()[0]["last_used_at"]

    kid = owner.get("/api/api-keys").json()[0]["id"]
    assert owner.delete(f"/api/api-keys/{kid}").status_code == 204
    assert system.get("/api/documents", headers=headers).status_code == 401
    assert system.get("/api/documents", headers={"X-API-Key": "dm_guess"}).status_code == 401


# ---------------------------------------------------------------- security checks

def test_cross_site_requests_are_refused(app):
    c = new_client(app)
    signup(c)
    evil = c.patch("/api/me", json={"name": "Hacked"}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    same = c.patch("/api/me", json={"name": "Ada"}, headers={"Origin": "http://testserver"})
    assert same.status_code == 200
    assert c.get("/api/me", headers={"Origin": "https://evil.example"}).status_code == 200  # reads are harmless


def test_security_headers(app):
    c = new_client(app)
    page = c.get("/")
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/health").headers["cache-control"] == "no-store"
    assert "content-security-policy" not in c.get("/docs").headers


def test_storage_quota(settings, samples):
    settings.workspace_quota_mb = 0
    application = create_app(settings, engine=RuleEngine())
    c = new_client(application)
    signup(c)
    res = upload(c, samples / "receipt_officemart.txt")
    assert res.status_code == 400 and "storage is full" in res.json()["detail"]
    assert c.post("/api/samples/load").status_code == 413
    application.state.db.close()


def test_existing_data_is_adopted_by_first_workspace(settings):
    """A database from before accounts existed: its documents and rules join the first workspace."""
    settings.ensure_dirs()
    con = sqlite3.connect(settings.db_path)
    con.executescript("""
        CREATE TABLE documents (id TEXT PRIMARY KEY, filename TEXT NOT NULL, stored_path TEXT NOT NULL, media_type TEXT,
            size_bytes INTEGER, sha256 TEXT, page_count INTEGER, status TEXT NOT NULL, doc_type TEXT, confidence REAL,
            summary TEXT, text TEXT, fields TEXT, field_confidence TEXT, validation TEXT, validation_status TEXT,
            queue TEXT, routing_rule TEXT, engine TEXT, notes TEXT, error TEXT, duplicate_of TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, processed_at TEXT, reviewed_by TEXT, review_comment TEXT);
        CREATE TABLE routing_rules (id TEXT PRIMARY KEY, name TEXT NOT NULL, priority INTEGER NOT NULL, queue TEXT NOT NULL,
            conditions TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT, action TEXT NOT NULL,
            actor TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL);
        INSERT INTO documents (id, filename, stored_path, status, doc_type, created_at, updated_at)
            VALUES ('old1', 'legacy.pdf', 'x', 'processed', 'invoice', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        INSERT INTO routing_rules VALUES ('r1', 'Legacy rule', 5, 'legacy-q', '[]', 1, '2026-01-01T00:00:00+00:00');
        INSERT INTO audit_log (document_id, action, actor, created_at) VALUES ('old1', 'uploaded', 'reviewer', '2026-01-01');
    """)
    con.commit()
    con.close()

    application = create_app(settings, engine=RuleEngine())
    first, second = new_client(application), new_client(application)
    signup(first)
    assert [d["filename"] for d in first.get("/api/documents").json()["documents"]] == ["legacy.pdf"]
    assert [r["name"] for r in first.get("/api/rules").json()["rules"]] == ["Legacy rule"]
    assert any(e["action"] == "uploaded" for e in first.get("/api/audit").json())
    signup(second, email="b@example.com", workspace="Beta")
    assert second.get("/api/documents").json()["total"] == 0
    assert len(second.get("/api/rules").json()["rules"]) == 10
    application.state.db.close()


def test_admin_command_creates_reset_link(app, settings, monkeypatch, capsys):
    from documind import admin

    signup(new_client(app))
    monkeypatch.setenv("DOCUMIND_DATA_DIR", str(settings.data_dir))
    assert admin.main(["users"]) == 0
    assert "ada@example.com" in capsys.readouterr().out
    assert admin.main(["reset-link", "nobody@example.com"]) == 1
    assert admin.main(["reset-link", "ADA@example.com", "--base", "https://x.example"]) == 0
    link = capsys.readouterr().out.strip().splitlines()[-1]
    assert link.startswith("https://x.example/#/reset/")
    c = new_client(app)
    assert c.post(f"/api/links/reset/{token_from(link)}", json={"password": "rescued phrase"}).status_code == 200
    login(new_client(app), password="rescued phrase")
