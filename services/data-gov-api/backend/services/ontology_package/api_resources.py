"""迁移 API 资源定义；认证、授权及同步运行态始终留在原实例。"""
from __future__ import annotations

from typing import Any, Mapping, Sequence
from sqlalchemy import select
from services.api_sources.identity import is_api_source_type, normalize_api_source_identity

# 只搬可重建的结构；不搬样本、认证上下文、凭据引用或 capability_report。
SCHEMA_KEYS = ("table_name", "table_comment", "columns", "fields", "primary_key", "identity_field", "foreign_keys", "indexes")


def structural_schema(snapshot: Mapping[str, Any] | None) -> dict:
    from services.ontology_package.credentials import collect_credential_paths, redact_credentials
    payload = {key: value for key, value in dict(snapshot or {}).items() if key in SCHEMA_KEYS}
    return redact_credentials(payload, collect_credential_paths(payload))


def portable_api_config(config: Mapping[str, Any]) -> dict:
    """保留连接契约与既有凭据处理形态，剥离实例身份和验证证据。"""
    import copy
    result = copy.deepcopy(dict(config))
    for key in ("provider_definition_id", "credential_ref", "certification_context", "capability_report", "probe_summary", "auth_evidence", "authentication_evidence", "dispatch", "checkpoint", "grant"):
        result.pop(key, None)
    snapshot = result.get("provider_definition_snapshot")
    if isinstance(snapshot, dict):
        for key in ("id", "project_id", "credential_ref", "created_by", "updated_by", "created_at", "updated_at"):
            snapshot.pop(key, None)
    return result


async def revalidate_imported_api_resource(db, *, project_id: int, binding_id: int):
    """实际重读远程结构成功才恢复 ready；增量认证仍由原能力认证入口完成。"""
    from app.models.api_source_sync import ApiSourceResourceBinding
    from services.api_source_control_service import ApiSourceControlService
    binding = await db.get(ApiSourceResourceBinding, binding_id)
    if binding is None or binding.project_id != project_id:
        raise LookupError("项目内 API 资源不存在")
    row = await ApiSourceControlService(db).create_binding(
        project_id=project_id, datasource_id=binding.datasource_id,
        remote_resource_id=binding.remote_resource_id, resource_name=binding.resource_name,
    )
    row.status = "ready"
    await db.flush()
    return row


async def export_api_resources(db, *, project_id: int, id_to_ref: Mapping[int, str]):
    from app.models.api_source_sync import ApiSourceResourceBinding
    if not id_to_ref:
        return [], {}
    rows = list((await db.execute(select(ApiSourceResourceBinding).where(
        ApiSourceResourceBinding.project_id == project_id,
        ApiSourceResourceBinding.datasource_id.in_(list(id_to_ref)),
    ).order_by(ApiSourceResourceBinding.id))).scalars().all())
    binding_refs = {int(row.id): f"api-resource-{index}" for index, row in enumerate(rows, 1)}
    payload = [{
        "resource_binding_ref": binding_refs[int(row.id)],
        "datasource_ref": id_to_ref[int(row.datasource_id)],
        "connector_key": row.connector_key,
        "connector_version": row.connector_version,
        "provider_key": row.provider_key,
        "provider_version": row.provider_version,
        "remote_resource_id": row.remote_resource_id,
        "resource_name": row.resource_name,
        "schema_snapshot": structural_schema(row.schema_snapshot),
    } for row in rows]
    return payload, binding_refs


