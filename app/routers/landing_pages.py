import html
import io
import json
import re
import uuid
from pathlib import Path
from typing import Optional

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, field_validator

from app.db import execute, fetch_all, fetch_one, iso_utc
from app.security import get_current_user, resolve_workspace_client_id
from app.services.telegram_client import UPLOADS_DIR, InviteLinkError, create_session_invite_link

router = APIRouter(tags=["Landing Pages"])

LP_UPLOADS_DIR = UPLOADS_DIR / "html"
LP_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

MAX_HTML_BYTES = 2 * 1024 * 1024
COLOR_KEYS = ("bg_color", "card_color", "accent_color", "text_color")
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
# User-written HTML runs in an isolated origin so it can never act as a signed-in dashboard user.
CUSTOM_HTML_CSP = "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-top-navigation allow-modals"


def _clean_config(cfg: dict) -> dict:
    """Force config values into safe types before they are written into HTML, CSS or JS."""
    defaults = _default_config()
    out = dict(cfg)
    for key, default in defaults.items():
        value = out.get(key, default)
        if key in COLOR_KEYS:
            out[key] = value if isinstance(value, str) and HEX_COLOR.fullmatch(value) else default
        elif isinstance(default, str):
            out[key] = value if isinstance(value, str) else default
        elif isinstance(default, list):
            out[key] = [str(v) for v in value][:5] if isinstance(value, list) else default
    return out


def _check_html_size(content: str) -> None:
    if len(content.encode("utf-8")) > MAX_HTML_BYTES:
        raise HTTPException(status_code=413, detail="Custom HTML must be 2 MB or smaller")


class LandingPageCreate(BaseModel):
    project_id: str
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=80)
    mode: str = Field(default="template", pattern="^(template|custom_html)$")
    template_id: int = Field(default=1, ge=1, le=5)
    config: dict = Field(default_factory=dict)
    custom_html: Optional[str] = None
    redirect_seconds: int = Field(default=0, ge=0, le=120)
    show_watermark: bool = True
    custom_watermark: str = ""
    is_active: bool = True


class LandingPageUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    mode: Optional[str] = None
    template_id: Optional[int] = Field(default=None, ge=1, le=5)
    config: Optional[dict] = None
    custom_html: Optional[str] = None
    redirect_seconds: Optional[int] = Field(default=None, ge=0, le=120)
    show_watermark: Optional[bool] = None
    custom_watermark: Optional[str] = None
    is_active: Optional[bool] = None


