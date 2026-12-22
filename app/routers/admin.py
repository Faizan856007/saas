import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.db import execute, fetch_all, fetch_one, get_conn, iso_utc, sync_expired_clients
from app.security import generate_credentials_password, hash_password, require_admin
from app.services.telegram_client import resume_paused_approvals

router = APIRouter(prefix="/api/admin", tags=["Admin Master Panel"])

VALID_CATEGORIES = ("Gaming", "Gambling", "Forex", "Crypto", "Education", "Other")
VALID_PLANS = ("Starter", "Pro", "Agency", "Custom")
VALID_STATUSES = ("active", "suspended", "expired")


class ClientCreateRequest(BaseModel):
    company_name: str = Field(min_length=2, max_length=120)
    contact_name: str = ""
    email: Optional[str] = None
    password: Optional[str] = None
    auto_generate_credentials: bool = False
    category: str = "Crypto"
    plan_tier: str = "Starter"
    plan_expires_at: str  # ISO datetime string e.g. 2027-01-31T23:59
    notes: str = ""


class ClientUpdateRequest(BaseModel):
    company_name: Optional[str] = None
    contact_name: Optional[str] = None
    category: Optional[str] = None
    plan_tier: Optional[str] = None
    plan_expires_at: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class ResetPasswordRequest(BaseModel):
    new_password: Optional[str] = None
    auto_generate: bool = True


class AgencySettingsUpdate(BaseModel):
    agency_name: str = Field(min_length=2, max_length=120)
    logo_url: str = ""
    footer_watermark: str = ""
    telegram_channel_url: str = ""
    support_telegram_url: str = ""
    primary_color: str = "#6366f1"


