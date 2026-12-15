"""Commit one normalized tabular file (or one worksheet) as a managed file source."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from time import monotonic

from sqlalchemy import func, insert, select, text

from app.config import settings
from app.models import AuditLog, DataSource, DatasourceRow, SourceDataRevision, TableSchema
from app.models.file_onboarding import FileOnboardingJob
from services.connectors.base import TableSchema as ConnectorTableSchema
from services.data_access_schema_cache import persist_connector_table_schemas, update_schema_recognition_state
from services.data_access_schema_refresh import (
    _copy_datasource_row_batch,
    _excel_row_import_batch_size,
    _schema_recognition_layout_fingerprint,
)
from services.datasource_row_materialization import reconcile_persisted_file_row_state
from services.datasource_types import FILE_SOURCE_TYPES
from services.field_type_contract import FieldTypeAccumulator
from services.file_import_admission_service import FileImportAdmissionService
from services.file_onboarding import ACTIVE_STATUSES
from services.file_source_contract import build_excel_source_ref
from services.managed_file_data_service import build_row_key, canonical_row_hash
from services.prepared_table_reader import open_prepared_table
from services.schema_field_semantics import is_platform_synthetic_field, schema_field_semantics_breakdown
from services.source_change_lock import acquire_source_change_lock
from services.source_observation_service import persist_schema_observation
from services.typed_values import encode_persisted_row


def _table_columns(raw_columns, metadata, sheet, profiles, source_kind):
    columns = []
    missing = set(metadata).difference(column["name"] for column in raw_columns)
    if missing:
        raise ValueError(f"字段说明引用了文件中不存在的列：{', '.join(sorted(missing))}")
    for index, raw in enumerate(raw_columns, 1):
        name = raw["name"]
        if is_platform_synthetic_field(name.casefold()):
            raise ValueError(f"输入列占用了平台保留字段：{name}")
        labels = metadata.get(name, {})
        if set(labels) - {"display_name", "description"}:
            raise ValueError(f"字段 {name} 只支持业务名称和说明；字段类型以文件为准")
        column = {
            **raw, "data_type": raw["type"], "nullable": True,
            "display_name": labels.get("display_name") or "",
            "semantic_description": labels.get("description") or "",
        }
        # 分开记录原生承载与值域建议：CSV 不因值长得像数字而变成原生数字。
        physical_type = raw["type"] if source_kind in {"excel", "parquet"} else ""
        if physical_type:
            column["physical_type"] = physical_type
        evidence = profiles[name].build_evidence(physical_type=physical_type, source_kind=source_kind)
        # 和过去的按需刷新一样，仅记录观测，禁止用导入画像自动重写列和已映射属性。
        evidence["observation_only_refresh"] = True
        column.update(type_evidence=evidence, type_validation_status=evidence["status"])
        if sheet:
            column["source_ref"] = build_excel_source_ref(
                sheet_name=sheet, header_row=1, data_start_row=2,
                column_index=index, original_name=name, physical_column_count=len(raw_columns),
            )
        columns.append(column)
    return columns


async def _target(db, project_id, datasource_id, group_key, source_group, conversation_id, user_id,
                  workspace_path, source_paths, group_by_origin):
    scoped = select(DataSource).where(DataSource.project_id == project_id)
    manifest = DataSource.config["prepared_table_import"]
    ids = set((await db.scalars(select(DataSource.id).where(
        DataSource.project_id == project_id, manifest["group_key"].as_string() == group_key,
    ))).all())
    if not ids and not source_group:
        # Older receipts only carried the file identity. Resolve their original
        # workspace and provenance before adopting a legacy target.
        lookup = scoped.where(
            manifest["group_key"].as_string().is_(None),
            manifest["conversation_id"].as_string() == conversation_id,
        )
        if not group_by_origin:
            lookup = lookup.where(manifest["workspace_path"].as_string() == workspace_path)
        legacy = (await db.scalars(lookup)).all()
        for candidate in legacy:
            old = candidate.config["prepared_table_import"]
            if group_by_origin and not old.get("workspace_path", "").startswith("outputs/"):
                continue
            if old.get("user_id") == user_id and any(
                set(entry.get("source_paths", [])) == set(source_paths) for entry in old["tables"].values()
            ):
                ids.add(candidate.id)
    if ids and datasource_id and datasource_id not in ids:
        raise ValueError(f"本次导入已绑定其他数据源 {sorted(ids)}")
    if len(ids) > 1 and not datasource_id:
        raise ValueError(f"同一历史导入有多个目标，请核对后指定 datasource_id：{sorted(ids)}")
    datasource_id = datasource_id or next(iter(ids), None)
    if not datasource_id:
        return None

    # Share the existing file materializer's exclusion boundary. This importer
    # commits once, so the transaction-scoped form needs no extra connection.
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 4_300_000_000 + datasource_id})
    await acquire_source_change_lock(db, datasource_id)
    source = await db.scalar(scoped.where(DataSource.id == datasource_id).with_for_update()
                             .execution_options(populate_existing=True))
    if source is None or source.type not in FILE_SOURCE_TYPES | {"staging"}:
        raise ValueError("目标必须是本项目已登记的文件型数据源")
    owned = (source.config or {}).get("prepared_table_import", {})
    # An explicitly supplied receipt ID can continue the same user's import
    # across different prepared paths. Preserve the original logical identity.
    if source.id in ids or (owned.get("group_key") and not source_group and
                            owned.get("conversation_id") == conversation_id and owned.get("user_id") == user_id):
        return source
    if (source.type == "staging" or source.status != "pending" or source.current_data_revision_id or
            source.current_schema_snapshot_id or source.accepted_schema_snapshot_id):
        raise ValueError("目标数据源已有导入或修订，请选择初始空文件数据源")
    occupied = await db.scalar(select(
        select(TableSchema.id).where(TableSchema.data_source_id == datasource_id).exists()
        | select(DatasourceRow.id).where(DatasourceRow.datasource_id == datasource_id).exists()
        | select(FileOnboardingJob.id).where(
            FileOnboardingJob.datasource_id == datasource_id,
            FileOnboardingJob.status.in_(ACTIVE_STATUSES),
        ).exists()
    ))
    if occupied:
        raise ValueError("目标已有表结构、数据行或进行中的接入作业")
    return source


def _connector_table(schema):
    """Preserve all cached siblings when publishing the source's next full snapshot."""
    return ConnectorTableSchema(
        table_name=schema.table_name, table_ref=schema.table_ref, schema_name=schema.schema_name,
        comment=schema.table_comment, columns=schema.columns, primary_key=schema.primary_key,
        foreign_keys=schema.foreign_keys, indexes=schema.indexes,
        row_count=schema.row_count, semantic_metadata=schema.semantic_metadata,
    )


