import httpx

from app.services.ai.gemini_direct import list_gemini_models
from app.services.ai.nous_direct import is_nous_endpoint, list_nous_models


def can_discover_provider(provider) -> bool:
    if provider is None:
        return False
    api_type = (getattr(provider, "api_type", "") or "").strip().lower()
    base_url = (getattr(provider, "base_url", "") or "").strip()
    if api_type in {"google_gemini", "anthropic"}:
        return True
    if api_type == "antigravity_engine":
        return False
    return bool(base_url)


async def discover_provider_models(
    provider_or_id,
    api_key: str,
    *,
    api_type: str | None = None,
    base_url: str | None = None,
) -> dict[str, str]:
    if not isinstance(provider_or_id, str):
        api_type = api_type or getattr(provider_or_id, "api_type", "")
        base_url = base_url or getattr(provider_or_id, "base_url", "")
        provider_id = getattr(provider_or_id, "id", "")
    else:
        provider_id = provider_or_id

    resolved_type = (api_type or "").strip().lower()
    resolved_url = (base_url or "").strip().rstrip("/")

    if resolved_type == "google_gemini":
        return await list_gemini_models(api_key)
    if resolved_url and is_nous_endpoint(resolved_url):
        return await list_nous_models(api_key)
    if resolved_type == "anthropic":
        root = resolved_url or "https://api.anthropic.com/v1"
        url = root if root.endswith("/models") else f"{root}/models"
        headers = {"x-api-key": api_key.strip(), "anthropic-version": "2023-06-01"}
    elif resolved_type in {"openai_compatible", "openai_codex", ""} and resolved_url:
        if resolved_type == "openai_codex" and not api_key.strip().startswith("sk-"):
            raise ValueError("Nhập API key hợp lệ để đồng bộ model.")
        url = resolved_url if resolved_url.endswith("/models") else f"{resolved_url}/models"
        headers = {"Authorization": f"Bearer {api_key.strip()}"}
    else:
        raise ValueError(f"Nhà cung cấp {provider_id or ''} chưa cấu hình API endpoint để đồng bộ model.")

    models = {}
    params = {}
    seen_cursors = set()
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            response = await client.get(url, headers=headers, params=params)
            response.raise_for_status()
            page = response.json()
            rows = page if isinstance(page, list) else (page.get("data") or page.get("models") or [])
            for row in rows:
                if not isinstance(row, dict):
                    continue
                modalities = (row.get("architecture") or {}).get("output_modalities")
                if isinstance(modalities, list) and len(modalities) > 0 and "text" not in modalities:
                    continue
                model_id = row.get("id")
                if isinstance(model_id, str) and 0 < len(model_id.strip()) <= 255:
                    clean_id = model_id.strip()
                    models[clean_id] = str(row.get("display_name") or row.get("name") or clean_id)[:255]
            if resolved_type != "anthropic" or not isinstance(page, dict) or not page.get("has_more"):
                return models
            cursor = page.get("last_id")
            if not cursor or cursor in seen_cursors:
                raise ValueError("Anthropic trả về mã phân trang không hợp lệ.")
            seen_cursors.add(cursor)
            params["after_id"] = cursor
