import re
from threading import Lock

import httpx
from sqlalchemy import select

from app.models.system_setting import SystemSetting


GEMINI_API = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_STICKY_KEY = "gemini_account_rotation"
_rotation_lock = Lock()
_rotation_cursor: dict[str, tuple[tuple, int, int]] = {}


def gemini_model_id(value: str) -> str:
    model = value.strip().removeprefix("models/").removeprefix("gemini/")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}", model):
        raise ValueError("Mã model Gemini không hợp lệ. Chọn mã từ danh sách Google Gemini API.")
    return model


async def list_gemini_models(api_key: str) -> dict[str, str]:
    models = {}
    params = {"pageSize": 100}
    seen_tokens = set()
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            response = await client.get(
                f"{GEMINI_API}/models", params=params, headers={"x-goog-api-key": api_key.strip()}
            )
            response.raise_for_status()
            page = response.json()
            for item in page.get("models", []):
                if "generateContent" in item.get("supportedGenerationMethods", []):
                    model = gemini_model_id(item["name"])
                    models[model] = str(item.get("displayName") or model)[:255]
            token = page.get("nextPageToken")
            if not token:
                return models
            if token in seen_tokens:
                raise ValueError("Google trả về mã phân trang lặp.")
            seen_tokens.add(token)
            params["pageToken"] = token


def provider_rotation_key(provider_id: str) -> str:
    return GEMINI_STICKY_KEY if provider_id == "google" else f"ai_account_rotation:{provider_id}"


async def rotate_provider_accounts(db, accounts, provider_id: str, model: str):
    if len(accounts) < 2:
        return accounts
    limit = await db.scalar(select(SystemSetting.value).where(SystemSetting.key == provider_rotation_key(provider_id)))
    if not limit or not limit.isdecimal() or not 1 <= int(limit) <= 100:
        return accounts
    ids = tuple(account.id for account in accounts)
    signature = (ids, limit)
    with _rotation_lock:
        cursor_key = f"{provider_id}/{model}"
        old_signature, index, used = _rotation_cursor.get(cursor_key, (signature, 0, 0))
        if old_signature != signature:
            index, used = 0, 0
        used += 1
        _rotation_cursor[cursor_key] = (signature, (index + 1) % len(ids), 0) if used == int(limit) else (signature, index, used)
    return accounts[index:] + accounts[:index]