def _normalize_iso(dt_str: str) -> str:
    try:
        parsed = datetime.fromisoformat(dt_str.strip().replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid plan expiry date")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return iso_utc(parsed.astimezone(timezone.utc))


@router.get("/overview")
def get_admin_overview(_admin: dict = Depends(require_admin)):
    sync_expired_clients()
    totals = fetch_one(
        """
        SELECT
            (SELECT COUNT(*) FROM clients) AS total_clients,
            (SELECT COUNT(*) FROM clients WHERE status = 'expired') AS expired_plans,
            (SELECT COUNT(*) FROM clients WHERE status = 'suspended') AS suspended_clients,
            (SELECT COUNT(*) FROM landing_pages WHERE is_active = 1) AS active_landing_pages,
            (SELECT COUNT(*) FROM landing_pages) AS total_landing_pages,
            (SELECT COUNT(*) FROM telegram_bots WHERE is_active = 1 AND health_status = 'healthy') AS active_bots,
            (SELECT COUNT(*) FROM sessions) AS total_traffic,
            (SELECT COUNT(*) FROM sessions WHERE clicked_join = 1) AS total_clicks,
            (SELECT COUNT(*) FROM telegram_members WHERE current_status = 'joined' AND is_simulated = 0) AS total_leads,
            (SELECT COUNT(*) FROM capi_events WHERE status = 'sent' AND is_test = 0) AS capi_conversions
        """
    )

    clients_monitor = fetch_all(
        """
        SELECT c.*,
               u.email AS login_email,
               u.last_login_at,
               (SELECT COUNT(*) FROM projects p WHERE p.client_id = c.id) AS project_count,
               (SELECT COUNT(*) FROM landing_pages lp WHERE lp.client_id = c.id) AS lp_count,
               (SELECT COUNT(*) FROM telegram_bots tb WHERE tb.client_id = c.id AND tb.is_active = 1) AS active_bot_count,
               (SELECT COUNT(*) FROM sessions s WHERE s.client_id = c.id) AS traffic_count,
               (SELECT COUNT(*) FROM telegram_members tm WHERE tm.client_id = c.id AND tm.current_status = 'joined' AND tm.is_simulated = 0) AS joined_count,
               (SELECT COUNT(*) FROM capi_events ce WHERE ce.client_id = c.id AND ce.status = 'sent' AND ce.is_test = 0) AS capi_sent_count
        FROM clients c
        LEFT JOIN users u ON u.client_id = c.id AND u.role = 'client'
        ORDER BY c.created_at DESC
        """
    )
    agency = fetch_one("SELECT * FROM agency_settings WHERE id = 1")
    return {"totals": totals, "clients": clients_monitor, "agency": agency}


@router.get("/clients")
def list_clients(_admin: dict = Depends(require_admin)):
    sync_expired_clients()
    rows = fetch_all(
        """
        SELECT c.*, u.email AS login_email, u.id AS user_id,
               (SELECT COUNT(*) FROM projects p WHERE p.client_id = c.id) AS project_count,
               (SELECT COUNT(*) FROM landing_pages lp WHERE lp.client_id = c.id) AS lp_count,
               (SELECT COUNT(*) FROM telegram_bots tb WHERE tb.client_id = c.id AND tb.is_active = 1) AS active_bot_count,
               (SELECT COUNT(*) FROM sessions s WHERE s.client_id = c.id) AS traffic_count,
               (SELECT COUNT(*) FROM telegram_members tm WHERE tm.client_id = c.id AND tm.current_status = 'joined') AS leads_count
        FROM clients c
        LEFT JOIN users u ON u.client_id = c.id AND u.role = 'client'
        ORDER BY c.created_at DESC
        """
    )
    return {"clients": rows}


@router.post("/clients")
def create_client(body: ClientCreateRequest, _admin: dict = Depends(require_admin)):
    if body.category not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Category must be one of {VALID_CATEGORIES}")
    if body.plan_tier not in VALID_PLANS:
        raise HTTPException(status_code=400, detail=f"Plan must be one of {VALID_PLANS}")

    slug_base = "".join(ch for ch in body.company_name.lower() if ch.isalnum())[:12] or "client"
    email = (body.email or "").strip().lower()
    if body.auto_generate_credentials or not email:
        email = f"{slug_base}.{uuid.uuid4().hex[:4]}@client.telepulse.local"

    existing = fetch_one("SELECT id FROM users WHERE LOWER(email) = ?", (email,))
    if existing:
        raise HTTPException(status_code=409, detail="A user with this email already exists")

    raw_password = body.password.strip() if (body.password and not body.auto_generate_credentials) else generate_credentials_password(12)
    if len(raw_password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    now_s = iso_utc()
    expires_s = _normalize_iso(body.plan_expires_at)
    status_val = "expired" if expires_s < now_s else "active"
    cid = f"cli-{uuid.uuid4().hex[:8]}"
    uid = str(uuid.uuid4())
    pid = f"prj-{uuid.uuid4().hex[:8]}"

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO clients (id, company_name, contact_name, category, plan_tier, plan_expires_at, status, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid,
                body.company_name.strip(),
                body.contact_name.strip() or body.company_name.strip(),
                body.category,
                body.plan_tier,
                expires_s,
                status_val,
                body.notes.strip(),
                now_s,
                now_s,
            ),
        )
        conn.execute(
            """
            INSERT INTO users (id, email, full_name, password_hash, role, client_id, theme, is_active, created_at)
            VALUES (?, ?, ?, ?, 'client', ?, 'dark', 1, ?)
            """,
            (uid, email, body.contact_name.strip() or body.company_name.strip(), hash_password(raw_password), cid, now_s),
        )
        # Default initial project + empty bot/meta config
        conn.execute(
            "INSERT INTO projects (id, client_id, name, description, created_at) VALUES (?, ?, ?, ?, ?)",
            (pid, cid, f"{body.company_name.strip()} Main Funnel", "Default campaign workspace", now_s),
        )
        conn.execute(
            """
            INSERT INTO telegram_bots (id, client_id, project_id, webhook_secret, health_status, health_message, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'unconfigured', 'Enter Bot Token & Channel ID to connect', 0, ?, ?)
            """,
            (f"bot-{uuid.uuid4().hex[:8]}", cid, pid, f"whsec_{uuid.uuid4().hex[:16]}", now_s, now_s),
        )
        conn.execute(
            "INSERT INTO meta_configs (id, client_id, project_id, updated_at) VALUES (?, ?, ?, ?)",
            (f"meta-{uuid.uuid4().hex[:8]}", cid, pid, now_s),
        )

    client = fetch_one("SELECT * FROM clients WHERE id = ?", (cid,))
    return {
        "client": client,
        "credentials": {"email": email, "password": raw_password},
    }


@router.patch("/clients/{client_id}")
async def update_client(client_id: str, body: ClientUpdateRequest, _admin: dict = Depends(require_admin)):
    existing = fetch_one("SELECT * FROM clients WHERE id = ?", (client_id,))
    if not existing:
        raise HTTPException(status_code=404, detail="Client not found")

    if body.category and body.category not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category")
    if body.plan_tier and body.plan_tier not in VALID_PLANS:
        raise HTTPException(status_code=400, detail="Invalid plan tier")
    if body.status and body.status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")

    expires_s = _normalize_iso(body.plan_expires_at) if body.plan_expires_at else existing["plan_expires_at"]
    new_status = body.status or existing["status"]
    now_s = iso_utc()
    if body.plan_expires_at and expires_s >= now_s and new_status == "expired" and not body.status:
        new_status = "active"

    execute(
        """
        UPDATE clients
        SET company_name = ?, contact_name = ?, category = ?, plan_tier = ?, plan_expires_at = ?, status = ?, notes = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            body.company_name.strip() if body.company_name is not None else existing["company_name"],
            body.contact_name.strip() if body.contact_name is not None else existing["contact_name"],
            body.category or existing["category"],
            body.plan_tier or existing["plan_tier"],
            expires_s,
            new_status,
            body.notes.strip() if body.notes is not None else existing["notes"],
            now_s,
            client_id,
        ),
    )
    # Keep user active flag aligned with suspension
    if body.status == "suspended":
        execute("UPDATE users SET is_active = 0 WHERE client_id = ?", (client_id,))
    elif body.status == "active":
        execute("UPDATE users SET is_active = 1 WHERE client_id = ?", (client_id,))

    if new_status == "active":
        resume_paused_approvals(client_id)

    return {"client": fetch_one("SELECT * FROM clients WHERE id = ?", (client_id,))}


@router.post("/clients/{client_id}/reset-password")
def reset_client_password(client_id: str, body: ResetPasswordRequest, _admin: dict = Depends(require_admin)):
    user = fetch_one("SELECT id, email FROM users WHERE client_id = ? AND role = 'client' LIMIT 1", (client_id,))
    if not user:
        raise HTTPException(status_code=404, detail="Client login user not found")

    new_pw = (
        generate_credentials_password(12)
        if body.auto_generate or not body.new_password
        else body.new_password.strip()
    )
    if len(new_pw) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_pw), user["id"]))
    return {"ok": True, "email": user["email"], "new_password": new_pw}


@router.delete("/clients/{client_id}")
def delete_client(client_id: str, _admin: dict = Depends(require_admin)):
    deleted = execute("DELETE FROM clients WHERE id = ?", (client_id,))
    if not deleted:
        raise HTTPException(status_code=404, detail="Client not found")
    return {"ok": True}


@router.get("/agency-settings")
def get_agency_settings(_admin: dict = Depends(require_admin)):
    return {"agency": fetch_one("SELECT * FROM agency_settings WHERE id = 1")}


@router.put("/agency-settings")
def update_agency_settings(body: AgencySettingsUpdate, _admin: dict = Depends(require_admin)):
    execute(
        """
        UPDATE agency_settings
        SET agency_name = ?, logo_url = ?, footer_watermark = ?, telegram_channel_url = ?, support_telegram_url = ?, primary_color = ?, updated_at = ?
        WHERE id = 1
        """,
        (
            body.agency_name.strip(),
            body.logo_url.strip(),
            body.footer_watermark.strip(),
            body.telegram_channel_url.strip(),
            body.support_telegram_url.strip(),
            body.primary_color.strip(),
            iso_utc(),
        ),
    )
    return {"agency": fetch_one("SELECT * FROM agency_settings WHERE id = 1")}
