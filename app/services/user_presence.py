import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

ONLINE_WINDOW_SECONDS = 300   # 5 phút gần nhất = Đang online
RECENT_WINDOW_SECONDS = 1800  # 30 phút gần nhất = Vừa hoạt động
DB_FLUSH_INTERVAL_SECONDS = 60

# In-memory cache: {user_id: {"last_seen": float, "last_flush": float, "ip": str, "path": str, "page": str, "user_agent": str}}
_PRESENCE_CACHE: Dict[int, Dict[str, Any]] = {}


def extract_client_ip(request: Any) -> Optional[str]:
    """Lấy IP thực của client từ X-Forwarded-For hoặc request.client."""
    if not request:
        return None
    forwarded = request.headers.get("x-forwarded-for") if hasattr(request, "headers") else None
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    real_ip = request.headers.get("x-real-ip") if hasattr(request, "headers") else None
    if real_ip:
        return real_ip.strip()[:64]
    client = getattr(request, "client", None)
    if client and getattr(client, "host", None):
        return str(client.host)[:64]
    return None


async def record_user_activity(
    db: AsyncSession,
    user: User,
    ip: Optional[str] = None,
    path: Optional[str] = None,
    page: Optional[str] = None,
    user_agent: Optional[str] = None,
    force_db: bool = False,
    is_login: bool = False,
) -> None:
    """Ghi nhận hoạt động thời gian thực của user (có throttle DB 60s để tối ưu hiệu năng)."""
    now_ts = time.time()
    now_utc = datetime.now(timezone.utc)
    entry = _PRESENCE_CACHE.get(user.id, {})
    last_flush = float(entry.get("last_flush") or 0.0)

    clean_ip = (ip or entry.get("ip") or user.last_ip or "")[:64] or None
    clean_path = (path or entry.get("path") or "")[:180] or None
    clean_page = (page or entry.get("page") or "")[:120] or None
    clean_ua = (user_agent or entry.get("user_agent") or "")[:200] or None

    should_flush = force_db or is_login or (now_ts - last_flush >= DB_FLUSH_INTERVAL_SECONDS)
    _PRESENCE_CACHE[user.id] = {
        "last_seen": now_ts,
        "last_seen_dt": now_utc,
        "last_flush": now_ts if should_flush else last_flush,
        "ip": clean_ip,
        "path": clean_path,
        "page": clean_page,
        "user_agent": clean_ua,
    }

    if not should_flush:
        return

    values: Dict[str, Any] = {"last_active_at": now_utc}
    if is_login:
        values["last_login_at"] = now_utc
    if clean_ip:
        values["last_ip"] = clean_ip

    try:
        await db.execute(update(User).where(User.id == user.id).values(**values))
        await db.commit()
    except Exception:
        await db.rollback()


def clear_user_presence(user_id: int) -> None:
    """Xóa trạng thái online in-memory khi user đăng xuất hoặc bị thu hồi phiên."""
    _PRESENCE_CACHE.pop(user_id, None)


def get_presence_snapshot(user: User, now_utc: Optional[datetime] = None) -> Dict[str, Any]:
    """Trả về trạng thái online tổng hợp từ cache in-memory và cột last_active_at trong DB."""
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)

    entry = _PRESENCE_CACHE.get(user.id)
    cache_dt = entry.get("last_seen_dt") if entry else None
    db_dt = user.last_active_at
    if db_dt and db_dt.tzinfo is None:
        db_dt = db_dt.replace(tzinfo=timezone.utc)

    effective_dt = cache_dt
    if db_dt and (effective_dt is None or db_dt > effective_dt):
        effective_dt = db_dt

    diff_sec: Optional[float] = None
    if effective_dt is not None:
        diff_sec = max(0.0, (now_utc - effective_dt).total_seconds())

    if diff_sec is not None and diff_sec <= ONLINE_WINDOW_SECONDS and user.status == "active":
        online_state = "online"
    elif diff_sec is not None and diff_sec <= RECENT_WINDOW_SECONDS and user.status == "active":
        online_state = "recent"
    else:
        online_state = "offline"

    return {
        "is_online": online_state == "online",
        "online_state": online_state,
        "last_active_dt": effective_dt,
        "diff_seconds": diff_sec,
        "ip": (entry.get("ip") if entry else None) or user.last_ip,
        "path": entry.get("path") if entry else None,
        "page": entry.get("page") if entry else None,
        "user_agent": entry.get("user_agent") if entry else None,
    }


def count_online_users_in_memory(window_seconds: int = ONLINE_WINDOW_SECONDS) -> int:
    """Đếm nhanh số user có hoạt động trong khoảng thời gian gần đây."""
    cutoff = time.time() - window_seconds
    return sum(1 for item in _PRESENCE_CACHE.values() if float(item.get("last_seen") or 0.0) >= cutoff)
