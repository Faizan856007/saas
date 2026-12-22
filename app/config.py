"""Runtime settings. Values come from environment variables (or a local .env file)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    return default if not raw else raw in ("1", "true", "yes", "on")


DATA_DIR = Path(os.environ.get("DATA_DIR") or BASE_DIR / "data")
UPLOADS_DIR = Path(os.environ.get("UPLOADS_DIR") or BASE_DIR / "uploads")
STATIC_DIR = BASE_DIR / "static"

PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
SEED_DEMO_DATA = env_bool("SEED_DEMO_DATA", False)
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower() or "admin@telepulse.agency"
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
COOKIE_SECURE = env_bool("COOKIE_SECURE", PUBLIC_BASE_URL.startswith("https://"))
META_GRAPH_VERSION = os.environ.get("META_GRAPH_VERSION", "").strip() or "v26.0"
