import asyncio
from sqlalchemy import select
from app.db.session import async_engine, AsyncSessionLocal
from app.models.ai_provider import AiProvider
from app.models.ai_provider_model import AiProviderModel
from app.models.ai_connection import AiConnection

# Icon đường dẫn phục vụ từ /admin/static/providers/
DEFAULT_PROVIDERS = [
    {
        "id": "antigravity",
        "name": "Antigravity",
        "slug": "antigravity",
        "api_type": "antigravity_engine",
        "base_url": "https://api.antigravity.google.com/v1",
        "description": "Antigravity AI Engine (Google DeepMind Architecture)",
        "icon": "/admin/static/providers/antigravity.png",
        "is_active": True,
        "sort_order": 0,
        "models": [
            {"model_key": "ag/gemini-4-hydrogen-sonar", "label": "Gemini 4 Hydrogen (New, Mặc định)", "sort_order": 0},
            {"model_key": "ag/gemini-4-hydrogen-low", "label": "Gemini 4 Hydrogen — Low", "sort_order": 1},
            {"model_key": "ag/gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen — Medium", "sort_order": 2},
            {"model_key": "ag/gemini-4-hydrogen-high", "label": "Gemini 4 Hydrogen — High", "sort_order": 3},
            {"model_key": "ag/gemini-4-hydrogen-extra-high", "label": "Gemini 4 Hydrogen — Extra High", "sort_order": 4},
            {"model_key": "ag/gemini-4-carbon", "label": "Gemini 4 Carbon (Paid Pro)", "sort_order": 5},
            {"model_key": "ag/gemini-4-neon", "label": "Gemini 4 Neon (Paid Pro)", "sort_order": 6},
            {"model_key": "ag/claude-opus-5-5", "label": "Claude Opus 5.5 (Paid Pro)", "sort_order": 7},
            {"model_key": "ag/claude-sonnet-5-5", "label": "Claude Sonnet 5.5 (Paid Pro)", "sort_order": 8},
        ]
    },
    {
        "id": "codex",
        "name": "Codex / OpenAI API",
        "slug": "codex",
        "api_type": "openai_compatible",
        "base_url": "https://api.openai.com/v1",
        "description": "Kết nối trực tiếp OpenAI API bằng Project API Key",
        "icon": "/admin/static/providers/codex.png",
        "is_active": True,
        "sort_order": 1,
        "models": [
            {"model_key": "gpt-6.2-astra", "label": "GPT-6.2 Astra (Mới nhất)", "sort_order": 1},
            {"model_key": "gpt-6.2-sol", "label": "GPT-6.2 Sol (Khuyên dùng)", "sort_order": 2},
            {"model_key": "gpt-6-astra", "label": "GPT-6 Astra", "sort_order": 3},
            {"model_key": "gpt-6.1-terra", "label": "GPT-6.1 Terra", "sort_order": 4},
            {"model_key": "gpt-5.6-sol", "label": "GPT-5.6 Sol", "sort_order": 5},
            {"model_key": "gpt-5.6-terra", "label": "GPT-5.6 Terra", "sort_order": 6},
        ]
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "slug": "openai",
        "api_type": "openai_compatible",
        "base_url": "https://api.openai.com/v1",
        "description": "Các model OpenAI dùng trong Codex — hỗ trợ suy luận, lập trình, hình ảnh và tài liệu kỹ thuật",
        "icon": "/admin/static/providers/openai.png",
        "is_active": True,
        "sort_order": 2,
        "models": [
            {"model_key": "gpt-6.2-astra", "label": "GPT-6.2 Astra (Mới nhất)", "sort_order": 1},
            {"model_key": "gpt-6.2-sol", "label": "GPT-6.2 Sol (Khuyên dùng)", "sort_order": 2},
            {"model_key": "gpt-6-astra", "label": "GPT-6 Astra", "sort_order": 3},
            {"model_key": "gpt-6.1-terra", "label": "GPT-6.1 Terra", "sort_order": 4},
            {"model_key": "gpt-5.6-sol", "label": "GPT-5.6 Sol", "sort_order": 5},
            {"model_key": "gpt-5.6-terra", "label": "GPT-5.6 Terra", "sort_order": 6},
        ]
    },
    {
        "id": "anthropic",
        "name": "Anthropic Claude",
        "slug": "anthropic",
        "api_type": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "description": "Claude 5.5 Sonnet, Opus & Haiku — Đọc hiểu sơ đồ phức tạp và tài liệu kỹ thuật dài",
        "icon": "/admin/static/providers/anthropic.png",
        "is_active": True,
        "sort_order": 3,
        "models": [
            {"model_key": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5 (Khuyên dùng)", "sort_order": 1},
            {"model_key": "claude-opus-5-5", "label": "Claude Opus 5.5 (Suy luận chuyên sâu)", "sort_order": 2},
            {"model_key": "claude-haiku-5-5", "label": "Claude Haiku 5.5 (Tốc độ cao)", "sort_order": 3},
            {"model_key": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6", "sort_order": 4},
        ]
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "slug": "deepseek",
        "api_type": "openai_compatible",
        "base_url": "https://api.deepseek.com/v1",
        "description": "DeepSeek-V3 & DeepSeek-R1 (Suy luận chuyên sâu, giá rẻ)",
        "icon": "/admin/static/providers/deepseek.png",
        "is_active": True,
        "sort_order": 4,
        "models": [
            {"model_key": "deepseek-chat", "label": "DeepSeek-V3 (Chat & Trích xuất nhanh)", "sort_order": 1},
            {"model_key": "deepseek-reasoner", "label": "DeepSeek-R1 (Suy luận logic & toán học)", "sort_order": 2},
        ]
    },
    {
        "id": "google",
        "name": "Google Gemini",
        "slug": "google",
        "api_type": "google_gemini",
        "base_url": "https://generativelanguage.googleapis.com",
        "description": "Google Gemini Developer API (Sử dụng API Key AIza...)",
        "icon": "/admin/static/providers/gemini.png",
        "is_active": True,
        "sort_order": 0,
        "models": [
            {"model_key": "gemini-4-hydrogen", "label": "Gemini 4 Hydrogen (Mới nhất)", "sort_order": 1},
            {"model_key": "gemini-4-argon", "label": "Gemini 4 Argon (Suy luận & Agentic)", "sort_order": 2},
            {"model_key": "gemini-3.8-flash", "label": "Gemini 3.8 Flash (Khuyên dùng)", "sort_order": 3},
            {"model_key": "gemini-3.5-flash", "label": "Gemini 3.5 Flash (Tốc độ cao)", "sort_order": 4},
            {"model_key": "gemini-3.1-flash-lite-preview", "label": "Gemini 3.1 Flash-Lite Preview", "sort_order": 5},
        ]
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "slug": "openrouter",
        "api_type": "openai_compatible",
        "base_url": "https://openrouter.ai/api/v1",
        "learn_more_url": "https://openrouter.ai/keys",
        "description": "Free tier: 27+ free models, không cần thẻ tín dụng, 200 req/ngày. Sau 0 credit: 1.000 req/ngày.",
        "icon": "/admin/static/providers/openrouter.png",
        "is_active": True,
        "sort_order": 5,
        "models": [
            {"model_key": "stealth/tinsel-alpha", "label": "Tinsel Alpha (Free · Vision 1M)", "sort_order": 1},
        ]
    },
    {
        "id": "groq",
        "name": "Groq",
        "slug": "groq",
        "api_type": "openai_compatible",
        "base_url": "https://api.groq.com/openai/v1",
        "description": "Groq LPU — Tốc độ suy luận cực nhanh với Llama 4 & Llama 3.3",
        "icon": "/admin/static/providers/groq.png",
        "is_active": True,
        "sort_order": 6,
        "models": [
            {"model_key": "meta-llama/llama-4-maverick-17b-128e-instruct", "label": "Llama 4 Maverick 17B (Groq)", "sort_order": 1},
            {"model_key": "meta-llama/llama-4-scout-17b-16e-instruct", "label": "Llama 4 Scout 17B (Groq)", "sort_order": 2},
            {"model_key": "llama-3.3-70b-versatile", "label": "Llama 3.3 70B (Groq)", "sort_order": 3},
            {"model_key": "llama-3.1-8b-instant", "label": "Llama 3.1 8B Instant (Groq)", "sort_order": 4},
        ]
    },
    {
        "id": "mistral",
        "name": "Mistral AI",
        "slug": "mistral",
        "api_type": "openai_compatible",
        "base_url": "https://api.mistral.ai/v1",
        "description": "Mistral Large / Small — Hiệu quả chi phí tốt, hỗ trợ tiếng Pháp và tiếng Anh",
        "icon": "/admin/static/providers/mistral.png",
        "is_active": True,
        "sort_order": 7,
        "models": [
            {"model_key": "mistral-large-latest", "label": "Mistral Large Latest", "sort_order": 1},
            {"model_key": "mistral-small-latest", "label": "Mistral Small Latest", "sort_order": 2},
            {"model_key": "codestral-latest", "label": "Codestral (Code)", "sort_order": 3},
        ]
    },
    {
        "id": "ollama",
        "name": "Ollama",
        "slug": "ollama",
        "api_type": "openai_compatible",
        "base_url": "http://localhost:11434/v1",
        "description": "Chạy mô hình AI cục bộ (offline) — Không tốn token, bảo mật tuyệt đối",
        "icon": "/admin/static/providers/ollama.png",
        "is_active": True,
        "sort_order": 8,
        "models": [
            {"model_key": "llama3.2", "label": "Llama 3.2 (Local)", "sort_order": 1},
            {"model_key": "qwen2.5:7b", "label": "Qwen 2.5 7B (Local)", "sort_order": 2},
            {"model_key": "mistral:7b", "label": "Mistral 7B (Local)", "sort_order": 3},
        ]
    },
    {
        "id": "xai",
        "name": "xAI",
        "slug": "xai",
        "api_type": "openai_compatible",
        "base_url": "https://api.x.ai/v1",
        "description": "Grok 4 — Mô hình đa phương thức mạnh mẽ từ xAI (Elon Musk)",
        "icon": "/admin/static/providers/xai.png",
        "is_active": True,
        "sort_order": 9,
        "models": [
            {"model_key": "grok-4.7", "label": "Grok 4.7 (Flagship Multi-modal)", "sort_order": 1},
            {"model_key": "grok-4.20-reasoning", "label": "Grok 4.20 Reasoning (Suy luận sâu)", "sort_order": 2},
        ]
    },
    {
        "id": "nous",
        "name": "Nous Research",
        "slug": "nous",
        "api_type": "openai_compatible",
        "base_url": "https://inference-api.nousresearch.com/v1",
        "learn_more_url": "https://portal.nousresearch.com/api-keys",
        "description": "Nous Research Portal — OAuth Device Code miễn phí hoặc API Key; hỗ trợ Upstage Solar Mini 4 & 4.5",
        "icon": "/admin/static/providers/nous.png",
        "is_active": True,
        "sort_order": 10,
        "models": [
            {"model_key": "upstage/solar-mini-4-5:free", "label": "Upstage: Solar Mini 4.5 (Free)", "sort_order": 1},
            {"model_key": "upstage/solar-mini4:free", "label": "Upstage: Solar Mini 4 (Free)", "sort_order": 2},
        ]
    },
    {
        "id": "nvidia",
        "name": "NVIDIA NIM",
        "slug": "nvidia",
        "api_type": "openai_compatible",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "learn_more_url": "https://build.nvidia.com/settings/api-keys",
        "description": "Truy cập miễn phí cho thành viên NVIDIA Developer Program (prototyping & testing).",
        "icon": "/admin/static/providers/nvidia.png",
        "is_active": True,
        "sort_order": 11,
        "models": [
            {"model_key": "nvidia/nemotron-3.5-bolt-e4b", "label": "Nemotron 3.5 Bolt", "sort_order": 1},
        ]
    },
    {
        "id": "kiro",
        "name": "Kiro AI",
        "slug": "kiro",
        "api_type": "openai_compatible",
        "base_url": "https://proxy.kiro.ai/v1",
        "learn_more_url": "https://kiro.ai",
        "description": "Kiro AI — Truy cập Claude Opus 5.5, Opus 4.8, Opus 4.7 qua OAuth session. Lưu ý: dùng session OAuth, không phải API key chính thức. Tự chịu rủi ro.",
        "icon": "/admin/static/providers/kiro.png",
        "is_active": True,
        "sort_order": 12,
        "models": [
            {"model_key": "kr/claude-opus-5.5", "label": "Claude Opus 5.5", "sort_order": 1},
            {"model_key": "kr/claude-opus-5.5-thinking", "label": "Claude Opus 5.5 (Thinking)", "sort_order": 2},
            {"model_key": "kr/claude-opus-5.5-agentic", "label": "Claude Opus 5.5 (Agentic)", "sort_order": 3},
            {"model_key": "kr/claude-opus-5.5-thinking-agentic", "label": "Claude Opus 5.5 (Thinking + Agentic)", "sort_order": 4},
            {"model_key": "kr/claude-opus-5", "label": "Claude Opus 5", "sort_order": 5},
            {"model_key": "kr/claude-opus-5-thinking", "label": "Claude Opus 5 (Thinking)", "sort_order": 6},
            {"model_key": "kr/claude-opus-5-agentic", "label": "Claude Opus 5 (Agentic)", "sort_order": 7},
            {"model_key": "kr/claude-opus-5-thinking-agentic", "label": "Claude Opus 5 (Thinking + Agentic)", "sort_order": 8},
            {"model_key": "kr/claude-opus-4.8", "label": "Claude Opus 4.8", "sort_order": 9},
            {"model_key": "kr/claude-opus-4.8-thinking", "label": "Claude Opus 4.8 (Thinking)", "sort_order": 10},
            {"model_key": "kr/claude-opus-4.8-agentic", "label": "Claude Opus 4.8 (Agentic)", "sort_order": 11},
            {"model_key": "kr/claude-opus-4.8-thinking-agentic", "label": "Claude Opus 4.8 (Thinking + Agentic)", "sort_order": 12},
            {"model_key": "kr/claude-opus-4.7", "label": "Claude Opus 4.7", "sort_order": 13},
            {"model_key": "kr/claude-opus-4.7-thinking", "label": "Claude Opus 4.7 (Thinking)", "sort_order": 14},
            {"model_key": "kr/claude-opus-4.7-agentic", "label": "Claude Opus 4.7 (Agentic)", "sort_order": 15},
        ]
    },
]

async def update_provider_icons():
    async with AsyncSessionLocal() as session:
        for provider_data in DEFAULT_PROVIDERS:
            # Không thay đổi DEFAULT_PROVIDERS tại chỗ để hàm có thể chạy lặp lại
            # an toàn trong cùng một process.
            p_data = {k: v for k, v in provider_data.items() if k != "models"}
            models_data = provider_data.get("models", [])
            
            # Check if provider exists
            res = await session.execute(select(AiProvider).where(AiProvider.id == p_data["id"]))
            provider = res.scalar_one_or_none()
            
            if not provider:
                provider = AiProvider(**p_data)
                session.add(provider)
                await session.flush()
                print(f"[NEW] Provider: {provider.name}")
            else:
                # Update icon, description and metadata links
                provider.icon = p_data["icon"]
                provider.description = p_data.get("description", provider.description)
                if p_data.get("learn_more_url"):
                    provider.learn_more_url = p_data["learn_more_url"]
                if p_data.get("base_url") and not provider.base_url:
                    provider.base_url = p_data["base_url"]
                print(f"[UPDATE] Provider: {provider.name} -> icon set")

            # Xóa hẳn các model cũ của Antigravity; các provider khác vô hiệu hóa model không còn trong danh sách
            active_keys = {m["model_key"] for m in models_data}
            existing_all = (await session.execute(
                select(AiProviderModel).where(AiProviderModel.provider_id == provider.id)
            )).scalars().all()
            for existing_m in existing_all:
                if existing_m.model_key not in active_keys:
                    if provider.id == "antigravity":
                        await session.delete(existing_m)
                        print(f"  [DELETE] Legacy Antigravity model: {existing_m.model_key}")
                    elif existing_m.is_active:
                        existing_m.is_active = False
                        print(f"  [DISABLE] Legacy model: {existing_m.model_key}")

            if provider.id == "antigravity" and models_data:
                default_ag_model = models_data[0]["model_key"]
                conns = (await session.execute(
                    select(AiConnection).where(AiConnection.provider == "antigravity")
                )).scalars().all()
                for conn in conns:
                    if not conn.selected_model or conn.selected_model not in active_keys:
                        print(f"  [UPDATE CONN] {conn.name}: {conn.selected_model} -> {default_ag_model}")
                        conn.selected_model = default_ag_model

            # Thêm model mới và đồng bộ lại nhãn/thứ tự cho model đã tồn tại.
            for m in models_data:
                res_m = await session.execute(
                    select(AiProviderModel).where(
                        AiProviderModel.provider_id == provider.id,
                        AiProviderModel.model_key == m["model_key"]
                    )
                )
                model_obj = res_m.scalar_one_or_none()
                if not model_obj:
                    model_obj = AiProviderModel(provider_id=provider.id, **m)
                    session.add(model_obj)
                    print(f"  [NEW] Model: {m['model_key']}")
                else:
                    model_obj.label = m["label"]
                    model_obj.sort_order = m["sort_order"]
                    model_obj.is_active = True

        await session.commit()
        print("\nDone! All providers & icons updated in DB.")

if __name__ == "__main__":
    asyncio.run(update_provider_icons())
