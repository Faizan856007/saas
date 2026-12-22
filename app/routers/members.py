import csv
import io
import json
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.db import execute, fetch_all, fetch_one, iso_utc
from app.security import decrypt_secret, resolve_workspace_client_id
from app.services.csv_safe import safe_row
from app.services.telegram_client import (
    _is_demo_token,
    call_telegram_api,
    cancel_scheduled_approvals,
    mark_joined,
    run_post_join_actions,
    send_welcome_dm,
)

router = APIRouter(prefix="/api/members", tags=["Member Management"])


class MemberActionRequest(BaseModel):
    action: str  # approve, decline, ban, unban


@router.get("")
def list_members(
    project_id: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    q: str = Query(default=""),
    client_id: str = Depends(resolve_workspace_client_id),
):
    where = ["m.client_id = ?"]
    params: list = [client_id]

    if project_id:
        where.append("m.project_id = ?")
        params.append(project_id)
    if status and status != "all":
        where.append("m.current_status = ?")
        params.append(status)
    if q.strip():
        like = f"%{q.strip()}%"
        where.append("(m.full_name LIKE ? OR m.username LIKE ? OR CAST(m.telegram_user_id AS TEXT) LIKE ?)")
        params.extend([like, like, like])

    where_sql = " AND ".join(where)
    members = fetch_all(
        f"""
        SELECT m.*, p.name AS project_name
        FROM telegram_members m
        JOIN projects p ON p.id = m.project_id
        WHERE {where_sql}
        ORDER BY m.updated_at DESC
        LIMIT 250
        """,
        params,
    )

    counts_where = "client_id = ?" + (" AND project_id = ?" if project_id else "")
    counts_params = [client_id] + ([project_id] if project_id else [])
    counts = fetch_one(
        f"""
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN current_status = 'joined' THEN 1 ELSE 0 END) AS joined,
            SUM(CASE WHEN current_status = 'left' THEN 1 ELSE 0 END) AS left_count,
            SUM(CASE WHEN current_status = 'banned' THEN 1 ELSE 0 END) AS banned,
            SUM(CASE WHEN current_status = 'pending' THEN 1 ELSE 0 END) AS pending,
            SUM(CASE WHEN current_status = 'declined' THEN 1 ELSE 0 END) AS declined
        FROM telegram_members
        WHERE {counts_where}
        """,
        counts_params,
    )
    return {"members": members, "counts": counts}


@router.get("/export")
def export_members_csv(
    project_id: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    q: str = Query(default=""),
    client_id: str = Depends(resolve_workspace_client_id),
):
    where = ["m.client_id = ?"]
    params: list = [client_id]
    if project_id:
        where.append("m.project_id = ?")
        params.append(project_id)
    if status and status != "all":
        where.append("m.current_status = ?")
        params.append(status)
    if q.strip():
        like = f"%{q.strip()}%"
        where.append("(m.full_name LIKE ? OR m.username LIKE ? OR CAST(m.telegram_user_id AS TEXT) LIKE ?)")
        params.extend([like, like, like])

    rows = fetch_all(
        f"""
        SELECT m.full_name, m.username, m.telegram_user_id, m.is_premium, m.current_status,
               p.name AS project_name, m.utm_source, m.utm_campaign, m.joined_at, m.left_at
        FROM telegram_members m
        JOIN projects p ON p.id = m.project_id
        WHERE {' AND '.join(where)}
        ORDER BY m.updated_at DESC
        """,
        params,
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Full Name", "Username", "Telegram ID", "Premium", "Status", "Project", "UTM Source", "UTM Campaign", "Joined At", "Left At"])
    for r in rows:
        w.writerow(safe_row([
            r["full_name"],
            r["username"],
            r["telegram_user_id"],
            "Yes" if r["is_premium"] else "No",
            r["current_status"],
            r["project_name"],
            r["utm_source"],
            r["utm_campaign"],
            r["joined_at"] or "",
            r["left_at"] or "",
        ]))
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="telepulse_members.csv"'},
    )


@router.get("/{member_id}/history")
def get_member_history(member_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    member = fetch_one(
        """
        SELECT m.*, p.name AS project_name
        FROM telegram_members m
        JOIN projects p ON p.id = m.project_id
        WHERE m.id = ? AND m.client_id = ?
        """,
        (member_id, client_id),
    )
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")

    events = fetch_all(
        "SELECT * FROM member_events WHERE member_id = ? ORDER BY created_at DESC",
        (member_id,),
    )
    session = None
    if member["matched_session_id"]:
        session = fetch_one("SELECT * FROM sessions WHERE id = ?", (member["matched_session_id"],))
    return {"member": member, "events": events, "session": session}


@router.post("/{member_id}/action")
async def perform_member_action(
    member_id: str,
    body: MemberActionRequest,
    client_id: str = Depends(resolve_workspace_client_id),
):
    if body.action not in ("approve", "decline", "ban", "unban"):
        raise HTTPException(status_code=400, detail="Unsupported member action")

    member = fetch_one("SELECT * FROM telegram_members WHERE id = ? AND client_id = ?", (member_id, client_id))
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")

    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ?", (member["project_id"],))
    token = decrypt_secret(bot["encrypted_token"]) if bot else ""
    now_s = iso_utc()

    if body.action in ("approve", "decline") and member["current_status"] != "pending":
        raise HTTPException(status_code=409, detail="This member has no pending join request")

    if bot and body.action == "approve":
        await send_welcome_dm(bot, member)

    if bot and not _is_demo_token(token) and bot["channel_id"]:
        method = {
            "approve": "approveChatJoinRequest",
            "decline": "declineChatJoinRequest",
            "ban": "banChatMember",
            "unban": "unbanChatMember",
        }[body.action]
        res = await call_telegram_api(token, method, {"chat_id": bot["channel_id"], "user_id": member["telegram_user_id"]})
        if not res.get("ok"):
            raise HTTPException(status_code=502, detail=f"Telegram rejected the action: {res.get('description', 'unknown error')}")

    cancel_scheduled_approvals(member_id)
    status_map = {"approve": "joined", "decline": "declined", "ban": "banned", "unban": "left"}
    new_status = status_map[body.action]

    if body.action == "approve":
        if mark_joined(member_id) and bot:
            await run_post_join_actions(bot, member_id)
    elif body.action == "ban":
        execute(
            "UPDATE telegram_members SET current_status = 'banned', left_at = COALESCE(left_at, ?), updated_at = ? WHERE id = ?",
            (now_s, now_s, member_id),
        )
    else:
        execute(
            "UPDATE telegram_members SET current_status = ?, updated_at = ? WHERE id = ?",
            (new_status, now_s, member_id),
        )

    execute(
        "INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), client_id, member["project_id"], member_id, f"manual_{body.action}", json.dumps({"by": "workspace_user"}), now_s),
    )
    return {"ok": True, "member": fetch_one("SELECT * FROM telegram_members WHERE id = ?", (member_id,))}
