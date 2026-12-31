"""Configuration and internal signed identity tickets."""

from __future__ import annotations

import os
import secrets
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jwt
from dotenv import load_dotenv

if TYPE_CHECKING:
    from backend.school_accounts import SchoolAccount

BASE_DIR = Path(__file__).resolve().parent.parent
# Keep explicit launcher switches even when a local .env selects another profile.
_demo_env = {k: os.environ[k] for k in ("MCP_SCHOOL_DEMO", "MCP_CLICKHOUSE_DEMO") if k in os.environ}
load_dotenv(BASE_DIR / ".env", override=True)
os.environ.update(_demo_env)

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

POSTGRES_OLTP_URL: str = os.getenv("POSTGRES_OLTP_URL", "").strip()


def clickhouse_demo() -> bool:
    """Local school demos default to ClickHouse. Only an explicit zero opts out."""
    mode = os.getenv("MCP_CLICKHOUSE_DEMO")
    return mode == "1" or (mode != "0" and os.getenv("MCP_SCHOOL_DEMO") == "1")


def require_postgres_url() -> str:
    if clickhouse_demo():
        raise RuntimeError("The demo only supports ClickHouse.")
    if not POSTGRES_OLTP_URL:
        raise RuntimeError("Set POSTGRES_OLTP_URL before connecting to PostgreSQL.")
    return POSTGRES_OLTP_URL


DEFAULT_SCHOOL_ID: int = int(os.getenv("SCHOOL_ID", "101"))
DEFAULT_SCHOOL_YEAR_ID: int = int(os.getenv("SCHOOL_YEAR_ID", "2026"))
DEFAULT_ACTIVE_TERM_ID: int = 1

# Real ClickHouse 25.8+ 3-Principal Configuration
CLICKHOUSE_HOST: str = os.getenv("CLICKHOUSE_HOST", "127.0.0.1")
CLICKHOUSE_PORT: int = int(os.getenv("CLICKHOUSE_PORT", "8123"))

CLICKHOUSE_OWNER_USER: str = os.getenv("CLICKHOUSE_OWNER_USER", "ai_owner")
CLICKHOUSE_OWNER_PASSWORD: str = os.getenv("CLICKHOUSE_OWNER_PASSWORD", "")

CLICKHOUSE_AUTH_READER_USER: str = os.getenv("CLICKHOUSE_AUTH_READER_USER", "mcp_auth_reader")
CLICKHOUSE_AUTH_READER_PASSWORD: str = os.getenv("CLICKHOUSE_AUTH_READER_PASSWORD", "")

CLICKHOUSE_QUERY_RUNNER_USER: str = os.getenv("CLICKHOUSE_QUERY_RUNNER_USER", "mcp_query_runner")
CLICKHOUSE_QUERY_RUNNER_PASSWORD: str = os.getenv("CLICKHOUSE_QUERY_RUNNER_PASSWORD", "")

CHAT_SQLITE_PATH: Path = DATA_DIR / "chat_history_v5.sqlite"

# JWT Signing Key (Sao Khuê Edu Group SSO / JWKS simulation)
JWT_SECRET: str = os.getenv("JWT_SECRET", secrets.token_urlsafe(48))
JWT_ALGORITHM: str = "HS256"
JWT_ISSUER: str = "https://id.saokhue.edu.vn"
JWT_AUDIENCE: str = "saokhue-academic-portal"
JWT_KID: str = "ske-jwks-2026-01"

DEFAULT_LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "kingofapi")
DEFAULT_GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
DEFAULT_OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
DEFAULT_OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "")
DEFAULT_LLM_MODEL: str = os.getenv("LLM_MODEL", "claude-haiku-5-5")
# Gemini only: models to use, in this order, while LLM_MODEL is out of quota or busy.
LLM_FALLBACK_MODELS: tuple[str, ...] = tuple(filter(None, map(str.strip, os.getenv("LLM_FALLBACK_MODELS", "").split(","))))

