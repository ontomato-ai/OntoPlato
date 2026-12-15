"""Merge a platform domain ontology into one governance project's working ontology."""

from __future__ import annotations

import copy
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from services.external_ontology_sync_service import normalize_external_snapshot
from services.external_ontology_sync_state_service import (
    apply_remote_snapshot,
    inspect_remote_snapshot,
)

from .client import PlatformOntologyError, fetch_platform_schema
from .token_cache import platform_token_cache

logger = logging.getLogger(__name__)

PROVIDER = "ontoplato"

# 治理侧把 `object_id` 视为平台保留的物理列名；平台知识本体里恰好有同名属性。
# 合并前改成本地可用的技术名，并同步修正关系两端字段引用，避免整批原子回滚。
RESERVED_ATTRIBUTE_KEYS = {"object_id": "business_object_id"}


def sanitize_snapshot(snapshot: dict[str, Any]) -> tuple[dict[str, Any], dict[str, int]]:
    """Rename technical keys the governance writer reserves; returns the rename count."""

    classes = copy.deepcopy(snapshot.get("classDefs") or [])
    relationships = copy.deepcopy(snapshot.get("relationshipDefs") or {})
    renamed = 0
    renamed_by_class: dict[str, dict[str, str]] = {}
    for class_def in classes:
        attr_map: dict[str, str] = {}
        for attr in class_def.get("attrs") or []:
            name = str(attr.get("name") or "")
            replacement = RESERVED_ATTRIBUTE_KEYS.get(name)
            if replacement:
                attr["name"] = replacement
                attr_map[name] = replacement
                renamed += 1
        if attr_map:
            renamed_by_class[str(class_def.get("name") or "")] = attr_map
    for relation in relationships.values():
        if not isinstance(relation, dict):
            continue
        attr_map = renamed_by_class.get(str(relation.get("fromClass") or ""))
        if attr_map and relation.get("fromField") in attr_map:
            relation["fromField"] = attr_map[relation["fromField"]]
        attr_map = renamed_by_class.get(str(relation.get("toClass") or ""))
        if attr_map and relation.get("toField") in attr_map:
            relation["toField"] = attr_map[relation["toField"]]
    return {"classDefs": classes, "relationshipDefs": relationships}, {"renamed_attributes": renamed}



async def pull_platform_ontology(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    conversation_id: str,
    user_id: int | None = None,
    namespace: str | None = None,
) -> dict[str, Any]:
    """Read the platform schema and merge its objects/attributes/relationships.

    Merge keeps everything the project already has: only identities that exist on the
    platform but not locally are applied, so a local rename or extension is never removed by
    a pull.
    """

    token = await platform_token_cache.get(conversation_id)
    if not token:
        raise PlatformOntologyError(
            "缺少平台会话令牌：请先刷新页面，再在对话框里重新发起本次拉取"
        )

    snapshot = await fetch_platform_schema(token)
    namespace_value = str(namespace or snapshot.get("namespace") or f"ontoplato:{project_id}").strip()
    sanitized, rename_stats = sanitize_snapshot(snapshot)
    remote_snapshot = {
        "namespace": namespace_value,
        "classDefs": sanitized["classDefs"],
        "relationshipDefs": sanitized["relationshipDefs"],
    }

    state, diff = await inspect_remote_snapshot(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        provider=PROVIDER,
        namespace=namespace_value,
        remote_snapshot=remote_snapshot,
        remote_api_version="admin/getSchema",
        updated_by=user_id,
    )
    if diff.get("conflicts"):
        return {
            "success": False,
            "error": "平台本体与本地存在冲突，未写入任何内容",
            "conflicts": diff["conflicts"][:20],
            "diff": {key: len(diff.get(key) or []) for key in ("remote_only", "local_only", "remote_deleted")},
        }

    identities = [item["identity"] for item in diff.get("remote_only") or []]
    if not identities:
        await db.commit()
        return {
            "success": True,
            "applied": False,
            "message": "平台本体与当前项目一致，无需写入",
            "namespace": namespace_value,
            "counts": {"remote_only": 0, "local_only": len(diff.get("local_only") or [])},
        }

    result = await apply_remote_snapshot(
        db,
        state=state,
        remote_snapshot=remote_snapshot,
        selected_identities=identities,
        user_id=user_id,
        # 平台关系键是外部权威模型的标识，不是治理侧「动词谓词」；按原样落库，避免整批回滚。
        validate_predicates=False,
    )
    if not result.get("applied"):
        await db.rollback()
        return {
            "success": False,
            "error": str(result.get("code") or "平台本体写入未应用"),
            "blockers": (result.get("blockers") or [])[:10],
            "conflicts": (result.get("conflicts") or [])[:10],
        }
    await db.commit()
    logger.info(
        "platform ontology merged project=%s ontology=%s identities=%s",
        project_id,
        ontology_id,
        len(identities),
    )
    return {
        "success": True,
        "applied": True,
        "message": "平台本体已合并到当前项目",
        "namespace": namespace_value,
        "renamed_attributes": rename_stats["renamed_attributes"],
        "counts": {
            "merged": len(identities),
            "remote_only": len(diff.get("remote_only") or []),
            "local_only_kept": len(diff.get("local_only") or []),
        },
        "result": result.get("result") or result,
    }


def describe_snapshot(snapshot: dict[str, Any]) -> dict[str, int]:
    """Small summary used by tests and the tool receipt."""

    normalized = normalize_external_snapshot(snapshot)
    return {"classes": len(normalized["classes"]), "relationships": len(normalized["relationships"])}
