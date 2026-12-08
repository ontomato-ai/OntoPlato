"""Process readiness endpoints, including governed AI asset state."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from services.ai_runtime.asset_index import default_prompt_snapshot_manager
from services.ai_runtime.asset_readiness import check_asset_readiness


router = APIRouter(tags=["Readiness"])


@router.get("/ready")
async def readiness(db: AsyncSession = Depends(get_db)) -> JSONResponse:
    snapshot = default_prompt_snapshot_manager().snapshot_for_run()
    result = await check_asset_readiness(db, snapshot=snapshot)
    payload = {
        "status": "ready" if result.ready else "not_ready",
        "checks": {"ai_assets": result.to_dict()},
    }
    return JSONResponse(status_code=200 if result.ready else 503, content=payload)
