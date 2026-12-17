"""本体映射规则画布 API。"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from app.schemas.field_mapping import mapping_definition_is_inactive
from app.services.mapping_rule_canvas_service import (
    MappingRuleCanvasContractError,
    mapping_rule_canvas_service,
)
from services import mapping_trial_review

from ._common import _ensure_global_ontology_edit, _get_ontology_or_404, verify_project_access

router = APIRouter()


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


class MappingRuleCanvasSaveRequest(BaseModel):
    """显式保存规则画布，并在同一事务中生成最新可执行映射规则。"""

    # 兼容旧客户端参数；新页面不会把自动保存写入后端。
    autosave: bool = False
    mapping_type: str = "direct"
    summary: str | None = None
    nodes: list[Dict[str, Any]] = Field(default_factory=list)
    edges: list[Dict[str, Any]] = Field(default_factory=list)
    graph_snapshot: Dict[str, Any] = Field(default_factory=dict)


class MappingRuleCanvasValidateRequest(BaseModel):
    """运行规则画布样例试跑。"""

    sample_rows: list[Dict[str, Any]] = Field(default_factory=list)
    sample_scope: Dict[str, Any] = Field(default_factory=dict)
    generate_llm_structuring_outputs: bool = False


class CompoundMappingPreviewRequest(BaseModel):
    steps: list[Dict[str, Any]] = Field(min_length=2, max_length=8)
    values: list[Any] | None = Field(default=None, min_length=1, max_length=8)
    source_fields: list[Dict[str, Any]] | None = Field(default=None, min_length=1, max_length=32)


@router.post("/{ontology_id}/mapping-definitions/{mapping_id}/compound-preview", response_model=BaseResponse)
async def preview_compound_mapping(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    request: CompoundMappingPreviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from types import SimpleNamespace

    from app.models import OntologyAttribute
    from services.compound_mapping import normalize_compound_steps

    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    mapping = await mapping_rule_canvas_service._mapping_definition_row(
        db, project_id=project_id, ontology_id=ontology_id, mapping_definition_id=mapping_id,
    )
    if mapping is None or mapping_definition_is_inactive(mapping) or not mapping.attribute_id:
        raise HTTPException(status_code=404, detail="找不到有效的字段映射")
    attribute = await db.get(OntologyAttribute, mapping.attribute_id)
    if attribute is None or attribute.ontology_id != ontology_id:
        raise HTTPException(status_code=404, detail="找不到目标属性")
    try:
        sources = mapping_rule_canvas_service._mapping_source_fields(mapping)
        if request.source_fields is not None:
            def binding_keys(fields):
                return [(item.get("datasource_id"), item.get("table_name"), item.get("field_name")) for item in fields]
            if binding_keys(request.source_fields) != binding_keys(sources):
                raise ValueError("当前草稿的来源字段已经调整，请先保存来源绑定再试跑。")
        steps = normalize_compound_steps(request.steps, sources=sources)
        sample_info = {"kind": "manual"}
        if request.values is None:
            if not sources:
                raise ValueError("当前映射没有已保存的来源字段")
            source_ref = {"fields": sources}
            inputs, diagnostics = await mapping_rule_canvas_service._load_persisted_sample_rows_with_diagnostics(
                db, project_id=project_id, nodes=[{"node_type": "input", "source_ref": source_ref}], limit=8,
            )
            sample_info = {"kind": "source", "source": diagnostics.get("sample_source"),
                           "status": diagnostics.get("source_binding_status"),
                           "action": diagnostics.get("recommended_action")}
            # Restrict input and response to this mapping's bound columns.
            inputs = [{source["field_name"]: mapping_rule_canvas_service._row_value(row, source)
                       for source in sources} for row in inputs]
        elif len(sources) > 1:
            fields = {source["field_name"] for source in sources}
            if any(not isinstance(value, dict) or set(value) != fields for value in request.values):
                raise ValueError("多字段试跑的每行必须包含当前映射的全部来源字段：" + "、".join(sorted(fields)))
            inputs = request.values
            source_ref = {"fields": sources}
        else:
            inputs = [{"value": value} for value in request.values]
            source_ref = {"field_name": "value"}
        nodes = [SimpleNamespace(node_type="input", node_subtype="source_field", node_key="source",
                                 enabled=True, title="测试输入", params={}, source_ref=source_ref)]
        for index, step in enumerate(steps, 1):
            issue = mapping_rule_canvas_service._mapping_step_param_issue(step["type"], step["params"])
            if issue:
                raise ValueError(f"第 {index} 步 {issue}")
            nodes.append(SimpleNamespace(node_type="transform", node_subtype=step["type"],
                                         node_key=f"step_{index}", enabled=True,
                                         title=step["type"], params=step["params"]))
        nodes.append(SimpleNamespace(node_type="output", node_subtype="write_attribute", node_key="target",
                                     enabled=True, title="目标值", params={}, target_ref={}))
        rows = await mapping_rule_canvas_service.execute_rule_rows(
            db, project_id=project_id, rows=inputs,
            nodes=nodes, target_type=attribute.data_type,
        )
    except (ValueError, MappingRuleCanvasContractError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return BaseResponse.ok(data={"draft": True, "sample": sample_info, "result_rows": rows})


class MappingRuleCanvasVersionRequest(BaseModel):
    """指定规则画布版本。"""

    version_id: int | None = None


class MappingRuleCanvasRollbackRequest(BaseModel):
    """回滚规则画布版本。"""

    version_id: int


@router.get("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas", response_model=BaseResponse)
async def get_mapping_rule_canvas(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    data = await mapping_rule_canvas_service.get_rule_canvas(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        mapping_definition_id=mapping_id,
    )
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/context", response_model=BaseResponse)
async def get_mapping_rule_canvas_context(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    data = await mapping_rule_canvas_service.get_rule_canvas_context(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        mapping_definition_id=mapping_id,
    )
    return BaseResponse.ok(data=data)


@router.put("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas", response_model=BaseResponse)
async def save_mapping_rule_canvas(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    request: MappingRuleCanvasSaveRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    try:
        canonical_mapping_id = await mapping_rule_canvas_service.resolve_mapping_definition_id(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        data = await mapping_rule_canvas_service.save_rule_canvas(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=canonical_mapping_id,
            payload=request.model_dump(mode="json"),
            updated_by=current_user.username,
        )
    except MappingRuleCanvasContractError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    message = (
        "编辑内容仅保留在当前页面，请使用“生成并编译全部规则”完成统一规则生成和编译"
        if request.autosave
        else "规则画布已保存并编译为可执行映射规则"
    )
    return BaseResponse.ok(message=message, data=data)


@router.post("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/validate", response_model=BaseResponse)
async def validate_mapping_rule_canvas(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    request: MappingRuleCanvasValidateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    validate = (mapping_rule_canvas_service.validate_rule_canvas_with_llm_structuring_samples
                if request.generate_llm_structuring_outputs else mapping_rule_canvas_service.validate_rule_canvas)
    try:
        data = await validate(
            db, project_id=project_id, ontology_id=ontology_id, mapping_definition_id=mapping_id,
            sample_rows=request.sample_rows, sample_scope=request.sample_scope,
            include_review_examples=True,
        )
    except MappingRuleCanvasContractError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if data.get("sample_review") is not None:
        data = {**data, "result_rows": data["sample_review"]["examples"]}
    return BaseResponse.ok(message="规则画布样例验证已完成", data=data)


@router.get("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/trial-results", response_model=BaseResponse)
async def read_mapping_trial(project_id: int, ontology_id: int, mapping_id: str, run_id: str | None = None,
                             current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    try:
        data = await mapping_trial_review.trial_receipt(db, mapping_rule_canvas_service, project_id=project_id,
                                                       ontology_id=ontology_id, mapping_id=mapping_id, run_id=run_id)
    except mapping_trial_review.TrialNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return BaseResponse.ok(data=data)


@router.post("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/trial-comparison", response_model=BaseResponse)
async def compare_mapping_trial(project_id: int, ontology_id: int, mapping_id: str, run_id: str,
                                current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await verify_project_access(project_id, current_user, db)
    try:
        data = await mapping_trial_review.compare_trial(db, mapping_rule_canvas_service, project_id=project_id,
                                                       ontology_id=ontology_id, mapping_id=mapping_id, run_id=run_id)
    except mapping_trial_review.TrialNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/versions", response_model=BaseResponse)
async def list_mapping_rule_canvas_versions(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    data = await mapping_rule_canvas_service.list_rule_versions(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        mapping_definition_id=mapping_id,
    )
    return BaseResponse.ok(data=data)


@router.post("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/publish", response_model=BaseResponse)
async def publish_mapping_rule_canvas(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    request: MappingRuleCanvasVersionRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    raise HTTPException(
        status_code=410,
        detail="映射规则没有发布流程，请使用“生成并编译全部规则”完成规则生成和可执行映射规则编译。",
    )


@router.post("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/compile", response_model=BaseResponse)
async def compile_mapping_rule_canvas(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    request: MappingRuleCanvasVersionRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    try:
        data = await mapping_rule_canvas_service.compile_rule_canvas_ir(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_id,
            version_id=request.version_id if request else None,
        )
    except MappingRuleCanvasContractError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return BaseResponse.ok(message="规则画布已编译为可执行映射规则", data=data)


@router.post("/{ontology_id}/mapping-definitions/{mapping_id}/rule-canvas/rollback", response_model=BaseResponse)
async def rollback_mapping_rule_canvas(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    request: MappingRuleCanvasRollbackRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    data = await mapping_rule_canvas_service.rollback_rule_canvas(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        mapping_definition_id=mapping_id,
        version_id=request.version_id,
        updated_by=current_user.username,
    )
    return BaseResponse.ok(message="规则已恢复并生成可执行映射规则", data=data)


class MappingRulesBatchCompileRequest(BaseModel):
    """弹框式确定性批量编译映射规则（无 LLM，与 Harness 工具共用同一服务）。"""

    generation_scope: str = Field(default="ontology", pattern="^(attribute|object|ontology)$")
    target_entity_key: str | None = None
    target_mapping_definition_id: str | None = None
    mapping_types: list[str] = Field(default_factory=list)
    needs_rule_generation_only: bool = True


@router.post("/{ontology_id}/mapping-rules/batch-compile", response_model=BaseResponse)
async def batch_compile_mapping_rules(
    project_id: int,
    ontology_id: int,
    request: MappingRulesBatchCompileRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确定性批量编译映射规则：不经过 Harness/LLM，与 Harness 工具走同一服务。

    覆盖 simple / 结构化复杂 / llm_structuring 全部可确定性编译类型；结构化参数
    来自上游字段映射事实，缺参数的项目进 rejected_items。
    弹框入口点击“生成并编译”直接调用本接口；中高风险新规则由服务自动执行
    定向样例试跑，结果与 Harness 批量编译完全一致。
    """
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    from services.tools.adapters.ontology import adapter_batch_compile_mapping_rules

    result, _status, success = await adapter_batch_compile_mapping_rules(
        db,
        payload={
            "project_id": int(project_id),
            "ontology_id": int(ontology_id),
            "generation_scope": request.generation_scope,
            "target_entity_key": request.target_entity_key,
            "target_mapping_definition_id": request.target_mapping_definition_id,
            "mapping_types": list(request.mapping_types),
            "needs_rule_generation_only": request.needs_rule_generation_only,
            "updated_by": current_user.username,
        },
        conversation=None,
        session_id="",
    )
    if not success:
        raise HTTPException(
            status_code=422,
            detail={"code": "batch_compile_failed", "message": result.get("error") or "批量编译失败", "issues": result.get("validation_issues") or result.get("issues") or []},
        )
    await db.commit()
    return BaseResponse.ok(message="映射规则批量编译完成", data=result)


