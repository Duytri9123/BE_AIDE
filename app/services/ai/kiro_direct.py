"""Kiro authentication, model discovery and AWS EventStream transport."""
from __future__ import annotations

import json
import os
import re
import struct
import time
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.core.exceptions import AIAuthenticationError, AIRateLimitError, AITimeoutError, AIVisionError
from app.core.token_estimator import TokenEstimator, record_ai_usage
from app.services.ai.model_capabilities import capability_from_modalities

KIRO_RUNTIME_BASE_URL = "https://q.us-east-1.amazonaws.com"
KIRO_AUTH_URL = "https://prod.us-east-1.auth.desktop.kiro.dev"
KIRO_BUILDER_START_URL = "https://view.awsapps.com/start"
KIRO_DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
KIRO_DEFAULT_MODEL = "kr/claude-sonnet-4.5"


def is_kiro_endpoint(url: str) -> bool:
    parsed = urlparse(url or "")
    return parsed.scheme == "https" and parsed.hostname in {"proxy.kiro.ai", "q.us-east-1.amazonaws.com"}


def is_kiro_access_token(raw: str) -> bool:
    return (raw or "").strip().startswith("aoaA")


def is_kiro_refresh_token(raw: str) -> bool:
    return (raw or "").strip().startswith("aorA")


def normalize_kiro_model(model: str) -> str:
    return (model or "").strip().removeprefix("kr/")


def raw_kiro_credentials(key: str) -> dict:
    key = (key or "").strip()
    if is_kiro_refresh_token(key):
        return {"refresh_token": key, "auth_method": "social"}
    return {"access_token": key, "auth_method": "oauth" if is_kiro_access_token(key) else "api_key"}


def _oidc_url(region: str) -> str:
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", region):
        raise ValueError("Mã vùng AWS không hợp lệ.")
    return f"https://oidc.{region}.amazonaws.com"


def parse_kiro_credentials_json(raw_json: str) -> dict:
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("JSON thông tin Kiro phải là object.")
    aliases = {
        "access_token": "accessToken", "refresh_token": "refreshToken",
        "profile_arn": "profileArn", "expires_at": "expiresAt",
        "auth_method": "authMethod", "client_id": "clientId", "client_secret": "clientSecret",
        "region": "region",
    }
    credentials = {key: str(data.get(alias) or data.get(key) or "").strip() for key, alias in aliases.items()}
    if not (credentials["access_token"] or credentials["refresh_token"]):
        raise ValueError("JSON thiếu accessToken và refreshToken.")
    return credentials


def load_local_kiro_credentials() -> dict | None:
    paths = [Path.home() / ".aws/sso/cache", Path.home() / ".config/kiro/state/aws-sso-cache"]
    if os.environ.get("LOCALAPPDATA"):
        paths.insert(0, Path(os.environ["LOCALAPPDATA"]) / "Kiro/state/aws-sso-cache")
    for directory in paths:
        for path in directory.glob("kiro-auth*.json"):
            try:
                return parse_kiro_credentials_json(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
    return None


def kiro_token_fields(data: dict, previous: dict | None = None) -> dict:
    previous = previous or {}
    return {
        **previous,
        "access_token": data["accessToken"],
        "refresh_token": data.get("refreshToken") or previous.get("refresh_token", ""),
        "profile_arn": data.get("profileArn") or previous.get("profile_arn", ""),
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=int(data.get("expiresIn") or 3600))).isoformat(),
    }


async def refresh_kiro_credentials(credentials: dict) -> dict:
    refresh = credentials["refresh_token"]
    client_id, client_secret = credentials.get("client_id"), credentials.get("client_secret")
    if client_id and client_secret:
        url = f"{_oidc_url(credentials.get('region') or 'us-east-1')}/token"
        payload = {"clientId": client_id, "clientSecret": client_secret, "refreshToken": refresh, "grantType": "refresh_token"}
    elif credentials.get("auth_method") in {"idc", "builder-id", "external_idp"}:
        raise AIAuthenticationError("Thông tin Kiro thiếu cấu hình cần thiết để gia hạn. Hãy kết nối lại.")
    else:
        url = f"{KIRO_AUTH_URL}/refreshToken"
        payload = {"refreshToken": refresh}
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(url, json=payload)
        _check_status(response, "gia hạn đăng nhập")
        data = response.json()
    if not data.get("accessToken"):
        raise AIAuthenticationError("Kiro không cấp access token mới.")
    return kiro_token_fields(data, credentials)


async def prepare_kiro_credentials(credentials: dict) -> dict:
    expires_at = credentials.get("expires_at")
    try:
        valid = datetime.fromisoformat(expires_at.replace("Z", "+00:00")) > datetime.now(timezone.utc) + timedelta(minutes=1)
    except (TypeError, ValueError, AttributeError):
        valid = False
    if credentials.get("refresh_token") and (not credentials.get("access_token") or not valid):
        credentials = await refresh_kiro_credentials(credentials)
    if not credentials.get("access_token"):
        raise AIAuthenticationError("Kiro cần API key hoặc thông tin đăng nhập hợp lệ.")
    return credentials


