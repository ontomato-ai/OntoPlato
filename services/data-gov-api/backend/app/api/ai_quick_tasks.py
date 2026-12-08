"""轻量 AI 调用 API。

这些接口用于弹框内命名、短文本补全等小任务。它们不创建 AI 工作台会话，
但统一走 ModelGateway 和 Skill prompt 资产。
"""
from __future__ import annotations

import json
import hmac
import re
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import OntologyRevision, User
from app.services.authz.project_access import verify_project_access
from app.log_config import get_logger
from app.config import settings
from app.schemas_base import BaseResponse
from services.ontology_relation_naming import normalize_edge_name
from services.ontology_relationship_naming import (
    MANUAL_ENTRY_NAMING_MODE,
    RelationshipNamingContractError,
    suggest_relationship_names_batch,
)
from services.ontology_generation_service import generate_preview
from services.model_gateway import ModelGateway, ModelGatewayExecutionError
from services.ai_runtime.prompt_assets import load_builtin_prompt


router = APIRouter(prefix="/ai/quick-tasks", tags=["AI Quick Tasks"])
logger = get_logger(__name__)


class RelationshipNameSuggestionRequest(BaseModel):
    project_id: int | None = None
    ontology_id: int | None = None
    from_class: str = Field(..., min_length=1)
    to_class: str = Field(..., min_length=1)
    from_alias: str | None = None
    to_alias: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class ObjectNameSuggestionRequest(BaseModel):
    project_id: int | None = None
    ontology_id: int | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class FieldModelingAdviceRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    schema_name: str | None = Field(default=None, max_length=200)
    table_name: str = Field(..., min_length=1, max_length=200)
    field_name: str = Field(..., min_length=1, max_length=255)
    force: bool = False


class DataSyncLLMStructuringRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    prompt_payload: dict[str, Any] = Field(default_factory=dict)
    max_tokens: int = Field(default=1200, ge=100, le=4000)
    temperature: float = Field(default=0, ge=0, le=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


def _load_skill_prompt(name: str, skill_key: str = "ontology_modeling") -> str:
    prompt_keys = {
        ("relationship_name_suggestion.md", "ontology_modeling"):
            "ontology_modeling.relationship_name_suggestion",
        ("object_name_suggestion.md", "ontology_modeling"):
            "ontology_modeling.object_name_suggestion",
        ("identity_rule_suggestion.md", "ontology_modeling"):
            "ontology_modeling.identity_rule_suggestion",
        ("llm_structuring_sample_validation.md", "mapping_rule_design"):
            "mapping_rule_design.llm_structuring_sample_validation",
    }
    prompt_key = prompt_keys.get((name, skill_key))
    if not prompt_key:
        raise ValueError(f"未注册的 governed Prompt：skill={skill_key} name={name}")
    return str(load_builtin_prompt(prompt_key)["system_prompt"])


def _as_plain_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if value is None:
        return {}
    result: dict[str, Any] = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        item = getattr(value, key, None)
        if item is not None:
            result[key] = item
    return result


def _model_audit_from_gateway_raw(raw: Any) -> dict[str, Any]:
    audit = getattr(raw, "model_audit", None)
    if isinstance(audit, dict):
        return audit
    result: dict[str, Any] = {}
    for source_key, target_key in (
        ("provider", "provider"),
        ("model", "model"),
        ("model_name", "model"),
        ("model_version", "model_version"),
        ("config_id", "config_id"),
        ("llm_config_id", "config_id"),
    ):
        value = getattr(raw, source_key, None)
        if value is not None and target_key not in result:
            result[target_key] = value
    return result


def _escape_json_string_control_chars(text: str) -> str:
    result: list[str] = []
    in_string = False
    escaped = False
    for char in text:
        if escaped:
            result.append(char)
            escaped = False
            continue
        if char == "\\":
            result.append(char)
            if in_string:
                escaped = True
            continue
        if char == '"':
            in_string = not in_string
            result.append(char)
            continue
        if in_string and char == "\n":
            result.append("\\n")
            continue
        if in_string and char == "\r":
            result.append("\\r")
            continue
        if in_string and char == "\t":
            result.append("\\t")
            continue
        result.append(char)
    return "".join(result)


def _parse_data_sync_llm_structuring_payload(content: Any) -> dict[str, Any]:
    raw = str(content or "").strip()
    if not raw:
        raise ValueError("模型未返回结构化抽取结果")
    candidates = [raw]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", raw, flags=re.S | re.I)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    obj_start = raw.find("{")
    obj_end = raw.rfind("}")
    if obj_start >= 0 and obj_end > obj_start:
        candidates.append(raw[obj_start:obj_end + 1])
    decoder = json.JSONDecoder()
    for source in [raw, _escape_json_string_control_chars(raw)]:
        if source not in candidates:
            candidates.append(source)
        for index, char in enumerate(source):
            if char != "{":
                continue
            try:
                value, _end = decoder.raw_decode(source[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                candidates.append(json.dumps(value, ensure_ascii=False))
    parsed: dict[str, Any] | None = None
    allowed_keys = {"value", "evidence"}
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            repaired_candidate = _escape_json_string_control_chars(candidate)
            if repaired_candidate == candidate:
                continue
            try:
                value = json.loads(repaired_candidate)
            except json.JSONDecodeError:
                continue
        if not isinstance(value, dict):
            continue
        if set(value) - allowed_keys or not isinstance(value.get("value"), dict):
            continue
        if not isinstance(value.get("evidence"), dict):
            continue
        parsed = value
        break
    if parsed is None:
        raise ValueError("模型返回不是符合 canonical value/evidence 契约的 JSON 对象")
    values = parsed["value"]
    evidence = parsed["evidence"]
    return {"value": values, "evidence": evidence}


@router.post("/ontology/relationship-name")
async def suggest_relationship_name(
    request: RelationshipNameSuggestionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if request.project_id:
        await verify_project_access(request.project_id, current_user, db)
    prompt = _load_skill_prompt("relationship_name_suggestion.md")
    gateway = ModelGateway(db)
    source_name = str(request.from_alias or request.from_class).strip()
    target_name = str(request.to_alias or request.to_class).strip()
    business_semantics = str(
        request.context.get("business_semantics")
        or request.context.get("relationship_semantics")
        or f"{source_name}到{target_name}的业务关系"
    ).strip()
    evidence = [
        json.dumps(request.context, ensure_ascii=False, default=str)
        if request.context
        else f"关系两端：{source_name} -> {target_name}"
    ]
    candidates = [{
        "candidate_id": "manual_relationship_name",
        "relationship_key": "manual_relationship",
        "source_entity_key": request.from_class,
        "target_entity_key": request.to_class,
        "source_entity": {
            "entity_key": request.from_class,
            "name_zh": request.from_alias,
            "name_en": request.from_class,
        },
        "target_entity": {
            "entity_key": request.to_class,
            "name_zh": request.to_alias,
            "name_en": request.to_class,
        },
        "business_semantics": business_semantics,
        "evidence": evidence,
        # 手动入口由用户选定端点和方向。
        "naming_mode": MANUAL_ENTRY_NAMING_MODE,
    }]
    naming_args = dict(
        gateway=gateway,
        system_prompt=prompt,
        candidates=candidates,
        metadata={
            "task": "ontology_relationship_name_suggestion",
            "project_id": request.project_id,
            "ontology_id": request.ontology_id,
        },
    )
    try:
        try:
            suggestions = await suggest_relationship_names_batch(**naming_args)
        except ModelGatewayExecutionError as exc:
            cause = exc.__cause__
            if getattr(cause, "code", None) != "model_unavailable" or getattr(cause, "resolved_scene", None) != "lightweight":
                raise
            logger.info("轻量模型不可用，关系命名改用通用模型 project_id=%s", request.project_id)
            suggestions = await suggest_relationship_names_batch(**naming_args, model_scene="default")
    except ModelGatewayExecutionError as exc:
        logger.warning("关系命名模型调用失败 project_id=%s model=%s", request.project_id, exc.model)
        raise HTTPException(status_code=502, detail="关系命名模型暂不可用，请检查大模型配置或重试。") from exc
    except RelationshipNamingContractError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"关系命名模型返回不符合纯谓词契约：{exc}",
        ) from exc
    suggestion = suggestions[0]
    # 弹框「英文名称」要求小写开头 camelCase（如 belongsTo），这里把业务谓词（可能带空格）
    # 折成技术名，避免 AI 给的名字填进去就被表单规则挡下、看着像"AI 命名没用"。
    edge_name = normalize_edge_name(suggestion["predicate_en"])
    data = {
        "edge_name": edge_name,
        "edge_alias": suggestion["predicate_zh"],
        "description": suggestion["description"],
    }
    return BaseResponse.ok(message="关系命名建议已生成", data=data)


@router.post("/ontology/object-name")
async def suggest_object_name(
    request: ObjectNameSuggestionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为手动创建的本体对象生成中文名与英文技术名。"""
    if request.project_id:
        await verify_project_access(request.project_id, current_user, db)
    prompt = _load_skill_prompt("object_name_suggestion.md", skill_key="ontology_modeling")
    gateway = ModelGateway(db)
    try:
        response = await gateway.invoke_text(
            system_prompt=prompt,
            user_prompt=json.dumps(request.context, ensure_ascii=False, default=str),
            model_scene="lightweight",
            max_tokens=160,
            temperature=0.1,
            metadata={"scene": "ontology_object_name_suggestion"},
            response_format={"type": "json_object"},
        )
        content = str(response.content or "").strip()
        match = re.search(r"\{.*\}", content, re.S)
        parsed = json.loads(match.group(0)) if match else {}
    except (ModelGatewayExecutionError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=502, detail=f"对象命名模型调用失败：{exc}") from exc
    name_en = str(parsed.get("name_en") or "").strip()
    name_zh = str(parsed.get("name_zh") or "").strip()
    if name_en and not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", name_en):
        raise HTTPException(status_code=502, detail=f"对象命名模型返回的英文名不符合技术名契约：{name_en}")
    if name_zh and (not re.search(r"[\u3400-\u9fff]", name_zh) or len(name_zh) > 12):
        raise HTTPException(status_code=502, detail=f"对象命名模型返回的中文名不符合契约：{name_zh}")
    return BaseResponse.ok(
        message="对象命名建议已生成",
        data={"name_en": name_en, "name_zh": name_zh},
    )


@router.post("/ontology/identity-rule")
async def suggest_identity_rule(
    request: ObjectNameSuggestionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为「还没定主键」的本体对象推荐身份字段组合（**兜底**，不是首选路径）。

    口径（2026-10-10 用户拍板）：
    - 确定性推荐（源表声明主键 / 样本唯一率 / 命名像键）**永远优先**，在画布前端就能算出来；
    - 只有确定性推荐拿不到、或样本校验没过时，才让 AI 从"字段语义 + 受控采样画像"里给候选；
    - 契约固定：输入 = 对象 + 它已挂着的字段与画像事实；输出 = `{"objects":[{object_key, fields[], confidence, reason}]}`；
      单次生成、不需多轮对话与工具编排 ⇒ 走 quick task，不进 Harness 会话（符合 AGENTS.md 的形态划分）。
    - 输出做了**事实校验**：字段名必须出现在输入里、对象 key 必须存在、低置信度丢弃，
      宁可少给也不编造（画布上"AI 给的主键"必须能落到真实字段上）。
    """
    if request.project_id:
        await verify_project_access(request.project_id, current_user, db)
    context = request.context if isinstance(request.context, dict) else {}
    objects = [item for item in (context.get("objects") or []) if isinstance(item, dict) and item.get("object_key")]
    if not objects:
        return BaseResponse.ok(message="没有需要推荐主键的对象", data={"objects": []})
    prompt = _load_skill_prompt("identity_rule_suggestion.md", skill_key="ontology_modeling")
    gateway = ModelGateway(db)
    try:
        response = await gateway.invoke_text(
            system_prompt=prompt,
            user_prompt=json.dumps({"objects": objects}, ensure_ascii=False, default=str),
            model_scene="lightweight",
            max_tokens=900,
            temperature=0.1,
            metadata={"scene": "ontology_identity_rule_suggestion"},
            response_format={"type": "json_object"},
        )
        content = str(response.content or "").strip()
        match = re.search(r"\{.*\}", content, re.S)
        parsed = json.loads(match.group(0)) if match else {}
    except (ModelGatewayExecutionError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=502, detail=f"主键推荐模型调用失败：{exc}") from exc
    # 事实校验：只保留"输入里真的有的字段"，且字段组合必须能落在**同一个来源表**上
    allowed: dict[str, dict[str, set[str]]] = {}
    labels: dict[str, str] = {}
    for item in objects:
        key = str(item.get("object_key"))
        labels[key] = str(item.get("name_zh") or item.get("name_en") or key)
        per_table: dict[str, set[str]] = {}
        for candidate in item.get("candidates") or []:
            if not isinstance(candidate, dict):
                continue
            table = str(candidate.get("table_name") or "")
            field_name = str(candidate.get("field_name") or "")
            if not field_name:
                continue
            per_table.setdefault(table, set()).add(field_name)
        allowed[key] = per_table
    results = []
    for raw in parsed.get("objects") or []:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("object_key") or "")
        if key not in allowed:
            continue
        confidence = raw.get("confidence")
        try:
            confidence = float(confidence)
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < 0.4:
            continue
        fields = [str(name) for name in (raw.get("fields") or []) if str(name).strip()]
        # 字段必须来自同一张表（跨表拼主键在画布上落不了地）
        table_hit = ""
        for table, names in allowed[key].items():
            if fields and all(name in names for name in fields):
                table_hit = table
                break
        if not table_hit:
            continue
        results.append({
            "object_key": key,
            "title": labels.get(key, key),
            "table_name": table_hit,
            "fields": fields,
            "confidence": round(confidence, 2),
            "reason": str(raw.get("reason") or "").strip(),
        })
    return BaseResponse.ok(
        message=f"已给出 {len(results)} 个对象的主键候选",
        data={"objects": results, "checked_object_count": len(objects)},
    )


@router.post("/field/modeling-advice")
async def generate_field_modeling_advice(
    request: FieldModelingAdviceRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from services.field_modeling_advice import (
        prepare_field_modeling_advice_generation,
        run_field_modeling_advice_generation,
    )

    await verify_project_access(request.project_id, current_user, db)
    try:
        data, job = await prepare_field_modeling_advice_generation(
            db,
            project_id=request.project_id,
            datasource_id=request.datasource_id,
            schema_name=request.schema_name,
            table_name=request.table_name.strip(),
            field_name=request.field_name.strip(),
            force=request.force,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if job is not None:
        background_tasks.add_task(run_field_modeling_advice_generation, job)
    return BaseResponse.ok(message="字段处理建议已更新", data=data)


@router.get("/field/modeling-advice")
async def get_field_modeling_advice_status(
    project_id: int = Query(..., ge=1),
    datasource_id: int = Query(..., ge=1),
    table_name: str = Query(..., min_length=1, max_length=200),
    field_name: str = Query(..., min_length=1, max_length=255),
    schema_name: str | None = Query(default=None, max_length=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from services.field_modeling_advice import get_field_modeling_advice

    await verify_project_access(project_id, current_user, db)
    data = await get_field_modeling_advice(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
        schema_name=schema_name,
        table_name=table_name.strip(),
        field_name=field_name.strip(),
    )
    if data is None:
        data = {"status": "not_generated", "cache_hit": False}
    return BaseResponse.ok(message="字段处理建议状态已获取", data=data)


@router.post("/data-sync/llm-structuring")
async def invoke_data_sync_llm_structuring(
    request: DataSyncLLMStructuringRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    return await _invoke_data_sync_llm_structuring(request, db)


async def _invoke_data_sync_llm_structuring(
    request: DataSyncLLMStructuringRequest,
    db: AsyncSession,
) -> BaseResponse:
    contract = request.prompt_payload.get('output_contract')
    group = None
    if isinstance(contract, dict) and contract.get('contract') == 'joint-extraction/v1':
        from services.joint_instance_extraction import model_evidence_group, model_group_view, validate_model_group

        group = model_evidence_group(request.prompt_payload.get('input') or {})
        prompt = str(load_builtin_prompt('mapping_rule_design.joint_extraction')['system_prompt'])
    else:
        prompt = _load_skill_prompt("llm_structuring_sample_validation.md", skill_key="mapping_rule_design")
    metadata = {
        "scene": "data_sync_llm_structuring",
        "project_id": request.project_id,
        **dict(request.metadata or {}),
    }
    last_error: ValueError | None = None
    response = None
    for attempt in range(1, 3):
        prompt_payload = dict(request.prompt_payload or {})
        if group is not None:
            prompt_payload['input'] = model_group_view(group, contract)
        if last_error is not None:
            prompt_payload["retry_context"] = {
                "attempt": attempt,
                "max_attempts": 2,
                "previous_error": str(last_error),
                "required_output": '只返回 {"value":{},"evidence":{}} 这个 JSON 对象',
            }
        try:
            response = await ModelGateway(db).invoke_text(
                system_prompt=prompt,
                user_prompt=json.dumps(prompt_payload, ensure_ascii=False, default=str),
                max_tokens=request.max_tokens,
                temperature=request.temperature,
                metadata={**metadata, "attempt": attempt},
                response_format={"type": "json_object"},
            )
        except ModelGatewayExecutionError as exc:
            logger.warning(
                "data sync llm structuring model call failed attempt=%s provider=%s model=%s: %s",
                attempt,
                exc.provider,
                exc.model,
                str(exc),
            )
            raise HTTPException(
                status_code=503,
                detail=str(exc),
                headers={"Retry-After": "5"},
            ) from exc
        try:
            structured_result = _parse_data_sync_llm_structuring_payload(response.content)
            if group is not None:
                validate_model_group(structured_result['value'], group, contract)
            break
        except ValueError as exc:
            last_error = exc
    else:
        snippet = re.sub(r"\s+", " ", str(getattr(response, "content", "") or "")).strip()[:240]
        logger.warning(
            "data sync llm structuring returned unparsable content: %s",
            snippet,
        )
        detail = str(last_error or "模型返回不是合法 JSON 对象")
        if snippet:
            detail = f"{detail}；模型输出片段：{snippet}"
        raise HTTPException(status_code=502, detail=detail) from last_error
    raw = getattr(response, "raw", None)
    return BaseResponse.ok(
        message="数据同步结构化抽取已完成",
        data={
            "content": response.content,
            "structured_result": structured_result,
            "usage": _as_plain_dict(getattr(raw, "usage", None)),
            "model_audit": _model_audit_from_gateway_raw(raw),
        },
    )


@router.post("/internal/data-sync/llm-structuring")
async def invoke_data_sync_llm_structuring_internal(
    request: DataSyncLLMStructuringRequest,
    x_data_sync_token: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
):
    expected_token = str(getattr(settings, "DATA_SYNC_INTERNAL_TOKEN", "") or "")
    if not expected_token:
        raise HTTPException(status_code=503, detail="DATA_SYNC_INTERNAL_TOKEN 未配置")
    if not hmac.compare_digest(str(x_data_sync_token or ""), expected_token):
        raise HTTPException(status_code=403, detail="DATA_SYNC_INTERNAL_TOKEN 不一致")
    return await _invoke_data_sync_llm_structuring(request, db)
