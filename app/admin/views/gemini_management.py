import re
from secrets import compare_digest, token_urlsafe

import httpx
from sqlalchemy import select
from sqladmin import BaseView, expose
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, RedirectResponse

from app.api.v1.endpoints.admin_helpers import (
    _call_anthropic, _call_antigravity, _call_codex, _call_google_gemini, _call_openai_compatible,
)
from app.core.exceptions import AIVisionError
from app.models.ai_connection import AiConnection
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.models.system_setting import SystemSetting
from app.services.ai.gemini_direct import gemini_model_id, provider_rotation_key
from app.services.ai.model_capabilities import (
    CAPABILITY_META, ModelCapability, capability_meta, classify_model_capability, sort_models_by_capability,
)
from app.services.ai.nous_direct import (
    get_nous_active_token,
    is_nous_endpoint,
    poll_nous_device_token,
    request_nous_device_code,
)
from app.services.ai.kiro_direct import (
    KIRO_DEFAULT_MODEL, discover_kiro_models, prepare_kiro_connection, sync_kiro_catalog, test_kiro,
)
from app.services.ai.openrouter_direct import (
    is_openrouter_endpoint,
    load_provider_custom_headers,
    normalize_openrouter_model,
    reset_provider_custom_headers,
    save_provider_custom_headers,
    verify_openrouter_key,
)
from app.services.ai.provider_model_discovery import can_discover_provider, discover_provider_models, lookup_openrouter_model


def _supports_device_oauth(provider: AiProvider) -> bool:
    return is_nous_endpoint(getattr(provider, "base_url", "") or "")


def _supports_custom_headers(provider: AiProvider) -> bool:
    return (getattr(provider, "id", "") or "").lower() == "openrouter" or is_openrouter_endpoint(
        getattr(provider, "base_url", "") or ""
    )


def _is_nous_connection(connection: AiConnection) -> bool:
    return isinstance(connection.quotas, dict) and bool(connection.quotas.get("nous_refresh_token"))


