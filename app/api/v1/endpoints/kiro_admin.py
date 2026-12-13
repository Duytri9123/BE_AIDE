"""Kiro account setup through the native Kiro APIs."""
import json
import re
import time
import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from redis.asyncio import from_url
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin_session_or_token
from app.core.config import settings
from app.core.exceptions import AIVisionError
from app.db.session import get_db
from app.models.ai_connection import AiConnection
from app.models.ai_provider import AiProvider
from app.models.user import User
from app.services.ai.kiro_direct import (
    KIRO_BUILDER_START_URL, KIRO_DEFAULT_MODEL, KIRO_RUNTIME_BASE_URL, call_kiro,
    discover_kiro_models, is_kiro_access_token, is_kiro_refresh_token, kiro_connection_fields,
    kiro_token_fields, load_local_kiro_credentials, normalize_kiro_model, parse_kiro_credentials_json,
    poll_kiro_device_flow, prepare_kiro_credentials, resolve_kiro_profile, start_kiro_device_flow, sync_kiro_catalog,
)

router = APIRouter(prefix="/kiro")


class KiroImportRequest(BaseModel):
    json_credentials: str | None = Field(default=None, max_length=32_000)
    refresh_token: str | None = Field(default=None, max_length=8_000)
    access_token: str | None = Field(default=None, max_length=1000)
    api_key: str | None = Field(default=None, max_length=1000)
    use_local: bool = False
    name: str | None = Field(default=None, max_length=255)
    selected_model: str | None = Field(default=None, max_length=255)
    priority: int = Field(default=1, ge=1, le=99)


async def save_kiro_account(db: AsyncSession, credentials: dict, payload: KiroImportRequest) -> dict:
    previous_refresh = credentials.get("refresh_token")
    credentials = await resolve_kiro_profile(await prepare_kiro_credentials(credentials))
    access_token = credentials["access_token"]
    if len(access_token) > 1000:
        raise ValueError("Thông tin đăng nhập Kiro vượt quá kích thước lưu trữ hiện tại.")
    catalog = await discover_kiro_models(credentials)
    if not catalog:
        raise ValueError("Tài khoản Kiro chưa có model khả dụng.")
    model = (
        f"kr/{normalize_kiro_model(payload.selected_model)}" if payload.selected_model
        else KIRO_DEFAULT_MODEL if KIRO_DEFAULT_MODEL in catalog else next(iter(catalog))
    )
    if model not in catalog:
        raise ValueError("Model đã chọn không có trong danh mục của tài khoản Kiro.")
    start = time.monotonic()
    reply = await call_kiro(credentials, model, "Reply with exactly OK.", max_tokens=32)
    elapsed = int((time.monotonic() - start) * 1000)

    provider = await db.get(AiProvider, "kiro")
    if provider is None:
        provider = AiProvider(
            id="kiro", slug="kiro", name="Kiro AI", api_type="openai_compatible",
            base_url=KIRO_RUNTIME_BASE_URL, icon="/admin/static/providers/kiro.png",
            learn_more_url="https://kiro.ai", sort_order=12,
        )
        db.add(provider)
    elif provider.base_url == "https://proxy.kiro.ai/v1":
        provider.base_url = KIRO_RUNTIME_BASE_URL
    if not provider.description or provider.description.startswith("Kiro AI — Truy cập Claude"):
        provider.description = "Kết nối trực tiếp với Kiro và đồng bộ model theo tài khoản."
    await db.flush()

    connections = list(await db.scalars(select(AiConnection).where(AiConnection.provider == "kiro")))
    refresh = credentials.get("refresh_token")
    refresh_tokens = {token for token in (refresh, previous_refresh) if token}
    connection = next((
        c for c in connections if c.api_key == access_token
        or (c.quotas or {}).get("kiro_refresh_token") in refresh_tokens
    ), None)
    rows = await sync_kiro_catalog(db, catalog, prune=not any(c.is_active and c is not connection for c in connections))
    next(row for row in rows if row.model_key == model).is_active = True
    if connection is None:
        connection = AiConnection(provider="kiro", name=(payload.name or "").strip() or f"Kiro #{len(connections) + 1}")
        db.add(connection)
    connection.api_key = access_token
    connection.selected_model = model
    connection.priority = payload.priority
    connection.auth_type = "api_key" if credentials.get("auth_method") == "api_key" else "oauth"
    connection.is_active = True
    connection.status = "active"
    connection.quotas = {**(connection.quotas or {}), **kiro_connection_fields(credentials)}
    name = connection.name
    await db.commit()
    return {
        "success": True, "message": f"Đã kết nối trực tiếp với Kiro ({name}).",
        "connection_name": name, "model_used": model, "latency_ms": elapsed, "response_text": reply,
    }


