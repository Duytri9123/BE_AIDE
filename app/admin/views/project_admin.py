import asyncio
from html import escape
from pathlib import Path
from typing import Any

from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from markupsafe import Markup
from sqladmin import ModelView, expose
from sqlalchemy.orm import selectinload
from starlette.exceptions import HTTPException
from starlette.requests import Request
from wtforms import SelectField

from app.admin.auth import authentication_backend
from app.admin.views.project_file_viewer import (
    build_spreadsheet_preview,
    build_text_preview,
    classify_file_kind,
    find_cached_dxf_for_dwg,
    media_type_for_file,
    render_dxf_fast_svg,
    resolve_project_file_path,
)
from app.models.project import Project
from app.models.project_file import ProjectFile
from app.models.project_version import ProjectVersion

class ProjectAdmin(ModelView, model=Project):
    name = "Dự án"
    name_plural = "Dự án"
    icon = "fa-solid fa-folder-open"
    category = "Quản lý Dự án"
    list_template = "projects/list.html"
    
    column_list = [Project.id, Project.name, Project.user_id, Project.category, Project.created_at, Project.updated_at]
    column_searchable_list = [Project.name, Project.category]
    column_sortable_list = [Project.id, Project.name, Project.created_at]
    column_default_sort = [(Project.created_at, True)]
    
    column_labels = {
        Project.id: "ID",
        Project.name: "Tên dự án",
        Project.user_id: "Người dùng ID",
        Project.category: "Phân loại",
        Project.created_at: "Ngày tạo",
        Project.updated_at: "Cập nhật"
    }
    
    column_formatters = {
        Project.category: lambda m, a: Markup(f'<span class="badge bg-info-soft text-info fw-bold">{m.category or "Mặc định"}</span>'),
        Project.created_at: lambda m, a: m.created_at.strftime("%d/%m/%Y %H:%M") if m.created_at else "",
        Project.updated_at: lambda m, a: m.updated_at.strftime("%d/%m/%Y %H:%M") if m.updated_at else "",
    }
    
    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    can_view_details = True
    
    page_size = 20
    page_size_options = [10, 20, 50, 100]

class ProjectVersionAdmin(ModelView, model=ProjectVersion):
    name = "Phiên bản Dự án"
    name_plural = "Phiên bản Dự án"
    icon = "fa-solid fa-code-branch"
    category = "Quản lý Dự án"
    list_template = "projects/list.html"
    
    column_list = [ProjectVersion.id, ProjectVersion.project_id, ProjectVersion.version_number, ProjectVersion.status, ProjectVersion.created_at]
    column_sortable_list = [ProjectVersion.id, ProjectVersion.project_id, ProjectVersion.version_number]
    column_default_sort = [(ProjectVersion.created_at, True)]
    
    column_labels = {
        ProjectVersion.id: "ID",
        ProjectVersion.project_id: "Dự án ID",
        ProjectVersion.version_number: "Phiên bản",
        ProjectVersion.status: "Trạng thái",
        ProjectVersion.created_at: "Ngày tạo"
    }
    
    column_formatters = {
        ProjectVersion.status: lambda m, a: Markup(f'<span class="badge bg-{"success-soft text-success" if m.status == "active" else "secondary-soft text-muted"} fw-bold">{m.status}</span>'),
        ProjectVersion.version_number: lambda m, a: Markup(f'<span class="badge bg-primary-soft text-primary fw-bold">v{m.version_number}</span>'),
        ProjectVersion.created_at: lambda m, a: m.created_at.strftime("%d/%m/%Y %H:%M") if m.created_at else "",
    }
    
    form_columns = [
        ProjectVersion.project_id,
        ProjectVersion.version_number,
        ProjectVersion.status
    ]

    form_overrides = {
        "status": SelectField
    }

    form_args = {
        "project_id": {"label": "ID Dự án"},
        "version_number": {"label": "Số phiên bản"},
        "status": {
            "label": "Trạng thái",
            "choices": [
                ("active", "Hoạt động (active)"),
                ("draft", "Bản nháp (draft)"),
                ("archived", "Lưu trữ (archived)")
            ],
            "default": "active"
        }
    }

    form_widget_args = {
        "status": {"class": "form-select"}
    }

    can_create = True
    can_edit = True
    can_delete = True
    can_export = True
    page_size = 20

