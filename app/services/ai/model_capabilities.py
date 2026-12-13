"""Phân loại năng lực model AI theo khả năng đọc ảnh (Vision) và đọc chữ (Text)."""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Literal, TypeVar, cast

ModelCapability = Literal["all", "both", "vision", "file", "text"]

CAPABILITY_META: dict[str, dict[str, str | int]] = {
    "all": {
        "key": "all",
        "label": "Ảnh, Text & File",
        "group_label": "Đọc Ảnh, Text & File (Ưu tiên)",
        "short": "Ảnh · Text · File",
        "rank": 0,
    },
    "both": {
        "key": "both",
        "label": "Ảnh & Text",
        "group_label": "Đọc Ảnh & Text",
        "short": "Ảnh & Text",
        "rank": 1,
    },
    "vision": {
        "key": "vision",
        "label": "Chỉ đọc ảnh",
        "group_label": "Chỉ đọc ảnh (Vision)",
        "short": "Đọc ảnh",
        "rank": 2,
    },
    "file": {
        "key": "file",
        "label": "Chỉ đọc File",
        "group_label": "Đọc File & Text",
        "short": "Đọc File",
        "rank": 3,
    },
    "text": {
        "key": "text",
        "label": "Chỉ đọc Text",
        "group_label": "Chỉ đọc Text / Suy luận",
        "short": "Đọc Text",
        "rank": 4,
    },
}

_VISION_ONLY_RE = re.compile(
    r"(?:^|[-_/])(ocr|paddleocr|deepseek-ocr|olmocr|dots-ocr|trocr)(?:$|[-_/])",
    re.IGNORECASE,
)
_EXPLICIT_MULTIMODAL_RE = re.compile(
    r"(?:vision|[-_/]vl\b|qwen2\.5-?vl|qwen3-?vl|llava|minicpm-v|pixtral|multimodal|nemotron-3\.5-bolt|neva|vila|llama-4|gemma-?3)",
    re.IGNORECASE,
)
_TEXT_ONLY_SUFFIX_RE = re.compile(
    r"(?:^|[-_/])(embedding|embed|rerank|tts|stt|whisper|transcribe|audio|codestral|coder)(?:$|[-_/])",
    re.IGNORECASE,
)

_FULL_MULTIMODAL_RE = re.compile(
    r"(?:claude-(?:sonnet|opus)|gemini|gpt-(?:4o|4\.1|4\.5|5|6)|grok-4|qwen2\.5-?vl|qwen3-?vl|llama-4|pixtral)",
    re.IGNORECASE,
)

_T = TypeVar("_T")


def capability_from_modalities(modalities: object) -> ModelCapability | None:
    if not isinstance(modalities, list) or not modalities:
        return None
    has_image = "image" in modalities
    has_text = "text" in modalities
    has_file = any(m in modalities for m in ("file", "document", "pdf"))
    if has_image and has_text and has_file:
        return "all"
    if has_image:
        return "both" if has_text else "vision"
    if has_file:
        return "file"
    return "text" if has_text else None


def classify_model_capability(
    provider_id: str, model_key: str, label: str = "", *, configured: str | None = None,
) -> ModelCapability:
    """Phân loại model thành 'all' (Ảnh, Text & File), 'both' (Ảnh & Text), 'vision', 'file', hoặc 'text'."""
    if configured in CAPABILITY_META:
        # Upgrade legacy 'both' on flagship multimodal models (Sonnet/Opus/Gemini/GPT-4+) to 'all' unless explicitly haiku/auto.
        clean_cfg = (model_key or "").strip().lower()
        if configured == "both" and _FULL_MULTIMODAL_RE.search(clean_cfg) and "haiku" not in clean_cfg:
            return "all"
        return cast(ModelCapability, configured)
    prov = (provider_id or "").strip().lower()
    raw_key = (model_key or "").strip().lower()
    clean_key = raw_key.removeprefix("models/").removeprefix("gemini/").removeprefix("ag/")
    combined = f"{clean_key} {(label or '').strip().lower()}"

    if _VISION_ONLY_RE.search(clean_key):
        return "vision"
    if _TEXT_ONLY_SUFFIX_RE.search(clean_key):
        return "text"
    if _FULL_MULTIMODAL_RE.search(clean_key) and "haiku" not in clean_key:
        return "all"
    if _EXPLICIT_MULTIMODAL_RE.search(combined):
        return "both"

    if prov in {"google", "antigravity"}:
        if "gemini" in clean_key or "claude" in clean_key:
            return "both" if "haiku" in clean_key else "all"
    elif prov == "anthropic":
        if "claude" in clean_key:
            return "both" if "haiku" in clean_key else "all"
    elif prov == "kiro":
        if "claude" in clean_key:
            return "both" if "haiku" in clean_key else "all"
        if clean_key == "auto":
            return "both"
    elif prov in {"openai", "codex"}:
        if re.search(r"(?:^|/)(?:gpt-(?:4o|4\.1|4\.5|5|6)|o[134](?:-|$))", clean_key):
            return "all"
    elif prov == "xai":
        if "grok-4" in clean_key or "vision" in clean_key:
            return "all" if "grok-4" in clean_key else "both"
    elif prov == "openrouter":
        if clean_key in {"openrouter/free", "openrouter/auto"} or any(
            prefix in clean_key
            for prefix in (
                "google/gemini",
                "google/gemma-3",
                "google/gemma-4",
                "anthropic/claude",
                "openai/gpt-4o",
                "openai/gpt-4.1",
                "openai/gpt-5",
                "openai/gpt-6",
                "x-ai/grok-4",
                "meta-llama/llama-4",
                "nvidia/nemotron-3.5-super-vl",
                "mistralai/pixtral",
                "qwen/",
                "stealth/tinsel-alpha",
            )
        ):
            return "all" if _FULL_MULTIMODAL_RE.search(clean_key) and "haiku" not in clean_key else "both"
    elif prov == "mistral":
        if "pixtral" in clean_key or "mistral-small-3" in clean_key or "mistral-medium-3" in clean_key:
            return "all" if "pixtral" in clean_key else "both"

    return "text"


