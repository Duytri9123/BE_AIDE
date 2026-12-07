"""OpenRouter helper: custom headers (HTTP-Referer, X-Title), key verification, and model normalization."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Iterable
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_setting import SystemSetting

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_KEY_URL = f"{OPENROUTER_BASE_URL}/key"
OPENROUTER_KEYS_PAGE_URL = "https://openrouter.ai/keys"
OPENROUTER_HEADER_SETTING_PREFIX = "ai_provider_headers:"
OPENROUTER_FREE_TIER_DESCRIPTION = (
    "Free tier: 27+ free models, không cần thẻ tín dụng, 200 req/ngày. Sau 0 credit: 1.000 req/ngày."
)

OPENROUTER_DEFAULT_HEADERS: dict[str, str] = {
    "HTTP-Referer": "https://elquote.vn",
    "X-Title": "ElQuote AIDE",
}

_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,128}$")
_RESERVED_HEADER_NAMES = frozenset({"authorization", "host", "content-length", "content-type"})
_HEADERS_CACHE: dict[str, tuple[float, dict[str, str]]] = {}
_HEADERS_CACHE_TTL_SEC = 60.0


def provider_headers_setting_key(provider_id: str) -> str:
    return f"{OPENROUTER_HEADER_SETTING_PREFIX}{(provider_id or '').strip().lower()}"


def is_openrouter_endpoint(url: str) -> bool:
    try:
        parsed = urlparse((url or "").strip())
        return parsed.scheme == "https" and (parsed.hostname or "").lower() == "openrouter.ai"
    except Exception:
        return False


def normalize_openrouter_model(model: str) -> str:
    """Strip UI display prefix `openrouter/` for vendor-prefixed models (e.g. openrouter/google/gemini-2.5-flash)."""
    clean = (model or "").strip()
    if clean.lower().startswith("openrouter/"):
        rest = clean[len("openrouter/"):].strip()
        if "/" in rest:
            return rest
    return clean


def default_headers_for_provider(provider_id: str) -> dict[str, str]:
    if (provider_id or "").strip().lower() == "openrouter":
        return dict(OPENROUTER_DEFAULT_HEADERS)
    return {}


def sanitize_custom_headers(names: Iterable[str], values: Iterable[str]) -> dict[str, str]:
    """Validate and normalize custom header pairs, blocking reserved transport headers and CRLF injection."""
    result: dict[str, str] = {}
    for raw_name, raw_value in zip(names, values):
        name = str(raw_name or "").strip()
        value = str(raw_value or "").strip()
        if not name and not value:
            continue
        if not name or not _HEADER_NAME_RE.match(name):
            raise ValueError(f"Tên header không hợp lệ: '{name or '(trống)'}'.")
        if name.lower() in _RESERVED_HEADER_NAMES:
            raise ValueError(f"Không được phép ghi đè header hệ thống '{name}'.")
        if any(ch in value for ch in ("\r", "\n", "\x00")) or len(value) > 500:
            raise ValueError(f"Giá trị header '{name}' không hợp lệ hoặc quá dài.")
        if not value:
            raise ValueError(f"Nhập giá trị cho header '{name}'.")
        # Giữ nguyên casing mới nhất nếu user nhập lại cùng tên header (không phân biệt hoa/thường).
        existing_key = next((k for k in result if k.lower() == name.lower()), None)
        if existing_key:
            del result[existing_key]
        result[name] = value
    return result


def _parse_stored_headers(raw_value: str | None, fallback: dict[str, str]) -> dict[str, str]:
    if not raw_value:
        return dict(fallback)
    try:
        parsed = json.loads(raw_value)
    except Exception:
        return dict(fallback)
    if not isinstance(parsed, dict):
        return dict(fallback)
    try:
        return sanitize_custom_headers(
            [str(k) for k in parsed.keys()],
            [str(v) for v in parsed.values()],
        )
    except ValueError:
        return dict(fallback)


def invalidate_provider_headers_cache(provider_id: str | None = None) -> None:
    if provider_id is None:
        _HEADERS_CACHE.clear()
        return
    _HEADERS_CACHE.pop((provider_id or "").strip().lower(), None)


async def load_provider_custom_headers(db: AsyncSession, provider_id: str) -> dict[str, str]:
    pid = (provider_id or "").strip().lower()
    fallback = default_headers_for_provider(pid)
    row = await db.scalar(select(SystemSetting).where(SystemSetting.key == provider_headers_setting_key(pid)))
    if row is None:
        return fallback
    return _parse_stored_headers(row.value, fallback)


async def save_provider_custom_headers(
    db: AsyncSession,
    provider_id: str,
    names: Iterable[str],
    values: Iterable[str],
) -> dict[str, str]:
    pid = (provider_id or "").strip().lower()
    cleaned = sanitize_custom_headers(names, values)
    key = provider_headers_setting_key(pid)
    row = await db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    if row is None:
        row = SystemSetting(key=key)
        db.add(row)
    row.value = json.dumps(cleaned, ensure_ascii=False)
    await db.commit()
    _HEADERS_CACHE[pid] = (time.monotonic() + _HEADERS_CACHE_TTL_SEC, dict(cleaned))
    return cleaned


async def reset_provider_custom_headers(db: AsyncSession, provider_id: str) -> dict[str, str]:
    pid = (provider_id or "").strip().lower()
    defaults = default_headers_for_provider(pid)
    key = provider_headers_setting_key(pid)
    row = await db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    if row is not None:
        await db.delete(row)
        await db.commit()
    _HEADERS_CACHE[pid] = (time.monotonic() + _HEADERS_CACHE_TTL_SEC, dict(defaults))
    return defaults


async def get_openrouter_headers(db: AsyncSession | None = None) -> dict[str, str]:
    """Return configured OpenRouter custom headers (cached briefly for standalone service calls)."""
    pid = "openrouter"
    now = time.monotonic()
    cached = _HEADERS_CACHE.get(pid)
    if cached and cached[0] > now and db is None:
        return dict(cached[1])

    if db is not None:
        headers = await load_provider_custom_headers(db, pid)
        _HEADERS_CACHE[pid] = (now + _HEADERS_CACHE_TTL_SEC, dict(headers))
        return headers

    try:
        from app.db.session import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            headers = await load_provider_custom_headers(session, pid)
            _HEADERS_CACHE[pid] = (now + _HEADERS_CACHE_TTL_SEC, dict(headers))
            return headers
    except Exception as exc:
        logger.debug("[OpenRouter] Falling back to default headers: %s", exc)
        return dict(OPENROUTER_DEFAULT_HEADERS)


async def verify_openrouter_key(
    api_key: str,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Verify an OpenRouter API key against /api/v1/key (since /models is public and ignores invalid keys)."""
    req_headers = dict(headers or {})
    req_headers["Authorization"] = f"Bearer {api_key.strip()}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(OPENROUTER_KEY_URL, headers=req_headers)
        resp.raise_for_status()
        data = resp.json()
        return data.get("data") if isinstance(data, dict) else {}
