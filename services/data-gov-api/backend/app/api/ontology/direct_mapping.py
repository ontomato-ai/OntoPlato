"""手动建模工作台 API — 零 LLM 确定性建模的底稿、提案与写入端点。

POST /api/v1/ontology/manual-modeling-draft
  返回手动建模工作台的「本体优先底稿」（当前本体现状：对象/属性/关系/业务域）。只读。

POST /api/v1/ontology/direct-mapping-proposal
  输入 datasource_id，返回直映建模提案（对象/属性/域/关系候选/映射）。只读。

POST /api/v1/ontology/direct-mapping-commit
  输入用户确认后的底稿/提案（对象/关系/域），确定性写入本体。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import DataSource, SourceRelationshipFact, TableSchema, User
from app.schemas_base import BaseResponse

from ._common import verify_project_access
from services.direct_mapping_commit import commit_direct_mapping
from services.direct_mapping_proposal import generate_direct_mapping_proposal
from services.manual_modeling_draft import build_manual_modeling_draft
from services.ontology_relationship_validation import draft_semantic_only_materialization_rule
from services.quick_table_mapping import commit_table_mapping, preview_table_mapping
from services.relationship_rule_prewrite_validation import validate_relationship_rule_payload

router = APIRouter()


class ManualModelingDraftRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    ontology_id: int = Field(default=0, ge=0)
    datasource_id: int = Field(default=0, ge=0)


class RelationshipRuleValidateRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    relationship: dict = Field(..., description="关系生成规则负载：relationship_rule + source_field_refs + predicate_zh/en")


class RelationshipRuleDraftRequest(BaseModel):
    """关系弹框切到「按来源数据生成」且连接字段还空着时，请后端做**确定性**推导。

    身份规则由前端从本体接口原样带过来（不在这里重新查库），推导只读项目内的
    TableSchema 与 SourceRelationshipFact，不采样、不写库。
    """

    project_id: int = Field(..., ge=1)
    from_class: str = Field(..., min_length=1, description="源对象 class_name")
    to_class: str = Field(..., min_length=1, description="目标对象 class_name")
    source_identity: dict = Field(default_factory=dict, description="源对象身份规则：primary_source_table / source_key_fields / id_expression")
    target_identity: dict = Field(default_factory=dict, description="目标对象身份规则（同上）")
    # 历史关系的 evidence_refs 里可能混着自由文本字符串（生产库确有此数据），所以按 Any 收、再过滤成字典
    evidence_refs: list = Field(default_factory=list)


class DirectMappingProposalRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    # 目标本体：传了才会读取本体里已有的对象，把同源对象标成 existing=True（复用而不重建）。
    # 不传（0）时保持原行为：纯按数据源 Schema 出提案。
    ontology_id: int = Field(default=0, ge=0)
    # 是否附带关系候选的「预期关联度」（受控样本命中率）。默认计算；
    # 关闭时提案生成更快，但不返回每个关系的命中率。
    include_expected_match: bool = True


class DirectMappingCommitRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    # 「空白开始」的手动建模没有数据源，允许 0。
    datasource_id: int = Field(default=0, ge=0)
    entities: list[dict] = Field(default_factory=list)
    relationships: list[dict] = Field(default_factory=list)
    domains: list[dict] = Field(default_factory=list)
    # 提案读取时返回的建模范围哈希（可选对照信息；写入侧由平台自己解析当前范围）。
    scope_hash: str = ""
    identity_decision: str | None = None
    identity_decision_ref: str | None = None


class DirectMappingExpectedMatchRequest(BaseModel):
    """为任意一组关系端点计算「预期关联度」（只读采样）。"""

    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    relationships: list[dict] = Field(default_factory=list)


class TableMappingSelection(BaseModel):
    """一个数据源里被选中的表（资源树右键「映射为本体对象」的输入）。"""

    datasource_id: int = Field(..., ge=1)
    table_names: list[str] = Field(default_factory=list)


class TableMappingPreviewRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    ontology_id: int = Field(default=0, ge=0)
    selections: list[TableMappingSelection] = Field(default_factory=list)


class TableMappingCommitRequest(TableMappingPreviewRequest):
    pass


def _failure_message(data: dict) -> str:
    """把写入失败的具体原因并进错误文案，让用户不用猜是哪条关系/属性不合规。

    关系写入门禁返回的 `detail.validation.issues` 里有逐条 `target`（关系键）与
    `details.reason`（契约拒绝理由）。前端只展示 `message`，这里把它们折叠进
    message（前 8 条 + 「等」），否则用户只能看到一句笼统的「未通过写入前校验」。
    """
    base = str(data.get("error") or "直映建模写入失败").strip()
    detail = data.get("detail")
    issues = (detail or {}).get("validation", {}).get("issues") or [] if isinstance(detail, dict) else []
    if not isinstance(issues, list) or not issues:
        return base
    lines: list[str] = []
    for issue in issues[:8]:
        if not isinstance(issue, dict):
            continue
        target_raw = issue.get("target")
        if isinstance(target_raw, dict):
            target = str(
                target_raw.get("relationship_key")
                or target_raw.get("entity_key")
                or target_raw.get("class_name")
                or target_raw.get("name_zh")
                or ""
            ).strip()
        else:
            target = str(target_raw or "").strip()
        reason = str(
            (issue.get("details") or {}).get("reason")
            or issue.get("message")
            or ""
        ).strip()
        if target and reason:
            lines.append(f"{target}（{reason}）")
        elif reason:
            lines.append(reason)
        elif target:
            lines.append(target)
    if not lines:
        return base
    suffix = "等。" if len(issues) > len(lines) else "。"
    return f"{base} 涉及：{'、'.join(lines)}{suffix}"


@router.post("/direct-mapping-expected-match")
async def direct_mapping_expected_match(
    request: DirectMappingExpectedMatchRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """只读计算一组关系端点的受控样本命中率（供用户手填的关系即时预览）。

    与提案内置的关联度同口径；不写任何事实、不产生人工复核队列记录。
    """
    from services.direct_mapping_proposal import attach_expected_match_rates

    await verify_project_access(request.project_id, current_user, db)
    relationships = [dict(item) for item in request.relationships if isinstance(item, dict)]
    if not relationships:
        return BaseResponse.ok(message="没有需要计算的关系两端", data={"relationships": []})
    summary = await attach_expected_match_rates(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
        relationships=relationships,
    )
    return BaseResponse.ok(
        message="能连上多少行已计算",
        data={"relationships": relationships, "summary": summary},
    )


@router.post("/manual-modeling-draft")
async def manual_modeling_draft(
    request: ManualModelingDraftRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动建模工作台的「本体优先底稿」（只读，不写库）。"""
    await verify_project_access(request.project_id, current_user, db)
    data = await build_manual_modeling_draft(
        db,
        project_id=request.project_id,
        ontology_id=request.ontology_id or 0,
        datasource_id=request.datasource_id or 0,
    )
    return BaseResponse.ok(message="手动建模底稿已生成", data=data)


