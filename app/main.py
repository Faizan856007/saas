from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import STATIC_DIR
from app.db import init_db
from app.routers import admin, analytics, auth, landing_pages, members, meta, telegram
from app.services.telegram_client import UPLOADS_DIR, resume_pending_approvals

LOGOS_DIR = UPLOADS_DIR / "logos"
LOGOS_DIR.mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    await resume_pending_approvals()
    yield


app = FastAPI(
    title="TelePulse Agency OS — Telegram Automation & Meta CAPI Platform",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def response_headers_middleware(request: Request, call_next):
    path = request.url.path
    # Visitor tracking must also work from sandboxed custom landing pages (no cookies involved).
    is_tracking = path.startswith("/api/track/")
    if is_tracking and request.method == "OPTIONS":
        response = Response(status_code=204)
    else:
        response = await call_next(request)
    if is_tracking:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    if path == "/" or path.startswith("/static/") or path.startswith("/r/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if not path.startswith("/lp/"):
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(landing_pages.router)
app.include_router(telegram.router)
app.include_router(meta.router)
app.include_router(analytics.router)
app.include_router(members.router)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
# Only logos are public files. Custom HTML is served solely through /lp/ with its sandbox header.
app.mount("/uploads/logos", StaticFiles(directory=str(LOGOS_DIR)), name="logos")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def serve_dashboard():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/r/{token}", response_class=HTMLResponse)
def serve_shared_report_page(token: str):
    return FileResponse(STATIC_DIR / "report.html")
