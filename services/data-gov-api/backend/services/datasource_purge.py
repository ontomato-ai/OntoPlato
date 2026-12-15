"""数据源删除的依赖清理：把「只解绑不删」的残留变成明确的三类处置。

背景（2026-10-09 用户报告 + 真机核查）：删除数据源时，DB 外键 `ON DELETE CASCADE`
已经带走 31 张表（物化行、表结构、质量报告、schema 变更、来源修订…），
但另有一批关联物是 `ON DELETE SET NULL` 或压根没有外键，删除后会**静默留下来**：

| 残留 | 现存机制 | 删数据源后的问题（真机实测） |
|---|---|---|
| 上传原件（`files` 行 + 磁盘文件） | 没有任何清理路径（`entity_id` 全为空，只靠 `datasource.config.file_id` 关联） | 45 个文件 / 2.3GB 永久留盘，资料库里仍可见 |
| `ontology_field_mappings` | `datasource_id` SET NULL | 121 行源字段已不存在，但仍按「活跃事实」留在清单里 |
| `field_mapping_review_candidates` | `datasource_id` SET NULL | 旧复核候选会混进重新识别后的复核队列（该表当前无写入方，属防御性处理） |
| `knowledge_sources` | `datasource_id` SET NULL | 148 行旧素材仍参与检索与建模证据 |

因此本服务按用户 2026-10-09 拍板的口径分三类处置：

1. **直接删除**（可重建的确定性产物）：上传原件（默认删；`purge_files=False` 可保留）。
2. **标记失效**（保留行、明确终态）：字段映射写 `scope_suppressed`（消费侧已统一按失活处理）、
   复核候选置 `superseded`。
3. **保留 + 标记来源已删**（不可重建的资产）：知识来源，见 `knowledge_source_lifecycle`。

所有动作写一条 `datasource.delete_dependents` 审计，说明「删了什么、标了什么」。
调用方必须在**数据源行删除之前**、且在同一个事务里调用（`datasource_id` 一旦置空就认不出来源了）。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, or_, select, true, update

from app.log_config import get_logger
from app.models import (
    AuditLog,
    DataSource,
    FieldMappingReviewCandidate,
    File,
    FileAccessLog,
    OntologyFieldMapping,
    SourceDataChangeBatch,
)
from app.models.knowledge_v2 import KnowledgeSource
from app.time_utils import utc_now
from services.file_storage import file_storage
from services.knowledge_source_lifecycle import mark_sources_removed_for_datasource

logger = get_logger(__name__)

# 数据源配置里指向「上传原件」的键：file_id 是主关联，路径键用于兜住早期没有 file_id 的行。
FILE_ID_CONFIG_KEYS = ("file_id",)
FILE_PATH_CONFIG_KEYS = (
    "file_path",
    "file",
    "object_key",
    "workspace_object_key",
    "original_file_path",
)

DATASOURCE_DELETED_REASON = "datasource_deleted"
MAPPING_SUPPRESS_REASON = "来源数据源已删除（datasource_deleted），该映射来源不再存在。"


def mapping_datasource_ids(mapping: Any) -> set[int]:
    """取映射显式来源依赖；仅识别来源契约，不能把业务值中的同名键当引用。"""
    result: set[int] = set()

    def collect(ref: Any) -> None:
        if not isinstance(ref, Mapping):
            return
        for key in ("datasource_id", "datasourceId", "data_source_id"):
            try:
                value = int(ref.get(key) or 0)
            except (ValueError, TypeError):
                continue
            if value > 0:
                result.add(value)

    collect({"datasource_id": getattr(mapping, "datasource_id", None)})
    payload = getattr(mapping, "raw_payload", None)
    payload = payload if isinstance(payload, Mapping) else {}
    collect(payload)
    collect(payload.get("source"))
    for key in ("source_fields", "source_refs"):
        refs = payload.get(key) or []
        for ref in refs if isinstance(refs, list) else [refs]:
            collect(ref)
    ir = payload.get("_mapping_ir") or {}
    if isinstance(ir, Mapping):
        for ref in ir.get("source_refs") or []:
            collect(ref)
        for step in ir.get("execution_plan") or []:
            if isinstance(step, Mapping) and step.get("type") == "lookup_map":
                collect(step.get("params"))
    transform = payload.get("transform") or {}
    if isinstance(transform, Mapping):
        collect(transform.get("lookup"))
    return result


def _config_of(datasource: Any) -> dict[str, Any]:
    raw = getattr(datasource, "config", None)
    return dict(raw) if isinstance(raw, Mapping) else {}


def _file_ids_of(config: Mapping[str, Any]) -> set[str]:
    return {
        str(config.get(key)).strip()
        for key in FILE_ID_CONFIG_KEYS
        if str(config.get(key) or "").strip()
    }


def _paths_of(config: Mapping[str, Any]) -> set[str]:
    return {
        str(config.get(key)).strip()
        for key in FILE_PATH_CONFIG_KEYS
        if str(config.get(key) or "").strip()
    }


async def load_target_datasources(
    db: Any,
    *,
    project_id: int,
    datasource_ids: Sequence[int],
) -> list[DataSource]:
    """按项目边界加载待删除数据源；不存在的 id 直接忽略（批量删除的既有语义）。"""
    normalized = sorted({int(value) for value in datasource_ids if value})
    if not normalized:
        return []
    rows = (
        await db.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.id.in_(normalized),
            )
        )
    ).scalars().all()
    return list(rows)


async def _collect_candidate_files(
    db: Any,
    *,
    project_id: int,
    datasources: Iterable[DataSource],
    deleting_ids: set[int],
) -> dict[str, Any]:
    """找出随这些数据源一起上传、且没有其他（存活）数据源共享的原件。

    关联方式**两条并用**：`config.file_id` 为主，`config` 里的路径键为辅
    （历史行的 `files.entity_id` 为空，只能这样回溯）。同项目内若还有别的数据源
    引用同一个 file_id 或同一个路径，视为共享资产，不删。
    """
    target_file_ids: set[str] = set()
    target_paths: set[str] = set()
    for datasource in datasources:
        config = _config_of(datasource)
        target_file_ids |= _file_ids_of(config)
        target_paths |= _paths_of(config)
    if not target_file_ids and not target_paths:
        return {"files": [], "shared_file_ids": [], "total_size": 0}

    conditions = []
    if target_file_ids:
        conditions.append(File.file_id.in_(sorted(target_file_ids)))
    if target_paths:
        conditions.append(File.file_path.in_(sorted(target_paths)))
    candidates = (
        await db.execute(
            select(File).where(
                File.project_id == int(project_id),
                File.is_active.is_(True),
                File.deleted_at.is_(None),
                or_(*conditions),
            )
        )
    ).scalars().all()

    others = (
        await db.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.id.not_in(sorted(deleting_ids)) if deleting_ids else true(),
            )
        )
    ).scalars().all()
    referenced_file_ids: set[str] = set()
    referenced_paths: set[str] = set()
    for datasource in others:
        config = _config_of(datasource)
        referenced_file_ids |= _file_ids_of(config)
        referenced_paths |= _paths_of(config)

    files: list[dict[str, Any]] = []
    shared: list[str] = []
    total_size = 0
    for row in candidates:
        if row.file_id in referenced_file_ids or row.file_path in referenced_paths:
            shared.append(str(row.file_id))
            continue
        size = int(row.file_size or 0)
        total_size += size
        files.append(
            {
                "file_id": str(row.file_id),
                "file_name": str(row.file_name),
                "file_path": str(row.file_path),
                "file_size": size,
            }
        )
    return {"files": files, "shared_file_ids": sorted(shared), "total_size": total_size}


async def collect_datasource_deletion_impact(
    db: Any,
    *,
    project_id: int,
    datasource_ids: Sequence[int],
) -> dict[str, Any]:
    """删除前的影响面：告诉用户会一并删掉/标记哪些东西。只读，不改任何状态。"""
    project_id = int(project_id)
    datasources = await load_target_datasources(
        db, project_id=project_id, datasource_ids=datasource_ids
    )
    requested_ids = sorted({int(value) for value in datasource_ids if value})
    if not datasources:
        return {
            "project_id": project_id,
            "datasources": [],
            "missing_datasource_ids": requested_ids,
            "files": [],
            "shared_file_ids": [],
            "total_file_size": 0,
            "counts": {},
            "notes": [],
        }
    deleting_ids = {int(item.id) for item in datasources}
    ids = sorted(deleting_ids)
    file_scan = await _collect_candidate_files(
        db,
        project_id=project_id,
        datasources=datasources,
        deleting_ids=deleting_ids,
    )
    mapping_rows = (await db.execute(select(OntologyFieldMapping).where(
        OntologyFieldMapping.project_id == project_id,
        OntologyFieldMapping.scope_suppressed.is_(False),
    ))).scalars().all()
    mapping_count = sum(bool(mapping_datasource_ids(row) & set(ids)) for row in mapping_rows)
    review_count = int(
        await db.scalar(
            select(func.count(FieldMappingReviewCandidate.id)).where(
                FieldMappingReviewCandidate.project_id == project_id,
                FieldMappingReviewCandidate.datasource_id.in_(ids),
                FieldMappingReviewCandidate.status == "pending",
            )
        )
        or 0
    )
    knowledge_count = int(
        await db.scalar(
            select(func.count(KnowledgeSource.id)).where(
                KnowledgeSource.project_id == project_id,
                KnowledgeSource.datasource_id.in_(ids),
            )
        )
        or 0
    )
    pending_batch_count = int(
        await db.scalar(
            select(func.count(SourceDataChangeBatch.id)).where(
                SourceDataChangeBatch.project_id == project_id,
                SourceDataChangeBatch.datasource_id.in_(ids),
                SourceDataChangeBatch.approval_status == "pending",
            )
        )
        or 0
    )
    return {
        "project_id": project_id,
        "datasources": [
            {
                "id": int(item.id),
                "name": str(item.name or ""),
                "type": str(item.type or ""),
                "resource_purpose": str(_config_of(item).get("resource_purpose") or ""),
            }
            for item in datasources
        ],
        "missing_datasource_ids": sorted(set(requested_ids) - deleting_ids),
        "files": file_scan["files"],
        "shared_file_ids": file_scan["shared_file_ids"],
        "total_file_size": int(file_scan["total_size"]),
        "counts": {
            "uploaded_files": len(file_scan["files"]),
            "field_mappings": mapping_count,
            "field_mapping_review_candidates": review_count,
            "knowledge_sources": knowledge_count,
            "pending_data_change_batches": pending_batch_count,
        },
        "notes": [
            "已发布到目标系统的数据不会随数据源删除而撤销，在途同步批次也不会自动取消。",
            "知识素材保留但标记为「来源已删」，检索与建模证据默认不再引用。",
        ],
    }


async def purge_datasource_dependents(
    db: Any,
    *,
    project_id: int,
    datasource_ids: Sequence[int],
    user_id: int | None,
    purge_files: bool = True,
) -> dict[str, Any]:
    """在数据源行删除**之前**执行依赖清理；返回处置摘要（同时写审计）。"""
    project_id = int(project_id)
    datasources = await load_target_datasources(
        db, project_id=project_id, datasource_ids=datasource_ids
    )
    if not datasources:
        return {
            "datasources": [],
            "files": {"deleted_rows": 0, "deleted_blobs": 0, "kept_shared": 0, "kept_by_request": 0},
            "field_mappings": 0,
            "field_mapping_review_candidates": 0,
            "knowledge_sources": 0,
        }
    ids = sorted({int(item.id) for item in datasources})
    now = utc_now()
    summary: dict[str, Any] = {
        "datasources": ids,
        "files": {"deleted_rows": 0, "deleted_blobs": 0, "kept_shared": 0, "kept_by_request": 0},
        "field_mappings": 0,
        "field_mapping_review_candidates": 0,
        "knowledge_sources": 0,
    }
    file_scan = await _collect_candidate_files(
        db, project_id=project_id, datasources=datasources, deleting_ids=set(ids)
    )
    summary["files"]["kept_shared"] = len(file_scan["shared_file_ids"])
    if purge_files:
        for item in file_scan["files"]:
            file_id = str(item["file_id"])
            row = await db.scalar(
                select(File).where(File.project_id == project_id, File.file_id == file_id)
            )
            if row is None or row.deleted_at is not None:
                continue
            # 先清盘再改库：与 file_service.delete / my_files 的既有顺序保持一致。
            deleted_blob = await file_storage.delete_file(str(row.file_path))
            row.is_active = False
            row.deleted_at = now
            db.add(row)
            if user_id is not None:
                db.add(FileAccessLog(file_id=file_id, user_id=int(user_id), action="delete_by_source"))
            summary["files"]["deleted_rows"] += 1
            if deleted_blob:
                summary["files"]["deleted_blobs"] += 1
    else:
        summary["files"]["kept_by_request"] = len(file_scan["files"])

    # 跨源映射/lookup 的依赖可能只存在 JSON 中；不能只看主来源外键列。
    mapping_rows = (await db.execute(select(OntologyFieldMapping).where(
        OntologyFieldMapping.project_id == project_id,
        OntologyFieldMapping.scope_suppressed.is_(False),
    ))).scalars().all()
    dependent_mapping_ids = [row.id for row in mapping_rows
                             if mapping_datasource_ids(row) & set(ids)]
    mapping_result = await db.execute(
        update(OntologyFieldMapping)
        .where(
            OntologyFieldMapping.project_id == project_id,
            OntologyFieldMapping.id.in_(dependent_mapping_ids),
            OntologyFieldMapping.scope_suppressed.is_(False),
        )
        .values(
            scope_suppressed=True,
            scope_suppressed_reason=MAPPING_SUPPRESS_REASON,
            scope_suppressed_by=int(user_id) if user_id is not None else None,
            scope_suppressed_at=now,
        )
    )
    summary["field_mappings"] = max(0, int(getattr(mapping_result, "rowcount", 0) or 0))

    review_result = await db.execute(
        update(FieldMappingReviewCandidate)
        .where(
            FieldMappingReviewCandidate.project_id == project_id,
            FieldMappingReviewCandidate.datasource_id.in_(ids),
            FieldMappingReviewCandidate.status == "pending",
        )
        .values(
            status="superseded",
            reject_reason=MAPPING_SUPPRESS_REASON,
            resolved_by=int(user_id) if user_id is not None else None,
            resolved_at=now,
            updated_at=now,
        )
    )
    summary["field_mapping_review_candidates"] = max(
        0, int(getattr(review_result, "rowcount", 0) or 0)
    )

    marked = 0
    for datasource in datasources:
        marked += await mark_sources_removed_for_datasource(
            db,
            project_id=project_id,
            datasource_id=int(datasource.id),
            datasource_name=str(datasource.name or ""),
            datasource_type=str(datasource.type or ""),
            user_id=user_id,
            removed_at=now,
        )
    summary["knowledge_sources"] = marked

    db.add(
        AuditLog(
            user_id=int(user_id) if user_id is not None else None,
            action="datasource.delete_dependents",
            module="data_access",
            resource_type="DataSource",
            resource_id=ids[0] if len(ids) == 1 else None,
            new_value={
                "project_id": project_id,
                "datasource_ids": ids,
                "purge_files": bool(purge_files),
                **{key: value for key, value in summary.items() if key != "datasources"},
            },
        )
    )
    await db.flush()
    return summary


__all__ = [
    "DATASOURCE_DELETED_REASON",
    "MAPPING_SUPPRESS_REASON",
    "collect_datasource_deletion_impact",
    "load_target_datasources",
    "purge_datasource_dependents",
]