def kiro_connection_fields(credentials: dict) -> dict:
    return {f"kiro_{key}": value for key, value in credentials.items() if key != "access_token" and value}


async def resolve_kiro_profile(credentials: dict) -> dict:
    if credentials.get("profile_arn") or credentials.get("auth_method") not in {"builder-id", "idc"}:
        return credentials
    headers = {
        **_kiro_headers(credentials),
        "Accept": "application/json",
        "Content-Type": "application/x-amz-json-1.0",
        "X-Amz-Target": "AmazonCodeWhispererService.ListAvailableProfiles",
    }
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post("https://codewhisperer.us-east-1.amazonaws.com", json={"maxResults": 10}, headers=headers)
    if response.is_success:
        for profile in response.json().get("profiles", []):
            arn = profile.get("arn") or profile.get("profileArn")
            if arn:
                return {**credentials, "profile_arn": arn}
    return credentials


async def prepare_kiro_connection(connection) -> dict:
    from sqlalchemy import update
    from sqlalchemy.orm.attributes import set_committed_value

    from app.db.session import AsyncSessionLocal
    from app.models.ai_connection import AiConnection

    quotas = connection.quotas or {}
    key = (connection.api_key or "").strip()
    credentials = {k.removeprefix("kiro_"): v for k, v in quotas.items() if k.startswith("kiro_")}
    credentials["access_token"] = key
    if is_kiro_refresh_token(key):
        credentials["refresh_token"] = key
        credentials["access_token"] = ""
    if connection.auth_type == "api_key" and not credentials.get("auth_method"):
        credentials["auth_method"] = "oauth" if is_kiro_access_token(key) else "api_key"

    refreshed = await prepare_kiro_credentials(credentials)
    if refreshed is not credentials and connection.id is not None:
        updated_quotas = {**quotas, **kiro_connection_fields(refreshed)}
        async with AsyncSessionLocal.begin() as db:
            result = await db.execute(
                update(AiConnection)
                .where(AiConnection.id == connection.id, AiConnection.api_key == key)
                .values(api_key=refreshed["access_token"], quotas=updated_quotas)
            )
        if result.rowcount:
            set_committed_value(connection, "api_key", refreshed["access_token"])
            set_committed_value(connection, "quotas", updated_quotas)
    return refreshed


def _kiro_headers(credentials: dict) -> dict:
    token = credentials["access_token"]
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.amazon.eventstream"}
    method = credentials.get("auth_method")
    if method == "api_key":
        headers["TokenType"] = "API_KEY"
    else:
        headers["x-amz-sso-bearer"] = token
        if method == "external_idp":
            headers["TokenType"] = "EXTERNAL_IDP"
    if credentials.get("profile_arn"):
        headers["x-amzn-codewhisperer-profile-arn"] = credentials["profile_arn"]
    return headers


def _check_status(response: httpx.Response, action: str) -> None:
    status = response.status_code
    if response.is_success:
        return
    details = {"provider": "kiro", "status_code": status}
    message = f"Kiro trả về HTTP {status} khi {action}."
    if status in {401, 403}:
        raise AIAuthenticationError(message, details)
    if status == 429:
        raise AIRateLimitError(message, details)
    raise AIVisionError(message, details)


async def discover_kiro_models(credentials: dict) -> dict[str, tuple[str, str | None]]:
    params = {"origin": "AI_EDITOR"}
    if credentials.get("profile_arn"):
        params["profileArn"] = credentials["profile_arn"]
    headers = {**_kiro_headers(credentials), "Accept": "application/json"}
    models = {}
    async with httpx.AsyncClient(timeout=20) as client:
        while True:
            response = await client.get(f"{KIRO_RUNTIME_BASE_URL}/ListAvailableModels", params=params, headers=headers)
            _check_status(response, "lấy danh sách model")
            page = response.json()
            for model in page.get("models", []):
                key = model.get("modelId")
                if not key or len(key) > 252:
                    continue
                inputs = [str(kind).lower() for kind in model.get("supportedInputTypes") or []]
                models[f"kr/{key}"] = (str(model.get("modelName") or key)[:255], capability_from_modalities(inputs))
            cursor = page.get("nextToken")
            if not cursor:
                return models
            if cursor == params.get("nextToken"):
                raise AIVisionError("Kiro trả về mã phân trang bị lặp.")
            params["nextToken"] = cursor


async def sync_kiro_catalog(db, catalog: dict, *, prune: bool = False) -> list:
    from sqlalchemy import select
    from app.models.ai_provider_model import AiProviderModel

    rows = list(await db.scalars(select(AiProviderModel).where(AiProviderModel.provider_id == "kiro")))
    by_key = {row.model_key: row for row in rows}
    for index, (key, (label, capability)) in enumerate(catalog.items()):
        row = by_key.get(key)
        if row is None:
            row = AiProviderModel(provider_id="kiro", model_key=key, is_active=True)
            db.add(row)
            rows.append(row)
        row.label, row.sort_order = label, index
        if row.input_capability is None:
            row.input_capability = capability
    if prune:
        for row in rows:
            if row.model_key not in catalog:
                row.is_active = False
    await db.flush()
    return rows