def _format_project_file_name(m: ProjectFile, a: Any) -> Markup:
    fname = escape(m.filename or f"Tập tin #{m.id}")
    return Markup(
        f'<a href="/admin/project-file/details/{m.id}" '
        f'class="fw-semibold text-primary text-decoration-none d-inline-flex align-items-center gap-1" '
        f'title="Bấm để xem tập tin">'
        f'<i class="fa-regular fa-eye opacity-75" aria-hidden="true"></i>'
        f'<span>{fname}</span></a>'
    )


def _format_project_file_uploader(m: ProjectFile, a: Any) -> Markup:
    proj = getattr(m, "project", None)
    if not proj:
        return Markup(f'<span class="text-muted">Dự án #{m.project_id}</span>')
    user = getattr(proj, "user", None)
    pname = escape(proj.name or f"Dự án #{proj.id}")
    if user:
        uname = escape(user.name or user.email or f"User #{user.id}")
        uemail = escape(user.email or "")
        return Markup(
            f'<div class="d-flex flex-column" style="line-height: 1.35;">'
            f'<a href="/admin/user/details/{user.id}" class="fw-semibold text-dark text-decoration-none" title="{uemail}">'
            f'<i class="fa-regular fa-user text-primary me-1" aria-hidden="true"></i>{uname}</a>'
            f'<a href="/admin/project/details/{proj.id}" class="text-muted text-decoration-none" style="font-size: 11px;">'
            f'#{proj.id} · {pname}</a></div>'
        )
    return Markup(
        f'<a href="/admin/project/details/{proj.id}" class="text-dark text-decoration-none">#{proj.id} · {pname}</a>'
    )


