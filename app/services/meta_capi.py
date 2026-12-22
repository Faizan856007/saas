import hashlib
import json
import time
import uuid
from typing import Optional

import httpx

from app import config
from app.db import execute, fetch_one, iso_utc
from app.security import decrypt_secret


def _sha256_norm(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()


async def send_capi_event(
    project_id: str,
    event_name: str,
    session: Optional[dict] = None,
    telegram_user_id: Optional[int] = None,
    is_test: bool = False,
    custom_test_code: Optional[str] = None,
    force: bool = False,
) -> dict:
    meta = fetch_one("SELECT * FROM meta_configs WHERE project_id = ?", (project_id,))
    if not meta or not meta["pixel_id"]:
        return {"ok": False, "skipped": True, "reason": "Meta Pixel ID not configured"}

    if not force:
        if not meta["is_active"]:
            return {"ok": False, "skipped": True, "reason": "Meta integration is switched off"}
        if event_name == "Subscribe" and not meta["track_subscribe"]:
            return {"ok": False, "skipped": True, "reason": "Subscribe tracking is switched off"}

    capi_token = decrypt_secret(meta.get("encrypted_capi_token") or "")
    if not capi_token:
        return {"ok": False, "skipped": True, "reason": "Meta CAPI Access Token not configured"}

    sess_id = session.get("id") if session else None
    event_id = f"{event_name.lower()}_{sess_id or uuid.uuid4().hex[:10]}"

    user_data = {}
    if session:
        if session.get("fbp"):
            user_data["fbp"] = session["fbp"]
        if session.get("fbc"):
            user_data["fbc"] = session["fbc"]
        if session.get("ip_address"):
            user_data["client_ip_address"] = session["ip_address"]
        if session.get("user_agent"):
            user_data["client_user_agent"] = session["user_agent"]
    if telegram_user_id:
        user_data["external_id"] = [_sha256_norm(str(telegram_user_id))]

    event = {
        "event_name": event_name,
        "event_time": int(time.time()),
        "event_id": event_id,
        "action_source": "website",
        "user_data": user_data,
    }
    if config.PUBLIC_BASE_URL:
        page = None
        if session and session.get("landing_page_id"):
            page = fetch_one("SELECT slug FROM landing_pages WHERE id = ?", (session["landing_page_id"],))
        event["event_source_url"] = f"{config.PUBLIC_BASE_URL}/lp/{page['slug']}" if page else config.PUBLIC_BASE_URL
    payload = {"data": [event]}
    test_code = custom_test_code if custom_test_code is not None else (meta.get("test_event_code") or "")
    if test_code.strip():
        payload["test_event_code"] = test_code.strip()

    is_demo_token = capi_token.startswith("EAAG_demo_") or "_demo_" in capi_token
    if not is_demo_token and is_test and not test_code.strip():
        # Never let simulated traffic reach the live ad account.
        return {"ok": False, "skipped": True, "reason": "Enter a Meta Test Event Code to send test or simulated events"}
    if is_demo_token:
        status_str = "sent"
        http_status = 200
        resp_body = {
            "events_received": 1,
            "messages": [],
            "fbtrace_id": f"demo_trace_{uuid.uuid4().hex[:8]}",
            "mode": "demo_simulated",
        }
    else:
        url = f"https://graph.facebook.com/{config.META_GRAPH_VERSION}/{meta['pixel_id']}/events"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, params={"access_token": capi_token}, json=payload)
                http_status = resp.status_code
                try:
                    resp_body = resp.json()
                except Exception:
                    resp_body = {"raw": resp.text}
                status_str = "sent" if 200 <= http_status < 300 else "failed"
        except Exception as exc:
            http_status = 0
            status_str = "failed"
            resp_body = {"error": str(exc).replace(capi_token, "***")}

    execute(
        """
        INSERT INTO capi_events (id, client_id, project_id, session_id, event_name, event_id, is_test, status, http_status, response_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            meta["client_id"],
            project_id,
            sess_id,
            event_name,
            event_id,
            1 if (is_test or bool(test_code.strip())) else 0,
            status_str,
            http_status,
            json.dumps(resp_body),
            iso_utc(),
        ),
    )

    return {
        "ok": status_str == "sent",
        "event_id": event_id,
        "http_status": http_status,
        "response": resp_body,
    }
