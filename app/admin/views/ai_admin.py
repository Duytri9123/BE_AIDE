from sqladmin import ModelView
from sqlalchemy import delete, select
from wtforms import BooleanField, IntegerField, SelectField, StringField
from wtforms.validators import DataRequired, InputRequired, Length
from markupsafe import Markup
from starlette.requests import Request
from starlette.routing import NoMatchFound
from typing import Any, Dict
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.models.ai_connection import AiConnection
from app.models.prompt_template import PromptTemplate
from app.services.ai.gemini_direct import gemini_model_id

class AiConnectionAdmin(ModelView, model=AiConnection):
    name = "Tài khoản & API Key"
    name_plural = "Quản lý API Keys & Connections"
    icon = "fa-solid fa-key"
    category = "Cấu hình AI"
    list_template = "ai/connections_list.html"
    create_template = "ai/connection_form.html"
    edit_template = "ai/connection_form.html"

    column_default_sort = [(AiConnection.priority, False)]

    column_list = [
        AiConnection.priority,
        AiConnection.provider,
        AiConnection.selected_model,
        AiConnection.name,
        AiConnection.api_key,
        AiConnection.is_active,
        AiConnection.status,
    ]
    
    column_searchable_list = [
        AiConnection.provider,
        AiConnection.selected_model,
        AiConnection.name,
        AiConnection.tag,
        AiConnection.email,
    ]
    
    column_sortable_list = [
        AiConnection.priority,
        AiConnection.id,
        AiConnection.provider,
        AiConnection.selected_model,
        AiConnection.name,
        AiConnection.is_active,
        AiConnection.status,
    ]
    
    column_labels = {
        AiConnection.priority: "Thứ tự ưu tiên (Priority)",
        AiConnection.provider: "Hãng AI (Provider)",
        AiConnection.selected_model: "Mô hình AI (Model)",
        AiConnection.name: "Tên kết nối / Ghi chú",
        AiConnection.api_key: "Khóa bí mật (API Key)",
        AiConnection.auth_type: "Loại xác thực",
        AiConnection.email: "Email tài khoản",
        AiConnection.is_active: "Kích hoạt sử dụng",
        AiConnection.status: "Trạng thái",
        AiConnection.tag: "Thẻ phân loại",
    }

    form_columns = [
        AiConnection.provider,
        AiConnection.selected_model,
        AiConnection.name,
        AiConnection.api_key,
        AiConnection.priority,
        AiConnection.auth_type,
        AiConnection.email,
        AiConnection.is_active,
        AiConnection.status,
        AiConnection.tag,
    ]

    form_overrides = {
        "status": SelectField,
    }

    form_args = {
        "status": {
            "label": "Trạng thái kết nối",
            "choices": [
                ("active", "Hoạt động (active)"),
                ("inactive", "Tạm dừng (inactive)"),
                ("error", "Báo lỗi kết nối (error)")
            ],
            "default": "active"
        },
        "api_key": {
            "label": "Khóa bí mật (API Key)",
            "description": "Dán API Key của provider (ví dụ: sk-proj-... cho OpenAI hoặc AIza... cho Google)"
        },
        "selected_model": {
            "label": "Tên Model chỉ định",
            "description": "Tên Model chỉ định từ danh sách model của provider"
        }
    }

    form_widget_args = {
        "provider": {"class": "form-select"},
        "status": {"class": "form-select"}
    }

    async def scaffold_form(self, form_rules=None) -> type:
        stmt = select(AiProvider.id, AiProvider.name, AiProvider.is_active).order_by(
            AiProvider.sort_order, AiProvider.name, AiProvider.id
        )
        async with self.session_maker() as session:
            providers = (await session.execute(stmt)).all()

        provider_choices = [
            (pid, pname if active else f"{pname} (đã tắt)")
            for pid, pname, active in providers
        ] or [("", "Chưa có nhà cung cấp")]

        base_form = await super().scaffold_form(form_rules)
        base_form.provider = SelectField(
            "Nhà cung cấp AI (Provider)",
            choices=provider_choices,
            validators=[DataRequired("Hãy chọn nhà cung cấp.")],
        )
        return base_form

    column_formatters = {
        AiConnection.provider: lambda m, a: Markup(f'<span class="badge bg-primary-soft text-primary text-uppercase fw-bold">{m.provider}</span>'),
        AiConnection.selected_model: lambda m, a: Markup(f'<code>{m.selected_model}</code>' if m.selected_model else '<span class="text-muted fst-italic">Mặc định (#1)</span>'),
        AiConnection.api_key: lambda m, a: Markup(f'<code>{m.api_key[:8] + "..." + m.api_key[-4:] if m.api_key and len(m.api_key) > 12 else (m.api_key or "<em>Chưa có key</em>")}</code>'),
        AiConnection.is_active: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.is_active else "secondary-soft text-muted"} fw-bold">{"Đang dùng" if m.is_active else "Tắt"}</span>'),
        AiConnection.status: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.status == "active" else "warning-soft text-warning"} fw-bold">{m.status}</span>'),
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    can_view_details = True

    async def create_context(self, request: Request) -> dict[str, Any]:
        stmt = select(AiProviderModel).where(AiProviderModel.provider_id == "google", AiProviderModel.is_active.is_(True))
        prov_stmt = select(AiProvider).order_by(AiProvider.sort_order, AiProvider.name, AiProvider.id)
        async with self.session_maker() as session:
            gemini_models = (await session.scalars(stmt.order_by(AiProviderModel.sort_order))).all()
            db_providers = (await session.scalars(prov_stmt)).all()
            return {"gemini_models": gemini_models, "db_providers": db_providers}

    edit_context = create_context

    async def on_model_change(
        self, data: dict, model: Any, is_created: bool, request: Request
    ) -> None:
        """Xử lý dữ liệu trước khi lưu connection: lưu base_url vào quotas và đồng bộ auth_type theo token."""
        form_data = await request.form()
        custom_base_url = form_data.get("base_url")
        if data.get("provider") == "google":
            selected_model = (data.get("selected_model") or "").strip()
            if selected_model:
                data["selected_model"] = gemini_model_id(selected_model)
            data["api_key"] = (data.get("api_key") or "").strip()
            if not data["api_key"] or data["api_key"].startswith(("ya29.", "1//", "sess-")):
                raise ValueError("Nhập API key Google AI Studio cho Gemini.")
            custom_base_url = None

        quotas: Dict[str, Any] = dict(model.quotas) if isinstance(model.quotas, dict) else {}
        if custom_base_url and str(custom_base_url).strip():
            quotas["base_url"] = str(custom_base_url).strip()
            model.quotas = quotas
        elif "base_url" in quotas:
            quotas.pop("base_url", None)
            model.quotas = quotas

        # Tự động đồng bộ auth_type theo định dạng token
        if model.api_key:
            key_str = model.api_key.strip()
            if key_str.startswith("1//"):
                model.auth_type = "oauth2"
            elif key_str.startswith("ya29.") or key_str.startswith("sess-"):
                model.auth_type = "bearer_token"



