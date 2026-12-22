import asyncio
import html
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx

from app import config
from app.db import execute, fetch_all, fetch_one, iso_utc, sync_expired_clients, utc_now
from app.security import decrypt_secret
from app.services.meta_capi import send_capi_event

UPLOADS_DIR = config.UPLOADS_DIR
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

# Telegram lets a bot message a join requester (via user_chat_id) for 5 minutes.
WELCOME_WINDOW_SECONDS = 290

_background_tasks: set = set()


class InviteLinkError(Exception):
    """A real invite link could not be created for this channel."""


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def _log_event(bot: dict, member_id: str, event_type: str, details: Optional[dict] = None) -> None:
    execute(
        "INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), bot["client_id"], bot["project_id"], member_id, event_type, json.dumps(details or {}), iso_utc()),
    )


def _is_demo_token(token: str) -> bool:
    return not token or "_demo_" in token or token.startswith("demo:")


async def call_telegram_api(token: str, method: str, payload: Optional[dict] = None) -> dict:
    if _is_demo_token(token):
        return {"ok": False, "demo": True, "description": "Demo token (local simulation mode)"}
    url = f"https://api.telegram.org/bot{token}/{method}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload or {})
            return resp.json()
    except Exception as exc:
        return {"ok": False, "description": str(exc).replace(token, "***")}


async def check_bot_health(bot_row: dict) -> dict:
    token = decrypt_secret(bot_row.get("encrypted_token") or "")
    channel_id = (bot_row.get("channel_id") or "").strip()
    now_s = iso_utc()

    if not token or not channel_id:
        execute(
            "UPDATE telegram_bots SET health_status = 'unconfigured', health_message = ?, last_health_check_at = ? WHERE id = ?",
            ("Bot Token or Channel ID missing", now_s, bot_row["id"]),
        )
        return {"health_status": "unconfigured", "health_message": "Bot Token or Channel ID missing"}

    if _is_demo_token(token):
        msg = "Demo mode active • Ready for simulated & local webhook testing"
        execute(
            "UPDATE telegram_bots SET health_status = 'healthy', health_message = ?, last_health_check_at = ? WHERE id = ?",
            (msg, now_s, bot_row["id"]),
        )
        return {"health_status": "healthy", "health_message": msg, "demo": True}

    me = await call_telegram_api(token, "getMe")
    if not me.get("ok"):
        msg = f"Token error: {me.get('description', 'Unauthorized')}"
        execute(
            "UPDATE telegram_bots SET health_status = 'error', health_message = ?, last_health_check_at = ? WHERE id = ?",
            (msg, now_s, bot_row["id"]),
        )
        return {"health_status": "error", "health_message": msg}

    bot_user = me["result"]
    chat = await call_telegram_api(token, "getChat", {"chat_id": channel_id})
    if not chat.get("ok"):
        msg = f"Channel error: {chat.get('description', 'Chat not found')}"
        execute(
            "UPDATE telegram_bots SET bot_username = ?, health_status = 'warning', health_message = ?, last_health_check_at = ? WHERE id = ?",
            (bot_user.get("username", ""), msg, now_s, bot_row["id"]),
        )
        return {"health_status": "warning", "health_message": msg}

    chat_res = chat["result"]
    member = await call_telegram_api(token, "getChatMember", {"chat_id": channel_id, "user_id": bot_user["id"]})
    status_val = member.get("result", {}).get("status", "")
    if status_val not in ("administrator", "creator"):
        msg = "Bot is connected, but must be an Administrator in the channel"
        execute(
            "UPDATE telegram_bots SET bot_username = ?, channel_title = ?, health_status = 'warning', health_message = ?, last_health_check_at = ? WHERE id = ?",
            (bot_user.get("username", ""), chat_res.get("title", ""), msg, now_s, bot_row["id"]),
        )
        return {"health_status": "warning", "health_message": msg}

    msg = f"Connected as @{bot_user.get('username', '')} • Admin verified"
    execute(
        "UPDATE telegram_bots SET bot_username = ?, channel_title = ?, health_status = 'healthy', health_message = ?, last_health_check_at = ? WHERE id = ?",
        (bot_user.get("username", ""), chat_res.get("title", ""), msg, now_s, bot_row["id"]),
    )
    return {"health_status": "healthy", "health_message": msg, "bot_username": bot_user.get("username", "")}


