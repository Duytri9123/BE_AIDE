from secrets import compare_digest, token_urlsafe

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqladmin import BaseView, expose
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import RedirectResponse
from starlette.responses import JSONResponse

from app.api.v1.endpoints.analyze_multi_agent import start_multi_agent_analysis
from app.models.system_setting import SystemSetting
from app.models.user import User
from app.schemas.ai import AnalyzeStartRequest
from app.services.ai.agent_configuration import AGENT_SETTINGS_KEY, OPTIONAL_AGENTS, AgentConfiguration, load_agent_configuration
from app.services.ai.connection_pool import ConnectionPoolService
from app.admin.views.model_playground import PlaygroundRequest, playground_connections, playground_usage, run_playground_chat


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
            try:
                payload = PlaygroundRequest.model_validate(await request.json())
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
                    connection_id = form.get("connection_id", "")
                    if connection_id and connection_id not in available_ids and connection_id != config.connection_id:
                        raise HTTPException(400, "Kết nối đã chọn không khả dụng.")
                    enabled = frozenset(OPTIONAL_AGENTS).intersection(form.getlist("agent"))
                    config = AgentConfiguration(connection_id, enabled)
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

                project_id = form.get("project_id", "")
                file_id = form.get("file_id", "")
                user = await db.get(User, user_id)
                if user is None:
                    raise HTTPException(403)
                try:
                    payload = AnalyzeStartRequest(project_id=project_id, file_id=file_id or None)
                    result = await start_multi_agent_analysis(payload, db, user)
                except ValidationError:
                    message, status = "Nhập mã dự án và mã ảnh hợp lệ.", 400
                except HTTPException as exc:
                    message, status = exc.detail, exc.status_code

            return await self.templates.TemplateResponse(
                request, "ai/agent_management.html",
                {
                    "title": self.name, "agent_tab": True, "config": config, "optional_agents": OPTIONAL_AGENTS,
                    "connections": connections, "missing_connection": config.connection_id and config.connection_id not in available_ids,
                    "csrf": csrf, "message": message, "result": result, "project_id": project_id, "file_id": file_id,
                    "chat_connections": await playground_connections(db), "playground_usage": await playground_usage(db, user_id),
                },
                status_code=status,
            )