def _decode_kiro_reply(body: bytes) -> str:
    """Read the native binary frames even when HTTP labels them application/json."""
    chunks = []
    offset = 0
    while offset < len(body):
        if len(body) - offset < 16:
            raise AIVisionError("Phản hồi Kiro kết thúc giữa khung dữ liệu.")
        size, header_size, prelude_crc = struct.unpack_from(">III", body, offset)
        end = offset + size
        if size < 16 or end > len(body) or header_size > size - 16:
            raise AIVisionError("Kiro trả về khung dữ liệu không hợp lệ.")
        header_end = offset + 12 + header_size
        if (
            zlib.crc32(body[offset:offset + 8]) != prelude_crc
            or zlib.crc32(body[offset:end - 4]) != struct.unpack_from(">I", body, end - 4)[0]
        ):
            raise AIVisionError("Không thể kiểm tra tính toàn vẹn phản hồi Kiro.")
        headers = body[offset + 12:header_end]
        if b"\x0d:message-type\x07\x00\x09exception" in headers or b"\x0d:message-type\x07\x00\x05error" in headers:
            raise AIVisionError("Kiro báo lỗi khi xử lý yêu cầu.")
        if b"\x0b:event-type\x07\x00\x16assistantResponseEvent" in headers:
            data = json.loads(body[header_end:end - 4])
            chunks.append(data.get("content") or "")
        offset = end
    reply = "".join(chunks).strip()
    if not reply:
        raise AIVisionError("Kiro không trả về nội dung văn bản.")
    return reply


async def call_kiro(credentials: dict, model: str, prompt: str, image_b64: str = "", *, max_tokens: int | None = None) -> str:
    message = {"content": prompt, "modelId": normalize_kiro_model(model), "origin": "AI_EDITOR"}
    if image_b64:
        message["images"] = [{"format": "jpeg", "source": {"bytes": image_b64}}]
    payload = {"conversationState": {
        "chatTriggerType": "MANUAL", "conversationId": str(uuid.uuid4()),
        "currentMessage": {"userInputMessage": message},
    }}
    if credentials.get("profile_arn"):
        payload["profileArn"] = credentials["profile_arn"]
    if max_tokens is not None:
        payload["inferenceConfig"] = {"maxTokens": max_tokens}
    try:
        from app.core.config import settings

        async with httpx.AsyncClient(timeout=float(settings.AI_VISION_TIMEOUT)) as client:
            response = await client.post(
                f"{KIRO_RUNTIME_BASE_URL}/generateAssistantResponse", headers=_kiro_headers(credentials), json=payload,
            )
        _check_status(response, "gọi model")
    except httpx.TimeoutException as exc:
        raise AITimeoutError("Hết thời gian chờ Kiro.") from exc
    except httpx.RequestError as exc:
        raise AIVisionError("Không kết nối được với Kiro.") from exc
    reply = _decode_kiro_reply(response.content)
    record_ai_usage(TokenEstimator.estimate_from_text(prompt), TokenEstimator.estimate_from_text(reply))
    return reply


async def test_kiro(credentials: dict, model: str, prompt: str) -> dict:
    start = time.monotonic()
    text = await call_kiro(credentials, model, prompt, max_tokens=512)
    return {"text": text, "latency_ms": int((time.monotonic() - start) * 1000)}


async def start_kiro_device_flow(region: str, start_url: str) -> tuple[dict, dict]:
    base = _oidc_url(region)
    registration = {
        "clientName": "AIDE", "clientType": "public",
        "scopes": ["codewhisperer:completions", "codewhisperer:analysis", "codewhisperer:conversations"],
        "grantTypes": [KIRO_DEVICE_GRANT, "refresh_token"],
    }
    if start_url == KIRO_BUILDER_START_URL:
        registration["issuerUrl"] = "https://identitycenter.amazonaws.com/ssoins-722374e8c3c8e6c6"
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(f"{base}/client/register", json=registration)
        _check_status(response, "đăng ký OAuth")
        data = response.json()
        client_auth = {"clientId": data["clientId"], "clientSecret": data["clientSecret"]}
        response = await client.post(f"{base}/device_authorization", json={**client_auth, "startUrl": start_url})
        _check_status(response, "tạo mã đăng nhập")
        data = response.json()
    return {**client_auth, "deviceCode": data["deviceCode"], "region": region}, data


async def poll_kiro_device_flow(device: dict) -> dict:
    base = _oidc_url(device["region"])
    payload = {k: device[k] for k in ("clientId", "clientSecret", "deviceCode")}
    payload["grantType"] = KIRO_DEVICE_GRANT
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(f"{base}/token", json=payload)
    data = response.json()
    if data.get("error") in {"authorization_pending", "slow_down"}:
        return data
    _check_status(response, "xác nhận mã đăng nhập")
    return data
