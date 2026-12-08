"""Deterministic catalog classification for uploaded datasource records."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import delete, func, or_, select, text

from app.config import settings
from app.models import DataSource, TableSchema
from app.log_config import get_logger

logger = get_logger(__name__)

CATALOG_CLASSIFICATION_VERSION = 2
PREPARATION_PARTITION = "preparation_partition"
RESOURCE_PURPOSE_DATA_SOURCE = "data_source"
RESOURCE_PURPOSE_STRUCTURE_MATERIAL = "structure_material"
CATALOG_VISIBLE = "visible"
CATALOG_HIDDEN = "hidden"
HIDDEN_REASON_STRUCTURE_MATERIAL = "structure_material"
HIDDEN_REASON_DUPLICATE = "duplicate_content"
_PATH_CONFIG_KEYS = (
    "file_path",
    "file",
    "object_key",
    "workspace_object_key",
    "original_file_path",
)
_CATALOG_STATE_KEYS = (
    "catalog_classification_version",
    "resource_purpose",
    "catalog_visibility",
    "catalog_hidden_reason",
    "duplicate_of_datasource_id",
    "structure_material_source_id",
    "structure_material_classification",
    "schema_recognition_excluded_source_names",
)


def is_catalog_datasource(config: dict[str, Any] | None) -> bool:
    """Return whether a datasource row belongs in normal business-source scope."""
    values = config or {}
    recognition_outcome = str(
        values.get("schema_recognition_outcome") or ""
    ).strip().lower()
    ingestion_status = str(values.get("ingestion_status") or "").strip().lower()
    if (
        recognition_outcome == "semantic_material_only"
        or ingestion_status == "structure_material_only"
    ):
        return False
    if values.get("resource_purpose") == RESOURCE_PURPOSE_STRUCTURE_MATERIAL:
        return False
    return values.get("catalog_visibility") != CATALOG_HIDDEN


def filter_catalog_datasources(
    datasources: Iterable[DataSource],
    *,
    include_hidden: bool = False,
) -> list[DataSource]:
    """Apply the shared UI/Agent business-source catalog scope."""
    rows = list(datasources)
    if include_hidden:
        return rows
    return [item for item in rows if is_catalog_datasource(item.config)]


def is_catalog_table(schema):
    metadata = getattr(schema, "semantic_metadata", None)
    derivation = metadata.get("instance_derivation") if isinstance(metadata, dict) else None
    return not isinstance(derivation, dict) or derivation.get("delivery_kind") != PREPARATION_PARTITION


def catalog_table_filter():
    return TableSchema.semantic_metadata["instance_derivation"]["delivery_kind"].as_string().is_distinct_from(PREPARATION_PARTITION)


async def catalog_table_counts(db, datasource_ids):
    if not datasource_ids:
        return {}
    result = await db.execute(select(TableSchema.data_source_id, func.count(TableSchema.id))
        .where(TableSchema.data_source_id.in_(datasource_ids), catalog_table_filter()).group_by(TableSchema.data_source_id))
    return dict(result.all())


def _configured_path_value(config: dict[str, Any]) -> str:
    raw_value = next(
        (config.get(key) for key in _PATH_CONFIG_KEYS if config.get(key)),
        "",
    )
    return str(raw_value or "").strip()


def _resolve_file_path(project_id: int, config: dict[str, Any]) -> Path | None:
    raw_values = [
        str(config.get(key) or "").strip()
        for key in _PATH_CONFIG_KEYS
        if str(config.get(key) or "").strip()
    ]
    if not raw_values:
        return None

    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()
    for raw_value in raw_values:
        raw = Path(raw_value)
        if raw.is_absolute():
            if raw.is_file():
                return raw
            continue
        normalized = Path(raw_value.replace("\\", "/").lstrip("/"))
        candidates = [
            storage_root / normalized,
            # 项目共享工作区是**故意**的候选：数据源配置里的文件属项目资产，不是会话私有生成物。
            storage_root / str(project_id) / "workspace" / normalized,
            storage_root / str(project_id) / normalized,
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def _content_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_signature(path: Path, configured_path: str = "") -> str:
    stat = path.stat()
    return f"{configured_path}:{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"


def _file_name(datasource: DataSource, config: dict[str, Any], path: Path | None) -> str:
    return str(
        config.get("file_name")
        or config.get("original_filename")
        or (path.name if path is not None else "")
        or datasource.name
        or "Excel结构说明"
    )


def _object_key(config: dict[str, Any], path: Path | None) -> str:
    configured = _configured_path_value(config)
    if configured:
        return str(configured)
    return str(path or "")


def _is_excel_datasource(datasource: DataSource, path: Path | None) -> bool:
    source_type = str(datasource.type or "").strip().lower()
    return source_type in {"excel", "xlsx", "xls"} or (
        path is not None and path.suffix.lower() in {".xlsx", ".xls"}
    )


def _clear_catalog_state(config: dict[str, Any]) -> None:
    for key in _CATALOG_STATE_KEYS:
        config.pop(key, None)


def _catalog_result(datasource: DataSource, project_id: int) -> dict[str, Any]:
    config = dict(datasource.config or {})
    return {
        "found": True,
        "datasource_id": int(datasource.id),
        "project_id": int(project_id),
        "purpose": config.get("resource_purpose") or RESOURCE_PURPOSE_DATA_SOURCE,
        "catalog_visibility": config.get("catalog_visibility") or CATALOG_VISIBLE,
        "catalog_hidden_reason": config.get("catalog_hidden_reason"),
        "duplicate_of_datasource_id": config.get("duplicate_of_datasource_id"),
        "structure_material_source_id": config.get("structure_material_source_id"),
        "visible": is_catalog_datasource(config),
    }


async def _persist_material(
    db: Any,
    *,
    datasource: DataSource,
    project_id: int,
    user_id: int | None,
    config: dict[str, Any],
    path: Path | None,
    material: dict[str, Any],
    file_name: str | None = None,
    object_key: str | None = None,
    file_id: str | None = None,
) -> int:
    from services.structure_semantic_material import persist_structure_material

    source = await persist_structure_material(
        db,
        project_id=int(project_id),
        user_id=user_id,
        file_name=file_name or _file_name(datasource, config, path),
        object_key=object_key or _object_key(config, path),
        file_id=file_id or config.get("file_id"),
        material=material,
        datasource_id=int(datasource.id),
    )
    return int(source.id)


async def _clear_misclassified_business_artifacts(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
) -> dict[str, int]:
    """Remove only reproducible access-stage state for a material-only source."""
    from app.models import (
        ArtifactBundle,
        ConfirmedLogicalTable,
        DatasourceRow,
        GovernanceQualityFinding,
        HumanReviewTask,
        LogicalTableCandidate,
        PhysicalAsset,
        QualityReport,
        SchemaSnapshot,
        SourceAnalysisTask,
        SourceRelationshipFact,
        TableSchema,
    )
    from app.models.field_modeling_advice import FieldModelingAdvice

    datasource_id = int(datasource_id)
    project_id = int(project_id)
    statements = [
        ("human_review_tasks", delete(HumanReviewTask).where(
            HumanReviewTask.project_id == project_id,
            HumanReviewTask.data_source_id == datasource_id,
        )),
        ("confirmed_logical_tables", delete(ConfirmedLogicalTable).where(
            ConfirmedLogicalTable.project_id == project_id,
            ConfirmedLogicalTable.data_source_id == datasource_id,
        )),
        ("logical_table_candidates", delete(LogicalTableCandidate).where(
            LogicalTableCandidate.project_id == project_id,
            LogicalTableCandidate.data_source_id == datasource_id,
        )),
        ("artifact_bundles", delete(ArtifactBundle).where(
            ArtifactBundle.project_id == project_id,
            ArtifactBundle.data_source_id == datasource_id,
        )),
        ("datasource_rows", delete(DatasourceRow).where(
            DatasourceRow.datasource_id == datasource_id,
        )),
        ("field_modeling_advice", delete(FieldModelingAdvice).where(
            FieldModelingAdvice.project_id == project_id,
            FieldModelingAdvice.datasource_id == datasource_id,
        )),
        ("quality_reports", delete(QualityReport).where(
            QualityReport.project_id == project_id,
            QualityReport.datasource_id == datasource_id,
        )),
        ("governance_quality_findings", delete(GovernanceQualityFinding).where(
            GovernanceQualityFinding.project_id == project_id,
            GovernanceQualityFinding.datasource_id == datasource_id,
        )),
        ("source_analysis_tasks", delete(SourceAnalysisTask).where(
            SourceAnalysisTask.project_id == project_id,
            SourceAnalysisTask.datasource_id == datasource_id,
        )),
        ("source_relationship_facts", delete(SourceRelationshipFact).where(
            SourceRelationshipFact.project_id == project_id,
            or_(
                SourceRelationshipFact.source_datasource_id == datasource_id,
                SourceRelationshipFact.target_datasource_id == datasource_id,
            ),
        )),
        ("schema_snapshots", delete(SchemaSnapshot).where(
            SchemaSnapshot.data_source_id == datasource_id,
        )),
        ("physical_assets", delete(PhysicalAsset).where(
            PhysicalAsset.data_source_id == datasource_id,
        )),
        ("table_schemas", delete(TableSchema).where(
            TableSchema.data_source_id == datasource_id,
        )),
    ]
    counts: dict[str, int] = {}
    for name, statement in statements:
        result = await db.execute(statement)
        counts[name] = max(0, int(getattr(result, "rowcount", 0) or 0))
    return counts


def _catalog_owner_order(datasource: DataSource) -> tuple[int, int]:
    """已完成结构接入的副本优先，避免失败/未接入的早期上传遮住可用数据。"""
    config = dict(datasource.config or {})
    processing = dict(config.get("excel_processing") or {})
    rows_ready = bool(processing.get("rows_ready"))
    schema_ready = bool(
        processing.get("schema_ready")
        or config.get("schema_recognition_acceptance_passed")
        or getattr(datasource, "accepted_schema_snapshot_id", None)
    )
    return (0 if rows_ready else 1 if schema_ready else 2, int(datasource.id or 0))


async def reconcile_project_datasource_catalog(
    db: Any,
    *,
    project_id: int,
    user_id: int | None = None,
    datasources: Iterable[DataSource] | None = None,
) -> list[DataSource]:
    """Classify historical uploads and deterministically hide duplicate content."""
    if datasources is None:
        await acquire_datasource_catalog_lock(db, project_id)
        result = await db.execute(
            select(DataSource)
            .where(DataSource.project_id == int(project_id))
            .order_by(DataSource.id.asc())
            .with_for_update()
        )
        rows = list(result.scalars().all())
    else:
        rows = list(datasources)
    rows.sort(key=lambda item: int(item.id or 0))

    content_owners: dict[str, int] = {}
    changed = False

    for datasource in sorted(rows, key=_catalog_owner_order):
        config = dict(datasource.config or {})
        previous = dict(config)
        configured_path = _configured_path_value(config)
        path = _resolve_file_path(int(project_id), config)
        file_signature = ""
        if path is not None:
            try:
                file_signature = await asyncio.to_thread(
                    _file_signature,
                    path,
                    configured_path,
                )
            except OSError as exc:
                logger.warning(
                    "Failed to stat datasource file project=%s datasource=%s: %s",
                    project_id,
                    datasource.id,
                    exc,
                )
                path = None
        cached_signature = str(config.get("catalog_file_signature") or "")
        file_changed = bool(file_signature and file_signature != cached_signature)
        content_sha256 = str(config.get("content_sha256") or "").strip()
        hash_succeeded = bool(
            path is not None and content_sha256 and not file_changed
        ) or bool(path is None and not configured_path)
        if path is not None and (not content_sha256 or file_changed):
            try:
                content_sha256 = await asyncio.to_thread(_content_sha256, path)
                hash_succeeded = True
            except OSError as exc:
                logger.warning(
                    "Failed to hash datasource file project=%s datasource=%s: %s",
                    project_id,
                    datasource.id,
                    exc,
                )
                content_sha256 = ""
                hash_succeeded = False
        if path is not None and content_sha256:
            config["content_sha256"] = content_sha256
        elif configured_path:
            config.pop("content_sha256", None)
        if file_signature and hash_succeeded:
            config["catalog_file_signature"] = file_signature
        elif configured_path:
            config.pop("catalog_file_signature", None)

        purpose = str(config.get("resource_purpose") or "").strip()
        authoritative = (
            config.get("catalog_classification_version")
            == CATALOG_CLASSIFICATION_VERSION
            and purpose in {
                RESOURCE_PURPOSE_DATA_SOURCE,
                RESOURCE_PURPOSE_STRUCTURE_MATERIAL,
            }
        )
        material: dict[str, Any] | None = None
        needs_material_persistence = (
            purpose == RESOURCE_PURPOSE_STRUCTURE_MATERIAL
            and not config.get("structure_material_source_id")
        )
        is_excel = _is_excel_datasource(datasource, path)
        should_classify_excel = (
            is_excel
            and path is not None
            and (not authoritative or file_changed or needs_material_persistence)
        )
        classification_succeeded = False
        if should_classify_excel:
            try:
                from services.structure_semantic_material import (
                    load_excel_semantic_material,
                )

                material = await asyncio.to_thread(
                    load_excel_semantic_material,
                    str(path),
                )
                classification_succeeded = True
            except Exception as exc:
                logger.warning(
                    "Failed to classify datasource workbook project=%s datasource=%s: %s",
                    project_id,
                    datasource.id,
                    exc,
                )

        if is_excel and should_classify_excel and not classification_succeeded:
            if not authoritative or file_changed:
                _clear_catalog_state(config)
                owner_id = content_owners.get(content_sha256) if content_sha256 else None
                if owner_id is None:
                    config.update({
                        "catalog_visibility": CATALOG_VISIBLE,
                        "catalog_hidden_reason": None,
                        "duplicate_of_datasource_id": None,
                    })
                    if content_sha256:
                        content_owners[content_sha256] = int(datasource.id)
                else:
                    config.update({
                        "catalog_visibility": CATALOG_HIDDEN,
                        "catalog_hidden_reason": HIDDEN_REASON_DUPLICATE,
                        "duplicate_of_datasource_id": owner_id,
                    })
                if config != previous:
                    datasource.config = config
                    changed = True
            continue

        material_classification = str(
            (material or {}).get("classification") or ""
        ).strip()
        if classification_succeeded:
            purpose = (
                RESOURCE_PURPOSE_STRUCTURE_MATERIAL
                if material_classification == "semantic_only"
                else RESOURCE_PURPOSE_DATA_SOURCE
            )
            authoritative = True
        elif not is_excel:
            purpose = RESOURCE_PURPOSE_DATA_SOURCE
            authoritative = True

        if not authoritative:
            if config != previous:
                datasource.config = config
                changed = True
            continue

        if purpose == RESOURCE_PURPOSE_STRUCTURE_MATERIAL:
            if material is not None:
                datasource.config = config
                await mark_existing_datasource_as_structure_material(
                    db,
                    project_id=int(project_id),
                    datasource_id=int(datasource.id),
                    user_id=user_id,
                    file_name=_file_name(datasource, config, path),
                    object_key=_object_key(config, path),
                    file_id=config.get("file_id"),
                    material=material,
                    existing_datasource=datasource,
                )
                config = dict(datasource.config or {})
                changed = True
            else:
                config.update({
                    "catalog_classification_version": CATALOG_CLASSIFICATION_VERSION,
                    "resource_purpose": RESOURCE_PURPOSE_STRUCTURE_MATERIAL,
                    "catalog_visibility": CATALOG_HIDDEN,
                    "catalog_hidden_reason": HIDDEN_REASON_STRUCTURE_MATERIAL,
                    "duplicate_of_datasource_id": None,
                    "structure_material_classification": "semantic_only",
                    "ingestion_status": "structure_material_only",
                    "schema_recognition_outcome": "semantic_material_only",
                    "schema_recognition_acceptance_not_applicable": True,
                })
        else:
            config.update({
                "catalog_classification_version": CATALOG_CLASSIFICATION_VERSION,
                "resource_purpose": RESOURCE_PURPOSE_DATA_SOURCE,
            })
            if material_classification == "mixed":
                excluded = [
                    str(item.get("sheet_name") or "").strip()
                    for item in material.get("sheets") or []
                    if item.get("include_as_table") is False
                    and str(item.get("sheet_name") or "").strip()
                ]
                config["structure_material_classification"] = "mixed"
                if excluded:
                    config["schema_recognition_excluded_source_names"] = list(
                        dict.fromkeys(excluded)
                    )
                config["structure_material_source_id"] = await _persist_material(
                    db,
                    datasource=datasource,
                    project_id=int(project_id),
                    user_id=user_id,
                    config=config,
                    path=path,
                    material=material,
                )
            elif material is not None:
                config["structure_material_classification"] = material_classification or None
                config["structure_material_source_id"] = None
                config.pop("schema_recognition_excluded_source_names", None)
            else:
                config.setdefault("structure_material_source_id", None)
            owner_id = content_owners.get(content_sha256) if content_sha256 else None
            if owner_id is None:
                config.update({
                    "catalog_visibility": CATALOG_VISIBLE,
                    "catalog_hidden_reason": None,
                    "duplicate_of_datasource_id": None,
                })
                if content_sha256:
                    content_owners[content_sha256] = int(datasource.id)
            else:
                config.update({
                    "catalog_visibility": CATALOG_HIDDEN,
                    "catalog_hidden_reason": HIDDEN_REASON_DUPLICATE,
                    "duplicate_of_datasource_id": owner_id,
                })

        if config != previous:
            datasource.config = config
            changed = True

    if changed:
        await db.flush()
    return rows


async def acquire_datasource_catalog_lock(db: Any, project_id: int) -> None:
    """Serialize catalog mutations before taking scope or datasource row locks."""
    get_bind = getattr(db, "get_bind", None)
    bind = get_bind() if callable(get_bind) else None
    if getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(70125, :project_id)"),
            {"project_id": int(project_id)},
        )


async def reconcile_project_duplicate_visibility(
    db: Any,
    *,
    project_id: int,
    imported_datasource_id: int | None = None,
) -> list[DataSource]:
    """Repair business-source ownership without reclassifying or deleting artifacts.

    Deletions use persisted fingerprints only. A successful template structure
    write is authoritative business-data evidence and refreshes file hashes.
    Callers deleting rows must acquire the catalog lock *before* the deletion;
    callers commit this metadata together with their lifecycle operation.
    """
    await acquire_datasource_catalog_lock(db, project_id)
    rows = list((await db.execute(
        select(DataSource).where(DataSource.project_id == int(project_id))
        .order_by(DataSource.id.asc()).with_for_update()
        .execution_options(populate_existing=True)
    )).scalars().all())
    candidates: dict[int, DataSource] = {}
    configs: dict[int, dict[str, Any]] = {}
    for datasource in rows:
        config = dict(datasource.config or {})
        if int(datasource.id) == imported_datasource_id:
            config.update({
                "resource_purpose": RESOURCE_PURPOSE_DATA_SOURCE,
                "catalog_classification_version": CATALOG_CLASSIFICATION_VERSION,
            })
            if config.get("schema_recognition_outcome") == "semantic_material_only":
                config.pop("schema_recognition_outcome", None)
            if config.get("ingestion_status") == "structure_material_only":
                config.pop("ingestion_status", None)
            if config.get("catalog_hidden_reason") == HIDDEN_REASON_STRUCTURE_MATERIAL:
                config.update({"catalog_visibility": CATALOG_VISIBLE, "catalog_hidden_reason": None})
        # Preserve semantic material and visibility policies unrelated to deduplication.
        if not is_catalog_datasource({**config, "catalog_visibility": CATALOG_VISIBLE}):
            continue
        if (config.get("catalog_visibility") == CATALOG_HIDDEN
                and config.get("catalog_hidden_reason") != HIDDEN_REASON_DUPLICATE):
            continue
        if imported_datasource_id is not None:
            path = _resolve_file_path(int(project_id), config)
            if path is not None:
                try:
                    signature = await asyncio.to_thread(_file_signature, path, _configured_path_value(config))
                    if (int(datasource.id) == imported_datasource_id
                            or signature != config.get("catalog_file_signature")
                            or not config.get("content_sha256")):
                        config["content_sha256"] = await asyncio.to_thread(_content_sha256, path)
                        config["catalog_file_signature"] = signature
                except OSError as exc:
                    logger.warning("Failed to fingerprint imported catalog source %s: %s", datasource.id, exc)
                    config.pop("content_sha256", None)
                    config.pop("catalog_file_signature", None)
            elif int(datasource.id) == imported_datasource_id:
                config.pop("content_sha256", None)
                config.pop("catalog_file_signature", None)
        candidates[int(datasource.id)] = datasource
        configs[int(datasource.id)] = config

    # Hashes are authoritative; legacy rows without hashes can retain their
    # duplicate links, including siblings referring to a deleted owner.
    parents = {source_id: source_id for source_id in candidates}

    def root(source_id: int) -> int:
        while parents[source_id] != source_id:
            parents[source_id] = parents[parents[source_id]]
            source_id = parents[source_id]
        return source_id

    def join(first: int, second: int) -> None:
        first, second = root(first), root(second)
        parents[max(first, second)] = min(first, second)

    hash_owners: dict[str, int] = {}
    orphan_owners: dict[int, int] = {}
    for source_id, config in configs.items():
        sha = str(config.get("content_sha256") or "").strip()
        if sha:
            join(source_id, hash_owners.setdefault(sha, source_id))
        try:
            owner_id = int(config.get("duplicate_of_datasource_id") or 0)
        except (ValueError, TypeError):
            owner_id = 0
        if not owner_id:
            continue
        if owner_id in configs:
            owner_sha = str(configs[owner_id].get("content_sha256") or "").strip()
            if not sha or not owner_sha or sha == owner_sha:
                join(source_id, owner_id)
        elif not sha:
            join(source_id, orphan_owners.setdefault(owner_id, source_id))

    groups: dict[int, list[int]] = {}
    for source_id in candidates:
        groups.setdefault(root(source_id), []).append(source_id)
    changed = False
    for group in groups.values():
        owner_id = min(group, key=lambda source_id: _catalog_owner_order(candidates[source_id]))
        for source_id in group:
            config = configs[source_id]
            if (len(group) > 1 or source_id == imported_datasource_id
                    or config.get("catalog_hidden_reason") == HIDDEN_REASON_DUPLICATE
                    or config.get("duplicate_of_datasource_id")):
                duplicate = source_id != owner_id
                config.update({
                    "catalog_visibility": CATALOG_HIDDEN if duplicate else CATALOG_VISIBLE,
                    "catalog_hidden_reason": HIDDEN_REASON_DUPLICATE if duplicate else None,
                    "duplicate_of_datasource_id": owner_id if duplicate else None,
                })
            if config != candidates[source_id].config:
                candidates[source_id].config = config
                changed = True
    if changed:
        await db.flush()
    return rows


async def reconcile_existing_datasource(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    user_id: int | None = None,
) -> dict[str, Any]:
    """Reconcile one pre-created row in the context of its whole project."""
    rows = await reconcile_project_datasource_catalog(
        db,
        project_id=int(project_id),
        user_id=user_id,
    )
    datasource = next(
        (item for item in rows if int(item.id) == int(datasource_id)),
        None,
    )
    if datasource is None:
        return {
            "found": False,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
        }
    return _catalog_result(datasource, int(project_id))


async def mark_existing_datasource_as_structure_material(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    user_id: int | None,
    file_name: str,
    object_key: str,
    file_id: str | None,
    material: dict[str, Any],
    existing_datasource: DataSource | None = None,
) -> dict[str, Any]:
    """Bind authoritative workspace material to its pre-created datasource row."""
    classification = str(material.get("classification") or "").strip().lower()
    if classification != "semantic_only":
        raise ValueError(
            "structure material conversion requires semantic_only classification; "
            f"got {classification or 'unknown'}"
        )
    datasource = existing_datasource
    if datasource is not None and (
        int(datasource.id) != int(datasource_id)
        or int(datasource.project_id) != int(project_id)
    ):
        raise ValueError("existing datasource does not match requested scope")
    if datasource is None:
        result = await db.execute(
            select(DataSource)
            .where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
            .with_for_update()
        )
        datasource = result.scalar_one_or_none()
    if datasource is None:
        return {
            "found": False,
            "datasource_id": int(datasource_id),
            "project_id": int(project_id),
        }

    config = dict(datasource.config or {})
    config.update({
        "file_path": str(object_key),
        "object_key": str(object_key),
        "file_name": str(file_name),
        "file_id": file_id,
        "catalog_classification_version": CATALOG_CLASSIFICATION_VERSION,
        "resource_purpose": RESOURCE_PURPOSE_STRUCTURE_MATERIAL,
        "catalog_visibility": CATALOG_HIDDEN,
        "catalog_hidden_reason": HIDDEN_REASON_STRUCTURE_MATERIAL,
        "duplicate_of_datasource_id": None,
        "structure_material_classification": "semantic_only",
        "ingestion_status": "structure_material_only",
        "schema_recognition_outcome": "semantic_material_only",
        "schema_recognition_acceptance_not_applicable": True,
    })
    config.pop("schema_recognition_acceptance_passed", None)
    config.pop("recognized_table_count", None)
    config.pop("catalog_file_signature", None)
    config.pop("content_sha256", None)
    path = _resolve_file_path(int(project_id), config)
    if path is not None:
        try:
            file_signature = await asyncio.to_thread(
                _file_signature,
                path,
                object_key,
            )
            content_sha256 = await asyncio.to_thread(
                _content_sha256,
                path,
            )
            config["catalog_file_signature"] = file_signature
            config["content_sha256"] = content_sha256
        except OSError as exc:
            logger.warning(
                "Failed to fingerprint workspace material project=%s datasource=%s: %s",
                project_id,
                datasource_id,
                exc,
            )
    config["structure_material_source_id"] = await _persist_material(
        db,
        datasource=datasource,
        project_id=int(project_id),
        user_id=user_id,
        config=config,
        path=path,
        material=material,
        file_name=file_name,
        object_key=object_key,
        file_id=file_id,
    )
    cleanup = await _clear_misclassified_business_artifacts(
        db,
        project_id=int(project_id),
        datasource_id=int(datasource_id),
    )
    datasource.config = config
    await db.flush()
    return {
        **_catalog_result(datasource, int(project_id)),
        "cleanup": cleanup,
    }
