import csv
import io
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.db import execute, fetch_all, fetch_one, iso_utc, utc_now
from app.security import resolve_workspace_client_id

router = APIRouter(tags=["Analytics & Reporting"])


class ShareLinkCreate(BaseModel):
    project_id: Optional[str] = None
    label: str = Field(default="Live Campaign Performance Report", min_length=2, max_length=120)
    expires_in_hours: int = Field(default=168, ge=1, le=2160)


def _compute_retention(client_id: str, project_id: Optional[str] = None) -> dict:
    params = [client_id]
    p_clause = ""
    if project_id:
        p_clause = "AND project_id = ?"
        params.append(project_id)

    members = fetch_all(
        f"""
        SELECT joined_at, left_at, current_status
        FROM telegram_members
        WHERE client_id = ? {p_clause} AND joined_at IS NOT NULL AND is_simulated = 0
        """,
        params,
    )
    now = utc_now()
    windows = [("1h", timedelta(hours=1)), ("24h", timedelta(hours=24)), ("7d", timedelta(days=7))]
    out = {}
    for key, delta in windows:
        eligible = 0
        retained = 0
        for m in members:
            try:
                j_dt = datetime.fromisoformat(m["joined_at"].replace("Z", "+00:00"))
            except Exception:
                continue
            if now - j_dt >= delta:
                eligible += 1
                if not m["left_at"]:
                    retained += 1
                else:
                    try:
                        l_dt = datetime.fromisoformat(m["left_at"].replace("Z", "+00:00"))
                        if (l_dt - j_dt) >= delta:
                            retained += 1
                    except Exception:
                        pass
        pct = round((retained / eligible) * 100, 1) if eligible else 0.0
        out[key] = {"eligible": eligible, "retained": retained, "rate": pct}
    return out


