"""
Admin helper API routes - Test AI connections & Models.
Provides live testing of API Keys and Model outputs with latency measurement.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from sqlalchemy.orm import raiseload
from pydantic import BaseModel, Field
from typing import Optional, List
import httpx
import time
import json
import os
import uuid
import re
from html import escape

from app.db.session import get_db
from app.api.deps import get_current_admin_session_or_token
from app.models.ai_connection import AiConnection
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.core.config import settings
from app.services.ai.vision_analyzer import (
    _load_json_system_setting,
    _resolve_top_active_model,
    antigravity_thinking_config,
    resolve_antigravity_model,
)
from app.services.ai.web_search_service import WebSearchService
from app.services.ai.token_refresh_service import TokenRefreshService
from app.services.ai.oauth_state import create_state, consume_state
from app.services.ai.kiro_direct import KIRO_PROXY_BASE_URL
from app.models.user import User

router = APIRouter(prefix="/admin-api", tags=["Admin Helpers"], dependencies=[Depends(get_current_admin_session_or_token)])
oauth_callback_router = APIRouter(prefix="/admin-api", tags=["Admin Helpers"])


class CredentialCheckRequest(BaseModel):
    provider_id: str
    api_key: str


@router.post("/verify-provider-key")
async def verify_provider_key(payload: CredentialCheckRequest, db: AsyncSession = Depends(get_db)):
    from app.services.ai.openrouter_direct import get_openrouter_headers, is_openrouter_endpoint, verify_openrouter_key
    from app.services.ai.provider_model_discovery import discover_provider_models

    api_key = payload.api_key.strip()
    if not api_key or len(api_key) > 1000:
        raise HTTPException(400, "Nhập API key hợp lệ.")
    provider = await db.get(AiProvider, payload.provider_id)
    try:
        if payload.provider_id == "openrouter" or (provider and is_openrouter_endpoint(provider.base_url or "")):
            or_headers = await get_openrouter_headers(db)
            await verify_openrouter_key(api_key, headers=or_headers)
        models = await discover_provider_models(provider or payload.provider_id, api_key)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (400, 401, 403):
            raise HTTPException(400, f"Nhà cung cấp từ chối key hoặc quyền liệt kê model (HTTP {status}).") from exc
        if status == 429:
            raise HTTPException(429, "Nhà cung cấp đang giới hạn yêu cầu. Thử lại sau.") from exc
        raise HTTPException(502, f"Nhà cung cấp trả về HTTP {status} khi tải danh mục.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, "Không kết nối được với nhà cung cấp.") from exc
    return {"models": [{"id": model_id, "label": label} for model_id, label in models.items()]}
ANTIGRAVITY_REDIRECT_URI = "http://localhost:8000/api/v1/admin-api/antigravity/callback"


class TestConnectionRequest(BaseModel):
    connection_id: Optional[str] = None
    provider_id: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    prompt: Optional[str] = None
    base_url: Optional[str] = None
    auth_type: Optional[str] = None


class TestConnectionResponse(BaseModel):
    success: bool
    message: str
    provider: Optional[str] = None
    model_used: Optional[str] = None
    response_text: Optional[str] = None
    latency_ms: Optional[int] = None


class DetectKeyRequest(BaseModel):
    raw_key: Optional[str] = None
    key: Optional[str] = None

    def get_raw_key(self) -> str:
        return (self.raw_key or self.key or "").strip()


class DetectKeyResponse(BaseModel):
    detected: bool
    provider_id: Optional[str] = None
    provider: Optional[str] = None
    provider_name: Optional[str] = None
    auth_type: Optional[str] = None
    format_name: str
    suggested_model: Optional[str] = None
    base_url: Optional[str] = None
    note: Optional[str] = None

    def __init__(self, **data):
        if "provider_id" in data and "provider" not in data:
            data["provider"] = data["provider_id"]
        elif "provider" in data and "provider_id" not in data:
            data["provider_id"] = data["provider"]
        super().__init__(**data)


async def _refresh_google_oauth_token(refresh_token: str, client_id: str = None, client_secret: str = None) -> str:
    """Đổi Google OAuth Refresh Token (1//...) lấy Access Token (ya29...) mới nhất qua TokenRefreshService."""
    return await TokenRefreshService.get_active_token(refresh_token, client_id=client_id, client_secret=client_secret)


async def _call_openai_compatible(base_url: str, api_key: str, model: str, prompt: str) -> dict:
    from app.services.ai.nous_direct import apply_nous_attribution, is_nous_endpoint, normalize_nous_model
    from app.services.ai.openrouter_direct import get_openrouter_headers, is_openrouter_endpoint, normalize_openrouter_model
    from app.services.ai.kiro_direct import (
        build_kiro_headers, get_kiro_active_token, is_kiro_endpoint, normalize_kiro_model,
    )

    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if is_kiro_endpoint(url):
        active_token = await get_kiro_active_token(api_key)
        headers = build_kiro_headers(active_token)
        req_model = normalize_kiro_model(model)
    elif is_openrouter_endpoint(url):
        headers = {**(await get_openrouter_headers()), **headers}
        req_model = normalize_openrouter_model(model)
    elif is_nous_endpoint(url):
        req_model = normalize_nous_model(model)
    else:
        req_model = model
    payload = apply_nous_attribution({
        "model": req_model,
        "messages": [{"role": "user", "content": prompt}],
    }, url)
    start = time.time()
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        elapsed = int((time.time() - start) * 1000)
        if not resp.is_success:
            try:
                err_data = resp.json()
                err_msg = err_data.get("error", {}).get("message") or err_data.get("message") or resp.text[:250]
            except Exception:
                err_msg = resp.text[:250]
            if resp.status_code == 400:
                raise ValueError(f"HTTP 400: {err_msg}")
            resp.raise_for_status()
        data = resp.json()
        text = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        return {"text": text, "latency_ms": elapsed}


ANTIGRAVITY_IDE_USER_AGENT = "antigravity/ide/2.11.0 darwin/arm64"
CODEX_CLI_USER_AGENT = "codex_cli_rs/0.154.0"


async def _call_antigravity(api_key: str, model: str, prompt: str) -> dict:
    start = time.time()
    clean_key = api_key.strip()

    # 1. Đổi refresh token 1//... sang access token ya29... nếu cần
    if clean_key.startswith("1//"):
        active_token = await TokenRefreshService.get_active_token(clean_key)
    else:
        active_token = clean_key
    auth_header = active_token if active_token.lower().startswith("bearer ") else f"Bearer {active_token}"

    # 2. Xử lý model chuẩn cho Google Antigravity
    target_model = await resolve_antigravity_model(model)
    if not target_model or target_model.startswith("ag/"):
        fallback = await _resolve_top_active_model("antigravity")
        if not fallback:
            raise RuntimeError("Chưa cấu hình model hoạt động cho Antigravity trong Admin.")
        target_model = await resolve_antigravity_model(fallback)

    url = "https://daily-cloudcode-pa.googleapis.com/v1internal:generateContent"
    headers = {
        "Authorization": auth_header,
        "Content-Type": "application/json",
        "User-Agent": ANTIGRAVITY_IDE_USER_AGENT,
        "x-request-source": "local",
    }
    # Lấy Google Cloud Project ID thực tế qua loadCodeAssist
    pid = "aicode-consumers"
    try:
        real_pid = await TokenRefreshService.get_project_id(clean_key)
        if real_pid:
            pid = real_pid
    except Exception:
        pass

    payload = {
        "project": pid,
        "model": target_model,
        "userAgent": "antigravity",
        "requestType": "agent",
        "requestId": f"agent/{uuid.uuid4()}/{int(time.time() * 1000)}/{uuid.uuid4()}/1",
        "request": {
            "sessionId": f"-{int(time.time() * 1000)}",
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": 150,
                "temperature": 0.2,
                "thinkingConfig": antigravity_thinking_config(
                    model, overrides=await _load_json_system_setting("ai_model_thinking_configs")
                ),
            }
        }
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as client:
        resp = await client.post(url, headers=headers, json=payload)
        elapsed = int((time.time() - start) * 1000)
        if resp.status_code == 401:
            raise RuntimeError("HTTP 401: Antigravity OAuth Bearer token không hợp lệ hoặc đã hết hạn.")
        elif resp.status_code == 429:
            raise RuntimeError(f"HTTP 429 (Antigravity): Vượt quá giới hạn request cho model '{target_model}'.")
        resp.raise_for_status()
        data = resp.json()
        resp_obj = data.get("response", data)
        candidates = resp_obj.get("candidates", [])
        if candidates and "content" in candidates[0]:
            parts = candidates[0]["content"].get("parts", [])
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text"))
        else:
            text = str(data)
        return {"text": text, "latency_ms": elapsed}


async def _call_codex(api_key: str, model: str, prompt: str, base_url: Optional[str] = None) -> dict:
    clean_key = api_key.strip()
    platform_key = clean_key.startswith("sk-")
    if platform_key:
        endpoint = base_url if base_url and "backend-api/codex" not in base_url else "https://api.openai.com/v1"
    if platform_key and "codex" not in model.lower():
        return await _call_openai_compatible(endpoint, clean_key, model, prompt)

    start = time.time()
    codex_url = (endpoint if platform_key else base_url or "https://chatgpt.com/backend-api/codex/responses").rstrip("/")
    if not codex_url.endswith("/responses"):
        codex_url = f"{codex_url}/responses"

    auth_header = clean_key if clean_key.lower().startswith("bearer ") else f"Bearer {clean_key}"
    headers = {
        "Authorization": auth_header,
        "Content-Type": "application/json",
        "User-Agent": CODEX_CLI_USER_AGENT,
        "originator": "codex_cli_rs",
        "session_id": f"sess-{uuid.uuid4().hex[:12]}",
    }
    payload = {
        "model": model,
        "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}],
        "store": False,
        "stream": False,
        "instructions": "You are an expert AI assistant specializing in CAD drawings and BOM extraction.",
        "reasoning": {"effort": "low", "summary": "auto"},
        "include": ["reasoning.encrypted_content"]
    }
    if platform_key:
        headers = {"Authorization": auth_header, "Content-Type": "application/json"}
        payload.pop("reasoning")
        payload.pop("include")
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as client:
        resp = await client.post(codex_url, headers=headers, json=payload)
        elapsed = int((time.time() - start) * 1000)
        resp_text = resp.text
        if "selected model is at capacity" in resp_text.lower():
            raise RuntimeError(f"HTTP 429 (Codex): Mô hình '{model}' hiện đang quá tải (at capacity).")
        if resp.status_code == 401:
            raise RuntimeError("HTTP 401: Codex OAuth Token không hợp lệ hoặc đã hết hạn.")
        elif resp.status_code == 429:
            raise RuntimeError("HTTP 429: Vượt quá giới hạn rate limit OpenAI Codex.")
        resp.raise_for_status()
        data = resp.json()
        if "output" in data and isinstance(data["output"], list):
            for item in data["output"]:
                if item.get("type") == "message":
                    parts = item.get("content", [])
                    text = "".join(p.get("text", "") for p in parts if p.get("type") in ("output_text", "text"))
                    if text:
                        return {"text": text, "latency_ms": elapsed}
        if "choices" in data and len(data["choices"]) > 0:
            text = data["choices"][0]["message"]["content"]
            return {"text": text, "latency_ms": elapsed}
        return {"text": str(data), "latency_ms": elapsed}


async def _call_google_gemini(api_key: str, model: str, prompt: str, *, thinking: str = "auto") -> dict:
    from app.services.ai.gemini_direct import GEMINI_API, gemini_model_id

    start = time.monotonic()
    cleaned_model = gemini_model_id(model or "")
    url = f"{GEMINI_API}/models/{cleaned_model}:generateContent"
    gen_config = {
        "maxOutputTokens": 150,
        "temperature": 0.2,
    }
    if thinking != "auto":
        if thinking not in {"minimal", "low", "medium", "high", "xhigh"}:
            raise ValueError("Mức thinking không hợp lệ.")
        gen_config["thinkingConfig"] = {"thinkingLevel": "extra_high" if thinking == "xhigh" else thinking}
        gen_config["maxOutputTokens"] = 2048
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_config
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as client:
        resp = await client.post(url, json=payload, headers={"x-goog-api-key": api_key.strip()})
        elapsed = int((time.monotonic() - start) * 1000)
        if resp.status_code == 200:
            data = resp.json()
            candidates = data.get("candidates", [])
            if candidates and "content" in candidates[0]:
                parts = candidates[0]["content"].get("parts", [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            else:
                text = ""
            if not text:
                raise ValueError("Google Gemini không trả về nội dung văn bản.")
            return {"text": text, "latency_ms": elapsed}
        elif resp.status_code == 429:
            retry_note = ""
            try:
                err_j = resp.json()
                msg = err_j.get("error", {}).get("message", "")
                for line in msg.split("\n"):
                    if "Please retry in" in line or "Quota exceeded" in line:
                        retry_note = f" ({line.strip()})"
                        break
            except Exception:
                pass
            raise RuntimeError(f"HTTP 429 (Model '{model}'): Vượt quá giới hạn hạn ngạch Google API{retry_note.replace(api_key.strip(), "[ẩn]")}. Vui lòng thử lại sau.")
        elif resp.status_code == 404:
            raise RuntimeError(f"HTTP 404 (Model '{model}'): Mô hình không tồn tại hoặc không được hỗ trợ trên Google API Key này.")
        elif resp.status_code == 400 and thinking != "auto":
            raise RuntimeError("HTTP 400: Google từ chối yêu cầu với mức thinking đã chọn. Thử Auto cho model này.")
        elif resp.status_code == 401:
            raise RuntimeError("HTTP 401: API Key không hợp lệ hoặc đã hết hạn.")
        elif resp.status_code == 503:
            raise RuntimeError(f"HTTP 503 (Model '{model}'): Google Gemini API quá tải hoặc tạm thời không khả dụng (High Demand). Vui lòng thử lại sau.")
        else:
            resp.raise_for_status()


async def _call_anthropic(api_key: str, model: str, prompt: str) -> dict:
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 150,
        "messages": [{"role": "user", "content": prompt}]
    }
    start = time.time()
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
        elapsed = int((time.time() - start) * 1000)
        resp.raise_for_status()
        data = resp.json()
        content = data.get("content", [])
        text = content[0].get("text", "") if content else ""
        return {"text": text, "latency_ms": elapsed}


async def _get_top_provider_model(db: AsyncSession, provider_id: Optional[str]) -> Optional[str]:
    """Lấy model ưu tiên cao nhất (#1) đang bật của provider từ bảng AiProviderModel."""
    if not provider_id:
        return None
    res = await db.execute(
        select(AiProviderModel.model_key)
        .where(AiProviderModel.provider_id == provider_id, AiProviderModel.is_active == True)
        .order_by(AiProviderModel.sort_order.asc(), AiProviderModel.id.asc())
        .limit(1)
    )
    model_key = res.scalar_one_or_none()
    return model_key.strip() if isinstance(model_key, str) and model_key.strip() else None


@router.post("/test-connection", response_model=TestConnectionResponse)
async def test_ai_connection(
    req: TestConnectionRequest,
    db: AsyncSession = Depends(get_db)
):
    """Test một AI Connection hoặc Provider + API Key trực tiếp"""
    api_key = req.api_key
    provider_id = req.provider_id
    model = req.model

    # 1. Nếu truyền connection_id, lấy từ DB
    if req.connection_id:
        conn_id_val = req.connection_id
        if isinstance(conn_id_val, str):
            try:
                conn_id_val = uuid.UUID(conn_id_val)
            except Exception:
                pass
        result = await db.execute(
            select(AiConnection).where(AiConnection.id == conn_id_val)
        )
        conn = result.scalar_one_or_none()
        if not conn:
            raise HTTPException(status_code=404, detail="Không tìm thấy connection")
        if not api_key:
            if isinstance(conn.quotas, dict) and conn.quotas.get("nous_refresh_token"):
                from app.services.ai.nous_direct import get_nous_active_token
                api_key = await get_nous_active_token(conn)
                await db.commit()
            else:
                api_key = conn.api_key
        if not provider_id:
            provider_id = conn.provider
        if not model:
            if conn.selected_model:
                model = conn.selected_model
            else:
                model = await _get_top_provider_model(db, conn.provider) or ""

    # 2. Lấy thông tin Provider từ DB
    provider = None
    if provider_id:
        prov_result = await db.execute(
            select(AiProvider).where(AiProvider.id == provider_id)
        )
        provider = prov_result.scalar_one_or_none()

    if not provider and provider_id:
        # Fallback provider resolution
        provider_name = provider_id.title()
    else:
        provider_name = provider.name if provider else "AI Provider"

    # 3. Kiểm tra tính tương thích giữa Model và Provider
    # Tránh trường hợp model của provider cũ bị gửi nhầm (vd: gemini-2.5-flash khi chuyển sang Antigravity/OpenAI)
    if provider_id and provider_id != "google" and model:
        m_match = await db.execute(
            select(AiProviderModel).where(
                AiProviderModel.provider_id == provider_id,
                AiProviderModel.model_key == model
            )
        )
        if not m_match.scalar_one_or_none():
            # Model không thuộc provider này. Kiểm tra xem nó có phải của provider khác không
            other_m = await db.execute(
                select(AiProviderModel).where(
                    AiProviderModel.provider_id != provider_id,
                    AiProviderModel.model_key == model
                )
            )
            is_other_prov_model = other_m.scalar_one_or_none() is not None
            is_format_mismatch = (provider_id == "antigravity" and not model.startswith("ag/")) or (provider_id == "openai" and "gemini" in model.lower()) or (provider_id == "google" and ("claude" in model.lower() or "gpt" in model.lower() or model.startswith("ag/")))

            if is_other_prov_model or is_format_mismatch:
                top_key = await _get_top_provider_model(db, provider_id)
                if top_key:
                    model = top_key

    if not model and provider_id:
        model = await _get_top_provider_model(db, provider_id) or ""

    # 4. Kiểm tra API Key (tự động lấy từ DB AiConnection nếu có, ưu tiên priority)
    if not api_key and provider_id:
        conn_res = await db.execute(
            select(AiConnection)
            .where(AiConnection.provider == provider_id, AiConnection.is_active == True)
            .order_by(AiConnection.priority.asc(), AiConnection.created_at.desc())
        )
        active_conn = conn_res.scalars().first()
        if not active_conn:
            conn_res = await db.execute(
                select(AiConnection)
                .where(AiConnection.provider == provider_id)
                .order_by(AiConnection.priority.asc(), AiConnection.created_at.desc())
            )
            active_conn = conn_res.scalars().first()
        if active_conn and active_conn.api_key:
            if isinstance(active_conn.quotas, dict) and active_conn.quotas.get("nous_refresh_token"):
                from app.services.ai.nous_direct import get_nous_active_token
                api_key = await get_nous_active_token(active_conn)
                await db.commit()
            else:
                api_key = active_conn.api_key

    if not api_key:
        # Kiểm tra env key
        if provider_id in ("google", "antigravity") and os.getenv("GEMINI_API_KEY"):
            api_key = os.getenv("GEMINI_API_KEY")
        elif provider_id == "openai" and os.getenv("OPENAI_API_KEY"):
            api_key = os.getenv("OPENAI_API_KEY")
        elif provider_id == "anthropic" and os.getenv("ANTHROPIC_API_KEY"):
            api_key = os.getenv("ANTHROPIC_API_KEY")
        elif provider_id == "deepseek" and os.getenv("DEEPSEEK_API_KEY"):
            api_key = os.getenv("DEEPSEEK_API_KEY")
        elif provider_id == "openrouter" and os.getenv("OPENROUTER_API_KEY"):
            api_key = os.getenv("OPENROUTER_API_KEY")
        elif provider_id == "groq" and os.getenv("GROQ_API_KEY"):
            api_key = os.getenv("GROQ_API_KEY")
        elif provider_id == "nvidia" and os.getenv("NVIDIA_API_KEY"):
            api_key = os.getenv("NVIDIA_API_KEY")

    if not api_key:
        return TestConnectionResponse(
            success=False,
            provider=provider_name,
            model_used=model,
            message="Chưa cấu hình API Key. Vui lòng thêm API Key cho nhà cung cấp này trước khi kiểm tra."
        )

    # 5. Xác định phương thức gọi dựa trên api_type hoặc provider
    api_type = provider.api_type if provider else ("google_gemini" if provider_id == "google" else "openai_compatible")
    base_url = (req.base_url.strip() if (req.base_url and req.base_url.strip()) else None) or (provider.base_url if provider and provider.base_url else settings.AI_COMPATIBLE_DEFAULT_BASE_URL)

    # Xử lý tự động làm mới nếu là Google OAuth Refresh Token (bắt đầu bằng 1//)
    was_refreshed = False
    if api_key and api_key.strip().startswith("1//"):
        try:
            active_token = await _refresh_google_oauth_token(api_key.strip())
            if active_token:
                api_key = active_token
                was_refreshed = True
        except Exception as ref_err:
            return TestConnectionResponse(
                success=False,
                provider=provider_name,
                model_used=model,
                message=f"Lỗi làm mới Google OAuth Refresh Token: {str(ref_err)}"
            )

    prompt = req.prompt or settings.AI_CONNECTION_TEST_PROMPT

    if not model and api_type != "google_gemini":
        from app.services.ai.provider_model_discovery import can_discover_provider, discover_provider_models

        if can_discover_provider(provider) or (api_type in {"openai_compatible", "anthropic"} and base_url):
            try:
                discovered = await discover_provider_models(
                    provider or provider_id,
                    api_key,
                    api_type=api_type,
                    base_url=base_url,
                )
                model = next(iter(discovered.keys()), "")
            except Exception:
                model = ""
        if not model:
            return TestConnectionResponse(
                success=False,
                provider=provider_name,
                model_used="",
                message=f"Nhà cung cấp {provider_name} chưa có model nào được kích hoạt. Vui lòng đồng bộ hoặc chọn model trước khi kiểm tra.",
            )

    try:
        if api_type == "antigravity_engine":
            result_data = await _call_antigravity(api_key, model, prompt)
        elif api_type == "openai_codex" or (api_key and api_key.strip().startswith("sess-")) or "chatgpt.com/backend-api/codex" in (base_url or ""):
            result_data = await _call_codex(api_key, model, prompt, base_url=base_url)
        elif api_type == "google_gemini":
            if not model:
                from app.services.ai.gemini_direct import list_gemini_models

                available = await list_gemini_models(api_key)
                model = next((item for item in available if item.startswith("gemini-")), "")
                if not model:
                    raise ValueError("Google không trả về model Gemini khả dụng cho key này.")
            result_data = await _call_google_gemini(api_key, model, prompt)
        elif api_type == "anthropic":
            result_data = await _call_anthropic(api_key, model, prompt)
        else:
            # openai_compatible (OpenAI, DeepSeek, OpenRouter, Nous, Groq, Mistral, Ollama, xAI, Custom, etc.)
            result_data = await _call_openai_compatible(base_url, api_key, model, prompt)

        success_msg = f"Đã làm mới OAuth Token và kết nối thành công với {provider_name}!" if was_refreshed else f"Kết nối thành công với {provider_name}!"
        return TestConnectionResponse(
            success=True,
            message=success_msg,
            provider=provider_name,
            model_used=model,
            response_text=result_data["text"].strip(),
            latency_ms=result_data["latency_ms"],
        )

    except httpx.HTTPStatusError as e:
        error_msg = f"HTTP {e.response.status_code}"
        try:
            err_json = e.response.json()
            if "error" in err_json:
                err_detail = err_json["error"]
                if isinstance(err_detail, dict):
                    error_msg += f": {err_detail.get('message', str(err_detail))}"
                else:
                    error_msg += f": {err_detail}"
            elif "message" in err_json:
                error_msg += f": {err_json['message']}"
        except Exception:
            error_msg += f": {e.response.text[:200]}"

        return TestConnectionResponse(
            success=False,
            provider=provider_name,
            model_used=model,
            message=f"Lỗi phản hồi từ nhà cung cấp ({error_msg})",
        )
    except httpx.ConnectError:
        return TestConnectionResponse(
            success=False,
            provider=provider_name,
            model_used=model,
            message=f"Không thể kết nối tới máy chủ {base_url}. Vui lòng kiểm tra địa chỉ mạng hoặc endpoint.",
        )
    except httpx.TimeoutException:
        return TestConnectionResponse(
            success=False,
            provider=provider_name,
            model_used=model,
            message=f"Yêu cầu tới {provider_name} bị quá thời gian chờ (Timeout sau 25s).",
        )
    except Exception as e:
        return TestConnectionResponse(
            success=False,
            provider=provider_name,
            model_used=model,
            message=f"Lỗi kết nối: {str(e)[:300]}",
        )


@router.get("/connections-by-provider/{provider_id}")
async def get_connections_by_provider(provider_id: str, db: AsyncSession = Depends(get_db)):
    """Lấy danh sách connections của một provider cụ thể theo thứ tự ưu tiên"""
    result = await db.execute(
        select(AiConnection)
        .where(AiConnection.provider == provider_id)
        .order_by(AiConnection.priority.asc(), AiConnection.created_at.desc())
    )
    connections = result.scalars().all()
    return [
        {
            "id": c.id,
            "name": c.name,
            "provider": c.provider,
            "selected_model": c.selected_model,
            "priority": c.priority,
            "api_key_masked": (c.api_key[:8] + "..." + c.api_key[-4:]) if c.api_key and len(c.api_key) > 12 else (c.api_key or ""),
            "has_key": bool(c.api_key),
            "is_active": c.is_active,
            "status": c.status,
            "last_error_at": c.last_error_at.isoformat() if c.last_error_at else None,
            "last_error_message": c.last_error_message,
        }
        for c in connections
    ]


@router.get("/provider-models/{provider_id}")
async def get_provider_models_admin(provider_id: str, db: AsyncSession = Depends(get_db)):
    """Lấy models của một provider sắp theo thứ tự ưu tiên (sort_order)"""
    result = await db.execute(
        select(AiProviderModel)
        .where(AiProviderModel.provider_id == provider_id)
        .order_by(AiProviderModel.sort_order, AiProviderModel.id)
    )
    models = result.scalars().all()
    return [{"model_key": m.model_key, "label": m.label, "is_active": m.is_active, "sort_order": m.sort_order} for m in models]


class UpdateModelPriorityRequest(BaseModel):
    sort_order: int


@router.post("/provider-models/{model_id}/priority")
async def update_model_priority(
    model_id: int,
    req: UpdateModelPriorityRequest,
    db: AsyncSession = Depends(get_db)
):
    """Cập nhật thứ tự ưu tiên (sort_order) cho một Model AI"""
    result = await db.execute(
        select(AiProviderModel).where(AiProviderModel.id == model_id)
    )
    model_obj = result.scalar_one_or_none()
    if not model_obj:
        raise HTTPException(status_code=404, detail="Không tìm thấy model")

    model_obj.sort_order = req.sort_order
    await db.commit()
    return {"success": True, "id": model_id, "sort_order": req.sort_order}


class ReorderModelItem(BaseModel):
    id: int
    sort_order: int


class ReorderModelsRequest(BaseModel):
    items: List[ReorderModelItem]


@router.post("/provider-models/reorder")
async def reorder_provider_models(
    req: ReorderModelsRequest,
    db: AsyncSession = Depends(get_db)
):
    """Cập nhật thứ tự ưu tiên (sort_order) cho nhiều Model AI cùng lúc qua kéo thả"""
    for item in req.items:
        await db.execute(
            update(AiProviderModel)
            .where(AiProviderModel.id == item.id)
            .values(sort_order=item.sort_order)
        )
    await db.commit()
    return {"success": True, "updated_count": len(req.items)}


class ToggleConnectionActiveRequest(BaseModel):
    is_active: bool


@router.post("/connections/{connection_id}/toggle-active")
async def toggle_connection_active(
    connection_id: str,
    req: ToggleConnectionActiveRequest,
    db: AsyncSession = Depends(get_db)
):
    """Bật / Tắt một AiConnection trực tiếp từ danh sách card"""
    try:
        conn_uuid = uuid.UUID(connection_id) if isinstance(connection_id, str) else connection_id
    except Exception:
        raise HTTPException(status_code=400, detail="Mã kết nối không hợp lệ")

    result = await db.execute(select(AiConnection).where(AiConnection.id == conn_uuid))
    conn = result.scalar_one_or_none()
    if not conn:
        raise HTTPException(status_code=404, detail="Không tìm thấy kết nối")

    conn.is_active = req.is_active
    await db.commit()
    return {"success": True, "id": str(conn.id), "is_active": conn.is_active}


class TestWebSearchRequest(BaseModel):
    query: str
    provider_id: Optional[str] = "antigravity"
    connection_id: Optional[str] = None
    model: Optional[str] = None
    max_results: Optional[int] = 5


class TestWebSearchResponse(BaseModel):
    success: bool
    provider: str
    query: str
    answer: str
    results: List[dict]
    latency_ms: int
    error: Optional[str] = None


@router.post("/test-websearch", response_model=TestWebSearchResponse)
async def test_web_search(
    req: TestWebSearchRequest,
    db: AsyncSession = Depends(get_db)
):
    """Kiểm tra tìm kiếm trực tuyến và AI Grounding qua WebSearchService."""
    provider_id = (req.provider_id or "antigravity").lower().strip()
    api_key = None
    model = req.model
    base_url = None

    # Lấy API Key từ connection nếu có connection_id
    if req.connection_id:
        conn_id_val = req.connection_id
        if isinstance(conn_id_val, str):
            try:
                conn_id_val = uuid.UUID(conn_id_val)
            except Exception:
                pass
        result = await db.execute(select(AiConnection).where(AiConnection.id == conn_id_val))
        conn = result.scalar_one_or_none()
        if conn:
            api_key = conn.api_key
            provider_id = conn.provider.lower()
            if not model and conn.selected_model:
                model = conn.selected_model

    # Nếu chưa có api_key, tìm connection active đầu tiên của provider này
    if not api_key:
        conn_res = await db.execute(
            select(AiConnection)
            .where(AiConnection.provider == provider_id, AiConnection.is_active == True)
            .order_by(AiConnection.priority.asc())
        )
        active_conn = conn_res.scalars().first()
        if active_conn and active_conn.api_key:
            if isinstance(active_conn.quotas, dict) and active_conn.quotas.get("nous_refresh_token"):
                from app.services.ai.nous_direct import get_nous_active_token
                api_key = await get_nous_active_token(active_conn)
                await db.commit()
            else:
                api_key = active_conn.api_key
            if not model:
                model = active_conn.selected_model

    # Lấy base_url từ AiProvider nếu có
    prov_res = await db.execute(select(AiProvider).where(AiProvider.id == provider_id))
    prov_obj = prov_res.scalar_one_or_none()
    if prov_obj and prov_obj.base_url:
        base_url = prov_obj.base_url

    if not api_key:
        raise HTTPException(
            status_code=400,
            detail=f"Chưa có API Key hoặc OAuth token khả dụng cho provider '{provider_id}'."
        )

    res = await WebSearchService.search(
        query=req.query,
        provider=provider_id,
        api_key=api_key,
        model=model,
        max_results=req.max_results or 5,
        base_url=base_url
    )
    return TestWebSearchResponse(
        success=res.get("success", False),
        provider=res.get("provider", provider_id),
        query=res.get("query", req.query),
        answer=res.get("answer", ""),
        results=res.get("results", []),
        latency_ms=res.get("latency_ms", 0),
        error=res.get("error")
    )


def _detect_key_pattern(raw: str) -> DetectKeyResponse:
    """Nhận diện định dạng API Key / OAuth Token và ánh xạ sang Provider tương ứng."""
    if not raw:
        return DetectKeyResponse(
            detected=False,
            format_name="Chưa nhập key",
            note="Vui lòng dán chuỗi API Key hoặc Token cần kiểm tra."
        )

    # 1. Antigravity OAuth Access Token (bắt đầu bằng ya29.)
    if raw.startswith("ya29."):
        return DetectKeyResponse(
            detected=True,
            provider_id="antigravity",
            provider_name="Antigravity",
            auth_type="bearer_token",
            format_name="Google Cloud Code / Antigravity OAuth Bearer Token",
            base_url="https://daily-cloudcode-pa.googleapis.com",
            note="Token Bearer chuẩn Antigravity (hiệu lực ~1 giờ). Tự động gắn User-Agent 2.11.0."
        )

    # 2. Antigravity OAuth Refresh Token (bắt đầu bằng 1//)
    if raw.startswith("1//"):
        return DetectKeyResponse(
            detected=True,
            provider_id="antigravity",
            provider_name="Antigravity",
            auth_type="oauth2",
            format_name="Google OAuth 2.0 Refresh Token (Tự Động Gia Hạn Vĩnh Viễn)",
            base_url="https://daily-cloudcode-pa.googleapis.com",
            note="Refresh Token chuẩn! Hệ thống sẽ tự động đổi lấy Access Token mới mỗi khi hết hạn."
        )

    # 3. Google Gemini Developer API Key (AI Studio)
    if raw.startswith("AIza"):
        return DetectKeyResponse(
            detected=True,
            provider_id="google",
            provider_name="Google Gemini",
            auth_type="api_key",
            format_name="Google Gemini Developer API Key (Google AI Studio)",
            base_url="https://generativelanguage.googleapis.com",
            note="Khóa API chính thức của Google AI Studio."
        )

    # 4. Anthropic Claude API Key
    if raw.startswith("sk-ant-"):
        return DetectKeyResponse(
            detected=True,
            provider_id="anthropic",
            provider_name="Anthropic Claude",
            auth_type="api_key",
            format_name="Anthropic Claude Secret API Key",
            base_url="https://api.anthropic.com/v1",
            note="Khóa Claude chính hãng từ Anthropic Console."
        )

    # 5. Groq LPU API Key
    if raw.startswith("gsk_"):
        return DetectKeyResponse(
            detected=True,
            provider_id="groq",
            provider_name="Groq",
            auth_type="api_key",
            format_name="Groq LPU Inference API Key",
            base_url="https://api.groq.com/openai/v1",
            note="Groq LPU Inference API."
        )

    # 6. OpenRouter API Key
    if raw.startswith("sk-or-v1-") or raw.startswith("sk-or-"):
        return DetectKeyResponse(
            detected=True,
            provider_id="openrouter",
            provider_name="OpenRouter",
            auth_type="api_key",
            format_name="OpenRouter Unified API Key",
            base_url="https://openrouter.ai/api/v1",
            note="Cổng kết nối đa mô hình OpenRouter."
        )

    # 7. xAI (Grok) API Key
    if raw.startswith("xai-"):
        return DetectKeyResponse(
            detected=True,
            provider_id="xai",
            provider_name="xAI (Grok)",
            auth_type="api_key",
            format_name="xAI Grok API Key",
            base_url="https://api.x.ai/v1",
            note="Mô hình Grok từ xAI."
        )

    # 8. NVIDIA NIM API Key
    if raw.startswith("nvapi-"):
        return DetectKeyResponse(
            detected=True,
            provider_id="nvidia",
            provider_name="NVIDIA NIM",
            auth_type="api_key",
            format_name="NVIDIA NIM API Key",
            base_url="https://integrate.api.nvidia.com/v1",
            note="NVIDIA NIM API cho thành viên NVIDIA Developer Program."
        )

    # 8. OpenAI Project / Standard Key
    if raw.startswith("sk-proj-"):
        return DetectKeyResponse(
            detected=True,
            provider_id="openai",
            provider_name="OpenAI",
            auth_type="api_key",
            format_name="OpenAI Project API Key",
            base_url="https://api.openai.com/v1",
            note="Khóa Project chính thức từ OpenAI Platform."
        )

    # 9. Kiro AI session token (JWT Bearer từ Kiro IDE)
    if raw.startswith("kiro-refresh-"):
        return DetectKeyResponse(
            detected=True,
            provider_id="kiro",
            provider_name="Kiro AI",
            auth_type="bearer_token",
            format_name="Kiro AI OAuth Refresh Token (Tự Động Gia Hạn)",
            base_url=KIRO_PROXY_BASE_URL,
            note="Refresh token Kiro (lấy từ ~/.kiro/cache/kiro-auth.json). Hệ thống tự động gia hạn bearer token."
        )

    # Kiro AI JWT bearer token (eyJ... từ Kiro IDE)
    if raw.startswith("eyJ") and len(raw) > 100:
        # Phân biệt Kiro JWT vs Codex JWT: Kiro JWT thường ngắn hơn 2000 ký tự
        # Codex session token dạng sess- hoặc JWT rất dài với segment đặc biệt
        if len(raw) < 2000:
            return DetectKeyResponse(
                detected=True,
                provider_id="kiro",
                provider_name="Kiro AI",
                auth_type="bearer_token",
                format_name="Kiro AI OAuth Bearer Token (JWT Session)",
                base_url=KIRO_PROXY_BASE_URL,
                note="Bearer token JWT từ Kiro IDE (~/.kiro/cache/kiro-auth.json). Hiệu lực ~1 giờ."
            )

    # 10. Codex / ChatGPT Session Token
    if raw.startswith("sess-") or (len(raw) > 300 and "." in raw):
        return DetectKeyResponse(
            detected=True,
            provider_id="codex",
            provider_name="Codex / OpenAI API",
            auth_type="bearer_token",
            format_name="OpenAI / ChatGPT OAuth Bearer Token (Codex Responses API)",
            base_url="https://chatgpt.com/backend-api/codex/responses",
            note="Token phiên ChatGPT (Codex Responses API)."
        )

    # 10. DeepSeek hoặc OpenAI standard sk-...
    if raw.startswith("sk-"):
        return DetectKeyResponse(
            detected=True,
            provider_id="deepseek",
            provider_name="DeepSeek",
            auth_type="api_key",
            format_name="DeepSeek / OpenAI-Compatible API Key",
            base_url="https://api.deepseek.com/v1",
            note="Khóa chuẩn OpenAI format (mặc định định tuyến DeepSeek hoặc đổi sang OpenAI / Mistral)."
        )

    # 11. Local instance / Ollama
    if raw.lower() in ("ollama", "local", "none", "test") or "localhost" in raw or "127.0.0.1" in raw:
        return DetectKeyResponse(
            detected=True,
            provider_id="ollama",
            provider_name="Ollama (Local)",
            auth_type="api_key",
            format_name="Ollama Local Instance",
            base_url="http://localhost:11434/v1",
            note="Mô hình chạy offline nội bộ trên máy cá nhân hoặc server riêng (không tốn token)."
        )

    return DetectKeyResponse(
        detected=False,
        format_name="Khóa tùy biến (Custom API Key)",
        note="Định dạng chưa nhận diện tự động. Vui lòng tự chọn Provider và kiểm tra kết nối."
    )


@router.post("/detect-key", response_model=DetectKeyResponse)
async def detect_ai_key(req: DetectKeyRequest, db: AsyncSession = Depends(get_db)):
    """Tự động phát hiện loại API Key / OAuth Token và đề xuất Provider, Model từ DB."""
    resp = _detect_key_pattern(req.get_raw_key())
    if resp.detected and resp.provider_id:
        resp.suggested_model = await _get_top_provider_model(db, resp.provider_id)
    return resp


@router.get("/providers-summary")
async def get_providers_summary(db: AsyncSession = Depends(get_db)):
    """Lấy danh sách tóm tắt tất cả các provider đang có cùng endpoint mặc định và danh sách model."""
    stmt = select(AiProvider).options(raiseload("*")).where(AiProvider.is_active == True).order_by(AiProvider.sort_order.asc())
    res = await db.execute(stmt)
    providers = res.scalars().all()

    provider_ids = [p.id for p in providers]
    model_rows = (await db.execute(select(AiProviderModel).where(
        AiProviderModel.provider_id.in_(provider_ids), AiProviderModel.is_active.is_(True)
    ).order_by(AiProviderModel.sort_order, AiProviderModel.id))).scalars().all() if provider_ids else []
    by_provider = {}
    for model in model_rows:
        by_provider.setdefault(model.provider_id, []).append(model)
    out = []
    for p in providers:
        models = by_provider.get(p.id, [])

        out.append({
            "id": p.id,
            "name": p.name,
            "slug": p.slug,
            "api_type": p.api_type,
            "base_url": p.base_url or "",
            "description": p.description or "",
            "models": [{"key": m.model_key, "label": m.label} for m in models]
        })
    return out


@router.get("/antigravity/auth-url")
async def get_antigravity_auth_url(request: Request, admin=Depends(get_current_admin_session_or_token)):
    """Tạo URL đăng nhập Google OAuth 2.0 Antigravity trực tiếp."""
    # Chuẩn Desktop OAuth Client ID yêu cầu redirect_uri là localhost
    redirect_uri = ANTIGRAVITY_REDIRECT_URI
    state = await create_state(admin.id)
    auth_url = TokenRefreshService.build_auth_url(redirect_uri=redirect_uri, state=state)
    return {"auth_url": auth_url, "redirect_uri": redirect_uri}


@router.get("/antigravity/check-status")
async def check_antigravity_status(
    since: Optional[float] = None,
    db: AsyncSession = Depends(get_db)
):
    """Kiểm tra xem tài khoản Google Antigravity vừa được kết nối thành công chưa (Hỗ trợ cross-origin & cross-network)."""
    from datetime import datetime, timezone, timedelta

    now_utc = datetime.now(timezone.utc)
    # Mặc định lấy trong vòng 5 phút qua
    threshold = now_utc - timedelta(minutes=5)
    if since and since > 0:
        try:
            since_dt = datetime.fromtimestamp(since / 1000.0, tz=timezone.utc)
            # Trừ 30s buffer để phòng ngừa lệch đồng hồ giữa máy client và máy server
            threshold = since_dt - timedelta(seconds=30)
        except Exception:
            pass

    stmt = select(AiConnection).where(
        AiConnection.provider == "antigravity",
        AiConnection.is_active == True,
        AiConnection.email.isnot(None),
        AiConnection.updated_at >= threshold
    ).order_by(AiConnection.updated_at.desc()).limit(1)

    res = await db.execute(stmt)
    conn = res.scalar_one_or_none()

    if conn and conn.email:
        project_id = conn.quotas.get("project_id") if isinstance(conn.quotas, dict) else "cloudaicompanion-project"
        return {
            "connected": True,
            "id": str(conn.id),
            "email": conn.email or "Google Antigravity User",
            "project_id": project_id,
            "token": conn.api_key
        }

    return {"connected": False}


class ExchangeAntigravityRequest(BaseModel):
    code: Optional[str] = None
    callback_url: Optional[str] = None
    redirect_uri: Optional[str] = None


@router.post("/antigravity/exchange")
async def exchange_antigravity_code(
    payload: ExchangeAntigravityRequest,
    db: AsyncSession = Depends(get_db)
):
    """Đổi mã ủy quyền hoặc URL chuyển hướng từ Google lấy Refresh Token và Project ID cá nhân."""
    from urllib.parse import urlparse, parse_qs

    code = (payload.code or "").strip()
    redirect_uri = payload.redirect_uri or "http://localhost:8000/api/v1/admin-api/antigravity/callback"

    if payload.callback_url:
        cb = payload.callback_url.strip()
        if "?" in cb:
            parsed = urlparse(cb)
            qs = parse_qs(parsed.query)
            if "code" in qs:
                code = qs["code"][0]
        elif not code and (cb.startswith("4/") or cb.startswith("1//") or cb.startswith("ya29.")):
            code = cb

    if not code:
        raise HTTPException(
            status_code=400,
            detail="Vui lòng cung cấp Authorization Code (4/...) hoặc toàn bộ Callback URL từ trình duyệt."
        )

    # Nếu dán trực tiếp Refresh Token (1//...) hoặc Access Token (ya29.)
    if code.startswith("1//") or code.startswith("ya29."):
        refresh_token = code
        try:
            active_token = await TokenRefreshService.get_active_token(refresh_token)
            project_id = await TokenRefreshService.get_project_id(active_token)
            email = "Google Antigravity User"
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    u_resp = await client.get(
                        "https://www.googleapis.com/oauth2/v1/userinfo",
                        headers={"Authorization": f"Bearer {active_token}"}
                    )
                    if u_resp.status_code == 200:
                        email = u_resp.json().get("email", email)
            except Exception:
                pass
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Token không hợp lệ: {str(e)}")
    else:
        try:
            token_data = await TokenRefreshService.exchange_code_for_tokens(code, redirect_uri)
            refresh_token = token_data.get("refresh_token") or token_data.get("access_token")
            email = token_data.get("email") or "Google Antigravity User"
            project_id = token_data.get("project_id") or "cloudaicompanion-project"
        except Exception as ex:
            raise HTTPException(status_code=400, detail=f"Lỗi xác thực với Google: {str(ex)}")

    stmt = select(AiConnection).where(AiConnection.provider == "antigravity", AiConnection.email == email)
    res = await db.execute(stmt)
    conn = res.scalar_one_or_none()

    from datetime import datetime, timezone
    if not conn:
        max_prio = (await db.scalar(select(func.coalesce(func.max(AiConnection.priority), 0)))) or 0
        top_ag_model = await _get_top_provider_model(db, "antigravity")
        conn = AiConnection(
            provider="antigravity",
            auth_type="oauth2",
            name=f"Antigravity OAuth ({email})",
            email=email,
            api_key=refresh_token,
            selected_model=top_ag_model,
            is_active=True,
            status="active",
            tag="Google OAuth Direct",
            priority=max_prio + 1,
            quotas={"project_id": project_id},
            updated_at=datetime.now(timezone.utc)
        )
        db.add(conn)
    else:
        conn.api_key = refresh_token
        conn.auth_type = "oauth2"
        conn.is_active = True
        conn.status = "active"
        conn.updated_at = datetime.now(timezone.utc)
        quotas = dict(conn.quotas) if isinstance(conn.quotas, dict) else {}
        quotas["project_id"] = project_id
        conn.quotas = quotas
        db.add(conn)

    await db.commit()

    return {
        "success": True,
        "email": email,
        "project_id": project_id,
        "token_preview": refresh_token[:15] + "...",
        "message": f"Liên kết thành công tài khoản Google: {email} (Project ID: {project_id})"
    }


@oauth_callback_router.get("/antigravity/callback")
async def antigravity_oauth_callback(
    code: Optional[str] = None,
    error: Optional[str] = None,
    state: Optional[str] = None,
    request: Request = None,
    db: AsyncSession = Depends(get_db)
):
    """Nhận code từ Google, tự đổi lấy Refresh Token và lấy Project ID thực tế qua loadCodeAssist."""
    # The admin cookie belongs to the initiating host, which can differ from localhost.
    # Only a grant issued to an authenticated admin may authorize this callback.
    try:
        admin_id = await consume_state(state)
    except HTTPException as ex:
        return HTMLResponse(f"<h3>{escape(str(ex.detail))}</h3><p><button onclick='window.close()'>Đóng</button></p>", status_code=ex.status_code)
    admin = await db.get(User, admin_id)
    if not admin or not admin.is_active or not (admin.is_superuser or admin.role == "admin"):
        return HTMLResponse("<h3>Không có quyền truy cập quản trị.</h3>", status_code=403)
    if error:
        return HTMLResponse(f"<h3>Đăng nhập Google thất bại: {escape(error)}</h3><p><button onclick='window.close()'>Đóng</button></p>")
    if not code:
        return HTMLResponse("<h3>Không nhận được mã ủy quyền từ Google.</h3><p><button onclick='window.close()'>Đóng</button></p>")

    redirect_uri = ANTIGRAVITY_REDIRECT_URI

    try:
        token_data = await TokenRefreshService.exchange_code_for_tokens(code, redirect_uri)
        refresh_token = token_data.get("refresh_token") or token_data.get("access_token")
        email = token_data.get("email") or "Google Antigravity User"
        project_id = token_data.get("project_id") or "cloudaicompanion-project"

        stmt = select(AiConnection).where(AiConnection.provider == "antigravity", AiConnection.email == email)
        res = await db.execute(stmt)
        conn = res.scalar_one_or_none()

        from datetime import datetime, timezone
        if not conn:
            max_prio = (await db.scalar(select(func.coalesce(func.max(AiConnection.priority), 0)))) or 0
            top_ag_model = await _get_top_provider_model(db, "antigravity")
            conn = AiConnection(
                provider="antigravity",
                auth_type="oauth2",
                name=f"Antigravity OAuth ({email})",
                email=email,
                api_key=refresh_token,
                selected_model=top_ag_model,
                is_active=True,
                status="active",
                tag="Google OAuth Direct",
                priority=max_prio + 1,
                quotas={"project_id": project_id},
                updated_at=datetime.now(timezone.utc)
            )
            db.add(conn)
        else:
            conn.api_key = refresh_token
            conn.auth_type = "oauth2"
            conn.is_active = True
            conn.status = "active"
            conn.updated_at = datetime.now(timezone.utc)
            quotas = dict(conn.quotas) if isinstance(conn.quotas, dict) else {}
            quotas["project_id"] = project_id
            conn.quotas = quotas
            db.add(conn)

        await db.commit()

        return HTMLResponse(f"""
        <!DOCTYPE html>
        <html lang="vi">
        <head>
          <title>Đang hoàn tất đăng nhập...</title>
          <meta charset="utf-8">
          <meta name="viewport" content="width=device-width, initial-scale=1.0">
          <style>
            * {{ box-sizing: border-box; margin: 0; padding: 0; }}
            body {{
              font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
              display: flex;
              align-items: center;
              justify-content: center;
              height: 100vh;
              background: #f8fafc;
              color: #1e293b;
              text-align: center;
              padding: 16px;
            }}
            .box {{
              padding: 28px 32px;
              background: #ffffff;
              border-radius: 16px;
              box-shadow: 0 4px 20px rgba(0,0,0,0.06);
              border: 1px solid #e2e8f0;
              max-width: 360px;
              width: 100%;
            }}
            .spinner {{
              width: 40px;
              height: 40px;
              border: 3.5px solid #e2e8f0;
              border-top-color: #16a34a;
              border-radius: 50%;
              animation: spin 0.7s linear infinite;
              margin: 0 auto 14px;
            }}
            @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
          </style>
        </head>
        <body>
          <div class="box">
            <div class="spinner"></div>
            <div style="font-weight: 700; font-size: 16px; color: #16a34a; margin-bottom: 6px;">
              Đăng nhập thành công!
            </div>
            <div style="font-size: 13px; color: #64748b; margin-bottom: 12px;">
              Tài khoản <strong>{email}</strong> đã kết nối thành công.
            </div>
            <button onclick="try{{window.close();}}catch(e){{}};window.location.href='/admin/ai-connection/list';" style="background:#16a34a;color:#fff;border:none;padding:8px 18px;border-radius:8px;font-size:13px;font-weight:600;cursor:pointer;">
              Đóng cửa sổ
            </button>
          </div>
          <script>
            const payload = {{
              status: 'success',
              email: '{email}',
              project_id: '{project_id}',
              token: '{refresh_token}'
            }};

            // 1. Gửi qua BroadcastChannel cho tất cả tab cùng origin
            try {{
              const bc = new BroadcastChannel('antigravity_oauth');
              bc.postMessage(payload);
            }} catch(e) {{}}

            // 2. Gửi qua localStorage
            try {{
              localStorage.setItem('antigravity_oauth_success', JSON.stringify({{
                ...payload,
                time: Date.now()
              }}));
            }} catch(e) {{}}

            // 3. Thử gọi trực tiếp hàm xử lý của window.opener (bọc an toàn tránh lỗi COOP)
            try {{
              if (window.opener) {{
                try {{
                  if (typeof window.opener.onAntigravitySuccess === 'function') {{
                    window.opener.onAntigravitySuccess(payload);
                  }}
                  if (typeof window.opener.onAntigravitySuccessList === 'function') {{
                    window.opener.onAntigravitySuccessList(payload);
                  }}
                }} catch(openerFnErr) {{}}
                try {{
                  window.opener.postMessage(payload, '*');
                }} catch(openerMsgErr) {{}}
              }}
            }} catch(e) {{}}

            // 4. Đóng cửa sổ ngay lập tức
            function closeSelf() {{
              try {{
                window.close();
              }} catch(e) {{}}
            }}

            closeSelf();
            setTimeout(closeSelf, 100);
            setTimeout(closeSelf, 400);
            setTimeout(closeSelf, 1000);

            // 5. Fallback nếu trình duyệt chặn hoàn toàn window.close
            setTimeout(function() {{
              try {{
                window.close();
              }} catch(e) {{}}
              window.location.href = '/admin/ai-connection/list';
            }}, 1500);
          </script>
        </body>
        </html>
        """)

    except Exception as ex:
        return HTMLResponse(f"""
        <div style="font-family:sans-serif;padding:30px;text-align:center;">
          <h3 style="color:#ef4444;">Lỗi xác thực OAuth: {str(ex)}</h3>
          <p style="margin-top:15px;"><button onclick="window.close()" style="padding:8px 16px;cursor:pointer;">Đóng cửa sổ</button></p>
        </div>
        """)


class AssignPlanPayload(BaseModel):
    plan_id: int
    duration_months: Optional[int] = 1
    add_tokens: bool = True
    note: Optional[str] = "Admin cấp gói cước"


# ─────────────────────────────────────────────────────────────────────────────
# Kiro AI — Import Token / Import CLIProxyAPI JSON
# ─────────────────────────────────────────────────────────────────────────────

class KiroImportRequest(BaseModel):
    """
    Hỗ trợ 3 cách import credentials Kiro:
    1. json_credentials: paste toàn bộ JSON từ ~/.aws/sso/cache/kiro-auth-token.json
    2. refresh_token: chỉ paste refreshToken (aorA...)
    3. access_token: chỉ paste accessToken (aoaA...) — không tự refresh được
    """
    json_credentials: Optional[str] = None   # Import CLIProxyAPI JSON
    refresh_token: Optional[str] = None       # Import Token (refreshToken)
    access_token: Optional[str] = None        # Import Token (accessToken thô)
    name: Optional[str] = None                # Tên connection (tuỳ chọn)
    selected_model: Optional[str] = None      # Model mặc định (tuỳ chọn)
    priority: Optional[int] = 1


class KiroImportResponse(BaseModel):
    success: bool
    message: str
    connection_name: Optional[str] = None
    model_used: Optional[str] = None
    latency_ms: Optional[int] = None
    response_text: Optional[str] = None


@router.post("/kiro/import-token", response_model=KiroImportResponse)
async def kiro_import_token(
    payload: KiroImportRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Import credentials Kiro và tạo AiConnection.
    Hỗ trợ:
    - Import JSON (paste kiro-auth-token.json)
    - Import refresh_token trực tiếp
    - Import access_token trực tiếp (ngắn hạn)
    """
    from app.services.ai.kiro_direct import (
        KIRO_PROXY_BASE_URL, build_kiro_headers, get_kiro_active_token,
        is_kiro_access_token, is_kiro_refresh_token, normalize_kiro_model,
        parse_kiro_credentials_json, refresh_kiro_access_token,
    )
    import time

    access_token = ""
    refresh_token = ""
    profile_arn = ""
    expires_at = ""

    # 1. Parse từ JSON credentials
    if payload.json_credentials and payload.json_credentials.strip():
        try:
            creds = parse_kiro_credentials_json(payload.json_credentials)
            access_token = creds["access_token"]
            refresh_token = creds["refresh_token"]
            profile_arn = creds["profile_arn"]
            expires_at = creds["expires_at"]
        except ValueError as e:
            return KiroImportResponse(success=False, message=f"JSON không hợp lệ: {e}")

    # 2. Refresh token trực tiếp
    elif payload.refresh_token and payload.refresh_token.strip():
        rt = payload.refresh_token.strip()
        if not is_kiro_refresh_token(rt):
            return KiroImportResponse(
                success=False,
                message="refresh_token không đúng định dạng Kiro (phải bắt đầu bằng 'aorA')."
            )
        refresh_token = rt
        # Thử refresh ngay để lấy access_token
        result = await refresh_kiro_access_token(rt)
        if result:
            access_token = result["access_token"]
        else:
            return KiroImportResponse(
                success=False,
                message="Không thể refresh token Kiro. Token có thể đã hết hạn hoặc bị thu hồi."
            )

    # 3. Access token trực tiếp
    elif payload.access_token and payload.access_token.strip():
        at = payload.access_token.strip()
        if not is_kiro_access_token(at):
            return KiroImportResponse(
                success=False,
                message="access_token không đúng định dạng Kiro (phải bắt đầu bằng 'aoaA')."
            )
        access_token = at
    else:
        return KiroImportResponse(
            success=False,
            message="Cần cung cấp json_credentials, refresh_token, hoặc access_token."
        )

    # Lấy active token để test
    quotas: dict = {}
    if refresh_token:
        quotas["kiro_refresh_token"] = refresh_token
    if profile_arn:
        quotas["kiro_profile_arn"] = profile_arn
    if expires_at:
        quotas["kiro_expires_at"] = expires_at

    active_token = await get_kiro_active_token(access_token, quotas=quotas)
    headers = build_kiro_headers(active_token, profile_arn=profile_arn)

    # Chọn model từ payload hoặc bảng AiProviderModel
    chosen_model_key = (payload.selected_model or "").strip()
    if not chosen_model_key:
        chosen_model_key = await _get_top_provider_model(db, "kiro") or ""
    if not chosen_model_key:
        return KiroImportResponse(
            success=False,
            message="Chưa có model Kiro nào được kích hoạt trong danh mục. Vui lòng chọn model hoặc đồng bộ danh sách model Kiro."
        )
    req_model = normalize_kiro_model(chosen_model_key)

    # Test kết nối thực tế
    test_url = f"{KIRO_PROXY_BASE_URL}/chat/completions"
    test_payload = {
        "model": req_model,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "max_tokens": 20,
    }

    start = time.time()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as client:
            resp = await client.post(test_url, headers=headers, json=test_payload)
            elapsed = int((time.time() - start) * 1000)

        if resp.status_code == 401:
            return KiroImportResponse(
                success=False,
                message="Kiro từ chối token (HTTP 401). Token đã hết hạn hoặc không hợp lệ."
            )
        if resp.status_code == 403:
            return KiroImportResponse(
                success=False,
                message="Kiro từ chối quyền truy cập (HTTP 403). Tài khoản có thể không có quyền dùng model này."
            )
        if resp.status_code == 429:
            return KiroImportResponse(
                success=False,
                message="Kiro đang giới hạn request (HTTP 429). Thử lại sau."
            )
        if not resp.is_success:
            return KiroImportResponse(
                success=False,
                message=f"Kiro trả về HTTP {resp.status_code}: {resp.text[:200]}"
            )

        data = resp.json()
        reply = ""
        if "choices" in data:
            reply = (data["choices"][0].get("message") or {}).get("content", "")

    except httpx.TimeoutException:
        return KiroImportResponse(
            success=False,
            message="Kết nối tới proxy.kiro.ai timeout. Kiểm tra mạng hoặc VPN."
        )
    except Exception as e:
        return KiroImportResponse(
            success=False,
            message=f"Lỗi kết nối Kiro: {str(e)[:200]}"
        )

    # Tạo connection trong DB
    conn_name = (payload.name or "").strip()
    if not conn_name:
        conn_name = f"Kiro #{int(time.time()) % 10000}"

    new_conn = AiConnection(
        provider="kiro",
        name=conn_name[:255],
        api_key=access_token[:1000] if access_token else "",
        selected_model=chosen_model_key[:255] if payload.selected_model else None,
        priority=max(1, min(99, payload.priority or 1)),
        auth_type="bearer_token",
        is_active=True,
        status="active",
        quotas=quotas if quotas else None,
    )
    db.add(new_conn)
    await db.commit()

    return KiroImportResponse(
        success=True,
        message=f"Đã kết nối Kiro thành công và lưu connection '{conn_name}'!",
        connection_name=conn_name,
        model_used=chosen_model_key,
        latency_ms=elapsed,
        response_text=reply.strip() or "OK",
    )


@router.get("/kiro/detect-local-token")
async def kiro_detect_local_token():
    r"""
    Tự động detect Kiro credentials từ máy local.
    Thứ tự ưu tiên:
    1. %LOCALAPPDATA%\Kiro\state\aws-sso-cache\*.json (Windows)
    2. ~/.aws/sso/cache/*.json (Linux/Mac)
    3. ~/.config/kiro/state/aws-sso-cache/*.json (Linux/Mac)
    
    Trả về refresh_token nếu tìm thấy, nếu không trả lỗi 404.
    """
    import os
    import json
    from pathlib import Path
    
    # Danh sách thư mục cần quét
    search_paths = []
    
    # Windows: %LOCALAPPDATA%\Kiro\state\aws-sso-cache\
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        search_paths.append(Path(local_app_data) / "Kiro" / "state" / "aws-sso-cache")
    
    # Linux/Mac: ~/.aws/sso/cache/
    home = Path.home()
    search_paths.append(home / ".aws" / "sso" / "cache")
    
    # Linux/Mac: ~/.config/kiro/state/aws-sso-cache/
    search_paths.append(home / ".config" / "kiro" / "state" / "aws-sso-cache")
    
    for cache_dir in search_paths:
        if not cache_dir.exists():
            continue
        
        # Quét tất cả file JSON trong thư mục
        for json_file in cache_dir.glob("*.json"):
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                
                # Kiểm tra xem có phải AWS SSO token không
                if "refreshToken" in data and "accessToken" in data:
                    refresh_token = data["refreshToken"]
                    # Validate format: AWS SSO OIDC refresh token thường bắt đầu "aorA"
                    if refresh_token.startswith("aorA"):
                        return {
                            "success": True,
                            "refresh_token": refresh_token,
                            "source": str(json_file),
                        }
            except Exception:
                continue
    
    # Không tìm thấy token hợp lệ
    raise HTTPException(
        status_code=404,
        detail="No Kiro credentials found in local AWS SSO cache directories."
    )


@router.get("/kiro/builder-id-start-oauth")
async def kiro_builder_id_start_oauth():
    """
    Start AWS Builder ID OAuth flow - giống 9router.
    Khởi động local OAuth callback server và trả về AWS SSO authorization URL.
    """
    import secrets
    from app.services.ai.kiro_oauth_server import start_local_oauth_server
    
    state = secrets.token_urlsafe(32)
    port = 35521  # AWS SSO standard port
    
    # Start local OAuth callback server
    success = await start_local_oauth_server(port, state)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to start OAuth server")
    
    # AWS Builder ID OAuth URL
    # Ref: https://docs.aws.amazon.com/singlesignon/latest/userguide/oidc-sso-with-aws-builder-id.html
    client_id = "aws.codewhisperer"  # AWS CodeWhisperer public client ID
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    
    auth_url = (
        f"https://auth.aws.amazon.com/authorize"
        f"?client_id={client_id}"
        f"&response_type=code"
        f"&scope=codewhisperer:completions%20codewhisperer:analysis"
        f"&redirect_uri={redirect_uri}"
        f"&state={state}"
    )
    
    return {
        "oauth_url": auth_url,
        "state": state,
        "port": port
    }


class KiroIAMStartRequest(BaseModel):
    idc_url: str
    region: str


@router.post("/kiro/iam-start-oauth")
async def kiro_iam_start_oauth(req: KiroIAMStartRequest):
    """
    Start AWS IAM Identity Center OAuth flow - giống 9router.
    Khởi động local OAuth callback server với custom IDC endpoint.
    """
    import secrets
    from app.services.ai.kiro_oauth_server import start_local_oauth_server
    
    # Validate IDC URL format
    if not req.idc_url.startswith("https://"):
        raise HTTPException(status_code=400, detail="IDC URL must start with https://")
    
    state = secrets.token_urlsafe(32)
    port = 35521
    
    # Start local OAuth callback server
    success = await start_local_oauth_server(port, state)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to start OAuth server")
    
    # AWS IAM Identity Center OAuth URL
    client_id = "aws.codewhisperer"
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    
    # Extract IDC domain from URL (e.g. https://d-xxxxxxxxxx.awsapps.com/start -> d-xxxxxxxxxx.awsapps.com)
    idc_domain = req.idc_url.replace("https://", "").replace("http://", "").split("/")[0]
    
    auth_url = (
        f"https://{idc_domain}/authorize"
        f"?client_id={client_id}"
        f"&response_type=code"
        f"&scope=codewhisperer:completions%20codewhisperer:analysis"
        f"&redirect_uri={redirect_uri}"
        f"&state={state}"
        f"&region={req.region}"
    )
    
    return {
        "oauth_url": auth_url,
        "state": state,
        "port": port,
        "idc_url": req.idc_url,
        "region": req.region
    }


@router.get("/kiro/oauth-poll")
async def kiro_oauth_poll(state: str):
    """
    Poll OAuth result - frontend gọi endpoint này để check OAuth đã xong chưa.
    Returns { done: false } nếu chưa xong, hoặc { done: true, tokens... } khi đã có result.
    """
    from app.services.ai.kiro_oauth_server import get_oauth_result, cleanup_oauth_result
    
    result = await get_oauth_result(state)
    
    if result is None:
        return {"done": False}
    
    if "error" in result:
        cleanup_oauth_result(state)
        return {
            "done": True,
            "error": result["error"],
            "error_description": result.get("error_description", "Unknown error")
        }
    
    if "code" in result:
        # Exchange code for tokens với AWS SSO OIDC
        # TODO: Implement AWS token exchange
        # Hiện tại return mock success để test UI flow
        cleanup_oauth_result(state)
        return {
            "done": True,
            "access_token": "mock_access_token_from_aws",
            "refresh_token": "mock_refresh_token",
            "expires_in": 3600
        }
    
    return {"done": False}


class KiroSocialExchangeRequest(BaseModel):
    code: str
    codeVerifier: str
    provider: str


@router.post("/kiro/social-exchange")
async def kiro_social_exchange(
    payload: KiroSocialExchangeRequest,
    db: AsyncSession = Depends(get_db)
):
    """
    Exchange social OAuth code for Kiro tokens - giống 9router.
    """
    import httpx
    import jwt
    from datetime import datetime, timezone
    
    try:
        # Exchange code with Kiro OAuth proxy
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                f"https://proxy.kiro.ai/oauth/{payload.provider}/token",
                json={
                    "code": payload.code,
                    "code_verifier": payload.codeVerifier,
                    "redirect_uri": "http://localhost:8000/api/v1/admin-api/kiro/social-callback"
                }
            )
            response.raise_for_status()
            token_data = response.json()
        
        # Extract email from access token JWT
        try:
            decoded = jwt.decode(token_data["accessToken"], options={"verify_signature": False})
            email = decoded.get("email")
        except:
            email = None
        
        # Create AI connection
        new_conn = AiConnection(
            provider="kiro",
            name=f"Kiro via {payload.provider.capitalize()} ({email or 'user'})",
            api_key=token_data["accessToken"][:1000],
            priority=1,
            auth_type="oauth",
            is_active=True,
            status="active",
            quotas={
                "kiro_refresh_token": token_data.get("refreshToken", ""),
                "kiro_profile_arn": token_data.get("profileArn", ""),
                "kiro_expires_at": datetime.now(timezone.utc).isoformat(),
                "auth_method": payload.provider
            }
        )
        db.add(new_conn)
        await db.commit()
        
        return {
            "success": True,
            "connection": {
                "id": new_conn.id,
                "provider": "kiro",
                "email": email
            }
        }
        
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=e.response.status_code,
            detail=f"Kiro OAuth exchange failed: {e.response.text}"
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/kiro/social-callback")
async def kiro_social_callback(code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    """
    OAuth callback endpoint - receives code from Google/GitHub OAuth.
    Posts message to opener window (parent dialog) to continue the flow.
    """
    if error:
        return HTMLResponse(f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Kiro OAuth - Error</title>
            <style>
                body {{
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    height: 100vh;
                    margin: 0;
                    background: #fee;
                }}
                .box {{
                    text-align: center;
                    padding: 32px;
                    background: white;
                    border-radius: 12px;
                    box-shadow: 0 4px 16px rgba(0,0,0,0.12);
                }}
                .error {{ color: #dc2626; font-size: 18px; font-weight: 600; margin-bottom: 12px; }}
                .detail {{ color: #64748b; font-size: 14px; }}
            </style>
        </head>
        <body>
            <div class="box">
                <div class="error">❌ Authentication Failed</div>
                <div class="detail">{escape(error)}</div>
            </div>
            <script>
                if (window.opener) {{
                    window.opener.postMessage({{
                        type: 'kiro-oauth-callback',
                        error: {json.dumps(error)}
                    }}, window.location.origin);
                    setTimeout(() => window.close(), 2000);
                }}
            </script>
        </body>
        </html>
        """)
    
    if not code:
        return HTMLResponse("""
        <!DOCTYPE html>
        <html>
        <head><title>Kiro OAuth - Error</title></head>
        <body>
            <h3>❌ No authorization code received</h3>
            <script>
                if (window.opener) {
                    window.opener.postMessage({
                        type: 'kiro-oauth-callback',
                        error: 'No authorization code received'
                    }, window.location.origin);
                    setTimeout(() => window.close(), 2000);
                }
            </script>
        </body>
        </html>
        """)
    
    # Success - send code to opener
    return HTMLResponse(f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Kiro OAuth - Success</title>
        <style>
            body {{
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
                display: flex;
                align-items: center;
                justify-content: center;
                height: 100vh;
                margin: 0;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            }}
            .box {{
                text-align: center;
                padding: 40px;
                background: white;
                border-radius: 16px;
                box-shadow: 0 8px 32px rgba(0,0,0,0.2);
                max-width: 400px;
            }}
            .icon {{ font-size: 64px; margin-bottom: 16px; }}
            .title {{ color: #1e293b; font-size: 20px; font-weight: 700; margin-bottom: 8px; }}
            .subtitle {{ color: #64748b; font-size: 14px; line-height: 1.6; }}
            .spinner {{
                display: inline-block;
                width: 20px;
                height: 20px;
                border: 2px solid #e2e8f0;
                border-top-color: #3b82f6;
                border-radius: 50%;
                animation: spin 0.8s linear infinite;
                margin-top: 16px;
            }}
            @keyframes spin {{
                to {{ transform: rotate(360deg); }}
            }}
        </style>
    </head>
    <body>
        <div class="box">
            <div class="icon">✅</div>
            <div class="title">Authentication Successful!</div>
            <div class="subtitle">
                Exchanging authorization code for Kiro tokens...<br>
                This window will close automatically.
            </div>
            <div class="spinner"></div>
        </div>
        <script>
            if (window.opener) {{
                window.opener.postMessage({{
                    type: 'kiro-oauth-callback',
                    code: {json.dumps(code)},
                    state: {json.dumps(state)}
                }}, window.location.origin);
                setTimeout(() => window.close(), 2000);
            }} else {{
                document.querySelector('.subtitle').textContent = 'Please close this window and return to the application.';
            }}
        </script>
    </body>
    </html>
    """)
                height: 100vh;
                margin: 0;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            }}
            .container {{
                background: white;
                padding: 40px;
                border-radius: 12px;
                box-shadow: 0 10px 40px rgba(0,0,0,0.2);
                text-align: center;
            }}
            .icon {{ font-size: 48px; margin-bottom: 16px; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="icon">{'✅' if code else '❌'}</div>
            <h2>{'Authentication Successful!' if code else 'Authentication Failed'}</h2>
            <p>{'Closing window...' if code else error or 'Unknown error'}</p>
        </div>
        <script>
            if (window.opener) {{
                window.opener.postMessage({{
                    type: 'kiro_oauth_callback',
                    code: '{code or ''}',
                    state: '{state or ''}',
                    error: '{error or ''}'
                }}, '*');
            }}
            setTimeout(() => window.close(), 1000);
        </script>
    </body>
    </html>
    """)


@router.post("/users/{user_id}/assign-plan")
async def assign_user_plan_endpoint(
    user_id: int,
    payload: AssignPlanPayload,
    db: AsyncSession = Depends(get_db)
):
    """Admin cấp hoặc nâng cấp gói cước cho người dùng."""
    from app.models.user import User
    from app.models.plan import Plan
    from app.models.subscription import Subscription
    from app.models.payment import Payment
    from app.models.token_log import TokenLog
    from datetime import datetime, timezone, timedelta
    from sqlalchemy import update

    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Không tìm thấy người dùng")

    plan = await db.get(Plan, payload.plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Không tìm thấy gói cước được chỉ định")

    now = datetime.now(timezone.utc)
    months = payload.duration_months if (payload.duration_months and payload.duration_months > 0) else (plan.duration_months or 1)
    ends_at = now + timedelta(days=months * 30)

    # 1. Đánh dấu các subscription active cũ thành replaced
    await db.execute(
        update(Subscription)
        .where(Subscription.user_id == user_id, Subscription.status == "active")
        .values(status="replaced")
    )

    # 2. Tạo subscription mới
    sub = Subscription(
        user_id=user_id,
        plan_id=plan.id,
        status="active",
        starts_at=now,
        ends_at=ends_at
    )
    db.add(sub)

    # 3. Cộng token nếu chọn
    if payload.add_tokens and plan.token_amount:
        user.tokens = (user.tokens or 0) + plan.token_amount
        token_log = TokenLog(
            user_id=user_id,
            amount_changed=plan.token_amount,
            type="admin_grant",
            description=f"Admin cấp gói {plan.name} (+{plan.token_amount:,} tokens)"
        )
        db.add(token_log)

    # 4. Ghi nhận Payment log
    payment = Payment(
        user_id=user_id,
        plan_id=plan.id,
        amount=plan.price,
        payment_method="manual",
        status="completed",
        transaction_reference=f"ADMIN-ASSIGN-{user_id}-{int(now.timestamp())}"
    )
    db.add(payment)

    await db.commit()

    return {
        "success": True,
        "message": f"Đã cấp thành công gói '{plan.name}' ({months} tháng) cho người dùng {user.name or user.email}!",
        "plan_name": plan.name,
        "ends_at": ends_at.strftime("%d/%m/%Y"),
        "user_tokens": user.tokens
    }


class ReorderConnectionsRequest(BaseModel):
    ordered_ids: List[str]


@router.post("/connections/reorder")
async def reorder_connections(
    req: ReorderConnectionsRequest,
    db: AsyncSession = Depends(get_db)
):
    """Cập nhật thứ tự ưu tiên duy nhất (1, 2, 3...) theo vị trí các kết nối."""
    from uuid import UUID
    ordered_uuids = []
    for raw_id in req.ordered_ids:
        try:
            ordered_uuids.append(UUID(str(raw_id)))
        except ValueError:
            continue

    conns = (await db.execute(
        select(AiConnection).order_by(AiConnection.priority.asc(), AiConnection.created_at.asc())
    )).scalars().all()
    by_id = {c.id: c for c in conns}

    rank = 1
    seen = set()
    for cid in ordered_uuids:
        conn = by_id.get(cid)
        if conn and cid not in seen:
            conn.priority = rank
            seen.add(cid)
            rank += 1
    for conn in conns:
        if conn.id not in seen:
            conn.priority = rank
            rank += 1

    await db.commit()
    return {"success": True, "count": rank - 1}


@router.get("/notifications/users")
async def list_notification_target_users(db: AsyncSession = Depends(get_db)):
    """Danh sách user hoạt động để Admin chọn gửi thông báo hệ thống."""
    users = (await db.execute(
        select(User.id, User.name, User.email)
        .where(User.status == "active")
        .order_by(User.id.asc())
    )).all()
    return [{"id": u.id, "name": u.name or "", "email": u.email} for u in users]


class SendSystemNotificationRequest(BaseModel):
    target: str = "all"  # 'all' | 'selected'
    user_ids: List[int] = []
    title: str
    body: str
    link: Optional[str] = None


@router.post("/notifications/send")
async def send_system_notification(
    req: SendSystemNotificationRequest,
    db: AsyncSession = Depends(get_db)
):
    """Gửi thông báo hệ thống cho toàn bộ người dùng hoặc danh sách user chỉ định."""
    from app.models.notification import Notification

    title = req.title.strip()
    body = req.body.strip()
    link = (req.link or "").strip() or None
    if not title or not body:
        raise HTTPException(status_code=400, detail="Vui lòng nhập đầy đủ tiêu đề và nội dung thông báo.")

    if req.target == "all":
        target_ids = (await db.execute(select(User.id).where(User.status == "active"))).scalars().all()
    else:
        if not req.user_ids:
            raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất 1 người dùng nhận thông báo.")
        target_ids = (await db.execute(
            select(User.id).where(User.id.in_(req.user_ids), User.status == "active")
        )).scalars().all()

    if not target_ids:
        raise HTTPException(status_code=404, detail="Không tìm thấy người dùng hợp lệ để gửi.")

    created_notifs = []
    for uid in target_ids:
        n = Notification(
            user_id=uid,
            title=title,
            body=body,
            type="system",
            link=link,
            is_read=False
        )
        db.add(n)
        created_notifs.append(n)
    await db.commit()

    from app.services.notification_realtime import publish_notification, serialize_notification
    for n in created_notifs:
        await db.refresh(n)
        publish_notification(n.user_id, serialize_notification(n))

    return {"success": True, "sent_count": len(target_ids)}