@router.post("/import-token")
async def kiro_import_token(payload: KiroImportRequest, db: AsyncSession = Depends(get_db)):
    try:
        if payload.use_local:
            credentials = load_local_kiro_credentials()
            if credentials is None:
                raise ValueError("Chưa tìm thấy phiên Kiro IDE trên máy chạy AIDE.")
        elif payload.json_credentials:
            credentials = parse_kiro_credentials_json(payload.json_credentials)
        elif payload.api_key and payload.api_key.strip():
            credentials = {"access_token": payload.api_key.strip(), "auth_method": "api_key"}
        elif payload.refresh_token and is_kiro_refresh_token(payload.refresh_token):
            credentials = {"refresh_token": payload.refresh_token.strip(), "auth_method": "social"}
        elif payload.access_token and is_kiro_access_token(payload.access_token):
            credentials = {"access_token": payload.access_token.strip(), "auth_method": "oauth"}
        else:
            raise ValueError("Nhập API key, token Kiro hợp lệ hoặc chọn dùng phiên Kiro IDE.")
        return await save_kiro_account(db, credentials, payload)
    except (ValueError, AIVisionError) as exc:
        return {"success": False, "message": str(exc)}
    except httpx.RequestError:
        return {"success": False, "message": "Không kết nối được với Kiro."}


@router.get("/detect-local-token")
async def kiro_detect_local_token():
    return {"found": load_local_kiro_credentials() is not None}


class KiroIAMStartRequest(BaseModel):
    idc_url: str = Field(max_length=300)
    region: str = Field(max_length=30)


def _redis():
    return from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=3, socket_timeout=3)


async def _start_oauth(admin_id: int, region: str, start_url: str, method: str) -> dict:
    try:
        device, info = await start_kiro_device_flow(region, start_url)
        state = uuid.uuid4().hex
        ttl = min(int(info["expiresIn"]), 900)
        interval = max(int(info.get("interval") or 5), 1)
        device.update({"method": method, "interval": interval, "next_poll": time.time() + interval})
        async with _redis() as client:
            await client.set(f"aide:kiro:device:{admin_id}:{state}", json.dumps(device), ex=ttl)
        return {
            "state": state, "user_code": info["userCode"], "verification_uri": info["verificationUri"],
            "auth_url": info.get("verificationUriComplete") or info["verificationUri"], "interval": interval,
        }
    except (ValueError, AIVisionError) as exc:
        raise HTTPException(400, str(exc)) from exc
    except (httpx.RequestError, RedisError) as exc:
        raise HTTPException(503, "Không thể khởi tạo phiên đăng nhập AWS.") from exc


@router.post("/builder-id-start-oauth")
async def kiro_builder_id_start_oauth(admin: User = Depends(get_current_admin_session_or_token)):
    return await _start_oauth(admin.id, "us-east-1", KIRO_BUILDER_START_URL, "builder-id")


@router.post("/iam-start-oauth")
async def kiro_iam_start_oauth(req: KiroIAMStartRequest, admin: User = Depends(get_current_admin_session_or_token)):
    if not re.fullmatch(r"https://[a-zA-Z0-9-]+\.awsapps\.com/start/?", req.idc_url):
        raise HTTPException(400, "Nhập Start URL từ AWS IAM Identity Center (https://…awsapps.com/start).")
    return await _start_oauth(admin.id, req.region, req.idc_url, "idc")


@router.post("/oauth-poll")
async def kiro_oauth_poll(
    state: str, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin_session_or_token),
):
    if not re.fullmatch(r"[a-f0-9]{32}", state):
        raise HTTPException(400, "Phiên đăng nhập Kiro không hợp lệ.")
    key = f"aide:kiro:device:{admin.id}:{state}"
    try:
        async with _redis() as client:
            async with client.lock(f"{key}:lock", timeout=420, blocking_timeout=2):
                raw = await client.get(key)
                if not raw:
                    return {"status": "error", "message": "Phiên đăng nhập Kiro đã hết hạn."}
                device = json.loads(raw)
                if "result" in device:
                    return device["result"]
                wait = device["next_poll"] - time.time()
                if wait > 0:
                    return {"status": "pending", "interval": max(1, int(wait) + 1)}
                data = await poll_kiro_device_flow(device)
                if data.get("error") in {"authorization_pending", "slow_down"}:
                    if data["error"] == "slow_down":
                        device["interval"] += 5
                    device["next_poll"] = time.time() + device["interval"]
                    await client.set(key, json.dumps(device), keepttl=True, xx=True)
                    return {"status": "pending", "interval": device["interval"]}
                credentials = kiro_token_fields(data, {
                    "auth_method": device["method"], "client_id": device["clientId"],
                    "client_secret": device["clientSecret"], "region": device["region"],
                })
                saved = await save_kiro_account(db, credentials, KiroImportRequest())
                result = {"status": "success", "message": saved["message"]}
                await client.set(key, json.dumps({"result": result}), ex=90)
                return result
    except (ValueError, AIVisionError) as exc:
        return {"status": "error", "message": str(exc)}
    except (httpx.RequestError, RedisError):
        return {"status": "error", "message": "Không thể xác nhận phiên đăng nhập Kiro. Hãy thử lại."}
