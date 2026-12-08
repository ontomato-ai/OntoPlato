"""本体建模共享辅助函数"""
import copy
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_, select

from app.time_utils import utc_now_iso
from app.models import User, OntologyModel, Domain, OntologyDomain
from app.exceptions import NotFoundException, ForbiddenException
from app.services.authz.authorization_service import AuthorizationService
from app.services.authz.project_access import verify_project_access
from services.object_storage import object_storage_service

async def _get_ontology_or_404(
    db: AsyncSession,
    project_id: int,
    ontology_id: int,
) -> OntologyModel:
    """查询指定项目下的本体模型。"""
    result = await db.execute(
        select(OntologyModel).where(
            OntologyModel.id == ontology_id,
            OntologyModel.project_id == project_id,
        )
    )
    ontology = result.scalar_one_or_none()
    if not ontology:
        raise NotFoundException("OntologyModel", ontology_id)
    return ontology


async def finalize_ontology_write(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    relationship_keys: Optional[list] = None,
    entity_keys: Optional[list] = None,
) -> Optional[Dict[str, Any]]:
    """手工写入后的确定性补全、编译、定向样例试跑与身份校验。

    关系样本校验由仓储在提交后统一调度，页面与 Harness 共用。
    """
    from services.tools.adapters.ontology import (
        _auto_validate_after_write,
        _deterministic_model_completion_after_write,
    )

    if not project_id or not ontology_id or not callable(getattr(db, "execute", None)):
        return None
    summary: Dict[str, Any] = {}
    try:
        completion = await _deterministic_model_completion_after_write(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            relationship_keys=list(relationship_keys or []) or None,
            run_compile=(not relationship_keys or bool(entity_keys)),
        )
        if completion:
            summary["deterministic_completion"] = completion
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).warning(
            "post-write ontology completion failed: project=%s ontology=%s",
            project_id,
            ontology_id,
            exc_info=True,
        )
    try:
        if entity_keys:
            identity_validation = await _auto_validate_after_write(
                db,
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                conversation=None,
                session_id="api_manual_write",
                kind="identity",
                target_keys=list(entity_keys),
            )
            if identity_validation:
                summary["identity_validation"] = identity_validation
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).warning(
            "post-write ontology validation failed: project=%s ontology=%s",
            project_id,
            ontology_id,
            exc_info=True,
        )
    return summary or None


async def _has_project_permission(
    db: AsyncSession,
    user: User,
    project_id: int,
    permission_code: str,
) -> bool:
    """判断是否命中项目级权限。"""
    authz = AuthorizationService(db)
    try:
        return await authz.has_permission(
            user=user,
            permission_code=permission_code,
            scope_type="project",
            scope_id=project_id,
        )
    except ForbiddenException:
        return False


async def _ensure_global_ontology_edit(
    db: AsyncSession,
    user: User,
    project_id: int,
) -> None:
    """整包本体编辑仍要求项目级权限。"""
    if user.is_superuser:
        return
    allowed = await _has_project_permission(db, user, project_id, "ontology.model.edit")
    if not allowed:
        raise ForbiddenException("缺少项目权限: ontology.model.edit")


def _ensure_draft_or_downgrade(ontology: OntologyModel) -> None:
    """确保本体处于可编辑状态。已发布的本体自动降级为草稿。"""
    if ontology.status == "draft":
        return
    if ontology.status in ("published", "approved"):
        # 自动降级为草稿，允许继续编辑
        ontology.status = "draft"
        return
    raise ForbiddenException("当前本体状态不允许编辑，请联系管理员")


async def _resolve_project_domain(
    db: AsyncSession,
    project_id: int,
    domain_identifier: Optional[str],
) -> Domain | None:
    """按域编码/名称/数字 ID 映射项目域。"""
    if not domain_identifier:
        return None

    stmt = select(Domain).where(
        Domain.project_id == project_id,
        or_(Domain.code == domain_identifier, Domain.name == domain_identifier),
    )
    if str(domain_identifier).isdigit():
        stmt = select(Domain).where(
            Domain.project_id == project_id,
            or_(
                Domain.id == int(domain_identifier),
                Domain.code == domain_identifier,
                Domain.name == domain_identifier,
            ),
        )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def _ensure_domain_permission(
    db: AsyncSession,
    user: User,
    domain_id: int,
    permission_code: str,
) -> None:
    """校验域权限。"""
    authz = AuthorizationService(db)
    allowed = await authz.has_permission(
        user=user,
        permission_code=permission_code,
        scope_type="domain",
        scope_id=domain_id,
    )
    if not allowed:
        raise ForbiddenException(f"缺少域权限: {permission_code}")


