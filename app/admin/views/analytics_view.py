from sqladmin import BaseView, expose
from sqlalchemy import select, func, desc, update
from sqlalchemy.orm import selectinload
from starlette.responses import JSONResponse
from app.admin.auth import authentication_backend
from app.db.session import AsyncSessionLocal
from app.models.user import User
from app.models.project import Project
from app.models.project_file import ProjectFile
from app.models.brand import Brand
from app.models.device_category import DeviceCategory
from app.models.device_series import DeviceSeries
from app.models.device_model import DeviceModel
from app.models.activity_log import ActivityLog
from app.models.notification import Notification
from app.models.token_log import TokenLog
from app.models.conversation_session import ConversationSession
from app.services.pusher_service import pusher_service
from app.services.user_presence import get_presence_snapshot
from app.core.config import settings
import datetime

VN_TIMEZONE = datetime.timezone(datetime.timedelta(hours=7))


def calculate_time_ago(dt: datetime.datetime | None, now_utc: datetime.datetime | None = None) -> str:
    """Tính toán thời gian tương đối chính xác dựa trên múi giờ UTC và hiển thị giờ Việt Nam."""
    if not dt:
        return "Vừa xong"
    if now_utc is None:
        now_utc = datetime.datetime.now(datetime.timezone.utc)

    if dt.tzinfo is None:
        dt_utc = dt.replace(tzinfo=datetime.timezone.utc)
    else:
        dt_utc = dt.astimezone(datetime.timezone.utc)

    diff_sec = max(0, (now_utc - dt_utc).total_seconds())
    if diff_sec < 60:
        return "Vừa xong"
    elif diff_sec < 3600:
        return f"{int(diff_sec // 60)} phút trước"
    elif diff_sec < 86400:
        return f"{int(diff_sec // 3600)} giờ trước"
    elif diff_sec < 86400 * 7:
        return f"{int(diff_sec // 86400)} ngày trước"
    else:
        local_dt = dt_utc.astimezone(VN_TIMEZONE)
        return local_dt.strftime("%d/%m/%Y %H:%M")


