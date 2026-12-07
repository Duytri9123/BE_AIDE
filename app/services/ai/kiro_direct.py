"""
Kiro AI — AWS SSO OIDC integration helper.

Kiro IDE lưu credentials tại ~/.aws/sso/cache/kiro-auth-token.json:
{
  "accessToken":  "aoaA...",   -- token dùng để gọi API (Bearer)
  "refreshToken": "aorA...",   -- token để gia hạn khi hết hạn
  "profileArn":   "arn:aws:codewhisperer:us-east-1:...",
  "expiresAt":    "2026-12-07T09:56:51.778Z",
  "authMethod":   "social",
  "provider":     "Google"
}

API endpoint: https://proxy.kiro.ai/v1  (OpenAI-compatible)
Auth: Bearer <accessToken>

Risk notice: Kiro dùng OAuth subscription session, không phải API chính thức.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

KIRO_PROXY_BASE_URL = "https://proxy.kiro.ai/v1"

# Endpoint gia hạn token AWS SSO OIDC của Kiro
KIRO_TOKEN_URL = "https://prod.us-east-1.auth.desktop.kiro.dev/oauth2/token"
KIRO_CLIENT_ID = "7k35qkfd7kvnd3i0s3jm2cst8q"

# User-Agent mô phỏng Kiro IDE
KIRO_USER_AGENT = "kiro/1.0 (linux; x64) kiro/1.0.0"

# In-memory cache: refresh_token -> (access_token, expire_ts)
_KIRO_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


# ---------------------------------------------------------------------------
# Helpers nhận diện loại token
# ---------------------------------------------------------------------------

def is_kiro_endpoint(url: str) -> bool:
    try:
        parsed = urlparse(url or "")
        return "proxy.kiro.ai" in (parsed.hostname or "")
    except Exception:
        return False


def is_kiro_access_token(raw: str) -> bool:
    """accessToken Kiro bắt đầu bằng 'aoaA' (AWS SSO OIDC format)."""
    return (raw or "").strip().startswith("aoaA")


def is_kiro_refresh_token(raw: str) -> bool:
    """refreshToken Kiro bắt đầu bằng 'aorA' (AWS SSO OIDC format)."""
    return (raw or "").strip().startswith("aorA")


def normalize_kiro_model(model: str) -> str:
    """Bỏ prefix 'kr/' trước khi gửi tới proxy."""
    clean = (model or "").strip()
    if clean.startswith("kr/"):
        return clean[3:].strip()
    return clean


# ---------------------------------------------------------------------------
# Phân tích JSON credentials từ Kiro IDE
# ---------------------------------------------------------------------------

def parse_kiro_credentials_json(raw_json: str) -> dict[str, str]:
    """
    Phân tích JSON credentials từ ~/.aws/sso/cache/kiro-auth-token.json
    hoặc từ dán tay. Trả về dict với các key chuẩn hóa.
    """
    try:
        data = json.loads(raw_json.strip())
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON không hợp lệ: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError("JSON phải là object.")

    access = str(data.get("accessToken") or "").strip()
    refresh = str(data.get("refreshToken") or "").strip()
    profile_arn = str(data.get("profileArn") or "").strip()
    expires_at = str(data.get("expiresAt") or "").strip()

    if not access and not refresh:
        raise ValueError("JSON thiếu accessToken và refreshToken.")

    return {
        "access_token": access,
        "refresh_token": refresh,
        "profile_arn": profile_arn,
        "expires_at": expires_at,
    }


# ---------------------------------------------------------------------------
# Gia hạn token AWS SSO OIDC
# ---------------------------------------------------------------------------

async def refresh_kiro_access_token(refresh_token: str) -> dict[str, Any] | None:
    """
    Dùng refreshToken AWS SSO OIDC để lấy accessToken mới.
    Cache kết quả trong RAM (buffer 5 phút trước hạn).
    """
    clean = (refresh_token or "").strip()
    if not clean:
        return None

    now = time.time()
    cached = _KIRO_TOKEN_CACHE.get(clean)
    if cached and now < cached[1]:
        return {"access_token": cached[0]}

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                KIRO_TOKEN_URL,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                    "User-Agent": KIRO_USER_AGENT,
                },
                data={
                    "grant_type": "refresh_token",
                    "client_id": KIRO_CLIENT_ID,
                    "refresh_token": clean,
                },
            )
    except httpx.HTTPError as exc:
        logger.warning("[Kiro] Lỗi kết nối khi refresh token: %s", exc)
        return None

    if not resp.is_success:
        logger.warning("[Kiro] Refresh token HTTP %s: %s", resp.status_code, resp.text[:200])
        return None

    try:
        data = resp.json()
    except Exception:
        return None

    new_access = data.get("access_token") or data.get("id_token")
    if not new_access:
        return None

    expires_in = int(data.get("expires_in") or 3600)
    exp_ts = now + expires_in - 300  # buffer 5 phút
    _KIRO_TOKEN_CACHE[clean] = (new_access, exp_ts)

    new_refresh = data.get("refresh_token") or clean
    if new_refresh != clean:
        # AWS OIDC có thể cấp refresh token mới
        _KIRO_TOKEN_CACHE[new_refresh] = (new_access, exp_ts)

    return {
        "access_token": new_access,
        "refresh_token": new_refresh,
        "expires_in": expires_in,
    }


# ---------------------------------------------------------------------------
# Lấy token hiện hành (access hoặc tự refresh)
# ---------------------------------------------------------------------------

async def get_kiro_active_token(raw_key: str, quotas: dict | None = None) -> str:
    """
    Trả về accessToken hợp lệ để gọi Kiro proxy.
    
    - raw_key là accessToken (aoaA...): dùng trực tiếp
    - raw_key là refreshToken (aorA...): tự refresh
    - quotas chứa 'kiro_refresh_token': ưu tiên refresh qua quotas
    """
    clean = (raw_key or "").strip()

    # Thử lấy refresh_token từ quotas trước
    refresh_from_quotas = ""
    if isinstance(quotas, dict):
        refresh_from_quotas = str(quotas.get("kiro_refresh_token") or "").strip()
        expires_at_str = str(quotas.get("kiro_expires_at") or "").strip()

        # Kiểm tra xem accessToken trong quotas còn hạn không
        if expires_at_str:
            try:
                exp_dt = datetime.fromisoformat(expires_at_str.replace("Z", "+00:00"))
                if datetime.now(timezone.utc) < exp_dt:
                    # accessToken còn hạn, dùng raw_key trực tiếp
                    return clean
            except (ValueError, TypeError):
                pass

    # Nếu raw_key là refreshToken, refresh ngay
    if is_kiro_refresh_token(clean):
        result = await refresh_kiro_access_token(clean)
        if result and result.get("access_token"):
            return result["access_token"]
        logger.warning("[Kiro] Không thể refresh qua raw_key, dùng raw key.")
        return clean

    # Nếu có refresh_token trong quotas, dùng để refresh
    if refresh_from_quotas and is_kiro_refresh_token(refresh_from_quotas):
        result = await refresh_kiro_access_token(refresh_from_quotas)
        if result and result.get("access_token"):
            return result["access_token"]

    # Fallback: dùng raw_key (có thể là accessToken còn hạn)
    return clean


# ---------------------------------------------------------------------------
# Build headers
# ---------------------------------------------------------------------------

def build_kiro_headers(access_token: str, profile_arn: str = "") -> dict[str, str]:
    """Headers chuẩn để gọi Kiro proxy."""
    token = access_token.strip()
    auth_value = token if token.lower().startswith("bearer ") else f"Bearer {token}"
    headers = {
        "Authorization": auth_value,
        "Content-Type": "application/json",
        "User-Agent": KIRO_USER_AGENT,
    }
    if profile_arn:
        headers["x-amzn-codewhisperer-profile-arn"] = profile_arn
    return headers


# ---------------------------------------------------------------------------
# Kiểm tra xem connection có phải Kiro qua quotas không
# ---------------------------------------------------------------------------

def is_kiro_connection(connection: Any) -> bool:
    """True nếu connection có kiro_refresh_token trong quotas."""
    return (
        isinstance(getattr(connection, "quotas", None), dict)
        and bool(connection.quotas.get("kiro_refresh_token"))
    )