async def _ensure_domain_edit_for_identifier(
    db: AsyncSession,
    user: User,
    project_id: int,
    domain_identifier: Optional[str],
) -> None:
    """按类绑定的域归属校验编辑权限。"""
    if user.is_superuser or await _has_project_permission(db, user, project_id, "ontology.model.edit"):
        return
    domain = await _resolve_project_domain(db, project_id, domain_identifier)
    if domain is None:
        raise ForbiddenException("当前对象未绑定有效项目域，需项目级本体编辑权限")
    await _ensure_domain_permission(db, user, domain.id, "domain.edit")


async def _extract_bound_project_domain_ids(
    db: AsyncSession,
    project_id: int,
    ontology: OntologyModel,
) -> list[int]:
    """从结构化本体业务域提取已绑定的项目域 ID。"""
    result = await db.execute(
        select(OntologyDomain.id).where(
            OntologyDomain.project_id == project_id,
            OntologyDomain.ontology_id == ontology.id,
        )
    )
    return [int(item) for item in result.scalars().all()]


async def _ensure_ontology_publish_access(
    db: AsyncSession,
    user: User,
    project_id: int,
    ontology: OntologyModel,
) -> None:
    """本体发布允许项目级本体编辑兜底，否则要求命中全部相关域的发布权限。"""
    if user.is_superuser or await _has_project_permission(db, user, project_id, "ontology.model.edit"):
        return

    domain_ids = await _extract_bound_project_domain_ids(db, project_id, ontology)
    if not domain_ids:
        raise ForbiddenException("当前本体未绑定项目域，需项目级本体编辑权限")

    for domain_id in domain_ids:
        await _ensure_domain_permission(db, user, domain_id, "domain.publish")


def _canonicalize_ontology_attribute_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    """将属性结构规范化为正式 attributes 口径。"""
    payload = dict(item or {})
    payload["name"] = payload.get("name") or payload.get("field_name") or payload.get("attribute_name") or ""
    payload["alias"] = payload.get("alias") or payload.get("label") or payload.get("display_name")
    payload["type"] = payload.get("type") or payload.get("data_type") or "string"
    return payload


def _canonicalize_ontology_class_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    """将对象结构规范化为正式 classes 口径。"""
    payload = dict(item or {})
    payload["class_name"] = payload.get("class_name") or payload.get("name") or ""
    payload["class_alias"] = payload.get("class_alias") or payload.get("label") or payload.get("alias") or payload.get("class_name")
    payload["attributes"] = [
        _canonicalize_ontology_attribute_payload(attr)
        for attr in (payload.get("attributes") or payload.get("properties") or payload.get("attrs") or [])
        if isinstance(attr, dict)
    ]
    payload.pop("properties", None)
    payload.pop("attrs", None)
    return payload


def _canonicalize_ontology_relationship_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    """将关系结构规范化为正式 relationships 口径。"""
    payload = dict(item or {})
    payload["edge_name"] = (
        payload.get("edge_name")
        or payload.get("relation_name")
        or payload.get("name")
        or payload.get("predicate")
        or ""
    )
    payload["edge_alias"] = _concise_relation_alias(
        payload.get("edge_alias")
        or payload.get("relation_alias")
        or payload.get("showName")
        or payload.get("display_name")
        or payload.get("label")
    ) or payload.get("edge_name")
    if payload.get("source_object") and not payload.get("from_class"):
        payload["from_class"] = payload.get("source_object")
    if payload.get("target_object") and not payload.get("to_class"):
        payload["to_class"] = payload.get("target_object")
    if payload.get("source_class") and not payload.get("from_class"):
        payload["from_class"] = payload.get("source_class")
    if payload.get("target_class") and not payload.get("to_class"):
        payload["to_class"] = payload.get("target_class")
    return payload


def _canonicalize_ontology_domain_payload(item: Dict[str, Any]) -> Dict[str, Any]:
    """将域结构规范化为正式 domains 口径。"""
    payload = dict(item or {})
    payload["name"] = (
        payload.get("name")
        or payload.get("domain_name")
        or payload.get("label")
        or payload.get("title")
        or ""
    )
    payload["color"] = payload.get("color") or "#6366f1"
    payload.pop("domain_name", None)
    return payload


