import hmac
import random
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app import config
from app.db import execute, fetch_all, fetch_one, iso_utc
from app.security import decrypt_secret, encrypt_secret, mask_secret, resolve_workspace_client_id
from app.services.telegram_client import (
    call_telegram_api,
    check_bot_health,
    mark_joined,
    process_join_request,
    run_post_join_actions,
    sync_channel_logo,
)

router = APIRouter(tags=["Telegram Bot Automation"])


class BotConfigUpdate(BaseModel):
    bot_token: Optional[str] = None
    bot_username: Optional[str] = None
    channel_id: str = ""
    channel_title: str = ""
    auto_approve: bool = True
    approval_delay_sec: int = Field(default=0, ge=0, le=600)
    premium_policy: str = Field(default="allow", pattern="^(allow|decline|ban)$")
    welcome_dm_enabled: bool = True
    welcome_dm_text: str = "Welcome {first_name}!"
    alert_chat_id: str = ""
    is_active: bool = True


class SimulateEventRequest(BaseModel):
    action: str = Field(pattern="^(join|leave)$")
    full_name: str = "Simulated Trader"
    username: str = ""
    is_premium: bool = False
    utm_source: str = "meta_ads"
    utm_campaign: str = "Simulated_Test_Campaign"
    telegram_user_id: Optional[int] = None


def _sanitize_bot(bot: dict) -> dict:
    out = dict(bot)
    raw = decrypt_secret(out.pop("encrypted_token", "") or "")
    out["masked_token"] = mask_secret(raw)
    out["has_token"] = bool(raw)
    return out