async def _observe_prepared_schema(db, source, schemas, run_id, user_id):
    physical = [_connector_table(schema) for schema in schemas]
    for table in physical:
        table.columns = [column for column in table.columns if not is_platform_synthetic_field(column)]
    observation = await persist_schema_observation(
        db, datasource=source, tables=physical, connector_type=source.type,
        observation_run_id=run_id, status="accepted", generated_by=user_id,
    )
    snapshot_id = observation["snapshot"].id
    source.current_schema_snapshot_id = source.accepted_schema_snapshot_id = snapshot_id
    return snapshot_id


async def _repair_legacy_excel_types(db, source, schemas, table_name, dataset, receipt, user_id):
    """Upgrade a matching legacy receipt from its immutable input, under the import lock."""
    if sum(1 for _ in dataset.rows) != receipt["row_count"]:
        raise ValueError("归档工作表的实际行数与历史导入回执不一致")
    schema = next(s for s in schemas if s.table_name == table_name)
    columns = [dict(col) for col in schema.columns]
    inferred = {col["name"]: col["type"] for col in dataset.columns}
    physical_names = {col["name"] for col in columns if not is_platform_synthetic_field(col)}
    if physical_names != set(inferred):
        raise ValueError("归档工作表与当前字段不一致，不能沿用旧导入回执修正类型")
    changed = {}
    for col in columns:
        kind = inferred.get(col["name"])
        if (kind and kind != "string" and col.get("type") == col.get("data_type") == "string"
                and not any(col.get(k) for k in ("user_edited", "type_correction", "declared_type", "type_semantics"))):
            col["type"] = col["data_type"] = kind
            changed[col["name"]] = kind
    if changed:
        if source.accepted_schema_snapshot_id != source.current_schema_snapshot_id:
            raise ValueError("当前结构含未接受的变更，不能用旧导入回执覆盖")
        schema.columns = columns
        snapshot_id = await _observe_prepared_schema(
            db, source, schemas, f"prepared-excel-types:{source.id}:{schema.id}", user_id,
        )
        receipt = {**receipt, "schema_snapshot_id": snapshot_id}
        db.add(AuditLog(user_id=user_id, action="prepared_excel_type_repair", module="data_access",
                        resource_type="datasource", resource_id=source.id,
                        new_value={"table_name": table_name, "column_types": changed, "snapshot_id": snapshot_id}))
    return receipt


