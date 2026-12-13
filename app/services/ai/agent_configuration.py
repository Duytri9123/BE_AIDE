import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_setting import SystemSetting


AGENT_SETTINGS_KEY = "bom_multi_agent"
OPTIONAL_AGENTS = {
    "spec_validator": ("Kiểm tra thông số", "Kiểm tra và chuẩn hóa thông số thiết bị đã đọc."),
    "catalog_matcher": ("Đối chiếu danh mục", "Khớp thiết bị với dữ liệu danh mục và bảng giá."),
    "quality_checker": ("Rà soát kết quả", "Đánh giá đầu ra và yêu cầu đọc lại nếu độ tin cậy thấp."),
}


@dataclass(frozen=True)
class AgentConfiguration:
    connection_id: str = ""
    enabled_agents: frozenset[str] = field(default_factory=lambda: frozenset(OPTIONAL_AGENTS))
    routing_mode: str = "auto"
    vision_model: str = ""
    text_connection_id: str = ""
    text_model: str = ""
    file_connection_id: str = ""
    file_model: str = ""

    def serialize(self) -> str:
        return json.dumps({
            "routing_mode": self.routing_mode,
            "connection_id": self.connection_id,
            "vision_model": self.vision_model,
            "text_connection_id": self.text_connection_id,
            "text_model": self.text_model,
            "file_connection_id": self.file_connection_id,
            "file_model": self.file_model,
            "enabled_agents": sorted(self.enabled_agents),
        })


async def load_agent_configuration(db: AsyncSession) -> tuple[AgentConfiguration, SystemSetting | None]:
    row = await db.scalar(select(SystemSetting).where(SystemSetting.key == AGENT_SETTINGS_KEY))
    if row is None:
        return AgentConfiguration(), None
    data = json.loads(row.value)
    connection_id = str(data.get("connection_id") or "")
    routing_mode = str(data.get("routing_mode") or ("custom" if connection_id else "auto"))
    if routing_mode not in {"auto", "custom"}:
        routing_mode = "auto"
    enabled = frozenset(OPTIONAL_AGENTS).intersection(data.get("enabled_agents") or OPTIONAL_AGENTS)
    return AgentConfiguration(
        connection_id=connection_id,
        enabled_agents=enabled,
        routing_mode=routing_mode,
        vision_model=str(data.get("vision_model") or ""),
        text_connection_id=str(data.get("text_connection_id") or ""),
        text_model=str(data.get("text_model") or ""),
        file_connection_id=str(data.get("file_connection_id") or ""),
        file_model=str(data.get("file_model") or ""),
    ), row
