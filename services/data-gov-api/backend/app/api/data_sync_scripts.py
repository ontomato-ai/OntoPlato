"""确定性输入的脚本草稿生成；使用已有模型网关，不获得数据库执行权限。"""
from __future__ import annotations

from io import BytesIO
import json
import zipfile
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
import httpx
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_superuser
from app.schemas_base import BaseResponse
from app.services.authz.project_access import verify_project_access
from services.ai_runtime.prompt_assets import load_builtin_prompt
from services.data_sync_plugin_client import DataSyncPluginClient
from services.model_gateway import ModelGateway

router = APIRouter(prefix="/data-sync", tags=["数据同步脚本"])


class ScriptDraftPayload(BaseModel):
    project_id: int = Field(gt=0)
    language: Literal["python", "java", "javascript"]
    target_type: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    requirements: str = Field(min_length=1, max_length=20000)


@router.post("/script-drafts", response_model=BaseResponse)
async def generate_script_draft(payload: ScriptDraftPayload, current_user=Depends(get_current_superuser), db: AsyncSession = Depends(get_db)):
    await verify_project_access(payload.project_id, current_user, db)
    sync = DataSyncPluginClient()
    headers = {"X-Data-Sync-Token": sync.service_token}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        template = await client.get(sync.base_url + f"/application/execution/templates/{payload.target_type}/{payload.language}", headers=headers)
        context = await client.get(sync.base_url + f"/plugin/context/{payload.project_id}", headers=headers)
    if context.status_code != 200:
        raise HTTPException(409, "插件模板或冻结血缘不可用，请先完成插件适配和血缘导入")
    if len(template.content) > 2 * 1024 * 1024:
        raise HTTPException(422, "插件模板过大，无法作为代码生成依据")
    filename = {"python": "main.py", "java": "Main.java", "javascript": "main.js"}[payload.language]
    source_template=''
    plugin_contract=None
    if template.status_code == 200:
        try:
            with zipfile.ZipFile(BytesIO(template.content)) as archive:
                if archive.getinfo(filename).file_size > 262144:
                    raise ValueError("模板源码过大")
                source_template = archive.read(filename).decode("utf-8")
        except (KeyError, ValueError, zipfile.BadZipFile) as exc:
            raise HTTPException(422, "插件未提供标准语言入口模板") from exc
    elif template.status_code == 422:
        # 新插件无语言模板时，用插件声明生成待验证草稿；不能把草稿当成已适配能力。
        async with httpx.AsyncClient(timeout=30,follow_redirects=False) as client:
            response=await client.get(sync.base_url+'/application/target-plugins',headers=headers)
        body=response.json().get('data') or {}
        items=body.get('items',[]) if isinstance(body,dict) else body
        plugin_contract=next((p for p in items if p.get('target_type')==payload.target_type and p.get('enabled')),None)
        if not plugin_contract:raise HTTPException(422,'目标插件声明不可用，不能生成连接适配草稿')
    else:
        raise HTTPException(409,'目标插件模板不可用，请检查插件启用状态')
    facts = (context.json().get("data") or {}).get("resources") or {}
    plan = facts.get("publication_plan") or {}
    request = {**payload.model_dump(), "connection_template": source_template,'plugin_contract':plugin_contract,
               "lineage": {k: plan.get(k) for k in ("lineage_binding", "sources", "ontology", "mapping")}}
    if len(json.dumps(request, ensure_ascii=False).encode()) > 300000:
        raise HTTPException(422, "血缘范围过大，请先收窄同步范围后生成脚本")
    response = await ModelGateway(db).invoke_text(
        system_prompt=str(load_builtin_prompt("data_sync_scripting.generate")["system_prompt"]),
        user_prompt=json.dumps(request, ensure_ascii=False), model_scene="default", max_tokens=12000,
        temperature=0.1, metadata={"task": "data_sync_script_draft", "project_id": payload.project_id, "user_id": current_user.id})
    try:
        content = response.content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[1].rsplit("```", 1)[0]
        draft = json.loads(content)
        if not isinstance(draft, dict) or not isinstance(draft.get("source_code"), str) or not draft["source_code"].strip():
            raise ValueError("empty source")
    except (ValueError, AttributeError) as exc:
        raise HTTPException(422, "模型未返回有效脚本草稿，请调整要求后重试") from exc
    if plugin_contract:
        draft['unresolved_items']=[*list(draft.get('unresolved_items') or []),'新增语言适配草稿须验证驱动、连接池、事务与资源释放后才能发布']
    return BaseResponse.ok(data={**draft, "draft_only": True, "language": payload.language})
