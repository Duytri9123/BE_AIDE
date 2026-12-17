from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqladmin import BaseView, expose
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from starlette.responses import JSONResponse

from app.admin.auth import authentication_backend
from app.core.token_estimator import tokens_to_credits
from app.db.session import AsyncSessionLocal
from app.models.project import Project
from app.models.subscription import Subscription
from app.models.user import User
from app.services.activity_logger import log_activity
from app.services.user_presence import (
    ONLINE_WINDOW_SECONDS,
    clear_user_presence,
    get_presence_snapshot,
)

VN_TIMEZONE = timezone(timedelta(hours=7))


def _current_admin_id(request) -> Optional[int]:
    token = request.session.get("token") if hasattr(request, "session") else None
    if token and str(token).isdigit():
        return int(token)
    return None


def _format_relative_vn(dt: Optional[datetime], now_utc: datetime) -> str:
    if not dt:
        return "Chưa ghi nhận"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    diff = max(0.0, (now_utc - dt).total_seconds())
    if diff < 60:
        return "Vừa xong"
    if diff < 3600:
        return f"{int(diff // 60)} phút trước"
    if diff < 86400:
        return f"{int(diff // 3600)} giờ trước"
    if diff < 86400 * 7:
        return f"{int(diff // 86400)} ngày trước"
    return dt.astimezone(VN_TIMEZONE).strftime("%d/%m/%Y %H:%M")


