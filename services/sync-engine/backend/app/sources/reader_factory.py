"""Shared source-reader registry for the publication pipeline and MQL export.

发布管道和 MQL 导出必须共用同一套来源读取器解析：Postgres 视图别名统一映射
到 PostgresSourceReader，API 源走 HttpApiSourceReader，在线关系型数据源
（``external_source``）走 ExternalDatabaseSourceReader。否则 MQL 导出只认
``data_sync_source_rows_v1``，遇到外部数据源会报「未配置对应数据源插件」。
"""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.relation_join_projection import has_join_projection
from app.publication.context import is_materializable_relationship, waived_relationship_keys
from app.sources.external_db import ExternalDatabaseSourceReader
from app.sources.http_api import HttpApiSourceReader
from app.sources.api_relation_context import ApiRelationContextReader
from copy import deepcopy
from app.sources.registry import SourceReaderRegistry
from app.sources.hybrid import HybridPersistedSourceReader


def build_source_reader_registry(
    *,
    postgres_reader: Any,
    project_id: int,
    plan: dict[str, Any],
    release_batch_id: int | None,
) -> SourceReaderRegistry:
    # 固化本次执行来源；调用者随后修改 plan 也不能扩大补读授权。
    plan = deepcopy(plan)
    reader_registry = SourceReaderRegistry()
    external_ids = {int(scan.get("datasource_id") or 0) for scan in plan.get("sources") or []
                    if isinstance(scan, dict) and scan.get("storage") == "external_source"}

    relationships = (plan.get("ontology") or {}).get("relationships") or (plan.get("ontology") or {}).get("relations") or []
    has_projected_relations = any(
        isinstance(relationship, dict)
        and has_join_projection((relationship.get("relation_fetch_spec") or {}).get("hops"))
        for relationship in relationships
    )
    classes = (plan.get("ontology") or {}).get("classes") or []
    has_projected_relations = has_projected_relations or any(
        isinstance(entity, dict) and has_join_projection(
            ((entity.get("identity_rule") or {}).get("composition") or {}).get("joins")
        )
        for entity in classes
    )
    has_api_sources = any(isinstance(scan, dict) and scan.get("storage") == "api_source" for scan in plan.get("sources") or [])
    import re
    context_fields: dict[tuple, set[str]] = {}
    source_binding = ApiRelationContextReader(None, scan={}, sources=plan.get("sources") or [],
        project_id=project_id, registry=reader_registry)
    for relationship in ((plan.get("ontology") or {}).get("relationships") or []) if has_api_sources else []:
        # 新对象定义的语义关系不授权任何来源补读；legacy来源行为保持原样。
        if relationship.get("relationship_definition") and not is_materializable_relationship(
            relationship, waived_relationship_keys=waived_relationship_keys(plan)
        ):
            continue
        rule = relationship.get("relationship_rule") or {}
        spec = relationship.get("relation_fetch_spec") or {}
        expressions = [rule.get("from_id_expression"), rule.get("to_id_expression"),
                       *(spec.get("endpoint_ids") or {}).values()]
        for expression in expressions:
            for table, field in re.findall(r"([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)", str(expression or "")):
                reference = (spec.get("table_sources") or rule.get("table_sources") or {}).get(table) or {}
                if not reference:
                    datasource_id = (spec.get("table_datasources") or rule.get("table_datasources") or {}).get(table)
                    candidates = [source for source in plan.get("sources") or []
                        if source.get("table_name") == table and
                        (datasource_id is None or int(source.get("datasource_id") or 0) == int(datasource_id))]
                    # legacy 物理表表达式只在冻结来源中唯一时绑定；歧义不会扩大字段授权。
                    if len(candidates) != 1:
                        continue
                    reference = candidates[0]
                source = source_binding._source(reference)
                scope = ApiRelationContextReader.field_scope(relationship.get("relationship_key") or "", table, source)
                context_fields.setdefault(scope, set()).add(field)

    def relation_capable(reader, scan):
        if has_api_sources:
            return ApiRelationContextReader(reader, scan=scan, sources=plan.get("sources") or [],
                                            project_id=project_id, registry=reader_registry, context_fields=context_fields)
        return reader

    def persisted_reader(scan):
        if not external_ids and not has_projected_relations:
            return relation_capable(postgres_reader, scan)
        reader = HybridPersistedSourceReader(postgres_reader, lambda: ExternalDatabaseSourceReader(
            main_api_base=settings.MAIN_BACKEND_API_BASE, service_token=settings.DATA_SYNC_INTERNAL_TOKEN), external_ids)
        return relation_capable(reader, scan)

    # 平台持久化文件/关系型采样数据统一由主服务 Postgres 视图提供；
    # 执行计划可能携带历史别名（postgresql_view / v1）或当前规范名（v2），
    # 全部映射到同一个 PostgresSourceReader，v2 才允许绑定 data_revision_id。
    for storage_alias in ("postgresql_view", "postgresql_view_v1", "postgresql_view_v2"):
        reader_registry.register_legacy_storage(storage_alias, persisted_reader)

    def api_reader(scan: dict[str, Any]) -> ApiRelationContextReader:
        binding = ApiRelationContextReader(None, scan=scan, sources=plan.get("sources") or [],
            project_id=project_id, registry=reader_registry, context_fields=context_fields)
        scan = binding._source(scan)
        source_ref = scan.get("source_ref") if isinstance(scan.get("source_ref"), dict) else {}
        connector_key = str(source_ref.get("connector_key") or "")
        provider_key = str(source_ref.get("provider_key") or "")
        provider_version = str(source_ref.get("provider_version") or "")
        resource_id = str(source_ref.get("resource_id") or scan.get("table_name") or "")
        access_ref = scan.get("access_ref")
        if not isinstance(access_ref, dict):
            raise ValueError("API source scan is missing access_ref")
        release_scope = plan.get("release_scope") if isinstance(plan.get("release_scope"), dict) else {}
        api_sync = (
            release_scope.get("api_source_sync")
            if isinstance(release_scope.get("api_source_sync"), dict)
            else {}
        )
        dispatch_key = str(release_scope.get("api_source_dispatch_key") or "").strip()
        if not dispatch_key or not api_sync:
            raise ValueError("API source scan is missing its immutable dispatch contract")
        reader = HttpApiSourceReader(
            access_ref={
                **access_ref,
                "project_id": project_id,
                "datasource_id": int(scan.get("datasource_id") or 0),
                "connector_key": connector_key,
                "remote_resource_id": resource_id,
                "release_batch_id": release_batch_id,
                "connector_version": str(source_ref.get("connector_version") or ""),
                "provider_key": provider_key,
                "provider_version": provider_version,
                "dispatch_key": dispatch_key,
                "checkpoint_version": int(api_sync.get("checkpoint_version") or 0),
                "plan_checksum": str(plan.get("plan_checksum") or ""),
            },
            grant_broker_url=(
                f"{str(settings.MAIN_BACKEND_API_BASE).rstrip('/')}"
                "/data-access/internal/source-access/grants"
            ),
            service_token=settings.DATA_SYNC_INTERNAL_TOKEN,
            read_context=(
                {**(scan.get("read_context") or {}),
                 **{key: scan[key] for key in ("row_scope", "row_scope_fingerprint", "schema_fingerprint") if key in scan}}
            ),
        )
        binding.reader = reader
        return binding

    reader_registry.register_storage("api_source", api_reader)

    def external_db_reader(scan: dict[str, Any]):
        # 在线关系型数据源（MySQL/PostgreSQL/DM 等）凭据只保存在主服务，
        # 由主服务内部接口分页读取；reader 只持有服务令牌。
        return relation_capable(ExternalDatabaseSourceReader(
            main_api_base=settings.MAIN_BACKEND_API_BASE,
            service_token=settings.DATA_SYNC_INTERNAL_TOKEN,
        ), scan)

    reader_registry.register_storage("external_source", external_db_reader)
    return reader_registry


__all__ = ["build_source_reader_registry"]