def _canonicalize_ontology_model_json(model_json: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """统一正式本体 JSON 命名，防止旧字段继续扩散到下游。"""
    payload = copy.deepcopy(model_json or {})
    payload["classes"] = [
        _canonicalize_ontology_class_payload(item)
        for item in (payload.get("classes") or [])
        if isinstance(item, dict)
    ]
    raw_relationships = payload.get("relationships")
    if raw_relationships is None:
        raw_relationships = payload.get("relations") or []
    payload["relationships"] = [
        _canonicalize_ontology_relationship_payload(item)
        for item in raw_relationships
        if isinstance(item, dict)
    ]
    payload["domains"] = [
        _canonicalize_ontology_domain_payload(item)
        for item in (payload.get("domains") or [])
        if isinstance(item, dict)
    ]
    payload.pop("relations", None)
    return payload


def _build_relationship_mapping_payload(model_json: Dict[str, Any]) -> Dict[str, Any]:
    """从正式本体模型提取关系映射产物。"""
    relationships = []
    for item in (model_json.get("relationships") or []):
        relationships.append({
            "edge_name": item.get("edge_name"),
            "edge_alias": _concise_relation_alias(item.get("edge_alias") or item.get("relation_alias") or item.get("showName")) or item.get("edge_name"),
            "from_class": item.get("from_class"),
            "to_class": item.get("to_class"),
            "source_table": item.get("source_table"),
            "source_tables": item.get("source_tables") or [],
            "join_keys": item.get("join_keys") or [],
            "lineage": item.get("lineage") or {},
        })
    return {
        "contract_name": "relationship_mapping_v1",
        "relationship_count": len(relationships),
        "relationships": relationships,
    }


def _concise_relation_alias(value: Any) -> str:
    """关系中文语义名必须是短谓语，不能用描述、理由等长文本兜底。"""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 20:
        return ""
    if any(mark in text for mark in ("。", "，", "；", "\n", "：", ":")):
        return ""
    return text


def _build_ontology_release_markdown(
    ontology: OntologyModel,
    publish_gate: Dict[str, Any],
    stats: Dict[str, Any],
) -> str:
    """生成本体发布摘要 markdown。"""
    lines = [
        f"# Ontology Release Package: {ontology.namespace or 'ontology'}",
        "",
        f"- Ontology ID: {ontology.id}",
        f"- Version: {ontology.version or 'v1'}",
        f"- Status: {ontology.status}",
        f"- Publish Score: {publish_gate.get('score', 0)}",
        f"- Class Count: {stats.get('class_count', 0)}",
        f"- Attribute Count: {stats.get('attribute_count', 0)}",
        f"- Relationship Count: {stats.get('relationship_count', 0)}",
        "",
        "## Blocking Issues",
    ]
    blocking_issues = publish_gate.get("blocking_issues") or []
    if blocking_issues:
        lines.extend([f"- {item.get('message', 'unknown issue')}" for item in blocking_issues])
    else:
        lines.append("- none")
    lines.extend(["", "## Warnings"])
    warnings = publish_gate.get("warnings") or []
    if warnings:
        lines.extend([f"- {item.get('message', 'warning')}" if isinstance(item, dict) else f"- {item}" for item in warnings])
    else:
        lines.append("- none")
    return "\n".join(lines)


async def _materialize_ontology_release_package(
    ontology: OntologyModel,
    current_user: User,
    publish_gate: Dict[str, Any],
    model_json: Dict[str, Any],
) -> Dict[str, Any]:
    """将正式本体发布产物写入对象存储，并返回发布包元数据。"""
    metadata = dict(model_json.get("metadata") or {})
    stats = _collect_ontology_model_stats(model_json)
    published_at = utc_now_iso()
    relationship_mapping = _build_relationship_mapping_payload(model_json)
    validation_report = {
        "contract_name": "validation_report_v1",
        "ontology_id": ontology.id,
        "version": ontology.version,
        "published_at": published_at,
        **publish_gate,
    }
    decision_trace = {
        "contract_name": "decision_trace_v1",
        "decision": "publish",
        "ontology_id": ontology.id,
        "version": ontology.version,
        "published_at": published_at,
        "published_by": {
            "user_id": current_user.id,
            "username": current_user.username,
        },
        "inputs": {
            "class_count": stats.get("class_count", 0),
            "relationship_count": stats.get("relationship_count", 0),
            "attribute_count": stats.get("attribute_count", 0),
        },
        "blocking_issues": publish_gate.get("blocking_issues") or [],
        "warnings": publish_gate.get("warnings") or [],
    }
    quality_report = {
        "contract_name": "quality_report_v1",
        "ontology_id": ontology.id,
        "version": ontology.version,
        "score": publish_gate.get("score", 0),
        "stats": stats,
        "warnings": publish_gate.get("warnings") or [],
    }
    runtime_trace = {
        "contract_name": "runtime_trace_v1",
        "generated_at": published_at,
        "runtime_state": metadata.get("runtime_state") or {},
        "source_analysis_summary": metadata.get("source_analysis_summary") or {},
        "publish_gate": {
            "score": publish_gate.get("score", 0),
            "can_publish": publish_gate.get("can_publish", False),
        },
    }
    human_confirmation_items = metadata.get("human_confirmation_items") or []
    ontology_report_markdown = _build_ontology_release_markdown(ontology, publish_gate, stats)

    artifact_specs = [
        ("ontology_model", "ontology_model.json", "application/json", model_json),
        ("relationship_mapping", "relationship_mapping.json", "application/json", relationship_mapping),
        ("validation_report", "validation_report.json", "application/json", validation_report),
        ("decision_trace", "decision_trace.json", "application/json", decision_trace),
        ("quality_report", "quality_report.json", "application/json", quality_report),
        ("runtime_trace", "runtime_trace.json", "application/json", runtime_trace),
        ("human_confirmation_items", "human_confirmation_items.json", "application/json", human_confirmation_items),
    ]
    artifact_refs: List[Dict[str, Any]] = []
    category = f"ontology/releases/{ontology.id}"
    for artifact_type, filename, content_type, payload in artifact_specs:
        uploaded = await object_storage_service.upload_json(
            payload=payload,
            project_id=ontology.project_id,
            category=category,
            filename=filename,
        )
        artifact_refs.append({
            "artifact_type": artifact_type,
            "artifact_version": "v1",
            "content_type": content_type,
            "artifact_uri": uploaded["url"],
            "size": uploaded.get("size"),
        })

    report_uploaded = await object_storage_service.upload_bytes(
        content=ontology_report_markdown.encode("utf-8"),
        project_id=ontology.project_id,
        category=category,
        filename="ontology_report.md",
        content_type="text/markdown",
    )
    artifact_refs.append({
        "artifact_type": "ontology_report",
        "artifact_version": "v1",
        "content_type": "text/markdown",
        "artifact_uri": report_uploaded["url"],
        "size": report_uploaded.get("size"),
    })

    release_package = {
        "contract_name": "OntologyReleasePackageV1",
        "contract_version": "v1",
        "ontology_id": ontology.id,
        "ontology_version_id": ontology.id,
        "project_id": ontology.project_id,
        "namespace": ontology.namespace,
        "status": ontology.status,
        "published_at": published_at,
        "published_by": {
            "user_id": current_user.id,
            "username": current_user.username,
        },
        "quality_report": quality_report,
        "human_confirmation_items": human_confirmation_items,
        "artifacts": artifact_refs,
    }

    package_uploaded = await object_storage_service.upload_json(
        payload=release_package,
        project_id=ontology.project_id,
        category=category,
        filename="ontology_release_package.json",
    )
    release_package["package_uri"] = package_uploaded["url"]
    artifact_refs.append({
        "artifact_type": "ontology_release_package",
        "artifact_version": "v1",
        "content_type": "application/json",
        "artifact_uri": package_uploaded["url"],
        "size": package_uploaded.get("size"),
    })
    return release_package


def _collect_ontology_model_stats(model_json: Dict[str, Any]) -> Dict[str, Any]:
    """统计当前本体模型的核心指标，用于发布 Gate 与概览。"""
    canonical_model_json = _canonicalize_ontology_model_json(model_json)
    classes = [item for item in (canonical_model_json.get("classes") or []) if isinstance(item, dict)]
    relationships = [item for item in (canonical_model_json.get("relationships") or []) if isinstance(item, dict)]
    class_names = [
        (item.get("class_name") or "").strip()
        for item in classes
        if item.get("class_name")
    ]
    relation_names = [
        (item.get("edge_name") or "").strip()
        for item in relationships
        if item.get("edge_name")
    ]
    attribute_count = sum(len(item.get("attributes") or []) for item in classes)
    mapped_class_count = sum(
        1 for item in classes
        if item.get("source_table") or item.get("source_tables")
    )
    mapped_relationship_count = sum(
        1 for item in relationships
        if item.get("source_table") or item.get("source_fields")
    )
    return {
        "classes": classes,
        "relationships": relationships,
        "class_names": class_names,
        "relationship_names": relation_names,
        "class_count": len(classes),
        "relationship_count": len(relationships),
        "attribute_count": attribute_count,
        "mapped_class_count": mapped_class_count,
        "mapped_relationship_count": mapped_relationship_count,
    }