class AiProviderAdmin(ModelView, model=AiProvider):
    name = "Nhà cung cấp AI"
    name_plural = "Danh mục AI Providers"
    icon = "fa-solid fa-server"
    category = "Cấu hình AI"
    list_template = "ai/providers_list.html"
    page_size = 50
    page_size_options = [20, 50, 100]
    column_default_sort = [(AiProvider.sort_order, False), (AiProvider.id, False)]
    
    column_list = [
        AiProvider.id,
        AiProvider.name,
        AiProvider.api_type,
        AiProvider.base_url,
        AiProvider.is_active,
        AiProvider.sort_order,
    ]

    column_searchable_list = [
        AiProvider.id,
        AiProvider.name,
        AiProvider.slug,
        AiProvider.api_type,
    ]
    
    column_sortable_list = [
        AiProvider.id,
        AiProvider.name,
        AiProvider.sort_order,
        AiProvider.is_active,
    ]
    
    column_labels = {
        AiProvider.id: "Mã Provider (ID)",
        AiProvider.name: "Tên nhà cung cấp",
        AiProvider.slug: "Đường dẫn (Slug)",
        AiProvider.api_type: "Chuẩn API (API Type)",
        AiProvider.base_url: "Địa chỉ máy chủ (Base URL)",
        AiProvider.description: "Mô tả",
        AiProvider.is_active: "Hoạt động",
        AiProvider.sort_order: "Thứ tự sắp xếp",
    }

    form_columns = [
        AiProvider.id,
        AiProvider.name,
        AiProvider.slug,
        AiProvider.api_type,
        AiProvider.base_url,
        AiProvider.learn_more_url,
        AiProvider.description,
        AiProvider.is_active,
        AiProvider.sort_order,
    ]

    column_formatters = {
        AiProvider.is_active: lambda m, a: Markup(f'<span class="badge bg-{"success" if m.is_active else "danger"}">{"Hoạt động" if m.is_active else "Tắt"}</span>'),
        AiProvider.api_type: lambda m, a: Markup(f'<span class="badge bg-info">{m.api_type}</span>'),
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_view_details = True

    async def on_model_delete(self, model: Any, request: Request) -> None:
        from app.models.system_setting import SystemSetting
        from app.services.ai.gemini_direct import provider_rotation_key
        from app.services.ai.openrouter_direct import provider_headers_setting_key

        async with self.session_maker() as session:
            await session.execute(delete(AiConnection).where(AiConnection.provider == model.id))
            await session.execute(delete(AiProviderModel).where(AiProviderModel.provider_id == model.id))
            await session.execute(
                delete(SystemSetting).where(
                    SystemSetting.key.in_([provider_rotation_key(model.id), provider_headers_setting_key(model.id)])
                )
            )
            await session.commit()

    async def list_context(self, request: Request) -> dict[str, Any]:
        try:
            url = request.url_for("admin:view-provider_management")
        except NoMatchFound:
            return {}
        return {"provider_management_url": url}


class AiProviderModelAdmin(ModelView, model=AiProviderModel):
    name = "Mô hình AI (Model)"
    name_plural = "Danh sách Model AI"
    icon = "fa-solid fa-robot"
    category = "Cấu hình AI"
    list_template = "ai/models_list.html"
    create_template = "ai/model_form.html"
    edit_template = "ai/model_form.html"
    
    column_list = [
        AiProviderModel.id,
        AiProviderModel.sort_order,
        AiProviderModel.provider_id,
        AiProviderModel.model_key,
        AiProviderModel.label,
        AiProviderModel.is_active,
    ]
    column_searchable_list = [AiProviderModel.provider_id, AiProviderModel.model_key, AiProviderModel.label]
    column_sortable_list = [AiProviderModel.id, AiProviderModel.sort_order, AiProviderModel.provider_id, AiProviderModel.model_key]
    column_default_sort = [(AiProviderModel.sort_order, False), (AiProviderModel.id, False)]

    column_labels = {
        AiProviderModel.id: "ID",
        AiProviderModel.sort_order: "Thứ tự ưu tiên (Priority)",
        AiProviderModel.provider_id: "Thuộc Provider",
        AiProviderModel.model_key: "Mã Model (model_key)",
        AiProviderModel.label: "Tên hiển thị (Label)",
        AiProviderModel.is_active: "Hoạt động",
    }

    form_columns = [
        AiProviderModel.provider_id,
        AiProviderModel.model_key,
        AiProviderModel.label,
        AiProviderModel.is_active,
        AiProviderModel.sort_order,
    ]

    async def scaffold_form(self, form_rules=None) -> type:
        stmt = select(AiProvider.id, AiProvider.name, AiProvider.is_active).order_by(
            AiProvider.sort_order, AiProvider.name, AiProvider.id
        )
        async with self.session_maker() as session:
            providers = (await session.execute(stmt)).all()

        provider_choices = [("", "Chọn nhà cung cấp")]
        for provider_id, name, active in providers:
            provider_choices.append((provider_id, name if active else f"{name} (đã tắt)"))

        def trim_text(value):
            return value.strip() if value else value

        class ModelForm(self.form_base_class):
            provider_id = SelectField("Nhà cung cấp AI", choices=provider_choices,
                                      validators=[DataRequired("Hãy chọn nhà cung cấp.")])
            model_key = StringField("Mã mô hình", filters=[trim_text], validators=[
                DataRequired("Hãy nhập mã mô hình."), Length(max=255, message="Mã mô hình tối đa 255 ký tự.")
            ])
            label = StringField("Tên hiển thị", filters=[trim_text], validators=[
                DataRequired("Hãy nhập tên hiển thị."), Length(max=255, message="Tên hiển thị tối đa 255 ký tự.")
            ])
            sort_order = IntegerField("Thứ tự ưu tiên", default=0, validators=[
                InputRequired("Hãy nhập thứ tự ưu tiên.")
            ])
            is_active = BooleanField("Cho phép sử dụng", default=True)

        return ModelForm

    column_formatters = {
        AiProviderModel.provider_id: lambda m, a: Markup(f'<span class="badge bg-primary-soft text-primary text-uppercase fw-bold">{m.provider_id}</span>'),
        AiProviderModel.is_active: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.is_active else "danger-soft text-danger"} fw-bold">{"Bật" if m.is_active else "Tắt"}</span>'),
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    page_size = 100
    page_size_options = [50, 100, 200]

    async def list_context(self, request: Request) -> dict[str, Any]:
        stmt = select(AiProvider.id, AiProvider.name).order_by(AiProvider.sort_order, AiProvider.name)
        async with self.session_maker() as session:
            return {"provider_options": (await session.execute(stmt)).all()}


class PromptTemplateAdmin(ModelView, model=PromptTemplate):
    name = "Mẫu câu lệnh (Prompt)"
    name_plural = "Prompt Templates"
    icon = "fa-solid fa-terminal"
    category = "Cấu hình AI"
    
    column_list = [
        PromptTemplate.id,
        PromptTemplate.name,
        PromptTemplate.type,
        PromptTemplate.version,
        PromptTemplate.is_active,
    ]
    column_searchable_list = [PromptTemplate.name, PromptTemplate.type]
    column_sortable_list = [PromptTemplate.id, PromptTemplate.name]

    column_labels = {
        PromptTemplate.id: "ID",
        PromptTemplate.name: "Tên mẫu Prompt",
        PromptTemplate.type: "Loại Prompt",
        PromptTemplate.version: "Phiên bản",
        PromptTemplate.content: "Nội dung Prompt",
        PromptTemplate.description: "Mô tả",
        PromptTemplate.is_active: "Trạng thái",
    }

    form_columns = [
        PromptTemplate.name,
        PromptTemplate.type,
        PromptTemplate.version,
        PromptTemplate.content,
        PromptTemplate.description,
        PromptTemplate.is_active,
    ]

    column_formatters = {
        PromptTemplate.type: lambda m, a: Markup(f'<span class="badge bg-info-soft text-info fw-bold">{m.type}</span>'),
        PromptTemplate.is_active: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.is_active else "secondary-soft text-muted"} fw-bold">{"Hoạt động" if m.is_active else "Tắt"}</span>'),
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    page_size = 20
