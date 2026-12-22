"""Start TelePulse: python run.py"""
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)

if not (ROOT / ".env").exists():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    # A first local run starts in demo mode so there is something to look at.
    (ROOT / ".env").write_text(text.replace("SEED_DEMO_DATA=false", "SEED_DEMO_DATA=true"), encoding="utf-8")
    print("Created .env in DEMO mode. See README.md before putting this on a server.")

import uvicorn  # noqa: E402

from app import config  # noqa: E402,F401  (loads .env)

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("HOST") or "127.0.0.1",
        port=int(os.environ.get("PORT") or 8000),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS") or "127.0.0.1",
    )
