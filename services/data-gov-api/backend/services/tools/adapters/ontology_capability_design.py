"""Harness adapters for the separate ontology capability design stage.

The adapters deliberately keep the LLM boundary in the existing durable
capability-draft job.  They only resolve project facts, submit/read jobs,
perform deterministic candidate validation, and save an explicitly confirmed
draft through the ontology repository.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from langgraph.errors import GraphBubbleUp
from langgraph.types import interrupt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    OntologyAction,
    OntologyAttribute,
    OntologyEntity,
    OntologyFunction,
    OntologyModel,
    User,
)
from app.services.authz.project_access import verify_project_access
from app.api.ontology._common import (
    _ensure_draft_or_downgrade,
    _ensure_global_ontology_edit,
)
from services.ontology_capability_contract import (
    OntologyCapabilityContractError,
    validate_function_execution_contract,
    validate_capability_contract,
)
from services.ontology_capability_anchor import (
    CapabilityAnchorError,
    normalize_capability_anchor,
    normalize_capability_evidence,
    validate_capability_anchor_for_release,
)
from services.ontology_capability_draft_jobs import (
    capability_draft_job_scope_statement,
    create_capability_draft_job,
    get_capability_draft_job_payload,
    submit_capability_draft_job,
)
from services.ontology_capability_draft_generation import (
    sanitize_capability_candidate_for_draft_save,
    sanitize_current_draft_for_generation,
)
from services.ontology_function_version_service import (
    OntologyFunctionVersionError,
    latest_revision,
)
from services.ontology_repository import (
    OntologyRepository,
    validate_action_activation,
)
from services.tools.tool_result import build_tool_result
from services.ai_runtime.user_input_contract import (
    AskContractError,
    build_user_input_request,
    normalize_ask_answer,
)


_ACTIVE_STATUSES = {"active", "published", "ready"}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _is_primary_key(attribute: OntologyAttribute) -> bool:
    """Read identity semantics from the structured attribute fact source."""

    source_refs = getattr(attribute, "source_field_refs", None)
    return bool(
        isinstance(source_refs, Mapping)
        and isinstance(source_refs.get("identity_rule"), Mapping)
        and source_refs["identity_rule"]
    )


def _project_id(payload: Mapping[str, Any]) -> int:
    try:
        value = int(payload.get("project_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("本体能力设计 Tool 缺少有效 project_id") from exc
    if value <= 0:
        raise ValueError("本体能力设计 Tool 缺少有效 project_id")
    return value


def _ontology_id(payload: Mapping[str, Any]) -> int:
    try:
        value = int(payload.get("ontology_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("本体能力设计 Tool 缺少有效 ontology_id") from exc
    if value <= 0:
        raise ValueError("本体能力设计 Tool 缺少有效 ontology_id")
    return value


def _user_id(payload: Mapping[str, Any]) -> int:
    try:
        value = int(payload.get("current_user_id") or payload.get("user_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("本体能力设计 Tool 缺少当前用户") from exc
    if value <= 0:
        raise ValueError("本体能力设计 Tool 缺少当前用户")
    return value


async def _scope(
    db: AsyncSession,
    payload: Mapping[str, Any],
    *,
    require_edit: bool = False,
) -> tuple[User, OntologyModel, OntologyEntity]:
    project_id = _project_id(payload)
    ontology_id = _ontology_id(payload)
    user = await db.scalar(select(User).where(User.id == _user_id(payload)))
    if user is None:
        raise ValueError("当前用户不存在")
    await verify_project_access(project_id, user, db)
    ontology = await db.scalar(
        select(OntologyModel).where(
            OntologyModel.id == ontology_id,
            OntologyModel.project_id == project_id,
        )
    )
    if ontology is None:
        raise ValueError("本体不存在或不属于当前项目")
    if require_edit:
        await _ensure_global_ontology_edit(db, user, project_id)
    object_key = _text(payload.get("object_key") or payload.get("class_name"))
    if not object_key:
        raise ValueError("本体能力设计 Tool 缺少 object_key")
    entity = await db.scalar(
        select(OntologyEntity).where(
            OntologyEntity.project_id == project_id,
            OntologyEntity.ontology_id == ontology_id,
            (OntologyEntity.entity_key == object_key)
            | (OntologyEntity.name_en == object_key)
            | (OntologyEntity.name_zh == object_key),
        )
    )
    if entity is None:
        raise ValueError(f"未找到本体对象：{object_key}")
    return user, ontology, entity


async def _attributes(db: AsyncSession, entity: OntologyEntity) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(OntologyAttribute)
            .where(OntologyAttribute.entity_id == entity.id)
            .order_by(OntologyAttribute.id)
        )
    ).scalars().all()
    return [
        {
            "attr_key": _text(row.attr_key),
            "name_zh": _text(row.name_zh),
            "name_en": _text(row.name_en),
            "description": _text(row.description),
            "is_primary_key": _is_primary_key(row),
            "data_type": _text(row.data_type),
        }
        for row in rows
    ]


def _issue(code: str, message: str, *, field: str = "", severity: str = "error") -> dict[str, str]:
    return {
        "code": code,
        "message": message,
        "severity": severity,
        **({"field": field} if field else {}),
    }


def _copy_mapping(value: Any) -> dict[str, Any]:
    return copy.deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _copy_list(value: Any) -> list[Any]:
    return copy.deepcopy(value) if isinstance(value, list) else []


async def _load_existing_capability(
    db: AsyncSession,
    *,
    kind: str,
    project_id: int,
    ontology_id: int,
    entity_id: int,
    capability_key: str,
) -> OntologyAction | OntologyFunction | None:
    """Load the server-owned declaration before saving an AI edit draft."""

    if kind == "action":
        return await db.scalar(
            select(OntologyAction).where(
                OntologyAction.project_id == int(project_id),
                OntologyAction.ontology_id == int(ontology_id),
                OntologyAction.entity_id == int(entity_id),
                OntologyAction.action_key == str(capability_key),
            ).with_for_update()
        )
    return await db.scalar(
        select(OntologyFunction).where(
            OntologyFunction.project_id == int(project_id),
            OntologyFunction.ontology_id == int(ontology_id),
            OntologyFunction.entity_id == int(entity_id),
            OntologyFunction.function_key == str(capability_key),
        ).with_for_update()
    )


def _merge_edit_candidate_with_existing_governance(
    candidate: Mapping[str, Any],
    *,
    existing: OntologyAction | OntologyFunction,
    kind: str,
) -> dict[str, Any]:
    """Keep execution, authorization and verification under deterministic control.

    A capability-design candidate can improve business intent, schemas and
    effects, but it cannot silently rewrite an already configured provider,
    permissions, implementation reference, runtime feedback, or Function
    execution mode.  Those values have dedicated configuration and versioning
    paths outside this AI draft save operation.
    """

    result = copy.deepcopy(dict(candidate))
    key_field = "action_key" if kind == "action" else "function_key"
    result[key_field] = _text(getattr(existing, key_field, ""))
    result["permission_policy"] = _copy_mapping(
        getattr(existing, "permission_policy", None)
    )
    result["execution_binding"] = _copy_mapping(
        getattr(existing, "execution_binding", None)
    )
    result["runtime_feedback"] = _copy_mapping(
        getattr(existing, "runtime_feedback", None)
    )

    existing_anchor = _copy_mapping(getattr(existing, "capability_anchor", None))
    proposed_anchor = _copy_mapping(result.get("capability_anchor"))
    merged_anchor = copy.deepcopy(existing_anchor)
    for field in ("intent_refs", "semantic_refs", "evidence_refs", "origin"):
        proposed = proposed_anchor.get(field)
        if proposed not in (None, "", [], {}):
            merged_anchor[field] = copy.deepcopy(proposed)
    if existing_anchor.get("implementation_ref"):
        merged_anchor["implementation_ref"] = copy.deepcopy(
            existing_anchor["implementation_ref"]
        )
    else:
        merged_anchor.pop("implementation_ref", None)
    # Verification is a deterministic test/release outcome, never an AI edit.
    if existing_anchor.get("verification"):
        merged_anchor["verification"] = copy.deepcopy(existing_anchor["verification"])
    result["capability_anchor"] = merged_anchor

    proposed_evidence = result.get("capability_evidence")
    if not proposed_evidence:
        result["capability_evidence"] = _copy_list(
            getattr(existing, "capability_evidence", None)
        )

    if kind == "function":
        result["purity"] = _text(getattr(existing, "purity", "pure")) or "pure"
        result["data_scope"] = _copy_mapping(getattr(existing, "data_scope", None))
        result["execution_mode"] = _text(
            getattr(existing, "execution_mode", "")
        )
    return result


def _validate_candidate(
    capability: Mapping[str, Any],
    *,
    kind: str,
    attributes: list[Mapping[str, Any]],
    require_publishable: bool = False,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    normalized_kind = _text(kind).lower()
    issues: list[dict[str, str]] = []
    candidate = dict(capability or {})
    try:
        normalized = validate_capability_contract(normalized_kind, candidate)
    except (OntologyCapabilityContractError, ValueError) as exc:
        return candidate, [_issue("contract_invalid", str(exc))]

    known = {
        _text(item.get("attr_key")): bool(item.get("is_primary_key"))
        for item in attributes
        if _text(item.get("attr_key"))
    }
    if normalized_kind == "action":
        for index, effect in enumerate(normalized.get("effects") or []):
            path = _text(effect.get("path"))
            root = path.split(".", 1)[0]
            if not root:
                issues.append(_issue("effect_target_missing", "Action 效果必须指向对象属性", field=f"effects[{index}].path"))
            elif root not in known:
                issues.append(_issue("effect_target_unknown", f"Action 效果引用了不存在的对象属性：{root}", field=f"effects[{index}].path"))
            elif known[root]:
                issues.append(_issue("effect_target_primary_key", f"Action 效果不能修改主键属性：{root}", field=f"effects[{index}].path"))
        try:
            validate_action_activation(normalized.get("status"), normalized.get("execution_binding"))
        except ValueError as exc:
            issues.append(_issue("action_binding_invalid", str(exc), field="execution_binding"))
    else:
        try:
            normalized = validate_function_execution_contract(
                normalized,
                enforce_activation=require_publishable,
            )
        except (OntologyCapabilityContractError, ValueError) as exc:
            issues.append(_issue("function_execution_invalid", str(exc), field="execution_binding"))

    anchor = normalized.get("capability_anchor") or {}
    evidence = normalized.get("capability_evidence") or []
    try:
        normalized_anchor = normalize_capability_anchor(anchor, kind=normalized_kind)
        normalized_evidence = normalize_capability_evidence(evidence)
        normalized["capability_anchor"] = normalized_anchor
        normalized["capability_evidence"] = normalized_evidence
        if require_publishable:
            validate_capability_anchor_for_release(
                normalized_anchor,
                kind=normalized_kind,
                evidence=normalized_evidence,
                implementation_ref=normalized_anchor.get("implementation_ref"),
                execution_mode=normalized.get("execution_mode"),
                execution_binding=normalized.get("execution_binding"),
            )
    except CapabilityAnchorError as exc:
        issues.append(_issue("anchor_invalid", str(exc), field="capability_anchor"))

    if require_publishable and _text(normalized.get("status")).lower() not in _ACTIVE_STATUSES:
        issues.append(_issue("status_not_publishable", "候选状态不是可发布状态", field="status"))
    return normalized, issues


async def adapter_draft_ontology_capability(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    _user, _ontology, entity = await _scope(
        db,
        payload,
        require_edit=True,
    )
    kind = _text(payload.get("capability_kind")).lower()
    if kind not in {"action", "function"}:
        return {"error": "capability_kind 只支持 action 或 function"}, "invalid_params", False
    instructions = _text(payload.get("instructions"))
    if not instructions:
        return {"error": "请先说明要设计的业务能力"}, "missing_params", False
    try:
        revision = await latest_revision(
            db,
            project_id=_project_id(payload),
            ontology_id=_ontology_id(payload),
        )
    except OntologyFunctionVersionError:
        # Capability design may start before the first immutable semantic
        # revision exists.  The draft job remains explicitly unpublishable
        # until a revision is available and the normal release gates pass.
        revision = None
    job = await create_capability_draft_job(
        db,
        project_id=_project_id(payload),
        ontology_id=_ontology_id(payload),
        entity_id=int(entity.id),
        ontology_revision_id=getattr(revision, "id", None),
        capability_kind=kind,
        capability_key=_text((payload.get("current_draft") or {}).get(
            "action_key" if kind == "action" else "function_key"
        )),
        request_snapshot={
            "capability_kind": kind,
            "instructions": instructions,
            "mode": _text(payload.get("mode") or "create") or "create",
            "current_draft": sanitize_current_draft_for_generation(
                payload.get("current_draft")
            ),
        },
        created_by=_user_id(payload),
    )
    await db.commit()
    dispatch = submit_capability_draft_job(job)
    job.celery_task_id = dispatch.get("task_id")
    await db.commit()
    return build_tool_result(
        status="completed",
        summary="本体能力候选生成任务已提交，等待读取结果",
        data={**get_capability_draft_job_payload(job), "dispatch": dispatch},
        display={"title": "生成本体能力候选", "presentation_kind": "ontology_capability_design"},
    ), "completed", True


async def adapter_read_ontology_capability_draft(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    _user, _ontology, entity = await _scope(db, payload)
    job = await db.scalar(
        capability_draft_job_scope_statement(
            job_id=_text(payload.get("job_id")),
            project_id=_project_id(payload),
            ontology_id=_ontology_id(payload),
            entity_id=int(entity.id),
            created_by=_user_id(payload),
        )
    )
    if job is None:
        return {"error": "本体能力候选任务不存在或不属于当前用户"}, "not_found", False
    data = get_capability_draft_job_payload(job)
    return build_tool_result(
        status="completed",
        summary="已读取本体能力候选任务",
        data=data,
        display={"title": "读取本体能力候选", "presentation_kind": "ontology_capability_design"},
    ), "completed", True


async def adapter_validate_ontology_capability(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    _user, _ontology, entity = await _scope(db, payload)
    kind = _text(payload.get("capability_kind")).lower()
    if kind not in {"action", "function"}:
        return {"error": "capability_kind 只支持 action 或 function"}, "invalid_params", False
    attributes = await _attributes(db, entity)
    candidate, issues = _validate_candidate(
        payload.get("capability") if isinstance(payload.get("capability"), Mapping) else {},
        kind=kind,
        attributes=attributes,
        require_publishable=False,
    )
    publish_candidate, publish_issues = _validate_candidate(
        candidate,
        kind=kind,
        attributes=attributes,
        require_publishable=True,
    )
    blocking = [item for item in issues if item.get("severity") == "error"]
    publish_blocking = [
        item for item in publish_issues if item.get("severity") == "error"
    ]
    valid = not blocking
    publishable = valid and not publish_blocking
    try:
        await latest_revision(
            db,
            project_id=_project_id(payload),
            ontology_id=_ontology_id(payload),
        )
    except OntologyFunctionVersionError as exc:
        publish_issues.append(
            _issue(
                "ontology_revision_missing",
                str(exc),
                field="ontology_revision_id",
            )
        )
        publishable = False
    return build_tool_result(
        status="completed",
        summary="本体能力候选校验通过" if valid else f"本体能力候选有 {len(blocking)} 个问题",
        data={
            "valid": valid,
            "publishable": publishable,
            "issues": issues,
            "publish_issues": publish_issues,
            "candidate": candidate,
            "publish_candidate": publish_candidate,
            "object": {"entity_key": entity.entity_key, "name_zh": entity.name_zh},
        },
        display={"title": "校验本体能力候选", "presentation_kind": "ontology_capability_design"},
    ), "completed", True


async def adapter_save_ontology_capability_draft(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    _user, ontology, entity = await _scope(
        db,
        payload,
        require_edit=True,
    )
    kind = _text(payload.get("capability_kind")).lower()
    if kind not in {"action", "function"}:
        return {"error": "capability_kind 只支持 action 或 function"}, "invalid_params", False
    raw_candidate = sanitize_capability_candidate_for_draft_save(
        payload.get("capability")
    )
    # This Tool owns the draft-save boundary. Never let an AI or stale form
    # status request activate a capability as part of a draft save.
    raw_candidate["status"] = "draft"
    candidate, issues = _validate_candidate(
        raw_candidate,
        kind=kind,
        attributes=await _attributes(db, entity),
        require_publishable=False,
    )
    if any(item.get("severity") == "error" for item in issues):
        return build_tool_result(
            status="completed",
            summary="候选未通过系统校验，未保存",
            data={"saved": False, "issues": issues, "candidate": candidate},
            display={"title": "能力草稿未保存", "presentation_kind": "ontology_capability_design"},
        ), "completed", True

    request = build_user_input_request(
        questions=[{
            "id": "confirm",
            "header": "确认保存能力草稿",
            "question": "是否将这份 Action / Function 候选保存到当前本体对象？它仍会保持草稿状态，不会发布或执行。",
            "input_kind": "single_choice",
            "options": [
                {"value": "yes", "label": "确认保存"},
                {"value": "no", "label": "暂不保存"},
            ],
            "required": True,
        }],
        ask_request_id=_text(payload.get("ask_request_id") or payload.get("request_id")) or None,
        blocking=True,
    )
    try:
        answer = normalize_ask_answer(interrupt(request), request["questions"])
    except GraphBubbleUp:
        raise
    except AskContractError as exc:
        return {"error": str(exc)}, "invalid_params", False
    selected = (answer.get("answers") or [{}])[0].get("selected") or []
    if selected != ["yes"]:
        return build_tool_result(
            status="completed",
            summary="用户暂不保存本体能力草稿",
            data={"saved": False, "confirmed": False},
            display={"title": "暂不保存本体能力草稿", "presentation_kind": "ontology_capability_design"},
        ), "completed", True

    # A published ontology only becomes editable once the user has confirmed
    # this validated draft. Candidate generation and a declined save stay
    # read-only with respect to the ontology lifecycle.
    _ensure_draft_or_downgrade(ontology)
    candidate["status"] = "draft"
    repo = OntologyRepository(db)
    key = _text(payload.get("capability_key")) or _text(
        candidate.get("action_key" if kind == "action" else "function_key")
    )
    if not key:
        return {"error": "能力草稿缺少技术标识"}, "invalid_params", False
    mode = _text(payload.get("mode") or "create")
    if mode == "edit":
        existing = await _load_existing_capability(
            db,
            kind=kind,
            project_id=_project_id(payload),
            ontology_id=_ontology_id(payload),
            entity_id=int(entity.id),
            capability_key=key,
        )
        if existing is None:
            return {"error": "待更新的本体能力不存在"}, "not_found", False
        candidate = _merge_edit_candidate_with_existing_governance(
            candidate,
            existing=existing,
            kind=kind,
        )
        candidate, issues = _validate_candidate(
            candidate,
            kind=kind,
            attributes=await _attributes(db, entity),
            require_publishable=False,
        )
        if any(item.get("severity") == "error" for item in issues):
            return build_tool_result(
                status="completed",
                summary="候选合并现有治理配置后未通过校验，未保存",
                data={"saved": False, "issues": issues, "candidate": candidate},
                display={"title": "能力草稿未保存", "presentation_kind": "ontology_capability_design"},
            ), "completed", True
    if kind == "action":
        if mode == "edit":
            saved = await repo.update_action(
                project_id=_project_id(payload), ontology_id=_ontology_id(payload), entity_id=int(entity.id),
                action_key=key, payload=candidate, updated_by=_user.id,
            )
        else:
            saved = await repo.create_action(
                project_id=_project_id(payload), ontology_id=_ontology_id(payload), entity_id=int(entity.id),
                payload=candidate, created_by=_user.id,
            )
    else:
        if mode == "edit":
            saved = await repo.update_function(
                project_id=_project_id(payload), ontology_id=_ontology_id(payload), entity_id=int(entity.id),
                function_key=key, payload=candidate, updated_by=_user.id,
            )
        else:
            saved = await repo.create_function(
                project_id=_project_id(payload), ontology_id=_ontology_id(payload), entity_id=int(entity.id),
                payload=candidate, created_by=_user.id,
            )
    if saved is None:
        return {"error": "待更新的本体能力不存在"}, "not_found", False
    await db.commit()
    return build_tool_result(
        status="completed",
        summary=f"{kind.upper()} 能力草稿已保存",
        data={"saved": True, "confirmed": True, "kind": kind, "capability": saved, "ontology_id": ontology.id},
        display={"title": "保存本体能力草稿", "presentation_kind": "ontology_capability_design"},
    ), "completed", True


__all__ = [
    "adapter_draft_ontology_capability",
    "adapter_read_ontology_capability_draft",
    "adapter_validate_ontology_capability",
    "adapter_save_ontology_capability_draft",
]
