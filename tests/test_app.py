import csv
import io

import pytest
from fastapi.testclient import TestClient

from app.db import execute, fetch_all, fetch_one
from app.main import app
from app.services import telegram_client as tg


def test_pages_and_health(anon):
    for path in ("/", "/health", "/static/app.js", "/lp/apex-alpha-vip", "/r/apex-demo-report-2026",
                 "/api/public/report/apex-demo-report-2026"):
        assert anon.get(path).status_code == 200, path


def test_every_dashboard_read_endpoint(admin, client_user):
    assert admin.get("/api/admin/overview").status_code == 200
    for path in ("/api/auth/me", "/api/projects", "/api/analytics/dashboard", "/api/landing-pages",
                 "/api/share-links", "/api/members", "/api/telegram/prj-apex-alpha", "/api/meta/prj-apex-alpha",
                 "/api/landing-pages/lp-apex-main/qr", "/api/members/export"):
        assert client_user.get(path).status_code == 200, path
    for kind in ("daily", "traffic", "project", "campaign"):
        assert client_user.get(f"/api/analytics/export?report_type={kind}").status_code == 200


def test_tenant_isolation(client_user):
    assert client_user.get("/api/projects", headers={"X-Workspace-Client-Id": "cli-vortex-forex"}).status_code == 403
    assert client_user.get("/api/telegram/prj-vortex-gold").status_code == 404
    assert client_user.get("/api/admin/overview").status_code == 403


def test_project_export_counts(client_user):
    rows = list(csv.DictReader(io.StringIO(client_user.get("/api/analytics/export?report_type=project").text)))
    assert rows and all(int(r["Clicks"]) <= int(r["Sessions"]) for r in rows)


def test_repeat_join_click_reuses_link(anon):
    sid = anon.post("/api/track/session", json={"landing_page_id": "lp-apex-main"}).json()["session_id"]
    body = {"landing_page_id": "lp-apex-main", "session_id": sid}
    first, second = anon.post("/api/track/join-click", json=body), anon.post("/api/track/join-click", json=body)
    assert first.status_code == second.status_code == 200
    assert first.json()["invite_url"] == second.json()["invite_url"]


def test_foreign_or_unknown_session_is_not_touched(anon):
    res = anon.post("/api/track/join-click", json={"landing_page_id": "lp-vortex-gold", "session_id": "sess-nope"})
    assert res.status_code == 200 and res.json()["session_id"] != "sess-nope"


def test_config_values_cannot_inject_script(client_user):
    bad = "</script><script>alert(1)</script>"
    res = client_user.patch("/api/landing-pages/lp-apex-main", json={"config": {"accent_color": bad, "headline": bad}})
    assert res.status_code == 200
    assert bad not in client_user.get("/lp/apex-alpha-vip").text


def test_custom_html_is_sandboxed_and_not_public_as_file(client_user, anon):
    lp = client_user.post("/api/landing-pages", json={
        "project_id": "prj-apex-alpha", "name": "Custom", "slug": "custom-x",
        "mode": "custom_html", "custom_html": "<html><body><script>1</script></body></html>",
    }).json()["landing_page"]
    page = anon.get(f"/lp/{lp['slug']}")
    assert page.headers["content-security-policy"].startswith("sandbox")
    assert "allow-same-origin" not in page.headers["content-security-policy"]
    assert anon.get(f"/uploads/html/{lp['id']}.html").status_code == 404
    assert anon.options("/api/track/session").headers["access-control-allow-origin"] == "*"


def test_inactive_page_preview_needs_owner(client_user, anon):
    client_user.patch("/api/landing-pages/lp-apex-futures", json={"is_active": False})
    assert TestClient(app).get("/lp/apex-futures-desk?preview=1").status_code == 404
    assert client_user.get("/lp/apex-futures-desk?preview=1").status_code == 200


def test_password_change_ends_other_sessions(anon):
    a, b = TestClient(app), TestClient(app)
    for c in (a, b):
        c.post("/api/auth/login", json={"email": "elena@vortexfx.com", "password": "Client@12345"})
    res = a.post("/api/auth/change-password", json={"current_password": "Client@12345", "new_password": "NewPass@999"})
    assert res.status_code == 200
    assert a.get("/api/auth/me").status_code == 200
    assert b.get("/api/auth/me").status_code == 401


