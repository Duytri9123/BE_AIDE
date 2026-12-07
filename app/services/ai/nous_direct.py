"""Nous Research Portal OAuth Device Flow, Agent-Key refresh, attribution tags, and model discovery."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

NOUS_INFERENCE_BASE_URL = "https://inference-api.nousresearch.com/v1"
NOUS_PORTAL_BASE_URL = "https://portal.nousresearch.com"
NOUS_DEVICE_CODE_URL = f"{NOUS_PORTAL_BASE_URL}/api/oauth/device/code"
NOUS_TOKEN_URL = f"{NOUS_PORTAL_BASE_URL}/api/oauth/token"
NOUS_AGENT_KEY_URL = f"{NOUS_PORTAL_BASE_URL}/api/oauth/agent-key"
NOUS_CLIENT_ID = "hermes-cli"
NOUS_SCOPE = "inference:invoke inference:mint_agent_key"
NOUS_ATTRIBUTION_TAGS = ("product=elquote", "client=elquote", "user=elquote")

NOUS_DEFAULT_MODELS: list[tuple[str, str]] = [
    ("upstage/solar-mini-4-5:free", "Upstage: Solar Mini 4.5 (Free)"),
    ("upstage/solar-mini4:free", "Upstage: Solar Mini 4 (Free)"),
]

# In-memory cache: refresh_token -> (active_bearer_key, expire_ts, updated_quotas_dict)
_NOUS_CACHE: dict[str, tuple[str, float, dict[str, Any]]] = {}


def normalize_nous_model(model: str) -> str:
    clean = (model or "").strip()
    if clean.startswith("nous/"):
        return clean[5:].strip()
    return clean


def is_nous_endpoint(url: str) -> bool:
    try:
        parsed = urlparse(url or "")
        return parsed.scheme == "https" and parsed.hostname == "inference-api.nousresearch.com"
    except Exception:
        return False


def apply_nous_attribution(payload: dict[str, Any], target_url: str) -> dict[str, Any]:
    """Attach attribution tags to avoid HTTP 400 missing user tag on Nous inference API."""
    if not is_nous_endpoint(target_url):
        return payload
    existing = payload.get("tags")
    if existing is not None and not isinstance(existing, list):
        return payload
    tags = [t for t in (existing or []) if isinstance(t, str)]
    for default_tag in NOUS_ATTRIBUTION_TAGS:
        prefix = default_tag.split("=", 1)[0] + "="
        has_tag = any(t.startswith(prefix) and t[len(prefix):].strip() for t in tags)
        if not has_tag:
            tags = [t for t in tags if not t.startswith(prefix)]
            tags.append(default_tag)
    updated = dict(payload)
    updated["tags"] = list(dict.fromkeys(tags))
    return updated


def _parse_expiry_ts(value: Any) -> float | None:
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


async def request_nous_device_code() -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                NOUS_DEVICE_CODE_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                data={"client_id": NOUS_CLIENT_ID, "scope": NOUS_SCOPE},
            )
            if not resp.is_success:
                raise ValueError(f"Nous device code lỗi HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
    except httpx.HTTPError as exc:
        raise ValueError(f"Không kết nối được Nous Portal ({type(exc).__name__}).") from exc
    return {
        "device_code": data.get("device_code", ""),
        "user_code": data.get("user_code", ""),
        "verification_uri": data.get("verification_uri") or f"{NOUS_PORTAL_BASE_URL}/manage-subscription",
        "verification_uri_complete": data.get("verification_uri_complete") or data.get("verification_uri") or f"{NOUS_PORTAL_BASE_URL}/manage-subscription",
        "expires_in": int(data.get("expires_in") or 600),
        "interval": int(data.get("interval") or 5),
    }


async def mint_nous_agent_key(access_token: str) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                NOUS_AGENT_KEY_URL,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Authorization": f"Bearer {access_token}",
                },
                json={"min_ttl_seconds": 7200},
            )
            if not resp.is_success:
                logger.warning("[Nous] Mint agent key trả về HTTP %s: %s", resp.status_code, resp.text[:200])
                return {}
            data = resp.json()
            return {
                "agent_key": data.get("api_key") or None,
                "agent_key_id": data.get("key_id") or None,
                "agent_key_expires_at": data.get("expires_at") or None,
            }
    except Exception as exc:
        logger.warning("[Nous] Lỗi mint agent key: %s", exc)
        return {}


async def poll_nous_device_token(device_code: str) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                NOUS_TOKEN_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "client_id": NOUS_CLIENT_ID,
                    "device_code": device_code.strip(),
                },
            )
    except httpx.HTTPError as exc:
        logger.warning("[Nous] Lỗi kết nối khi kiểm tra device_code: %s", exc)
        return {"status": "pending", "error": "network_retry", "interval": 5}
    try:
        data = resp.json()
    except Exception:
        data = {"error": "invalid_response", "error_description": resp.text[:200]}

    err = data.get("error")
    if err in {"authorization_pending", "slow_down"}:
        return {"status": "pending", "error": err, "interval": 7 if err == "slow_down" else 5}
    if not resp.is_success or not data.get("access_token"):
        return {
            "status": "error",
            "error": err or f"http_{resp.status_code}",
            "detail": data.get("error_description") or data.get("message") or "Xác thực Nous OAuth thất bại.",
        }

    access_token = data["access_token"]
    refresh_token = data.get("refresh_token") or ""
    expires_in = int(data.get("expires_in") or 3600)
    minted = await mint_nous_agent_key(access_token)
    active_key = minted.get("agent_key") or access_token
    now = time.time()
    return {
        "status": "authorized",
        "api_key": active_key,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": expires_in,
        "expires_at": datetime.fromtimestamp(now + expires_in, tz=timezone.utc).isoformat(),
        "agent_key_id": minted.get("agent_key_id"),
        "agent_key_expires_at": minted.get("agent_key_expires_at"),
    }


async def refresh_nous_token(refresh_token: str) -> dict[str, Any] | None:
    clean = (refresh_token or "").strip()
    if not clean:
        return None
    now = time.time()
    cached = _NOUS_CACHE.get(clean)
    if cached and now < cached[1]:
        return {"api_key": cached[0], "quotas": dict(cached[2])}

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                NOUS_TOKEN_URL,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                    "x-nous-refresh-token": clean,
                },
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": clean,
                    "client_id": NOUS_CLIENT_ID,
                },
            )
            if not resp.is_success:
                logger.warning("[Nous] Refresh token HTTP %s: %s", resp.status_code, resp.text[:200])
                return None
            data = resp.json()
    except Exception as exc:
        logger.warning("[Nous] Refresh token error: %s", exc)
        return None

    access_token = data.get("access_token")
    if not access_token:
        return None
    new_refresh = data.get("refresh_token") or clean
    expires_in = int(data.get("expires_in") or 3600)
    minted = await mint_nous_agent_key(access_token)
    active_key = minted.get("agent_key") or access_token
    exp_ts = _parse_expiry_ts(minted.get("agent_key_expires_at")) or (now + expires_in)
    meta = {
        "nous_refresh_token": new_refresh,
        "nous_expires_at": datetime.fromtimestamp(now + expires_in, tz=timezone.utc).isoformat(),
    }
    if minted.get("agent_key_id"):
        meta["nous_agent_key_id"] = minted["agent_key_id"]
    if minted.get("agent_key_expires_at"):
        meta["nous_agent_key_expires_at"] = minted["agent_key_expires_at"]
    _NOUS_CACHE[clean] = (active_key, exp_ts - 300, meta)
    _NOUS_CACHE[new_refresh] = (active_key, exp_ts - 300, meta)
    return {"api_key": active_key, "quotas": meta}


async def get_nous_active_token(connection: Any) -> str:
    """Return a valid Nous bearer key, refreshing OAuth/agent key when close to expiry."""
    raw_key = (getattr(connection, "api_key", "") or "").strip()
    quotas = getattr(connection, "quotas", None)
    if not isinstance(quotas, dict):
        return raw_key
    refresh_tok = (quotas.get("nous_refresh_token") or "").strip()
    if not refresh_tok:
        return raw_key

    now = time.time()
    cached = _NOUS_CACHE.get(refresh_tok)
    if cached and now < cached[1]:
        return cached[0]

    exp_ts = _parse_expiry_ts(quotas.get("nous_agent_key_expires_at")) or _parse_expiry_ts(quotas.get("nous_expires_at"))
    if exp_ts and now < exp_ts - 300 and raw_key:
        _NOUS_CACHE[refresh_tok] = (raw_key, exp_ts - 300, dict(quotas))
        return raw_key

    refreshed = await refresh_nous_token(refresh_tok)
    if refreshed and refreshed.get("api_key"):
        connection.api_key = refreshed["api_key"]
        merged = dict(quotas)
        merged.update(refreshed["quotas"])
        connection.quotas = merged
        return refreshed["api_key"]
    return raw_key


async def list_nous_models(api_key: str) -> dict[str, str]:
    models: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.get(
            f"{NOUS_INFERENCE_BASE_URL}/models",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
        )
        resp.raise_for_status()
        payload = resp.json()
    rows = payload if isinstance(payload, list) else (payload.get("data") or payload.get("models") or [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        modalities = (row.get("architecture") or {}).get("output_modalities")
        if isinstance(modalities, list) and len(modalities) > 0 and "text" not in modalities:
            continue
        model_id = row.get("id")
        if isinstance(model_id, str) and 0 < len(model_id.strip()) <= 255:
            clean_id = model_id.strip()
            models[clean_id] = str(row.get("name") or row.get("display_name") or clean_id)[:255]
    return models
