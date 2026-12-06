import json
import time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.token_estimator import tracked_ai_usage
from app.models.activity_log import ActivityLog
from app.models.ai_connection import AiConnection
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.services.ai.connection_pool import call_connection_request
from app.services.ai.vision_analyzer import VisionAnalyzerService


PLAYGROUND_ACTION = "admin_model_playground"


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=6000)


class PlaygroundRequest(BaseModel):
    connection_id: UUID
    model: str = Field(min_length=1, max_length=255)
    messages: list[ChatMessage] = Field(min_length=1, max_length=12)


async def playground_connections(db):
    rows = (await db.execute(
        select(
            AiConnection.id, AiConnection.name, AiConnection.provider, AiConnection.selected_model,
            AiProvider.name.label("provider_name"), AiProvider.icon.label("provider_icon"),
        )
        .join(AiProvider, AiProvider.id == AiConnection.provider)
        .where(AiConnection.is_active.is_(True), AiProvider.is_active.is_(True),
               AiConnection.api_key != "", AiConnection.status != "inactive")
        .order_by(AiConnection.priority, AiConnection.id)
    )).all()
    providers = {row.provider for row in rows}
    catalog = (await db.execute(
        select(AiProviderModel.provider_id, AiProviderModel.model_key, AiProviderModel.is_active)
        .where(AiProviderModel.provider_id.in_(providers))
        .order_by(AiProviderModel.sort_order, AiProviderModel.id)
    )).all()
    options = {}
    for row in catalog:
        options.setdefault(row.provider_id, {})[row.model_key] = row.is_active
    connections = []
    for row in rows:
        statuses = options.get(row.provider, {})
        models = [name for name, active in statuses.items() if active]
        if row.selected_model and statuses.get(row.selected_model, True) and row.selected_model not in models:
            models.insert(0, row.selected_model)
        if models:
            connections.append({
                "id": str(row.id), "name": row.name, "provider": row.provider,
                "provider_name": row.provider_name, "provider_icon": row.provider_icon,
                "models": models, "default_model": row.selected_model,
            })
    return connections


async def playground_usage(db, user_id: int):
    logs = (await db.execute(
        select(ActivityLog.created_at, ActivityLog.details)
        .where(ActivityLog.action == PLAYGROUND_ACTION, ActivityLog.user_id == user_id)
        .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc()).limit(100)
    )).all()
    recent = [{**row.details, "time": row.created_at.isoformat() + ("Z" if row.created_at.tzinfo is None else "")}
              for row in logs if row.details]
    providers = {}
    for row in recent:
        providers[row["provider"]] = providers.get(row["provider"], 0) + 1
    provider_rows = (await db.execute(select(AiProvider.id, AiProvider.name, AiProvider.icon))).all()
    provider_meta = {}
    for p in provider_rows:
        info = {"id": p.id, "name": p.name, "icon": p.icon}
        provider_meta[p.id] = info
        provider_meta[p.name] = info
    return {
        "requests": len(recent),
        "input": sum(row.get("input") or 0 for row in recent),
        "cached": sum(row.get("cached") or 0 for row in recent),
        "output": sum(row.get("output") or 0 for row in recent),
        "errors": sum(not row.get("success", True) for row in recent),
        "providers": sorted(providers.items(), key=lambda item: (-item[1], item[0])),
        "provider_meta": provider_meta,
        "recent": recent[:20],
    }


async def run_playground_chat(db, user_id: int, payload: PlaygroundRequest):
    if payload.messages[-1].role != "user" or sum(len(item.text) for item in payload.messages) > 24000:
        raise ValueError("Hội thoại quá dài hoặc thiếu tin nhắn người dùng.")
    allowed = next((row for row in await playground_connections(db) if row["id"] == str(payload.connection_id)), None)
    if not allowed or payload.model not in allowed["models"]:
        raise ValueError("Kết nối hoặc model chưa khả dụng.")

    connection = await db.get(AiConnection, payload.connection_id)
    provider = await db.get(AiProvider, connection.provider)
    quotas = connection.quotas if isinstance(connection.quotas, dict) else {}
    transcript = json.dumps([item.model_dump() for item in payload.messages], ensure_ascii=False)
    prompt = "Tiếp tục cuộc hội thoại JSON sau. Trả lời tin nhắn user cuối cùng, chỉ viết nội dung trả lời.\n" + transcript
    start = time.monotonic()
    with tracked_ai_usage() as usage:
        try:
            reply = await call_connection_request(
                VisionAnalyzerService.analyze_text, connection, payload.model,
                {"prompt": prompt, "base_url": quotas.get("base_url") or provider.base_url, "use_cache": False},
            )
            if not reply or not reply.strip():
                raise ValueError("Model không trả về nội dung.")
            error = None
        except Exception:
            reply = None
            error = "Lượt gọi model thất bại. Kiểm tra key, quyền truy cập model hoặc hạn ngạch."
    details = {
        "provider": provider.name, "provider_id": provider.id, "model": payload.model, "success": error is None,
        "input": usage["prompt_tokens"] if usage["calls"] else None,
        "output": usage["output_tokens"] if usage["calls"] else None,
        "ms": round((time.monotonic() - start) * 1000),
    }
    db.add(ActivityLog(user_id=user_id, action=PLAYGROUND_ACTION, details=details))
    await db.commit()
    return {"reply": reply, "error": error, "usage": await playground_usage(db, user_id)}
