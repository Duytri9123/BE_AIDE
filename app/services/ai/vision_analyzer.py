import time
import uuid
import base64
import httpx
import logging
import asyncio
import re
import json
import hashlib
from pathlib import Path
from typing import Optional, Dict, Any, List

from app.core.config import settings
from app.core.token_estimator import record_ai_usage
from app.services.ai.gemini_direct import GEMINI_API, gemini_model_id
from app.services.cache_service import cache_service
from app.services.ai.cache_policy import ai_cache_enabled
from app.services.ai.token_refresh_service import TokenRefreshService
from app.core.exceptions import (
    AIVisionError,
    AITimeoutError,
    AIRateLimitError,
    AIAuthenticationError,
    ImageParsingError
)

logger = logging.getLogger(__name__)

ANTIGRAVITY_IDE_USER_AGENT = "antigravity/ide/2.11.0 darwin/arm64"
CODEX_CLI_USER_AGENT = "codex_cli_rs/0.154.0"

_PROVIDER_META_CACHE: Dict[str, tuple[float, str, str]] = {}
_MODEL_META_CACHE: Dict[str, tuple[float, Any]] = {}
_META_CACHE_TTL_SEC = 60.0


async def _resolve_provider_info(provider_id: str) -> tuple[str, str]:
    """Load provider api_type and base_url dynamically from DB instead of hardcoding URLs."""
    prov = (provider_id or "").lower().strip()
    now = time.monotonic()
    cached = _PROVIDER_META_CACHE.get(prov)
    if cached and cached[0] > now:
        return cached[1], cached[2]

    api_type = ""
    base_url = ""
    if prov:
        try:
            from sqlalchemy import or_, select
            from app.db.session import AsyncSessionLocal
            from app.models.ai_provider import AiProvider

            async with AsyncSessionLocal() as session:
                row = (
                    await session.execute(
                        select(AiProvider.api_type, AiProvider.base_url)
                        .where(or_(AiProvider.id == prov, AiProvider.slug == prov))
                        .limit(1)
                    )
                ).first()
                if row:
                    api_type = (row[0] or "").strip().lower()
                    base_url = (row[1] or "").strip().rstrip("/")
        except Exception as exc:
            logger.debug("Provider metadata lookup fallback for %s: %s", prov, exc)

    resolved_url = base_url or settings.AI_COMPATIBLE_DEFAULT_BASE_URL.rstrip("/")
    _PROVIDER_META_CACHE[prov] = (now + _META_CACHE_TTL_SEC, api_type, resolved_url)
    return api_type, resolved_url


async def _resolve_top_active_model(provider_id: str) -> Optional[str]:
    """Load the highest-priority active model configured in DB for a provider."""
    prov = (provider_id or "").lower().strip()
    if not prov:
        return None
    cache_key = f"top_model:{prov}"
    now = time.monotonic()
    cached = _MODEL_META_CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]
    model_key: Optional[str] = None
    try:
        from sqlalchemy import select
        from app.db.session import AsyncSessionLocal
        from app.models.ai_provider_model import AiProviderModel

        async with AsyncSessionLocal() as session:
            model_key = await session.scalar(
                select(AiProviderModel.model_key)
                .where(AiProviderModel.provider_id == prov, AiProviderModel.is_active.is_(True))
                .order_by(AiProviderModel.sort_order.asc(), AiProviderModel.id.asc())
                .limit(1)
            )
    except Exception as exc:
        logger.debug("Top model lookup fallback for %s: %s", prov, exc)
    _MODEL_META_CACHE[cache_key] = (now + _META_CACHE_TTL_SEC, model_key)
    return model_key


async def _load_provider_model_keys(provider_id: str) -> set[str]:
    prov = (provider_id or "").lower().strip()
    cache_key = f"model_keys:{prov}"
    now = time.monotonic()
    cached = _MODEL_META_CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]
    keys: set[str] = set()
    try:
        from sqlalchemy import select
        from app.db.session import AsyncSessionLocal
        from app.models.ai_provider_model import AiProviderModel

        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(AiProviderModel.model_key)
                    .where(AiProviderModel.provider_id == prov, AiProviderModel.is_active.is_(True))
                )
            ).scalars().all()
            keys = {str(k).strip().removeprefix("ag/").removeprefix("models/").lower() for k in rows if k}
    except Exception as exc:
        logger.debug("Provider model list lookup fallback for %s: %s", prov, exc)
    _MODEL_META_CACHE[cache_key] = (now + _META_CACHE_TTL_SEC, keys)
    return keys


async def _load_json_system_setting(key: str) -> dict[str, Any]:
    cache_key = f"setting:{key}"
    now = time.monotonic()
    cached = _MODEL_META_CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]
    parsed: dict[str, Any] = {}
    try:
        from sqlalchemy import select
        from app.db.session import AsyncSessionLocal
        from app.models.system_setting import SystemSetting

        async with AsyncSessionLocal() as session:
            raw = await session.scalar(select(SystemSetting.value).where(SystemSetting.key == key))
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    parsed = {str(k).lower().strip(): v for k, v in data.items()}
    except Exception as exc:
        logger.debug("SystemSetting %s lookup skipped: %s", key, exc)
    _MODEL_META_CACHE[cache_key] = (now + _META_CACHE_TTL_SEC, parsed)
    return parsed


