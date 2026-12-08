"""Workspace API — 工作区辅助端点。

核心的文件读写搜索能力使用 DeepAgents 原生文件工具（ls/read_file/write_file/edit_file/glob/grep），
脚本探索使用 DeepAgents 内置工作区/shell 能力，业务提交能力使用 HarnessAgent platform tools（register_workspace_file），
通过 AI 工作台对话统一调用。

保留端点:
  POST /workspace/validate              — 仅校验脚本安全性（前端预检用）
  GET  /workspace/sessions              — 列出项目下的 workspace 会话
  DELETE /workspace/sessions/{session_id} — 清除会话历史
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.deps import get_current_user
from app.log_config import get_logger
from app.models import User
from services.ai_runtime.workspace_paths import project_workspace_root
from app.schemas_base import BaseResponse

logger = get_logger(__name__)

router = APIRouter(prefix="/workspace", tags=["Workspace"])


# ── 请求 Schema ──────────────────────────────────────────────

class WorkspaceValidateRequest(BaseModel):
    project_id: int = Field(..., description="项目 ID")
    script: str = Field(..., min_length=1, description="待校验的 Python 脚本")


# ── 辅助 ──────────────────────────────────────────────────────

def _get_workspace_root(project_id: int) -> str:
    base = Path(settings.FILE_STORAGE_PATH).resolve()
    # 项目级：这里只做脚本安全校验（不落产物），用项目共享工作区。
    workspace = project_workspace_root(project_id, base=base)
    workspace.mkdir(parents=True, exist_ok=True)
    return str(workspace)


# ── 端点 ──────────────────────────────────────────────────────

@router.post("/validate", response_model=BaseResponse)
async def workspace_validate(
    req: WorkspaceValidateRequest,
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    """仅校验脚本安全性，不执行。"""
    from services.sandbox.restricted_process_sandbox import RestrictedProcessSandbox

    workspace_root = _get_workspace_root(req.project_id)
    sandbox = RestrictedProcessSandbox(workspace_root=workspace_root)
    issues = sandbox.validate_only(req.script)

    return BaseResponse.ok(data={
        "valid": len(issues) == 0,
        "issues": issues,
    })


@router.get("/sessions", response_model=BaseResponse)
async def workspace_list_sessions(
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """列出项目下的 workspace 会话。"""
    from app.models.ai_runtime import ConversationSession

    stmt = (
        select(ConversationSession)
        .where(
            ConversationSession.project_id == project_id,
            ConversationSession.module == "workspace",
            ConversationSession.status != "archived",
        )
        .order_by(ConversationSession.updated_at.desc())
        .limit(50)
    )
    result = await db.execute(stmt)
    sessions = result.scalars().all()

    return BaseResponse.ok(data=[
        {
            "session_id": s.conversation_id,
            "title": s.title or "工作区会话",
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        }
        for s in sessions
    ])


@router.delete("/sessions/{session_id}", response_model=BaseResponse)
async def workspace_clear_session(
    session_id: str,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """清除指定会话（DB 标记归档）。"""
    from app.models.ai_runtime import ConversationSession
    from datetime import datetime

    stmt = select(ConversationSession).where(
        ConversationSession.conversation_id == session_id
    )
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()
    if session:
        session.status = "archived"
        session.archived_at = datetime.now()
        await db.commit()

    return BaseResponse.ok(message="会话已归档")
