"""Phân loại năng lực model AI theo khả năng đọc ảnh (Vision) và đọc chữ (Text)."""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Literal, TypeVar

ModelCapability = Literal["both", "vision", "text"]

CAPABILITY_META: dict[str, dict[str, str | int]] = {
    "both": {
        "key": "both",
        "label": "Ảnh & Text",
        "group_label": "Đọc được cả 2 (Ảnh & Text)",
        "short": "Cả 2",
        "rank": 0,
    },
    "vision": {
        "key": "vision",
        "label": "Chỉ đọc ảnh",
        "group_label": "Chỉ đọc ảnh (Vision)",
        "short": "Đọc ảnh",
        "rank": 1,
    },
    "text": {
        "key": "text",
        "label": "Chỉ đọc Text",
        "group_label": "Chỉ đọc Text / Suy luận",
        "short": "Đọc Text",
        "rank": 2,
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

_T = TypeVar("_T")


def classify_model_capability(provider_id: str, model_key: str, label: str = "") -> ModelCapability:
    """Phân loại model thành 'both' (Ảnh & Text), 'vision' (Chỉ đọc ảnh), hoặc 'text' (Chỉ đọc Text)."""
    prov = (provider_id or "").strip().lower()
    raw_key = (model_key or "").strip().lower()
    clean_key = raw_key.removeprefix("models/").removeprefix("gemini/").removeprefix("ag/")
    combined = f"{clean_key} {(label or '').strip().lower()}"

    if _VISION_ONLY_RE.search(clean_key):
        return "vision"
    if _TEXT_ONLY_SUFFIX_RE.search(clean_key):
        return "text"
    if _EXPLICIT_MULTIMODAL_RE.search(combined):
        return "both"

    if prov in {"google", "antigravity"}:
        if "gemini" in clean_key or "claude" in clean_key:
            return "both"
    elif prov == "anthropic":
        if "claude" in clean_key:
            return "both"
    elif prov in {"openai", "codex"}:
        if re.search(r"(?:^|/)(?:gpt-(?:4o|4\.1|4\.5|5|6)|o[134](?:-|$))", clean_key):
            return "both"
    elif prov == "xai":
        if "grok-4" in clean_key or "vision" in clean_key:
            return "both"
    elif prov == "openrouter":
        if any(
            prefix in clean_key
            for prefix in (
                "google/gemini",
                "anthropic/claude",
                "openai/gpt-4o",
                "openai/gpt-4.1",
                "openai/gpt-5",
                "openai/gpt-6",
                "x-ai/grok-4",
                "meta-llama/llama-4",
            )
        ):
            return "both"
    elif prov == "mistral":
        if "pixtral" in clean_key or "mistral-small-3" in clean_key or "mistral-medium-3" in clean_key:
            return "both"

    return "text"


def can_read_image(capability: str) -> bool:
    return capability in {"both", "vision"}


def can_read_text(capability: str) -> bool:
    return capability in {"both", "text"}


def capability_meta(capability: str) -> dict[str, str | int]:
    return CAPABILITY_META.get(capability, CAPABILITY_META["text"])


def capability_sort_rank(capability: str, *, prefer: Literal["both_first", "vision_first", "text_first"] = "both_first") -> int:
    if prefer == "vision_first":
        return {"vision": 0, "both": 1, "text": 2}.get(capability, 3)
    if prefer == "text_first":
        return {"text": 0, "both": 1, "vision": 2}.get(capability, 3)
    return {"both": 0, "vision": 1, "text": 2}.get(capability, 3)


def sort_models_by_capability(
    items: Iterable[_T],
    *,
    provider_fn: Callable[[_T], str],
    model_fn: Callable[[_T], str],
    label_fn: Callable[[_T], str] | None = None,
    prefer: Literal["both_first", "vision_first", "text_first"] = "both_first",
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
    """Gom các model khả dụng từ kết nối đang bật theo 3 nhóm năng lực: both, vision, text."""
    grouped: dict[str, list[dict[str, str]]] = {"both": [], "vision": [], "text": []}
    seen: set[tuple[str, str, str]] = set()
    models_map = active_models_by_provider or {}

    for conn in connections:
        prov = (getattr(conn, "provider", "") or "").strip().lower()
        conn_id = str(getattr(conn, "id", ""))
        conn_name = getattr(conn, "name", "") or prov
        selected = (getattr(conn, "selected_model", "") or "").strip()

        candidates: list[tuple[str, str]] = []
        if selected:
            candidates.append((selected, selected))
        for m in models_map.get(prov, []):
            m_key = (getattr(m, "model_key", "") or "").strip()
            m_label = (getattr(m, "label", "") or m_key).strip()
            if m_key:
                candidates.append((m_key, m_label))

        for m_key, m_label in candidates:
            dedup_key = (conn_id, prov, m_key)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            cap = classify_model_capability(prov, m_key, m_label)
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