def _fingerprinted_rows(dataset, digest):
    from datetime import date, time

    decimal_fields = [c["name"] for c in dataset.columns if c["type"].startswith("decimal(")]
    for values in dataset.rows:
        for field in decimal_fields:
            if isinstance(values.get(field), str):
                values[field] = Decimal(values[field])
        # 沿用已归档回执的 ISO 值指纹；原生表示由 typed_values 持久化。
        row_hash = canonical_row_hash({
            key: value.isoformat() if isinstance(value, (date, time)) else value
            for key, value in values.items()
        })
        digest.update(bytes.fromhex(row_hash))
        yield values, row_hash
    digest.update(bytes.fromhex(canonical_row_hash({"columns": dataset.columns})))


def _table_digest(dataset):
    digest = hashlib.sha256()
    for _ in _fingerprinted_rows(dataset, digest):
        pass
    return digest.hexdigest()


def _verify_updated_material(entry, previous, declaration, dataset, source_id):
    name = declaration["table_name"]
    previous_key = entry.get("file_key", previous.get("file_key"))
    if entry["signature"] != canonical_row_hash({**declaration, "file_key": previous_key}):
        raise ValueError(f"源 {source_id} 中表 {name} 已有不同声明，请核对后按表变更")
    known_digest = entry.get("table_digest")
    if not known_digest:
        archived = Path(settings.FILE_STORAGE_PATH) / entry["receipt"]["object_key"]
        with open_prepared_table(archived, entry["sheet_name"]) as old:
            known_digest = _table_digest(old)
    if _table_digest(dataset) != known_digest:
        raise ValueError(f"源 {source_id} 中表 {name} 的已入库内容发生变化，请使用该源的按表替换流程")


async def _write_rows(db, dataset, source_id, table_name, revision_id, sheet, on_rows_written):
    rows = []
    count = 0
    batch_size = _excel_row_import_batch_size()
    last_update = monotonic()

    async def flush_batch():
        if not await _copy_datasource_row_batch(db, rows):
            await db.execute(insert(DatasourceRow), rows)
        rows.clear()

    digest = hashlib.sha256()
    profiles = {column["name"]: FieldTypeAccumulator() for column in dataset.columns}
    for count, (values, row_hash) in enumerate(_fingerprinted_rows(dataset, digest), 1):
        for field, profile in profiles.items():
            profile.add(values.get(field))
        payload, typed = encode_persisted_row(values)
        ref = {
            "contract": "source_row_ref/v1", "source_kind": "prepared_table",
            "table_ref": table_name, "row_index": count - 1,
            "row_number": count, "physical_key": f"{table_name}:row:{count}",
            "typed_values": typed, "identity_kind": "physical_row",
        }
        if sheet:
            ref.update(sheet_name=sheet, physical_row_number=count + 1)
        rows.append({
            "datasource_id": source_id, "table_name": table_name,
            "data_revision_id": revision_id, "row_index": count - 1,
            "row_key": build_row_key(values, source_row_ref=ref),
            "row_data": payload, "row_hash": row_hash,
            "source_row_ref": ref, "row_state": "active", "row_version": 1,
        })
        if len(rows) >= batch_size:
            await flush_batch()
            if on_rows_written and monotonic() - last_update >= 5:
                await on_rows_written(count)
                last_update = monotonic()
    if rows:
        await flush_batch()
    return count, digest.hexdigest(), profiles


