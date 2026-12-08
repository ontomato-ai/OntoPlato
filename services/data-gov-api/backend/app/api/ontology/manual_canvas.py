"""手动建模画布 API —— 画布裁决的只读预览、确定性写入，以及 AI 建议标记。

POST /api/v1/ontology/manual-canvas-preview
  画布上「拖进对象桶」的裁决会写成什么（只读，不写库）。

POST /api/v1/ontology/manual-canvas-commit
  确认后确定性写入本体（复用 1:1 直映的适配器与写入门禁），并做确定性收尾。

POST /api/v1/ontology/manual-canvas-advice
  画布 AI 建议（拆分 / 合并 / 忽略 / 对象候选）。受控专用生成任务，不走 Harness；
  `generate=false` 时只读缓存不调用模型。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse

from ._common import _ensure_global_ontology_edit, verify_project_access
from .direct_mapping import _failure_message
from services.manual_canvas_advice import advise_manual_canvas
from services.manual_modeling_canvas import commit_canvas_modeling, preview_canvas_modeling

router = APIRouter()


class CanvasAdviceRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    # 限定参与分析的数据源；为空表示项目内全部已识别结构的数据源
    datasource_ids: list[int] = Field(default_factory=list)
    # 强制重新生成（忽略指纹缓存）
    force: bool = False
    # false = 只读缓存；没有缓存就返回 advice=null，让用户自己点「AI 建议」再烧模型
    generate: bool = True


class CanvasModelingRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    ontology_id: int = Field(default=0, ge=0)
    # 画布对象的裁决：对象桶（新建或复用同一个本体对象）+ 每个属性的来源字段
    objects: list[dict] = Field(default_factory=list)
    # 新建业务域（拖到业务域时用）
    domains: list[dict] = Field(default_factory=list)
    # 是否按来源表的外键/命名模式顺带建立关系（默认开）
    include_relationships: bool = True
    # 用户在画布上**手连出来的关系**（草稿关系，见 services/manual_modeling_canvas.py 的 declared_relations）。
    # ⚠️ 这个字段曾经**漏在请求模型上**：pydantic 默认忽略未声明字段 ⇒ 画布连出来的关系被 API 层悄悄丢掉，
    # 服务层的单测（`test_canvas_commit_accepts_human_drawn_relationship`）永远绿，真机却永远写不进去。
    # 契约：`[{from_class, to_class, edge_alias, edge_name}]`。
    relationships: list[dict] = Field(default_factory=list)
    # 打开画布时读取的建模范围哈希（可选对照信息；写入侧由平台自己解析当前范围）
    scope_hash: str = ""
    identity_decision: str | None = None
    identity_decision_ref: str | None = None
    remapping: dict | None = None
    expected_effect: str | None = None


def _payload_of(request: CanvasModelingRequest) -> dict:
    return {
        "objects": request.objects,
        "domains": request.domains,
        "include_relationships": bool(request.include_relationships),
        # 手连关系必须原样透传给服务层（见上面 relationships 的注释）
        "relationships": request.relationships,
        "scope_hash": request.scope_hash,
        # 只有这条人工画布路径能声明"边界由人在画布上确认"：编译器据此为新建对象补对象边界决策。
        # AI/草稿路径不带这个标记，必须自己给 object_decisions，否则写门禁照旧拦（不替它编理由）。
        "human_confirmed": True,
    }


@router.post("/manual-canvas-preview")
async def manual_canvas_preview(
    request: CanvasModelingRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """画布裁决的只读预览（不写库）。"""
    await verify_project_access(request.project_id, current_user, db)
    if request.remapping is not None:
        from services.ontology_remapping import remap_ontology
        from .identity_edit_confirmation import present_identity_edit

        await _ensure_global_ontology_edit(db, current_user, request.project_id)
        try:
            result = await remap_ontology(db, project_id=request.project_id, ontology_id=request.ontology_id,
                                          changes=request.remapping, actor=current_user.id, preview=True)
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        result['identity_feedback'] = present_identity_edit(result['identity_feedback'], request.project_id, current_user.id)
        return BaseResponse.ok(data=result)
    data = await preview_canvas_modeling(
        db,
        project_id=request.project_id,
        ontology_id=request.ontology_id or 0,
        payload=_payload_of(request),
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("error") or "无法生成画布预览")
    from .identity_edit_confirmation import present_identity_edit
    data['identity_feedback'] = present_identity_edit(data.get('identity_feedback') or {},request.project_id,current_user.id)
    return BaseResponse.ok(message="已生成画布预览", data=data)


@router.post("/manual-canvas-commit")
async def manual_canvas_commit(
    request: CanvasModelingRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把画布裁决确定性写入本体。"""
    await verify_project_access(request.project_id, current_user, db)
    from .identity_edit_confirmation import require_identity_edit

    if request.remapping is not None:
        from services.ontology_remapping import remap_ontology

        await _ensure_global_ontology_edit(db, current_user, request.project_id)
        try:
            result = await remap_ontology(
                db, project_id=request.project_id, ontology_id=request.ontology_id,
                changes=request.remapping, actor=current_user.id, preview=False,
                expected=request.expected_effect,
                confirm_identity=lambda feedback: require_identity_edit(feedback, request.project_id, current_user.id, request),
            )
            await db.commit()
        except ValueError as exc:
            await db.rollback()
            raise HTTPException(422, detail=str(exc)) from exc
        return BaseResponse.ok(data=result)
    from services.modeling_operation_feedback import lock_modeling_write
    await lock_modeling_write(db, request.project_id, request.ontology_id)
    preview = await preview_canvas_modeling(db, project_id=request.project_id, ontology_id=request.ontology_id, payload=_payload_of(request))
    require_identity_edit(preview.get('identity_feedback') or {}, request.project_id, current_user.id, request)
    data = await commit_canvas_modeling(
        db,
        project_id=request.project_id,
        user_id=current_user.id,
        ontology_id=request.ontology_id or 0,
        payload=_payload_of(request),
    )
    if data.get("success") is False:
        return BaseResponse.fail(
            code=400,
            message=_failure_message(
                {
                    "error": data.get("error") or "按画布写入本体失败",
                    "detail": data.get("detail"),
                }
            ),
        )
    return BaseResponse.ok(message=data.get("message") or "已按画布写入本体", data=data)


@router.post("/manual-canvas-advice")
async def manual_canvas_advice(
    request: CanvasAdviceRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """画布 AI 建议（拆分 / 合并 / 忽略 / 对象候选）。"""
    await verify_project_access(request.project_id, current_user, db)
    data = await advise_manual_canvas(
        db,
        project_id=request.project_id,
        datasource_ids=[int(item) for item in request.datasource_ids if int(item or 0) > 0],
        force=bool(request.force),
        allow_generate=bool(request.generate) or bool(request.force),
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("error") or "画布建议生成失败")
    return BaseResponse.ok(message="画布建议已就绪", data=data)