async def import_api_resources(db, *, project_id: int, definitions: Sequence[Mapping], ref_to_id: Mapping[str, int], warnings: list[str]):
    from app.models import DataSource
    from app.models.api_source_sync import ApiSourceResourceBinding
    mapping = {}
    seen_refs = set()
    seen_resources = set()
    for item in definitions:
        ref = str(item.get("resource_binding_ref") or "").strip()
        datasource_id = ref_to_id.get(str(item.get("datasource_ref") or ""))
        remote_id = str(item.get("remote_resource_id") or "").strip()
        if not ref or ref in seen_refs or (datasource_id, remote_id) in seen_resources:
            raise ValueError("API 资源定义引用缺失或重复")
        seen_refs.add(ref)
        seen_resources.add((datasource_id, remote_id))
        source = await db.get(DataSource, datasource_id) if datasource_id else None
        if source is None or source.project_id != project_id or not is_api_source_type(source.type) or not remote_id:
            warnings.append(f"API 资源 {ref} 缺少有效的数据源或资源标识，未导入")
            continue
        canonical_type, config = normalize_api_source_identity(source.type, source.config)
        row = ApiSourceResourceBinding(
            project_id=project_id, datasource_id=datasource_id,
            connector_key=canonical_type,
            connector_version=str(item.get("connector_version") or "1.0.0"),
            provider_key=config.get("provider_key"),
            provider_version=config.get("provider_version"),
            remote_resource_id=remote_id,
            resource_name=str(item.get("resource_name") or remote_id),
            schema_snapshot=structural_schema(item.get("schema_snapshot")),
            schema_fingerprint=None, capability_report={}, status="pending",
        )
        db.add(row)
        await db.flush()
        mapping[ref] = int(row.id)
    if mapping:
        warnings.append(f"已恢复 {len(mapping)} 个 API 资源定义；须在目标实例重新读取结构并验证连接/能力，未继承认证或授权")
    return mapping


def infer_legacy_resources(source, schemas: Sequence[Any]) -> tuple[list[dict], list[str]]:
    """只接受明确 table_ref 或连接配置显式选定的资源；表名本身不等于远程身份。"""
    if not is_api_source_type(source.type):
        return [], []
    _, config = normalize_api_source_identity(source.type, source.config)
    selected = {str(value).strip() for value in config.get("resource_ids", []) if str(value).strip()}
    if config.get("resource_id"):
        selected.add(str(config["resource_id"]).strip())
    resources = {}
    warnings = []
    for schema in schemas:
        remote_id = str(schema.table_ref or "").strip()
        if not remote_id and str(schema.table_name) in selected:
            remote_id = str(schema.table_name)
        if not remote_id:
            warnings.append(f"API 数据源 {source.id} 的表 {schema.table_name} 缺少明确远程资源标识，未猜测重建")
            continue
        resources[remote_id] = {
            "remote_resource_id": remote_id, "resource_name": schema.table_comment or remote_id,
            "schema_snapshot": structural_schema({key: getattr(schema, key, None) for key in SCHEMA_KEYS}),
            "connector_version": "1.0.0",
        }
    for remote_id in selected:
        resources.setdefault(remote_id, {"remote_resource_id": remote_id, "resource_name": remote_id, "schema_snapshot": {}})
    if not resources:
        warnings.append(f"API 数据源 {source.id} 无可证明的资源定义，需重新选择资源")
    return list(resources.values()), warnings


async def repair_project_api_resources(db, *, project_id: int, apply: bool = False, datasource_ids: Sequence[int] | None = None) -> dict:
    """存量项目幂等修复入口；默认仅预览，调用方负责事务与项目授权。绝不修改旧引用或认证。"""
    from app.models import DataSource, TableSchema
    from app.models.api_source_sync import ApiSourceResourceBinding
    sources = list((await db.execute(select(DataSource).where(DataSource.project_id == project_id).with_for_update())).scalars().all())
    report = {"created": 0, "existing": 0, "planned": [], "warnings": []}
    for source in sources:
        if datasource_ids is not None and source.id not in datasource_ids:
            continue
        if not is_api_source_type(source.type):
            continue
        schemas = list((await db.execute(select(TableSchema).where(TableSchema.data_source_id == source.id))).scalars().all())
        candidates, warnings = infer_legacy_resources(source, schemas)
        report["warnings"].extend(warnings)
        existing = set((await db.execute(select(ApiSourceResourceBinding.remote_resource_id).where(
            ApiSourceResourceBinding.project_id == project_id, ApiSourceResourceBinding.datasource_id == source.id,
        ))).scalars().all())
        for index, item in enumerate(candidates):
            if item["remote_resource_id"] in existing:
                report["existing"] += 1
                continue
            report["planned"].append({"datasource_id": source.id, "remote_resource_id": item["remote_resource_id"]})
            if apply:
                refs = await import_api_resources(db, project_id=project_id,
                    definitions=[{**item, "resource_binding_ref": f"repair-{source.id}-{index}", "datasource_ref": "source"}],
                    ref_to_id={"source": source.id}, warnings=report["warnings"])
                report["created"] += len(refs)
    return report
