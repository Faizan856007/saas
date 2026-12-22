import time
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app import config
from app.db import execute, fetch_all, fetch_one, iso_utc, sync_expired_clients
from app.security import (
    create_session_token,
    get_current_user,
    hash_password,
    resolve_workspace_client_id,
    verify_password,
)

router = APIRouter(prefix="/api", tags=["Auth & Workspace"])

LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 15 * 60
_login_failures: dict[str, list[float]] = {}


def _recent_failures(key: str) -> list[float]:
    cutoff = time.time() - LOGIN_WINDOW_SECONDS
    recent = [t for t in _login_failures.get(key, []) if t > cutoff]
    _login_failures[key] = recent
    return recent


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key="tp_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        max_age=60 * 60 * 24 * 7,
    )


@router.get("/public/config")
def public_config():
    return {"demo_mode": config.SEED_DEMO_DATA}


class LoginRequest(BaseModel):
    email: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=6)


class ThemeRequest(BaseModel):
    theme: str = Field(pattern="^(light|dark)$")


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = ""


@router.post("/auth/login")
def login(body: LoginRequest, request: Request, response: Response):
    sync_expired_clients()
    email = body.email.strip().lower()
    attempt_key = f"{request.client.host if request.client else '?'}|{email}"
    if len(_recent_failures(attempt_key)) >= LOGIN_MAX_FAILURES:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again in 15 minutes.")
    user = fetch_one(
        """
        SELECT u.*, c.company_name, c.category, c.plan_tier, c.plan_expires_at, c.status AS client_status
        FROM users u
        LEFT JOIN clients c ON c.id = u.client_id
        WHERE LOWER(u.email) = ?
        """,
        (email,),
    )
    if not user or not verify_password(body.password, user["password_hash"]):
        _login_failures.setdefault(attempt_key, []).append(time.time())
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user["is_active"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is disabled")
    if user["role"] == "client" and user["client_status"] == "suspended":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Client workspace is suspended. Contact agency admin.")

    _login_failures.pop(attempt_key, None)
    execute("UPDATE users SET last_login_at = ? WHERE id = ?", (iso_utc(), user["id"]))
    token = create_session_token(user["id"], user["role"], user["client_id"], user["password_hash"])
    _set_session_cookie(response, token)
    return {
        "token": token,
        "user": {
            "id": user["id"],
            "email": user["email"],
            "full_name": user["full_name"],
            "role": user["role"],
            "client_id": user["client_id"],
            "theme": user["theme"],
            "company_name": user["company_name"],
            "plan_tier": user["plan_tier"],
            "plan_expires_at": user["plan_expires_at"],
            "client_status": user["client_status"],
        },
    }


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie("tp_session")
    return {"ok": True}


@router.get("/auth/me")
def get_me(user: dict = Depends(get_current_user)):
    sync_expired_clients()
    agency = fetch_one("SELECT * FROM agency_settings WHERE id = 1")
    workspaces = []
    if user["role"] == "admin":
        workspaces = fetch_all(
            "SELECT id, company_name, category, plan_tier, plan_expires_at, status FROM clients ORDER BY company_name ASC"
        )
    elif user["client_id"]:
        c = fetch_one(
            "SELECT id, company_name, category, plan_tier, plan_expires_at, status FROM clients WHERE id = ?",
            (user["client_id"],),
        )
        if c:
            workspaces = [c]
    return {"user": user, "agency": agency, "workspaces": workspaces}


@router.post("/auth/change-password")
def change_password(body: ChangePasswordRequest, response: Response, user: dict = Depends(get_current_user)):
    row = fetch_one("SELECT password_hash FROM users WHERE id = ?", (user["id"],))
    if not row or not verify_password(body.current_password, row["password_hash"]):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    new_hash = hash_password(body.new_password)
    execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user["id"]))
    _set_session_cookie(response, create_session_token(user["id"], user["role"], user["client_id"], new_hash))
    return {"ok": True, "message": "Password updated"}


@router.patch("/auth/theme")
def update_theme(body: ThemeRequest, user: dict = Depends(get_current_user)):
    execute("UPDATE users SET theme = ? WHERE id = ?", (body.theme, user["id"]))
    return {"ok": True, "theme": body.theme}


@router.get("/projects")
def list_projects(client_id: str = Depends(resolve_workspace_client_id)):
    rows = fetch_all(
        """
        SELECT p.*,
               (SELECT COUNT(*) FROM landing_pages lp WHERE lp.project_id = p.id) AS lp_count,
               (SELECT COUNT(*) FROM telegram_members m WHERE m.project_id = p.id AND m.current_status = 'joined') AS joined_count,
               (SELECT COUNT(*) FROM sessions s WHERE s.project_id = p.id) AS session_count,
               b.bot_username, b.health_status, b.is_active AS bot_active
        FROM projects p
        LEFT JOIN telegram_bots b ON b.project_id = p.id
        WHERE p.client_id = ?
        ORDER BY p.created_at DESC
        """,
        (client_id,),
    )
    return {"projects": rows}


@router.post("/projects")
def create_project(body: ProjectCreateRequest, client_id: str = Depends(resolve_workspace_client_id)):
    pid = f"prj-{uuid.uuid4().hex[:8]}"
    now_s = iso_utc()
    execute(
        "INSERT INTO projects (id, client_id, name, description, created_at) VALUES (?, ?, ?, ?, ?)",
        (pid, client_id, body.name.strip(), body.description.strip(), now_s),
    )
    # Initialize default bot & meta placeholders for clean UX
    execute(
        """
        INSERT INTO telegram_bots (id, client_id, project_id, webhook_secret, health_status, health_message, is_active, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'unconfigured', 'Enter Bot Token & Channel ID to connect', 0, ?, ?)
        """,
        (f"bot-{uuid.uuid4().hex[:8]}", client_id, pid, f"whsec_{uuid.uuid4().hex[:16]}", now_s, now_s),
    )
    execute(
        """
        INSERT INTO meta_configs (id, client_id, project_id, updated_at)
        VALUES (?, ?, ?, ?)
        """,
        (f"meta-{uuid.uuid4().hex[:8]}", client_id, pid, now_s),
    )
    project = fetch_one("SELECT * FROM projects WHERE id = ?", (pid,))
    return {"project": project}


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    deleted = execute("DELETE FROM projects WHERE id = ? AND client_id = ?", (project_id, client_id))
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"ok": True}
