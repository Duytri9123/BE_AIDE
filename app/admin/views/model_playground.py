import asyncio
import base64
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.token_estimator import tracked_ai_usage
from app.models.activity_log import ActivityLog
from app.models.ai_connection import AiConnection
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.models.system_setting import SystemSetting
from app.services.ai.connection_pool import call_connection_request
from app.services.ai.model_capabilities import can_read_image, classify_model_capability
from app.services.ai.vision_analyzer import VisionAnalyzerService


PLAYGROUND_ACTION = "admin_model_playground"
CHAT_HISTORY_KEY_PREFIX = "admin_chatbot_history:"


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=6000)


class ChatAttachment(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    mime: str = Field(default="application/octet-stream", max_length=120)
    data_b64: str = Field(default="", max_length=25_000_000)
    text_excerpt: str = Field(default="", max_length=20000)


class PlaygroundRequest(BaseModel):
    connection_id: UUID
    model: str = Field(min_length=1, max_length=255)
    messages: list[ChatMessage] = Field(min_length=1, max_length=24)
    attachments: list[ChatAttachment] = Field(default_factory=list, max_length=5)


class ChatSessionRecord(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=160)
    connection_id: str = Field(default="", max_length=64)
    model: str = Field(default="", max_length=255)
    updated_at: str = Field(default="", max_length=64)
    messages: list[ChatMessage] = Field(default_factory=list, max_length=40)


async def load_chat_history(db, user_id: int) -> list[dict]:
    setting = await db.scalar(select(SystemSetting).where(SystemSetting.key == f"{CHAT_HISTORY_KEY_PREFIX}{user_id}"))
    if not setting or not setting.value:
        return []
    try:
        raw = json.loads(setting.value)
        if not isinstance(raw, list):
            return []
        valid = []
        for item in raw[:25]:
            try:
                valid.append(ChatSessionRecord.model_validate(item).model_dump())
            except Exception:
                continue
        return valid
    except Exception:
        return []


async def save_chat_history(db, user_id: int, sessions: list[dict]) -> list[dict]:
    cleaned = [ChatSessionRecord.model_validate(item).model_dump() for item in sessions[:25]]
    key = f"{CHAT_HISTORY_KEY_PREFIX}{user_id}"
    setting = await db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    if setting is None:
        setting = SystemSetting(key=key)
        db.add(setting)
    setting.value = json.dumps(cleaned, ensure_ascii=False)
    await db.commit()
    return cleaned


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
        select(
            AiProviderModel.provider_id, AiProviderModel.model_key, AiProviderModel.is_active,
            AiProviderModel.label, AiProviderModel.input_capability,
        )
        .where(AiProviderModel.provider_id.in_(providers))
        .order_by(AiProviderModel.sort_order, AiProviderModel.id)
    )).all()
    options = {}
    for row in catalog:
        options.setdefault(row.provider_id, {})[row.model_key] = row
    connections = []
    for row in rows:
        registered = options.get(row.provider, {})
        models = [name for name, entry in registered.items() if entry.is_active]
        if row.selected_model and row.selected_model not in registered:
            models.insert(0, row.selected_model)
        if models:
            image_models = []
            for name in models:
                entry = registered.get(name)
                capability = classify_model_capability(
                    row.provider, name, entry.label if entry else "",
                    configured=entry.input_capability if entry else None,
                )
                if can_read_image(capability):
                    image_models.append(name)
            connections.append({
                "id": str(row.id), "name": row.name, "provider": row.provider,
                "provider_name": row.provider_name, "provider_icon": row.provider_icon,
                "models": models, "default_model": row.selected_model, "image_models": image_models,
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


def _find_cached_dxf_for_bytes(raw_bytes: bytes) -> Path | None:
    from app.core.config import settings
    digest = hashlib.sha256(raw_bytes).hexdigest()[:12]
    storage_root = Path(settings.UPLOAD_DIR).resolve().parent
    for pattern in (f"**/.*/*__converted_{digest}.dxf", f"**/.cad-analysis/*__converted_{digest}.dxf", f"chatbot_cache/{digest}.dxf"):
        for candidate in storage_root.glob(pattern):
            if candidate.is_file():
                return candidate
    return None


async def _extract_attachment_evidence(att: ChatAttachment, tmpdir: str, index: int) -> tuple[str, str | None]:
    """Parse CAD (.dwg/.dxf), PDF, Excel, text, or image the same way ELQuote reads sources."""
    safe_name = os.path.basename(att.name or f"file_{index}")
    ext = Path(safe_name).suffix.lower()
    is_img = att.mime.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

    if is_img and att.data_b64:
        img_path = os.path.join(tmpdir, f"att_{index}{ext or '.png'}")
        raw_b64 = att.data_b64.split(",", 1)[-1]
        with open(img_path, "wb") as f:
            f.write(base64.b64decode(raw_b64))
        return f"[Ảnh đính kèm: {safe_name}]", img_path

    if att.data_b64 and ext in {".dwg", ".dxf", ".pdf", ".xlsx", ".xls", ".docx"}:
        raw_bytes = base64.b64decode(att.data_b64.split(",", 1)[-1])
        src_path = os.path.join(tmpdir, f"att_{index}_{safe_name}")
        with open(src_path, "wb") as f:
            f.write(raw_bytes)

        if ext in {".dwg", ".dxf"}:
            from app.core.config import settings
            from app.services.ingestion.cad_parser import CadParserService
            from app.services.ingestion.cad_source_evidence import cad_evidence, cad_transcript

            cached_dxf = _find_cached_dxf_for_bytes(raw_bytes) if ext == ".dwg" else Path(src_path)
            if cached_dxf:
                analysis_path = str(cached_dxf)
            else:
                digest = hashlib.sha256(raw_bytes).hexdigest()[:12]
                cache_dir = Path(settings.UPLOAD_DIR).resolve().parent / "chatbot_cache"
                cache_dir.mkdir(parents=True, exist_ok=True)
                persisted = cache_dir / f"{digest}_{safe_name}"
                persisted.write_bytes(raw_bytes)
                analysis_path = await asyncio.to_thread(CadParserService.prepare_analysis_path, str(persisted))

            evidence = await asyncio.to_thread(cad_evidence, analysis_path, None)
            transcript = await asyncio.to_thread(cad_transcript, evidence)
            cached_png = next((Path(analysis_path).parent / ".cad-analysis").glob(f"{Path(analysis_path).stem}-sld-v8-*.png"), None)
            if not cached_png:
                cached_png = next(Path(analysis_path).parent.glob(f"{Path(analysis_path).stem}-sld-v8-*.png"), None)
            labels_count = len(evidence.get("labels") or [])
            combined = f"[Bản vẽ CAD ({safe_name}) — {labels_count} nhãn CAD trích xuất]\n{transcript[:18000]}"
            return combined, str(cached_png) if cached_png and cached_png.is_file() else None

        if ext == ".pdf":
            from app.services.ai.requirement_analysis import render_pdf_page
            import pymupdf

            with pymupdf.open(src_path) as doc:
                total_pages = len(doc)
            img_out = os.path.join(tmpdir, f"att_{index}_page1.png")
            native_text = await asyncio.to_thread(render_pdf_page, src_path, 1, img_out, None)
            summary = f"[PDF ({safe_name}) — {total_pages} trang]\n{native_text[:10000]}"
            return summary, img_out

        if ext in {".xlsx", ".xls"}:
            from app.admin.views.project_file_viewer import build_spreadsheet_preview

            data = await asyncio.to_thread(build_spreadsheet_preview, Path(src_path))
            lines = []
            for sheet in (data.get("sheets") or [])[:4]:
                lines.append(f"Sheet: {sheet.get('name')}")
                for row in (sheet.get("rows") or [])[:60]:
                    lines.append(" | ".join(str(c) for c in row))
            return f"[Bảng tính ({safe_name})]\n" + "\n".join(lines)[:12000], None

    if att.text_excerpt:
        return f"[Tệp đính kèm: {safe_name}]\n{att.text_excerpt[:8000]}", None
    return f"[Tệp đính kèm: {safe_name} ({att.mime})]", None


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
    start = time.monotonic()
    with tracked_ai_usage() as usage:
        try:
            with tempfile.TemporaryDirectory(prefix="aide_chatbot_") as tmpdir:
                attachment_notes = []
                image_paths = []
                for idx, att in enumerate(payload.attachments):
                    note, img_path = await _extract_attachment_evidence(att, tmpdir, idx)
                    attachment_notes.append(note)
                    if img_path:
                        image_paths.append(img_path)

                extra_files = (
                    "\n\nDữ liệu nguồn đính kèm (đã trích xuất theo chuẩn ELQuote — chỉ dựa trên dữ liệu thực tế đọc được, không bịa thông số):\n"
                    + "\n---\n".join(attachment_notes)
                ) if attachment_notes else ""
                prompt = (
                    "Bạn là trợ lý Chatbot AI kỹ thuật điện & CAD của hệ thống ElQuote. "
                    "Trả lời tự nhiên, chính xác bằng tiếng Việt dựa trên lịch sử hội thoại và nguồn đính kèm (nếu có):\n"
                    + transcript + extra_files
                )
                if image_paths:
                    reply = await call_connection_request(
                        VisionAnalyzerService.analyze_image, connection, payload.model,
                        {"image_path": image_paths[0], "prompt": prompt, "base_url": quotas.get("base_url") or provider.base_url},
                    )
                else:
                    reply = await call_connection_request(
                        VisionAnalyzerService.analyze_text, connection, payload.model,
                        {"prompt": prompt, "base_url": quotas.get("base_url") or provider.base_url, "use_cache": False},
                    )
            if not reply or not reply.strip():
                raise ValueError("Model không trả về nội dung.")
            error = None
        except Exception as exc:
            reply = None
            error = f"Lượt gọi model thất bại ({type(exc).__name__}). Kiểm tra key, file hoặc hạn ngạch."
    details = {
        "provider": provider.name, "provider_id": provider.id, "model": payload.model, "success": error is None,
        "input": usage["prompt_tokens"] if usage["calls"] else None,
        "output": usage["output_tokens"] if usage["calls"] else None,
        "ms": round((time.monotonic() - start) * 1000),
    }
    db.add(ActivityLog(user_id=user_id, action=PLAYGROUND_ACTION, details=details))
    await db.commit()
    return {"reply": reply, "error": error, "usage": await playground_usage(db, user_id)}
