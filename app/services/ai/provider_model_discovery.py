import httpx

from app.services.ai.gemini_direct import list_gemini_models


DISCOVERABLE_PROVIDERS = frozenset({"google", "anthropic", "deepseek", "openai", "codex"})
DEEPSEEK_API = "https://api.deepseek.com"
OPENAI_API = "https://api.openai.com/v1"


async def discover_provider_models(provider_id: str, api_key: str) -> dict[str, str]:
    if provider_id == "google":
        return await list_gemini_models(api_key)
    if provider_id == "anthropic":
        url = "https://api.anthropic.com/v1/models"
        headers = {"x-api-key": api_key.strip(), "anthropic-version": "2023-06-01"}
    elif provider_id == "deepseek":
        url = f"{DEEPSEEK_API}/models"
        headers = {"Authorization": f"Bearer {api_key.strip()}"}
    elif provider_id in {"openai", "codex"}:
        if not api_key.strip().startswith("sk-"):
            raise ValueError("Nhập API key của dự án OpenAI Platform.")
        url = f"{OPENAI_API}/models"
        headers = {"Authorization": f"Bearer {api_key.strip()}"}
    else:
        raise ValueError("Nhà cung cấp này chưa hỗ trợ đồng bộ danh mục trực tiếp.")

    models = {}
    params = {}
    seen_cursors = set()
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            response = await client.get(url, headers=headers, params=params)
            response.raise_for_status()
            page = response.json()
            for row in page.get("data", []):
                model_id = row.get("id")
                if isinstance(model_id, str) and 0 < len(model_id) <= 255:
                    models[model_id] = str(row.get("display_name") or row.get("name") or model_id)[:255]
            if provider_id != "anthropic" or not page.get("has_more"):
                return models
            cursor = page.get("last_id")
            if not cursor or cursor in seen_cursors:
                raise ValueError("Anthropic trả về mã phân trang không hợp lệ.")
            seen_cursors.add(cursor)
            params["after_id"] = cursor