def can_read_image(capability: str) -> bool:
    return capability in {"all", "both", "vision"}


def can_read_text(capability: str) -> bool:
    return capability in {"all", "both", "file", "text"}


def can_read_file(capability: str) -> bool:
    return capability in {"all", "both", "file"}


async def load_selected_model_capabilities(db, connections: Iterable[Any]) -> dict[tuple[str, str], str]:
    from sqlalchemy import select, tuple_
    from app.models.ai_provider_model import AiProviderModel

    keys = {(conn.provider, conn.selected_model.strip()) for conn in connections if (conn.selected_model or "").strip()}
    if not keys:
        return {}
    model = AiProviderModel
    rows = await db.execute(
        select(model.provider_id, model.model_key, model.input_capability)
        .where(tuple_(model.provider_id, model.model_key).in_(keys), model.input_capability.is_not(None))
        .order_by(model.id.desc())
    )
    return {(provider, key): capability for provider, key, capability in rows}


def capability_meta(capability: str) -> dict[str, str | int]:
    return CAPABILITY_META.get(capability, CAPABILITY_META["text"])


def capability_sort_rank(
    capability: str,
    *,
    prefer: Literal["all_first", "both_first", "vision_first", "text_first", "file_first"] = "all_first",
) -> int:
    if prefer == "vision_first":
        return {"all": 0, "vision": 1, "both": 2, "file": 3, "text": 4}.get(capability, 5)
    if prefer == "file_first":
        return {"all": 0, "file": 1, "both": 2, "text": 3, "vision": 4}.get(capability, 5)
    if prefer == "text_first":
        return {"all": 0, "both": 1, "text": 2, "file": 3, "vision": 4}.get(capability, 5)
    return {"all": 0, "both": 1, "vision": 2, "file": 3, "text": 4}.get(capability, 5)


def sort_models_by_capability(
    items: Iterable[_T],
    *,
    provider_fn: Callable[[_T], str],
    model_fn: Callable[[_T], str],
    label_fn: Callable[[_T], str] | None = None,
    capability_fn: Callable[[_T], str | None] | None = None,
    prefer: Literal["all_first", "both_first", "vision_first", "text_first", "file_first"] = "all_first",
) -> list[_T]:
    """Sắp xếp danh sách model/kết nối theo nhóm năng lực giữ nguyên thứ tự gốc bên trong mỗi nhóm."""
    indexed = list(enumerate(items))
    indexed.sort(
        key=lambda pair: (
            capability_sort_rank(
                classify_model_capability(
                    provider_fn(pair[1]),
                    model_fn(pair[1]),
                    label_fn(pair[1]) if label_fn else "",
                    configured=capability_fn(pair[1]) if capability_fn else None,
                ),
                prefer=prefer,
            ),
            pair[0],
        )
    )
    return [pair[1] for pair in indexed]


def summarize_connection_models(
    connections: Iterable[Any],
    active_models_by_provider: dict[str, list[Any]] | None = None,
) -> dict[str, list[dict[str, str]]]:
    """Gom các model khả dụng từ kết nối đang bật theo 5 nhóm năng lực: all, both, vision, file, text."""
    grouped: dict[str, list[dict[str, str]]] = {"all": [], "both": [], "vision": [], "file": [], "text": []}
    seen: set[tuple[str, str, str]] = set()
    models_map = active_models_by_provider or {}

    for conn in connections:
        prov = (getattr(conn, "provider", "") or "").strip().lower()
        conn_id = str(getattr(conn, "id", ""))
        conn_name = getattr(conn, "name", "") or prov
        selected = (getattr(conn, "selected_model", "") or "").strip()

        candidates: dict[str, tuple[str, str | None]] = {}
        if selected:
            candidates[selected] = (selected, None)
        for m in models_map.get(prov, []):
            m_key = (getattr(m, "model_key", "") or "").strip()
            m_label = (getattr(m, "label", "") or m_key).strip()
            if m_key:
                candidates[m_key] = (m_label, getattr(m, "input_capability", None))

        for m_key, (m_label, configured) in candidates.items():
            dedup_key = (conn_id, prov, m_key)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            cap = classify_model_capability(prov, m_key, m_label, configured=configured)
            meta = capability_meta(cap)
            grouped[cap].append({
                "value": f"{conn_id}::{m_key}",
                "connection_id": conn_id,
                "connection_name": conn_name,
                "provider": prov,
                "model_key": m_key,
                "label": m_label,
                "capability": cap,
                "capability_label": str(meta["label"]),
                "is_default": "1" if m_key == selected else "0",
            })

    return grouped
