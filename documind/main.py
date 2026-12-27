"""DocuMind AI HTTP API and web app."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .auth import (ROLE_HELP, ROLE_LABELS, ROLES, RateLimiter, burn_time, hash_password, new_token,
                   normalize_email, password_problem, role_at_least, token_hash, valid_email, verify_password)
from .compare import compare_documents
from .config import Settings
from .db import Database
from .db import now as db_now
from .engines import build_engine
from .ocr import ocr_available, ocr_version
from .persist import HubSync
from .pipeline import process_document, reevaluate
from .routing import OPERATORS, route, validate_rule
from .schemas import DOC_TYPES, coerce_value, doc_type_options, get_doc_type
from .text_extract import MEDIA_TYPES, SUPPORTED_EXTENSIONS
from .validation import validation_status

STATIC_DIR = Path(__file__).parent / "static"
LIST_EXCLUDE = {"text", "stored_path", "workspace_id"}
SESSION_COOKIE = "documind_session"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
log = logging.getLogger("documind")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "frame-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


# ---------------------------------------------------------------- request bodies

class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254)
    password: str
    workspace: str = Field(min_length=1, max_length=100)


class LoginIn(BaseModel):
    email: str
    password: str


class AcceptInviteIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    password: str


class PasswordIn(BaseModel):
    password: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class InviteIn(BaseModel):
    email: str
    role: str = "reviewer"


class MemberUpdate(BaseModel):
    role: str | None = None
    active: bool | None = None


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class FieldUpdate(BaseModel):
    doc_type: str | None = None
    fields: dict[str, Any] | None = None


class ReviewAction(BaseModel):
    comment: str = ""


class CompareRequest(BaseModel):
    a: str
    b: str


class Condition(BaseModel):
    field: str
    op: str = "eq"
    value: Any = None


class RuleIn(BaseModel):
    name: str
    queue: str
    priority: int = 100
    enabled: bool = True
    conditions: list[Condition] = Field(default_factory=list)


class RuleTest(BaseModel):
    document_id: str
    rule: RuleIn | None = None


@dataclass
class Principal:
    """Who is making a request: a signed-in person or a workspace API key."""

    workspace_id: str
    role: str
    name: str
    user_id: str | None = None
    session_hash: str | None = None
    via_api_key: bool = False

    def need(self, minimum: str) -> None:
        if not role_at_least(self.role, minimum):
            raise HTTPException(403, f"Your role ({ROLE_LABELS.get(self.role, self.role)}) can't do this. "
                                     f"Ask an admin of your workspace.")


def _public(doc: dict[str, Any], full: bool = False) -> dict[str, Any]:
    if full:
        return {k: v for k, v in doc.items() if k not in {"stored_path", "workspace_id"}}
    return {k: v for k, v in doc.items() if k not in LIST_EXCLUDE}


def create_app(settings: Settings | None = None, engine: Any = None, hub: HubSync | None = None) -> FastAPI:
    settings = settings or Settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings.ensure_dirs()
    if hub is None and settings.hf_dataset:
        if settings.hf_token:
            hub = HubSync(settings.hf_dataset, settings.hf_token, settings.data_dir, settings.sync_interval)
        else:
            log.error("DOCUMIND_HF_DATASET is set but no token: data will not be saved.")
    if hub is not None and not hub.enabled:
        hub.restore()  # must run before the database is opened
    db = Database(settings.db_path)
    db.purge_expired()
    if hub is not None:
        hub.attach(db)
    engine = engine or build_engine(settings)
    saving = hub is not None and hub.enabled
    ephemeral = settings.ephemeral or (not saving and (settings.on_hf_space or bool(settings.hf_dataset) or hub is not None))
    login_limiter = RateLimiter(limit=10, window=15 * 60)
    ip_limiter = RateLimiter(limit=40, window=15 * 60)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if saving:
            hub.start()
        yield
        if hub is not None:
            hub.stop()

    app = FastAPI(title="DocuMind AI", version=__version__, lifespan=lifespan,
                  description="Read, extract, validate, classify, compare and route business documents.")
    app.state.db = db
    app.state.engine = engine
    app.state.settings = settings
    app.state.hub = hub

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        if not request.url.path.startswith(("/docs", "/redoc")):  # the API reference loads its own scripts
            response.headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # ------------------------------------------------------------ helpers

    def is_https(request: Request) -> bool:
        return request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip() == "https"

    def base_url(request: Request) -> str:
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        return f"{'https' if is_https(request) else 'http'}://{host}"

    def client_ip(request: Request) -> str:
        fwd = request.headers.get("x-forwarded-for", "")
        return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")

    def check_origin(request: Request) -> None:
        """Browsers send Origin on cross-site requests; refuse ones from other sites (CSRF protection)."""
        origin = request.headers.get("origin")
        if not origin or origin == "null":
            return
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        if urlsplit(origin).netloc.lower() != host.lower():
            raise HTTPException(403, "Request from another site was refused.")

    def start_session(request: Request, response: Response, user: dict[str, Any]) -> None:
        token = new_token()
        db.create_session(token_hash(token), user["id"], days=settings.session_days)
        db.update_user(user["id"], last_login_at=db_now())
        response.set_cookie(SESSION_COOKIE, token, max_age=settings.session_days * 86400, httponly=True,
                            samesite="lax", secure=is_https(request), path="/")

    def principal(request: Request) -> Principal:
        key = request.headers.get("x-api-key", "").strip()
        if key:
            found = db.api_key_lookup(token_hash(key))
            if not found:
                raise HTTPException(401, "Invalid API key.")
            return Principal(found["workspace_id"], "reviewer", f"API key “{found['name']}”", via_api_key=True)
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            user = db.session_user(token_hash(token))
            if user:
                if request.method in UNSAFE_METHODS:
                    check_origin(request)
                return Principal(user["workspace_id"], user["role"], user["name"], user["id"], token_hash(token))
        raise HTTPException(401, "Please sign in.")

    def person(p: Principal = Depends(principal)) -> Principal:
        if p.via_api_key:
            raise HTTPException(403, "This action needs a signed-in person, not an API key.")
        return p

    def get_doc(p: Principal, doc_id: str) -> dict[str, Any]:
        doc = db.get_document(doc_id, p.workspace_id)
        if doc is None:
            raise HTTPException(404, "Document not found")
        return doc

    def audit(p: Principal, doc_id: str | None, action: str, detail: Any = None) -> None:
        db.audit(p.workspace_id, doc_id, action, actor=p.name, detail=detail, user_id=p.user_id)

    def check_password(pw: str) -> None:
        problem = password_problem(pw)
        if problem:
            raise HTTPException(422, problem)

    def link_url(request: Request, kind: str, token: str) -> str:
        return f"{base_url(request)}/#/{kind}/{token}"

    def me_payload(p: Principal) -> dict[str, Any]:
        user = db.get_user(p.user_id) if p.user_id else None
        ws = db.get_workspace(p.workspace_id)
        stats = db.stats(p.workspace_id)
        return {"user": user, "workspace": ws, "role": p.role, "role_label": ROLE_LABELS.get(p.role, p.role),
                "can": {"review": role_at_least(p.role, "reviewer"), "admin": role_at_least(p.role, "admin"),
                        "owner": p.role == "owner"},
                "needs_review": stats["needs_review"], "total_documents": stats["total_documents"],
                "storage": {"used_bytes": db.storage_used(p.workspace_id),
                            "quota_bytes": settings.workspace_quota_mb * 1024 * 1024}}

    # ------------------------------------------------------------ meta

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "engine": engine.name,
                "ocr": ocr_available(), "ocr_version": ocr_version(),
                "signup_open": settings.signup == "open" or db.count_workspaces() == 0,
                "first_run": db.count_workspaces() == 0,
                "ephemeral_storage": ephemeral,
                "storage": "huggingface" if saving else ("temporary" if ephemeral else "disk"),
                "storage_error": hub.last_error if hub is not None else None,
                "max_upload_mb": settings.max_upload_mb}

    @app.get("/api/doc-types")
    def doc_types() -> list[dict[str, Any]]:
        return doc_type_options()

    @app.get("/api/roles")
    def roles() -> list[dict[str, str]]:
        return [{"key": r, "label": ROLE_LABELS[r], "help": ROLE_HELP[r]} for r in ROLES]

    # ------------------------------------------------------------ accounts

    @app.post("/api/auth/signup", status_code=201)
    def signup(body: SignupIn, request: Request, response: Response) -> dict[str, Any]:
        if settings.signup != "open" and db.count_workspaces() > 0:
            raise HTTPException(403, "New sign-ups are closed on this server. Ask your administrator for an invite.")
        ip = client_ip(request)
        if ip_limiter.blocked(f"signup:{ip}"):
            raise HTTPException(429, "Too many attempts. Please wait a few minutes and try again.")
        ip_limiter.hit(f"signup:{ip}")
        email = normalize_email(body.email)
        if not valid_email(email):
            raise HTTPException(422, "Enter a valid email address.")
        check_password(body.password)
        if db.get_user_by_email(email):
            raise HTTPException(409, "An account with this email already exists. Sign in instead.")
        ws, user = db.create_workspace_with_owner(body.workspace.strip(), body.name.strip(), email,
                                                  hash_password(body.password))
        db.audit(ws["id"], None, "workspace_created", actor=user["name"], user_id=user["id"],
                 detail={"workspace": ws["name"]})
        start_session(request, response, user)
        return me_payload(Principal(ws["id"], "owner", user["name"], user["id"]))

    @app.post("/api/auth/login")
    def login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
        email = normalize_email(body.email)
        ip = client_ip(request)
        if login_limiter.blocked(f"email:{email}") or ip_limiter.blocked(f"ip:{ip}"):
            raise HTTPException(429, "Too many sign-in attempts. Please wait 15 minutes and try again.")
        user = db.get_user_by_email(email, secret=True)
        if user is None:
            burn_time(body.password)
        ok = user is not None and verify_password(body.password, user["password_hash"])
        if not ok:
            login_limiter.hit(f"email:{email}")
            ip_limiter.hit(f"ip:{ip}")
            raise HTTPException(401, "Email or password is incorrect.")
        if not user["active"]:
            raise HTTPException(403, "This account has been deactivated. Ask an admin of your workspace.")
        login_limiter.reset(f"email:{email}")
        start_session(request, response, user)
        db.audit(user["workspace_id"], None, "signed_in", actor=user["name"], user_id=user["id"])
        return me_payload(Principal(user["workspace_id"], user["role"], user["name"], user["id"]))

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request) -> Response:
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            db.delete_session(token_hash(token))
        out = Response(status_code=204)
        out.delete_cookie(SESSION_COOKIE, path="/")
        return out

    @app.get("/api/me")
    def me(p: Principal = Depends(principal)) -> dict[str, Any]:
        return me_payload(p)

    @app.patch("/api/me")
    def update_me(body: ProfileIn, p: Principal = Depends(person)) -> dict[str, Any]:
        db.update_user(p.user_id, name=body.name.strip())  # type: ignore[arg-type]
        return me_payload(p)

    @app.post("/api/me/password", status_code=204)
    def change_password(body: ChangePasswordIn, p: Principal = Depends(person)) -> Response:
        user = db.get_user(p.user_id, secret=True)  # type: ignore[arg-type]
        if not user or not verify_password(body.current_password, user["password_hash"]):
            raise HTTPException(422, "Your current password is incorrect.")
        check_password(body.new_password)
        db.update_user(p.user_id, password_hash=hash_password(body.new_password))  # type: ignore[arg-type]
        db.delete_user_sessions(p.user_id, keep=p.session_hash)  # type: ignore[arg-type]
        audit(p, None, "password_changed")
        return Response(status_code=204)

    # -- invite and reset links (public: the token is the credential)

    @app.get("/api/links/invite/{token}")
    def view_invite(token: str) -> dict[str, Any]:
        link = db.get_link(token_hash(token), "invite")
        if not link:
            raise HTTPException(404, "This invitation link is invalid, was already used, or has expired.")
        ws = db.get_workspace(link["workspace_id"])
        return {"workspace": ws["name"] if ws else "", "email": link["email"], "role": link["role"],
                "role_label": ROLE_LABELS.get(link["role"], link["role"]), "invited_by": link["created_by"],
                "account_exists": db.get_user_by_email(link["email"]) is not None}

    @app.post("/api/links/invite/{token}", status_code=201)
    def accept_invite(token: str, body: AcceptInviteIn, request: Request, response: Response) -> dict[str, Any]:
        h = token_hash(token)
        link = db.get_link(h, "invite")
        if not link:
            raise HTTPException(404, "This invitation link is invalid, was already used, or has expired.")
        if db.get_user_by_email(link["email"]):
            raise HTTPException(409, "An account with this email already exists. Each email can belong to one workspace.")
        check_password(body.password)
        if not db.use_link(h):
            raise HTTPException(404, "This invitation link was already used.")
        user = db.add_user(link["workspace_id"], body.name.strip(), link["email"], link["role"], hash_password(body.password))
        db.audit(link["workspace_id"], None, "member_joined", actor=user["name"], user_id=user["id"],
                 detail={"email": user["email"], "role": user["role"]})
        start_session(request, response, user)
        return me_payload(Principal(user["workspace_id"], user["role"], user["name"], user["id"]))

    @app.get("/api/links/reset/{token}")
    def view_reset(token: str) -> dict[str, Any]:
        link = db.get_link(token_hash(token), "reset")
        user = db.get_user(link["user_id"]) if link else None
        if not link or not user:
            raise HTTPException(404, "This password-reset link is invalid, was already used, or has expired.")
        return {"email": user["email"], "name": user["name"]}

    @app.post("/api/links/reset/{token}")
    def use_reset(token: str, body: PasswordIn, request: Request, response: Response) -> dict[str, Any]:
        h = token_hash(token)
        link = db.get_link(h, "reset")
        user = db.get_user(link["user_id"]) if link else None
        if not link or not user:
            raise HTTPException(404, "This password-reset link is invalid, was already used, or has expired.")
        check_password(body.password)
        if not db.use_link(h):
            raise HTTPException(404, "This password-reset link was already used.")
        db.update_user(user["id"], password_hash=hash_password(body.password))
        db.delete_user_sessions(user["id"])
        db.audit(user["workspace_id"], None, "password_reset", actor=user["name"], user_id=user["id"])
        if not user["active"]:
            raise HTTPException(403, "Password updated, but this account is deactivated.")
        start_session(request, response, user)
        return me_payload(Principal(user["workspace_id"], user["role"], user["name"], user["id"]))

    # ------------------------------------------------------------ team & workspace (admins)

    @app.get("/api/team")
    def team(p: Principal = Depends(person)) -> dict[str, Any]:
        return {"members": db.list_users(p.workspace_id),
                "invites": db.pending_invites(p.workspace_id) if role_at_least(p.role, "admin") else []}

    @app.post("/api/team/invites", status_code=201)
    def invite(body: InviteIn, request: Request, p: Principal = Depends(person)) -> dict[str, Any]:
        p.need("admin")
        email = normalize_email(body.email)
        if not valid_email(email):
            raise HTTPException(422, "Enter a valid email address.")
        if body.role not in ROLES:
            raise HTTPException(422, "Unknown role.")
        if body.role == "owner" and p.role != "owner":
            raise HTTPException(403, "Only an owner can invite another owner.")
        existing = db.get_user_by_email(email)
        if existing:
            where = "your workspace" if existing["workspace_id"] == p.workspace_id else "another workspace"
            raise HTTPException(409, f"{email} already has an account in {where}.")
        token = new_token()
        db.create_link(token_hash(token), "invite", p.workspace_id, created_by=p.name, email=email, role=body.role, days=7)
        audit(p, None, "member_invited", {"email": email, "role": body.role})
        return {"link": link_url(request, "invite", token), "email": email, "role": body.role, "expires_in_days": 7}

    @app.delete("/api/team/invites/{invite_id}", status_code=204)
    def cancel_invite(invite_id: str, p: Principal = Depends(person)) -> Response:
        p.need("admin")
        if not db.cancel_invite(p.workspace_id, invite_id):
            raise HTTPException(404, "Invitation not found")
        audit(p, None, "invite_cancelled")
        return Response(status_code=204)

    def get_member(p: Principal, user_id: str) -> dict[str, Any]:
        user = db.get_user(user_id)
        if not user or user["workspace_id"] != p.workspace_id:
            raise HTTPException(404, "Team member not found")
        return user

    @app.patch("/api/team/members/{user_id}")
    def update_member(user_id: str, body: MemberUpdate, p: Principal = Depends(person)) -> dict[str, Any]:
        p.need("admin")
        user = get_member(p, user_id)
        if user_id == p.user_id:
            raise HTTPException(422, "You can't change your own role or deactivate yourself.")
        if user["role"] == "owner" and p.role != "owner":
            raise HTTPException(403, "Only an owner can change another owner.")
        changes: dict[str, Any] = {}
        if body.role is not None and body.role != user["role"]:
            if body.role not in ROLES:
                raise HTTPException(422, "Unknown role.")
            if body.role == "owner" and p.role != "owner":
                raise HTTPException(403, "Only an owner can make someone an owner.")
            changes["role"] = body.role
        if body.active is not None and body.active != user["active"]:
            changes["active"] = body.active
        demoting_owner = user["role"] == "owner" and (changes.get("role", "owner") != "owner" or changes.get("active") is False)
        if demoting_owner and db.count_owners(p.workspace_id) <= 1:
            raise HTTPException(422, "A workspace needs at least one owner.")
        if changes:
            updated = db.update_user(user_id, **changes)
            if changes.get("active") is False:
                db.delete_user_sessions(user_id)
            audit(p, None, "member_updated", {"member": user["email"], **{k: str(v) for k, v in changes.items()}})
            return updated  # type: ignore[return-value]
        return user

    @app.post("/api/team/members/{user_id}/reset-link", status_code=201)
    def reset_link(user_id: str, request: Request, p: Principal = Depends(person)) -> dict[str, Any]:
        p.need("admin")
        user = get_member(p, user_id)
        if user["role"] == "owner" and p.role != "owner":
            raise HTTPException(403, "Only an owner can reset another owner's password.")
        token = new_token()
        db.create_link(token_hash(token), "reset", p.workspace_id, created_by=p.name, user_id=user_id, days=1)
        audit(p, None, "reset_link_created", {"member": user["email"]})
        return {"link": link_url(request, "reset", token), "email": user["email"], "expires_in_hours": 24}

    @app.patch("/api/workspace")
    def rename_workspace(body: WorkspaceIn, p: Principal = Depends(person)) -> dict[str, Any]:
        p.need("admin")
        db.rename_workspace(p.workspace_id, body.name.strip())
        audit(p, None, "workspace_renamed", {"name": body.name.strip()})
        return me_payload(p)

    @app.get("/api/api-keys")
    def api_keys(p: Principal = Depends(person)) -> list[dict[str, Any]]:
        p.need("admin")
        return db.list_api_keys(p.workspace_id)

    @app.post("/api/api-keys", status_code=201)
    def create_api_key(body: ApiKeyIn, p: Principal = Depends(person)) -> dict[str, Any]:
        p.need("admin")
        key = new_token("dm_")
        record = db.create_api_key(p.workspace_id, body.name.strip(), token_hash(key), key[:7], p.name)
        audit(p, None, "api_key_created", {"name": record["name"]})
        return {**record, "key": key}

    @app.delete("/api/api-keys/{key_id}", status_code=204)
    def revoke_api_key(key_id: str, p: Principal = Depends(person)) -> Response:
        p.need("admin")
        if not db.revoke_api_key(p.workspace_id, key_id):
            raise HTTPException(404, "API key not found")
        audit(p, None, "api_key_revoked", {"id": key_id})
        return Response(status_code=204)

    # ------------------------------------------------------------ dashboard

    @app.get("/api/stats")
    def stats(p: Principal = Depends(principal)) -> dict[str, Any]:
        return db.stats(p.workspace_id)

    # ------------------------------------------------------------ documents

    def enqueue(p: Principal, name: str, data: bytes, background: BackgroundTasks) -> dict[str, Any]:
        ext = Path(name).suffix.lower()
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)[-120:]
        stored = settings.upload_dir / f"{uuid.uuid4().hex}_{safe}"
        stored.write_bytes(data)
        doc = db.create_document(workspace_id=p.workspace_id, filename=name, stored_path=str(stored),
                                 media_type=MEDIA_TYPES.get(ext), size_bytes=len(data),
                                 sha256=hashlib.sha256(data).hexdigest(), uploaded_by=p.name)
        audit(p, doc["id"], "uploaded", {"filename": name, "size_bytes": len(data)})
        background.add_task(process_document, db, engine, doc["id"])
        return _public(doc)

    def quota_left(p: Principal) -> int:
        return settings.workspace_quota_mb * 1024 * 1024 - db.storage_used(p.workspace_id)

    @app.post("/api/documents", status_code=202)
    async def upload(background: BackgroundTasks, files: list[UploadFile] = File(...),
                     p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("reviewer")
        if not files:
            raise HTTPException(400, "No files uploaded")
        created, rejected = [], []
        limit = settings.max_upload_mb * 1024 * 1024
        room = quota_left(p)
        for upload_file in files:
            name = Path(upload_file.filename or "document").name
            ext = Path(name).suffix.lower()
            if ext not in SUPPORTED_EXTENSIONS:
                rejected.append({"filename": name, "reason": f"Unsupported file type {ext or '(none)'}. "
                                                             f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"})
                continue
            data = await upload_file.read()
            if not data:
                rejected.append({"filename": name, "reason": "The file is empty."})
                continue
            if len(data) > limit:
                rejected.append({"filename": name, "reason": f"The file is larger than {settings.max_upload_mb} MB."})
                continue
            if len(data) > room:
                rejected.append({"filename": name, "reason": "Your workspace's storage is full. Delete old documents "
                                                             "to make room."})
                continue
            room -= len(data)
            created.append(enqueue(p, name, data, background))
        if not created:
            return JSONResponse(status_code=400, content={"documents": [], "rejected": rejected,
                                                          "detail": "; ".join(r["reason"] for r in rejected)})
        return {"documents": created, "rejected": rejected}

    @app.get("/api/samples")
    def list_samples(p: Principal = Depends(principal)) -> list[str]:
        d = settings.samples_dir
        return sorted(f.name for f in d.iterdir() if f.suffix.lower() in SUPPORTED_EXTENSIONS) if d.is_dir() else []

    @app.post("/api/samples/load", status_code=202)
    def load_samples(background: BackgroundTasks, p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("reviewer")
        names = list_samples(p)
        if not names:
            raise HTTPException(404, "No sample documents are available on this server")
        files = [(n, (settings.samples_dir / n).read_bytes()) for n in names]
        if sum(len(b) for _, b in files) > quota_left(p):
            raise HTTPException(413, "Your workspace's storage is full. Delete old documents to make room.")
        docs = [enqueue(p, n, data, background) for n, data in files]
        return {"documents": docs, "rejected": []}

    @app.get("/api/documents")
    def list_documents(status: str | None = None, queue: str | None = None, doc_type: str | None = None,
                       q: str | None = None, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                       p: Principal = Depends(principal)) -> dict[str, Any]:
        docs, total = db.list_documents(p.workspace_id, status=status, queue=queue, doc_type=doc_type, search=q,
                                        limit=limit, offset=offset)
        return {"documents": [_public(d) for d in docs], "total": total, "limit": limit, "offset": offset}

    @app.get("/api/documents/{doc_id}")
    def get_document(doc_id: str, p: Principal = Depends(principal)) -> dict[str, Any]:
        doc = get_doc(p, doc_id)
        out = _public(doc, full=True)
        out["schema"] = next(t for t in doc_type_options() if t["key"] == get_doc_type(doc.get("doc_type")).key)
        return out

    @app.get("/api/documents/{doc_id}/file")
    def get_file(doc_id: str, p: Principal = Depends(principal)) -> FileResponse:
        doc = get_doc(p, doc_id)
        path = Path(doc["stored_path"])
        if not path.exists():
            raise HTTPException(410, "The original file is no longer stored")
        return FileResponse(path, media_type=doc.get("media_type") or "application/octet-stream",
                            filename=doc["filename"], content_disposition_type="inline")

    @app.patch("/api/documents/{doc_id}")
    def update_document(doc_id: str, body: FieldUpdate, p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("reviewer")
        doc = get_doc(p, doc_id)
        if doc["status"] in {"queued", "processing"}:
            raise HTTPException(409, "The document is still being processed")
        doc_type = body.doc_type or doc.get("doc_type") or "other"
        if doc_type not in DOC_TYPES:
            raise HTTPException(422, f"Unknown document type '{doc_type}'")
        schema = get_doc_type(doc_type)
        current = doc.get("fields") or {}
        incoming = body.fields or {}
        unknown = set(incoming) - {f.name for f in schema.fields}
        if unknown:
            raise HTTPException(422, f"Unknown fields for {schema.label}: {', '.join(sorted(unknown))}")
        fields = {f.name: coerce_value(f, incoming[f.name]) if f.name in incoming else current.get(f.name) for f in schema.fields}
        changes = {k: {"from": current.get(k), "to": v} for k, v in fields.items() if current.get(k) != v}
        if doc_type != doc.get("doc_type"):
            changes["doc_type"] = {"from": doc.get("doc_type"), "to": doc_type}
        updated = reevaluate(db, doc, doc_type, fields)
        audit(p, doc_id, "fields_updated", changes)
        return _public(updated, full=True)

    @app.post("/api/documents/{doc_id}/approve")
    def approve(doc_id: str, body: ReviewAction, p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("reviewer")
        doc = get_doc(p, doc_id)
        if doc["status"] in {"queued", "processing", "failed"}:
            raise HTTPException(409, f"A document that is {doc['status']} cannot be approved")
        blocking = [i for i in doc.get("validation") or [] if i["severity"] == "error"]
        if blocking and not body.comment.strip():
            raise HTTPException(422, "This document has validation errors: add a comment explaining the override to approve it.")
        updated = db.update_document(doc_id, status="approved", reviewed_by=p.name, review_comment=body.comment)
        audit(p, doc_id, "approved", {"comment": body.comment, "overrode_errors": len(blocking)})
        return _public(updated, full=True)  # type: ignore[arg-type]

    @app.post("/api/documents/{doc_id}/reject")
    def reject(doc_id: str, body: ReviewAction, p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("reviewer")
        doc = get_doc(p, doc_id)
        if doc["status"] in {"queued", "processing"}:
            raise HTTPException(409, "The document is still being processed")
        if not body.comment.strip():
            raise HTTPException(422, "A reason is required to reject a document.")
        updated = db.update_document(doc_id, status="rejected", reviewed_by=p.name, review_comment=body.comment)
        audit(p, doc_id, "rejected", {"comment": body.comment})
        return _public(updated, full=True)  # type: ignore[arg-type]

    @app.post("/api/documents/{doc_id}/reprocess", status_code=202)
    def reprocess(doc_id: str, background: BackgroundTasks, p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("reviewer")
        doc = get_doc(p, doc_id)
        if doc["status"] in {"queued", "processing"}:
            raise HTTPException(409, "The document is already being processed")
        db.update_document(doc_id, status="queued")
        audit(p, doc_id, "reprocess_requested")
        background.add_task(process_document, db, engine, doc_id)
        return _public(db.get_document(doc_id))  # type: ignore[arg-type]

    @app.delete("/api/documents/{doc_id}", status_code=204)
    def delete_document(doc_id: str, p: Principal = Depends(principal)) -> Response:
        p.need("admin")
        doc = get_doc(p, doc_id)
        Path(doc["stored_path"]).unlink(missing_ok=True)
        db.delete_document(doc_id)
        audit(p, doc_id, "deleted", {"filename": doc["filename"]})
        return Response(status_code=204)

    @app.get("/api/documents/{doc_id}/audit")
    def document_audit(doc_id: str, p: Principal = Depends(principal)) -> list[dict[str, Any]]:
        get_doc(p, doc_id)
        return db.audit_for(p.workspace_id, doc_id)

    @app.get("/api/documents/{doc_id}/export")
    def export_document(doc_id: str, format: str = Query("json", pattern="^(json|csv)$"),
                        p: Principal = Depends(principal)) -> Response:
        doc = get_doc(p, doc_id)
        payload = {k: doc.get(k) for k in ("id", "filename", "doc_type", "confidence", "summary", "fields",
                                            "validation_status", "validation", "queue", "status", "processed_at")}
        stem = Path(doc["filename"]).stem
        if format == "json":
            return JSONResponse(payload, headers={"Content-Disposition": f'attachment; filename="{stem}.json"'})
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["field", "value"])
        for k, v in (doc.get("fields") or {}).items():
            if k == "line_items" and v:
                for i, item in enumerate(v, 1):
                    writer.writerow([f"line_item_{i}", f"{item.get('description')} | qty {item.get('quantity')} | "
                                                       f"unit {item.get('unit_price')} | amount {item.get('amount')}"])
            else:
                writer.writerow([k, "; ".join(v) if isinstance(v, list) else ("" if v is None else v)])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})

    @app.get("/api/export.csv")
    def export_all(status: str | None = None, queue: str | None = None, doc_type: str | None = None,
                   p: Principal = Depends(principal)) -> Response:
        docs, _ = db.list_documents(p.workspace_id, status=status, queue=queue, doc_type=doc_type, limit=100000)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "filename", "doc_type", "confidence", "status", "queue", "validation_status",
                         "key_reference", "key_amount", "summary", "uploaded_by", "reviewed_by", "created_at"])
        for d in docs:
            f = d.get("fields") or {}
            ref = next((f.get(k) for k in ("invoice_number", "po_number", "claim_number", "title", "account_number") if f.get(k)), "")
            amount = next((f.get(k) for k in ("total", "claim_amount", "contract_value", "closing_balance") if f.get(k) is not None), "")
            writer.writerow([d["id"], d["filename"], d.get("doc_type"), d.get("confidence"), d["status"], d.get("queue"),
                             d.get("validation_status"), ref, amount, d.get("summary"), d.get("uploaded_by"),
                             d.get("reviewed_by"), d["created_at"]])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="documind-export.csv"'})

    # ------------------------------------------------------------ compare

    @app.post("/api/compare")
    def compare(body: CompareRequest, p: Principal = Depends(principal)) -> dict[str, Any]:
        if body.a == body.b:
            raise HTTPException(422, "Choose two different documents to compare")
        a, b = get_doc(p, body.a), get_doc(p, body.b)
        for d in (a, b):
            if d["status"] in {"queued", "processing"}:
                raise HTTPException(409, f"{d['filename']} is still being processed")
        result = compare_documents(a, b)
        audit(p, None, "compared", {"a": body.a, "b": body.b})
        return result

    # ------------------------------------------------------------ queues & rules

    @app.get("/api/queues")
    def queues(p: Principal = Depends(principal)) -> list[dict[str, Any]]:
        counts: dict[str, dict[str, int]] = {}
        docs, _ = db.list_documents(p.workspace_id, limit=100000)
        for d in docs:
            if not d.get("queue"):
                continue
            c = counts.setdefault(d["queue"], {"total": 0, "open": 0})
            c["total"] += 1
            if d["status"] in {"needs_review", "processed"}:
                c["open"] += 1
        for r in db.list_rules(p.workspace_id):
            counts.setdefault(r["queue"], {"total": 0, "open": 0})
        return [{"queue": q, **c} for q, c in sorted(counts.items())]

    @app.get("/api/rules")
    def list_rules(p: Principal = Depends(principal)) -> dict[str, Any]:
        return {"rules": db.list_rules(p.workspace_id), "operators": OPERATORS,
                "fields": ["doc_type", "confidence", "validation_status", "duplicate", "ocr", "filename"] +
                          sorted({f"fields.{f.name}" for t in DOC_TYPES.values() for f in t.fields if f.type != "line_items"})}

    def _check_rule(body: RuleIn) -> dict[str, Any]:
        rule = body.model_dump()
        errors = validate_rule(rule)
        if errors:
            raise HTTPException(422, "; ".join(errors))
        return rule

    @app.post("/api/rules", status_code=201)
    def create_rule(body: RuleIn, p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("admin")
        rule = db.create_rule(p.workspace_id, _check_rule(body))
        audit(p, None, "rule_created", rule)
        return rule

    @app.put("/api/rules/{rule_id}")
    def update_rule(rule_id: str, body: RuleIn, p: Principal = Depends(principal)) -> dict[str, Any]:
        p.need("admin")
        if not db.get_rule(p.workspace_id, rule_id):
            raise HTTPException(404, "Rule not found")
        rule = db.update_rule(p.workspace_id, rule_id, _check_rule(body))
        audit(p, None, "rule_updated", rule)
        return rule  # type: ignore[return-value]

    @app.delete("/api/rules/{rule_id}", status_code=204)
    def delete_rule(rule_id: str, p: Principal = Depends(principal)) -> Response:
        p.need("admin")
        if not db.delete_rule(p.workspace_id, rule_id):
            raise HTTPException(404, "Rule not found")
        audit(p, None, "rule_deleted", {"id": rule_id})
        return Response(status_code=204)

    @app.post("/api/rules/test")
    def test_rule(body: RuleTest, p: Principal = Depends(principal)) -> dict[str, Any]:
        doc = get_doc(p, body.document_id)
        context = {"doc_type": doc.get("doc_type"), "confidence": doc.get("confidence"),
                   "validation_status": doc.get("validation_status") or validation_status(doc.get("validation") or []),
                   "fields": doc.get("fields") or {}, "filename": doc["filename"], "duplicate": bool(doc.get("duplicate_of"))}
        rules = db.list_rules(p.workspace_id)
        if body.rule is not None:
            candidate = _check_rule(body.rule)
            candidate["id"] = "__candidate__"
            rules = [candidate]
        queue, rule = route(context, rules)
        return {"queue": queue, "matched_rule": rule["name"] if rule else None, "matched": rule is not None}

    @app.get("/api/audit")
    def audit_log(limit: int = Query(100, ge=1, le=1000), p: Principal = Depends(principal)) -> list[dict[str, Any]]:
        return db.audit_for(p.workspace_id, None, limit)

    # ------------------------------------------------------------ web app

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app


def get_app() -> FastAPI:
    return create_app()
