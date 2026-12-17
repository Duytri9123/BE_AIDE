import json
from typing import Optional

from sqladmin import BaseView, expose
from starlette.responses import JSONResponse

from app.admin.auth import authentication_backend
from app.db.session import AsyncSessionLocal
from app.services.activity_logger import log_activity
from app.services.branding_service import (
    get_branding,
    reset_branding,
    save_branding_upload,
    update_branding_fields,
)


def _current_admin_id(request) -> Optional[int]:
    token = request.session.get("token") if hasattr(request, "session") else None
    if token and str(token).isdigit():
        return int(token)
    return None


class BrandingView(BaseView):
    name = "Quản lý Logo & Thương hiệu"
    icon = "fa-solid fa-icons"
    category = "Cài đặt Hệ thống"

    @expose("/branding", methods=["GET"])
    async def branding_page(self, request):
        async with AsyncSessionLocal() as db:
            branding = await get_branding(db)
        return await self.templates.TemplateResponse(
            request,
            "system/branding.html",
            {"branding": branding},
        )

    @expose("/api/branding", methods=["GET"])
    async def api_get_branding(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        async with AsyncSessionLocal() as db:
            return JSONResponse(await get_branding(db))

    @expose("/api/branding", methods=["POST"])
    async def api_update_branding(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"detail": "Dữ liệu không hợp lệ"}, status_code=400)

        async with AsyncSessionLocal() as db:
            updated = await update_branding_fields(db, payload if isinstance(payload, dict) else {})
            try:
                await log_activity(
                    db=db,
                    action="Cập nhật thông tin thương hiệu & logo hệ thống",
                    user_id=_current_admin_id(request),
                    entity_type="Hệ thống",
                    details={"site_name": updated.get("site_name")},
                    create_notification=False,
                    notify_pusher=False,
                )
            except Exception:
                pass
            return JSONResponse({"ok": True, "branding": updated})

    @expose("/api/branding/upload", methods=["POST"])
    async def api_upload_logo(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        try:
            form = await request.form()
            slot = str(form.get("slot") or "").strip()
            upload = form.get("file")
            if not upload or not hasattr(upload, "read"):
                return JSONResponse({"detail": "Vui lòng chọn tệp logo để tải lên."}, status_code=400)
            content = await upload.read()
            filename = getattr(upload, "filename", "logo.png") or "logo.png"

            async with AsyncSessionLocal() as db:
                updated = await save_branding_upload(db, slot, filename, content)
                try:
                    slot_labels = {
                        "client_logo": "Logo Client App",
                        "admin_logo": "Logo Admin",
                        "favicon": "Favicon / Biểu tượng",
                    }
                    await log_activity(
                        db=db,
                        action=f"Tải lên {slot_labels.get(slot, slot)} mới",
                        user_id=_current_admin_id(request),
                        entity_type="Hệ thống",
                        details={"slot": slot, "filename": filename},
                        create_notification=False,
                        notify_pusher=False,
                    )
                except Exception:
                    pass
                return JSONResponse({"ok": True, "branding": updated})
        except ValueError as ve:
            return JSONResponse({"detail": str(ve)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"detail": f"Không thể lưu logo: {exc}"}, status_code=500)

    @expose("/api/branding/reset", methods=["POST"])
    async def api_reset_logo(self, request):
        if not await authentication_backend.authenticate(request):
            return JSONResponse({"detail": "Chưa đăng nhập quản trị"}, status_code=401)
        slot = None
        try:
            body = await request.body()
            if body:
                data = json.loads(body.decode("utf-8"))
                slot = data.get("slot")
        except Exception:
            slot = None

        async with AsyncSessionLocal() as db:
            updated = await reset_branding(db, slot=slot)
            try:
                await log_activity(
                    db=db,
                    action=f"Khôi phục logo mặc định ({slot or 'tất cả'})",
                    user_id=_current_admin_id(request),
                    entity_type="Hệ thống",
                    create_notification=False,
                    notify_pusher=False,
                )
            except Exception:
                pass
            return JSONResponse({"ok": True, "branding": updated})