def _build_analytics_payload(client_id: str, project_id: Optional[str] = None) -> dict:
    params = [client_id]
    p_clause = ""
    if project_id:
        p_clause = "AND project_id = ?"
        params.append(project_id)

    now = utc_now()
    seven_days_ago = iso_utc(now - timedelta(days=6))[:10] + "T00:00:00Z"

    sessions_count = fetch_one(f"SELECT COUNT(*) AS c FROM sessions WHERE client_id = ? {p_clause}", params)["c"]
    clicks_count = fetch_one(f"SELECT COUNT(*) AS c FROM sessions WHERE client_id = ? {p_clause} AND clicked_join = 1", params)["c"]
    requests_count = fetch_one(
        f"SELECT COUNT(*) AS c FROM telegram_members WHERE client_id = ? {p_clause} AND requested_at IS NOT NULL AND is_simulated = 0",
        params,
    )["c"]
    matched_joins = fetch_one(
        f"SELECT COUNT(*) AS c FROM telegram_members WHERE client_id = ? {p_clause} AND matched_session_id IS NOT NULL AND joined_at IS NOT NULL AND is_simulated = 0",
        params,
    )["c"]
    active_joined = fetch_one(
        f"SELECT COUNT(*) AS c FROM telegram_members WHERE client_id = ? {p_clause} AND current_status = 'joined' AND is_simulated = 0",
        params,
    )["c"]

    def _pct(num: int, den: int) -> float:
        return round((num / den) * 100, 1) if den else 0.0

    funnel = [
        {"stage": "Sessions", "count": sessions_count, "rate_from_prev": 100.0, "drop_off_pct": 0.0},
        {"stage": "Join Clicks", "count": clicks_count, "rate_from_prev": _pct(clicks_count, sessions_count), "drop_off_pct": round(100 - _pct(clicks_count, sessions_count), 1) if sessions_count else 0.0},
        {"stage": "Join Requests", "count": requests_count, "rate_from_prev": _pct(requests_count, clicks_count), "drop_off_pct": round(100 - _pct(requests_count, clicks_count), 1) if clicks_count else 0.0},
        {"stage": "Matched Joins", "count": matched_joins, "rate_from_prev": _pct(matched_joins, requests_count), "drop_off_pct": round(100 - _pct(matched_joins, requests_count), 1) if requests_count else 0.0},
    ]

    # 7-day trend
    daily_sessions = fetch_all(
        f"""
        SELECT substr(created_at, 1, 10) AS day,
               COUNT(*) AS sessions,
               SUM(clicked_join) AS clicks
        FROM sessions
        WHERE client_id = ? {p_clause} AND created_at >= ?
        GROUP BY substr(created_at, 1, 10)
        ORDER BY day ASC
        """,
        [*params, seven_days_ago],
    )
    daily_joins = fetch_all(
        f"""
        SELECT substr(joined_at, 1, 10) AS day, COUNT(*) AS joins
        FROM telegram_members
        WHERE client_id = ? {p_clause} AND joined_at >= ? AND is_simulated = 0
        GROUP BY substr(joined_at, 1, 10)
        """,
        [*params, seven_days_ago],
    )
    joins_by_day = {r["day"]: r["joins"] for r in daily_joins}
    sess_by_day = {r["day"]: r for r in daily_sessions}

    seven_day_trend = []
    for offset in range(6, -1, -1):
        d_str = (now - timedelta(days=offset)).strftime("%Y-%m-%d")
        s_row = sess_by_day.get(d_str, {})
        seven_day_trend.append(
            {
                "day": d_str,
                "label": (now - timedelta(days=offset)).strftime("%b %d"),
                "sessions": s_row.get("sessions", 0) or 0,
                "clicks": s_row.get("clicks", 0) or 0,
                "joins": joins_by_day.get(d_str, 0) or 0,
            }
        )

    # Hourly performance (00-23 UTC)
    hourly_rows = fetch_all(
        f"""
        SELECT substr(created_at, 12, 2) AS hr,
               COUNT(*) AS sessions,
               SUM(clicked_join) AS clicks
        FROM sessions
        WHERE client_id = ? {p_clause}
        GROUP BY substr(created_at, 12, 2)
        ORDER BY hr ASC
        """,
        params,
    )
    hourly_map = {r["hr"]: r for r in hourly_rows}
    hourly_joins = fetch_all(
        f"""
        SELECT substr(joined_at, 12, 2) AS hr, COUNT(*) AS joins
        FROM telegram_members
        WHERE client_id = ? {p_clause} AND joined_at IS NOT NULL AND is_simulated = 0
        GROUP BY substr(joined_at, 12, 2)
        """,
        params,
    )
    hj_map = {r["hr"]: r["joins"] for r in hourly_joins}

    hourly_trend = []
    for h in range(24):
        h_key = f"{h:02d}"
        hr = hourly_map.get(h_key, {})
        hourly_trend.append(
            {
                "hour": f"{h_key}:00",
                "sessions": hr.get("sessions", 0) or 0,
                "clicks": hr.get("clicks", 0) or 0,
                "joins": hj_map.get(h_key, 0) or 0,
            }
        )

    sources = fetch_all(
        f"""
        SELECT COALESCE(NULLIF(s.utm_source, ''), 'direct') AS source,
               COUNT(*) AS sessions,
               SUM(s.clicked_join) AS clicks,
               (SELECT COUNT(*) FROM telegram_members m WHERE m.matched_session_id = s.id AND m.joined_at IS NOT NULL) AS dummy
        FROM sessions s
        WHERE s.client_id = ? {p_clause.replace('project_id', 's.project_id')}
        GROUP BY source
        ORDER BY sessions DESC
        """,
        params,
    )
    # Better source joins via join
    source_joins = fetch_all(
        f"""
        SELECT COALESCE(NULLIF(s.utm_source, ''), 'direct') AS source,
               COUNT(DISTINCT s.id) AS sessions,
               SUM(s.clicked_join) AS clicks,
               COUNT(DISTINCT CASE WHEN m.joined_at IS NOT NULL AND m.is_simulated = 0 THEN m.id END) AS joins
        FROM sessions s
        LEFT JOIN telegram_members m ON m.matched_session_id = s.id
        WHERE s.client_id = ? {p_clause.replace('project_id', 's.project_id')}
        GROUP BY source
        ORDER BY sessions DESC
        """,
        params,
    )

    devices = fetch_all(
        f"""
        SELECT s.device_type AS device,
               COUNT(DISTINCT s.id) AS sessions,
               SUM(s.clicked_join) AS clicks,
               COUNT(DISTINCT CASE WHEN m.joined_at IS NOT NULL AND m.is_simulated = 0 THEN m.id END) AS joins
        FROM sessions s
        LEFT JOIN telegram_members m ON m.matched_session_id = s.id
        WHERE s.client_id = ? {p_clause.replace('project_id', 's.project_id')}
        GROUP BY s.device_type
        ORDER BY sessions DESC
        """,
        params,
    )

    campaigns = fetch_all(
        f"""
        SELECT COALESCE(NULLIF(s.utm_campaign, ''), '(untagged)') AS campaign,
               COALESCE(NULLIF(s.utm_source, ''), 'direct') AS source,
               COUNT(DISTINCT s.id) AS sessions,
               SUM(s.clicked_join) AS clicks,
               COUNT(DISTINCT CASE WHEN m.joined_at IS NOT NULL AND m.is_simulated = 0 THEN m.id END) AS joins
        FROM sessions s
        LEFT JOIN telegram_members m ON m.matched_session_id = s.id
        WHERE s.client_id = ? {p_clause.replace('project_id', 's.project_id')}
        GROUP BY campaign, source
        ORDER BY joins DESC, sessions DESC
        LIMIT 12
        """,
        params,
    )
    for c in campaigns:
        c["conversion_rate"] = _pct(c["joins"], c["sessions"])

    best_hour = max(hourly_trend, key=lambda x: (x["joins"], x["sessions"]), default={"hour": "N/A", "joins": 0})
    best_day = max(seven_day_trend, key=lambda x: (x["joins"], x["sessions"]), default={"label": "N/A", "joins": 0})
    best_campaign = campaigns[0] if campaigns else {"campaign": "N/A", "joins": 0, "conversion_rate": 0}

    retention = _compute_retention(client_id, project_id)

    return {
        "summary": {
            "sessions": sessions_count,
            "clicks": clicks_count,
            "join_requests": requests_count,
            "matched_joins": matched_joins,
            "active_joined": active_joined,
            "click_through_rate": _pct(clicks_count, sessions_count),
            "overall_conversion_rate": _pct(matched_joins, sessions_count),
        },
        "funnel": funnel,
        "retention": retention,
        "seven_day_trend": seven_day_trend,
        "hourly_trend": hourly_trend,
        "sources": source_joins,
        "devices": devices,
        "campaigns": campaigns,
        "insights": {
            "best_hour": best_hour,
            "best_day": best_day,
            "best_campaign": best_campaign,
        },
    }


