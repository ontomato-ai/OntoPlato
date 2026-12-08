"""统一 ToolContext —— 所有 adapter 的标准上下文依赖

用于替代旧版 adapter 的分散参数 (db, conversation, session_id, payload 等)。
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class ToolContext:
    """工具执行上下文 —— 统一注入 db_session / project_id / conversation_id。"""

    db_session: AsyncSession
    project_id: int
    conversation_id: str = ""
    session_id: str = ""
    # 可选扩展
    user_id: Optional[int] = None
    llm_timeout_seconds: int = 300
    llm_max_tokens: Optional[int] = None
    runtime_progress_callback: Any = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def dict(self) -> Dict[str, Any]:
        return {
            "project_id": self.project_id,
            "conversation_id": self.conversation_id,
            "session_id": self.session_id,
            "user_id": self.user_id,
        }