def normalize_vision_image_bytes(img_bytes):
    """All provider payloads declare JPEG; preserve legibility while bounding extreme pixel sizes for speed and token efficiency."""
    from PIL import Image, ImageOps
    import io
    with Image.open(io.BytesIO(img_bytes)) as image:
        w, h = image.size
        ratio = max(w, h) / max(1, min(w, h))
        needs_resize = max(w, h) > 2200 and ratio < 4.5
        if image.format == 'JPEG' and image.getexif().get(274, 1) == 1 and not needs_resize and len(img_bytes) <= 900_000:
            return img_bytes
        oriented = ImageOps.exif_transpose(image)
        if oriented.mode in ('RGBA', 'LA', 'P'):
            rgba = oriented.convert('RGBA')
            oriented = Image.alpha_composite(Image.new('RGBA', rgba.size, 'white'), rgba)
        if max(oriented.size) > 2200 and ratio < 4.5:
            oriented = ImageOps.contain(oriented, (2200, 2200), Image.Resampling.LANCZOS)
        result = io.BytesIO()
        oriented.convert('RGB').save(result, format='JPEG', quality=85, optimize=True)
        return result.getvalue()


def extract_antigravity_output(data: dict) -> str:
    """Normalize provider text/native calls without exposing reasoning/signatures."""
    import json
    response = data.get('response', data)
    candidates = response.get('candidates') or []
    parts = (candidates[0].get('content') or {}).get('parts', []) if candidates else []
    calls = [p.get('functionCall') or p.get('function_call') for p in parts if isinstance(p, dict)]
    calls = [c for c in calls if isinstance(c, dict) and isinstance(c.get('name'), str)]
    if calls:
        def clean(value):
            if isinstance(value, dict):
                result = {}
                for key, item in value.items():
                    canonical = str(key).strip().strip('"')
                    if canonical in result:
                        raise AIVisionError('Tham số functionCall bị trùng.', {'code': 'invalid_tool_arguments'})
                    result[canonical] = clean(item)
                return result
            if isinstance(value, list):
                return [clean(v) for v in value]
            return value
        args = calls[0].get('args', {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError as exc:
                raise AIVisionError('functionCall không có arguments JSON hợp lệ.', {'code': 'invalid_tool_arguments'}) from exc
        if not isinstance(args, dict):
            raise AIVisionError('arguments phải là object.', {'code': 'invalid_tool_arguments'})
        # The EL loop executes exactly one registered call, then replans.
        logger.info('ai_native_call name=%s suggested_count=%d', calls[0]['name'], len(calls))
        return json.dumps({'tool': calls[0]['name'], 'arguments': clean(args)}, ensure_ascii=False)
    text = ''.join(p.get('text', '') for p in parts if isinstance(p, dict) and not p.get('thought')).strip()
    if text:
        return text
    reason = candidates[0].get('finishReason') if candidates else None
    raise AIVisionError('Nhà cung cấp không trả nội dung hoặc lời gọi công cụ hợp lệ.',
                        {'code': 'empty_model_response', 'finish_reason': reason})


def normalize_antigravity_model(model: str, *, alias_map: Optional[Dict[str, str]] = None) -> str:
    """Remove local catalog namespaces without hardcoding specific model IDs."""
    native = (model or '').strip().removeprefix('ag/').removeprefix('models/')
    if not native:
        raise AIVisionError('Chưa chọn model cho kết nối AI.', {'hint': 'missing_selected_model'})
    native = re.sub(r'-tiered\([^)]+\)$', '', native, flags=re.I)
    if alias_map:
        mapped = alias_map.get(native.lower())
        if isinstance(mapped, str) and mapped.strip():
            return mapped.strip()
    return native


async def resolve_antigravity_model(model: str) -> str:
    """Resolve model ID using DB system aliases and active provider catalog without hardcoding models."""
    aliases = await _load_json_system_setting("ai_model_aliases")
    native = normalize_antigravity_model(model, alias_map=aliases)
    # If UI selected an effort variant (e.g. <base>-high) while DB registers <base>-sonar as the active endpoint ID,
    # resolve dynamically against the DB catalog.
    effort_match = re.fullmatch(r'(.+?)-(?:sonar|minimal|low|medium|high|extra[-_]?high)', native, re.I)
    if effort_match:
        base_name = effort_match.group(1).lower()
        active_keys = await _load_provider_model_keys("antigravity")
        sonar_candidate = f"{base_name}-sonar"
        if sonar_candidate in active_keys and native.lower() != sonar_candidate:
            return sonar_candidate
    return native


def antigravity_thinking_config(model: str, *, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Derive thinking configuration from generic effort suffixes or DB overrides without hardcoding models."""
    clean = (model or "").lower().strip().removeprefix("ag/").removeprefix("models/")
    if overrides and clean in overrides and isinstance(overrides[clean], dict):
        return dict(overrides[clean])
    if re.search(r'(?:-|_)extra[-_]?high$', clean):
        return {'thinkingLevel': 'extra_high', 'includeThoughts': False}
    if re.search(r'-high$', clean):
        return {'thinkingLevel': 'high', 'includeThoughts': False}
    if re.search(r'-medium$', clean):
        return {'thinkingLevel': 'medium', 'includeThoughts': False}
    if re.search(r'-low$', clean):
        return {'thinkingLevel': 'low', 'includeThoughts': False}
    if re.search(r'-minimal$', clean):
        return {'thinkingLevel': 'minimal', 'includeThoughts': False}
    if re.search(r'-sonar$', clean):
        return {'thinkingLevel': 'low', 'includeThoughts': False}
    if re.search(r'-tiered\(high\)$', clean):
        return {"thinkingBudget": 8192}
    if re.search(r'-tiered\(low\)$', clean):
        return {"thinkingBudget": 1024}
    return {'includeThoughts': False}


class VisionAnalyzerService:
    @staticmethod
    async def analyze_image(
        image_path: str,
        prompt: str,
        provider: str,
        api_key: str,
        model: str,
        base_url: Optional[str] = None,
        enable_web_search: bool = False,
        project_id: Optional[str] = None,
        json_mode: bool = False,
        response_schema: Optional[Dict[str, Any]] = None,
        kiro_credentials: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Gọi API AI Vision (Gemini/OpenAI/Claude/Antigravity/Codex/OpenRouter/Groq/etc.) để phân tích hình ảnh."""
        try:
            # Validate file exists
            if not Path(image_path).exists():
                raise ImageParsingError(
                    f"File không tồn tại: {image_path}",
                    {"path": image_path}
                )
            
            # Read and encode image
            try:
                with open(image_path, "rb") as f:
                    img_bytes = f.read()
                    img_bytes = normalize_vision_image_bytes(img_bytes)
                    img_b64 = base64.b64encode(img_bytes).decode()
            except PermissionError:
                raise ImageParsingError(
                    f"Không có quyền đọc file: {image_path}",
                    {"path": image_path}
                )
            except Exception as e:
                raise ImageParsingError(
                    f"Lỗi đọc file hình ảnh: {str(e)}",
                    {"path": image_path, "error": str(e)}
                )
            
            prov = (provider or "").lower().strip()
            img_hash = hashlib.sha256(img_bytes).hexdigest()
            prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
            contract_hash=hashlib.sha256(json.dumps(response_schema,sort_keys=True).encode()).hexdigest()[:16]
            cache_key = f"ai_vision_source_v5:{img_hash}:{prov}:{model.lower()}:{prompt_hash}:{enable_web_search}:{json_mode}:{contract_hash}"

            # Kiểm tra cache trước khi gọi API
            try:
                cached_res = await cache_service.get(cache_key) if ai_cache_enabled() else None
                if cached_res:
                    logger.info(f"[VisionAnalyzerService] Cache HIT cho {image_path} ({provider}/{model}). Trả về ngay lập tức.")
                    return cached_res
            except Exception as ce:
                logger.warning(f"[VisionAnalyzerService] Lỗi đọc cache: {ce}")

            logger.info(f"Analyzing image with {provider} ({model})", extra={
                "provider": provider,
                "model": model,
                "image_path": image_path
            })
            
            result = None
            api_type, db_base_url = await _resolve_provider_info(prov)
            effective_base = (base_url or db_base_url).rstrip("/")

            if prov == "kiro":
                from app.services.ai.kiro_direct import call_kiro, prepare_kiro_credentials, raw_kiro_credentials
                if kiro_credentials is None:
                    kiro_credentials = await prepare_kiro_credentials(raw_kiro_credentials(api_key))
                result = await call_kiro(kiro_credentials, model, prompt, img_b64)
            elif api_type == "antigravity_engine" or prov == "antigravity":
                if api_key and api_key.strip().startswith("AIza"):
                    logger.info("[VisionAnalyzerService] Phát hiện API Key Google Studio (AIza) trong cấu hình Antigravity -> Tự động chuyển hướng sang Google Gemini API an toàn.")
                    cleaned_model = model.removeprefix("ag/") if model.startswith("ag/") else model
                    if not cleaned_model or "gemini" not in cleaned_model.lower():
                        cleaned_model = await _resolve_top_active_model("google") or ""
                    if not cleaned_model:
                        raise AIVisionError("Chưa cấu hình model hoạt động cho Google Gemini trong Admin.", {"hint": "missing_selected_model"})
                    result = await VisionAnalyzerService._call_google_genai(
                        img_b64, prompt, api_key, cleaned_model, provider_name="Google", enable_web_search=enable_web_search, json_mode=json_mode, response_schema=response_schema
                    )
                else:
                    result = await VisionAnalyzerService._call_antigravity(
                        img_b64, prompt, api_key, model, enable_web_search=enable_web_search, project_id=project_id, json_mode=json_mode, response_schema=response_schema
                    )
            elif api_type == "openai_codex" or prov == "codex":
                result = await VisionAnalyzerService._call_codex(
                    img_b64, prompt, api_key, model, base_url=base_url
                )
            elif api_type == "anthropic" or prov in ("anthropic", "claude"):
                result = await VisionAnalyzerService._call_anthropic(
                    img_b64, prompt, api_key, model
                )
            elif api_type == "google_gemini" or prov in ("gemini", "google"):
                cleaned_model = model[3:] if model.startswith("ag/") else model
                result = await VisionAnalyzerService._call_google_genai(
                    img_b64, prompt, api_key, cleaned_model, provider_name="Google", enable_web_search=enable_web_search, json_mode=json_mode, response_schema=response_schema
                )
            elif prov == "openai" and not base_url and api_type != "openai_compatible":
                result = await VisionAnalyzerService._call_openai(
                    img_b64, prompt, api_key, model, base_url=effective_base, provider_name="OpenAI"
                )
            elif api_type == "openai_compatible" or effective_base:
                result = await VisionAnalyzerService._call_openai_compatible(
                    img_b64, prompt, api_key, model, base_url=effective_base, provider_name=provider
                )
            else:
                raise AIVisionError(
                    f"Provider không được hỗ trợ hoặc chưa cấu hình base_url: {provider}",
                    {"provider": provider}
                )

            # Lưu vào cache (TTL 7 ngày = 604800s)
            if ai_cache_enabled() and result and len(result) > 20:
                try:
                    await cache_service.set(cache_key, result, expire=604800)
                except Exception as se:
                    logger.warning(f"[VisionAnalyzerService] Lỗi ghi cache: {se}")

            return result
        except (AIVisionError, ImageParsingError):
            raise
        except Exception as e:
            logger.error(f"Unexpected error in analyze_image: {str(e)}", exc_info=True)
            raise AIVisionError(
                f"Lỗi không xác định khi phân tích hình ảnh: {str(e)}",
                {"error": str(e), "provider": provider}
            )

    @staticmethod
    async def analyze_text(
        prompt: str,
        provider: str,
        api_key: str,
        model: str,
        base_url: Optional[str] = None,
        enable_web_search: bool = False,
        project_id: Optional[str] = None,
        use_cache: bool = True,
        kiro_credentials: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Gọi API AI LLM để phân tích dữ liệu văn bản/sơ đồ kỹ thuật."""
        prov = (provider or "").lower().strip()
        prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        cache_key = f"ai_text_source_v3:{prov}:{model.lower()}:{prompt_hash}:{enable_web_search}"

        try:
            cached_res = await cache_service.get(cache_key) if use_cache and ai_cache_enabled() else None
            if cached_res:
                logger.info(f"[VisionAnalyzerService] Cache HIT cho text prompt ({provider}/{model}). Trả về ngay lập tức.")
                return cached_res
        except Exception:
            pass

        result = None
        api_type, db_base_url = await _resolve_provider_info(prov)
        effective_base = (base_url or db_base_url).rstrip("/")

        if prov == "kiro":
            from app.services.ai.kiro_direct import call_kiro, prepare_kiro_credentials, raw_kiro_credentials
            if kiro_credentials is None:
                kiro_credentials = await prepare_kiro_credentials(raw_kiro_credentials(api_key))
            result = await call_kiro(kiro_credentials, model, prompt)
        elif api_type == "antigravity_engine" or prov == "antigravity":
            if api_key and api_key.strip().startswith("AIza"):
                logger.info("[VisionAnalyzerService] Phát hiện API Key Google Studio (AIza) trong cấu hình Antigravity -> Tự động chuyển hướng sang Google Gemini API an toàn.")
                cleaned_model = model.removeprefix("ag/") if model.startswith("ag/") else model
                if not cleaned_model or "gemini" not in cleaned_model.lower():
                    cleaned_model = await _resolve_top_active_model("google") or ""
                if not cleaned_model:
                    raise AIVisionError("Chưa cấu hình model hoạt động cho Google Gemini trong Admin.", {"hint": "missing_selected_model"})
                result = await VisionAnalyzerService._call_google_genai(
                    "", prompt, api_key, cleaned_model, provider_name="Google", enable_web_search=enable_web_search
                )
            else:
                result = await VisionAnalyzerService._call_antigravity(
                    "", prompt, api_key, model, enable_web_search=enable_web_search, project_id=project_id
                )
        elif api_type == "openai_codex" or prov == "codex":
            result = await VisionAnalyzerService._call_codex(
                "", prompt, api_key, model, base_url=base_url
            )
        elif api_type == "anthropic" or prov in ("anthropic", "claude"):
            result = await VisionAnalyzerService._call_anthropic(
                "", prompt, api_key, model
            )
        elif api_type == "google_gemini" or prov in ("gemini", "google"):
            cleaned_model = model[3:] if model.startswith("ag/") else model
            result = await VisionAnalyzerService._call_google_genai(
                "", prompt, api_key, cleaned_model, provider_name="Google", enable_web_search=enable_web_search
            )
        elif prov == "openai" and not base_url and api_type != "openai_compatible":
            result = await VisionAnalyzerService._call_openai(
                "", prompt, api_key, model, base_url=effective_base, provider_name="OpenAI"
            )
        elif api_type == "openai_compatible" or effective_base:
            result = await VisionAnalyzerService._call_openai_compatible(
                "", prompt, api_key, model, base_url=effective_base, provider_name=provider
            )
        else:
            raise AIVisionError(
                f"Provider không được hỗ trợ hoặc chưa cấu hình base_url: {provider}",
                {"provider": provider}
            )

        if use_cache and ai_cache_enabled() and result and len(result) > 20:
            try:
                await cache_service.set(cache_key, result, expire=604800)
            except Exception:
                pass

        return result

    @staticmethod
    async def analyze_document(
        file_paths: list[str],
        prompt: str,
        provider: str,
        api_key: str,
        model: str,
        base_url: Optional[str] = None,
        enable_web_search: bool = False
    ) -> str:
        """Phân tích nhiều file tài liệu/bản vẽ — gọi analyze_image cho từng file ảnh, tổng hợp kết quả."""
        if not file_paths:
            return "```json\n[]\n```"

        results = []
        image_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

        for fp in file_paths:
            try:
                suffix = Path(fp).suffix.lower()
                if suffix in image_exts:
                    res = await VisionAnalyzerService.analyze_image(
                        fp, prompt, provider, api_key, model, base_url=base_url, enable_web_search=enable_web_search
                    )
                else:
                    # Đọc nội dung text của file và phân tích bằng LLM
                    try:
                        with open(fp, "r", encoding="utf-8", errors="replace") as f:
                            content = f.read(20000)
                        file_prompt = f"{prompt}\n\nNội dung file:\n{content}"
                    except Exception:
                        file_prompt = prompt
                    res = await VisionAnalyzerService.analyze_text(
                        file_prompt, provider, api_key, model, base_url=base_url, enable_web_search=enable_web_search
                    )
                results.append(res)
            except Exception as e:
                logger.warning(f"analyze_document error on {fp}: {e}")
                continue

        if len(results) == 1:
            return results[0]

        for r in results:
            if r and "[]" not in r:
                return r
        return results[0] if results else "```json\n[]\n```"

    @staticmethod
    async def _call_openai(
        img_b64: str,
        prompt: str,
        api_key: str,
        model: str,
        base_url: Optional[str] = None,
        provider_name: str = "OpenAI",
    ) -> str:
        """Call OpenAI Vision API với error handling chi tiết"""
        target_base = (base_url or settings.AI_COMPATIBLE_DEFAULT_BASE_URL).rstrip("/")
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json"
        }
        content = [{"type": "text", "text": prompt}]
        if img_b64:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"},
            })
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
        }
        if any(r in (model or "").lower() for r in ["o1", "o3", "o4"]):
            payload["reasoning_effort"] = "low"
        
        timeout = float(settings.AI_VISION_TIMEOUT)
        
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                resp = await client.post(
                    f"{target_base}/chat/completions",
                    json=payload,
                    headers=headers,
                )
                
                if resp.status_code == 401:
                    raise AIAuthenticationError(
                        f"Khóa gateway {provider_name} không hợp lệ hoặc đã hết hạn",
                        {"status_code": 401}
                    )
                elif resp.status_code == 429:
                    raise AIRateLimitError(
                        f"Vượt quá giới hạn sử dụng {provider_name}",
                        {"status_code": 429, "response": resp.text}
                    )
                elif resp.status_code >= 500:
                    raise AIVisionError(
                        f"{provider_name} server error: {resp.status_code}",
                        {"status_code": resp.status_code, "response": resp.text}
                    )
                
                resp.raise_for_status()
                data = resp.json()
                
                usage = data.get("usage")
                if usage:
                    record_ai_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
                if "choices" not in data or len(data["choices"]) == 0:
                    raise AIVisionError(
                        f"{provider_name} response không có choices",
                        {"response": data}
                    )
                
                return data["choices"][0]["message"]["content"]
                
        except httpx.TimeoutException as e:
            logger.error(f"{provider_name} timeout after {timeout}s: {str(e)}")
            raise AITimeoutError(
                f"Hết thời gian chờ {int(timeout)}s khi gọi {provider_name}",
                {"timeout": timeout, "error": str(e)}
            )
        except httpx.NetworkError as e:
            logger.error(f"{provider_name} network error: {str(e)}")
            raise AIVisionError(
                f"Lỗi kết nối mạng với {provider_name}: {str(e)}",
                {"error": str(e)}
            )
        except (AIAuthenticationError, AIRateLimitError, AITimeoutError, AIVisionError):
            raise
        except Exception as e:
            logger.error(f"Unexpected {provider_name} error: {str(e)}", exc_info=True)
            raise AIVisionError(
                f"Lỗi không xác định khi gọi {provider_name}: {str(e)}",
                {"error": str(e)}
            )

    @staticmethod
    async def _call_openai_compatible(
        img_b64: str,
        prompt: str,
        api_key: str,
        model: str,
        base_url: Optional[str] = None,
        provider_name: str = "OpenAI Compatible",
    ) -> str:
        """Call các nhà cung cấp chuẩn OpenAI-compatible (OpenRouter, Groq, xAI, Mistral, Ollama)."""
        prov_key = (provider_name or "").lower().strip()
        if base_url and base_url.strip():
            target_base = base_url.strip().rstrip("/")
        else:
            _, target_base = await _resolve_provider_info(prov_key)

        headers = {
            "Content-Type": "application/json"
        }
        if api_key and api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        content = [{"type": "text", "text": prompt}]
        if img_b64:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"},
            })

        from app.services.ai.nous_direct import apply_nous_attribution, is_nous_endpoint, normalize_nous_model
        from app.services.ai.openrouter_direct import get_openrouter_headers, is_openrouter_endpoint, normalize_openrouter_model
        target_url = f"{target_base}/chat/completions"
        if prov_key == "openrouter" or is_openrouter_endpoint(target_url):
            headers = {**(await get_openrouter_headers()), **headers}
            req_model = normalize_openrouter_model(model)
        elif prov_key == "nous" or is_nous_endpoint(target_url):
            req_model = normalize_nous_model(model)
        else:
            req_model = model
        payload: Dict[str, Any] = {
            "model": req_model,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.1,
        }
        payload = apply_nous_attribution(payload, target_url)

        timeout = float(settings.AI_VISION_TIMEOUT)
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                resp = await client.post(
                    target_url,
                    json=payload,
                    headers=headers,
                )

                if resp.status_code == 401:
                    raise AIAuthenticationError(
                        f"Khóa API {provider_name} không hợp lệ hoặc đã hết hạn",
                        {"status_code": 401, "provider": provider_name}
                    )
                elif resp.status_code == 429:
                    raise AIRateLimitError(
                        f"Vượt quá giới hạn request {provider_name} (429)",
                        {"status_code": 429, "provider": provider_name}
                    )
                elif resp.status_code >= 500:
                    raise AIVisionError(
                        f"{provider_name} server error: {resp.status_code}",
                        {"status_code": resp.status_code, "response": resp.text[:300]}
                    )

                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage") or {}
                record_ai_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
                choices = data.get("choices", [])
                if not choices:
                    raise AIVisionError(
                        f"{provider_name} không trả về choices",
                        {"response": data}
                    )
                return choices[0].get("message", {}).get("content", "")

        except httpx.TimeoutException as e:
            raise AITimeoutError(
                f"Hết thời gian chờ {int(timeout)}s khi gọi {provider_name}",
                {"timeout": timeout, "error": str(e)}
            )
        except (AIAuthenticationError, AIRateLimitError, AITimeoutError, AIVisionError):
            raise
        except Exception as e:
            logger.error(f"Unexpected {provider_name} error: {str(e)}", exc_info=True)
            raise AIVisionError(
                f"Lỗi khi gọi {provider_name}: {str(e)}",
                {"error": str(e)}
            )

    @staticmethod
    async def _call_codex(
        img_b64: str,
        prompt: str,
        api_key: str,
        model: str,
        base_url: Optional[str] = None
    ) -> str:
        """
        Call OpenAI Codex Engine:
        - Nếu API Key là OpenAI API key thông thường (sk-...) -> gọi qua OpenAI API standard.
        - Nếu là Codex OAuth Token hoặc kết nối ChatGPT Backend -> gọi qua Responses API
          https://chatgpt.com/backend-api/codex/responses với header codex_cli_rs/0.154.0.
        """
        clean_key = api_key.strip()
        platform_key = clean_key.startswith("sk-")
        if platform_key:
            endpoint = base_url if base_url and "backend-api/codex" not in base_url else "https://api.openai.com/v1"
        if platform_key and "codex" not in model.lower():
            # Gọi qua OpenAI API tiêu chuẩn
            return await VisionAnalyzerService._call_openai(
                img_b64, prompt, clean_key, model, base_url=endpoint, provider_name="Codex (OpenAI API)"
            )

        # Gọi qua OpenAI Codex Responses API
        codex_url = (endpoint if platform_key else base_url or "https://chatgpt.com/backend-api/codex/responses").rstrip("/")
        if not codex_url.endswith("/responses"):
            codex_url = f"{codex_url}/responses"

        auth_header = clean_key if clean_key.lower().startswith("bearer ") else f"Bearer {clean_key}"
        session_id = f"sess-{uuid.uuid4().hex[:12]}"

        headers = {
            "Authorization": auth_header,
            "Content-Type": "application/json",
            "User-Agent": CODEX_CLI_USER_AGENT,
            "originator": "codex_cli_rs",
            "session_id": session_id,
        }

        content_parts: List[Dict[str, Any]] = [{"type": "input_text", "text": prompt}]
        if img_b64:
            content_parts.append({
                "type": "input_image",
                "image_url": f"data:image/jpeg;base64,{img_b64}"
            })

        payload = {
            "model": model,
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": content_parts
                }
            ],
            "store": False,
            "stream": False,
            "instructions": "You are an expert AI assistant specializing in CAD drawings, electrical single-line diagrams, and BOM extraction.",
            "reasoning": {
                "effort": "low",
                "summary": "auto"
            },
            "include": ["reasoning.encrypted_content"]
        }
        if platform_key:
            headers = {"Authorization": auth_header, "Content-Type": "application/json"}
            payload.pop("reasoning")
            payload.pop("include")

        timeout = float(settings.AI_VISION_TIMEOUT)
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                resp = await client.post(codex_url, headers=headers, json=payload)
                resp_text = resp.text

                # Bắt lỗi capacity / overloaded ẩn
                lower_text = resp_text.lower()
                if "selected model is at capacity" in lower_text or "model_at_capacity" in lower_text:
                    raise AIRateLimitError(
                        f"Codex: Mô hình '{model}' hiện đang quá tải (at capacity). Vui lòng thử lại sau.",
                        {"model": model, "error": "model_at_capacity"}
                    )
                if "server_is_overloaded" in lower_text:
                    raise AIRateLimitError(
                        "Codex: Máy chủ quá tải (server_is_overloaded). Vui lòng thử lại sau.",
                        {"model": model, "error": "server_is_overloaded"}
                    )

                if resp.status_code == 401:
                    raise AIAuthenticationError(
                        "Codex access token không hợp lệ hoặc đã hết hạn",
                        {"status_code": 401}
                    )
                elif resp.status_code == 429:
                    raise AIRateLimitError(
                        "Vượt quá giới hạn sử dụng OpenAI Codex (429)",
                        {"status_code": 429}
                    )

                resp.raise_for_status()
                data = resp.json()

                usage = data.get("usage")
                if usage:
                    record_ai_usage(usage.get("input_tokens", usage.get("prompt_tokens")), usage.get("output_tokens", usage.get("completion_tokens")))
                # Responses API extraction
                if "output" in data and isinstance(data["output"], list):
                    for item in data["output"]:
                        if item.get("type") == "message":
                            parts = item.get("content", [])
                            text = "".join(p.get("text", "") for p in parts if p.get("type") in ("output_text", "text"))
                            if text:
                                return text

                # Fallback format: choices
                if "choices" in data and len(data["choices"]) > 0:
                    return data["choices"][0]["message"]["content"]

                raise AIVisionError(
                    "Codex response không có nội dung văn bản hợp lệ",
                    {"response": data}
                )

        except (AIAuthenticationError, AIRateLimitError, AITimeoutError, AIVisionError):
            raise
        except httpx.TimeoutException as e:
            raise AITimeoutError(
                f"Hết thời gian chờ {int(timeout)}s khi gọi Codex API",
                {"timeout": timeout, "error": str(e)}
            )
        except Exception as e:
            logger.error(f"Unexpected Codex error: {str(e)}", exc_info=True)
            raise AIVisionError(
                f"Lỗi khi gọi Codex: {str(e)}",
                {"error": str(e)}
            )

    @staticmethod
    async def _call_anthropic(
        img_b64: str,
        prompt: str,
        api_key: str,
        model: str
    ) -> str:
        """Call Anthropic Messages API (Claude 3.5 / Claude 3) với Vision & Text."""
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": api_key.strip(),
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json"
        }

        content_parts: List[Dict[str, Any]] = []
        if img_b64:
            content_parts.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": img_b64
                }
            })
        content_parts.append({
            "type": "text",
            "text": prompt
        })

        payload = {
            "model": model,
            "max_tokens": settings.AI_MAX_OUTPUT_TOKENS,
            "messages": [{"role": "user", "content": content_parts}]
        }

        timeout = float(settings.AI_VISION_TIMEOUT)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=15.0)) as client:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code == 401:
                    raise AIAuthenticationError(
                        "Khóa API Anthropic không hợp lệ",
                        {"status_code": 401}
                    )
                elif resp.status_code == 429:
                    raise AIRateLimitError(
                        "Vượt quá giới hạn request Anthropic (429)",
                        {"status_code": 429}
                    )
                elif resp.status_code >= 500:
                    raise AIVisionError(
                        f"Anthropic server error: {resp.status_code}",
                        {"status_code": resp.status_code, "response": resp.text[:300]}
                    )

                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage") or {}
                record_ai_usage(usage.get("input_tokens"), usage.get("output_tokens"))
                content = data.get("content", [])
                text_parts = [p.get("text", "") for p in content if p.get("type") == "text"]
                result = "".join(text_parts).strip()
                if result:
                    return result
                raise AIVisionError("Anthropic response không chứa text", {"response": data})

        except (AIAuthenticationError, AIRateLimitError, AITimeoutError, AIVisionError):
            raise
        except httpx.TimeoutException as e:
            raise AITimeoutError(
                f"Hết thời gian chờ {int(timeout)}s khi gọi Anthropic",
                {"timeout": timeout, "error": str(e)}
            )
        except Exception as e:
            logger.error(f"Unexpected Anthropic error: {str(e)}", exc_info=True)
            raise AIVisionError(f"Lỗi khi gọi Anthropic: {str(e)}", {"error": str(e)})

    @staticmethod
    async def _call_gemini(img_b64: str, prompt: str, api_key: str, model: str, provider_name: str = "Google") -> str:
        """Gọi Google Generative AI trực tiếp."""
        clean_key = api_key.strip()
        target_model = (model or "").strip()
        if target_model.startswith("ag/"):
            target_model = target_model[3:]
        return await VisionAnalyzerService._call_google_genai(img_b64, prompt, clean_key, target_model, provider_name=provider_name)
    
    @staticmethod
    async def _call_antigravity(
        img_b64: str,
        prompt: str,
        token: str,
        model: str,
        enable_web_search: bool = False,
        project_id: Optional[str] = None,
        json_mode: bool = False,
        response_schema: Optional[Dict[str, Any]] = None
    ) -> str:
        """Call Antigravity API với OAuth token (User-Agent 2.11.0, requestId, anti-ban)."""
        clean_token = token.strip()
        # 1. Đổi refresh token 1//... sang access token ya29... nếu cần
        if clean_token.startswith("1//"):
            active_token = await TokenRefreshService.get_active_token(clean_token)
        else:
            active_token = clean_token
        auth_header = active_token if active_token.lower().startswith("bearer ") else f"Bearer {active_token}"
        mapped_model = await resolve_antigravity_model(model)
        logger.info("Antigravity request configured_model=%s native_model=%s", model, mapped_model)
        thinking_overrides = await _load_json_system_setting("ai_model_thinking_configs")
        thinking_config = antigravity_thinking_config(model, overrides=thinking_overrides)

        # 2. Lấy project ID thực tế hoặc dùng default 'aicode-consumers'
        pid = project_id
        if not pid or pid in ("cloudaicompanion-project", ""):
            try:
                real_pid = await TokenRefreshService.get_project_id(active_token)
                pid = real_pid or "aicode-consumers"
            except Exception:
                pid = "aicode-consumers"
        if not pid:
            pid = "aicode-consumers"

        url = "https://daily-cloudcode-pa.googleapis.com/v1internal:generateContent"
        headers = {
            "Authorization": auth_header,
            "Content-Type": "application/json",
            "User-Agent": ANTIGRAVITY_IDE_USER_AGENT,
            "x-request-source": "local",
        }
        req_parts = [{"text": prompt}]
        if img_b64:
            req_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": img_b64}})

        tools = []
        if enable_web_search:
            tools.append({"googleSearch": {}})

        payload: Dict[str, Any] = {
            "project": pid,
            "model": mapped_model,
            "userAgent": "antigravity",
            "requestType": "agent",
            "requestId": f"agent/{uuid.uuid4()}/{int(time.time() * 1000)}/{uuid.uuid4()}/1",
            "request": {
                "sessionId": f"-{int(time.time() * 1000)}",
                "contents": [{
                    "role": "user",
                    "parts": req_parts
                }],
                "generationConfig": {
                    "maxOutputTokens": settings.AI_MAX_OUTPUT_TOKENS,
                    "temperature": 0.1,
                    "thinkingConfig": thinking_config,
                }
            }
        }
        if tools:
            payload["request"]["tools"] = tools
        if 'thinkingLevel' in thinking_config:
            payload['request']['generationConfig'].pop('temperature', None)
        if (json_mode or response_schema) and not mapped_model.lower().startswith('claude') and not tools:
            payload['request']['generationConfig']['responseMimeType'] = 'application/json'
            if response_schema:
                payload['request']['generationConfig']['responseSchema'] = response_schema
        
        timeout = float(settings.AI_VISION_TIMEOUT)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=15.0)) as client:
                deadline=time.monotonic()+timeout
                for network_attempt in range(2):
                    try:
                        # httpx read timeout restarts on each received chunk.
                        # Bound total wall time, including the transport retry.
                        resp = await asyncio.wait_for(client.post(url, headers=headers, json=payload),
                            timeout=max(0,deadline-time.monotonic()))
                        break
                    except (httpx.ReadError,httpx.RemoteProtocolError,httpx.ConnectError):
                        if network_attempt:
                            raise
                        logger.warning('Antigravity connection interrupted; repeating the same read request once.')
                        await asyncio.sleep(.3)

                if resp.status_code == 401:
                    raise AIAuthenticationError(
                        "Antigravity OAuth token không hợp lệ hoặc đã hết hạn",
                        {"status_code": 401}
                    )
                elif resp.status_code == 429:
                    raise AIRateLimitError(
                        f"Vượt quá giới hạn request Antigravity cho model '{mapped_model}' (429)",
                        {"status_code": 429, "model": mapped_model}
                    )
                elif resp.status_code == 404:
                    raise AIVisionError(
                        f"Mô hình Antigravity '{mapped_model}' không tồn tại trên máy chủ Google (HTTP 404).",
                        {"status_code": 404, "model": mapped_model, "response": resp.text[:300]}
                    )
                elif resp.status_code >= 500:
                    raise AIVisionError(
                        f"Antigravity server error ({resp.status_code}): {resp.text[:300]}",
                        {"status_code": resp.status_code}
                    )
                
                resp.raise_for_status()
                data = resp.json()
                result=data.get('response',data)
                usage=result.get('usageMetadata') or {}
                candidates=result.get('candidates') or [{}]
                record_ai_usage(usage.get('promptTokenCount'), usage.get('candidatesTokenCount'), usage.get('thoughtsTokenCount'))
                logger.info('ai_response native_model=%s status=%s model_version=%s prompt_tokens=%s output_tokens=%s thinking_tokens=%s finish_reason=%s',
                    mapped_model,resp.status_code,result.get('modelVersion'),usage.get('promptTokenCount'),
                    usage.get('candidatesTokenCount'),usage.get('thoughtsTokenCount'),candidates[0].get('finishReason'))
                return extract_antigravity_output(data)
                
        except (httpx.TimeoutException,TimeoutError) as e:
            logger.error(f"Antigravity timeout sau {int(timeout)}s: {str(e)}")
            raise AITimeoutError(
                f"Hết thời gian chờ {int(timeout)}s khi gọi Antigravity API",
                {"timeout": timeout, "error": str(e)}
            )
        except (AIAuthenticationError, AIRateLimitError, AITimeoutError, AIVisionError):
            raise
        except Exception as e:
            logger.error(f"Unexpected Antigravity error: {str(e)}", exc_info=True)
            raise AIVisionError(
                f"Lỗi không xác định khi gọi Antigravity: {str(e)}",
                {"error": str(e)}
            )
    
    @staticmethod
    async def _call_google_genai(
        img_b64: str,
        prompt: str,
        api_key: str,
        target_model: str,
        provider_name: str = "Google",
        enable_web_search: bool = False,
        json_mode: bool = False,
        response_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Call Google Generative AI API (Google API key) — chỉ dùng model được chỉ định, không tự ý fallback sang model khác."""
        try:
            clean_model_name = gemini_model_id(target_model)
        except ValueError as exc:
            raise AIVisionError(str(exc), {"hint": "invalid_gemini_model"}) from exc

        timeout = float(settings.AI_VISION_TIMEOUT)
        url = f"{GEMINI_API}/models/{clean_model_name}:generateContent"
        gen_parts = [{"text": prompt}]
        if img_b64:
            gen_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": img_b64}})

        generation_config = {
            "maxOutputTokens": settings.AI_MAX_OUTPUT_TOKENS,
            "temperature": 0.1,
        }
        if (json_mode or response_schema) and not enable_web_search:
            generation_config['responseMimeType'] = 'application/json'
            if response_schema:generation_config['responseSchema']=response_schema
        payload: Dict[str, Any] = {
            "contents": [{
                "parts": gen_parts
            }],
            "generationConfig": generation_config
        }
        if enable_web_search:
            payload["tools"] = [{"google_search": {}}]

        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                resp = await client.post(url, json=payload, headers={"x-goog-api-key": api_key.strip()})
                if resp.status_code == 200:
                    data = resp.json()
                    usage = data.get("usageMetadata") or {}
                    record_ai_usage(usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), usage.get("thoughtsTokenCount"))
                    if "candidates" in data and len(data["candidates"]) > 0:
                        content = data["candidates"][0].get("content", {})
                        parts = content.get("parts", [])
                        text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p and not p.get("thought")]
                        full_text = "".join(text_parts).strip()
                        if full_text:
                            return full_text
                    raise AIVisionError(
                        f"Model '{clean_model_name}' không trả về nội dung text hợp lệ",
                        {"response": data, "model": clean_model_name}
                    )

                if resp.status_code in (401, 403) or (resp.status_code == 400 and "API_KEY_INVALID" in resp.text):
                    raise AIAuthenticationError(
                        f"Khóa API {provider_name} không hợp lệ hoặc đã hết hạn",
                        {"status_code": resp.status_code}
                    )
                elif resp.status_code == 429:
                    retry_note = ""
                    try:
                        err_j = resp.json()
                        msg = err_j.get("error", {}).get("message", "")
                        for line in msg.split("\n"):
                            if "Please retry in" in line or "Quota exceeded" in line:
                                retry_note = f" [{line.strip()}]"
                                break
                    except Exception:
                        pass
                    raise AIRateLimitError(
                        f"{provider_name} API (model '{clean_model_name}') trả về HTTP 429: Vượt quá giới hạn hạn ngạch{retry_note}.",
                        {"status_code": 429, "model": clean_model_name, "detail": resp.text[:300]}
                    )
                elif resp.status_code == 404:
                    raise AIVisionError(
                        f"Model '{clean_model_name}' không tồn tại hoặc không được hỗ trợ trên cổng {provider_name}.",
                        {"status_code": 404, "model": clean_model_name}
                    )
                elif resp.status_code == 400:
                    raise AIVisionError(
                        f"Yêu cầu không hợp lệ khi gọi {provider_name} model '{clean_model_name}': {resp.text[:300]}",
                        {"status_code": 400, "model": clean_model_name}
                    )
                elif resp.status_code == 503:
                    raise AIVisionError(
                        f"{provider_name} service tạm thời không khả dụng (503) — model: {clean_model_name}.",
                        {"status_code": 503, "model": clean_model_name}
                    )
                else:
                    resp.raise_for_status()

            except httpx.TimeoutException as e:
                raise AITimeoutError(
                    f"Hết thời gian chờ {int(timeout)}s khi gọi {provider_name} model '{clean_model_name}'",
                    {"timeout": timeout, "model": clean_model_name, "error": str(e)}
                )
            except (AIAuthenticationError, AIRateLimitError, AITimeoutError, AIVisionError):
                raise
            except Exception as ex:
                raise AIVisionError(
                    f"Lỗi khi gọi {provider_name} model '{clean_model_name}': {str(ex)}",
                    {"model": clean_model_name, "error": str(ex)}
                )