@router.get("/api/analytics/dashboard")
def get_analytics_dashboard(
    project_id: Optional[str] = Query(default=None),
    client_id: str = Depends(resolve_workspace_client_id),
):
    return _build_analytics_payload(client_id, project_id)


@router.post("/api/analytics/simulate-traffic")
def simulate_live_traffic_burst(
    count: int = Query(default=6, ge=1, le=25),
    project_id: Optional[str] = Query(default=None),
    client_id: str = Depends(resolve_workspace_client_id),
):
    import random

    lp = (
        fetch_one("SELECT * FROM landing_pages WHERE project_id = ? AND client_id = ? LIMIT 1", (project_id, client_id))
        if project_id
        else fetch_one("SELECT * FROM landing_pages WHERE client_id = ? LIMIT 1", (client_id,))
    )
    if not lp:
        raise HTTPException(status_code=404, detail="Create a landing page first to simulate traffic")

    rng = random.Random()
    sources = [("meta_ads", "Live_Scale_CBO"), ("meta_ads", "Retarget_7D_VIP"), ("instagram", "ig_reels_cta")]
    devices = ["mobile", "mobile", "desktop", "tablet"]
    now_s = iso_utc()
    clicks = 0
    for _ in range(count):
        src, camp = rng.choice(sources)
        dev = rng.choice(devices)
        clicked = 1 if rng.random() < 0.78 else 0
        clicks += clicked
        execute(
            """
            INSERT INTO sessions (id, client_id, project_id, landing_page_id, utm_source, utm_medium, utm_campaign, device_type, browser, clicked_join, click_at, created_at)
            VALUES (?, ?, ?, ?, ?, 'paid_social', ?, ?, 'Chrome Mobile', ?, ?, ?)
            """,
            (
                f"sess-live-{uuid.uuid4().hex[:8]}",
                client_id,
                lp["project_id"],
                lp["id"],
                src,
                camp,
                dev,
                clicked,
                now_s if clicked else None,
                now_s,
            ),
        )
    return {"ok": True, "sessions_added": count, "clicks_added": clicks}