def test_login_rate_limit(anon):
    body = {"email": "nobody@example.com", "password": "x"}
    codes = [anon.post("/api/auth/login", json=body).status_code for _ in range(11)]
    assert codes[-1] == 429


def test_bad_expiry_date_rejected(admin):
    res = admin.post("/api/admin/clients", json={"company_name": "Bad Date", "plan_expires_at": "soon"})
    assert res.status_code == 400


def test_simulated_join_then_approval(client_user):
    execute("UPDATE telegram_bots SET approval_delay_sec = 0 WHERE project_id = 'prj-apex-alpha'")
    res = client_user.post("/api/telegram/prj-apex-alpha/simulate", json={"action": "join"}).json()
    member = fetch_one("SELECT * FROM telegram_members WHERE id = ?", (res["result"]["member_id"],))
    assert member["current_status"] == "joined"
    events = [e["event_type"] for e in fetch_all("SELECT event_type FROM member_events WHERE member_id = ?", (member["id"],))]
    assert events.count("welcome_dm_sent") == 1 and events.count("joined") == 1


def test_manual_approval_sends_capi_and_alert(client_user):
    execute("UPDATE telegram_bots SET auto_approve = 0 WHERE project_id = 'prj-apex-alpha'")
    res = client_user.post("/api/telegram/prj-apex-alpha/simulate", json={"action": "join"}).json()
    mid = res["result"]["member_id"]
    before = fetch_one("SELECT COUNT(*) AS c FROM capi_events")["c"]
    assert client_user.post(f"/api/members/{mid}/action", json={"action": "approve"}).status_code == 200
    assert fetch_one("SELECT COUNT(*) AS c FROM capi_events")["c"] == before + 1
    assert fetch_one("SELECT id FROM join_alerts WHERE member_id = ?", (mid,))
    execute("UPDATE telegram_bots SET auto_approve = 1 WHERE project_id = 'prj-apex-alpha'")


@pytest.mark.parametrize("ok", [True, False])
def test_real_token_flow(client_user, anon, monkeypatch, ok):
    """Telegram is faked: check call order and that a rejected approval is not counted as a join."""
    from app.security import encrypt_secret

    calls = []

    async def fake(token, method, payload=None):
        calls.append((method, payload))
        return {"ok": True} if ok or method != "approveChatJoinRequest" else {"ok": False, "description": "nope"}

    monkeypatch.setattr(tg, "call_telegram_api", fake)
    old = fetch_one("SELECT encrypted_token FROM telegram_bots WHERE id = 'bot-apex-alpha'")["encrypted_token"]
    execute("UPDATE telegram_bots SET encrypted_token = ?, approval_delay_sec = 0 WHERE id = 'bot-apex-alpha'",
            (encrypt_secret("123:real"),))
    try:
        uid = 777000 + int(ok)
        update = {"chat_join_request": {"from": {"id": uid, "first_name": "Real"}, "user_chat_id": 555}}
        assert anon.post("/webhooks/telegram/bot-apex-alpha", json=update).status_code == 403
        res = anon.post("/webhooks/telegram/bot-apex-alpha", json=update,
                        headers={"X-Telegram-Bot-Api-Secret-Token": "whsec_apex_alpha_991"})
        assert res.status_code == 200
        methods = [m for m, _ in calls]
        assert methods.index("sendMessage") < methods.index("approveChatJoinRequest")
        assert calls[methods.index("sendMessage")][1]["chat_id"] == 555
        status = fetch_one("SELECT current_status FROM telegram_members WHERE telegram_user_id = ?", (uid,))["current_status"]
        assert status == ("joined" if ok else "pending")
    finally:
        execute("UPDATE telegram_bots SET encrypted_token = ? WHERE id = 'bot-apex-alpha'", (old,))


def test_admin_password_reset(anon, monkeypatch):
    from app import config, db

    monkeypatch.setenv("ADMIN_RESET_PASSWORD", "true")
    monkeypatch.setattr(config, "ADMIN_EMAIL", "owner@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "Recovered@2026")
    before = fetch_one("SELECT id, email, password_hash FROM users WHERE role = 'admin'")
    try:
        db.init_db()
        res = TestClient(app).post("/api/auth/login", json={"email": "owner@example.com", "password": "Recovered@2026"})
        assert res.status_code == 200
    finally:
        execute("UPDATE users SET email = ?, password_hash = ? WHERE id = ?",
                (before["email"], before["password_hash"], before["id"]))
