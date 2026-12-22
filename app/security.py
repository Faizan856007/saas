import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional

from fastapi import Cookie, Depends, Header, HTTPException, Query, status

from app.config import BASE_DIR, DATA_DIR

DATA_DIR.mkdir(parents=True, exist_ok=True)
SECRET_KEY_PATH = DATA_DIR / ".secret_key"


def _load_or_create_secret() -> bytes:
    env_secret = os.environ.get("APP_SECRET_KEY")
    if env_secret:
        return env_secret.encode("utf-8")
    if SECRET_KEY_PATH.exists():
        return SECRET_KEY_PATH.read_bytes().strip()
    key = secrets.token_hex(32).encode("utf-8")
    SECRET_KEY_PATH.write_bytes(key)
    SECRET_KEY_PATH.chmod(0o600)
    return key


SECRET_KEY = _load_or_create_secret()
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256$120000${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iterations_s, salt, digest_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            int(iterations_s),
        )
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def password_version(password_hash: str) -> str:
    """Changes whenever the password changes, which invalidates older sessions."""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


def create_session_token(user_id: str, role: str, client_id: Optional[str], password_hash: str) -> str:
    payload = {
        "pv": password_version(password_hash),
        "uid": user_id,
        "role": role,
        "cid": client_id,
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    body = _b64_encode(raw)
    sig = hmac.new(SECRET_KEY, body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64_encode(sig)}"


def decode_session_token(token: str) -> Optional[dict]:
    try:
        body, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(SECRET_KEY, body.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64_decode(sig_b64), expected_sig):
            return None
        payload = json.loads(_b64_decode(body).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _keystream(nonce: bytes, length: int) -> bytes:
    blocks = []
    counter = 0
    while sum(len(b) for b in blocks) < length:
        blocks.append(
            hmac.new(SECRET_KEY, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        )
        counter += 1
    return b"".join(blocks)[:length]


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    nonce = secrets.token_bytes(16)
    pt_bytes = plaintext.encode("utf-8")
    ks = _keystream(nonce, len(pt_bytes))
    ct = bytes(a ^ b for a, b in zip(pt_bytes, ks))
    mac = hmac.new(SECRET_KEY, nonce + ct, hashlib.sha256).digest()
    return "enc1:" + _b64_encode(nonce + mac + ct)


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    if not ciphertext.startswith("enc1:"):
        return ciphertext
    blob = _b64_decode(ciphertext[5:])
    nonce, mac, ct = blob[:16], blob[16:48], blob[48:]
    expected_mac = hmac.new(SECRET_KEY, nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("Secret integrity check failed")
    ks = _keystream(nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")


def mask_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    if len(plaintext) <= 10:
        return "*" * len(plaintext)
    return f"{plaintext[:6]}...{plaintext[-4:]}"


def generate_credentials_password(length: int = 12) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def get_current_user(
    authorization: Optional[str] = Header(default=None),
    tp_session: Optional[str] = Cookie(default=None),
) -> dict:
    from app.db import fetch_one

    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif tp_session:
        token = tp_session

    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    payload = decode_session_token(token)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session")

    user = fetch_one(
        """
        SELECT u.id, u.password_hash, u.email, u.full_name, u.role, u.client_id, u.theme, u.is_active,
               c.company_name, c.category, c.plan_tier, c.plan_expires_at, c.status AS client_status
        FROM users u
        LEFT JOIN clients c ON c.id = u.client_id
        WHERE u.id = ?
        """,
        (payload["uid"],),
    )
    if not user or not user["is_active"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account disabled")
    if payload.get("pv") != password_version(user.pop("password_hash")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired, please sign in again")
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")
    return user


def resolve_workspace_client_id(
    user: dict = Depends(get_current_user),
    x_workspace_client_id: Optional[str] = Header(default=None),
    client_id: Optional[str] = Query(default=None),
) -> str:
    """Enforce tenant isolation for clients; allow admins to inspect/manage any client workspace."""
    requested = x_workspace_client_id or client_id
    if user["role"] == "admin":
        from app.db import fetch_one

        if requested:
            if not fetch_one("SELECT id FROM clients WHERE id = ?", (requested,)):
                raise HTTPException(status_code=404, detail="Client workspace not found")
            return requested

        first_client = fetch_one("SELECT id FROM clients ORDER BY created_at ASC LIMIT 1")
        if not first_client:
            raise HTTPException(status_code=404, detail="No client workspaces exist yet")
        return first_client["id"]

    if not user["client_id"]:
        raise HTTPException(status_code=403, detail="No workspace assigned")
    if requested and requested != user["client_id"]:
        raise HTTPException(status_code=403, detail="Cross-workspace access denied")
    return user["client_id"]