@router.post("/relationship-rule/validate")
async def relationship_rule_validate(
    request: RelationshipRuleValidateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """写入前校验关系生成规则（连接条件 / 来源引用 / 谓词），不要求关系已落库、不采样。

    手动建模弹框里「校验数据生成规则」走这里：判断规则对照当前数据源 Schema 是否可执行，
    与「物化校验」（已落库 + 受控样本 + 端点身份规则）是两回事。
    """
    await verify_project_access(request.project_id, current_user, db)
    data = await validate_relationship_rule_payload(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
        relationship=request.relationship,
    )
    return BaseResponse.ok(message="关系生成规则校验完成", data=data)


@router.post("/relationship-rule/draft")
async def relationship_rule_draft(
    request: RelationshipRuleDraftRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确定性推导关系的「连接字段」草稿（只读，不写库、不采样）。

    复用 `services.ontology_relationship_validation.draft_semantic_only_materialization_rule`
    （同一份实现也在本体完成校验里给 semantic_only 关系出「可直接绑定」的提示），优先级：
    已核验来源关系事实 > 表间声明外键 > 两端表上的同名键列 > 依据里的中间关联表。
    名字推导出来的候选带 `requires_validation=true`，绑定后仍需走样本校验。
    """
    await verify_project_access(request.project_id, current_user, db)
    schema_rows = (
        await db.execute(
            select(TableSchema)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == request.project_id)
        )
    ).scalars().all()
    fact_rows = (
        await db.execute(
            select(SourceRelationshipFact).where(
                SourceRelationshipFact.project_id == request.project_id
            )
        )
    ).scalars().all()
    facts = [
        {
            "relationship_key": fact.relationship_key,
            "source_table_name": fact.source_table_name,
            "source_field_name": fact.source_field_name,
            "target_table_name": fact.target_table_name,
            "target_field_name": fact.target_field_name,
            "status": fact.status,
        }
        for fact in fact_rows
    ]
    draft = draft_semantic_only_materialization_rule(
        source_entity_key=request.from_class,
        target_entity_key=request.to_class,
        source_entity_name=request.from_class,
        target_entity_name=request.to_class,
        source_identity=request.source_identity or {},
        target_identity=request.target_identity or {},
        schema_rows=schema_rows,
        facts=facts,
        evidence_refs=[
            ref for ref in (request.evidence_refs or [])
            if isinstance(ref, dict)
        ],
    )
    return BaseResponse.ok(
        message="连接字段已按项目内的来源事实推导" if draft.get("available") else "没有可直接绑定的连接字段",
        data=draft,
    )


@router.post("/direct-mapping-proposal")
async def direct_mapping_proposal(
    request: DirectMappingProposalRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """生成 1:1 直映建模提案（只读，不写库）。"""
    await verify_project_access(request.project_id, current_user, db)
    data = await generate_direct_mapping_proposal(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
        ontology_id=request.ontology_id or None,
        include_expected_match=bool(request.include_expected_match),
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("error") or "提案生成失败")
    return BaseResponse.ok(message="直映建模提案已生成", data=data)


@router.post("/direct-mapping-commit")
async def direct_mapping_commit(
    request: DirectMappingCommitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把用户确认后的 1:1 直映提案确定性写入本体。"""
    await verify_project_access(request.project_id, current_user, db)
    from services.modeling_operation_feedback import lock_modeling_write
    from services.modeling_identity_feedback import preview_identity_edits
    from services.active_ontology import resolve_active_ontology
    from services.direct_mapping_commit import _build_entity_payloads
    from .identity_edit_confirmation import require_identity_edit
    if request.entities:
        await lock_modeling_write(db,request.project_id)
        model = await resolve_active_ontology(db,request.project_id)
        if model:
            await lock_modeling_write(db,request.project_id,model.id)
            items, *_ = _build_entity_payloads(request.entities,request.datasource_id)
            require_identity_edit(await preview_identity_edits(db,request.project_id,model.id,items),request.project_id,current_user.id,request)
    data = await commit_direct_mapping(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
        user_id=current_user.id,
        entities=request.entities,
        relationships=request.relationships,
        domains=request.domains,
        scope_hash=request.scope_hash,
    )
    if data.get("success") is False:
        await db.rollback()
        return BaseResponse.fail(code=400, message=_failure_message(data))
    # 本端点自己落库：`get_db` 只负责关闭会话，不提交；不显式 commit 的话
    # 一次「成功」的写入会在请求结束时被整体回滚（接口返回 200 但库里什么都没变）。
    await db.commit()
    return BaseResponse.ok(message="1:1 直映建模已完成", data=data)


@router.post("/table-mapping-preview")
async def table_mapping_preview(
    request: TableMappingPreviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """资源树「一键映射为本体对象」的只读预览（表粒度，支持跨数据源多选）。

    返回选中表会新建/复用哪些对象、带出哪些关系，以及被跳过的表与原因。
    与 `/direct-mapping-proposal` 同口径，只是按用户选中的表裁剪。
    """
    await verify_project_access(request.project_id, current_user, db)
    data = await preview_table_mapping(
        db,
        project_id=request.project_id,
        ontology_id=request.ontology_id or 0,
        selections=[item.model_dump() for item in request.selections],
    )
    if data.get("success") is False:
        return BaseResponse.fail(code=400, message=data.get("error") or "无法生成映射预览")
    return BaseResponse.ok(message="已生成映射预览", data=data)


@router.post("/table-mapping-commit")
async def table_mapping_commit(
    request: TableMappingCommitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确认后把选中的表确定性写入本体（零 LLM，表即对象、列即属性、外键即关系）。

    逐数据源写入并**自带事务边界**：某个数据源失败不会回滚已经写入的其它数据源，
    失败原因逐源返回（`data.results[].error` / `data.failed[]`）。
    """
    await verify_project_access(request.project_id, current_user, db)
    data = await commit_table_mapping(
        db,
        project_id=request.project_id,
        user_id=current_user.id,
        ontology_id=request.ontology_id or 0,
        selections=[item.model_dump() for item in request.selections],
    )
    if data.get("success") is False and not data.get("summary", {}).get("written_datasource_count"):
        first_failure = (data.get("failed") or [{}])[0]
        return BaseResponse.fail(
            code=400,
            message=_failure_message(
                {
                    "error": first_failure.get("error") or data.get("error") or "映射为本体对象失败",
                    "detail": first_failure.get("detail"),
                }
            ),
        )
    return BaseResponse.ok(message=data.get("message") or "已映射为本体对象", data=data)