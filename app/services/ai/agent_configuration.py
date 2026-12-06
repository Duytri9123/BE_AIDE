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

    def serialize(self) -> str:
        return json.dumps({"connection_id": self.connection_id, "enabled_agents": sorted(self.enabled_agents)})


async def load_agent_configuration(db: AsyncSession) -> tuple[AgentConfiguration, SystemSetting | None]:
    row = await db.scalar(select(SystemSetting).where(SystemSetting.key == AGENT_SETTINGS_KEY))
    if row is None:
        return AgentConfiguration(), None
    data = json.loads(row.value)
    return AgentConfiguration(data["connection_id"], frozenset(data["enabled_agents"])), row