class SessionTrackRequest(BaseModel):
    landing_page_id: str
    fbp: str = ""
    fbc: str = ""
    utm_source: str = "direct"
    utm_medium: str = ""
    utm_campaign: str = ""
    utm_content: str = ""
    utm_term: str = ""
    device_type: str = "desktop"
    browser: str = "Chrome"


    @field_validator("fbp", "fbc", "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "device_type", "browser")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value[:500]


class JoinClickRequest(BaseModel):
    landing_page_id: str
    session_id: Optional[str] = None


def _sanitize_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", raw.lower().strip()).strip("-")
    return slug or f"page-{uuid.uuid4().hex[:6]}"


def _default_config() -> dict:
    return {
        "badge": "VERIFIED TELEGRAM CHANNEL",
        "headline": "Join Our Exclusive Telegram Community",
        "description": "Get real-time updates, insights, and automated onboarding directly inside Telegram.",
        "cta_text": "Join Telegram Channel",
        "subscribers_label": "10,000+ members",
        "highlights": ["Instant access", "Verified updates", "Zero spam"],
        "bg_color": "#090d16",
        "card_color": "#111827",
        "accent_color": "#6366f1",
        "text_color": "#f8fafc",
        "layout": "centered",
        "logo_url": "",
        "enable_3d": True,
        "glass_mode": True,
        "show_live_pulse": True,
    }


def _tracking_snippet(lp: dict, pixel_id: str, track_pageview: bool, preview: bool) -> str:
    if preview:
        return """
        <script>
        document.addEventListener('click', function(e){
          const btn = e.target.closest('[data-join-btn], a[href*="t.me"]');
          if(btn){ e.preventDefault(); alert('Preview mode: Join button click tracked here on live page.'); }
        });
        </script>
        """
    pixel_js = ""
    if pixel_id and pixel_id.isascii() and pixel_id.isdigit():
        pv = "fbq('track', 'PageView');" if track_pageview else ""
        pixel_js = f"""
        !function(f,b,e,v,n,t,s){{if(f.fbq)return;n=f.fbq=function(){{n.callMethod?
        n.callMethod.apply(n,arguments):n.queue.push(arguments)}};if(!f._fbq)f._fbq=n;
        n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;
        t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}}(window,
        document,'script','https://connect.facebook.net/en_US/fbevents.js');
        fbq('init', '{html.escape(pixel_id)}');
        {pv}
        """

    redirect_sec = int(lp.get("redirect_seconds") or 0)
    return f"""
    <script>
    (function(){{
      {pixel_js}
      const LP_ID = {json.dumps(lp["id"])};
      const REDIRECT_SEC = {redirect_sec};
      let sessionId = null;
      const params = new URLSearchParams(window.location.search);
      function getCookie(name){{
        try {{
          const m = document.cookie.match(new RegExp('(^| )' + name + '=([^;]+)'));
          return m ? decodeURIComponent(m[2]) : '';
        }} catch(_) {{ return ''; }}
      }}
      const fbclid = params.get('fbclid');
      const fbc = getCookie('_fbc') || (fbclid ? ('fb.1.' + Date.now() + '.' + fbclid) : '');
      const fbp = getCookie('_fbp') || '';
      const ua = navigator.userAgent || '';
      const device = /Mobi|Android|iPhone/i.test(ua) ? 'mobile' : (/iPad|Tablet/i.test(ua) ? 'tablet' : 'desktop');
      const browser = ua.includes('Telegram') ? 'Telegram In-App' : (ua.includes('Chrome') ? 'Chrome' : (ua.includes('Safari') ? 'Safari' : 'Other'));

      fetch('/api/track/session', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{
          landing_page_id: LP_ID,
          fbp: fbp,
          fbc: fbc,
          utm_source: params.get('utm_source') || 'direct',
          utm_medium: params.get('utm_medium') || '',
          utm_campaign: params.get('utm_campaign') || '',
          utm_content: params.get('utm_content') || '',
          utm_term: params.get('utm_term') || '',
          device_type: device,
          browser: browser
        }})
      }}).then(r => r.json()).then(d => {{ sessionId = d.session_id; }}).catch(()=>{{}});

      let triggered = false;
      async function triggerJoin(e){{
        if(e) e.preventDefault();
        if(triggered) return;
        triggered = true;
        const ov = document.getElementById('tp-connecting-overlay');
        if(ov) ov.style.display = 'flex';
        if(window.fbq) try {{ fbq('track', 'Lead'); }} catch(_){{}}
        try {{
          const res = await fetch('/api/track/join-click', {{
            method: 'POST',
            headers: {{'Content-Type': 'application/json'}},
            body: JSON.stringify({{ landing_page_id: LP_ID, session_id: sessionId }})
          }});
          const data = await res.json();
          if(!res.ok || !data.invite_url) throw new Error(data.detail || 'Could not create invite link');
          window.location.href = data.invite_url;
          setTimeout(() => {{ triggered = false; if(ov) ov.style.display = 'none'; }}, 6000);
        }} catch(err) {{
          triggered = false;
          if(ov) ov.style.display = 'none';
          alert('Could not open Telegram right now. Please try again in a moment.');
        }}
      }}

      document.addEventListener('click', function(e){{
        const btn = e.target.closest('[data-join-btn], a[href*="t.me"]');
        if(btn) triggerJoin(e);
      }});

      if(REDIRECT_SEC > 0){{
        let left = REDIRECT_SEC;
        const el = document.getElementById('tp-countdown');
        const bar = document.getElementById('tp-countdown-bar');
        const iv = setInterval(() => {{
          left--;
          if(el) el.textContent = left > 0 ? ('Auto-opening Telegram in ' + left + 's...') : 'Opening Telegram...';
          if(bar) bar.style.width = Math.max(0, Math.round((left / REDIRECT_SEC) * 100)) + '%';
          if(left <= 0){{ clearInterval(iv); triggerJoin(); }}
        }}, 1000);
      }}
    }})();
    </script>
    """


def render_landing_page_html(lp: dict, agency: dict, bot: Optional[dict], meta: Optional[dict], preview: bool = False) -> str:
    pixel_id = (meta.get("pixel_id") or "") if (meta and meta.get("is_active")) else ""
    track_pv = bool(meta.get("track_pageview", 1)) if meta else False
    tracker = _tracking_snippet(lp, pixel_id, track_pv, preview)

    watermark_text = ""
    if lp.get("show_watermark"):
        watermark_text = (lp.get("custom_watermark") or "").strip() or (agency.get("footer_watermark") or "")

    if lp.get("mode") == "custom_html" and lp.get("custom_html_path"):
        html_file = LP_UPLOADS_DIR / Path(lp["custom_html_path"]).name
        if html_file.exists():
            raw = html_file.read_text(encoding="utf-8", errors="replace")
            if watermark_text:
                wm_div = f'<div style="text-align:center;padding:12px;font-size:12px;opacity:0.7;font-family:sans-serif;">{html.escape(watermark_text)}</div>'
                raw = raw.replace("</body>", wm_div + "</body>") if "</body>" in raw else raw + wm_div
            return raw.replace("</body>", tracker + "</body>") if "</body>" in raw else raw + tracker

    cfg = _default_config()
    try:
        cfg.update(json.loads(lp.get("config_json") or "{}"))
    except Exception:
        pass
    cfg = _clean_config(cfg)

    tpl = int(lp.get("template_id") or 1)
    bg = html.escape(cfg["bg_color"])
    card = html.escape(cfg["card_color"])
    accent = html.escape(cfg["accent_color"])
    text_c = html.escape(cfg["text_color"])
    enable_3d = cfg.get("enable_3d", True)
    glass_mode = cfg.get("glass_mode", True)
    show_live_pulse = cfg.get("show_live_pulse", True)

    logo_url = cfg.get("logo_url") or (bot.get("channel_logo_url") if bot else "") or ""
    logo_core = (
        f'<img src="{html.escape(logo_url)}" alt="Channel Logo" style="width:82px;height:82px;border-radius:50%;object-fit:cover;border:3px solid {accent};display:block;position:relative;z-index:2;box-shadow:0 12px 30px {accent}55;"/>'
        if logo_url
        else f'<div style="width:80px;height:80px;border-radius:50%;background:linear-gradient(135deg,{accent},#06b6d4);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:26px;position:relative;z-index:2;box-shadow:0 12px 30px {accent}55;">TG</div>'
    )
    logo_html = f'<div class="tp-logo-wrap">{logo_core}<span class="tp-logo-ring" style="border-color:{accent};"></span></div>'

    highlights = cfg.get("highlights") or []
    hl_html = "".join(
        f'<li style="display:flex;align-items:center;gap:10px;padding:7px 0;font-size:14.5px;"><span style="width:20px;height:20px;border-radius:50%;background:{accent}26;color:{accent};display:inline-flex;align-items:center;justify-content:center;font-size:12px;font-weight:800;flex-shrink:0;">&#10003;</span><span>{html.escape(str(item))}</span></li>'
        for item in highlights[:5]
    )

    live_pill_html = (
        f'<div class="tp-live-pill" style="transform:translateZ(20px);"><span class="tp-dot"></span><span>Live Now &bull; Instant Telegram Verification</span></div>'
        if show_live_pulse
        else ""
    )

    redirect_sec = int(lp.get("redirect_seconds") or 0)
    countdown_html = (
        f'<div style="margin-top:14px;transform:translateZ(18px);"><div id="tp-countdown" style="font-size:12.5px;opacity:0.85;font-weight:600;margin-bottom:6px;">Auto-opening Telegram in {redirect_sec}s...</div><div style="height:5px;border-radius:999px;background:{accent}25;overflow:hidden;"><div id="tp-countdown-bar" style="height:100%;width:100%;background:{accent};transition:width 0.9s linear;"></div></div></div>'
        if redirect_sec > 0
        else ""
    )
    wm_html = (
        f'<footer style="position:relative;z-index:2;margin-top:22px;font-size:12px;opacity:0.65;text-align:center;">{html.escape(watermark_text)}</footer>'
        if watermark_text
        else ""
    )

    is_split = (tpl == 2 or cfg.get("layout") == "split")
    is_holo = (tpl == 5)
    card_bg_css = (
        f"linear-gradient(145deg, {card}dd, {bg}ee)" if (is_holo or (glass_mode and tpl != 4)) else card
    )
    card_backdrop = "backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);" if (glass_mode or is_holo) else ""
    card_border = f"1px solid {accent}55" if tpl != 4 else "1px solid #cbd5e1"
    extra_card_style = (
        f"box-shadow: 0 30px 80px -15px {accent}45, inset 0 1px 0 rgba(255,255,255,0.14);"
        if tpl != 4
        else "box-shadow: 0 24px 60px rgba(15,23,42,0.12);"
    )

    cta_btn = f"""
    <button data-join-btn="1" class="tp-cta-btn" style="background:linear-gradient(135deg,{accent},#06b6d4);box-shadow:0 14px 32px {accent}55;transform:translateZ(32px);">
      <span>{html.escape(cfg['cta_text'])}</span>
    </button>
    """

    if is_split:
        body_inner = f"""
        <div data-tilt-card="1" class="tp-card tp-card-split" style="background:{card_bg_css};{card_backdrop}border:{card_border};{extra_card_style}">
          <div class="tp-sheen"></div>
          <div style="position:relative;z-index:2;transform:translateZ(20px);">
            {live_pill_html}
            <span style="display:inline-block;padding:6px 12px;border-radius:999px;background:{accent}24;color:{accent};font-size:11.5px;font-weight:700;letter-spacing:0.06em;margin-bottom:14px;transform:translateZ(24px);">{html.escape(cfg['badge'])}</span>
            <h1 style="font-size:clamp(24px,4vw,34px);line-height:1.15;margin:0 0 14px;font-weight:800;transform:translateZ(26px);">{html.escape(cfg['headline'])}</h1>
            <p style="font-size:15.5px;line-height:1.6;opacity:0.86;margin:0 0 18px;">{html.escape(cfg['description'])}</p>
            <ul style="list-style:none;padding:0;margin:0;">{hl_html}</ul>
          </div>
          <div style="position:relative;z-index:2;background:{bg}b8;border:1px solid {accent}38;border-radius:20px;padding:28px 22px;text-align:center;transform:translateZ(28px);box-shadow:inset 0 1px 0 rgba(255,255,255,0.08);">
            {logo_html}
            <div style="font-size:14px;opacity:0.82;margin-bottom:18px;font-weight:600;">{html.escape(cfg.get('subscribers_label',''))}</div>
            {cta_btn}
            {countdown_html}
          </div>
        </div>
        """
    else:
        badge_radius = "8px" if tpl == 3 else "999px"
        body_inner = f"""
        <div data-tilt-card="1" class="tp-card tp-card-single" style="background:{card_bg_css};{card_backdrop}border:{card_border};{extra_card_style}">
          <div class="tp-sheen"></div>
          <div style="position:relative;z-index:2;transform-style:preserve-3d;">
            <div style="transform:translateZ(36px);">{logo_html}</div>
            {live_pill_html}
            <div style="transform:translateZ(26px);">
              <span style="display:inline-block;padding:6px 14px;border-radius:{badge_radius};background:{accent}24;color:{accent};font-size:11.5px;font-weight:700;letter-spacing:0.06em;margin-bottom:12px;">{html.escape(cfg['badge'])}</span>
            </div>
            <h1 style="font-size:clamp(24px,4vw,30px);line-height:1.18;margin:0 0 12px;font-weight:800;transform:translateZ(24px);">{html.escape(cfg['headline'])}</h1>
            <p style="font-size:15px;line-height:1.6;opacity:0.86;margin:0 0 18px;transform:translateZ(16px);">{html.escape(cfg['description'])}</p>
            <div style="text-align:left;background:{bg}8c;border:1px solid {accent}25;border-radius:16px;padding:12px 16px;margin-bottom:22px;transform:translateZ(18px);">
              <ul style="list-style:none;padding:0;margin:0;">{hl_html}</ul>
            </div>
            {cta_btn}
            <div style="margin-top:12px;font-size:13px;opacity:0.75;transform:translateZ(12px);">{html.escape(cfg.get('subscribers_label',''))}</div>
            {countdown_html}
          </div>
        </div>
        """

    fx_3d_html = ""
    if enable_3d:
        fx_3d_html = f"""
        <canvas id="tp-3d-bg" style="position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:0;"></canvas>
        <script>
        (function(){{
          const c = document.getElementById('tp-3d-bg');
          const ctx = c.getContext('2d');
          let w = 0, h = 0;
          function resize(){{
            const dpr = Math.min(window.devicePixelRatio || 1, 2);
            w = c.clientWidth || window.innerWidth;
            h = c.clientHeight || window.innerHeight;
            c.width = Math.floor(w * dpr);
            c.height = Math.floor(h * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          }}
          resize();
          window.addEventListener('resize', resize);

          const accent = {json.dumps(cfg["accent_color"])};
          let rotX = 0.28, rotY = 0, targetRX = 0.28, targetRY = 0;
          const spherePts = [];
          const golden = Math.PI * (3 - Math.sqrt(5));
          const R = 210;
          for(let i=0;i<64;i++){{
            const y = 1 - (i / 63) * 2;
            const r = Math.sqrt(1 - y*y);
            const th = golden * i;
            spherePts.push({{ x: Math.cos(th)*r*R, y: y*R, z: Math.sin(th)*r*R }});
          }}
          const stars = Array.from({{length: 34}}, () => ({{
            x: (Math.random()-0.5)*1100,
            y: (Math.random()-0.5)*700,
            z: Math.random()*520 + 80,
            vz: (Math.random()*0.9 + 0.35)
          }}));

          function proj(x, y, z, rx, ry){{
            const cy = Math.cos(ry), sy = Math.sin(ry);
            const x1 = x*cy - z*sy, z1 = x*sy + z*cy;
            const cx = Math.cos(rx), sx = Math.sin(rx);
            const y2 = y*cx - z1*sx, z2 = y*sx + z1*cx;
            const fov = 480;
            const d = fov + z2;
            if(d <= 30) return null;
            const s = fov / d;
            return {{ sx: w/2 + x1*s, sy: h/2 + y2*s, z: z2, s }};
          }}

          const card = document.querySelector('[data-tilt-card="1"]');
          if(window.matchMedia('(pointer:fine)').matches){{
            document.addEventListener('mousemove', (e) => {{
              const nx = (e.clientX / (w || 1)) - 0.5;
              const ny = (e.clientY / (h || 1)) - 0.5;
              targetRX = 0.28 + ny * 0.55;
              targetRY += nx * 0.015;
              if(card){{
                const rect = card.getBoundingClientRect();
                const mx = ((e.clientX - rect.left) / (rect.width || 1)) * 100;
                const my = ((e.clientY - rect.top) / (rect.height || 1)) * 100;
                card.style.setProperty('--mx', mx.toFixed(1) + '%');
                card.style.setProperty('--my', my.toFixed(1) + '%');
                card.style.transform = `perspective(1100px) rotateX(${{(-ny*9).toFixed(2)}}deg) rotateY(${{(nx*9).toFixed(2)}}deg)`;
              }}
            }}, {{ passive: true }});
            document.addEventListener('mouseleave', () => {{ if(card) card.style.transform = ''; }});
          }}

          function draw(){{
            ctx.clearRect(0, 0, w, h);
            targetRY += 0.0042;
            rotX += (targetRX - rotX) * 0.06;
            rotY += (targetRY - rotY) * 0.08;

            // Deep 3D floating particles
            stars.forEach(st => {{
              st.z -= st.vz;
              if(st.z < 50) st.z = 600;
              const s = 420 / st.z;
              const px = w/2 + st.x*s, py = h/2 + st.y*s;
              ctx.fillStyle = accent;
              ctx.globalAlpha = Math.min(0.55, s*0.35);
              ctx.beginPath(); ctx.arc(px, py, Math.max(1, s*1.8), 0, Math.PI*2); ctx.fill();
            }});

            // Rotating 3D wireframe sphere
            const pPts = spherePts.map(p => proj(p.x, p.y, p.z, rotX, rotY));
            for(let i=0;i<pPts.length;i++){{
              const a = pPts[i]; if(!a) continue;
              for(let j=i+1;j<pPts.length;j++){{
                const b = pPts[j]; if(!b) continue;
                const d = Math.hypot(a.sx - b.sx, a.sy - b.sy);
                if(d < 92){{
                  ctx.strokeStyle = accent;
                  ctx.globalAlpha = (1 - d/92) * 0.25 * Math.min(a.s, b.s);
                  ctx.lineWidth = 1;
                  ctx.beginPath(); ctx.moveTo(a.sx, a.sy); ctx.lineTo(b.sx, b.sy); ctx.stroke();
                }}
              }}
              ctx.fillStyle = a.z < 0 ? '#06b6d4' : accent;
              ctx.globalAlpha = a.z < 0 ? 0.72 : 0.25;
              ctx.beginPath(); ctx.arc(a.sx, a.sy, Math.max(1.4, a.s*2.6), 0, Math.PI*2); ctx.fill();
            }}

            // Dual 3D orbital rings
            [0.35, -0.5].forEach((tilt, idx) => {{
              ctx.beginPath();
              let started = false;
              const rr = R * (idx === 0 ? 1.25 : 1.38);
              for(let deg=0;deg<=360;deg+=10){{
                const th = deg * Math.PI / 180;
                const ox = rr * Math.cos(th);
                const oy = rr * Math.sin(th) * Math.sin(tilt);
                const oz = rr * Math.sin(th) * Math.cos(tilt);
                const pt = proj(ox, oy, oz, rotX + idx*0.2, rotY * (idx === 0 ? 1.4 : -1.1));
                if(!pt) continue;
                if(!started){{ ctx.moveTo(pt.sx, pt.sy); started = true; }} else ctx.lineTo(pt.sx, pt.sy);
              }}
              ctx.strokeStyle = idx === 0 ? accent : '#06b6d4';
              ctx.globalAlpha = 0.24;
              ctx.lineWidth = 1.3;
              ctx.stroke();
            }});

            ctx.globalAlpha = 1;
            requestAnimationFrame(draw);
          }}
          draw();
        }})();
        </script>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0"/>
  <meta name="theme-color" content="{accent}"/>
  <meta property="og:title" content="{html.escape(cfg['headline'])}"/>
  <meta property="og:description" content="{html.escape(cfg['description'])}"/>
  <link rel="icon" href="data:,"/>
  <title>{html.escape(lp['name'])}</title>
  <style>
    *{{box-sizing:border-box;}}
    body{{margin:0;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:22px 16px;font-family:Inter,-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;background:radial-gradient(circle at top right,{accent}26,transparent 48%),radial-gradient(circle at bottom left,#06b6d422,transparent 46%),{bg};color:{text_c};overflow-x:hidden;}}
    .tp-card{{position:relative;z-index:2;width:100%;border-radius:26px;transition:transform .16s ease-out;transform-style:preserve-3d;overflow:hidden;}}
    .tp-card-single{{max-width:480px;padding:34px 28px;text-align:center;}}
    .tp-card-split{{max-width:880px;padding:36px;display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:28px;align-items:center;}}
    .tp-sheen{{position:absolute;inset:0;pointer-events:none;background:radial-gradient(360px circle at var(--mx,50%) var(--my,30%),rgba(255,255,255,0.14),transparent 60%);z-index:1;}}
    .tp-logo-wrap{{position:relative;width:82px;height:82px;margin:0 auto 14px;display:flex;align-items:center;justify-content:center;}}
    .tp-logo-ring{{position:absolute;inset:-6px;border-radius:50%;border:2px solid;opacity:0.45;animation:tpRing 2.2s infinite;}}
    @keyframes tpRing{{0%{{transform:scale(0.95);opacity:0.65;}}70%{{transform:scale(1.18);opacity:0;}}100%{{transform:scale(1.18);opacity:0;}}}}
    .tp-live-pill{{display:inline-flex;align-items:center;gap:7px;padding:5px 12px;border-radius:999px;background:rgba(16,185,129,0.14);border:1px solid rgba(16,185,129,0.35);color:#10b981;font-size:11.5px;font-weight:700;margin-bottom:12px;}}
    .tp-dot{{width:7px;height:7px;border-radius:50%;background:#10b981;animation:tpRing 1.6s infinite;}}
    .tp-cta-btn{{position:relative;overflow:hidden;width:100%;cursor:pointer;border:none;border-radius:14px;padding:16px 24px;font-size:16px;font-weight:800;color:#ffffff;letter-spacing:0.01em;transition:transform .15s,filter .15s;}}
    .tp-cta-btn::after{{content:'';position:absolute;top:0;left:-100%;width:60%;height:100%;background:linear-gradient(90deg,transparent,rgba(255,255,255,0.32),transparent);animation:tpSweep 3.2s infinite;}}
    @keyframes tpSweep{{0%{{left:-100%;}}45%,100%{{left:140%;}}}}
    .tp-cta-btn:hover{{filter:brightness(1.08);transform:translateZ(32px) translateY(-2px) !important;}}
    #tp-connecting-overlay{{position:fixed;inset:0;background:rgba(4,8,18,0.86);backdrop-filter:blur(8px);z-index:50;display:none;flex-direction:column;align-items:center;justify-content:center;color:#fff;text-align:center;padding:24px;}}
    .tp-spinner{{width:42px;height:42px;border:3px solid rgba(255,255,255,0.2);border-top-color:{accent};border-radius:50%;animation:tpSpin .8s linear infinite;margin-bottom:14px;}}
    @keyframes tpSpin{{to{{transform:rotate(360deg);}}}}
    @media (max-width:520px){{.tp-card-single{{padding:26px 20px;}}.tp-card-split{{padding:24px 18px;}}}}
  </style>
</head>
<body>
  {fx_3d_html}
  {body_inner}
  {wm_html}
  <div id="tp-connecting-overlay"><div class="tp-spinner"></div><div style="font-size:17px;font-weight:700;">Verifying Session &amp; Generating Invite...</div><div style="font-size:13px;opacity:0.75;margin-top:6px;">Redirecting you to Telegram</div></div>
  {tracker}
</body>
</html>"""


@router.get("/api/landing-pages")
def list_landing_pages(
    project_id: Optional[str] = Query(default=None),
    client_id: str = Depends(resolve_workspace_client_id),
):
    params = [client_id]
    extra = ""
    if project_id:
        extra = "AND lp.project_id = ?"
        params.append(project_id)

    rows = fetch_all(
        f"""
        SELECT lp.*, p.name AS project_name,
               (SELECT COUNT(*) FROM sessions s WHERE s.landing_page_id = lp.id) AS total_sessions,
               (SELECT COUNT(*) FROM sessions s WHERE s.landing_page_id = lp.id AND s.clicked_join = 1) AS total_clicks,
               (SELECT COUNT(*) FROM telegram_members m
                JOIN sessions s ON s.id = m.matched_session_id
                WHERE s.landing_page_id = lp.id AND m.current_status = 'joined') AS total_joins
        FROM landing_pages lp
        JOIN projects p ON p.id = lp.project_id
        WHERE lp.client_id = ? {extra}
        ORDER BY lp.created_at DESC
        """,
        params,
    )
    for r in rows:
        try:
            r["config"] = json.loads(r.get("config_json") or "{}")
        except Exception:
            r["config"] = _default_config()
        sess = r["total_sessions"] or 0
        clicks = r["total_clicks"] or 0
        joins = r["total_joins"] or 0
        r["ctr"] = round((clicks / sess) * 100, 1) if sess else 0.0
        r["conversion_rate"] = round((joins / sess) * 100, 1) if sess else 0.0
        if r.get("custom_html_path"):
            p = LP_UPLOADS_DIR / Path(r["custom_html_path"]).name
            if p.exists():
                r["custom_html"] = p.read_text(encoding="utf-8", errors="replace")
    return {"landing_pages": rows}


@router.post("/api/landing-pages")
def create_landing_page(body: LandingPageCreate, client_id: str = Depends(resolve_workspace_client_id)):
    proj = fetch_one("SELECT * FROM projects WHERE id = ? AND client_id = ?", (body.project_id, client_id))
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found in workspace")

    slug = _sanitize_slug(body.slug)
    if fetch_one("SELECT id FROM landing_pages WHERE slug = ?", (slug,)):
        slug = f"{slug}-{uuid.uuid4().hex[:4]}"

    lp_id = f"lp-{uuid.uuid4().hex[:8]}"
    now_s = iso_utc()
    cfg = _default_config()
    cfg.update(body.config or {})
    cfg = _clean_config(cfg)
    if body.custom_html is not None:
        _check_html_size(body.custom_html)

    custom_path = ""
    if body.mode == "custom_html" and body.custom_html is not None:
        fname = f"{lp_id}.html"
        (LP_UPLOADS_DIR / fname).write_text(body.custom_html, encoding="utf-8")
        custom_path = fname

    execute(
        """
        INSERT INTO landing_pages (
            id, client_id, project_id, name, slug, mode, template_id, config_json,
            custom_html_path, redirect_seconds, show_watermark, custom_watermark, is_active, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            lp_id,
            client_id,
            body.project_id,
            body.name.strip(),
            slug,
            body.mode,
            body.template_id,
            json.dumps(cfg),
            custom_path,
            body.redirect_seconds,
            1 if body.show_watermark else 0,
            body.custom_watermark.strip(),
            1 if body.is_active else 0,
            now_s,
            now_s,
        ),
    )
    return {"landing_page": fetch_one("SELECT * FROM landing_pages WHERE id = ?", (lp_id,))}


@router.patch("/api/landing-pages/{lp_id}")
def update_landing_page(lp_id: str, body: LandingPageUpdate, client_id: str = Depends(resolve_workspace_client_id)):
    lp = fetch_one("SELECT * FROM landing_pages WHERE id = ? AND client_id = ?", (lp_id, client_id))
    if not lp:
        raise HTTPException(status_code=404, detail="Landing page not found")

    new_slug = lp["slug"]
    if body.slug and _sanitize_slug(body.slug) != lp["slug"]:
        candidate = _sanitize_slug(body.slug)
        conflict = fetch_one("SELECT id FROM landing_pages WHERE slug = ? AND id != ?", (candidate, lp_id))
        if conflict:
            raise HTTPException(status_code=409, detail="Slug is already in use")
        new_slug = candidate

    cfg = _default_config()
    try:
        cfg.update(json.loads(lp.get("config_json") or "{}"))
    except Exception:
        pass
    if body.config is not None:
        cfg.update(body.config)
    cfg = _clean_config(cfg)
    if body.mode not in (None, "template", "custom_html"):
        raise HTTPException(status_code=400, detail="Mode must be template or custom_html")
    if body.custom_html is not None:
        _check_html_size(body.custom_html)

    custom_path = lp["custom_html_path"]
    if body.custom_html is not None:
        fname = f"{lp_id}.html"
        (LP_UPLOADS_DIR / fname).write_text(body.custom_html, encoding="utf-8")
        custom_path = fname

    execute(
        """
        UPDATE landing_pages
        SET name = ?, slug = ?, mode = ?, template_id = ?, config_json = ?, custom_html_path = ?,
            redirect_seconds = ?, show_watermark = ?, custom_watermark = ?, is_active = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            body.name.strip() if body.name is not None else lp["name"],
            new_slug,
            body.mode or lp["mode"],
            body.template_id or lp["template_id"],
            json.dumps(cfg),
            custom_path,
            body.redirect_seconds if body.redirect_seconds is not None else lp["redirect_seconds"],
            (1 if body.show_watermark else 0) if body.show_watermark is not None else lp["show_watermark"],
            body.custom_watermark.strip() if body.custom_watermark is not None else lp["custom_watermark"],
            (1 if body.is_active else 0) if body.is_active is not None else lp["is_active"],
            iso_utc(),
            lp_id,
        ),
    )
    return {"landing_page": fetch_one("SELECT * FROM landing_pages WHERE id = ?", (lp_id,))}


