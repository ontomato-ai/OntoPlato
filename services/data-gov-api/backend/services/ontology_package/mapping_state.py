"""迁移映射的语义决定与目标实例编译态分离；只处理模型已知字段。"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select

from app.models import OntologyFieldMapping
from app.time_utils import utc_now


MAPPING_VOLATILE_PROJECTION_KEYS = (
    "rule_version_id", "rule_version_no", "rule_canvas_status", "rule_ir_status",
    "rule_mapping_type", "rule_summary", "has_executable_rule",
    "_mapping_ir", "_mapping_rule_status", "_mapping_rule_version_id",
    "_mapping_rule_source_hash", "_mapping_rule_validation_summary",
)


def portable_mapping_definition(definition: Mapping[str, Any]) -> dict[str, Any]:
    """保留用户排除决定，剥离源规则投影与源范围指纹。"""
    payload = copy.deepcopy(dict(definition))
    for key in MAPPING_VOLATILE_PROJECTION_KEYS:
        payload.pop(key, None)
    if "scope_suppressed_scope_hash" in payload:
        payload["scope_suppressed_scope_hash"] = None
    return payload


async def restore_imported_mapping_suppression(
    db: Any, *, project_id: int, ontology_id: int, user_id: int,
) -> int:
    """补齐仓库恢复路径遗漏的 ORM 列；只 flush，服从外层导入事务。

    当前迁移包没有项目 scope 分区，不能借用源 hash 声称已按目标范围验证。
    恢复后的 raw_payload 是每条映射的精确来源，也适用于仓库重命名重复键的情形。
    """
    rows = (await db.execute(select(OntologyFieldMapping).where(
        OntologyFieldMapping.project_id == int(project_id),
        OntologyFieldMapping.ontology_id == int(ontology_id),
    ))).scalars().all()
    suppressed_count = 0
    now = utc_now()
    for row in rows:
        payload = portable_mapping_definition(row.raw_payload or {})
        suppressed = bool(payload.get("scope_suppressed", False))
        row.scope_suppressed = suppressed
        row.scope_suppressed_reason = payload.get("scope_suppressed_reason") if suppressed else None
        row.scope_suppressed_scope_hash = None
        row.scope_suppressed_by = int(user_id) if suppressed else None
        row.scope_suppressed_at = now if suppressed else None
        payload["scope_suppressed_scope_hash"] = None
        row.raw_payload = payload
        suppressed_count += int(suppressed)
    await db.flush()
    return suppressed_count


# 来源扫描、规则 IR 与验证均为编译产物；这些键来自 bundle 构造契约。
_BUNDLE_RUNTIME_KEYS = (
    "project_id", "ontology_id", "semantic_revision_id", "content_hash", "hash",
    "mapping_rule_versions", "mapping_rule_version_ids", "rule_version_ids",
    "source_schema_refs", "source_scans", "validation", "validation_summary",
    "validation_report", "validation_status", "issues", "quality_policy",
    "mapping_bundle", "mapping_bundle_id", "mapping_bundle_no", "mapping_bundle_hash",
    "release_content_hash",
)


def portable_bundle_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """只在已知契约位置脱离运行态，业务配置和未知扩展原样保留。"""
    payload = copy.deepcopy(dict(manifest))
    for key in _BUNDLE_RUNTIME_KEYS:
        payload.pop(key, None)
    for key in ("mapping_snapshot", "mapping"):
        if isinstance(payload.get(key), Mapping):
            snapshot = dict(payload[key])
            for runtime_key in ("rules", "source_schema_refs", "source_scans", "rule_count", "ready_rule_count",
                                "transformation_rule_count", "mapping_type_counts"):
                snapshot.pop(runtime_key, None)
            payload[key] = snapshot
    for key in ("mapping_definitions", "inactive_mapping_definitions"):
        if isinstance(payload.get(key), list):
            payload[key] = [portable_mapping_definition(item) if isinstance(item, Mapping) else item
                            for item in payload[key]]
    if isinstance(payload.get("mapping_bundle_manifest"), Mapping):
        payload["mapping_bundle_manifest"] = portable_bundle_manifest(payload["mapping_bundle_manifest"])
    payload["status"] = "draft"
    payload["needs_rebuild"] = True
    return payload


def imported_bundle_state(row: Mapping[str, Any], *, semantic_revision_id: int) -> dict[str, Any]:
    """生成目标草稿指纹，不把源编译 hash 或来源快照当作目标证据。"""
    source_manifest = row.get("manifest")
    manifest = portable_bundle_manifest(source_manifest if isinstance(source_manifest, Mapping) else {})
    content = {"semantic_revision_id": int(semantic_revision_id), "bundle_no": row.get("bundle_no"),
               "manifest": manifest, "source_schema_refs": []}
    digest = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), default=str).encode("utf-8")).hexdigest()
    return {"manifest": manifest, "source_schema_refs": [], "content_hash": digest, "status": "draft"}
