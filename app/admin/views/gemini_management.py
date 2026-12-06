from secrets import compare_digest, token_urlsafe

import httpx
from sqlalchemy import select
from sqladmin import BaseView, expose
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, RedirectResponse

from app.api.v1.endpoints.admin_helpers import (
    _call_anthropic, _call_antigravity, _call_codex, _call_google_gemini, _call_openai_compatible,
)
from app.models.ai_connection import AiConnection
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.models.system_setting import SystemSetting
from app.services.ai.gemini_direct import gemini_model_id, provider_rotation_key
from app.services.ai.provider_model_discovery import DEEPSEEK_API, DISCOVERABLE_PROVIDERS, discover_provider_models


class GeminiManagementView(BaseView):
    name = "Quản lý nhà cung cấp"
    icon = "fa-solid fa-star"
    category = "Cấu hình AI"

    def is_visible(self, request):
        return False

    @expose("/gemini", methods=["GET", "POST"])
    async def gemini_management(self, request):
        provider_id = request.query_params.get("provider", "google")
        fragment = request.query_params.get("fragment") == "1"
        return_url = request.url.replace_query_params(provider=provider_id, **({"fragment": "1"} if fragment else {}))
        csrf = request.session.setdefault("provider_management_csrf", token_urlsafe(32))
        thinking = "auto"
        message = ""
        checks = []
        error = ""
        open_add = False
        save_models = False
        async with self._admin_ref.session_maker() as db:
            provider = await db.get(AiProvider, provider_id)
            if provider is None:
                raise HTTPException(404, "Nhà cung cấp không tồn tại.")
            connections = list(await db.scalars(
                select(AiConnection).where(AiConnection.provider == provider_id)
                .order_by(AiConnection.priority, AiConnection.created_at.desc(), AiConnection.id)
            ))
            models = list(await db.scalars(
                select(AiProviderModel).where(AiProviderModel.provider_id == provider_id)
                .order_by(AiProviderModel.sort_order, AiProviderModel.id)
            ))
            policy = await db.scalar(select(SystemSetting).where(SystemSetting.key == provider_rotation_key(provider_id)))
            if request.method == "POST":
                form = await request.form()
                sent = form.get("csrf_token")
                if not isinstance(sent, str) or not compare_digest(csrf, sent):
                    raise HTTPException(403, "Hãy tải lại trang và thử lại.")
                action = form.get("action")
                connection = next((c for c in connections if str(c.id) == form.get("connection")), None)
                model = next((m for m in models if str(m.id) == form.get("model")), None)
                try:
                    if action == "add_connection":
                        if provider_id == "antigravity":
                            raise ValueError("Dùng luồng đăng nhập Google cho Antigravity.")
                        name = str(form.get("name", "")).strip()
                        api_key = str(form.get("api_key", "")).strip()
                        chosen_model = str(form.get("selected_model", "")).strip()
                        priority = str(form.get("priority", "1")).strip()
                        if not name or len(name) > 255 or not api_key or len(api_key) > 1000:
                            raise ValueError("Nhập tên kết nối và API key hợp lệ.")
                        if not priority.isascii() or not priority.isdecimal() or not 1 <= int(priority) <= 99:
                            raise ValueError("Độ ưu tiên phải từ 1 đến 99.")
                        if provider_id == "google":
                            if api_key.startswith(("1//", "ya29.", "sess-")):
                                raise ValueError("Gemini dùng API key từ Google AI Studio.")
                            if chosen_model:
                                chosen_model = gemini_model_id(chosen_model)
                        if len(chosen_model) > 255:
                            raise ValueError("Mã model tối đa 255 ký tự.")
                        db.add(AiConnection(
                            provider=provider_id, name=name, api_key=api_key, priority=int(priority),
                            selected_model=chosen_model or None, auth_type="api_key",
                        ))
                        await db.commit()
                        return RedirectResponse(return_url, status_code=303)
                    if action == "routing":
                        raw = str(form.get("sticky", "1"))
                        if not raw.isdecimal() or not 1 <= int(raw) <= 100:
                            raise ValueError("Số lượt giữ key phải từ 1 đến 100.")
                        if policy is None:
                            policy = SystemSetting(key=provider_rotation_key(provider_id))
                            db.add(policy)
                        policy.value = str(int(raw)) if form.get("rotation") else "0"
                        await db.commit()
                        return RedirectResponse(return_url, status_code=303)
                    if action == "toggle_connection" and connection:
                        connection.is_active = form.get("enabled") == "1"
                        await db.commit()
                        return RedirectResponse(return_url, status_code=303)
                    if action == "delete_connection" and connection:
                        await db.delete(connection)
                        await db.commit()
                        return RedirectResponse(return_url, status_code=303)
                    if action in {"toggle_model", "enable_all", "disable_all"}:
                        targets = [model] if action == "toggle_model" and model else models if action != "toggle_model" else []
                        for target in targets:
                            target.is_active = action == "enable_all" or form.get("enabled") == "1"
                        await db.commit()
                        return RedirectResponse(return_url, status_code=303)
                    if action == "add_model":
                        key = str(form.get("model_key", "")).strip()
                        label = str(form.get("label", "")).strip()
                        if provider_id == "google":
                            key = gemini_model_id(key)
                        if not key or len(key) > 255 or len(label) > 255:
                            raise ValueError("Nhập mã model hợp lệ và tên tối đa 255 ký tự.")
                        if any(existing.model_key == key for existing in models):
                            raise ValueError("Mã model đã có trong danh mục.")
                        db.add(AiProviderModel(provider_id=provider_id, model_key=key, label=label or key, is_active=False))
                        await db.commit()
                        return RedirectResponse(return_url, status_code=303)
                    if action == "sync" and connection and connection.api_key:
                        discovered = await discover_provider_models(provider_id, connection.api_key)
                        registered = {
                            m.model_key.removeprefix("models/").removeprefix("gemini/") if provider_id == "google" else m.model_key
                            for m in models
                        }
                        additions = [
                            AiProviderModel(provider_id=provider_id, model_key=key, label=label, is_active=False)
                            for key, label in discovered.items() if key not in registered
                        ]
                        db.add_all(additions)
                        await db.flush()
                        models.extend(additions)
                        save_models = bool(additions)
                        message = f"{provider.name} trả về {len(discovered)} model. Đã thêm {len(additions)} model ở trạng thái tắt."
                    elif action in {"test", "test_all", "test_model"}:
                        thinking = str(form.get("thinking", "auto"))
                        if thinking not in {"auto", "minimal", "low", "medium", "high", "xhigh"}:
                            raise ValueError("Mức thinking không hợp lệ.")
                        if action == "test_all":
                            targets = [(c, c.selected_model) for c in connections if c.is_active and c.api_key]
                        elif action == "test" and connection:
                            targets = [(connection, connection.selected_model)]
                        elif action == "test_model" and model:
                            key = next((c for c in connections if c.is_active and c.api_key), None)
                            targets = [(key, model.model_key)] if key else []
                        else:
                            targets = []
                        if not targets:
                            raise ValueError("Chưa có kết nối phù hợp để kiểm tra.")
                        for key, model_name in targets:
                            try:
                                if not key.api_key or not model_name:
                                    raise ValueError("Kết nối cần API key và model để kiểm tra.")
                                info = await check_provider(provider, key, model_name, thinking)
                                if not info["text"].strip():
                                    raise ValueError("API không trả về nội dung văn bản.")
                                checks.append((key.name, model_name, True, f"{info['latency_ms']} ms"))
                            except httpx.HTTPStatusError as exc:
                                checks.append((key.name, model_name, False, f"{provider.name} trả về HTTP {exc.response.status_code}."))
                            except httpx.RequestError:
                                checks.append((key.name, model_name, False, f"Không kết nối được với {provider.name}."))
                            except (ValueError, RuntimeError) as exc:
                                checks.append((key.name, model_name, False, str(exc)))
                        if request.headers.get("x-requested-with") == "fetch":
                            return JSONResponse({
                                "checks": [{"name": n, "model": m, "ok": ok, "detail": d} for n, m, ok, d in checks],
                            })
                    elif action != "sync":
                        raise HTTPException(400, "Thao tác không hợp lệ.")
                    else:
                        raise ValueError("Chọn kết nối có API key để đồng bộ.")
                except httpx.HTTPStatusError as exc:
                    error = f"{provider.name} trả về HTTP {exc.response.status_code} khi lấy danh sách model."
                except httpx.RequestError:
                    error = f"Không kết nối được với {provider.name}."
                except ValueError as exc:
                    error = str(exc)
                    open_add = action == "add_connection"
                    if request.headers.get("x-requested-with") == "fetch":
                        return JSONResponse({"error": error}, status_code=400)

            sticky = policy.value if policy and policy.value else "0"
            template = "ai/provider_management_panel.html" if fragment else "ai/gemini_management.html"
            response = await self.templates.TemplateResponse(request, template, {
                "title": provider.name, "csrf": csrf, "provider": provider, "connections": connections,
                "can_sync": provider_id in DISCOVERABLE_PROVIDERS, "thinking": thinking, "fragment": fragment, "open_add": open_add,
                "models": models, "sticky": sticky, "checks": checks, "message": message, "error": error,
            })
            if save_models:
                await db.commit()
            return response


async def check_provider(provider, connection, model: str, thinking: str):
    prompt = "Reply with OK."
    key = connection.api_key
    if provider.id == "google":
        return await _call_google_gemini(key, model, prompt, thinking=thinking)
    if provider.id == "anthropic":
        return await _call_anthropic(key, model, prompt)
    if provider.id == "deepseek":
        return await _call_openai_compatible(DEEPSEEK_API, key, model, prompt)
    if provider.id == "antigravity":
        return await _call_antigravity(key, model, prompt)
    if provider.id == "codex":
        return await _call_codex(key, model, prompt, base_url=provider.base_url)
    if not provider.base_url:
        raise ValueError("Nhà cung cấp chưa có địa chỉ API.")
    return await _call_openai_compatible(provider.base_url, key, model, prompt)