@router.get("/api/analytics/export")
def export_csv_report(
    report_type: str = Query(default="daily", pattern="^(daily|traffic|project|campaign)$"),
    project_id: Optional[str] = Query(default=None),
    client_id: str = Depends(resolve_workspace_client_id),
):
    buf = io.StringIO()
    writer = csv.writer(buf)

    if report_type == "daily":
        data = _build_analytics_payload(client_id, project_id)
        writer.writerow(["Date", "Label", "Sessions", "Clicks", "Verified Joins", "Conversion Rate (%)"])
        for row in data["seven_day_trend"]:
            rate = round((row["joins"] / row["sessions"]) * 100, 1) if row["sessions"] else 0.0
            writer.writerow([row["day"], row["label"], row["sessions"], row["clicks"], row["joins"], rate])
    elif report_type == "traffic":
        data = _build_analytics_payload(client_id, project_id)
        writer.writerow(["UTM Source", "Sessions", "Clicks", "Verified Joins"])
        for row in data["sources"]:
            writer.writerow([row["source"], row["sessions"], row["clicks"], row["joins"]])
    elif report_type == "campaign":
        data = _build_analytics_payload(client_id, project_id)
        writer.writerow(["Campaign", "Source", "Sessions", "Clicks", "Verified Joins", "Conversion Rate (%)"])
        for row in data["campaigns"]:
            writer.writerow([row["campaign"], row["source"], row["sessions"], row["clicks"], row["joins"], row["conversion_rate"]])
    elif report_type == "project":
        rows = fetch_all(
            """
            SELECT p.name AS project_name,
                   COUNT(DISTINCT s.id) AS sessions,
                   SUM(COALESCE(s.clicked_join, 0)) AS clicks,
                   COUNT(DISTINCT CASE WHEN m.current_status = 'joined' AND m.is_simulated = 0 THEN m.id END) AS active_members,
                   COUNT(DISTINCT CASE WHEN m.joined_at IS NOT NULL AND m.is_simulated = 0 THEN m.id END) AS total_joins
            FROM projects p
            LEFT JOIN sessions s ON s.project_id = p.id
            LEFT JOIN telegram_members m ON m.project_id = p.id
            WHERE p.client_id = ?
            GROUP BY p.id
            ORDER BY sessions DESC
            """,
            (client_id,),
        )
        writer.writerow(["Project", "Sessions", "Clicks", "Total Verified Joins", "Currently Joined"])
        for r in rows:
            writer.writerow([r["project_name"], r["sessions"], r["clicks"], r["total_joins"], r["active_members"]])

    buf.seek(0)
    filename = f"telepulse_{report_type}_report.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/share-links")
def list_share_links(client_id: str = Depends(resolve_workspace_client_id)):
    rows = fetch_all(
        """
        SELECT sl.*, p.name AS project_name
        FROM share_links sl
        LEFT JOIN projects p ON p.id = sl.project_id
        WHERE sl.client_id = ?
        ORDER BY sl.created_at DESC
        """,
        (client_id,),
    )
    return {"share_links": rows}


@router.post("/api/share-links")
def create_share_link(body: ShareLinkCreate, client_id: str = Depends(resolve_workspace_client_id)):
    if body.project_id:
        proj = fetch_one("SELECT id FROM projects WHERE id = ? AND client_id = ?", (body.project_id, client_id))
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

    token = secrets.token_urlsafe(18)
    now = utc_now()
    expires = iso_utc(now + timedelta(hours=body.expires_in_hours))
    link_id = str(uuid.uuid4())
    execute(
        """
        INSERT INTO share_links (id, client_id, project_id, token, label, expires_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (link_id, client_id, body.project_id, token, body.label.strip(), expires, iso_utc(now)),
    )
    return {"share_link": fetch_one("SELECT * FROM share_links WHERE id = ?", (link_id,))}


@router.post("/api/share-links/{link_id}/revoke")
def revoke_share_link(link_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    updated = execute(
        "UPDATE share_links SET revoked_at = ? WHERE id = ? AND client_id = ?",
        (iso_utc(), link_id, client_id),
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Share link not found")
    return {"ok": True}


@router.get("/api/public/report/{token}")
def get_public_shared_report(token: str):
    link = fetch_one("SELECT * FROM share_links WHERE token = ?", (token,))
    if not link:
        raise HTTPException(status_code=404, detail="Report link not found")
    if link["revoked_at"]:
        raise HTTPException(status_code=410, detail="This report link has been revoked")
    if link["expires_at"] < iso_utc():
        raise HTTPException(status_code=410, detail="This report link has expired")

    client = fetch_one("SELECT company_name, category FROM clients WHERE id = ?", (link["client_id"],))
    agency = fetch_one("SELECT agency_name, footer_watermark, telegram_channel_url FROM agency_settings WHERE id = 1")
    analytics = _build_analytics_payload(link["client_id"], link["project_id"])
    return {
        "report": {
            "label": link["label"],
            "expires_at": link["expires_at"],
            "client_name": client["company_name"] if client else "",
            "category": client["category"] if client else "",
            "agency": agency,
            "analytics": analytics,
        }
    }