class ProjectFileAdmin(ModelView, model=ProjectFile):
    name = "Tập tin Bản vẽ"
    name_plural = "Tập tin Bản vẽ"
    icon = "fa-solid fa-file-lines"
    category = "Quản lý Dự án"
    list_template = "projects/files_list.html"
    details_template = "projects/file_details.html"

    column_list = [ProjectFile.id, ProjectFile.filename, ProjectFile.project, ProjectFile.file_type, ProjectFile.file_size, ProjectFile.created_at]
    column_searchable_list = [ProjectFile.filename]
    column_sortable_list = [ProjectFile.id, ProjectFile.file_size, ProjectFile.created_at]
    column_default_sort = [(ProjectFile.created_at, True)]

    column_labels = {
        ProjectFile.id: "ID",
        ProjectFile.project_id: "Dự án ID",
        ProjectFile.project: "Người tải lên / Dự án",
        ProjectFile.filename: "Tên tập tin",
        ProjectFile.file_type: "Định dạng",
        ProjectFile.file_size: "Dung lượng",
        ProjectFile.created_at: "Tải lên lúc"
    }

    column_formatters = {
        ProjectFile.filename: _format_project_file_name,
        ProjectFile.project: _format_project_file_uploader,
        ProjectFile.file_size: lambda m, a: f'{m.file_size / 1024 / 1024:.2f} MB' if (m.file_size or 0) > 1024*1024 else f'{(m.file_size or 0) / 1024:.2f} KB',
        ProjectFile.file_type: lambda m, a: Markup(f'<span class="text-muted fw-semibold" style="font-size: 12px;">{escape(m.file_type or "DWG")}</span>'),
        ProjectFile.created_at: lambda m, a: m.created_at.strftime("%d/%m/%Y %H:%M") if m.created_at else "",
    }

    can_create = False
    can_edit = False
    can_delete = True
    can_export = True
    can_view_details = True
    page_size = 20

    def list_query(self, request: Request):
        return super().list_query(request).options(
            selectinload(ProjectFile.project).selectinload(Project.user)
        )

    def details_query(self, request: Request):
        return super().details_query(request).options(
            selectinload(ProjectFile.project).selectinload(Project.user)
        )

    async def details_context(self, request: Request) -> dict[str, Any]:
        pk = request.path_params.get("pk")
        file_obj = None
        if pk and str(pk).isdigit():
            async with self.session_maker() as session:
                stmt = self.details_query(request)
                file_obj = (await session.execute(stmt)).scalars().first()
        if not file_obj:
            return {}
        resolved = resolve_project_file_path(file_obj)
        kind = classify_file_kind(file_obj.filename, file_obj.file_type or "")
        ext = Path(file_obj.filename or "").suffix.lower()
        cad_cached = ext == ".dxf" or bool(resolved and find_cached_dxf_for_dwg(resolved))
        return {
            "viewer_kind": kind,
            "viewer_ext": ext.lstrip(".").upper() or "FILE",
            "viewer_exists": resolved is not None,
            "viewer_cad_cached": cad_cached,
            "viewer_raw_url": f"/admin/project-file/raw/{file_obj.id}",
            "viewer_download_url": f"/admin/project-file/raw/{file_obj.id}?download=1",
            "viewer_preview_url": f"/admin/project-file/preview/{file_obj.id}",
        }

    async def _require_admin_file(self, request: Request, file_id: int) -> tuple[ProjectFile, Path]:
        if not await authentication_backend.authenticate(request):
            raise HTTPException(status_code=401, detail="Cần đăng nhập quản trị viên.")
        async with self.session_maker() as session:
            pfile = await session.get(ProjectFile, file_id)
        if not pfile:
            raise HTTPException(status_code=404, detail="Không tìm thấy tập tin.")
        resolved = resolve_project_file_path(pfile)
        if not resolved:
            raise HTTPException(status_code=404, detail="Tập tin vật lý không tồn tại trên máy chủ.")
        return pfile, resolved

    @expose("/raw/{file_id}", methods=["GET"])
    async def raw_file(self, request: Request):
        if not await authentication_backend.authenticate(request):
            return RedirectResponse(url="/admin/login", status_code=302)
        try:
            file_id = int(request.path_params["file_id"])
        except (KeyError, ValueError):
            raise HTTPException(status_code=404, detail="Tập tin không hợp lệ.")
        pfile, resolved = await self._require_admin_file(request, file_id)
        download = request.query_params.get("download") == "1"
        media_type = media_type_for_file(pfile.filename, pfile.file_type or "")
        return FileResponse(
            path=str(resolved),
            filename=pfile.filename,
            media_type=media_type,
            content_disposition_type="attachment" if download else "inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @expose("/preview/{file_id}", methods=["GET"])
    async def preview_file(self, request: Request):
        try:
            file_id = int(request.path_params["file_id"])
        except (KeyError, ValueError):
            raise HTTPException(status_code=404, detail="Tập tin không hợp lệ.")
        pfile, resolved = await self._require_admin_file(request, file_id)
        kind = classify_file_kind(pfile.filename, pfile.file_type or "")
        if kind == "cad":
            ext = resolved.suffix.lower()
            dxf_path = resolved if ext == ".dxf" else find_cached_dxf_for_dwg(resolved)
            if dxf_path is None and ext == ".dwg":
                if request.query_params.get("convert") != "1":
                    return JSONResponse({"status": "needs_conversion"})
                from app.services.ingestion.cad_parser import CadParserService
                try:
                    converted = await asyncio.to_thread(CadParserService.prepare_analysis_path, str(resolved))
                    dxf_path = Path(converted)
                except Exception as exc:
                    return JSONResponse({"status": "error", "detail": str(exc)}, status_code=422)
            try:
                svg_text = await asyncio.to_thread(render_dxf_fast_svg, dxf_path)
                return Response(
                    content=svg_text,
                    media_type="image/svg+xml",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
                )
            except Exception as exc:
                return JSONResponse({"status": "error", "detail": f"Không dựng được bản vẽ: {exc}"}, status_code=422)
        if kind == "spreadsheet":
            try:
                data = await asyncio.to_thread(build_spreadsheet_preview, resolved)
                return JSONResponse(data)
            except Exception as exc:
                return JSONResponse({"status": "error", "detail": str(exc)}, status_code=422)
        if kind == "text":
            text = await asyncio.to_thread(build_text_preview, resolved)
            return JSONResponse({"text": text})
        return JSONResponse({"status": "unsupported"})
