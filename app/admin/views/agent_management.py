from secrets import compare_digest, token_urlsafe

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqladmin import BaseView, expose
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from app.api.v1.endpoints.analyze_multi_agent import start_multi_agent_analysis
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.models.project import Project
from app.models.project_file import ProjectFile
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.schemas.ai import AnalyzeStartRequest
from app.services.ai.agent_configuration import (
    AGENT_SETTINGS_KEY,
    OPTIONAL_AGENTS,
    AgentConfiguration,
    load_agent_configuration,
)
from app.services.ai.connection_pool import ConnectionPoolService
from app.services.ai.model_capabilities import summarize_connection_models
from app.admin.views.model_playground import (
    PlaygroundRequest,
    load_chat_history,
    playground_connections,
    playground_usage,
    run_playground_chat,
    save_chat_history,
)

_SOURCE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".pdf", ".dwg", ".dxf", ".xlsx", ".xls", ".csv")


def _parse_target(raw: str) -> tuple[str, str]:
    value = (raw or "").strip()
    if "::" in value:
        conn_id, model_key = value.split("::", 1)
        return conn_id.strip(), model_key.strip()
    return value, ""


class AgentManagementView(BaseView):
    name = "Quản lý agent"
    icon = "fa-solid fa-diagram-project"
    category = "Cấu hình AI"

    @expose("/agents", methods=["GET", "POST"])
    async def agent_management(self, request: Request):
        csrf = request.session.get("agent_management_csrf")
        if not csrf:
            csrf = token_urlsafe(32)
            request.session["agent_management_csrf"] = csrf
        user_id = int(request.session["token"])
        if request.method == "POST" and request.headers.get("content-type", "").startswith("application/json"):
            if not compare_digest(csrf, request.headers.get("x-csrf-token", "")):
                return JSONResponse({"error": "Phiên làm việc đã hết hạn. Hãy tải lại trang."}, status_code=403)
            body = await request.json()
            if isinstance(body, dict) and body.get("history_action") == "save":
                try:
                    raw_sessions = body.get("sessions") if isinstance(body.get("sessions"), list) else []
                    async with self._admin_ref.session_maker() as db:
                        saved = await save_chat_history(db, user_id, raw_sessions)
                    return JSONResponse({"sessions": saved})
                except ValidationError:
                    return JSONResponse({"error": "Dữ liệu lịch sử chat không hợp lệ."}, status_code=400)
            try:
                payload = PlaygroundRequest.model_validate(body)
                async with self._admin_ref.session_maker() as db:
                    result = await run_playground_chat(db, user_id, payload)
                return JSONResponse(result, status_code=502 if result["error"] else 200)
            except ValueError:
                return JSONResponse({"error": "Kiểm tra nội dung, kết nối và model được chọn."}, status_code=400)

        message = None
        result = None
        status = 200
        project_id = ""
        file_id = ""
        usage_tab = request.query_params.get("tab") == "usage"
        async with self._admin_ref.session_maker() as db:
            config, row = await load_agent_configuration(db)
            connections = await ConnectionPoolService.get_ordered_connections(db)
            available_ids = {str(connection.id) for connection in connections}
            if request.method == "POST":
                form = await request.form()
                sent_token = form.get("csrf_token")
                if not isinstance(sent_token, str) or not compare_digest(csrf, sent_token):
                    raise HTTPException(403, "Phiên làm việc đã hết hạn. Hãy tải lại trang.")

                if form.get("action") == "save":
                    routing_mode = str(form.get("routing_mode", "auto") or "auto")
                    if routing_mode not in {"auto", "custom"}:
                        routing_mode = "auto"
                    if routing_mode == "auto":
                        connection_id, vision_model = "", ""
                        text_connection_id, text_model = "", ""
                        file_connection_id, file_model = "", ""
                    else:
                        raw_vision = str(form.get("vision_target") or form.get("connection_id") or "")
                        connection_id, vision_model = _parse_target(raw_vision)
                        text_connection_id, text_model = _parse_target(str(form.get("text_target") or ""))
                        file_connection_id, file_model = _parse_target(str(form.get("file_target") or ""))
                        if connection_id and connection_id not in available_ids and connection_id != config.connection_id:
                            raise HTTPException(400, "Kết nối đọc ảnh đã chọn không khả dụng.")
                        if text_connection_id and text_connection_id not in available_ids and text_connection_id != config.text_connection_id:
                            raise HTTPException(400, "Kết nối xử lý text đã chọn không khả dụng.")
                        if file_connection_id and file_connection_id not in available_ids and file_connection_id != config.file_connection_id:
                            raise HTTPException(400, "Kết nối đọc file đã chọn không khả dụng.")

                    enabled = frozenset(OPTIONAL_AGENTS).intersection(form.getlist("agent"))
                    config = AgentConfiguration(
                        connection_id=connection_id,
                        enabled_agents=enabled,
                        routing_mode=routing_mode,
                        vision_model=vision_model,
                        text_connection_id=text_connection_id,
                        text_model=text_model,
                        file_connection_id=file_connection_id,
                        file_model=file_model,
                    )
                    if row is None:
                        row = SystemSetting(key=AGENT_SETTINGS_KEY)
                        db.add(row)
                    row.value = config.serialize()
                    try:
                        await db.commit()
                    except IntegrityError:
                        raise HTTPException(409, "Cấu hình vừa được lưu ở phiên khác. Hãy tải lại trang.")
                    return RedirectResponse(request.url_for("admin:view-agent_management").include_query_params(saved="1"), 303)

                if form.get("action") != "run":
                    raise HTTPException(400, "Thao tác không hợp lệ.")

                project_id = str(form.get("project_id", "") or "").strip()
                file_id = str(form.get("file_id", "") or "").strip()
                user = await db.get(User, user_id)
                if user is None:
                    raise HTTPException(403)
                try:
                    payload = AnalyzeStartRequest(project_id=project_id, file_id=file_id or None)
                    result = await start_multi_agent_analysis(payload, db, user, allow_admin=True)
                except ValidationError:
                    message, status = "Vui lòng chọn dự án (và tệp ảnh nếu cần) hợp lệ.", 400
                except HTTPException as exc:
                    message, status = exc.detail, exc.status_code

            model_rows = (await db.execute(
                select(AiProviderModel)
                .join(AiProvider, AiProvider.id == AiProviderModel.provider_id)
                .where(AiProvider.is_active.is_(True), AiProviderModel.is_active.is_(True))
                .order_by(AiProviderModel.sort_order.asc(), AiProviderModel.id.asc())
            )).scalars().all()
            models_by_provider: dict[str, list[AiProviderModel]] = {}
            for m in model_rows:
                models_by_provider.setdefault(m.provider_id.lower(), []).append(m)

            cap_groups = summarize_connection_models(connections, models_by_provider)
            def _pick_preferred(groups: list[list[dict]]) -> dict | None:
                for grp in groups:
                    if not grp:
                        continue
                    return next((m for m in grp if m["is_default"] == "1"), grp[0])
                return None

            auto_vision = _pick_preferred([cap_groups["all"], cap_groups["both"], cap_groups["vision"]])
            auto_text = _pick_preferred([cap_groups["all"], cap_groups["both"], cap_groups["file"], cap_groups["text"]])
            auto_file = _pick_preferred([cap_groups["all"], cap_groups["both"], cap_groups["file"]])

            selected_vision_target = f"{config.connection_id}::{config.vision_model}" if (config.connection_id and config.vision_model) else ""
            if not selected_vision_target and config.connection_id:
                conn_match = next((c for c in connections if str(c.id) == config.connection_id), None)
                if conn_match and conn_match.selected_model:
                    selected_vision_target = f"{conn_match.id}::{conn_match.selected_model}"
            selected_text_target = f"{config.text_connection_id}::{config.text_model}" if (config.text_connection_id and config.text_model) else ""
            selected_file_target = f"{config.file_connection_id}::{config.file_model}" if (config.file_connection_id and config.file_model) else ""

            current_user = await db.get(User, user_id)
            proj_query = select(Project).where(Project.deleted_at.is_(None))
            if not (current_user and getattr(current_user, "role", "") == "admin"):
                proj_query = proj_query.where(Project.user_id == user_id)
            proj_rows = (await db.execute(
                proj_query.order_by(Project.created_at.desc(), Project.id.desc()).limit(30)
            )).scalars().all()
            proj_ids = [p.id for p in proj_rows]
            files_by_project: dict[int, list[dict]] = {}
            if proj_ids:
                file_rows = (await db.execute(
                    select(ProjectFile)
                    .where(
                        ProjectFile.project_id.in_(proj_ids),
                        (ProjectFile.is_generated.is_(False)) | (ProjectFile.is_generated.is_(None)),
                        ~ProjectFile.filename.like("BanVe_%"),
                        ~ProjectFile.filename.like("PhacThao_%"),
                    )
                    .order_by(ProjectFile.id.asc())
                )).scalars().all()
                for f in file_rows:
                    fname = (f.filename or "").lower()
                    if fname.endswith(_SOURCE_EXTS):
                        files_by_project.setdefault(f.project_id, []).append({"id": f.id, "filename": f.filename})

            project_choices = [
                {"id": p.id, "name": p.name, "files": files_by_project.get(p.id, [])}
                for p in proj_rows
            ]

            return await self.templates.TemplateResponse(
                request,
                "ai/agent_management.html",
                {
                    "title": "Usage & Analytics" if usage_tab else self.name,
                    "agent_tab": not usage_tab,
                    "usage_tab": usage_tab,
                    "config": config,
                    "optional_agents": OPTIONAL_AGENTS,
                    "connections": connections,
                    "missing_connection": config.connection_id and config.connection_id not in available_ids,
                    "cap_groups": cap_groups,
                    "auto_vision": auto_vision,
                    "auto_text": auto_text,
                    "auto_file": auto_file,
                    "selected_vision_target": selected_vision_target,
                    "selected_text_target": selected_text_target,
                    "selected_file_target": selected_file_target,
                    "project_choices": project_choices,
                    "csrf": csrf,
                    "message": message,
                    "result": result,
                    "project_id": project_id,
                    "file_id": file_id,
                    "chat_connections": await playground_connections(db),
                    "playground_usage": await playground_usage(db, user_id),
                    "chat_sessions": await load_chat_history(db, user_id),
                },
                status_code=status,
            )