# Empty delegates effort to the selected provider. Set explicitly only for supported models.
KINGOFAPI_REASONING_EFFORT = os.getenv("KINGOFAPI_REASONING_EFFORT", "").strip()
KINGOFAPI_DEFAULT_BASE_URL: str = "https://kingofapi.store/v1"
KINGOFAPI_VN_BASE_URL: str = "https://api.kingofapi.store/v1"
KINGOFAPI_DEFAULT_MODEL: str = "claude-haiku-5-5"
ANTHROPIC_DEFAULT_BASE_URL: str = "https://api.anthropic.com"
ANTHROPIC_DEFAULT_MODEL: str = "claude-haiku-5-5"


# An opaque server-generated browser session is shared by its signed MCP calls.
SCHOOL_SESSION: ContextVar[str | None] = ContextVar('school_session', default=None)


def mint_app_jwt(persona: SchoolAccount, ttl_seconds: int = 300) -> str:
    """Sign identity and memberships only. ClickHouse owns the grants."""
    now = int(time.time())
    payload = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": persona.sso_subject,
        "is_active": persona.is_active,
        "uid": persona.user_id,
        "username": persona.username,
        "school_id": persona.school_id,
        "school_year_id": persona.school_year_id,
        "memberships": [{"school_id": s, "account_id": u} for s, u in persona.memberships],
        "sid": SCHOOL_SESSION.get() or secrets.token_urlsafe(24),
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(
        payload,
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
        headers={"kid": JWT_KID, "typ": "JWT"},
    )


def verify_app_jwt(token: str, strict_tenant_header: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Verify JWT signature, issuer, audience, expiry, and `x-strict-tenant` header match
    against the user's primary `school_id` or multi-campus `memberships`.
    """
    if not token:
        raise ValueError("Thiếu Bearer JWT trong HTTP Header Authorization.")
    try:
        header = jwt.get_unverified_header(token)
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["iat", "exp", "sub", "uid", "school_id", "school_year_id", "memberships"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("JWT đã hết hạn (ExpiredSignatureError).") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError(f"Chữ ký JWT không hợp lệ ({exc}).") from exc

    if strict_tenant_header is None or str(strict_tenant_header).strip() == "":
        raise ValueError("Thiếu HTTP Header bắt buộc `x-strict-tenant`.")

    raw_tenants = [t.strip() for t in str(strict_tenant_header).split(",") if t.strip()]
    try:
        requested_school_ids = [int(t) for t in raw_tenants]
    except ValueError as exc:
        raise ValueError("Header `x-strict-tenant` phải là mã cơ sở trường (số nguyên).") from exc

    memberships = payload["memberships"]
    def valid_id(value):
        return type(value) is int and value > 0

    if (not requested_school_ids or not isinstance(memberships, list)
            or not all(valid_id(payload[k]) for k in ("school_id", "school_year_id", "uid"))
            or not all(isinstance(m, dict) and valid_id(m.get("school_id"))
                       and valid_id(m.get("account_id")) for m in memberships)
            or (payload["school_id"], payload["uid"]) not in {
                (m["school_id"], m["account_id"]) for m in memberships}):
        raise ValueError("Định danh hoặc danh sách cơ sở không hợp lệ.")
    allowed_schools = {m["school_id"] for m in memberships}

    for req_sid in requested_school_ids:
        if req_sid not in allowed_schools:
            raise ValueError(
                f"Xung đột Multi-Tenant: x-strict-tenant={req_sid} không nằm trong danh sách cơ sở được cấp của JWT ({sorted(allowed_schools)})!"
            )

    payload["_verified_requested_schools"] = requested_school_ids
    return header, payload


def generate_spotlight_nonce() -> str:
    """128-bit CSPRNG hex nonce (16 bytes -> 32 hex chars, shortened to 128-bit 16-hex prefix for clean logs)."""
    return secrets.token_hex(8)