def _format_exact_vn(dt: Optional[datetime]) -> str:
    if not dt:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(VN_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")


def _resolve_plan_name(user: User, now_utc: datetime) -> str:
    subs = getattr(user, "subscriptions", None) or []
    for s in subs:
        if s.status == "active":
            ends = s.ends_at
            if ends is None:
                return s.plan.name if getattr(s, "plan", None) else f"Gói #{s.plan_id}"
            if ends.tzinfo is None:
                ends = ends.replace(tzinfo=timezone.utc)
            if ends >= now_utc:
                return s.plan.name if getattr(s, "plan", None) else f"Gói #{s.plan_id}"
    return "Cơ bản (Free)"


async def _collect_active_users_payload(
    filter_mode: str = "all",
    search_q: str = "",
) -> Dict[str, Any]:
    now_utc = datetime.now(timezone.utc)
    today_start_vn = datetime.now(VN_TIMEZONE).replace(hour=0, minute=0, second=0, microsecond=0)
    today_start_utc = today_start_vn.astimezone(timezone.utc)

    async with AsyncSessionLocal() as db:
        users = (await db.execute(
            select(User)
            .where(User.deleted_at == None)
            .options(selectinload(User.subscriptions).selectinload(Subscription.plan))
        )).scalars().all()

        proj_rows = (await db.execute(
            select(Project.user_id, func.count(Project.id))
            .where(Project.deleted_at == None)
            .group_by(Project.user_id)
        )).all()
        proj_counts = {uid: cnt for uid, cnt in proj_rows}

    online_now = 0
    recent_30m = 0
    active_today = 0
    total_active = 0
    locked_count = 0

    rows: List[Dict[str, Any]] = []
    q_lower = search_q.strip().lower()

    for user in users:
        if user.status == "active":
            total_active += 1
        elif user.status == "locked":
            locked_count += 1

        snap = get_presence_snapshot(user, now_utc=now_utc)
        last_dt = snap["last_active_dt"]

        if snap["online_state"] == "online":
            online_now += 1
        if snap["online_state"] in ("online", "recent"):
            recent_30m += 1
        if last_dt and last_dt >= today_start_utc:
            active_today += 1

        if q_lower:
            haystack = f"{user.name or ''} {user.email} {user.phone or ''} {snap['ip'] or ''}".lower()
            if q_lower not in haystack:
                continue

        if filter_mode == "online" and snap["online_state"] != "online":
            continue
        if filter_mode == "recent" and snap["online_state"] not in ("online", "recent"):
            continue
        if filter_mode == "today" and (not last_dt or last_dt < today_start_utc):
            continue
        if filter_mode == "locked" and user.status != "locked":
            continue

        display_name = user.name or user.email.split("@")[0]
        rows.append({
            "id": user.id,
            "name": display_name,
            "email": user.email,
            "initials": (display_name[:2] if display_name else "U").upper(),
            "role": user.role,
            "status": user.status,
            "is_online": snap["is_online"],
            "online_state": snap["online_state"],
            "last_active_ts": last_dt.timestamp() if last_dt else 0.0,
            "last_active_text": _format_relative_vn(last_dt, now_utc),
            "last_active_exact": _format_exact_vn(last_dt),
            "last_login_text": _format_relative_vn(user.last_login_at, now_utc),
            "last_login_exact": _format_exact_vn(user.last_login_at),
            "last_ip": snap["ip"] or "—",
            "current_page": snap["page"] or snap["path"] or "—",
            "plan_name": _resolve_plan_name(user, now_utc),
            "credits": tokens_to_credits(user.tokens or 0),
            "projects_count": proj_counts.get(user.id, 0),
        })

    state_rank = {"online": 0, "recent": 1, "offline": 2}
    rows.sort(key=lambda r: (state_rank.get(r["online_state"], 9), -r["last_active_ts"], -r["id"]))

    return {
        "summary": {
            "online_now": online_now,
            "recent_30m": recent_30m,
            "active_today": active_today,
            "total_active": total_active,
            "locked_count": locked_count,
            "total_users": len(users),
            "window_minutes": ONLINE_WINDOW_SECONDS // 60,
        },
        "users": rows,
    }


class ActiveUsersView(BaseView):
    name = "User Đang Hoạt Động"
    icon = "fa-solid fa-signal"
    category = "Quản lý Người dùng"

    @expose("/active-users", methods=["GET"])
    async def active_users_page(self, request):
        data = await _collect_active_users_payload(filter_mode="all")
        return await self.templates.TemplateResponse(
            request,
            "users/active_users.html",
            {
                "summary": data["summary"],
                "initial_users": data["users"],
                "current_admin_id": _current_admin_id(request),
            },
        )

    @expose("/api/active-users", methods=["GET"])
    async def api_active_users(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        filter_mode = request.query_params.get("filter", "all")
        search_q = request.query_params.get("q", "")
        data = await _collect_active_users_payload(filter_mode=filter_mode, search_q=search_q)
        return JSONResponse(data)

    @expose("/api/active-users/{user_id:int}/toggle-status", methods=["POST"])
    async def api_toggle_user_status(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        user_id = int(request.path_params["user_id"])
        admin_id = _current_admin_id(request)
        if admin_id and user_id == admin_id:
            return JSONResponse({"detail": "Không thể tự khóa tài khoản quản trị đang đăng nhập."}, status_code=400)

        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            if not user:
                return JSONResponse({"detail": "Không tìm thấy người dùng."}, status_code=404)

            new_status = "locked" if user.status == "active" else "active"
            user.status = new_status
            if new_status == "locked":
                user.token_valid_after = datetime.now(timezone.utc)
                clear_user_presence(user.id)
            await db.commit()

            try:
                action_label = (
                    f"Khóa tài khoản người dùng: {user.name or user.email}"
                    if new_status == "locked"
                    else f"Mở khóa tài khoản người dùng: {user.name or user.email}"
                )
                await log_activity(
                    db=db,
                    action=action_label,
                    user_id=admin_id,
                    entity_type="Người dùng",
                    entity_id=str(user.id),
                    create_notification=False,
                    notify_pusher=False,
                )
            except Exception:
                pass

            return JSONResponse({
                "ok": True,
                "user_id": user.id,
                "status": new_status,
                "message": "Đã khóa tài khoản và ngắt phiên truy cập." if new_status == "locked" else "Đã mở khóa tài khoản.",
            })

    @expose("/api/active-users/{user_id:int}/force-logout", methods=["POST"])
    async def api_force_logout_user(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        user_id = int(request.path_params["user_id"])
        admin_id = _current_admin_id(request)
        if admin_id and user_id == admin_id:
            return JSONResponse({"detail": "Không thể tự đăng xuất tài khoản đang thao tác."}, status_code=400)

        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            if not user:
                return JSONResponse({"detail": "Không tìm thấy người dùng."}, status_code=404)

            user.token_valid_after = datetime.now(timezone.utc)
            await db.commit()
            clear_user_presence(user.id)

            try:
                await log_activity(
                    db=db,
                    action=f"Đăng xuất cưỡng bức phiên làm việc: {user.name or user.email}",
                    user_id=admin_id,
                    entity_type="Người dùng",
                    entity_id=str(user.id),
                    create_notification=False,
                    notify_pusher=False,
                )
            except Exception:
                pass

            return JSONResponse({
                "ok": True,
                "user_id": user.id,
                "message": f"Đã thu hồi phiên đăng nhập của {user.name or user.email}.",
            })