@router.get("/{ontology_id}/mapping-rules/generation-plan", response_model=BaseResponse)
async def get_mapping_rules_generation_plan(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """映射规则生成预检：确定性盘点可一键编译项、需语义决策项与上游阻断项。

    供弹框在生成前展示“哪些能自动完成、哪些会阻断、阻断怎么处理（建议+入口）”，
    与 Harness 的 inspect_mapping_context / validate 口径共用同一事实源。
    """
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    from sqlalchemy import select

    from app.models import OntologyAttribute, OntologyEntity, OntologyFieldMapping
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
    from services.tools.adapters.ontology import adapter_check_ontology_field_coverage

    rows = (
        await db.execute(
            select(OntologyFieldMapping, OntologyEntity, OntologyAttribute)
            .outerjoin(OntologyEntity, OntologyEntity.id == OntologyFieldMapping.entity_id)
            .outerjoin(OntologyAttribute, OntologyAttribute.id == OntologyFieldMapping.attribute_id)
            .where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.ontology_id == int(ontology_id),
            )
            .order_by(OntologyFieldMapping.mapping_key.asc())
        )
    ).all()

    simple_types = {"direct", "identity", "type_cast", "date_format", "null_normalize"}
    mapping_ids = [str(mapping.mapping_key or "").strip() for mapping, _e, _a in rows if str(mapping.mapping_key or "").strip()]
    latest_versions: dict[str, Any] = {}
    if mapping_ids:
        versions = (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == int(project_id),
                    OntologyMappingRuleVersion.ontology_id == int(ontology_id),
                    OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_ids),
                )
                .order_by(
                    OntologyMappingRuleVersion.mapping_definition_id.asc(),
                    OntologyMappingRuleVersion.version_no.desc(),
                    OntologyMappingRuleVersion.id.desc(),
                )
            )
        ).scalars().all()
        for version in versions:
            latest_versions.setdefault(str(version.mapping_definition_id), version)

    compile_candidates: list[dict[str, Any]] = []
    complex_items: list[dict[str, Any]] = []
    blocked_items: list[dict[str, Any]] = []
    ready_count = 0
    disposed_count = 0
    for mapping, entity, attribute in rows:
        mapping_id = str(mapping.mapping_key or "").strip()
        if not mapping_id:
            continue
        # 统一口径：已忽略/待确认是已处置状态，不进入“待生成/需决策”清单，
        # 避免已处置字段继续制造规则缺口假象。
        if mapping_definition_is_inactive(mapping):
            disposed_count += 1
            continue
        mapping_type = str(mapping.mapping_type or "direct").strip().lower()
        latest = latest_versions.get(mapping_id)
        ir_ready = bool(
            latest
            and str(latest.status or "").strip().lower() in {"ready", "published"}
            and _as_dict(latest.ir_snapshot).get("mapping_ir")
        )
        base = {
            "mapping_definition_id": mapping_id,
            "mapping_type": mapping_type,
            "table_name": mapping.table_name or "",
            "field_name": mapping.field_name or "",
            "object_name": str(getattr(entity, "name_zh", "") or getattr(entity, "entity_key", "") or "").strip(),
            "object_key": str(getattr(entity, "entity_key", "") or "").strip(),
            "attribute_name": str(getattr(attribute, "name_zh", "") or getattr(attribute, "attr_key", "") or "").strip(),
            "attribute_key": str(getattr(attribute, "attr_key", "") or "").strip(),
        }
        if ir_ready:
            ready_count += 1
            continue
        # 被阻断的规则单独归类：既不属于“可自动编译”，也不属于“待语义决策”，
        # 避免同一规则同时出现在两个清单里误导用户
        if latest and str(latest.status or "").strip().lower() == "blocked":
            blocked_items.append({
                **base,
                "rule_version_id": latest.id,
                "suggestion": "该规则当前被阻断，请打开规则画布查看阻断原因并修正后重新校验。",
                "entry": "rule_canvas",
            })
            continue
        if mapping_type in simple_types:
            compile_candidates.append({
                **base,
                "suggestion": "点击“生成并编译”即可由确定性编译器自动完成，无需人工处理。",
                "entry": "batch_compile",
            })
        else:
            complex_items.append({
                **base,
                "suggestion": "该映射需要业务语义决策，请打开规则画布配置转换节点，或使用 AI 生成后再逐条确认。",
                "entry": "rule_canvas",
            })

    coverage_result, _coverage_status, coverage_success = await adapter_check_ontology_field_coverage(
        db,
        payload={"project_id": int(project_id), "ontology_id": int(ontology_id)},
        conversation=None,
        session_id="",
    )
    coverage_result = coverage_result if isinstance(coverage_result, dict) else {}
    unmapped_items: list[dict[str, Any]] = []
    # executor 返回的真实缺口清单在 missing_fields（统一口径：只含未处理字段，
    # 已忽略/待确认不再混入）；保留 missing_field_examples 兼容旧字段名。
    missing_examples = (
        coverage_result.get("missing_field_examples")
        or coverage_result.get("missing_fields")
        or []
    )
    for item in missing_examples[:20]:
        if not isinstance(item, dict):
            continue
        unmapped_items.append({
            "datasource_id": item.get("datasource_id"),
            "table_name": item.get("table_name") or "",
            "field_name": item.get("field_name") or "",
            "suggestion": "该源字段还没有本体属性映射，请先回本体建模阶段补字段映射，再回到这里生成规则。",
            "entry": "ontology_modeling",
        })

    return BaseResponse.ok(data={
        "ready_rule_count": ready_count,
        "compile_candidate_count": len(compile_candidates),
        "compile_candidates": compile_candidates[:50],
        "complex_item_count": len(complex_items),
        "complex_items": complex_items[:50],
        "blocked_item_count": len(blocked_items),
        "blocked_items": blocked_items[:50],
        "disposed_mapping_count": disposed_count,
        "unmapped_field_count": int(coverage_result.get("unhandled_field_count")
            if coverage_result.get("unhandled_field_count") is not None
            else coverage_result.get("missing_field_count") or 0),
        "unmapped_items": unmapped_items,
        "coverage_scope": coverage_result.get("coverage_scope"),
        "coverage_valid": coverage_result.get("valid"),
    })
