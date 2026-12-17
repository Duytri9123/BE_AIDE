from sqladmin import ModelView
from wtforms import SelectField
from markupsafe import Markup
from app.core.token_estimator import tokens_to_credits, usage_credits
from app.models.plan import Plan
from app.models.subscription import Subscription
from app.models.payment import Payment
from app.models.token_log import TokenLog

class PlanAdmin(ModelView, model=Plan):
    name = "Gói cước"
    name_plural = "Gói cước"
    icon = "fa-solid fa-paper-plane"
    category = "Gói cước & Thanh toán"
    list_template = "billing/plans_list.html"
    
    column_list = [
        Plan.id,
        Plan.name,
        Plan.price,
        Plan.token_amount,
        Plan.duration_months,
        Plan.is_active,
        Plan.created_at
    ]
    column_searchable_list = [Plan.name, Plan.description]
    column_sortable_list = [Plan.id, Plan.name, Plan.price, Plan.token_amount, Plan.is_active, Plan.created_at]
    column_default_sort = [(Plan.price, False)]

    column_labels = {
        Plan.id: "ID",
        Plan.name: "Tên gói cước",
        Plan.price: "Đơn giá (VND)",
        Plan.token_amount: "Hạn mức Credit",
        Plan.duration_months: "Thời hạn",
        Plan.description: "Mô tả / Quyền lợi",
        Plan.is_active: "Trạng thái",
        Plan.created_at: "Ngày tạo"
    }

    column_formatters = {
        Plan.name: lambda m, a: Markup(f'<span class="fw-bold text-dark">{m.name}</span>'),
        Plan.price: lambda m, a: Markup(f'<span class="badge bg-success-soft text-success fw-bold fs-7">{m.price:,.0f} đ</span>') if (m.price or 0) > 0 else Markup('<span class="badge bg-primary-soft text-primary fw-bold fs-7">Miễn phí</span>'),
        Plan.token_amount: lambda m, a: Markup(f'<span class="fw-bold text-primary" title="{(m.token_amount or 0):,} tokens"><i class="fa-solid fa-coins text-warning me-1"></i>{tokens_to_credits(m.token_amount):,} credit</span>'),
        Plan.duration_months: lambda m, a: f"{m.duration_months} tháng" if m.duration_months else "Vô thời hạn",
        Plan.is_active: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.is_active else "danger-soft text-danger"} fw-bold">{"● Kích hoạt" if m.is_active else "○ Tạm khóa"}</span>'),
        Plan.created_at: lambda m, a: m.created_at.strftime("%d/%m/%Y") if m.created_at else "",
    }

    form_columns = [
        Plan.name,
        Plan.price,
        Plan.token_amount,
        Plan.duration_months,
        Plan.description,
        Plan.is_active
    ]

    form_args = {
        "name": {"label": "Tên gói cước"},
        "price": {"label": "Đơn giá (VND, nhập 0 nếu miễn phí)"},
        "token_amount": {"label": "Số lượng Tokens gốc (1 credit = 1.000 tokens)"},
        "duration_months": {"label": "Thời hạn sử dụng (tháng)"},
        "description": {"label": "Mô tả tính năng / quyền lợi (mỗi tính năng 1 dòng)"},
        "is_active": {"label": "Kích hoạt hiển thị trên Bảng giá"}
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    can_view_details = True


class SubscriptionAdmin(ModelView, model=Subscription):
    name = "Đăng ký Gói"
    name_plural = "Đăng ký Gói"
    icon = "fa-solid fa-id-card"
    category = "Gói cước & Thanh toán"
    list_template = "billing/subscriptions_list.html"
    
    column_list = [
        Subscription.id,
        Subscription.user,
        Subscription.plan,
        Subscription.status,
        Subscription.starts_at,
        Subscription.ends_at,
        Subscription.created_at
    ]
    column_sortable_list = [Subscription.id, Subscription.status, Subscription.starts_at, Subscription.ends_at, Subscription.created_at]
    column_default_sort = [(Subscription.created_at, True)]

    column_labels = {
        Subscription.id: "ID",
        Subscription.user: "Người dùng",
        Subscription.plan: "Gói cước",
        Subscription.status: "Trạng thái",
        Subscription.starts_at: "Bắt đầu",
        Subscription.ends_at: "Hết hạn",
        Subscription.created_at: "Ngày đăng ký"
    }

    column_formatters = {
        Subscription.user: lambda m, a: Markup(f'<span class="fw-semibold text-dark">{m.user.name or m.user.email}</span><br><small class="text-muted">{m.user.email}</small>') if getattr(m, "user", None) else f"User #{m.user_id}",
        Subscription.plan: lambda m, a: Markup(f'<span class="badge bg-primary-soft text-primary fw-bold">{m.plan.name}</span><br><small class="text-muted">{tokens_to_credits(m.plan.token_amount):,} credit</small>') if getattr(m, "plan", None) else f"Plan #{m.plan_id}",
        Subscription.status: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.status == "active" else ("warning-soft text-warning" if m.status == "pending" else "danger-soft text-danger")} fw-bold">{"● Đang dùng" if m.status == "active" else m.status}</span>'),
        Subscription.starts_at: lambda m, a: m.starts_at.strftime("%d/%m/%Y") if m.starts_at else "",
        Subscription.ends_at: lambda m, a: m.ends_at.strftime("%d/%m/%Y") if m.ends_at else "",
        Subscription.created_at: lambda m, a: m.created_at.strftime("%d/%m/%Y %H:%M") if m.created_at else "",
    }

    form_columns = [
        Subscription.user,
        Subscription.plan,
        Subscription.status,
        Subscription.starts_at,
        Subscription.ends_at
    ]

    form_overrides = {
        "status": SelectField
    }

    form_args = {
        "user": {"label": "Người dùng"},
        "plan": {"label": "Gói cước"},
        "status": {
            "label": "Trạng thái gói",
            "choices": [
                ("active", "Đang hoạt động (active)"),
                ("expired", "Đã hết hạn (expired)"),
                ("cancelled", "Đã hủy (cancelled)"),
                ("pending", "Chờ kích hoạt (pending)")
            ],
            "default": "active"
        },
        "starts_at": {"label": "Thời gian bắt đầu"},
        "ends_at": {"label": "Thời gian hết hạn"}
    }

    form_widget_args = {
        "status": {"class": "form-select"}
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    can_view_details = True


class PaymentAdmin(ModelView, model=Payment):
    name = "Lịch sử Thanh toán"
    name_plural = "Lịch sử Thanh toán"
    icon = "fa-solid fa-money-bill-wave"
    category = "Gói cước & Thanh toán"
    list_template = "billing/payments_list.html"
    
    column_list = [
        Payment.id,
        Payment.user,
        Payment.plan,
        Payment.amount,
        Payment.payment_method,
        Payment.status,
        Payment.transaction_reference,
        Payment.created_at
    ]
    column_sortable_list = [Payment.id, Payment.amount, Payment.status, Payment.created_at]
    column_default_sort = [(Payment.created_at, True)]

    column_labels = {
        Payment.id: "Mã GD",
        Payment.user: "Khách hàng",
        Payment.plan: "Gói cước",
        Payment.amount: "Số tiền",
        Payment.payment_method: "Phương thức",
        Payment.status: "Trạng thái",
        Payment.transaction_reference: "Mã tham chiếu",
        Payment.created_at: "Thời gian"
    }

    column_formatters = {
        Payment.user: lambda m, a: Markup(f'<span class="fw-semibold text-dark">{m.user.name or m.user.email}</span><br><small class="text-muted">{m.user.email}</small>') if getattr(m, "user", None) else f"User #{m.user_id}",
        Payment.plan: lambda m, a: Markup(f'<span class="badge bg-light text-dark border fw-medium">{m.plan.name}</span>') if getattr(m, "plan", None) else (f"Plan #{m.plan_id}" if m.plan_id else "-"),
        Payment.amount: lambda m, a: Markup(f'<span class="fw-bold text-success fs-7">{m.amount:,.0f} đ</span>') if m.amount else "0 đ",
        Payment.payment_method: lambda m, a: Markup(f'<span class="badge bg-secondary-soft text-dark"><i class="fa-regular fa-credit-card me-1"></i>{m.payment_method}</span>'),
        Payment.status: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.status in ["success", "completed"] else ("warning-soft text-warning" if m.status == "pending" else "danger-soft text-danger")} fw-bold">{"● Hoàn thành" if m.status in ["success", "completed"] else m.status}</span>'),
        Payment.created_at: lambda m, a: m.created_at.strftime("%d/%m/%Y %H:%M") if m.created_at else "",
    }

    form_columns = [
        Payment.user,
        Payment.plan,
        Payment.amount,
        Payment.payment_method,
        Payment.status,
        Payment.transaction_reference
    ]

    form_overrides = {
        "payment_method": SelectField,
        "status": SelectField
    }

    form_args = {
        "user": {"label": "Khách hàng"},
        "plan": {"label": "Gói cước"},
        "amount": {"label": "Số tiền (VND)"},
        "payment_method": {
            "label": "Phương thức thanh toán",
            "choices": [
                ("sepay", "Chuyển khoản SePay (QR / STK)"),
                ("manual", "Admin duyệt thủ công"),
                ("bank_transfer", "Chuyển khoản ngân hàng"),
                ("momo", "Ví điện tử MoMo"),
                ("vnpay", "Cổng VNPAY")
            ],
            "default": "sepay"
        },
        "status": {
            "label": "Trạng thái giao dịch",
            "choices": [
                ("completed", "Hoàn thành / Thành công (completed)"),
                ("pending", "Chờ thanh toán (pending)"),
                ("failed", "Thất bại (failed)"),
                ("cancelled", "Đã hủy (cancelled)")
            ],
            "default": "completed"
        },
        "transaction_reference": {"label": "Mã tham chiếu / Mã GD"}
    }

    form_widget_args = {
        "payment_method": {"class": "form-select"},
        "status": {"class": "form-select"}
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    can_view_details = True


class TokenLogAdmin(ModelView, model=TokenLog):
    name = "Nhật ký Credit"
    name_plural = "Nhật ký Credit"
    icon = "fa-solid fa-coins"
    category = "Gói cước & Thanh toán"
    list_template = "billing/token_logs_list.html"
    
    column_list = [
        TokenLog.id,
        TokenLog.user,
        TokenLog.amount_changed,
        TokenLog.type,
        TokenLog.description,
        TokenLog.created_at
    ]
    column_sortable_list = [TokenLog.id, TokenLog.amount_changed, TokenLog.created_at]
    column_default_sort = [(TokenLog.created_at, True)]

    column_labels = {
        TokenLog.id: "ID",
        TokenLog.user: "Người dùng",
        TokenLog.amount_changed: "Biến động",
        TokenLog.type: "Loại giao dịch",
        TokenLog.description: "Chi tiết nội dung",
        TokenLog.created_at: "Thời gian"
    }

    column_formatters = {
        TokenLog.user: lambda m, a: Markup(f'<span class="fw-semibold text-dark">{m.user.name or m.user.email}</span><br><small class="text-muted">{m.user.email}</small>') if getattr(m, "user", None) else f"User #{m.user_id}",
        TokenLog.amount_changed: lambda m, a: Markup(
            f'<span class="badge bg-{"success-soft text-success" if (m.amount_changed or 0) > 0 else "danger-soft text-danger"} fw-bold fs-7" title="{(m.amount_changed or 0):,} tokens">'
            f'{"<i class=\"fa-solid fa-arrow-up me-1\"></i>+" + f"{tokens_to_credits(m.amount_changed):,}" if (m.amount_changed or 0) > 0 else "<i class=\"fa-solid fa-arrow-down me-1\"></i>-" + f"{usage_credits(abs(m.amount_changed or 0)):,}"} Credit'
            f'</span>'
        ),
        TokenLog.type: lambda m, a: Markup(f'<span class="badge bg-primary-soft text-primary fw-medium">{m.type}</span>'),
        TokenLog.created_at: lambda m, a: m.created_at.strftime("%d/%m/%Y %H:%M") if m.created_at else "",
    }

    can_create = False
    can_edit = False
    can_delete = True
    can_export = True
    can_view_details = True