async def sync_channel_logo(bot_row: dict) -> dict:
    token = decrypt_secret(bot_row.get("encrypted_token") or "")
    channel_id = (bot_row.get("channel_id") or "").strip()
    logos_dir = UPLOADS_DIR / "logos"
    logos_dir.mkdir(parents=True, exist_ok=True)

    if not _is_demo_token(token) and channel_id:
        chat = await call_telegram_api(token, "getChat", {"chat_id": channel_id})
        photo = (chat.get("result") or {}).get("photo") or {}
        file_id = photo.get("big_file_id") or photo.get("small_file_id")
        if file_id:
            finfo = await call_telegram_api(token, "getFile", {"file_id": file_id})
            fpath = (finfo.get("result") or {}).get("file_path")
            if fpath:
                try:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        dl = await client.get(f"https://api.telegram.org/file/bot{token}/{fpath}")
                        if dl.status_code == 200:
                            ext = Path(fpath).suffix or ".jpg"
                            out_name = f"channel_{bot_row['project_id']}{ext}"
                            (logos_dir / out_name).write_bytes(dl.content)
                            logo_url = f"/uploads/logos/{out_name}"
                            execute(
                                "UPDATE telegram_bots SET channel_logo_url = ?, channel_title = ?, updated_at = ? WHERE id = ?",
                                (logo_url, chat["result"].get("title", bot_row.get("channel_title", "")), iso_utc(), bot_row["id"]),
                            )
                            return {"ok": True, "logo_url": logo_url, "source": "telegram_api"}
                except Exception:
                    pass

    # Clean deterministic SVG avatar fallback so sync works offline / in demo mode
    title = (bot_row.get("channel_title") or bot_row.get("bot_username") or "TG").strip()
    initials = "".join(w[0].upper() for w in title.split()[:2]) or "TG"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160" viewBox="0 0 160 160">'
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0%" stop-color="#6366f1"/><stop offset="100%" stop-color="#06b6d4"/>'
        f'</linearGradient></defs>'
        f'<rect width="160" height="160" rx="80" fill="url(#g)"/>'
        f'<text x="80" y="94" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="54" font-weight="700" fill="#ffffff">{html.escape(initials)}</text>'
        f'</svg>'
    )
    out_name = f"channel_{bot_row['project_id']}.svg"
    (logos_dir / out_name).write_text(svg, encoding="utf-8")
    logo_url = f"/uploads/logos/{out_name}"
    execute(
        "UPDATE telegram_bots SET channel_logo_url = ?, updated_at = ? WHERE id = ?",
        (logo_url, iso_utc(), bot_row["id"]),
    )
    return {"ok": True, "logo_url": logo_url, "source": "generated_sync"}


