import json
import random
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from app import config
from app.security import encrypt_secret, generate_credentials_password, hash_password

DB_PATH = config.DATA_DIR / "platform.db"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: Optional[datetime] = None) -> str:
    target = dt or utc_now()
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def fetch_all(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]


def fetch_one(sql: str, params: Iterable[Any] = ()) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    with get_conn() as conn:
        cur = conn.execute(sql, tuple(params))
        return cur.rowcount


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS agency_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                agency_name TEXT NOT NULL DEFAULT 'TelePulse Agency OS',
                logo_url TEXT NOT NULL DEFAULT '',
                footer_watermark TEXT NOT NULL DEFAULT 'Powered by TelePulse Agency',
                telegram_channel_url TEXT NOT NULL DEFAULT 'https://t.me/telepulse_agency',
                support_telegram_url TEXT NOT NULL DEFAULT 'https://t.me/telepulse_support',
                primary_color TEXT NOT NULL DEFAULT '#6366f1',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS clients (
                id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                contact_name TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'Other',
                plan_tier TEXT NOT NULL DEFAULT 'Starter',
                plan_expires_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'client')),
                client_id TEXT REFERENCES clients(id) ON DELETE CASCADE,
                theme TEXT NOT NULL DEFAULT 'dark',
                is_active INTEGER NOT NULL DEFAULT 1,
                last_login_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS landing_pages (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                slug TEXT NOT NULL UNIQUE,
                mode TEXT NOT NULL DEFAULT 'template',
                template_id INTEGER NOT NULL DEFAULT 1,
                config_json TEXT NOT NULL DEFAULT '{}',
                custom_html_path TEXT NOT NULL DEFAULT '',
                redirect_seconds INTEGER NOT NULL DEFAULT 0,
                show_watermark INTEGER NOT NULL DEFAULT 1,
                custom_watermark TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS telegram_bots (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
                bot_username TEXT NOT NULL DEFAULT '',
                encrypted_token TEXT NOT NULL DEFAULT '',
                webhook_secret TEXT NOT NULL,
                channel_id TEXT NOT NULL DEFAULT '',
                channel_title TEXT NOT NULL DEFAULT '',
                channel_logo_url TEXT NOT NULL DEFAULT '',
                auto_approve INTEGER NOT NULL DEFAULT 1,
                approval_delay_sec INTEGER NOT NULL DEFAULT 0,
                premium_policy TEXT NOT NULL DEFAULT 'allow',
                welcome_dm_enabled INTEGER NOT NULL DEFAULT 1,
                welcome_dm_text TEXT NOT NULL DEFAULT 'Welcome to the channel!',
                alert_chat_id TEXT NOT NULL DEFAULT '',
                health_status TEXT NOT NULL DEFAULT 'healthy',
                health_message TEXT NOT NULL DEFAULT 'Bot connected and ready',
                last_health_check_at TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS meta_configs (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
                pixel_id TEXT NOT NULL DEFAULT '',
                encrypted_capi_token TEXT NOT NULL DEFAULT '',
                test_event_code TEXT NOT NULL DEFAULT '',
                track_pageview INTEGER NOT NULL DEFAULT 1,
                track_subscribe INTEGER NOT NULL DEFAULT 1,
                is_active INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                landing_page_id TEXT NOT NULL REFERENCES landing_pages(id) ON DELETE CASCADE,
                fbp TEXT NOT NULL DEFAULT '',
                fbc TEXT NOT NULL DEFAULT '',
                utm_source TEXT NOT NULL DEFAULT 'direct',
                utm_medium TEXT NOT NULL DEFAULT '',
                utm_campaign TEXT NOT NULL DEFAULT '',
                utm_content TEXT NOT NULL DEFAULT '',
                utm_term TEXT NOT NULL DEFAULT '',
                device_type TEXT NOT NULL DEFAULT 'mobile',
                browser TEXT NOT NULL DEFAULT 'Chrome',
                country TEXT NOT NULL DEFAULT 'US',
                ip_address TEXT NOT NULL DEFAULT '127.0.0.1',
                user_agent TEXT NOT NULL DEFAULT '',
                clicked_join INTEGER NOT NULL DEFAULT 0,
                click_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS invite_links (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                link_name TEXT NOT NULL UNIQUE,
                invite_url TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS telegram_members (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                telegram_user_id INTEGER NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                full_name TEXT NOT NULL DEFAULT '',
                is_premium INTEGER NOT NULL DEFAULT 0,
                current_status TEXT NOT NULL DEFAULT 'pending',
                matched_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                utm_source TEXT NOT NULL DEFAULT '',
                utm_campaign TEXT NOT NULL DEFAULT '',
                is_simulated INTEGER NOT NULL DEFAULT 0,
                user_chat_id INTEGER,
                requested_at TEXT,
                joined_at TEXT,
                left_at TEXT,
                updated_at TEXT NOT NULL,
                UNIQUE(project_id, telegram_user_id)
            );

            CREATE TABLE IF NOT EXISTS member_events (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                member_id TEXT NOT NULL REFERENCES telegram_members(id) ON DELETE CASCADE,
                event_type TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS capi_events (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                event_name TEXT NOT NULL,
                event_id TEXT NOT NULL,
                is_test INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'sent',
                http_status INTEGER NOT NULL DEFAULT 200,
                response_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS join_alerts (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                member_id TEXT REFERENCES telegram_members(id) ON DELETE SET NULL,
                message TEXT NOT NULL,
                utm_campaign TEXT NOT NULL DEFAULT '',
                utm_source TEXT NOT NULL DEFAULT '',
                is_simulated INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS share_links (
                id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
                token TEXT NOT NULL UNIQUE,
                label TEXT NOT NULL DEFAULT 'Client Performance Report',
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pending_approvals (
                id TEXT PRIMARY KEY,
                bot_id TEXT NOT NULL REFERENCES telegram_bots(id) ON DELETE CASCADE,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                client_id TEXT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
                member_id TEXT NOT NULL REFERENCES telegram_members(id) ON DELETE CASCADE,
                telegram_user_id INTEGER NOT NULL,
                session_id TEXT,
                execute_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_sessions_client_created ON sessions(client_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_members_project_status ON telegram_members(project_id, current_status);
            CREATE INDEX IF NOT EXISTS idx_member_events_member ON member_events(member_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_capi_client_created ON capi_events(client_id, created_at);
            """
        )
        member_cols = {r["name"] for r in conn.execute("PRAGMA table_info(telegram_members)")}
        if "user_chat_id" not in member_cols:
            conn.execute("ALTER TABLE telegram_members ADD COLUMN user_chat_id INTEGER")

    _seed_initial_data()


def sync_expired_clients() -> int:
    now_str = iso_utc()
    return execute(
        """
        UPDATE clients
        SET status = 'expired', updated_at = ?
        WHERE status = 'active' AND plan_expires_at < ?
        """,
        (now_str, now_str),
    )


def _seed_production() -> None:
    """Fresh install without demo data: agency settings and one admin account."""
    now_str = iso_utc()
    password = config.ADMIN_PASSWORD or generate_credentials_password(16)
    with get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO agency_settings (id, updated_at) VALUES (1, ?)", (now_str,))
        conn.execute(
            """
            INSERT INTO users (id, email, full_name, password_hash, role, client_id, theme, is_active, created_at)
            VALUES (?, ?, 'Agency Master Admin', ?, 'admin', NULL, 'dark', 1, ?)
            """,
            (str(uuid.uuid4()), config.ADMIN_EMAIL, hash_password(password), now_str),
        )
    if not config.ADMIN_PASSWORD:
        note = config.DATA_DIR / "initial_admin_password.txt"
        note.write_text(f"{config.ADMIN_EMAIL}\n{password}\n", encoding="utf-8")
        note.chmod(0o600)
        print(f"[TelePulse] Admin account created. Login details saved to {note} - change the password, then delete the file.")


def _reset_admin_login() -> None:
    """Recovery for a forgotten password: ADMIN_RESET_PASSWORD=true applies ADMIN_EMAIL / ADMIN_PASSWORD."""
    if len(config.ADMIN_PASSWORD) < 8:
        print("[TelePulse] Admin reset skipped: ADMIN_PASSWORD must be at least 8 characters.")
        return
    admin = fetch_one("SELECT id FROM users WHERE role = 'admin' ORDER BY created_at LIMIT 1")
    if not admin:
        return
    if fetch_one("SELECT id FROM users WHERE email = ? AND id != ?", (config.ADMIN_EMAIL, admin["id"])):
        print("[TelePulse] Admin reset skipped: ADMIN_EMAIL already belongs to another user.")
        return
    execute(
        "UPDATE users SET email = ?, password_hash = ?, is_active = 1 WHERE id = ?",
        (config.ADMIN_EMAIL, hash_password(config.ADMIN_PASSWORD), admin["id"]),
    )
    print(f"[TelePulse] Admin login reset for {config.ADMIN_EMAIL}. Now remove ADMIN_RESET_PASSWORD.")


def _seed_initial_data() -> None:
    existing_admin = fetch_one("SELECT id FROM users WHERE role = 'admin' LIMIT 1")
    if existing_admin:
        if config.env_bool("ADMIN_RESET_PASSWORD"):
            _reset_admin_login()
        return
    if not config.SEED_DEMO_DATA:
        _seed_production()
        return

    now = utc_now()
    now_str = iso_utc(now)

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO agency_settings (id, agency_name, logo_url, footer_watermark, telegram_channel_url, support_telegram_url, primary_color, updated_at)
            VALUES (1, 'TelePulse Agency OS', '', 'Powered by TelePulse Agency OS', 'https://t.me/telepulse_agency', 'https://t.me/telepulse_ops', '#6366f1', ?)
            """,
            (now_str,),
        )

        # Admin user
        admin_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO users (id, email, full_name, password_hash, role, client_id, theme, is_active, created_at)
            VALUES (?, 'admin@telepulse.agency', 'Agency Master Admin', ?, 'admin', NULL, 'dark', 1, ?)
            """,
            (admin_id, hash_password("Admin@12345"), now_str),
        )

        # Demo clients
        c1_id = "cli-apex-crypto"
        c2_id = "cli-vortex-forex"
        c3_id = "cli-edupro-academy"

        clients_data = [
            (c1_id, "Apex Crypto Signals", "Marcus Vance", "Crypto", "Pro", iso_utc(now + timedelta(days=45)), "active", "Flagship crypto VIP funnel", now_str, now_str),
            (c2_id, "Vortex Forex Desk", "Elena Rostova", "Forex", "Agency", iso_utc(now + timedelta(days=120)), "active", "High-volume Meta Ads -> Telegram gold signals", now_str, now_str),
            (c3_id, "EduPro Traders", "Liam Chen", "Education", "Starter", iso_utc(now - timedelta(days=2)), "expired", "Pending renewal for Q4 cohort", now_str, now_str),
        ]
        conn.executemany(
            """
            INSERT INTO clients (id, company_name, contact_name, category, plan_tier, plan_expires_at, status, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            clients_data,
        )

        # Client user accounts
        conn.execute(
            """
            INSERT INTO users (id, email, full_name, password_hash, role, client_id, theme, is_active, created_at)
            VALUES (?, 'client@apexcrypto.io', 'Marcus Vance', ?, 'client', ?, 'dark', 1, ?)
            """,
            (str(uuid.uuid4()), hash_password("Client@12345"), c1_id, now_str),
        )
        conn.execute(
            """
            INSERT INTO users (id, email, full_name, password_hash, role, client_id, theme, is_active, created_at)
            VALUES (?, 'elena@vortexfx.com', 'Elena Rostova', ?, 'client', ?, 'dark', 1, ?)
            """,
            (str(uuid.uuid4()), hash_password("Client@12345"), c2_id, now_str),
        )
        conn.execute(
            """
            INSERT INTO users (id, email, full_name, password_hash, role, client_id, theme, is_active, created_at)
            VALUES (?, 'liam@edupro.co', 'Liam Chen', ?, 'client', ?, 'light', 1, ?)
            """,
            (str(uuid.uuid4()), hash_password("Client@12345"), c3_id, now_str),
        )

        # Projects
        p1_id = "prj-apex-alpha"
        p2_id = "prj-apex-futures"
        p3_id = "prj-vortex-gold"
        p4_id = "prj-edu-bootcamp"
        projects_data = [
            (p1_id, c1_id, "Apex Alpha VIP", "Spot & Altcoin research channel", now_str),
            (p2_id, c1_id, "Apex Futures Desk", "High-leverage futures alerts", now_str),
            (p3_id, c2_id, "Vortex XAUUSD Live", "London & NY session gold setups", now_str),
            (p4_id, c3_id, "Options Bootcamp", "Free weekly options lessons", now_str),
        ]
        conn.executemany(
            "INSERT INTO projects (id, client_id, name, description, created_at) VALUES (?, ?, ?, ?, ?)",
            projects_data,
        )

        # 4 Landing Pages across the 4 built-in templates
        lp_configs = [
            (
                "lp-apex-main",
                c1_id,
                p1_id,
                "Apex Alpha VIP Dark Funnel",
                "apex-alpha-vip",
                "template",
                1,
                json.dumps(
                    {
                        "badge": "VERIFIED VIP CHANNEL • 18,400+ MEMBERS",
                        "headline": "Daily High-Conviction Crypto & Altcoin Setups",
                        "description": "Real-time entry zones, invalidation levels, and macro liquidity briefings delivered straight to Telegram.",
                        "cta_text": "Join Telegram Channel Free",
                        "subscribers_label": "18,420 active traders",
                        "highlights": ["3–5 verified setups daily", "Risk-managed SL/TP levels", "Instant Meta-verified entry"],
                        "bg_color": "#090d16",
                        "card_color": "#111827",
                        "accent_color": "#6366f1",
                        "text_color": "#f8fafc",
                        "layout": "centered",
                        "logo_url": "",
                    }
                ),
                "",
                0,
                1,
                "",
                1,
                now_str,
                now_str,
            ),
            (
                "lp-apex-futures",
                c1_id,
                p2_id,
                "Apex Futures Neon Urgency",
                "apex-futures-desk",
                "template",
                2,
                json.dumps(
                    {
                        "badge": "LIMITED COHORT ACCESS",
                        "headline": "Institutional Orderflow & Perp Signals",
                        "description": "Catch high-momentum BTC & SOL breakouts with automated Telegram alerts and live risk sizing.",
                        "cta_text": "Unlock Instant Access",
                        "subscribers_label": "9,140 futures members",
                        "highlights": ["Live funding & OI alerts", "Automated bot approval", "Zero spam, pure execution"],
                        "bg_color": "#051412",
                        "card_color": "#0b221e",
                        "accent_color": "#10b981",
                        "text_color": "#ecfdf5",
                        "layout": "split",
                        "logo_url": "",
                    }
                ),
                "",
                8,
                1,
                "Apex Desk Verified",
                1,
                now_str,
                now_str,
            ),
            (
                "lp-vortex-gold",
                c2_id,
                p3_id,
                "Vortex Gold VIP Card",
                "vortex-gold-live",
                "template",
                3,
                json.dumps(
                    {
                        "badge": "LONDON & NY SESSIONS",
                        "headline": "XAUUSD Institutional Scalping Room",
                        "description": "Follow live session breakdowns and structured gold trades with full transparency.",
                        "cta_text": "Request Channel Invite",
                        "subscribers_label": "24,900 FX traders",
                        "highlights": ["NY Open live commentary", "Daily risk recap", "Instant DM onboarding"],
                        "bg_color": "#14110b",
                        "card_color": "#1f1a10",
                        "accent_color": "#f59e0b",
                        "text_color": "#fefce8",
                        "layout": "centered",
                        "logo_url": "",
                    }
                ),
                "",
                0,
                1,
                "",
                1,
                now_str,
                now_str,
            ),
            (
                "lp-edupro-clean",
                c3_id,
                p4_id,
                "EduPro Clean Academy",
                "edupro-bootcamp",
                "template",
                4,
                json.dumps(
                    {
                        "badge": "FREE WEEKLY WORKSHOPS",
                        "headline": "Learn Structured Market Analysis From Scratch",
                        "description": "Join our Telegram study room for weekly PDF playbooks, Q&A recordings, and chart markups.",
                        "cta_text": "Join Study Group",
                        "subscribers_label": "6,320 students",
                        "highlights": ["Beginner-friendly curriculum", "Weekly live Q&A", "No prior experience needed"],
                        "bg_color": "#f8fafc",
                        "card_color": "#ffffff",
                        "accent_color": "#2563eb",
                        "text_color": "#0f172a",
                        "layout": "centered",
                        "logo_url": "",
                    }
                ),
                "",
                0,
                1,
                "",
                1,
                now_str,
                now_str,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO landing_pages (id, client_id, project_id, name, slug, mode, template_id, config_json, custom_html_path, redirect_seconds, show_watermark, custom_watermark, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            lp_configs,
        )

        # Telegram bots
        bots_data = [
            (
                "bot-apex-alpha",
                c1_id,
                p1_id,
                "ApexAlphaGateBot",
                encrypt_secret("7491028371:AAH_demo_apex_alpha_token_xyz123"),
                "whsec_apex_alpha_991",
                "-1002194810293",
                "Apex Alpha VIP Signals",
                "",
                1,
                15,
                "allow",
                1,
                "Welcome {first_name}! Your access to Apex Alpha VIP is now active. Check pinned messages for today's watchlist.",
                "-1009911223344",
                "healthy",
                "Bot admin verified • Webhook active",
                now_str,
                1,
                now_str,
                now_str,
            ),
            (
                "bot-apex-futures",
                c1_id,
                p2_id,
                "ApexFuturesGuardBot",
                encrypt_secret("7881920112:AAH_demo_futures_token_abc987"),
                "whsec_apex_fut_442",
                "-1002299110044",
                "Apex Futures Desk",
                "",
                1,
                45,
                "decline",
                1,
                "Welcome aboard {first_name}! Futures Desk rules are pinned inside.",
                "-1009911223344",
                "healthy",
                "Bot admin verified • Premium filter active",
                now_str,
                1,
                now_str,
                now_str,
            ),
            (
                "bot-vortex-gold",
                c2_id,
                p3_id,
                "VortexGoldApproverBot",
                encrypt_secret("7123456789:AAH_demo_vortex_gold_token_555"),
                "whsec_vortex_772",
                "-1002456789012",
                "Vortex XAUUSD Live",
                "",
                1,
                5,
                "allow",
                1,
                "Welcome to Vortex XAUUSD Live, {first_name}. London session starts at 07:00 UTC.",
                "-1008811223344",
                "healthy",
                "Bot admin verified • Webhook active",
                now_str,
                1,
                now_str,
                now_str,
            ),
            (
                "bot-edupro",
                c3_id,
                p4_id,
                "EduProWelcomeBot",
                encrypt_secret("7555112233:AAH_demo_edupro_token_222"),
                "whsec_edu_110",
                "-1002667788990",
                "EduPro Options Bootcamp",
                "",
                0,
                0,
                "allow",
                0,
                "Welcome to EduPro!",
                "",
                "warning",
                "Client plan expired — auto-approval paused",
                now_str,
                0,
                now_str,
                now_str,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO telegram_bots (
                id, client_id, project_id, bot_username, encrypted_token, webhook_secret,
                channel_id, channel_title, channel_logo_url, auto_approve, approval_delay_sec,
                premium_policy, welcome_dm_enabled, welcome_dm_text, alert_chat_id,
                health_status, health_message, last_health_check_at, is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            bots_data,
        )

        # Meta configs
        meta_data = [
            ("meta-apex-alpha", c1_id, p1_id, "104829104829104", encrypt_secret("EAAG_demo_apex_capi_token_88412"), "TEST49102", 1, 1, 1, now_str),
            ("meta-apex-futures", c1_id, p2_id, "104829104829999", encrypt_secret("EAAG_demo_futures_capi_token_11902"), "", 1, 1, 1, now_str),
            ("meta-vortex-gold", c2_id, p3_id, "209184729104821", encrypt_secret("EAAG_demo_vortex_capi_token_33910"), "TEST88120", 1, 1, 1, now_str),
            ("meta-edupro", c3_id, p4_id, "301928374650192", "", "", 1, 0, 0, now_str),
        ]
        conn.executemany(
            """
            INSERT INTO meta_configs (id, client_id, project_id, pixel_id, encrypted_capi_token, test_event_code, track_pageview, track_subscribe, is_active, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            meta_data,
        )

        # Seed realistic 7-day sessions, invite links, members, member events, CAPI events, and alerts
        rng = random.Random(42)
        campaigns = [
            ("meta_ads", "paid_social", "Q4_Crypto_Broad_01", "video_hook_a"),
            ("meta_ads", "paid_social", "Altcoin_Retargeting_7D", "carousel_proof"),
            ("meta_ads", "paid_social", "BTC_Breakout_LAL_2Pct", "ugc_reel_03"),
            ("instagram", "organic", "ig_bio_link", "story_cta"),
            ("google", "cpc", "brand_search_exact", "rsa_v2"),
        ]
        devices = ["mobile", "mobile", "mobile", "desktop", "tablet"]
        browsers = ["Mobile Safari", "Chrome Mobile", "Chrome", "Edge", "Telegram In-App"]
        first_names = ["Alex", "Daniel", "Sofia", "Liam", "Noah", "Maya", "Ethan", "Chloe", "Zane", "Aria", "Victor", "Nadia", "Lucas", "Eva", "Omar", "Kira"]
        last_names = ["K.", "Miller", "Chen", "Patel", "Silva", "Volkov", "Brooks", "Khan", "Weber", "Tan"]

        project_lp_map = [
            (c1_id, p1_id, "lp-apex-main", 95),
            (c1_id, p2_id, "lp-apex-futures", 45),
            (c2_id, p3_id, "lp-vortex-gold", 70),
            (c3_id, p4_id, "lp-edupro-clean", 20),
        ]

        tg_uid_base = 510000000
        for cid, pid, lpid, count in project_lp_map:
            for i in range(count):
                days_ago = rng.randint(0, 6)
                hours_ago = rng.randint(0, 23)
                mins_ago = rng.randint(0, 59)
                created_dt = now - timedelta(days=days_ago, hours=hours_ago, minutes=mins_ago)
                created_s = iso_utc(created_dt)

                src, med, camp, cont = rng.choice(campaigns)
                dev = rng.choice(devices)
                brw = rng.choice(browsers)
                sess_id = f"sess-{pid[-5:]}-{i:03d}"
                clicked = 1 if rng.random() < 0.72 else 0
                click_dt = created_dt + timedelta(seconds=rng.randint(3, 45))
                click_s = iso_utc(click_dt) if clicked else None

                conn.execute(
                    """
                    INSERT INTO sessions (
                        id, client_id, project_id, landing_page_id, fbp, fbc,
                        utm_source, utm_medium, utm_campaign, utm_content, utm_term,
                        device_type, browser, country, ip_address, user_agent,
                        clicked_join, click_at, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, 'US', '198.51.100.24', 'Mozilla/5.0', ?, ?, ?)
                    """,
                    (
                        sess_id,
                        cid,
                        pid,
                        lpid,
                        f"fb.1.{int(created_dt.timestamp())}.{rng.randint(100000,999999)}",
                        f"fb.1.{int(created_dt.timestamp())}.IwAR{i:04d}" if src == "meta_ads" else "",
                        src,
                        med,
                        camp,
                        cont,
                        dev,
                        brw,
                        clicked,
                        click_s,
                        created_s,
                    ),
                )

                if clicked:
                    inv_id = str(uuid.uuid4())
                    link_name = f"s_{sess_id[-10:]}_{i}"
                    conn.execute(
                        """
                        INSERT INTO invite_links (id, client_id, project_id, session_id, link_name, invite_url, used_at, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (inv_id, cid, pid, sess_id, link_name, f"https://t.me/+DemoInvite{i:03d}{pid[-3:]}", click_s, click_s),
                    )

                    # ~74% of clicks send a join request
                    if rng.random() < 0.74:
                        tg_uid_base += 1
                        fname = rng.choice(first_names)
                        lname = rng.choice(last_names)
                        full_name = f"{fname} {lname}"
                        username = f"{fname.lower()}_{tg_uid_base % 1000}"
                        is_prem = 1 if rng.random() < 0.24 else 0
                        req_dt = click_dt + timedelta(seconds=rng.randint(8, 35))
                        req_s = iso_utc(req_dt)

                        roll = rng.random()
                        if roll < 0.08:
                            m_status = "pending"
                            joined_dt = None
                            left_dt = None
                        elif roll < 0.13:
                            m_status = "banned"
                            joined_dt = req_dt + timedelta(seconds=15)
                            left_dt = joined_dt + timedelta(minutes=20)
                        elif roll < 0.30:
                            m_status = "left"
                            joined_dt = req_dt + timedelta(seconds=15)
                            # Vary retention leave times across <1h, 1-24h, 1-7d
                            leave_bucket = rng.random()
                            if leave_bucket < 0.3:
                                left_dt = joined_dt + timedelta(minutes=rng.randint(10, 50))
                            elif leave_bucket < 0.65:
                                left_dt = joined_dt + timedelta(hours=rng.randint(2, 20))
                            else:
                                left_dt = joined_dt + timedelta(days=rng.randint(1, 5))
                            if left_dt > now:
                                left_dt = now - timedelta(minutes=5)
                        else:
                            m_status = "joined"
                            joined_dt = req_dt + timedelta(seconds=15)
                            left_dt = None

                        mem_id = str(uuid.uuid4())
                        joined_s = iso_utc(joined_dt) if joined_dt else None
                        left_s = iso_utc(left_dt) if left_dt else None

                        conn.execute(
                            """
                            INSERT INTO telegram_members (
                                id, client_id, project_id, telegram_user_id, username, full_name,
                                is_premium, current_status, matched_session_id, utm_source, utm_campaign,
                                is_simulated, requested_at, joined_at, left_at, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                            """,
                            (
                                mem_id,
                                cid,
                                pid,
                                tg_uid_base,
                                username,
                                full_name,
                                is_prem,
                                m_status,
                                sess_id,
                                src,
                                camp,
                                req_s,
                                joined_s,
                                left_s,
                                left_s or joined_s or req_s,
                            ),
                        )

                        conn.execute(
                            """
                            INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at)
                            VALUES (?, ?, ?, ?, 'join_requested', ?, ?)
                            """,
                            (str(uuid.uuid4()), cid, pid, mem_id, json.dumps({"utm_campaign": camp, "invite_link": link_name}), req_s),
                        )
                        if joined_s:
                            conn.execute(
                                """
                                INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at)
                                VALUES (?, ?, ?, ?, 'joined', ?, ?)
                                """,
                                (str(uuid.uuid4()), cid, pid, mem_id, json.dumps({"approval_delay_sec": 15}), joined_s),
                            )
                            # CAPI Subscribe event
                            capi_ok = rng.random() > 0.04
                            conn.execute(
                                """
                                INSERT INTO capi_events (id, client_id, project_id, session_id, event_name, event_id, is_test, status, http_status, response_json, created_at)
                                VALUES (?, ?, ?, ?, 'Subscribe', ?, 0, ?, ?, ?, ?)
                                """,
                                (
                                    str(uuid.uuid4()),
                                    cid,
                                    pid,
                                    sess_id,
                                    f"sub_{sess_id}",
                                    "sent" if capi_ok else "failed",
                                    200 if capi_ok else 400,
                                    json.dumps({"events_received": 1} if capi_ok else {"error": "Temporary rate limit"}),
                                    joined_s,
                                ),
                            )
                            if i % 4 == 0:
                                conn.execute(
                                    """
                                    INSERT INTO join_alerts (id, client_id, project_id, member_id, message, utm_campaign, utm_source, is_simulated, created_at)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                                    """,
                                    (
                                        str(uuid.uuid4()),
                                        cid,
                                        pid,
                                        mem_id,
                                        f"New Verified Join: {full_name} (@{username}) via {camp}",
                                        camp,
                                        src,
                                        joined_s,
                                    ),
                                )
                        if left_s:
                            evt = "banned" if m_status == "banned" else "left"
                            conn.execute(
                                """
                                INSERT INTO member_events (id, client_id, project_id, member_id, event_type, details_json, created_at)
                                VALUES (?, ?, ?, ?, ?, '{}', ?)
                                """,
                                (str(uuid.uuid4()), cid, pid, mem_id, evt, left_s),
                            )

        # Sample expiring share link for Apex Crypto
        conn.execute(
            """
            INSERT INTO share_links (id, client_id, project_id, token, label, expires_at, created_at)
            VALUES (?, ?, ?, 'apex-demo-report-2026', 'Apex Q4 Live Campaign Report', ?, ?)
            """,
            (str(uuid.uuid4()), c1_id, None, iso_utc(now + timedelta(days=14)), now_str),
        )