class GeminiManagementView(BaseView):
    name = "Quản lý nhà cung cấp"
    icon = "fa-solid fa-star"
    category = "Cấu hình AI"

    def is_visible(self, request):
        return False

    @expose("/gemini", methods=["GET", "POST"])
    async def gemini_management(self, request):
        if request.method == "GET" and not request.query_params.get("fragment"):
            target = request.url_for("admin:view-provider_management")
            provider_param = request.query_params.get("provider", "google")
            return RedirectResponse(target.include_query_params(provider=provider_param), status_code=302)
        return await self.provider_management(request)

    @expose("/providers", methods=["GET", "POST"])
    async def provider_management(self, request):
        provider_id = request.query_params.get("provider", "")
        fragment = request.query_params.get("fragment") == "1"
        return_url = request.url.replace_query_params(provider=provider_id, **({"fragment": "1"} if fragment else {}))
        csrf = request.session.setdefault("provider_management_csrf", token_urlsafe(32))
        thinking = "auto"
        msg_code = request.query_params.get("msg", "")
        message = {
            "headers_saved": "Đã lưu Custom Headers.",
            "headers_reset": "Đã đặt lại Custom Headers mặc định.",
            "model_saved": "Đã lưu cấu hình model.",
        }.get(msg_code, "")
        checks = []
        error = ""
        open_add = False
        model_form = {"key": "", "label": "", "capability": "auto", "enabled": True}
        open_model_form = False
        save_models = False
        async with self._admin_ref.session_maker() as db:
            if not provider_id:
                first_prov = (await db.scalars(
                    select(AiProvider).order_by(AiProvider.sort_order, AiProvider.id).limit(1)
                )).first()
                provider_id = first_prov.id if first_prov else ""
            provider = await db.get(AiProvider, provider_id) if provider_id else None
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
            supports_headers = _supports_custom_headers(provider)
            custom_headers = await load_provider_custom_headers(db, provider_id) if supports_headers else {}
            if request.method == "POST":
                form = await request.form()
                sent = form.get("csrf_token")
                if not isinstance(sent, str) or not compare_digest(csrf, sent):
                    raise HTTPException(403, "Hãy tải lại trang và thử lại.")
                action = form.get("action")
                connection = next((c for c in connections if str(c.id) == form.get("connection")), None)
                model = next((m for m in models if str(m.id) == form.get("model")), None)
                try:
                    if action == "nous_device_code" and _supports_device_oauth(provider):
                        try:
                            device_info = await request_nous_device_code()
                            return JSONResponse(device_info)
                        except Exception as exc:
                            return JSONResponse({"error": str(exc) or type(exc).__name__}, status_code=502)
                    if action == "nous_poll_token" and _supports_device_oauth(provider):
                        device_code = str(form.get("device_code", "")).strip()
                        conn_name = str(form.get("name", "")).strip() or f"{provider.name} OAuth #{len(connections) + 1}"
                        saved_name = conn_name[:255]
                        if not device_code:
                            return JSONResponse({"status": "error", "detail": "Thiếu device_code."}, status_code=400)
                        try:
                            poll_res = await poll_nous_device_token(device_code)
                        except Exception as exc:
                            return JSONResponse({"status": "error", "detail": str(exc) or type(exc).__name__}, status_code=502)
                        if poll_res.get("status") == "authorized":
                            quotas = {
                                "nous_refresh_token": poll_res.get("refresh_token") or "",
                                "nous_expires_at": poll_res.get("expires_at") or "",
                            }
                            if poll_res.get("agent_key_id"):
                                quotas["nous_agent_key_id"] = poll_res["agent_key_id"]
                            if poll_res.get("agent_key_expires_at"):
                                quotas["nous_agent_key_expires_at"] = poll_res["agent_key_expires_at"]
                            new_conn = AiConnection(
                                provider=provider.id,
                                name=saved_name,
                                api_key=poll_res["api_key"],
                                priority=1,
                                auth_type="oauth",
                                is_active=True,
                                status="active",
                                quotas=quotas,
                            )
                            db.add(new_conn)
                            await db.commit()
                            return JSONResponse({"status": "authorized", "name": saved_name})
                        return JSONResponse(poll_res)
                    if action == "add_connection":
                        if provider.api_type == "antigravity_engine":
                            raise ValueError("Dùng luồng đăng nhập OAuth cho Antigravity.")
                        name = str(form.get("name", "")).strip()
                        api_key = str(form.get("api_key", "")).strip()
                        chosen_model = str(form.get("selected_model", "")).strip()
                        priority = str(form.get("priority", "1")).strip()
                        if not name or len(name) > 255 or not api_key or len(api_key) > 1000:
                            raise ValueError("Nhập tên kết nối và API key hợp lệ.")
                        if not priority.isascii() or not priority.isdecimal() or not 1 <= int(priority) <= 99:
                            raise ValueError("Độ ưu tiên phải từ 1 đến 99.")
                        if provider.api_type == "google_gemini":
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
                        capability = str(form.get("input_capability", "auto"))
                        enabled = form.get("model_enabled") == "1"
                        model_form = {"key": key, "label": label, "capability": capability, "enabled": enabled}
                        if provider.api_type == "google_gemini":
                            key = gemini_model_id(key)
                        elif supports_headers:
                            key = normalize_openrouter_model(re.sub(r"^https://openrouter\.ai/", "", key))
                            if not re.fullmatch(r"[a-zA-Z0-9][\w.-]*/[a-zA-Z0-9][\w.-]*(?::[\w.-]+)?", key, re.ASCII):
                                raise ValueError("Nhập mã OpenRouter theo dạng nhà-phát-hành/tên-model.")
                        if not key or len(key) > 255 or len(label) > 255:
                            raise ValueError("Nhập mã model hợp lệ và tên tối đa 255 ký tự.")
                        if capability != "auto" and capability not in CAPABILITY_META:
                            raise ValueError("Chọn loại đầu vào hợp lệ.")
                        existing = next((m for m in models if m.model_key == key), None)
                        detected = await lookup_openrouter_model(key) if supports_headers and capability == "auto" else None
                        input_capability = detected[1] if detected else None
                        if capability != "auto":
                            input_capability = capability
                        if existing is None:
                            existing = AiProviderModel(provider_id=provider_id, model_key=key)
                            db.add(existing)
                        existing.label = label or existing.label or (detected[0] if detected else key)
                        existing.is_active = enabled
                        existing.input_capability = input_capability
                        await db.commit()
                        return RedirectResponse(return_url.include_query_params(msg="model_saved"), status_code=303)
                    if action == "save_headers" and supports_headers:
                        names = form.getlist("header_name")
                        values = form.getlist("header_value")
                        custom_headers = await save_provider_custom_headers(db, provider_id, names, values)
                        target_url = return_url.include_query_params(msg="headers_saved")
                        return RedirectResponse(target_url, status_code=303)
                    if action == "reset_headers" and supports_headers:
                        custom_headers = await reset_provider_custom_headers(db, provider_id)
                        target_url = return_url.include_query_params(msg="headers_reset")
                        return RedirectResponse(target_url, status_code=303)
                    if action == "sync" and connection and connection.api_key and provider_id == "kiro":
                        catalog = await discover_kiro_models(await prepare_kiro_connection(connection))
                        if not catalog:
                            raise ValueError("Tài khoản Kiro chưa có model khả dụng.")
                        models = await sync_kiro_catalog(
                            db, catalog, prune=not any(c.is_active and c.id != connection.id for c in connections),
                        )
                        if connection.selected_model not in catalog:
                            available = [m for m in models if m.is_active and m.model_key in catalog]
                            if available:
                                preferred = next((m for m in available if m.model_key == KIRO_DEFAULT_MODEL), available[0])
                                connection.selected_model = preferred.model_key
                        save_models = True
                        message = f"Đã đồng bộ {len(catalog)} model từ Kiro."
                    elif action == "sync" and connection and connection.api_key:
                        if _is_nous_connection(connection):
                            sync_key = await get_nous_active_token(connection)
                            save_models = True
                        else:
                            sync_key = connection.api_key
                        if supports_headers:
                            await verify_openrouter_key(sync_key, headers=custom_headers)
                        input_capabilities: dict[str, ModelCapability] = {}
                        discovered = await discover_provider_models(provider, sync_key, input_capabilities=input_capabilities)
                        for existing in models:
                            detected_capability = input_capabilities.get(existing.model_key)
                            if existing.input_capability is None and detected_capability is not None:
                                existing.input_capability = detected_capability
                                save_models = True
                        registered = {
                            m.model_key.removeprefix("models/").removeprefix("gemini/") if provider.api_type == "google_gemini" else m.model_key
                            for m in models
                        }
                        additions = [
                            AiProviderModel(
                                provider_id=provider_id, model_key=key, label=label, is_active=False,
                                input_capability=input_capabilities.get(key),
                            )
                            for key, label in discovered.items() if key not in registered
                        ]
                        db.add_all(additions)
                        await db.flush()
                        models.extend(additions)
                        save_models = save_models or bool(additions)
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
                                if _is_nous_connection(key):
                                    await get_nous_active_token(key)
                                    save_models = True
                                info = await check_provider(provider, key, model_name, thinking)
                                if not info["text"].strip():
                                    raise ValueError("API không trả về nội dung văn bản.")
                                checks.append((key.name, model_name, True, f"{info['latency_ms']} ms"))
                            except httpx.HTTPStatusError as exc:
                                checks.append((key.name, model_name, False, f"{provider.name} trả về HTTP {exc.response.status_code}."))
                            except httpx.RequestError:
                                checks.append((key.name, model_name, False, f"Không kết nối được với {provider.name}."))
                            except (ValueError, RuntimeError, AIVisionError) as exc:
                                checks.append((key.name, model_name, False, str(exc)))
                        if request.headers.get("x-requested-with") == "fetch":
                            if save_models:
                                await db.commit()
                                save_models = False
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
                except (ValueError, AIVisionError) as exc:
                    error = str(exc)
                    open_add = action == "add_connection"
                    open_model_form = action == "add_model"
                    if request.headers.get("x-requested-with") == "fetch":
                        return JSONResponse({"error": error}, status_code=400)

            sticky = policy.value if policy and policy.value else "0"
            sorted_models = sort_models_by_capability(
                models,
                provider_fn=lambda m: provider_id,
                model_fn=lambda m: m.model_key,
                label_fn=lambda m: m.label or "",
                capability_fn=lambda m: m.input_capability,
            )
            model_caps = {
                m.id: capability_meta(classify_model_capability(
                    provider_id, m.model_key, m.label or "", configured=m.input_capability,
                ))
                for m in sorted_models
            }
            template = "ai/provider_management_panel.html" if fragment else "ai/provider_management.html"
            response = await self.templates.TemplateResponse(request, template, {
                "title": provider.name, "csrf": csrf, "provider": provider, "connections": connections,
                "can_sync": can_discover_provider(provider), "supports_device_oauth": _supports_device_oauth(provider),
                "supports_custom_headers": supports_headers, "custom_headers": list(custom_headers.items()),
                "thinking": thinking, "fragment": fragment, "open_add": open_add,
                "model_form": model_form, "open_model_form": open_model_form,
                "models": sorted_models, "model_caps": model_caps, "sticky": sticky, "checks": checks, "message": message, "error": error,
            })
            if save_models:
                await db.commit()
            return response


async def check_provider(provider, connection, model: str, thinking: str):
    prompt = "Reply with OK."
    if provider.id == "kiro":
        return await test_kiro(await prepare_kiro_connection(connection), model, prompt)
    key = connection.api_key
    api_type = (provider.api_type or "openai_compatible").strip().lower()
    if api_type == "google_gemini":
        return await _call_google_gemini(key, model, prompt, thinking=thinking)
    if api_type == "anthropic":
        return await _call_anthropic(key, model, prompt)
    if api_type == "antigravity_engine":
        return await _call_antigravity(key, model, prompt)
    if api_type == "openai_codex" or (key or "").strip().startswith("sess-") or "chatgpt.com/backend-api/codex" in (provider.base_url or ""):
        return await _call_codex(key, model, prompt, base_url=provider.base_url)
    if not provider.base_url:
        raise ValueError("Nhà cung cấp chưa có địa chỉ API.")
    return await _call_openai_compatible(provider.base_url, key, model, prompt)