async def create_session_invite_link(project_id: str, session_id: str) -> str:
    link_name = f"s_{session_id[-18:]}"[:32]
    existing = fetch_one(
        "SELECT invite_url FROM invite_links WHERE project_id = ? AND session_id = ? LIMIT 1",
        (project_id, session_id),
    )
    if existing:
        return existing["invite_url"]

    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ?", (project_id,))
    token = decrypt_secret(bot["encrypted_token"]) if bot else ""
    channel_id = (bot.get("channel_id") or "") if bot else ""

    invite_url = ""
    if bot and not _is_demo_token(token) and channel_id:
        res = await call_telegram_api(
            token,
            "createChatInviteLink",
            {"chat_id": channel_id, "name": link_name, "creates_join_request": True},
        )
        if not res.get("ok"):
            reason = f"Invite link failed: {res.get('description', 'unknown error')}"
            execute("UPDATE telegram_bots SET health_status = 'error', health_message = ? WHERE id = ?", (reason, bot["id"]))
            raise InviteLinkError(reason)
        invite_url = res["result"]["invite_link"]
    elif config.SEED_DEMO_DATA or (token and _is_demo_token(token)):
        bot_uname = (bot.get("bot_username") if bot else "") or "TelePulseDemoBot"
        invite_url = f"https://t.me/{bot_uname}?start={link_name}"
    else:
        raise InviteLinkError("Telegram channel is not connected yet")

    if bot:
        execute(
            """
            INSERT OR IGNORE INTO invite_links (id, client_id, project_id, session_id, link_name, invite_url, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (str(uuid.uuid4()), bot["client_id"], project_id, session_id, link_name, invite_url, iso_utc()),
        )
    return invite_url


async def send_welcome_dm(bot: dict, member: dict) -> None:
    """Send the welcome message once, while Telegram still allows the bot to reach the user."""
    if not (bot["welcome_dm_enabled"] and bot["welcome_dm_text"]):
        return
    already = fetch_one(
        "SELECT id FROM member_events WHERE member_id = ? AND event_type = 'welcome_dm_sent' AND created_at >= ?",
        (member["id"], member.get("requested_at") or ""),
    )
    if already:
        return
    first_name = (member["full_name"] or "there").split()[0]
    text = bot["welcome_dm_text"].replace("{first_name}", first_name).replace("{username}", member["username"] or "")
    token = decrypt_secret(bot["encrypted_token"])
    if not _is_demo_token(token):
        res = await call_telegram_api(
            token, "sendMessage", {"chat_id": member.get("user_chat_id") or member["telegram_user_id"], "text": text}
        )
        if not res.get("ok"):
            _log_event(bot, member["id"], "welcome_dm_failed", {"error": res.get("description", "")})
            return
    _log_event(bot, member["id"], "welcome_dm_sent", {"preview": text[:120]})


def mark_joined(member_id: str) -> bool:
    """Move a pending member to joined. Returns False if someone else already handled it."""
    now_s = iso_utc()
    return bool(
        execute(
            "UPDATE telegram_members SET current_status = 'joined', joined_at = ?, left_at = NULL, updated_at = ? WHERE id = ? AND current_status = 'pending'",
            (now_s, now_s, member_id),
        )
    )


async def run_post_join_actions(bot: dict, member_id: str, session_id: Optional[str] = None) -> None:
    """Join alert and Meta CAPI Subscribe, shared by auto, manual and in-Telegram approvals."""
    member = fetch_one("SELECT * FROM telegram_members WHERE id = ?", (member_id,))
    alert_msg = (
        f"Verified Join: {member['full_name']} (@{member['username'] or 'no_username'})"
        + (f" | Campaign: {member['utm_campaign']}" if member["utm_campaign"] else "")
        + (f" | Source: {member['utm_source']}" if member["utm_source"] else "")
        + (" | Telegram Premium" if member["is_premium"] else "")
    )
    execute(
        """
        INSERT INTO join_alerts (id, client_id, project_id, member_id, message, utm_campaign, utm_source, is_simulated, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (str(uuid.uuid4()), bot["client_id"], bot["project_id"], member_id, alert_msg,
         member["utm_campaign"], member["utm_source"], member["is_simulated"], iso_utc()),
    )
    token = decrypt_secret(bot["encrypted_token"])
    if bot["alert_chat_id"] and not _is_demo_token(token):
        await call_telegram_api(token, "sendMessage", {"chat_id": bot["alert_chat_id"], "text": alert_msg})

    session_id = session_id or member["matched_session_id"]
    if session_id:
        sess = fetch_one("SELECT * FROM sessions WHERE id = ?", (session_id,))
        if sess:
            await send_capi_event(
                project_id=bot["project_id"],
                event_name="Subscribe",
                session=sess,
                telegram_user_id=member["telegram_user_id"],
                is_test=bool(member["is_simulated"]),
            )


def cancel_scheduled_approvals(member_id: str) -> None:
    execute(
        "UPDATE pending_approvals SET status = 'cancelled' WHERE member_id = ? AND status IN ('scheduled', 'paused_expired')",
        (member_id,),
    )


async def _execute_approval_job(approval_id: str, delay_sec: int) -> None:
    if delay_sec > 0:
        await asyncio.sleep(delay_sec)

    # Claim the job so it cannot run twice.
    if not execute("UPDATE pending_approvals SET status = 'running' WHERE id = ? AND status = 'scheduled'", (approval_id,)):
        return

    def finish(state: str) -> None:
        execute("UPDATE pending_approvals SET status = ? WHERE id = ?", (state, approval_id))

    job = fetch_one("SELECT * FROM pending_approvals WHERE id = ?", (approval_id,))
    bot = fetch_one("SELECT * FROM telegram_bots WHERE id = ?", (job["bot_id"],))
    member = fetch_one("SELECT * FROM telegram_members WHERE id = ?", (job["member_id"],))
    if not bot or not member or member["current_status"] != "pending" or not bot["is_active"]:
        finish("cancelled")
        return

    sync_expired_clients()
    client = fetch_one("SELECT status FROM clients WHERE id = ?", (bot["client_id"],))
    if client and client["status"] != "active":
        finish("paused_expired")
        return

    await send_welcome_dm(bot, member)

    token = decrypt_secret(bot["encrypted_token"])
    if not _is_demo_token(token) and bot["channel_id"]:
        res = await call_telegram_api(
            token, "approveChatJoinRequest", {"chat_id": bot["channel_id"], "user_id": job["telegram_user_id"]}
        )
        if not res.get("ok") and "USER_ALREADY_PARTICIPANT" not in res.get("description", ""):
            _log_event(bot, member["id"], "approval_failed", {"error": res.get("description", "")})
            finish("failed")
            return

    finish("completed")
    if mark_joined(member["id"]):
        _log_event(bot, member["id"], "joined", {"approval_delay_sec": delay_sec, "auto_approved": True})
        await run_post_join_actions(bot, member["id"], job["session_id"])


async def process_join_request(
    bot: dict,
    telegram_user_id: int,
    full_name: str,
    username: str,
    is_premium: bool,
    invite_link_url: str = "",
    invite_link_name: str = "",
    is_simulated: bool = False,
    fallback_utm_source: str = "",
    fallback_utm_campaign: str = "",
    user_chat_id: Optional[int] = None,
) -> dict:
    now_s = iso_utc()
    matched_session = None
    if invite_link_name or invite_link_url:
        inv = fetch_one(
            """
            SELECT * FROM invite_links
            WHERE project_id = ? AND (link_name = ? OR invite_url = ?)
            ORDER BY created_at DESC LIMIT 1
            """,
            (bot["project_id"], invite_link_name, invite_link_url),
        )
        if inv:
            execute("UPDATE invite_links SET used_at = ? WHERE id = ?", (now_s, inv["id"]))
            matched_session = fetch_one("SELECT * FROM sessions WHERE id = ?", (inv["session_id"],))

    utm_source = matched_session["utm_source"] if matched_session else fallback_utm_source
    utm_campaign = matched_session["utm_campaign"] if matched_session else fallback_utm_campaign
    session_id = matched_session["id"] if matched_session else None

    existing_member = fetch_one(
        "SELECT * FROM telegram_members WHERE project_id = ? AND telegram_user_id = ?",
        (bot["project_id"], telegram_user_id),
    )
    if existing_member:
        member_id = existing_member["id"]
        execute(
            """
            UPDATE telegram_members
            SET username = ?, full_name = ?, is_premium = ?, current_status = 'pending',
                matched_session_id = COALESCE(?, matched_session_id),
                utm_source = CASE WHEN ? != '' THEN ? ELSE utm_source END,
                utm_campaign = CASE WHEN ? != '' THEN ? ELSE utm_campaign END,
                requested_at = ?, updated_at = ?, user_chat_id = ?
            WHERE id = ?
            """,
            (
                username,
                full_name,
                1 if is_premium else 0,
                session_id,
                utm_source,
                utm_source,
                utm_campaign,
                utm_campaign,
                now_s,
                now_s,
                user_chat_id,
                member_id,
            ),
        )
    else:
        member_id = str(uuid.uuid4())
        execute(
            """
            INSERT INTO telegram_members (
                id, client_id, project_id, telegram_user_id, username, full_name,
                is_premium, current_status, matched_session_id, utm_source, utm_campaign,
                is_simulated, requested_at, updated_at, user_chat_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                member_id,
                bot["client_id"],
                bot["project_id"],
                telegram_user_id,
                username,
                full_name,
                1 if is_premium else 0,
                session_id,
                utm_source,
                utm_campaign,
                1 if is_simulated else 0,
                now_s,
                now_s,
                user_chat_id,
            ),
        )

    cancel_scheduled_approvals(member_id)
    execute(
        """
        INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            bot["client_id"],
            bot["project_id"],
            member_id,
            "simulated_join_request" if is_simulated else "join_requested",
            json.dumps({"is_premium": is_premium, "utm_campaign": utm_campaign, "matched": bool(session_id)}),
            now_s,
        ),
    )

    token = decrypt_secret(bot["encrypted_token"])
    policy = bot.get("premium_policy", "allow")
    if is_premium and policy in ("decline", "ban"):
        new_status = "banned" if policy == "ban" else "declined"
        if not _is_demo_token(token) and bot["channel_id"]:
            await call_telegram_api(token, "declineChatJoinRequest", {"chat_id": bot["channel_id"], "user_id": telegram_user_id})
            if policy == "ban":
                await call_telegram_api(token, "banChatMember", {"chat_id": bot["channel_id"], "user_id": telegram_user_id})
        execute(
            "UPDATE telegram_members SET current_status = ?, updated_at = ? WHERE id = ?",
            (new_status, now_s, member_id),
        )
        execute(
            """
            INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                bot["client_id"],
                bot["project_id"],
                member_id,
                new_status,
                json.dumps({"reason": "Telegram Premium user policy"}),
                now_s,
            ),
        )
        return {"action": new_status, "member_id": member_id, "delay_sec": 0}

    if not bot["is_active"]:
        return {"action": "ignored_bot_inactive", "member_id": member_id, "delay_sec": 0}

    delay_sec = max(0, min(600, int(bot.get("approval_delay_sec") or 0)))
    member = fetch_one("SELECT * FROM telegram_members WHERE id = ?", (member_id,))
    # If approval will happen after the messaging window closes, greet the user now.
    if not bot["auto_approve"] or delay_sec >= WELCOME_WINDOW_SECONDS:
        await send_welcome_dm(bot, member)

    if not bot["auto_approve"]:
        return {"action": "pending_manual", "member_id": member_id, "delay_sec": 0}

    if is_simulated and delay_sec > 5:
        # Cap simulated UI test delay at 3s if user didn't want to wait 10 minutes, while recording configured delay
        effective_delay = 2
    else:
        effective_delay = delay_sec

    approval_id = str(uuid.uuid4())
    execute_dt = utc_now() + timedelta(seconds=effective_delay)
    execute(
        """
        INSERT INTO pending_approvals (id, bot_id, project_id, client_id, member_id, telegram_user_id, session_id, execute_at, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', ?)
        """,
        (approval_id, bot["id"], bot["project_id"], bot["client_id"], member_id, telegram_user_id, session_id, iso_utc(execute_dt), now_s),
    )

    if effective_delay == 0:
        await _execute_approval_job(approval_id, 0)
        return {"action": "approved_immediately", "member_id": member_id, "delay_sec": 0}

    _spawn(_execute_approval_job(approval_id, effective_delay))
    return {"action": "scheduled_approval", "member_id": member_id, "delay_sec": effective_delay, "configured_delay_sec": delay_sec}


def _schedule(rows: list[dict]) -> None:
    now = utc_now()
    for row in rows:
        try:
            exec_dt = datetime.fromisoformat(row["execute_at"].replace("Z", "+00:00"))
        except Exception:
            exec_dt = now
        _spawn(_execute_approval_job(row["id"], max(0, int((exec_dt - now).total_seconds()))))


def resume_paused_approvals(client_id: str) -> None:
    """Restart approvals that were held while a client's plan was expired."""
    rows = fetch_all("SELECT * FROM pending_approvals WHERE client_id = ? AND status = 'paused_expired'", (client_id,))
    for row in rows:
        execute("UPDATE pending_approvals SET status = 'scheduled' WHERE id = ?", (row["id"],))
    _schedule(rows)


async def resume_pending_approvals() -> None:
    execute("UPDATE pending_approvals SET status = 'scheduled' WHERE status = 'running'")
    _schedule(fetch_all("SELECT * FROM pending_approvals WHERE status = 'scheduled'"))
