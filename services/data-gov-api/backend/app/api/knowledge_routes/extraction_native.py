"""Native Workbench bridge for the deterministic knowledge-extraction adapters.

Only an explicit read/write allowlist is exposed. The adapters provide the
existing evidence-linked candidate persistence, document profiles, structured
facts and mining ledger; this module does not port the old Harness runtime.
"""

from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from app.services.authz.project_access import verify_project_access

router = APIRouter()

READ_ADAPTERS = {
    "input": ("services.tools.adapters.knowledge", "adapter_load_knowledge_extraction_input"),
    "structure": ("services.tools.adapters.knowledge", "adapter_inspect_document_structure"),
    "candidates": ("services.tools.adapters.knowledge", "adapter_enumerate_document_candidates"),
    "ledger": ("services.tools.adapters.knowledge", "adapter_manage_mining_ledger"),
    "facts": ("services.tools.adapters.structured_facts", "adapter_query_structured_facts"),
}

WRITE_ADAPTERS = {
    "ledger": ("services.tools.adapters.knowledge", "adapter_manage_mining_ledger"),
    "candidates": ("services.tools.adapters.knowledge", "adapter_save_knowledge_candidates"),
    "finalize": ("services.tools.adapters.knowledge", "adapter_finalize_knowledge_extraction"),
}


async def _invoke_adapter(
    kind: str,
    payload: dict[str, Any],
    *,
    project_id: int,
    db: AsyncSession,
    current_user: User,
    write: bool,
):
    handlers = WRITE_ADAPTERS if write else READ_ADAPTERS
    target = handlers.get(kind)
    if target is None:
        raise HTTPException(status_code=404, detail=f"未知的知识提取操作：{kind}")
    module_name, function_name = target
    module = __import__(module_name, fromlist=[function_name])
    adapter = getattr(module, function_name)
    body = {**dict(payload or {}), "project_id": project_id}
    if kind == "ledger":
        # The read route must never mutate the project ledger.
        body["action"] = "update" if write else "read"
    context = SimpleNamespace(
        project_id=project_id,
        owner_user_id=current_user.id,
        conversation_id="",
        module="knowledge_extraction",
    )
    try:
        result, _status, ok = await adapter(
            db, payload=body, conversation=context, session_id="",
        )
    except Exception:
        await db.rollback()
        raise
    if not ok or (isinstance(result, dict) and result.get("success") is False):
        await db.rollback()
        error = result.get("error") if isinstance(result, dict) else None
        detail = error.get("message") if isinstance(error, dict) else error
        raise HTTPException(status_code=422, detail=str(detail or "知识提取操作未成功"))
    if write:
        await db.commit()
    return result


@router.post("/extraction/read/{kind}", response_model=BaseResponse)
async def read_knowledge_extraction(
    kind: str,
    payload: dict = Body(default={}),
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    result = await _invoke_adapter(
        kind, payload, project_id=project_id, db=db, current_user=current_user, write=False,
    )
    return BaseResponse.ok(data=result)


@router.post("/extraction/write/{kind}", response_model=BaseResponse)
async def write_knowledge_extraction(
    kind: str,
    payload: dict = Body(default={}),
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    result = await _invoke_adapter(
        kind, payload, project_id=project_id, db=db, current_user=current_user, write=True,
    )
    return BaseResponse.ok(data=result)