@router.post("/api/landing-pages/{lp_id}/upload-html")
async def upload_custom_html(
    lp_id: str,
    file: UploadFile = File(...),
    client_id: str = Depends(resolve_workspace_client_id),
):
    lp = fetch_one("SELECT * FROM landing_pages WHERE id = ? AND client_id = ?", (lp_id, client_id))
    if not lp:
        raise HTTPException(status_code=404, detail="Landing page not found")

    content = (await file.read(MAX_HTML_BYTES + 1)).decode("utf-8", errors="replace")
    _check_html_size(content)
    fname = f"{lp_id}.html"
    (LP_UPLOADS_DIR / fname).write_text(content, encoding="utf-8")
    execute(
        "UPDATE landing_pages SET mode = 'custom_html', custom_html_path = ?, updated_at = ? WHERE id = ?",
        (fname, iso_utc(), lp_id),
    )
    return {"ok": True, "filename": fname, "html": content}


@router.post("/api/landing-pages/{lp_id}/duplicate")
def duplicate_landing_page(lp_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    lp = fetch_one("SELECT * FROM landing_pages WHERE id = ? AND client_id = ?", (lp_id, client_id))
    if not lp:
        raise HTTPException(status_code=404, detail="Landing page not found")

    new_id = f"lp-{uuid.uuid4().hex[:8]}"
    new_slug = f"{lp['slug']}-{uuid.uuid4().hex[:4]}"
    now_s = iso_utc()
    new_html_path = ""
    if lp.get("custom_html_path"):
        src = LP_UPLOADS_DIR / Path(lp["custom_html_path"]).name
        if src.exists():
            new_html_path = f"{new_id}.html"
            (LP_UPLOADS_DIR / new_html_path).write_text(src.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")

    execute(
        """
        INSERT INTO landing_pages (
            id, client_id, project_id, name, slug, mode, template_id, config_json,
            custom_html_path, redirect_seconds, show_watermark, custom_watermark, is_active, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_id,
            client_id,
            lp["project_id"],
            f"{lp['name']} (Copy)",
            new_slug,
            lp["mode"],
            lp["template_id"],
            lp["config_json"],
            new_html_path,
            lp["redirect_seconds"],
            lp["show_watermark"],
            lp["custom_watermark"],
            lp["is_active"],
            now_s,
            now_s,
        ),
    )
    return {"landing_page": fetch_one("SELECT * FROM landing_pages WHERE id = ?", (new_id,))}


@router.get("/api/landing-pages/{lp_id}/qr")
def get_landing_page_qr(lp_id: str, request: Request, client_id: str = Depends(resolve_workspace_client_id)):
    lp = fetch_one("SELECT * FROM landing_pages WHERE id = ? AND client_id = ?", (lp_id, client_id))
    if not lp:
        raise HTTPException(status_code=404, detail="Landing page not found")
    target_url = f"{str(request.base_url).rstrip('/')}/lp/{lp['slug']}"
    qr = qrcode.QRCode(border=2, box_size=8)
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return Response(content=buf.getvalue(), media_type="image/svg+xml")


@router.delete("/api/landing-pages/{lp_id}")
def delete_landing_page(lp_id: str, client_id: str = Depends(resolve_workspace_client_id)):
    deleted = execute("DELETE FROM landing_pages WHERE id = ? AND client_id = ?", (lp_id, client_id))
    if not deleted:
        raise HTTPException(status_code=404, detail="Landing page not found")
    return {"ok": True}


@router.get("/lp/{slug}", response_class=HTMLResponse)
def serve_public_landing_page(slug: str, request: Request, preview: int = Query(default=0)):
    lp = fetch_one("SELECT * FROM landing_pages WHERE slug = ?", (slug,))
    if lp and not lp["is_active"]:
        # Only the owning client or an admin may preview a switched-off page.
        allowed = False
        if preview:
            try:
                user = get_current_user(authorization=None, tp_session=request.cookies.get("tp_session"))
                allowed = user["role"] == "admin" or user["client_id"] == lp["client_id"]
            except HTTPException:
                allowed = False
        if not allowed:
            lp = None
    if not lp:
        raise HTTPException(status_code=404, detail="Landing page not found or inactive")
    agency = fetch_one("SELECT * FROM agency_settings WHERE id = 1") or {}
    bot = fetch_one("SELECT * FROM telegram_bots WHERE project_id = ?", (lp["project_id"],))
    meta = fetch_one("SELECT * FROM meta_configs WHERE project_id = ?", (lp["project_id"],))
    headers = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
    if lp["mode"] == "custom_html":
        headers["Content-Security-Policy"] = CUSTOM_HTML_CSP
    return HTMLResponse(render_landing_page_html(lp, agency, bot, meta, preview=bool(preview)), headers=headers)


@router.post("/api/track/session")
def track_session(body: SessionTrackRequest, request: Request):
    lp = fetch_one("SELECT * FROM landing_pages WHERE id = ?", (body.landing_page_id,))
    if not lp:
        raise HTTPException(status_code=404, detail="Landing page not found")
    sess_id = f"sess-{uuid.uuid4().hex[:12]}"
    ip = request.client.host if request.client else "127.0.0.1"
    ua = request.headers.get("user-agent", "")
    execute(
        """
        INSERT INTO sessions (
            id, client_id, project_id, landing_page_id, fbp, fbc,
            utm_source, utm_medium, utm_campaign, utm_content, utm_term,
            device_type, browser, ip_address, user_agent, clicked_join, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            sess_id,
            lp["client_id"],
            lp["project_id"],
            lp["id"],
            body.fbp,
            body.fbc,
            body.utm_source or "direct",
            body.utm_medium,
            body.utm_campaign,
            body.utm_content,
            body.utm_term,
            body.device_type,
            body.browser,
            ip,
            ua,
            iso_utc(),
        ),
    )
    return {"session_id": sess_id}


@router.post("/api/track/join-click")
async def track_join_click(body: JoinClickRequest):
    lp = fetch_one("SELECT * FROM landing_pages WHERE id = ?", (body.landing_page_id,))
    if not lp or not lp["is_active"]:
        raise HTTPException(status_code=404, detail="Landing page not found")

    sess_id = None
    if body.session_id:
        row = fetch_one("SELECT id FROM sessions WHERE id = ? AND landing_page_id = ?", (body.session_id, lp["id"]))
        sess_id = row["id"] if row else None
    if not sess_id:
        sess_id = f"sess-{uuid.uuid4().hex[:12]}"
        execute(
            "INSERT INTO sessions (id, client_id, project_id, landing_page_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (sess_id, lp["client_id"], lp["project_id"], lp["id"], iso_utc()),
        )
    execute("UPDATE sessions SET clicked_join = 1, click_at = ? WHERE id = ?", (iso_utc(), sess_id))

    try:
        invite_url = await create_session_invite_link(lp["project_id"], sess_id)
    except InviteLinkError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"invite_url": invite_url, "session_id": sess_id}
