import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_setting import SystemSetting

BRANDING_SETTING_KEY = "site_branding"
BRANDING_STORAGE_DIR = Path(__file__).resolve().parents[2] / "storage" / "branding"
MAX_LOGO_SIZE_BYTES = 5 * 1024 * 1024

ALLOWED_EXTENSIONS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}

DEFAULT_BRANDING: Dict[str, Any] = {
    "site_name": "ElQuote",
    "site_subtitle": "Hệ Thống Bóc Tách & Báo Giá",
    "admin_logo_url": "/admin/static/elquote-app-192.png",
    "client_logo_url": "/logo.svg?v=elquote-user-brand-v4",
    "favicon_url": "/admin/static/logo-icon.svg",
    "client_favicon_url": "/logo-icon.svg",
    "updated_at": "",
}

# Shared mutable cache injected into Jinja template globals so every template renders latest branding.
BRANDING_CACHE: Dict[str, Any] = dict(DEFAULT_BRANDING)

_SCRIPT_TAG_RE = re.compile(r"<\s*script\b|javascript:|on\w+\s*=", re.IGNORECASE)


def _merge_branding(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    merged = dict(DEFAULT_BRANDING)
    if isinstance(raw, dict):
        for key in ("site_name", "site_subtitle", "admin_logo_url", "client_logo_url", "favicon_url", "client_favicon_url", "updated_at"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                merged[key] = val.strip()
    return merged


def _sync_cache(data: Dict[str, Any]) -> Dict[str, Any]:
    BRANDING_CACHE.clear()
    BRANDING_CACHE.update(data)
    return dict(BRANDING_CACHE)


async def load_branding_into_cache(db: AsyncSession) -> Dict[str, Any]:
    """Tải cấu hình logo & thương hiệu từ DB vào cache dùng chung."""
    try:
        setting = (await db.execute(
            select(SystemSetting).where(SystemSetting.key == BRANDING_SETTING_KEY)
        )).scalar_one_or_none()
        parsed = json.loads(setting.value) if setting and setting.value else {}
    except Exception:
        parsed = {}
    return _sync_cache(_merge_branding(parsed))


async def get_branding(db: AsyncSession) -> Dict[str, Any]:
    return await load_branding_into_cache(db)


async def _save_branding_dict(db: AsyncSession, data: Dict[str, Any]) -> Dict[str, Any]:
    merged = _merge_branding(data)
    merged["updated_at"] = str(int(time.time()))
    setting = (await db.execute(
        select(SystemSetting).where(SystemSetting.key == BRANDING_SETTING_KEY)
    )).scalar_one_or_none()
    if setting is None:
        setting = SystemSetting(key=BRANDING_SETTING_KEY)
        db.add(setting)
    setting.value = json.dumps(merged, ensure_ascii=False)
    await db.commit()
    return _sync_cache(merged)


def _cleanup_old_asset(old_url: Optional[str]) -> None:
    if not old_url or "/branding/assets/" not in old_url:
        return
    filename = old_url.split("/branding/assets/")[-1].split("?")[0].strip()
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return
    target = BRANDING_STORAGE_DIR / filename
    if target.is_file():
        try:
            target.unlink()
        except OSError:
            pass


def validate_branding_file(filename: str, content: bytes) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("Định dạng không hỗ trợ. Chỉ chấp nhận PNG, JPG, WEBP, SVG hoặc ICO.")
    if not content or len(content) > MAX_LOGO_SIZE_BYTES:
        raise ValueError("Dung lượng tệp logo phải lớn hơn 0 và nhỏ hơn 5MB.")
    if ext == ".svg":
        text_preview = content.decode("utf-8", errors="ignore")
        if "<svg" not in text_preview.lower() or _SCRIPT_TAG_RE.search(text_preview):
            raise ValueError("Tệp SVG không hợp lệ hoặc chứa nội dung không an toàn.")
    return ext


async def save_branding_upload(
    db: AsyncSession,
    slot: str,
    original_filename: str,
    content: bytes,
) -> Dict[str, Any]:
    """Lưu tệp logo mới cho slot (client_logo | admin_logo | favicon) và cập nhật DB."""
    slot_field_map = {
        "client_logo": ["client_logo_url"],
        "admin_logo": ["admin_logo_url"],
        "favicon": ["favicon_url", "client_favicon_url"],
    }
    fields = slot_field_map.get(slot)
    if not fields:
        raise ValueError("Vị trí logo không hợp lệ.")

    ext = validate_branding_file(original_filename, content)
    BRANDING_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    new_name = f"{slot}_{uuid.uuid4().hex[:12]}{ext}"
    dest = BRANDING_STORAGE_DIR / new_name
    dest.write_bytes(content)

    current = await get_branding(db)
    for field in fields:
        _cleanup_old_asset(current.get(field))

    asset_url = f"/api/v1/branding/assets/{new_name}?v={int(time.time())}"
    for field in fields:
        current[field] = asset_url

    return await _save_branding_dict(db, current)


async def update_branding_fields(db: AsyncSession, patch: Dict[str, Any]) -> Dict[str, Any]:
    current = await get_branding(db)
    for key in ("site_name", "site_subtitle", "admin_logo_url", "client_logo_url", "favicon_url", "client_favicon_url"):
        if key in patch:
            val = str(patch[key] or "").strip()
            if val:
                current[key] = val[:500]
            else:
                current[key] = DEFAULT_BRANDING[key]
    return await _save_branding_dict(db, current)


async def reset_branding(db: AsyncSession, slot: Optional[str] = None) -> Dict[str, Any]:
    current = await get_branding(db)
    slot_field_map = {
        "client_logo": ["client_logo_url"],
        "admin_logo": ["admin_logo_url"],
        "favicon": ["favicon_url", "client_favicon_url"],
    }
    if slot and slot in slot_field_map:
        for field in slot_field_map[slot]:
            _cleanup_old_asset(current.get(field))
            current[field] = DEFAULT_BRANDING[field]
        return await _save_branding_dict(db, current)

    for field in ("admin_logo_url", "client_logo_url", "favicon_url", "client_favicon_url"):
        _cleanup_old_asset(current.get(field))
    return await _save_branding_dict(db, dict(DEFAULT_BRANDING))
