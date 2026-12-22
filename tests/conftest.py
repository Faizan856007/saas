import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="telepulse-test-"))
os.environ.update(
    DATA_DIR=str(_tmp / "data"),
    UPLOADS_DIR=str(_tmp / "uploads"),
    SEED_DEMO_DATA="true",
    PUBLIC_BASE_URL="",
    COOKIE_SECURE="false",
    APP_SECRET_KEY="test-secret",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app.main import app


def _login(c, email, password):
    assert c.post("/api/auth/login", json={"email": email, "password": password}).status_code == 200
    return c


@pytest.fixture(scope="session")
def anon():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def admin(anon):
    return _login(TestClient(app), "admin@telepulse.agency", "Admin@12345")


@pytest.fixture()
def client_user(anon):
    return _login(TestClient(app), "client@apexcrypto.io", "Client@12345")
