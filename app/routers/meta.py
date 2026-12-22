from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.db import execute, fetch_all, fetch_one, iso_utc
from app.security import decrypt_secret, encrypt_secret, mask_secret, resolve_workspace_client_id
from app.services.meta_capi import send_capi_event

router = APIRouter(prefix="/api/meta", tags=["Meta Pixel & CAPI"])


class MetaConfigUpdate(BaseModel):
    pixel_id: str = ""
    capi_token: Optional[str] = None
    test_event_code: str = ""
    track_pageview: bool = True
    track_subscribe: bool = True
    is_active: bool = True


class TestCapiRequest(BaseModel):
    event_name: str = "Subscribe"
    test_event_code: Optional[str] = None


def _sanitize_meta(row: dict) -> dict:
    out = dict(row)
    raw = decrypt_secret(out.pop("encrypted_capi_token", "") or "")
    out["masked_capi_token"] = mask_secret(raw)
    out["has_capi_token"] = bool(raw)
    return out


@router.get("/{project_id}")
def get_meta_config(project_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    meta = fetch_one("SELECT * FROM meta_configs WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not meta:
        raise HTTPException(status_code=404, detail="Meta configuration not found")

    events = fetch_all(
        "SELECT * FROM capi_events WHERE project_id = ? AND client_id = ? ORDER BY created_at DESC LIMIT 40",
        (project_id, client_id),
    )
    stats = fetch_one(
        """
        SELECT
            COUNT(*) AS total_events,
            SUM(CASE WHEN status = 'sent' THEN 1 ELSE 0 END) AS sent_count,
            SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count,
            SUM(CASE WHEN is_test = 1 THEN 1 ELSE 0 END) AS test_count
        FROM capi_events WHERE project_id = ? AND client_id = ?
        """,
        (project_id, client_id),
    )
    return {"meta": _sanitize_meta(meta), "events": events, "stats": stats}


@router.put("/{project_id}")
def update_meta_config(project_id: str, body: MetaConfigUpdate, client_id: str = Depends(resolve_workspace_client_id)):
    meta = fetch_one("SELECT * FROM meta_configs WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not meta:
        raise HTTPException(status_code=404, detail="Meta configuration not found")
    pixel_id = body.pixel_id.strip()
    if pixel_id and not (pixel_id.isascii() and pixel_id.isdigit()):
        raise HTTPException(status_code=400, detail="Meta Pixel ID must contain digits only")

    enc_token = meta["encrypted_capi_token"]
    if body.capi_token and body.capi_token.strip() and "..." not in body.capi_token:
        enc_token = encrypt_secret(body.capi_token.strip())

    execute(
        """
        UPDATE meta_configs
        SET pixel_id = ?, encrypted_capi_token = ?, test_event_code = ?,
            track_pageview = ?, track_subscribe = ?, is_active = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            pixel_id,
            enc_token,
            body.test_event_code.strip(),
            1 if body.track_pageview else 0,
            1 if body.track_subscribe else 0,
            1 if body.is_active else 0,
            iso_utc(),
            meta["id"],
        ),
    )
    updated = fetch_one("SELECT * FROM meta_configs WHERE id = ?", (meta["id"],))
    return {"meta": _sanitize_meta(updated)}


@router.post("/{project_id}/test-event")
async def send_test_capi_event(
    project_id: str,
    body: TestCapiRequest,
    client_id: str = Depends(resolve_workspace_client_id),
):
    meta = fetch_one("SELECT * FROM meta_configs WHERE project_id = ? AND client_id = ?", (project_id, client_id))
    if not meta:
        raise HTTPException(status_code=404, detail="Meta configuration not found")

    sample_session = {
        "fbp": "fb.1.1700000000.123456789",
        "fbc": "fb.1.1700000000.IwAR_TEST_CLICK",
        "ip_address": "198.51.100.10",
        "user_agent": "Mozilla/5.0 TelePulse CAPI Tester",
    }
    res = await send_capi_event(
        project_id=project_id,
        event_name=body.event_name,
        session=sample_session,
        telegram_user_id=999000111,
        is_test=True,
        custom_test_code=body.test_event_code,
        force=True,
    )
    return res