async def import_prepared_table(
    db, *, project_id, user_id, conversation_id, table_name, datasource_name, file_path: Path,
    workspace_path: str, source_paths: list[str], datasource_id=None, sheet_name=None,
    expected_rows=None, column_metadata=None, source_fingerprint: str, on_rows_written=None,
    source_group=None, group_by_origin=False, table_comment=None, open_table=open_prepared_table,
) -> dict:
    """Atomic initial import. Return the original receipt on an identical retry."""
    object_key = file_path.resolve().relative_to(Path(settings.FILE_STORAGE_PATH).resolve()).as_posix()
    source_type = {
        ".xlsx": "excel", ".csv": "csv", ".tsv": "tsv", ".parquet": "parquet",
    }.get(file_path.suffix.lower())
    if not source_type or not source_fingerprint or not table_name or not conversation_id:
        raise ValueError("缺少有效的表格文件、指纹、表名或会话标识")
    metadata = column_metadata or {}
    origins = sorted(set(source_paths))
    grouped = bool(source_group or group_by_origin)
    target = {"origins": origins} if group_by_origin else {"path": workspace_path}
    group_key = canonical_row_hash({
        "project": project_id, "user": user_id, "conversation": conversation_id,
        "target": {"group": source_group} if source_group else target,
    })
    file_key = canonical_row_hash({
        "contract": "prepared_table_import/v1", "project_id": project_id, "user_id": user_id,
        "conversation_id": conversation_id, "workspace_path": workspace_path,
        "fingerprint": source_fingerprint,
    })
    try:
        # Sibling Sheets must see one another's committed inventory.
        await db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {
            "key": int.from_bytes(bytes.fromhex(group_key[:16]), "big", signed=True),
        })
        source = await _target(db, project_id, datasource_id, group_key, source_group, conversation_id,
                               user_id, workspace_path, source_paths, group_by_origin)
        previous = (source.config or {}).get("prepared_table_import", {}) if source else {}
        entries = dict(previous.get("tables") or {})
        if previous.get("group_key"):
            grouped = grouped or source.type == "staging" or group_key != previous["group_key"]
            group_key = previous["group_key"]
            source_group = previous.get("source_group")
        if source is None:
            if not grouped and workspace_path.startswith("outputs/") and origins == [workspace_path]:
                display = datasource_name or table_name
                name_lock = canonical_row_hash({"project": project_id, "user": user_id,
                                                "conversation": conversation_id, "unresolved_name": display})
                await db.execute(text("SELECT pg_advisory_xact_lock(:key)"),
                                 {"key": int.from_bytes(bytes.fromhex(name_lock[:16]), "big", signed=True)})
                manifest = DataSource.config["prepared_table_import"]
                matches = (await db.scalars(select(DataSource.id).where(
                    DataSource.project_id == project_id, DataSource.name == display,
                    manifest["conversation_id"].as_string() == conversation_id,
                    manifest["user_id"].as_integer().is_not_distinct_from(user_id),
                ))).all()
                if matches:
                    raise ValueError(f"本会话已有同名源 {matches}。同一来源请核对并指定回执 datasource_id，独立来源请给出原件或单独分组。")
            source = DataSource(project_id=project_id, name=datasource_name or table_name,
                                type=source_type, config={}, status="pending")
            db.add(source)
            await db.flush()
        original_config = dict(source.config or {})
        if datasource_id and not entries:
            await FileImportAdmissionService(db).prepare_reimport(source)
        for item in entries.values():
            if item.get("file_key", previous.get("file_key")) == file_key:
                object_key = item["receipt"]["object_key"]
                file_path = Path(settings.FILE_STORAGE_PATH).resolve() / object_key
                break
        if (previous.get("data_revision_id") != source.current_data_revision_id or
                previous.get("schema_snapshot_id") != source.current_schema_snapshot_id):
            raise ValueError("数据源自上次导入后已有独立变更，不能沿用旧导入作业")
        siblings = list((await db.scalars(select(TableSchema).where(
            TableSchema.data_source_id == source.id,
        ).order_by(TableSchema.id))).all())
        if {s.table_name for s in siblings} != set(entries):
            raise ValueError("数据源的表结构已变更，不能沿用旧导入作业")
        with open_table(file_path, sheet_name=sheet_name) as dataset:
            sheet = dataset.sheet_name
            declaration = {"table_name": table_name, "sheet_name": sheet, "source_paths": origins,
                           "metadata": metadata}
            if table_comment:
                declaration["table_comment"] = table_comment
            signature = canonical_row_hash({**declaration, "file_key": file_key})
            entry = entries.get(table_name)
            if entry:
                receipt = entry["receipt"]
                if signature not in (entry["signature"], entry.get("verified_signature")):
                    _verify_updated_material(entry, previous, declaration, dataset, source.id)
                    entries[table_name] = {**entry, "verified_signature": signature}
                if expected_rows is not None and receipt["row_count"] != expected_rows:
                    raise ValueError(f"期望 {expected_rows} 行，已有导入回执为 {receipt['row_count']} 行")
                live_count = await db.scalar(select(func.count()).select_from(DatasourceRow).where(
                    DatasourceRow.datasource_id == source.id, DatasourceRow.table_name == table_name,
                    DatasourceRow.row_state != "deleted",
                ))
                if live_count != receipt["row_count"]:
                    raise ValueError("表的实际行数已变化，不能沿用旧导入回执")
                if sheet and not entry.get("native_excel_types"):
                    archived = Path(settings.FILE_STORAGE_PATH) / receipt["object_key"]
                    with open_prepared_table(archived, sheet) as old:
                        receipt = await _repair_legacy_excel_types(
                            db, source, siblings, table_name, old, receipt, user_id,
                        )
                    entries[table_name] = {**entries[table_name], "native_excel_types": True, "receipt": receipt}
                if not previous.get("group_key") or entries[table_name] != entry:
                    source.config = {**source.config, "prepared_table_import": {
                        **previous, "group_key": group_key, "tables": entries,
                        "schema_snapshot_id": source.current_schema_snapshot_id,
                    }}
                await db.commit()
                return {**receipt, "reused": True}
            if (table_name.casefold() in {name.casefold() for name in entries} or
                    any(item["sheet_name"] == sheet and
                        item.get("workspace_path", previous.get("workspace_path")) == workspace_path
                        for item in entries.values())):
                raise ValueError("该表名或文件中的原表已有不同导入声明，不能重复登记或覆盖")
            revision = SourceDataRevision(
                project_id=project_id, datasource_id=source.id,
                parent_revision_id=source.current_data_revision_id,
                content_fingerprint=canonical_row_hash({"previous": previous.get("data_revision_id"),
                                                        "new_table": signature}),
                origin="prepared_table_import", created_by=user_id,
            )
            db.add(revision)
            await db.flush()
            source.type = "staging" if grouped else source_type
            count, table_digest, profiles = await _write_rows(
                db, dataset, source.id, table_name, revision.id, sheet, on_rows_written,
            )
            columns = _table_columns(dataset.columns, metadata, sheet, profiles, source_type)
        if expected_rows is not None and count != expected_rows:
            raise ValueError(f"期望 {expected_rows} 行，文件实际读到 {count} 行")
        table = ConnectorTableSchema(table_name=table_name, table_ref=table_name, row_count=count,
                                     comment=table_comment or table_name, columns=columns)
        tables = [_connector_table(sibling) for sibling in siblings] + [table]
        schemas, _ = await persist_connector_table_schemas(
            db, datasource=source, table_list=tables, allow_incomplete_semantics=True,
        )
        # File EOF and all batch writes have succeeded in this transaction,
        # including genuine header-only Sheets. Verify the complete inventory.
        source.config = {**source.config, "excel_processing": {
            "stage": "completed", "rows_ready": True, "schema_ready": True, "completion_pending": False,
        }}
        checked = await reconcile_persisted_file_row_state(db, source, table_schemas=schemas, repair=False)
        persisted = checked["persisted_counts"].get(table_name, 0)
        total = sum(item["receipt"]["row_count"] for item in entries.values()) + count
        if not checked["complete"] or checked["stale_declared_counts"] or persisted != count or checked["total_rows"] != total:
            raise ValueError(f"来源与落库行数未对齐：表 {table_name} 文件 {count} 行，已保存 {persisted} 行")
        snapshot_id = await _observe_prepared_schema(
            db, source, schemas, f"prepared-table:{revision.id}", user_id,
        )
        revision.schema_snapshot_id = snapshot_id
        revision.row_count = total
        source.current_data_revision_id = revision.id
        semantics = schema_field_semantics_breakdown(schemas)
        update_schema_recognition_state(
            source, layout_status="complete", data_status="complete",
            layout_fingerprint=_schema_recognition_layout_fingerprint(schemas),
            fields_total=semantics["business_fields"], semantic_fields_complete=semantics["with_both"],
            fields_with_display_name=semantics["with_display_name"],
            fields_with_description=semantics["with_description"],
        )
        receipt = {"success": True, "reused": False, "datasource_id": source.id,
                   "table_name": table_name, "row_count": persisted, "column_count": len(columns),
                   "schema_snapshot_id": snapshot_id, "data_revision_id": revision.id, "object_key": object_key}
        entries[table_name] = {"signature": signature, "sheet_name": sheet, "file_key": file_key,
                               "workspace_path": workspace_path, "content_sha256": source_fingerprint,
                               "table_digest": table_digest, "source_paths": source_paths, "receipt": receipt}
        if sheet:
            entries[table_name]["native_excel_types"] = True
        file_config = dict(source.config)
        if grouped:
            for key in ("object_key", "file_path", "file_type", "file_name"):
                file_config.pop(key, None)
        else:
            file_config.update({
                "object_key": object_key, "file_path": object_key,
                "file_name": Path(workspace_path).name, "file_type": source_type,
            })
        source.config = {
            **file_config, "ingestion_status": "rows_ready",
            "sheet_names": list(entries) if grouped else [item["sheet_name"] or name for name, item in entries.items()],
            "file_parse_status": "completed",
            "prepared_table_import": {
                "group_key": group_key, "source_group": source_group, "tables": entries,
                "file_key": previous.get("file_key", file_key), "workspace_path": previous.get("workspace_path", workspace_path),
                "content_sha256": previous.get("content_sha256", source_fingerprint), "conversation_id": conversation_id,
                "user_id": user_id, "data_revision_id": revision.id, "schema_snapshot_id": snapshot_id,
                "original_object_key": previous.get("original_object_key", original_config.get("object_key")),
            },
            "file_import_report": {"status": "completed", "source_row_count": total,
                                   "total_row_count": total, "accepted_row_count": total,
                                   "excluded_row_count": 0},
            "file_import_admission": {"status": "auto_accepted", "total_row_count": total,
                                      "skipped_problem_row_count": 0},
            "excel_processing": {"stage": "completed", "rows_ready": True, "completion_pending": False,
                                 "schema_ready": True, "processed_rows": total, "total_rows": total},
        }
        db.add(AuditLog(user_id=user_id, action="prepared_table_import", module="data_access",
                        resource_type="datasource", resource_id=source.id, new_value=receipt))
        await db.commit()
        return receipt
    except BaseException:
        await db.rollback()
        raise