def format_exact_vn(dt: datetime.datetime | None) -> str:
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(VN_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")


def format_activity_entry(activity: ActivityLog, now_utc: datetime.datetime) -> dict:
    """Chuyển bản ghi ActivityLog sang nội dung dễ đọc, phản ánh đúng hành động thực tế."""
    raw_action = activity.action or ""
    details = activity.details if isinstance(activity.details, dict) else {}
    entity_type = activity.entity_type or "Hệ thống"
    display_action = raw_action
    category_tag = "user"

    if raw_action == "admin_model_playground":
        model = details.get("model") or "Model AI"
        provider = details.get("provider") or ""
        ok = details.get("success", True)
        ms = details.get("ms")
        suffix = f" ({provider})" if provider else ""
        status_note = " · Thành công" if ok else " · Lỗi"
        latency_note = f" · {ms}ms" if ms is not None else ""
        display_action = f"Thử nghiệm AI Playground: {model}{suffix}{status_note}{latency_note}"
        entity_type = "AI Playground"
        category_tag = "playground"

    user_label = (
        activity.user.name
        if activity.user and activity.user.name
        else (activity.user.email if activity.user else "Hệ thống")
    )
    return {
        "action": display_action,
        "user": user_label,
        "entity_type": entity_type,
        "category": category_tag,
        "ip": activity.ip_address or "",
        "time": calculate_time_ago(activity.created_at, now_utc),
        "exact_time": format_exact_vn(activity.created_at),
    }


def _to_vn_date(dt: datetime.datetime | None) -> datetime.date | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(VN_TIMEZONE).date()


class AnalyticsView(BaseView):
    name = "Dashboard Thống Kê"
    icon = "fa-solid fa-chart-pie"
    category = "Tổng quan"

    @expose("/analytics", methods=["GET"])
    async def analytics_page(self, request):
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        today_vn = datetime.datetime.now(VN_TIMEZONE).date()
        trend_days = [today_vn - datetime.timedelta(days=i) for i in range(6, -1, -1)]
        start_vn = datetime.datetime.combine(trend_days[0], datetime.time.min, tzinfo=VN_TIMEZONE)
        start_utc = start_vn.astimezone(datetime.timezone.utc)

        async with AsyncSessionLocal() as db:
            # ── 1. STATS OVERVIEW ──────────────────────────────────────────
            all_users = (await db.execute(select(User).where(User.deleted_at == None))).scalars().all()
            total_users = len(all_users)
            active_accounts = sum(1 for u in all_users if u.status == "active")
            online_users = sum(1 for u in all_users if get_presence_snapshot(u, now_utc)["is_online"])

            total_projects = (await db.execute(select(func.count(Project.id)).where(Project.deleted_at == None))).scalar() or 0
            total_files = (await db.execute(select(func.count(ProjectFile.id)))).scalar() or 0
            total_sessions = (await db.execute(select(func.count(ConversationSession.id)))).scalar() or 0

            # File size sum
            total_bytes = (await db.execute(select(func.sum(ProjectFile.file_size)))).scalar() or 0
            if total_bytes >= 1024 * 1024 * 1024:
                file_size_str = f"{total_bytes / (1024 * 1024 * 1024):.1f} GB"
            elif total_bytes >= 1024 * 1024:
                file_size_str = f"{total_bytes / (1024 * 1024):.1f} MB"
            else:
                file_size_str = f"{total_bytes / 1024:.0f} KB" if total_bytes > 0 else "0 MB"

            # Actual AI tokens consumed (negative amount_changed entries only)
            consumed_tokens = (await db.execute(
                select(func.sum(-TokenLog.amount_changed)).where(TokenLog.amount_changed < 0)
            )).scalar() or 0

            if consumed_tokens >= 1_000_000:
                tokens_str = f"{consumed_tokens / 1_000_000:.1f}M"
            elif consumed_tokens >= 1_000:
                tokens_str = f"{consumed_tokens / 1_000:.1f}K"
            else:
                tokens_str = str(consumed_tokens)

            # Device & Brand Counts
            total_brands = (await db.execute(select(func.count(Brand.id)))).scalar() or 0
            total_models = (await db.execute(select(func.count(DeviceModel.id)))).scalar() or 0
            total_series = (await db.execute(select(func.count(DeviceSeries.id)))).scalar() or 0
            total_categories = (await db.execute(select(func.count(DeviceCategory.id)))).scalar() or 0

            # ── 1b. REAL 7-DAY ACTIVITY TRENDS ─────────────────────────────
            proj_dates = (await db.execute(
                select(Project.created_at).where(Project.deleted_at == None, Project.created_at >= start_utc)
            )).scalars().all()
            file_dates = (await db.execute(
                select(ProjectFile.created_at).where(ProjectFile.created_at >= start_utc)
            )).scalars().all()
            session_dates = (await db.execute(
                select(ConversationSession.created_at).where(ConversationSession.created_at >= start_utc)
            )).scalars().all()

            proj_by_day = {d: 0 for d in trend_days}
            file_by_day = {d: 0 for d in trend_days}
            session_by_day = {d: 0 for d in trend_days}

            for dt in proj_dates:
                d = _to_vn_date(dt)
                if d in proj_by_day:
                    proj_by_day[d] += 1
            for dt in file_dates:
                d = _to_vn_date(dt)
                if d in file_by_day:
                    file_by_day[d] += 1
            for dt in session_dates:
                d = _to_vn_date(dt)
                if d in session_by_day:
                    session_by_day[d] += 1

            trend_labels = [("Hôm nay" if d == today_vn else d.strftime("%d/%m")) for d in trend_days]
            trend_projects = [proj_by_day[d] for d in trend_days]
            trend_files = [file_by_day[d] for d in trend_days]
            trend_sessions = [session_by_day[d] for d in trend_days]

            # ── 2. BRAND DISTRIBUTION (HÃNG THIẾT BỊ) ──────────────────────
            brand_query = (
                select(
                    Brand.name,
                    func.count(DeviceModel.id).label("model_count"),
                    func.count(func.distinct(DeviceSeries.id)).label("series_count")
                )
                .join(DeviceSeries, Brand.id == DeviceSeries.brand_id, isouter=True)
                .join(DeviceModel, DeviceSeries.id == DeviceModel.device_series_id, isouter=True)
                .group_by(Brand.name)
                .order_by(desc("model_count"), desc("series_count"), Brand.name)
                .limit(6)
            )
            brand_results = (await db.execute(brand_query)).all()

            brand_labels = []
            brand_data = []
            brand_stats = []

            if brand_results and any(r[1] > 0 for r in brand_results):
                total_brand_models = sum(r[1] for r in brand_results) or 1
                for r in brand_results:
                    brand_labels.append(r[0])
                    brand_data.append(r[1])
                    brand_stats.append({
                        "name": r[0],
                        "models": r[1],
                        "series": r[2] or 1,
                        "percentage": round(r[1] / total_brand_models * 100, 1)
                    })

            # ── 3. CATEGORY DISTRIBUTION (LOẠI / DANH MỤC THIẾT BỊ) ─────────
            cat_query = (
                select(DeviceCategory.name, func.count(DeviceModel.id).label("model_count"))
                .join(DeviceSeries, DeviceCategory.id == DeviceSeries.device_category_id, isouter=True)
                .join(DeviceModel, DeviceSeries.id == DeviceModel.device_series_id, isouter=True)
                .group_by(DeviceCategory.name)
                .order_by(desc("model_count"), DeviceCategory.name)
                .limit(6)
            )
            cat_results = (await db.execute(cat_query)).all()
            cat_labels = []
            cat_data = []

            if cat_results and any(r[1] > 0 for r in cat_results):
                for r in cat_results:
                    cat_labels.append(r[0])
                    cat_data.append(r[1])

            # ── 4. RECENT ACTIVITIES (PRIORITIZE USER ACTIVITIES, FORMAT CLEANLY) ──
            recent_activities_result = await db.execute(
                select(ActivityLog)
                .options(selectinload(ActivityLog.user))
                .order_by(ActivityLog.created_at.desc())
                .limit(20)
            )
            recent_activities = recent_activities_result.scalars().all()
            activity_list = [format_activity_entry(a, now_utc) for a in recent_activities[:10]]

            # ── 5. ACTIVE / ONLINE USERS & PROJECTS ────────────────────────
            proj_counts_rows = (await db.execute(
                select(Project.user_id, func.count(Project.id))
                .where(Project.deleted_at == None)
                .group_by(Project.user_id)
            )).all()
            proj_counts = {uid: cnt for uid, cnt in proj_counts_rows}

            enriched_users = []
            for user in all_users:
                snap = get_presence_snapshot(user, now_utc)
                last_dt = snap["last_active_dt"]
                created_dt = user.created_at
                if created_dt and created_dt.tzinfo is None:
                    created_dt = created_dt.replace(tzinfo=datetime.timezone.utc)
                enriched_users.append({
                    "id": user.id,
                    "name": user.name or user.email.split("@")[0],
                    "email": user.email,
                    "role": user.role,
                    "status": user.status,
                    "online_state": snap["online_state"],
                    "is_online": snap["is_online"],
                    "last_active_str": calculate_time_ago(last_dt, now_utc) if last_dt else "Chưa truy cập",
                    "projects": proj_counts.get(user.id, 0),
                    "initials": (user.name[:2] if user.name else user.email[:2]).upper(),
                    "_sort_online": 0 if snap["online_state"] == "online" else (1 if snap["online_state"] == "recent" else 2),
                    "_sort_ts": last_dt.timestamp() if last_dt else (created_dt.timestamp() if created_dt else 0.0),
                })

            enriched_users.sort(key=lambda u: (u["_sort_online"], -u["_sort_ts"], -u["id"]))
            user_list = enriched_users[:6]

            stats = {
                "total_users": total_users,
                "online_users": online_users,
                "active_accounts": active_accounts,
                "total_projects": total_projects,
                "projects_today": trend_projects[-1],
                "projects_week": sum(trend_projects),
                "total_files": total_files,
                "total_file_size": file_size_str,
                "tokens_used": tokens_str,
                "total_sessions": total_sessions,
                "total_brands": total_brands,
                "total_models": total_models,
                "total_series": total_series,
                "total_categories": total_categories,
            }

        return await self.templates.TemplateResponse(
            request,
            "dashboard/index.html",
            {
                "stats": stats,
                "trend_labels": trend_labels,
                "trend_projects": trend_projects,
                "trend_files": trend_files,
                "trend_sessions": trend_sessions,
                "brand_labels": brand_labels,
                "brand_data": brand_data,
                "brand_stats": brand_stats,
                "category_labels": cat_labels,
                "category_data": cat_data,
                "recent_activities": activity_list,
                "active_users": user_list,
                "pusher_key": settings.PUSHER_KEY or "",
                "pusher_cluster": settings.PUSHER_CLUSTER,
                "pusher_channel": settings.PUSHER_CHANNEL,
            },
        )

    @expose("/api/recent-activities", methods=["GET"])
    async def api_recent_activities(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        scope = request.query_params.get("scope", "all")
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        async with AsyncSessionLocal() as db:
            stmt = (
                select(ActivityLog)
                .options(selectinload(ActivityLog.user))
                .order_by(ActivityLog.created_at.desc())
            )
            if scope == "users":
                stmt = stmt.where(ActivityLog.action != "admin_model_playground")
            elif scope == "playground":
                stmt = stmt.where(ActivityLog.action == "admin_model_playground")
            rows = (await db.execute(stmt.limit(12))).scalars().all()
            items = [format_activity_entry(a, now_utc) for a in rows]
        return JSONResponse({"items": items})

    @expose("/api/pusher-test", methods=["POST"])
    async def pusher_test(self, request):
        """
        API to test live Pusher Realtime notifications and stats auto-update.
        """
        import random
        event_types = [
            ("new-project", "Dự án mới", f"Dự án 'Tủ Điện Trạm Biến Áp #{random.randint(100, 999)}' vừa được tạo!"),
            ("file-uploaded", "Bản vẽ tải lên", f"Tập tin 'So_Do_Nguyen_Ly_{random.randint(1, 20)}.dwg' vừa được tải lên!"),
            ("ai-completed", "Bóc tách AI hoàn tất", "Hệ thống AI vừa bóc tách thành công 48 thiết bị tủ điện!"),
            ("new-user", "Người dùng mới", f"Kỹ sư điện 'user{random.randint(10, 99)}@webbaogia.com' vừa đăng ký tài khoản!")
        ]
        ev_type, title, msg = random.choice(event_types)
        success = await pusher_service.notify_admin(
            event_type=ev_type,
            title=title,
            message=msg,
            data={"counter_increment": 1}
        )
        return JSONResponse({"status": "ok", "broadcasted": success, "type": ev_type, "title": title, "message": msg})

    @expose("/api/notifications", methods=["GET"])
    async def get_notifications(self, request):
        """
        API trả về danh sách thông báo thực tế từ database cho Admin Header Dropdown.
        """
        limit = int(request.query_params.get("limit", 15))
        async with AsyncSessionLocal() as db:
            unread_count = (await db.execute(
                select(func.count(Notification.id)).where(Notification.is_read == False)
            )).scalar() or 0

            notifs_result = await db.execute(
                select(Notification).order_by(Notification.created_at.desc()).limit(limit)
            )
            notifs = notifs_result.scalars().all()

            items = []
            now_utc = datetime.datetime.now(datetime.timezone.utc)
            for n in notifs:
                time_ago = calculate_time_ago(n.created_at, now_utc)
                iso_created_at = None
                if n.created_at:
                    if n.created_at.tzinfo is None:
                        iso_created_at = n.created_at.isoformat() + "Z"
                    else:
                        iso_created_at = n.created_at.astimezone(datetime.timezone.utc).isoformat()

                items.append({
                    "id": n.id,
                    "title": n.title,
                    "body": n.body,
                    "type": n.type or "info",
                    "link": n.link or "/admin/activity-log/list",
                    "is_read": n.is_read,
                    "created_at": iso_created_at,
                    "time_ago": time_ago
                })

            return JSONResponse({
                "unread_count": unread_count,
                "total": len(items),
                "items": items
            })

    @expose("/api/notifications/mark-read", methods=["POST"])
    async def mark_notifications_read(self, request):
        """
        API đánh dấu tất cả thông báo là đã đọc trong database.
        """
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(Notification).where(Notification.is_read == False).values(is_read=True)
            )
            await db.commit()
            return JSONResponse({"status": "ok", "message": "Đã đánh dấu tất cả thông báo là đã đọc"})
