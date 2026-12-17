from sqladmin import ModelView
from markupsafe import Markup
from app.models.system_setting import SystemSetting
from app.models.notification import Notification
from app.models.page_content import PageContent
from app.models.activity_log import ActivityLog
from app.services.article_content import extract_plain_excerpt, normalize_notification_html
import datetime

VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

def format_vn_datetime(dt: datetime.datetime | None) -> str:
    """Chuyển đổi datetime UTC sang định dạng hiển thị giờ Việt Nam dd/mm/YYYY HH:MM."""
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(VN_TZ).strftime("%d/%m/%Y %H:%M")

class SystemSettingAdmin(ModelView, model=SystemSetting):
    name = "Cấu hình Hệ thống"
    name_plural = "Cấu hình Hệ thống"
    icon = "fa-solid fa-gear"
    category = "Cài đặt Hệ thống"
    list_template = "system/settings_list.html"
    
    column_list = [SystemSetting.id, SystemSetting.key, SystemSetting.value]
    column_labels = {
        SystemSetting.id: "ID",
        SystemSetting.key: "Mã tham số cấu hình",
        SystemSetting.value: "Giá trị tham số"
    }
    can_create = True
    can_edit = True
    can_delete = True
    can_export = True

class NotificationAdmin(ModelView, model=Notification):
    name = "Thông báo hệ thống"
    name_plural = "Thông báo & Gửi thông báo hệ thống"
    icon = "fa-solid fa-bell"
    category = "Cài đặt Hệ thống"
    list_template = "system/notifications_list.html"
    column_default_sort = [(Notification.created_at, True)]
    
    column_list = [Notification.id, Notification.user_id, Notification.category, Notification.title, Notification.is_read, Notification.created_at]
    column_details_list = [
        Notification.user, Notification.category, Notification.title, Notification.summary,
        Notification.content_html, Notification.cover_image_url, Notification.body,
        Notification.type, Notification.link, Notification.is_read, Notification.created_at, Notification.updated_at,
    ]
    column_formatters_detail = {
        Notification.content_html: lambda m, a: Markup(normalize_notification_html(m.content_html)) if m.content_html else "",
    }
    form_columns = [
        Notification.user, Notification.category, Notification.title, Notification.summary,
        Notification.content_html, Notification.cover_image_url, Notification.body,
        Notification.type, Notification.link, Notification.is_read,
    ]
    form_widget_args = {"summary": {"rows": 3}, "content_html": {"rows": 20}, "body": {"rows": 3}}
    column_labels = {
        Notification.id: "ID",
        Notification.user: "Người nhận",
        Notification.user_id: "Người dùng ID",
        Notification.category: "Danh mục",
        Notification.title: "Tiêu đề thông báo",
        Notification.summary: "Tóm tắt ngắn",
        Notification.content_html: "Nội dung HTML",
        Notification.cover_image_url: "Ảnh bìa (URL)",
        Notification.body: "Mô tả ngắn (Dropdown)",
        Notification.type: "Loại thông báo",
        Notification.link: "Đường dẫn điều hướng",
        Notification.is_read: "Đã đọc",
        Notification.created_at: "Thời gian gửi",
        Notification.updated_at: "Cập nhật lúc"
    }
    column_formatters = {
        Notification.category: lambda m, a: Markup(f'<span class="badge bg-primary-soft text-primary">{m.category or "Hệ thống"}</span>'),
        Notification.is_read: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.is_read else "warning-soft text-warning"} fw-bold">{"Đã đọc" if m.is_read else "Chưa đọc"}</span>'),
        Notification.created_at: lambda m, a: format_vn_datetime(m.created_at),
    }
    can_create = True
    can_edit = True
    can_delete = True
    can_export = True

    async def on_model_change(self, data, model, is_created, request):
        if "content_html" in data and data["content_html"]:
            data["content_html"] = normalize_notification_html(data["content_html"])
            if not (data.get("body") or "").strip():
                data["body"] = (data.get("summary") or "").strip() or extract_plain_excerpt(data["content_html"], max_len=280)

class PageContentAdmin(ModelView, model=PageContent):
    name = "Trang tĩnh"
    name_plural = "Trang tĩnh (giới thiệu, điều khoản...)"
    icon = "fa-solid fa-file-contract"
    category = "Cài đặt Hệ thống"
    list_template = "system/settings_list.html"
    
    column_list = [PageContent.id, PageContent.slug, PageContent.title, PageContent.updated_at]
    column_labels = {
        PageContent.id: "ID",
        PageContent.slug: "Đường dẫn (Slug)",
        PageContent.title: "Tiêu đề trang",
        PageContent.updated_at: "Cập nhật lúc"
    }
    column_formatters = {
        PageContent.updated_at: lambda m, a: format_vn_datetime(m.updated_at),
    }
    can_create = True
    can_edit = True
    can_delete = True
    can_export = True

def _format_activity_action(m: ActivityLog) -> Markup:
    action = m.action or ""
    if action == "admin_model_playground":
        details = m.details if isinstance(m.details, dict) else {}
        model = details.get("model") or "Model AI"
        provider = details.get("provider") or ""
        ok = details.get("success", True)
        status_cls = "text-success" if ok else "text-danger"
        label = f"AI Playground: {model}" + (f" ({provider})" if provider else "")
        return Markup(f'<span class="fw-semibold {status_cls}">{label}</span>')
    return Markup(f'<span class="fw-semibold text-primary">{action}</span>')


class ActivityLogAdmin(ModelView, model=ActivityLog):
    name = "Nhật ký Hoạt động"
    name_plural = "Nhật ký Hoạt động"
    icon = "fa-solid fa-clock-rotate-left"
    category = "Cài đặt Hệ thống"
    list_template = "system/activity_logs_list.html"
    column_default_sort = [(ActivityLog.created_at, True)]
    
    column_list = [ActivityLog.id, ActivityLog.user_id, ActivityLog.action, ActivityLog.entity_type, ActivityLog.created_at]
    column_labels = {
        ActivityLog.id: "ID",
        ActivityLog.user_id: "Người dùng ID",
        ActivityLog.action: "Hành động thực hiện",
        ActivityLog.entity_type: "Phân hệ đối tượng",
        ActivityLog.created_at: "Thời gian ghi nhận"
    }
    column_formatters = {
        ActivityLog.action: lambda m, a: _format_activity_action(m),
        ActivityLog.entity_type: lambda m, a: m.entity_type or ("AI Playground" if m.action == "admin_model_playground" else "Hệ thống"),
        ActivityLog.created_at: lambda m, a: format_vn_datetime(m.created_at),
    }
    can_create = False
    can_edit = False
    can_delete = True
    can_export = True