@router.get("/api/telegram/{project_id}")
def get_bot_config(project_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not bot:
        raise HTTPException(status_code=404, detail="Bot configuration not found")
    alerts = fetch_all(
        "SELECT * FROM join_alerts WHERE project_id = ? AND client_id = ? ORDER BY created_at DESC LIMIT 20",
        (project_id, client_id),
    )
    pending = fetch_all(
        "SELECT * FROM pending_approvals WHERE project_id = ? AND status = 'scheduled' ORDER BY execute_at ASC",
        (project_id,),
    )
    return {"bot": _sanitize_bot(bot), "alerts": alerts, "pending_approvals": pending}


@router.put("/api/telegram/{project_id}")
async def update_bot_config(
    project_id: str,
    body: BotConfigUpdate,
    request: Request,
    client_id: str = Depends(resolve_workspace_client_id),
):
    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not bot:
        raise HTTPException(status_code=404, detail="Project bot not found")

    enc_token = bot["encrypted_token"]
    if body.bot_token and body.bot_token.strip() and "..." not in body.bot_token:
        enc_token = encrypt_secret(body.bot_token.strip())

    execute(
        """
        UPDATE telegram_bots
        SET encrypted_token = ?, bot_username = ?, channel_id = ?, channel_title = ?,
            auto_approve = ?, approval_delay_sec = ?, premium_policy = ?,
            welcome_dm_enabled = ?, welcome_dm_text = ?, alert_chat_id = ?,
            is_active = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            enc_token,
            (body.bot_username if body.bot_username is not None else bot["bot_username"]).strip().lstrip("@"),
            body.channel_id.strip(),
            body.channel_title.strip(),
            1 if body.auto_approve else 0,
            body.approval_delay_sec,
            body.premium_policy,
            1 if body.welcome_dm_enabled else 0,
            body.welcome_dm_text,
            body.alert_chat_id.strip(),
            1 if body.is_active else 0,
            iso_utc(),
            bot["id"],
        ),
    )
    updated = fetch_one("SELECT * FROM telegram_bots WHERE id = ?", (bot["id"],))
    health = await check_bot_health(updated)
    raw_token = decrypt_secret(updated["encrypted_token"])
    webhook = None
    if raw_token and "_demo_" not in raw_token and not raw_token.startswith("demo:"):
        base_url = config.PUBLIC_BASE_URL or str(request.base_url).rstrip("/")
        if base_url.startswith("https://"):
            res = await call_telegram_api(
                raw_token,
                "setWebhook",
                {
                    "url": f"{base_url}/webhooks/telegram/{updated['id']}",
                    "secret_token": updated["webhook_secret"],
                    "allowed_updates": ["chat_join_request", "chat_member", "message"],
                },
            )
            webhook = {"ok": bool(res.get("ok")), "message": res.get("description", "")}
        else:
            webhook = {"ok": False, "message": "Webhook not set: a public https URL is required (PUBLIC_BASE_URL)"}
    final_bot = fetch_one("SELECT * FROM telegram_bots WHERE id = ?", (bot["id"],))
    return {"bot": _sanitize_bot(final_bot), "health": health, "webhook": webhook}


@router.post("/api/telegram/{project_id}/health-check")
async def run_health_check(project_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    health = await check_bot_health(bot)
    refreshed = fetch_one("SELECT * FROM telegram_bots WHERE id = ?", (bot["id"],))
    return {"bot": _sanitize_bot(refreshed), "health": health}


@router.post("/api/telegram/{project_id}/sync-logo")
async def trigger_logo_sync(project_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    result = await sync_channel_logo(bot)
    refreshed = fetch_one("SELECT * FROM telegram_bots WHERE id = ?", (bot["id"],))
    return {"sync": result, "bot": _sanitize_bot(refreshed)}


@router.post("/api/telegram/{project_id}/simulate")
async def simulate_telegram_event(
    project_id: str,
    body: SimulateEventRequest,
    client_id: str = Depends(resolve_workspace_client_id),
):
    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")

    if body.action == "join":
        uid = body.telegram_user_id or random.randint(800000000, 899999999)
        uname = body.username.strip().lstrip("@") or f"sim_user_{uid % 10000}"
        lp = fetch_one("SELECT id FROM landing_pages WHERE project_id = ? LIMIT 1", (project_id,))
        sess_id = None
        inv_url = ""
        inv_name = ""
        if lp:
            sess_id = f"sess-sim-{uuid.uuid4().hex[:8]}"
            now_s = iso_utc()
            execute(
                """
                INSERT INTO sessions (id, client_id, project_id, landing_page_id, utm_source, utm_campaign, device_type, browser, clicked_join, click_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'mobile', 'Telegram In-App', 1, ?, ?)
                """,
                (sess_id, client_id, project_id, lp["id"], body.utm_source, body.utm_campaign, now_s, now_s),
            )
            inv_name = f"s_{sess_id[-10:]}"
            inv_url = f"https://t.me/+Sim{uuid.uuid4().hex[:6]}"
            execute(
                "INSERT INTO invite_links (id, client_id, project_id, session_id, link_name, invite_url, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), client_id, project_id, sess_id, inv_name, inv_url, now_s),
            )

        res = await process_join_request(
            bot=bot,
            telegram_user_id=uid,
            full_name=body.full_name.strip() or "Simulated Trader",
            username=uname,
            is_premium=body.is_premium,
            invite_link_url=inv_url,
            invite_link_name=inv_name,
            is_simulated=True,
            fallback_utm_source=body.utm_source,
            fallback_utm_campaign=body.utm_campaign,
        )
        return {"ok": True, "simulation": "join", "telegram_user_id": uid, "result": res}

    # Simulate Leave on latest joined member (or specified telegram_user_id)
    if body.telegram_user_id:
        mem = fetch_one(
            "SELECT * FROM telegram_members WHERE project_id = ? AND telegram_user_id = ?",
            (project_id, body.telegram_user_id),
        )
    else:
        mem = fetch_one(
            "SELECT * FROM telegram_members WHERE project_id = ? AND current_status = 'joined' ORDER BY is_simulated DESC, joined_at DESC LIMIT 1",
            (project_id,),
        )
    if not mem:
        raise HTTPException(status_code=404, detail="No joined member found to simulate leave")

    now_s = iso_utc()
    execute(
        "UPDATE telegram_members SET current_status = 'left', left_at = ?, updated_at = ? WHERE id = ?",
        (now_s, now_s, mem["id"]),
    )
    execute(
        """
        INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at)
        VALUES (?, ?, ?, ?, 'simulated_leave', '{}', ?)
        """,
        (str(uuid.uuid4()), client_id, project_id, mem["id"], now_s),
    )
    return {"ok": True, "simulation": "leave", "member_id": mem["id"], "full_name": mem["full_name"]}


@router.post("/webhooks/telegram/{bot_id}")
async def telegram_webhook(
    bot_id: str,
    request: Request,
    x_telegram_bot_api_secret_token: Optional[str] = Header(default=None),
):
    bot = fetch_one("SELECT * FROM telegram_bots WHERE id = ?", (bot_id,))
    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot["webhook_secret"] and not hmac.compare_digest(
        (x_telegram_bot_api_secret_token or "").encode(), bot["webhook_secret"].encode()
    ):
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    update = await request.json()
    if "chat_join_request" in update:
        req = update["chat_join_request"]
        user = req.get("from", {})
        inv = req.get("invite_link") or {}
        full_name = " ".join(filter(None, [user.get("first_name", ""), user.get("last_name", "")])).strip() or "Telegram User"
        res = await process_join_request(
            bot=bot,
            telegram_user_id=int(user["id"]),
            full_name=full_name,
            username=user.get("username", ""),
            is_premium=bool(user.get("is_premium", False)),
            invite_link_url=inv.get("invite_link", ""),
            invite_link_name=inv.get("name", ""),
            user_chat_id=req.get("user_chat_id"),
        )
        return {"ok": True, "handled": "chat_join_request", "result": res}

    if "chat_member" in update:
        cm = update["chat_member"]
        new_m = cm.get("new_chat_member", {})
        user = new_m.get("user", {})
        status_str = new_m.get("status", "")
        uid = user.get("id")
        if uid:
            mem = fetch_one(
                "SELECT * FROM telegram_members WHERE project_id = ? AND telegram_user_id = ?",
                (bot["project_id"], int(uid)),
            )
            now_s = iso_utc()
            if status_str == "member" and mem and mem["current_status"] != "joined":
                # Approved directly inside Telegram, or re-joined.
                was_pending = mark_joined(mem["id"])
                if not was_pending:
                    execute(
                        "UPDATE telegram_members SET current_status = 'joined', left_at = NULL, updated_at = ? WHERE id = ?",
                        (now_s, mem["id"]),
                    )
                execute(
                    "INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at) VALUES (?, ?, ?, ?, 'joined', '{}', ?)",
                    (str(uuid.uuid4()), bot["client_id"], bot["project_id"], mem["id"], now_s),
                )
                if was_pending:
                    await run_post_join_actions(bot, mem["id"])
            if status_str in ("left", "kicked") and mem:
                mapped = "banned" if status_str == "kicked" else "left"
                execute(
                    "UPDATE telegram_members SET current_status = ?, left_at = ?, updated_at = ? WHERE id = ?",
                    (mapped, now_s, now_s, mem["id"]),
                )
                execute(
                    "INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at) VALUES (?, ?, ?, ?, ?, '{}', ?)",
                    (str(uuid.uuid4()), bot["client_id"], bot["project_id"], mem["id"], mapped, now_s),
                )
        return {"ok": True, "handled": "chat_member"}

    return {"ok": True, "handled": "ignored"}
