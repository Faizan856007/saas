from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.db import init_db
from app.routers import admin, analytics, auth, landing_pages, members, meta, telegram
from app.security import BASE_DIR
from app.services.telegram_client import UPLOADS_DIR, resume_pending_approvals

STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)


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
async def no_cache_static_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/") or path.startswith("/r/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response

app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(landing_pages.router)
app.include_router(telegram.router)
app.include_router(meta.router)
app.include_router(analytics.router)
app.include_router(members.router)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")


@app.get("/", response_class=HTMLResponse)
def serve_dashboard():
    index_file = STATIC_DIR / "index.html"
    return FileResponse(index_file)


@app.get("/r/{token}", response_class=HTMLResponse)
def serve_shared_report_page(token: str):
    report_file = STATIC_DIR / "report.html"
    return FileResponse(report_file)
