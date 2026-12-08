"""Unified source data reader for data access and downstream modules."""

from __future__ import annotations

from dataclasses import dataclass, field
import asyncio
import hashlib
import inspect
import json
import random
from typing import Any, AsyncIterator, Dict, Iterable, List, Optional

from sqlalchemy import and_, case, cast, func, or_, select, Text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.exceptions import AppException, BadRequestException, NotFoundException
from app.log_config import get_logger
from app.models import DataSource, DatasourceRow, HumanReviewTask, TableSchema
from services.connector_manager import connector_manager
from services.typed_values import decode_persisted_row
from services.connectors.base import normalize_preview_result
from services.data_row_quality import (
    ISSUE_FILTERS,
    build_row_metadata,
    merge_quality_issues,
    matches_issue_filter,
)
from services.row_quality_evidence import issues_from_source_row_ref, load_quality_row_issues
from services.synthetic_row_identity import (
    SYNTHETIC_ROW_KEY_FIELD,
    synthetic_field_name,
)
from services.datasource_secret_service import hydrate_datasource_config
from services.connectors.sampling import (
    SamplingConfig,
    SamplingStrategy,
    _get_spread_indices,
    advanced_sample,
)
from services.connectors.source_sampling_sql import (
    build_key_seek_sql,
    build_min_max_sql,
    build_order_by_clause,
    build_projection,
    dialect_for_source_type,
    generate_random_keys,
    generate_spread_keys,
    is_integer_primary_key,
)
from services.datasource_types import (
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES,
)
from services.source_row_filter import (
    apply_to_rows,
    build_jsonb_filter_expression,
    build_sql_where,
    connector_supports_filters,
)
from services.source_row_scope import (
    build_keep_jsonb_expression,
    build_keep_sql_where,
    resolve_row_scope_from_config,
    row_is_kept,
)
SCHEMA_REF_PREVIEW_TYPES = {"sqlserver"}
logger = get_logger(__name__)
DOWNSTREAM_PERSISTED_SAMPLE_PURPOSES = {
    "mapping_publish",
    "mapping_relation_publish",
    "runtime_data_sync",
    "application_publish",
}
SCHEMA_TYPE_TOKENS = {
    "bool",
    "boolean",
    "date",
    "datetime",
    "decimal",
    "double",
    "float",
    "int",
    "integer",
    "long",
    "number",
    "numeric",
    "string",
    "text",
    "varchar",
}
SAMPLING_STRATEGY_ALIASES = {
    "head": "first_n",
    "first": "first_n",
    "first_n": "first_n",
    "preview": "first_n",
    "spread": "spread",
    "uniform": "spread",
    "random": "random",
    "stratified": "stratified",
    "reservoir": "reservoir",
}
REPRESENTATIVE_SAMPLING_STRATEGIES = {"spread", "random", "stratified", "reservoir"}
# Stratified sampling still needs candidate values, but it must not materialize
# an entire file-backed table just to choose a small representative sample.
MAX_STRATIFIED_CANDIDATE_ROWS = 100_000
STRATIFIED_CANDIDATE_MULTIPLIER = 20


def _file_row_count_consistency(
    schema_row_count: Any, persisted_row_count: Any
) -> Dict[str, Any]:
    """文件源「表结构行数 vs 已入库行数」一致性事实，含方向便于前端给准确建议。

    - persisted_exceeds_schema：结构采样行数是过期快照（采样按 ws.max_row 少算），
      行数据是权威，刷新/对账会自动同步，不要引导用户「重新解析」（会撞重导入对账）。
    - persisted_shortfall：实际入库 < 声明，可能是部分导入/丢行，需要重新物化。
    """
    schema_count = int(schema_row_count or 0)
    persisted_count = int(persisted_row_count or 0)
    if schema_count == persisted_count:
        status, direction = "ok", None
    elif persisted_count > schema_count:
        status, direction = "mismatch", "persisted_exceeds_schema"
    else:
        status, direction = "mismatch", "persisted_shortfall"
    return {
        "status": status,
        "schema_row_count": schema_count,
        "persisted_row_count": persisted_count,
        "direction": direction,
    }


def _schema_declares_row_key(schema: Any) -> bool:
    """该表 schema 是否声明了「平台行键」保留合成列（P0-2，2026-10-10）。

    只有文件/托管源会声明它（`data_access_schema_cache.persist_connector_table_schemas`
    调用 `with_row_key_column` 补齐）；在线关系型数据源没有持久行身份，永远不声明。
    读取器据此决定要不要把 `DatasourceRow.row_key` 回填进行数据——未声明的存量表
    读取契约完全不变。
    """

    columns = getattr(schema, "columns", None)
    if isinstance(columns, dict):
        columns = columns.get("columns") or columns.get("fields") or []
    for column in columns or []:
        if synthetic_field_name(column).strip() == SYNTHETIC_ROW_KEY_FIELD:
            return True
    return False


@dataclass
class SourceReadResult:
    datasource_id: int
    datasource_name: str
    datasource_type: str
    table_name: str
    table_ref: Optional[str]
    columns: List[str]
    rows: List[Dict[str, Any]]
    total_count: Optional[int]
    returned_count: int
    limit: Optional[int]
    offset: int
    strategy: str
    sampled: bool
    storage_mode: str
    schema_summary: Dict[str, Any] = field(default_factory=dict)
    sampling_meta: Dict[str, Any] = field(default_factory=dict)
    row_metadata: List[Dict[str, Any]] = field(default_factory=list)
    issue_scope: str = "none"
    filtered_count: Optional[int] = None
    pagination: Optional[Dict[str, Any]] = None


class SourceDataReader:
    """Read schema and sample data using datasource-type-specific rules."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _get_datasource(self, project_id: int, datasource_id: int) -> DataSource:
        result = await self.db.execute(
            select(DataSource).where(
                DataSource.id == datasource_id,
                DataSource.project_id == project_id,
            )
        )
        datasource = result.scalar_one_or_none()
        if not datasource:
            raise NotFoundException("DataSource", datasource_id)
        return datasource

    async def _get_table_schema(
        self,
        datasource_id: int,
        table_name: str,
        *,
        schema_name: Optional[str] = None,
        table_ref: Optional[str] = None,
    ) -> Optional[TableSchema]:
        requested_ref = str(table_ref or table_name or "").strip()
        statement = select(TableSchema).where(TableSchema.data_source_id == datasource_id)
        if schema_name:
            statement = statement.where(TableSchema.schema_name == schema_name)
        if table_ref:
            statement = statement.where(TableSchema.table_ref == requested_ref)
        else:
            statement = statement.where(or_(
                TableSchema.table_name == requested_ref,
                TableSchema.table_ref == requested_ref,
                TableSchema.table_comment == requested_ref,
            ))

        result = await self.db.execute(statement)
        candidates = list(result.scalars().all())
        if not candidates:
            return None

        if table_ref:
            best_matches = candidates
        else:
            def match_priority(schema: TableSchema) -> int:
                if str(schema.table_name or "").strip() == requested_ref:
                    return 0
                if str(schema.table_ref or "").strip() == requested_ref:
                    return 1
                return 2

            best_priority = min(match_priority(schema) for schema in candidates)
            best_matches = [
                schema for schema in candidates
                if match_priority(schema) == best_priority
            ]

        if len(best_matches) > 1:
            technical_names = sorted({
                str(schema.table_name or "").strip()
                for schema in best_matches
                if str(schema.table_name or "").strip()
            })
            raise ValueError(
                f"表引用 {requested_ref} 匹配到多个已登记表，请使用技术表名："
                + ", ".join(technical_names)
            )
        return best_matches[0]

    async def _resolve_table_reference(
        self,
        *,
        datasource: DataSource,
        table_name: str,
        schema_name: Optional[str],
        table_ref: Optional[str],
    ) -> tuple[str, Optional[str], Optional[str]]:
        schema = await self._get_table_schema(
            datasource.id,
            table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        if schema is not None:
            return schema.table_name, schema.schema_name, schema.table_ref

        requested_ref = str(table_ref or table_name or "").strip()
        if (
            datasource.type in LOCAL_STRUCTURED_SOURCE_TYPES
            and requested_ref
            and await self._count_file_rows(datasource.id, requested_ref) > 0
        ):
            return table_name, schema_name, table_ref
        raise NotFoundException("TableSchema", requested_ref)

    async def _resolve_persisted_row_table_name(
        self,
        *,
        datasource_id: int,
        schema: Optional[TableSchema],
        table_name: str,
        table_ref: Optional[str],
    ) -> tuple[str, int]:
        candidates = []
        for candidate in (
            getattr(schema, "table_name", None) if schema else None,
            getattr(schema, "table_ref", None) if schema else None,
            table_ref,
            table_name,
        ):
            normalized = str(candidate or "").strip()
            if normalized and normalized not in candidates:
                candidates.append(normalized)
        for candidate in candidates:
            row_count = await self._count_file_rows(datasource_id, candidate)
            if row_count > 0:
                return candidate, row_count
        fallback = candidates[0] if candidates else str(table_name or table_ref or "")
        return fallback, 0

    @staticmethod
    def _columns_from_schema(schema: Optional[TableSchema], rows: List[Dict[str, Any]]) -> List[str]:
        if schema and schema.columns:
            columns = []
            for column in schema.columns:
                if isinstance(column, dict):
                    columns.append(str(column.get("name") or column.get("column_name") or ""))
                else:
                    columns.append(str(column))
            return [column for column in columns if column]
        columns = []
        seen = set()
        for row in rows:
            for key in row.keys():
                if key not in seen:
                    seen.add(key)
                    columns.append(key)
        return columns

    @staticmethod
    def _normalize_sampling_strategy(strategy: Optional[str]) -> Optional[str]:
        if not strategy:
            return None
        normalized = SAMPLING_STRATEGY_ALIASES.get(str(strategy).strip().lower(), str(strategy).strip().lower())
        return normalized if normalized in {item.value for item in SamplingStrategy} else None

    @classmethod
    def _sampling_meta_patch(
        cls,
        *,
        requested_strategy: Optional[str],
        effective_strategy: Optional[str],
        candidate_count: int,
        returned_count: int,
        storage_mode: str,
        fallback_reason: Optional[str] = None,
        stratify_fields: Optional[list[str]] = None,
        seed: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not requested_strategy:
            return {}
        if fallback_reason:
            reason = fallback_reason
        elif effective_strategy in REPRESENTATIVE_SAMPLING_STRATEGIES:
            reason = f"按 {effective_strategy} 策略从 {candidate_count} 行候选数据中选取 {returned_count} 行代表性样本。"
        else:
            reason = f"按 {effective_strategy or 'first_n'} 策略读取 {returned_count} 行样本。"
        patch: Dict[str, Any] = {
            "requested_strategy": requested_strategy,
            "effective_strategy": effective_strategy or "first_n",
            "candidate_row_count": int(candidate_count or 0),
            "selection_reason": reason,
            "storage_mode": storage_mode,
        }
        if stratify_fields:
            patch["stratify_fields"] = [str(item) for item in stratify_fields]
        if seed is not None:
            patch["random_seed"] = int(seed)
        return patch

    @classmethod
    def _apply_representative_sampling(
        cls,
        rows: List[Dict[str, Any]],
        *,
        limit: Optional[int],
        strategy: Optional[str],
        stratify_fields: Optional[list[str]] = None,
        seed: Optional[int] = None,
    ) -> tuple[List[Dict[str, Any]], Optional[str]]:
        effective_strategy = cls._normalize_sampling_strategy(strategy)
        if not rows or limit is None or limit >= len(rows):
            return rows, effective_strategy
        if effective_strategy in REPRESENTATIVE_SAMPLING_STRATEGIES:
            config = SamplingConfig(
                strategy=SamplingStrategy(effective_strategy),
                sample_size=int(limit),
                stratify_fields=list(stratify_fields) if stratify_fields else None,
                seed=seed,
            )
            return advanced_sample(rows, config), effective_strategy
        return rows[: int(limit)], effective_strategy or "first_n"

    async def read_table_sample(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        limit: Optional[int] = 100,
        offset: int = 0,
        purpose: str = "preview",
        strategy: Optional[str] = None,
        stratify_fields: Optional[list[str]] = None,
        sampling_seed: Optional[int] = None,
        order_by: Optional[list[dict[str, Any]]] = None,
        columns: Optional[list[str]] = None,
        schema_name: Optional[str] = None,
        table_ref: Optional[str] = None,
        issue_filter: Optional[str] = None,
        include_issues: Optional[bool] = None,
        filters: Optional[list[dict[str, Any]]] = None,
        page_token: Optional[str] = None,
        preview_actor_id: Optional[int] = None,
    ) -> SourceReadResult:
        connector_manager.refresh_plugin_connectors_if_stale()
        datasource = await self._get_datasource(project_id, datasource_id)
        if page_token is not None and datasource.type not in API_SOURCE_TYPES:
            raise BadRequestException("续页凭据仅适用于 API 数据源")
        metadata_requested = issue_filter is not None or include_issues is not None
        normalized_issue_filter = str(issue_filter or "all").strip().lower()
        normalized_include_issues = True if include_issues is None else bool(include_issues)
        if normalized_issue_filter not in ISSUE_FILTERS:
            raise BadRequestException(f"不支持的问题筛选: {issue_filter}")
        table_name, schema_name, table_ref = await self._resolve_table_reference(
            datasource=datasource,
            table_name=table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        # 数据源级「行范围」（排除条件）——2026-10-31 起：所有读取路径统一套用。
        # 配置存 data_sources.config.row_scope（MVP 零迁移），编译成"保留谓词"后与请求 filters AND。
        keep_scope = resolve_row_scope_from_config(getattr(datasource, "config", None))
        if datasource.type in LOCAL_STRUCTURED_SOURCE_TYPES:
            policy = None
            if table_name.startswith("ds_extract_"):
                from services.joint_result_visibility import joint_metadata, review_policy

                schema = await self._get_table_schema(datasource.id, table_name, schema_name=schema_name, table_ref=table_ref)
                if metadata := joint_metadata(schema):
                    policy = await review_policy(self.db, project_id, metadata)
                    policy.check_filters([*(filters or []), *(order_by or []), *(stratify_fields or [])])
            sample = await self._read_file_rows(
                datasource=datasource,
                table_name=table_name,
                limit=limit,
                offset=offset,
                purpose=purpose,
                strategy=strategy,
                stratify_fields=stratify_fields,
                sampling_seed=sampling_seed,
                schema_name=schema_name,
                table_ref=table_ref,
                issue_filter=normalized_issue_filter,
                include_issues=normalized_include_issues,
                include_metadata=metadata_requested,
                filters=filters,
                keep_scope=keep_scope,
            )
            if policy:
                sample.rows = [policy.project(row) for row in sample.rows]
                if policy.masked:
                    sample.row_metadata = [{key: value for key, value in item.items() if key in {"row_key", "row_index"}}
                                           for item in sample.row_metadata]
            return sample
        if datasource.type in API_SOURCE_TYPES:
            return await self._read_api_preview(
                datasource=datasource,
                table_name=table_name,
                table_ref=table_ref,
                schema_name=schema_name,
                limit=limit,
                offset=offset,
                page_token=page_token,
                preview_actor_id=preview_actor_id,
                filters=filters or [],
                columns=columns or [],
                order_by=order_by,
                keep_scope=keep_scope,
                strategy=strategy,
                purpose=purpose,
                issue_filter=normalized_issue_filter,
                include_issues=normalized_include_issues,
                include_metadata=metadata_requested,
            )
        if datasource.type in DATABASE_SOURCE_TYPES:
            if purpose in DOWNSTREAM_PERSISTED_SAMPLE_PURPOSES:
                persisted = await self._read_persisted_rows_if_available(
                    datasource=datasource,
                    table_name=table_name,
                    limit=limit,
                    offset=offset,
                    purpose=purpose,
                    strategy=strategy,
                    stratify_fields=stratify_fields,
                    sampling_seed=sampling_seed,
                    schema_name=schema_name,
                    table_ref=table_ref,
                    storage_mode="persisted_database_sample",
                    default_strategy="persisted_sample",
                    sampled=True,
                    extra_sampling_meta={"downstream_runtime": True},
                    return_empty=False,
                    issue_filter=normalized_issue_filter,
                    include_issues=normalized_include_issues,
                    include_metadata=metadata_requested,
                    filters=filters,
                    keep_scope=keep_scope,
                )
                if persisted is not None:
                    return persisted
            return await self._read_live_connector(
                datasource=datasource,
                table_name=table_name,
                limit=limit,
                offset=offset,
                purpose=purpose,
                strategy=strategy,
                sampling_seed=sampling_seed,
                order_by=order_by,
                columns=columns,
                schema_name=schema_name,
                table_ref=table_ref,
                issue_filter=normalized_issue_filter,
                include_issues=normalized_include_issues,
                include_metadata=metadata_requested,
                filters=filters,
                keep_scope=keep_scope,
            )
        raise ValueError(f"Unsupported datasource type: {datasource.type}")

    async def iter_table_rows(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        purpose: str = "preview",
        table_ref: Optional[str] = None,
        schema_name: Optional[str] = None,
        batch_size: int = 5000,
        fields: Optional[Iterable[str]] = None,
    ) -> AsyncIterator[tuple[int, Dict[str, Any]]]:
        """Yield persisted rows in bounded batches.

        Runtime publishing must be able to process large file sources without
        materializing every ORM row before mapping starts. The public sample
        API intentionally remains list-based; this iterator is the bounded
        execution path used by materialization.
        """
        datasource = await self._get_datasource(project_id, datasource_id)
        if datasource.type in API_SOURCE_TYPES:
            raise BadRequestException(
                "API source rows must be read through the data-sync SourceReader; "
                "database-style SourceDataReader iteration is not supported"
            )
        table_name, schema_name, table_ref = await self._resolve_table_reference(
            datasource=datasource,
            table_name=table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        selected_fields = {
            str(field).strip()
            for field in (fields or [])
            if str(field).strip()
        }
        batch_size = max(1, int(batch_size or 5000))

        if datasource.type in LOCAL_STRUCTURED_SOURCE_TYPES:
            self._require_formal_file_rows(datasource)
            schema = await self._get_table_schema(
                datasource.id,
                table_name,
                schema_name=schema_name,
                table_ref=table_ref,
            )
            row_table_name, total_count = await self._resolve_persisted_row_table_name(
                datasource_id=datasource.id,
                schema=schema,
                table_name=table_name,
                table_ref=table_ref,
            )
            # 数据源级行范围：流式扫描（字段画像/全量统计）必须与预览同口径。
            keep_scope = resolve_row_scope_from_config(getattr(datasource, "config", None))
            iter_where = [
                DatasourceRow.datasource_id == datasource.id,
                DatasourceRow.table_name == row_table_name,
                or_(
                    DatasourceRow.row_state.is_(None),
                    DatasourceRow.row_state != "deleted",
                ),
            ]
            if keep_scope:
                iter_where.append(
                    build_keep_jsonb_expression(
                        DatasourceRow.row_data,
                        keep_scope.get("exclusions") or [],
                        match_mode=keep_scope.get("match_mode") or "any",
                    )
                )

            statement = (
                select(DatasourceRow.row_index, DatasourceRow.row_data, DatasourceRow.source_row_ref)
                .where(*iter_where)
                .order_by(DatasourceRow.row_index)
                .execution_options(yield_per=batch_size)
            )
            stream = await self.db.stream(statement)
            try:
                async for persisted in stream:
                    row_index, persisted_row_data = persisted[:2]
                    source_row_ref = persisted[2] if len(persisted) > 2 else None
                    row_data = decode_persisted_row(persisted_row_data, source_row_ref)
                    if selected_fields:
                        row_data = {
                            field: row_data.get(field)
                            for field in selected_fields
                        }
                    if (
                        purpose in DOWNSTREAM_PERSISTED_SAMPLE_PURPOSES
                        and not self._filter_downstream_metadata_rows(schema, [row_data])
                    ):
                        continue
                    yield int(row_index), row_data
            finally:
                close = getattr(stream, "close", None)
                if close:
                    result = close()
                    if inspect.isawaitable(result):
                        await result
            return

        # Relational connectors already expose bounded pages. Keep their
        # established pagination semantics for runtime sources that are not
        # persisted file rows.
        offset = 0
        while True:
            sample = await self.read_table_sample(
                project_id=project_id,
                datasource_id=datasource_id,
                table_name=table_name,
                limit=batch_size,
                offset=offset,
                purpose=purpose,
                strategy="runtime_page",
                schema_name=schema_name,
                table_ref=table_ref,
            )
            rows = list(sample.rows or [])
            if not rows:
                break
            for index, row in enumerate(rows, start=offset):
                row_data = dict(row or {})
                if selected_fields:
                    row_data = {field: row_data.get(field) for field in selected_fields}
                yield index, row_data
            offset += len(rows)
            if not sample.sampling_meta.get("has_more"):
                break

    async def audit_persisted_identity(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        key_fields: Iterable[str],
        compared_fields: Iterable[str],
        schema_name: Optional[str] = None,
        table_ref: Optional[str] = None,
        example_limit: int = 10,
    ) -> Dict[str, Any]:
        """Audit file-backed object identities without loading source rows.

        PostgreSQL groups the persisted JSON rows by the modeled identity and
        compares non-empty attribute values inside each group.  Python receives
        only aggregate metrics and a bounded set of conflict examples.
        """
        datasource = await self._get_datasource(project_id, datasource_id)
        if datasource.type not in LOCAL_STRUCTURED_SOURCE_TYPES:
            raise ValueError("Persisted identity aggregation only supports file data sources")

        normalized_key_fields = list(dict.fromkeys(
            str(field).strip() for field in key_fields if str(field).strip()
        ))
        normalized_compared_fields = list(dict.fromkeys(
            str(field).strip() for field in compared_fields if str(field).strip()
        ))
        if not normalized_key_fields:
            raise ValueError("Identity aggregation requires at least one key field")

        schema = await self._get_table_schema(
            datasource.id,
            table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        if schema is None:
            table_name, schema_name, table_ref = await self._resolve_table_reference(
                datasource=datasource,
                table_name=table_name,
                schema_name=schema_name,
                table_ref=table_ref,
            )
        else:
            table_name = schema.table_name
            schema_name = schema.schema_name
            table_ref = schema.table_ref
        row_table_name, _ = await self._resolve_persisted_row_table_name(
            datasource_id=datasource.id,
            schema=schema,
            table_name=table_name,
            table_ref=table_ref,
        )
        # 数据源级行范围：身份审计必须与读取同口径，否则软删行会让唯一性判定失真。
        keep_scope = resolve_row_scope_from_config(getattr(datasource, "config", None))
        identity_where = [
            DatasourceRow.datasource_id == datasource.id,
            DatasourceRow.table_name == row_table_name,
            or_(
                DatasourceRow.row_state.is_(None),
                DatasourceRow.row_state != "deleted",
            ),
        ]
        if keep_scope:
            identity_where.append(
                build_keep_jsonb_expression(
                    DatasourceRow.row_data,
                    keep_scope.get("exclusions") or [],
                    match_mode=keep_scope.get("match_mode") or "any",
                )
            )

        def json_text(field_name: str):
            return cast(DatasourceRow.row_data[field_name], Text)

        # Materialize only the requested scalars once per source row. JSON source columns
        # otherwise get reparsed for each aggregate and filter over the same field.
        fields = list(dict.fromkeys([*normalized_key_fields, *normalized_compared_fields]))
        labels = {name: f"field_{i}" for i, name in enumerate(fields)}
        projected = select(
            DatasourceRow.id, DatasourceRow.row_index,
            *(json_text(name).label(label) for name, label in labels.items()),
        ).where(*identity_where).cte("identity_source_values").prefix_with("MATERIALIZED")
        key_expressions = [projected.c[labels[name]] for name in normalized_key_fields]
        compared_expressions = [projected.c[labels[name]] for name in normalized_compared_fields]
        non_empty_json = lambda expression: and_(
            expression.is_not(None),
            expression.notin_(("null", '\"\"')),
        )

        selected_columns = [
            expression.label(f"identity_key_{index}")
            for index, expression in enumerate(key_expressions)
        ]
        selected_columns.extend([
            func.count(projected.c.id).label("row_count"),
            func.min(projected.c.row_index).label("first_row_index"),
        ])
        for index, expression in enumerate(compared_expressions):
            selected_columns.extend([
                func.min(expression)
                .filter(non_empty_json(expression))
                .label(f"compared_first_{index}"),
                func.max(expression)
                .filter(non_empty_json(expression))
                .label(f"compared_last_{index}"),
            ])

        grouped = (
            select(*selected_columns)
            .group_by(*key_expressions)
            .cte("persisted_identity_groups")
        )
        grouped_key_columns = [
            getattr(grouped.c, f"identity_key_{index}")
            for index in range(len(normalized_key_fields))
        ]
        empty_identity = or_(*[
            or_(column.is_(None), column.in_(("null", '\"\"')))
            for column in grouped_key_columns
        ])
        complete_identity = ~empty_identity
        conflict_predicate = or_(*[
            grouped.c[f"compared_first_{index}"] != grouped.c[f"compared_last_{index}"]
            for index in range(len(normalized_compared_fields))
        ]) if normalized_compared_fields else False

        # Both consumers share the same grouped CTE in this statement.
        example_rows = (select(grouped).where(complete_identity, conflict_predicate)
                        .order_by(grouped.c.first_row_index).limit(max(1, int(example_limit or 10))).subquery())
        metrics_result = await self.db.execute(
            select(
                select(func.json_agg(example_rows.table_valued())).scalar_subquery().label("example_rows"),
                func.coalesce(func.sum(grouped.c.row_count), 0).label("total_row_count"),
                func.coalesce(
                    func.sum(case((empty_identity, grouped.c.row_count), else_=0)),
                    0,
                ).label("empty_identity_count"),
                func.count().filter(complete_identity).label("distinct_identity_count"),
                func.count().filter(and_(complete_identity, conflict_predicate)).label(
                    "conflicting_identity_count"
                ),
                func.coalesce(
                    func.sum(grouped.c.row_count).filter(
                        and_(complete_identity, conflict_predicate)
                    ),
                    0,
                ).label("conflicting_row_count"),
            ).select_from(grouped)
        )
        metrics = metrics_result.mappings().one()

        # When the modeled identity is invalid, expose deterministic alternatives
        # from the same full scan. This keeps abbreviated business identifiers
        # (whose technical names may not end in ``id``/``code``) visible to the
        # modeling agent without loading file rows into Python.
        replacement_identity_candidates: list[dict[str, Any]] = []
        candidate_fields = [
            field_name
            for field_name in normalized_compared_fields
            if field_name not in normalized_key_fields
        ]
        needs_candidates = (metrics["conflicting_identity_count"] or metrics["empty_identity_count"]
                            or (metrics["total_row_count"] > 1 and metrics["distinct_identity_count"] <= 1))
        if candidate_fields and needs_candidates:
            candidate_result = await self.db.execute(
                select(
                    *[
                        func.count(projected.c.id)
                        .filter(non_empty_json(projected.c[labels[field_name]]))
                        .label(f"candidate_non_empty_{index}")
                        for index, field_name in enumerate(candidate_fields)
                    ],
                    *[
                        func.count(func.distinct(projected.c[labels[field_name]]))
                        .filter(non_empty_json(projected.c[labels[field_name]]))
                        .label(f"candidate_distinct_{index}")
                        for index, field_name in enumerate(candidate_fields)
                    ],
                )
            )
            candidate_stats = candidate_result.mappings().one()
            total_row_count = int(metrics["total_row_count"] or 0)
            for index, field_name in enumerate(candidate_fields):
                non_empty_count = int(candidate_stats.get(f"candidate_non_empty_{index}") or 0)
                distinct_count = int(candidate_stats.get(f"candidate_distinct_{index}") or 0)
                if total_row_count <= 0 or non_empty_count != total_row_count or distinct_count != total_row_count:
                    continue
                replacement_identity_candidates.append(
                    {
                        "fields": [field_name],
                        "non_null_count": non_empty_count,
                        "distinct_count": distinct_count,
                        "row_count": total_row_count,
                        "scan_scope": "full",
                        "evidence": "全量文件行中非空且唯一，可作为身份候选供 Agent 结合业务语义复核。",
                    }
                )

        examples: list[dict[str, Any]] = []
        if int(metrics["conflicting_identity_count"] or 0) > 0:
            for row in metrics["example_rows"] or []:
                key_values: dict[str, Any] = {}
                for index, field_name in enumerate(normalized_key_fields):
                    raw_value = row[f"identity_key_{index}"]
                    try:
                        key_values[field_name] = json.loads(raw_value)
                    except (TypeError, json.JSONDecodeError):
                        key_values[field_name] = raw_value
                conflicts = []
                for index, field_name in enumerate(normalized_compared_fields):
                    if row[f"compared_first_{index}"] == row[f"compared_last_{index}"]:
                        continue
                    raw_first = row[f"compared_first_{index}"]
                    raw_last = row[f"compared_last_{index}"]
                    try:
                        first_value = json.loads(raw_first)
                    except (TypeError, json.JSONDecodeError):
                        first_value = raw_first
                    try:
                        incoming_value = json.loads(raw_last)
                    except (TypeError, json.JSONDecodeError):
                        incoming_value = raw_last
                    conflicts.append({
                        "field_name": field_name,
                        "first_value": first_value,
                        "incoming_value": incoming_value,
                    })
                examples.append({
                    "key_values": key_values,
                    "row_index": int(row["first_row_index"] or 0),
                    "conflicts": conflicts,
                })

        total_row_count = int(metrics["total_row_count"] or 0)
        return {
            "storage_mode": "persisted_file_rows",
            "scan_scope": "full",
            "scanned_row_count": total_row_count,
            "total_row_count": total_row_count,
            "distinct_identity_count": int(metrics["distinct_identity_count"] or 0),
            "empty_identity_count": int(metrics["empty_identity_count"] or 0),
            "conflicting_identity_count": int(metrics["conflicting_identity_count"] or 0),
            "conflicting_row_count": int(metrics["conflicting_row_count"] or 0),
            "conflict_examples": examples,
            "replacement_identity_candidates": replacement_identity_candidates,
        }

    async def persisted_table_revision(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        schema_name: Optional[str] = None,
        table_ref: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return an immutable revision key for persisted file rows."""
        datasource = await self._get_datasource(project_id, datasource_id)
        if datasource.type not in LOCAL_STRUCTURED_SOURCE_TYPES:
            raise ValueError("Persisted table revisions only support file data sources")
        schema = await self._get_table_schema(
            datasource.id,
            table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        if schema is None:
            table_name, schema_name, table_ref = await self._resolve_table_reference(
                datasource=datasource,
                table_name=table_name,
                schema_name=schema_name,
                table_ref=table_ref,
            )
        else:
            table_name = schema.table_name
            schema_name = schema.schema_name
            table_ref = schema.table_ref
        row_table_name, row_count = await self._resolve_persisted_row_table_name(
            datasource_id=datasource.id,
            schema=schema,
            table_name=table_name,
            table_ref=table_ref,
        )
        revision_payload = {
            "data_revision_id": getattr(datasource, "current_data_revision_id", None),
            "datasource_id": datasource.id,
            "datasource_updated_at": str(datasource.updated_at or datasource.created_at or ""),
            "table_name": table_name,
            "row_table_name": row_table_name,
            "row_count": row_count,
            "schema_id": getattr(schema, "id", None),
            "schema_updated_at": str(
                getattr(schema, "updated_at", None)
                or getattr(schema, "created_at", None)
                or ""
            ),
            "schema_columns": list(getattr(schema, "columns", None) or []),
        }
        encoded = json.dumps(
            revision_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
        return {
            "revision": hashlib.sha256(encoded).hexdigest(),
            "row_count": row_count,
            "row_table_name": row_table_name,
        }

    async def _read_file_rows(
        self,
        *,
        datasource: DataSource,
        table_name: str,
        limit: Optional[int],
        offset: int,
        purpose: str,
        strategy: Optional[str],
        schema_name: Optional[str],
        table_ref: Optional[str],
        issue_filter: str,
        include_issues: bool,
        include_metadata: bool,
        filters: Optional[list[dict[str, Any]]] = None,
        stratify_fields: Optional[list[str]] = None,
        sampling_seed: Optional[int] = None,
        keep_scope: Optional[dict[str, Any]] = None,
    ) -> SourceReadResult:
        if purpose != "preview":
            self._require_formal_file_rows(datasource)
        admission_preview_status = self._file_import_admission_preview_status(datasource)
        if admission_preview_status:
            return await self._read_original_file_rows_for_admission(
                datasource=datasource,
                table_name=table_name,
                limit=limit,
                offset=offset,
                purpose=purpose,
                strategy=strategy,
                schema_name=schema_name,
                table_ref=table_ref,
                issue_filter=issue_filter,
                include_issues=include_issues,
                include_metadata=include_metadata,
                admission_status=admission_preview_status,
            )
        result = await self._read_persisted_rows_if_available(
            datasource=datasource,
            table_name=table_name,
            limit=limit,
            offset=offset,
            purpose=purpose,
            strategy=strategy,
            stratify_fields=stratify_fields,
            sampling_seed=sampling_seed,
            schema_name=schema_name,
            table_ref=table_ref,
            storage_mode="persisted_file_rows",
            default_strategy="persisted_full_rows",
            sampled=False,
            issue_filter=issue_filter,
            include_issues=include_issues,
            include_metadata=include_metadata,
            filters=filters,
            keep_scope=keep_scope,
        )
        if result is not None:
            return result
        schema = await self._get_table_schema(
            datasource.id,
            table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        resolved_table_ref = table_ref or (getattr(schema, "table_ref", None) if schema else table_name)
        schema_row_count = getattr(schema, "row_count", None) if schema else 0
        sampling_meta = {"purpose": purpose, "source": "datasource_rows"}
        # This branch follows a zero count of persisted rows before applying filters or pagination.
        if purpose == "preview" and (schema_row_count or 0) > 0:
            from services.ontology_package.readiness_runtime import source_rows_omitted_from_import

            if await source_rows_omitted_from_import(
                self.db, project_id=int(datasource.project_id), datasource_id=int(datasource.id)
            ):
                sampling_meta["empty_reason"] = "schema_only_import"
        return SourceReadResult(
            datasource_id=datasource.id,
            datasource_name=datasource.name,
            datasource_type=datasource.type,
            table_name=table_name,
            table_ref=resolved_table_ref,
            columns=self._columns_from_schema(schema, []),
            rows=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            strategy=strategy or "persisted_full_rows",
            sampled=False,
            storage_mode="persisted_file_rows",
            schema_summary={
                "schema_name": schema_name or (getattr(schema, "schema_name", None) if schema else None),
                "row_count": schema_row_count,
            },
            sampling_meta=sampling_meta,
        )

    @staticmethod
    def _file_import_admission_preview_status(datasource: DataSource) -> str | None:
        """2026-10-14（S6）：不再有"待用户确认/cancel"的预览态，恒返回 None。

        准入门禁已退役（合格行照常入库、问题行自动排除 + 报告）：历史遗留的
        `file_import_awaiting_decision` / `admission_cancelled` 配置不再让原始源预览进入
        特殊空态；正式行会在下一次物化时自动处置。保留本方法是为了不打断调用方契约
        （调用处按 falsy 分支处理）。
        """

        del datasource
        return None

    @staticmethod
    def _file_import_formal_data_block_reason(datasource: DataSource) -> str | None:
        """Return why a file source cannot be consumed as formal managed data."""

        from services.file_import_admission import file_import_formal_data_block_reason

        return file_import_formal_data_block_reason(
            getattr(datasource, "config", None),
        )

    @classmethod
    def _require_formal_file_rows(cls, datasource: DataSource) -> None:
        reason = cls._file_import_formal_data_block_reason(datasource)
        if reason:
            raise BadRequestException(f"{reason}，不能用于映射、质量检查或发布。")

    @staticmethod
    def _file_import_preview_target(
        schema: TableSchema | None,
        fallback_table_name: str,
    ) -> tuple[str, dict[str, Any]]:
        """Resolve the same source sheet/layout settings used by file ingestion."""

        source_table_name = str(fallback_table_name or "").strip()
        options: dict[str, Any] = {
            "header_row": 0,
            "skiprows": 0,
            "skip_columns": None,
        }
        source_ref: dict[str, Any] = {}
        for column in getattr(schema, "columns", None) or []:
            if isinstance(column, dict) and isinstance(column.get("source_ref"), dict):
                source_ref = dict(column["source_ref"])
                break
        table_comment = getattr(schema, "table_comment", None)
        if not source_ref and table_comment:
            try:
                parsed_comment = (
                    json.loads(table_comment)
                    if isinstance(table_comment, str)
                    else table_comment
                )
            except (TypeError, ValueError):
                parsed_comment = None
            if isinstance(parsed_comment, dict) and isinstance(
                parsed_comment.get("source_ref"),
                dict,
            ):
                source_ref = dict(parsed_comment["source_ref"])
        if source_ref.get("sheet_name"):
            source_table_name = str(source_ref["sheet_name"])
        if source_ref.get("header_row") is not None:
            options["header_row"] = int(source_ref["header_row"] or 0)
        if source_ref.get("data_start_row") is not None:
            options["skiprows"] = max(0, int(source_ref["data_start_row"] or 0) - 1)
        if isinstance(source_ref.get("skip_columns"), list):
            options["skip_columns"] = list(source_ref["skip_columns"])
        return source_table_name, options

    async def _file_import_admission_inspection(
        self,
        *,
        datasource: DataSource,
    ) -> dict[str, Any]:
        """Load bounded issue locators, never raw rejected row values."""

        config = dict(getattr(datasource, "config", None) or {})
        processing = config.get("excel_processing")
        processing = dict(processing) if isinstance(processing, dict) else {}
        admission = config.get("file_import_admission")
        admission = dict(admission) if isinstance(admission, dict) else {}
        admission_id = str(
            processing.get("admission_id")
            or admission.get("admission_id")
            or ""
        ).strip()
        if not admission_id:
            return {}
        statement = (
            select(HumanReviewTask)
            .where(
                HumanReviewTask.project_id == int(datasource.project_id),
                HumanReviewTask.data_source_id == int(datasource.id),
                HumanReviewTask.review_type == "file_import_admission",
                HumanReviewTask.review_task_id == admission_id,
            )
            .order_by(HumanReviewTask.id.desc())
            .limit(1)
        )
        task = (await self.db.execute(statement)).scalars().first()
        context = (
            task.context_snapshot
            if task is not None and isinstance(task.context_snapshot, dict)
            else {}
        )
        inspection = context.get("inspection")
        return dict(inspection) if isinstance(inspection, dict) else {}

    @staticmethod
    def _filter_preview_kwargs(callable_obj: Any, values: dict[str, Any]) -> dict[str, Any]:
        """Pass Excel layout hints only to connectors that accept them."""

        try:
            parameters = inspect.signature(callable_obj).parameters
        except (TypeError, ValueError):
            return values
        accepts_kwargs = any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )
        if accepts_kwargs:
            return values
        return {
            key: value
            for key, value in values.items()
            if key in parameters
        }

    @staticmethod
    def _admission_issue_rows(
        inspection: dict[str, Any],
        *,
        table_name: str,
    ) -> dict[int, list[dict[str, Any]]]:
        """Index the review-safe issue samples by original file row position."""

        issues_by_row: dict[int, list[dict[str, Any]]] = {}
        for raw_issue in inspection.get("issue_samples") or []:
            if not isinstance(raw_issue, dict):
                continue
            if str(raw_issue.get("table_name") or "").strip() != str(table_name or "").strip():
                continue
            try:
                row_index = int(raw_issue.get("row_index"))
            except (TypeError, ValueError):
                continue
            issues_by_row.setdefault(row_index, []).append({
                "code": str(raw_issue.get("code") or "invalid_value"),
                "field": str(raw_issue.get("field") or "").strip() or None,
                "message": str(raw_issue.get("message") or ""),
                "severity": "error",
            })
        return issues_by_row

    async def _read_original_file_rows_for_admission(
        self,
        *,
        datasource: DataSource,
        table_name: str,
        limit: Optional[int],
        offset: int,
        purpose: str,
        strategy: Optional[str],
        schema_name: Optional[str],
        table_ref: Optional[str],
        issue_filter: str,
        include_issues: bool,
        include_metadata: bool,
        admission_status: str,
    ) -> SourceReadResult:
        """Preview original file rows while formal managed rows remain unavailable."""

        schema = await self._get_table_schema(
            datasource.id,
            table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        inspection = await self._file_import_admission_inspection(
            datasource=datasource,
        )
        issues_by_row = self._admission_issue_rows(
            inspection,
            table_name=table_name,
        )
        runtime_config = await hydrate_datasource_config(
            self.db,
            project_id=datasource.project_id,
            connector_key=datasource.type,
            config=datasource.config,
            datasource_id=datasource.id,
        )
        runtime_config = dict(runtime_config or {})
        runtime_config["project_id"] = int(datasource.project_id)
        file_path = runtime_config.get("file_path")
        if file_path:
            from pathlib import Path

            from services.file_storage import file_storage

            path = Path(str(file_path))
            if not path.is_absolute():
                runtime_config["file_path"] = str(file_storage.base_path / path)
        source_table_name, layout_options = self._file_import_preview_target(
            schema,
            table_name,
        )
        connector = connector_manager.get_connector(datasource.type, runtime_config)

        async def fetch_rows(*, source_offset: int, source_limit: Optional[int]) -> list[dict[str, Any]]:
            preview_kwargs = self._filter_preview_kwargs(
                connector.preview_data,
                {
                    "limit": source_limit,
                    "offset": max(0, int(source_offset or 0)),
                    **layout_options,
                },
            )
            raw_preview = await connector.preview_data(source_table_name, **preview_kwargs)
            preview = normalize_preview_result(raw_preview, limit=source_limit)
            return [
                dict(row)
                for row in (preview.rows or [])
                if isinstance(row, dict)
            ]

        try:
            normalized_offset = max(0, int(offset or 0))
            normalized_limit = max(0, int(limit or 0)) if limit is not None else None
            if issue_filter == "problematic":
                sample_indexes = sorted(issues_by_row)
                requested_indexes = sample_indexes[
                    normalized_offset:(
                        normalized_offset + normalized_limit
                        if normalized_limit is not None
                        else None
                    )
                ]
                indexed_rows = []
                for row_index in requested_indexes:
                    raw_rows = await fetch_rows(source_offset=row_index, source_limit=1)
                    if raw_rows:
                        indexed_rows.append((row_index, raw_rows[0]))
                total_count = len(sample_indexes)
            else:
                raw_rows = await fetch_rows(
                    source_offset=normalized_offset,
                    source_limit=normalized_limit,
                )
                indexed_rows = [
                    (normalized_offset + index, row)
                    for index, row in enumerate(raw_rows)
                ]
                total_count = int(
                    inspection.get("total_row_count")
                    or getattr(schema, "row_count", 0)
                    or len(indexed_rows)
                )
        finally:
            close = getattr(connector, "close", None)
            if close:
                close_result = close()
                if inspect.isawaitable(close_result):
                    await close_result

        rows: list[dict[str, Any]] = []
        row_metadata: list[dict[str, Any]] = []
        for row_index, row in indexed_rows:
            metadata = build_row_metadata(
                schema,
                row,
                row_key=f"file-preview:{datasource.id}:{table_ref or table_name}:{row_index}",
                row_index=row_index,
                include_issues=include_issues,
                source="file_import_admission",
            )
            admission_issues = issues_by_row.get(row_index, [])
            if admission_issues:
                if include_issues:
                    metadata["issues"] = [
                        *list(metadata.get("issues") or []),
                        *admission_issues,
                    ]
                metadata["has_issues"] = True
                metadata["issue_status"] = "problematic"
                metadata["issue_source"] = "file_import_admission"
            if matches_issue_filter(metadata, issue_filter):
                rows.append(row)
                if include_metadata:
                    row_metadata.append(metadata)

        # 2026-10-14（S6）：这两种"待用户确认/已取消"的 storage_mode 已退役。本分支只在
        # `_file_import_admission_preview_status()` 返回真值时才走到，而它现在恒为 None，
        # 因此这里只保留一个中性状态，避免再向调用方暴露已退役的准入状态。
        storage_mode = "file_rows_pending"
        issue_scope = "inspection_sample" if include_metadata else "none"
        filtered_count = len(rows) if include_metadata else None
        return SourceReadResult(
            datasource_id=datasource.id,
            datasource_name=datasource.name,
            datasource_type=datasource.type,
            table_name=table_name,
            table_ref=table_ref or getattr(schema, "table_ref", None) or table_name,
            columns=self._columns_from_schema(schema, rows),
            rows=rows,
            total_count=total_count if issue_filter == "all" else len(rows),
            returned_count=len(rows),
            limit=limit,
            offset=offset,
            strategy=strategy or "original_file_preview",
            sampled=False,
            storage_mode=storage_mode,
            schema_summary={
                "schema_name": schema_name or getattr(schema, "schema_name", None),
                "row_count": getattr(schema, "row_count", None),
            },
            sampling_meta={
                "purpose": purpose,
                "source": "original_file",
                "admission_status": admission_status,
                "issue_scope": issue_scope,
                "problem_row_count": int(inspection.get("problem_row_count") or 0),
                "managed_rows_available": False,
            },
            row_metadata=row_metadata,
            issue_scope=issue_scope,
            filtered_count=filtered_count,
        )

    async def _read_persisted_rows_by_issue(
        self,
        *,
        datasource: DataSource,
        schema: Optional[TableSchema],
        row_table_name: str,
        limit: Optional[int],
        offset: int,
        purpose: str,
        strategy: Optional[str],
        schema_name: Optional[str],
        table_ref: Optional[str],
        storage_mode: str,
        default_strategy: str,
        sampled: bool,
        extra_sampling_meta: Optional[Dict[str, Any]],
        issue_filter: str,
        include_issues: bool,
        persisted_total_count: int,
        quality_issue_rows: dict[int, list[dict[str, Any]]],
    ) -> SourceReadResult:
        """Filter persisted rows in bounded database pages before returning a preview page.

        File-backed rows represent the complete managed table. Database-backed
        persisted rows are only a bounded sample, so their result remains
        explicitly page-scoped even when the sample can be scanned locally.
        """

        matched_count = 0
        scan_offset = 0
        scan_batch_size = 1000
        selected_rows: list[DatasourceRow] = []
        selected_metadata: list[Dict[str, Any]] = []
        normalized_offset = max(0, int(offset or 0))
        normalized_limit = None if limit is None else max(0, int(limit))
        while True:
            query = (
                select(DatasourceRow)
                .where(
                    or_(
                        DatasourceRow.row_state.is_(None),
                        DatasourceRow.row_state != "deleted",
                    ),
                    DatasourceRow.datasource_id == datasource.id,
                    DatasourceRow.table_name == row_table_name,
                )
                .order_by(DatasourceRow.row_index)
                .offset(scan_offset)
                .limit(scan_batch_size)
            )
            chunk = list((await self.db.execute(query)).scalars().all())
            if not chunk:
                break
            for row in chunk:
                row_values = decode_persisted_row(row.row_data, getattr(row, "source_row_ref", None))
                row_key = str(getattr(row, "row_key", "") or f"source:{datasource.id}:{row_table_name}:{row.row_index}")
                metadata = merge_quality_issues(
                    build_row_metadata(
                        schema,
                        row_values,
                        row_key=row_key,
                        row_index=row.row_index,
                        include_issues=include_issues,
                    ),
                    [
                        *(quality_issue_rows.get(int(row.row_index)) or []),
                        *issues_from_source_row_ref(getattr(row, "source_row_ref", None)),
                    ],
                    include_issues=include_issues,
                )
                if not matches_issue_filter(metadata, issue_filter):
                    continue
                if normalized_limit is None or normalized_offset <= matched_count < normalized_offset + normalized_limit:
                    selected_rows.append(row)
                    selected_metadata.append(metadata)
                matched_count += 1
            if len(chunk) < scan_batch_size:
                break
            scan_offset += len(chunk)

        rows = [decode_persisted_row(row.row_data, getattr(row, "source_row_ref", None)) for row in selected_rows]
        columns = self._columns_from_schema(schema, rows)
        resolved_table_ref = table_ref or (getattr(schema, "table_ref", None) if schema else row_table_name)
        schema_row_count = getattr(schema, "row_count", None) if schema else None
        row_count_consistency = None
        if storage_mode == "persisted_file_rows" and schema_row_count is not None:
            row_count_consistency = _file_row_count_consistency(
                schema_row_count, persisted_total_count
            )
        issue_scope = "full" if storage_mode == "persisted_file_rows" else "page"
        return SourceReadResult(
            datasource_id=datasource.id,
            datasource_name=datasource.name,
            datasource_type=datasource.type,
            table_name=row_table_name,
            table_ref=resolved_table_ref,
            columns=columns,
            rows=rows,
            total_count=matched_count,
            returned_count=len(rows),
            limit=limit,
            offset=offset,
            strategy=strategy or default_strategy,
            sampled=sampled,
            storage_mode=storage_mode,
            schema_summary={
                "schema_name": schema_name or (getattr(schema, "schema_name", None) if schema else None),
                "row_count": schema_row_count if schema else matched_count,
            },
            sampling_meta={
                "purpose": purpose,
                "source": "datasource_rows",
                "issue_scope": issue_scope,
                "issue_filter": issue_filter,
                "filtered_count": matched_count,
                **({"row_count_consistency": row_count_consistency} if row_count_consistency else {}),
                **(extra_sampling_meta or {}),
            },
            row_metadata=selected_metadata,
            issue_scope=issue_scope,
            filtered_count=matched_count,
        )

    async def _read_persisted_rows_if_available(
        self,
        *,
        datasource: DataSource,
        table_name: str,
        limit: Optional[int],
        offset: int,
        purpose: str,
        strategy: Optional[str],
        schema_name: Optional[str],
        table_ref: Optional[str],
        storage_mode: str,
        default_strategy: str,
        sampled: bool,
        extra_sampling_meta: Optional[Dict[str, Any]] = None,
        return_empty: bool = False,
        issue_filter: str = "all",
        include_issues: bool = True,
        include_metadata: bool = False,
        filters: Optional[list[dict[str, Any]]] = None,
        stratify_fields: Optional[list[str]] = None,
        sampling_seed: Optional[int] = None,
        keep_scope: Optional[dict[str, Any]] = None,
    ) -> Optional[SourceReadResult]:
        schema = await self._get_table_schema(
            datasource.id,
            table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        row_table_name, total_count = await self._resolve_persisted_row_table_name(
            datasource_id=datasource.id,
            schema=schema,
            table_name=table_name,
            table_ref=table_ref,
        )
        if total_count == 0 and not return_empty:
            return None
        quality_issue_rows = await load_quality_row_issues(
            self.db,
            project_id=int(datasource.project_id),
            datasource_id=int(datasource.id),
            table_name=str(
                getattr(schema, "table_name", None)
                or table_name
                or row_table_name
            ),
        ) if include_metadata else {}
        if include_metadata and issue_filter != "all":
            return await self._read_persisted_rows_by_issue(
                datasource=datasource,
                schema=schema,
                row_table_name=row_table_name,
                limit=limit,
                offset=offset,
                purpose=purpose,
                strategy=strategy,
                schema_name=schema_name,
                table_ref=table_ref,
                storage_mode=storage_mode,
                default_strategy=default_strategy,
                sampled=sampled,
                extra_sampling_meta=extra_sampling_meta,
                issue_filter=issue_filter,
                include_issues=include_issues,
                persisted_total_count=total_count,
                quality_issue_rows=quality_issue_rows,
            )
        normalized_filters = list(filters or [])
        filter_expression = build_jsonb_filter_expression(
            DatasourceRow.row_data, normalized_filters
        )
        # 数据源级行范围：排除条件 → 保留谓词（NULL 安全），与请求 filters 同层 AND。
        keep_expression: Any = None
        if keep_scope:
            keep_expression = build_keep_jsonb_expression(
                DatasourceRow.row_data,
                keep_scope.get("exclusions") or [],
                match_mode=keep_scope.get("match_mode") or "any",
            )
        has_filters = bool(normalized_filters) or keep_expression is not None
        requested_strategy = self._normalize_sampling_strategy(strategy)
        # 带过滤条件时不做代表性采样：过滤后的行集与原表 row_index 不再一一对应，
        # 按 row_index 抽样会失真，改为受控分页。
        should_representative_sample = (
            requested_strategy in REPRESENTATIVE_SAMPLING_STRATEGIES
            and int(offset or 0) == 0
            and limit is not None
            and not has_filters
        )
        representative_indices: Optional[List[int]] = None
        representative_candidate_count = total_count
        if should_representative_sample and limit is not None:
            sample_size = min(int(limit), total_count)
            if requested_strategy == "stratified":
                representative_candidate_count = min(
                    total_count,
                    max(sample_size * STRATIFIED_CANDIDATE_MULTIPLIER, 1_000),
                    MAX_STRATIFIED_CANDIDATE_ROWS,
                )
                representative_indices = _get_spread_indices(
                    total_count,
                    representative_candidate_count,
                )
            elif requested_strategy == "spread":
                representative_indices = _get_spread_indices(total_count, sample_size)
            else:
                # random and reservoir have the same uniform-without-replacement
                # result for a bounded sample. Select row indexes, then fetch only
                # those rows through the composite (datasource, table, row_index)
                # index instead of loading the full JSONB table into Python.
                # 给了 sampling_seed 就用局部 Random，保证同一份数据可复现同一批样本。
                index_rng = random.Random(sampling_seed) if sampling_seed is not None else random
                representative_indices = index_rng.sample(range(total_count), sample_size)
        base_where = [
            or_(
                DatasourceRow.row_state.is_(None),
                DatasourceRow.row_state != "deleted",
            ),
            DatasourceRow.datasource_id == datasource.id,
            DatasourceRow.table_name == row_table_name,
        ]
        if normalized_filters:
            base_where.append(filter_expression)
        if keep_expression is not None:
            base_where.append(keep_expression)
        if has_filters:
            filtered_count_result = await self.db.execute(
                select(func.count(DatasourceRow.id)).where(*base_where)
            )
            total_count = int(filtered_count_result.scalar_one())
        row_query = (
            select(DatasourceRow)
            .where(*base_where)
            .order_by(DatasourceRow.row_index)
        )
        if representative_indices is not None:
            # 抽样索引是活动行的排序位置，不是持久化物理行号；软删除/重导入后行号可稀疏。
            # 只在数据库中排名并返回有界样本ID，避免将全量JSON行拉进Python。
            ranked_rows = select(
                DatasourceRow.id.label("sample_id"),
                (func.row_number().over(order_by=(DatasourceRow.row_index, DatasourceRow.id)) - 1).label("sample_position"),
            ).where(*base_where).subquery()
            selected_ids = select(ranked_rows.c.sample_id).where(
                ranked_rows.c.sample_position.in_(representative_indices)
            )
            row_query = row_query.where(DatasourceRow.id.in_(selected_ids))
        else:
            row_query = row_query.offset(offset).limit(limit)
        rows_result = await self.db.execute(row_query)
        row_objects = list(rows_result.scalars().all())
        if representative_indices is not None and requested_strategy != "stratified":
            # 查询按活动行位置升序返回；恢复random/reservoir的抽样顺序，不能再按物理行号查找。
            rows_by_position = dict(zip(sorted(representative_indices), row_objects))
            row_objects = [rows_by_position[index] for index in representative_indices
                           if index in rows_by_position]
        rows = [decode_persisted_row(row.row_data, getattr(row, "source_row_ref", None)) for row in row_objects]
        # 平台行键（P0-2，2026-10-10）：只在**该表 schema 已声明**保留合成列时回填。
        # 声明由 `services/data_access_schema_cache.persist_connector_table_schemas`
        # 在文件/托管源上补齐（`services.synthetic_row_identity.with_row_key_column`）；
        # 未声明的存量表保持原样，读取契约不变（也让既有测试与消费方零感知）。
        if _schema_declares_row_key(schema):
            for row, row_object in zip(rows, row_objects):
                row.setdefault(
                    SYNTHETIC_ROW_KEY_FIELD,
                    str(getattr(row_object, "row_key", "") or "").strip(),
                )
        filtered_meta_rows = 0
        if purpose in DOWNSTREAM_PERSISTED_SAMPLE_PURPOSES:
            before_count = len(rows)
            rows = self._filter_downstream_metadata_rows(schema, rows)
            filtered_meta_rows = before_count - len(rows)
        candidate_count = len(rows)
        if should_representative_sample:
            rows, effective_strategy = self._apply_representative_sampling(
                rows,
                limit=limit,
                strategy=requested_strategy,
                stratify_fields=stratify_fields,
                seed=sampling_seed,
            )
        else:
            effective_strategy = requested_strategy
        columns = self._columns_from_schema(schema, rows)
        row_metadata = [
            merge_quality_issues(
                build_row_metadata(
                    schema,
                    decode_persisted_row(row.row_data, getattr(row, "source_row_ref", None)),
                    row_key=str(getattr(row, "row_key", "") or f"source:{datasource.id}:{row_table_name}:{row.row_index}"),
                    row_index=row.row_index,
                    include_issues=include_issues,
                ),
                [
                    *(quality_issue_rows.get(int(row.row_index)) or []),
                    *issues_from_source_row_ref(getattr(row, "source_row_ref", None)),
                ],
                include_issues=include_issues,
            )
            for row in row_objects[:len(rows)]
        ] if include_metadata else []
        resolved_table_ref = table_ref or (getattr(schema, "table_ref", None) if schema else table_name)
        schema_row_count = getattr(schema, "row_count", None) if schema else None
        row_count_consistency: Optional[Dict[str, Any]] = None
        if storage_mode == "persisted_file_rows" and schema_row_count is not None:
            row_count_consistency = _file_row_count_consistency(
                schema_row_count, total_count
            )
        return SourceReadResult(
            datasource_id=datasource.id,
            datasource_name=datasource.name,
            datasource_type=datasource.type,
            table_name=table_name,
            table_ref=resolved_table_ref,
            columns=columns,
            rows=rows,
            total_count=int(total_count),
            returned_count=len(rows),
            limit=limit,
            offset=offset,
            strategy=strategy or default_strategy,
            sampled=sampled,
            storage_mode=storage_mode,
            schema_summary={
                "schema_name": schema_name or (getattr(schema, "schema_name", None) if schema else None),
                "row_count": schema_row_count if schema else total_count,
            },
            sampling_meta={
                "purpose": purpose,
                "source": "datasource_rows",
                **({
                    "issue_scope": "page",
                    "issue_filter": issue_filter,
                } if include_metadata else {}),
                **({"filtered_metadata_rows": filtered_meta_rows} if filtered_meta_rows else {}),
                **({"sample_available": False} if total_count == 0 else {}),
                **({"row_count_consistency": row_count_consistency} if row_count_consistency else {}),
                **self._sampling_meta_patch(
                    requested_strategy=requested_strategy,
                    effective_strategy=effective_strategy,
                    candidate_count=(
                        representative_candidate_count
                        if representative_indices is not None
                        else candidate_count
                    ),
                    returned_count=len(rows),
                    storage_mode=storage_mode,
                    fallback_reason=None if should_representative_sample or requested_strategy else "连接器/分页读取未启用代表性采样，已按当前页读取。",
                    stratify_fields=stratify_fields,
                    seed=sampling_seed,
                ),
                **(extra_sampling_meta or {}),
            },
            row_metadata=row_metadata,
            issue_scope="page" if include_metadata else "none",
        )

    async def _count_file_rows(self, datasource_id: int, row_table_name: str) -> int:
        count_result = await self.db.execute(
            select(func.count(DatasourceRow.id)).where(
                or_(
                    DatasourceRow.row_state.is_(None),
                    DatasourceRow.row_state != "deleted",
                ),
                DatasourceRow.datasource_id == datasource_id,
                DatasourceRow.table_name == row_table_name,
            )
        )
        return int(count_result.scalar_one())

    @staticmethod
    def _filter_downstream_metadata_rows(
        schema: Optional[TableSchema],
        rows: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        if not rows:
            return rows
        schema_columns = [item for item in (getattr(schema, "columns", None) or []) if isinstance(item, dict)]
        if not schema_columns:
            return rows
        schema_names = {
            str(item.get("name") or item.get("column_name") or "").strip()
            for item in schema_columns
            if str(item.get("name") or item.get("column_name") or "").strip()
        }
        schema_display_names = {
            str(item.get("display_name") or item.get("comment") or item.get("description") or "").strip()
            for item in schema_columns
            if str(item.get("display_name") or item.get("comment") or item.get("description") or "").strip()
        }

        def metadata_score(row: Dict[str, Any]) -> tuple[int, int]:
            checked = 0
            matched = 0
            for key, value in row.items():
                if key not in schema_names:
                    continue
                text = str(value or "").strip()
                if not text:
                    continue
                checked += 1
                if text.lower() in SCHEMA_TYPE_TOKENS or text in schema_display_names:
                    matched += 1
            return checked, matched

        filtered: List[Dict[str, Any]] = []
        for row in rows:
            checked, matched = metadata_score(row)
            if checked >= 3 and matched / checked >= 0.7:
                continue
            filtered.append(row)
        return filtered

    async def lookup_api_source_key(
        self, *, project_id: int, datasource_id: int, table_name: str,
        column: str, value: Any, columns: list[str] | None = None,
        schema_name: str | None = None, table_ref: str | None = None,
    ) -> dict[str, Any] | None:
        datasource = await self._get_datasource(project_id, datasource_id)
        if datasource.type not in API_SOURCE_TYPES:
            return None
        table_name, schema_name, table_ref = await self._resolve_table_reference(
            datasource=datasource, table_name=table_name, schema_name=schema_name, table_ref=table_ref,
        )
        schema = await self._get_table_schema(datasource.id, table_name, schema_name=schema_name, table_ref=table_ref)
        allowed = set(self._columns_from_schema(schema, []))
        if {column, *(columns or [])} - allowed:
            raise BadRequestException('按键读取包含未知接口字段')
        config = await hydrate_datasource_config(
            self.db, project_id=project_id, connector_key=datasource.type,
            config=datasource.config, datasource_id=datasource.id,
        )
        connector = connector_manager.get_connector(datasource.type, config)
        try:
            observed = await self._await_with_query_timeout(connector.lookup_preview_key(table_name, column, value))
        finally:
            await connector.close()
        if observed is None:
            return None
        keep_scope = resolve_row_scope_from_config(datasource.config)
        rows = observed['rows']
        if keep_scope:
            exclusions = keep_scope.get('exclusions') or []
            scope_fields = {item['column'] for item in exclusions}
            scope_rows = [row for row in rows if scope_fields <= row.keys()]
            if len(scope_rows) != len(rows):
                observed = {**observed, 'complete': False}
            rows = [row for row in scope_rows if row_is_kept(
                row, exclusions, match_mode=keep_scope.get('match_mode') or 'any',
            )]
        if columns:
            projection = list(dict.fromkeys([*columns, column]))
            rows = [{field: row[field] for field in projection if field in row} for row in rows]
        return {**observed, 'rows': rows}

    async def _read_api_preview(
        self, *, datasource: DataSource, table_name: str, table_ref: str | None,
        schema_name: str | None, limit: int | None, offset: int, page_token: str | None,
        preview_actor_id: int | None, filters: list[dict[str, Any]], columns: list[str],
        order_by: list[dict[str, Any]] | None, keep_scope: dict[str, Any] | None,
        strategy: str | None, purpose: str, issue_filter: str, include_issues: bool,
        include_metadata: bool,
    ) -> SourceReadResult:
        from services.source_row_filter import validate_filters

        resource = table_name
        resolved_ref = table_ref or table_name
        try:
            schema = await self._get_table_schema(
                datasource.id, table_name, schema_name=schema_name, table_ref=table_ref,
            )
            validate_filters(filters)
            filters = [dict(item, column=item['column'].strip(), op=item['op'].strip().lower()) for item in filters]
            columns = list(dict.fromkeys(column.strip() for column in columns if column.strip()))
            allowed = set(self._columns_from_schema(schema, []))
            ordering = []
            for item in order_by or []:
                column = str(item.get('column') or '').strip()
                direction = str(item.get('direction') or 'asc').strip().lower()
                if not column or direction not in {'asc', 'desc'}:
                    raise BadRequestException('接口排序需要有效的字段和 asc/desc 方向')
                ordering.append({'column': column, 'direction': direction})
            if allowed:
                unknown = ({item['column'] for item in [*filters, *ordering]} | set(columns)) - allowed
                if unknown:
                    raise BadRequestException(f"接口预览包含未知字段: {', '.join(sorted(unknown))}")
            config = await hydrate_datasource_config(
                self.db, project_id=datasource.project_id, connector_key=datasource.type,
                config=datasource.config, datasource_id=datasource.id,
            )
            connector = connector_manager.get_connector(datasource.type, config)
            try:
                page = await self._await_with_query_timeout(connector.preview_page(
                    resource, limit=limit, offset=offset, page_token=page_token,
                    scope={
                        'project': datasource.project_id,
                        'source': datasource.id,
                        'actor': preview_actor_id,
                        'table_ref': resolved_ref,
                        'purpose': purpose,
                        'row_scope': keep_scope,
                        'issue_filter': issue_filter,
                    },
                    filters=filters, columns=columns, order_by=ordering,
                    requires_local_rows=bool(keep_scope or include_metadata),
                ))
            finally:
                close = getattr(connector, 'close', None)
                if callable(close):
                    pending = close()
                    if inspect.isawaitable(pending):
                        await pending
        except AppException:
            raise
        except Exception as exc:
            if purpose not in {'preview', 'tool_preview'}:
                raise
            logger.warning("API 预览读取失败 datasource=%s type=%s", datasource.id, type(exc).__name__)
            raise AppException(502, {
                'code': 'api_preview_read_failed',
                'message': '接口数据暂时无法读取，请检查数据源连接或重试。',
            }) from exc

        rows = page.rows
        pagination = dict(page.pagination)
        source_total = page.total_count
        if filters and not page.filters_pushed_down:
            rows = apply_to_rows(rows, filters)
        if keep_scope:
            rows = [row for row in rows if row_is_kept(
                row, keep_scope.get('exclusions') or [], match_mode=keep_scope.get('match_mode') or 'any',
            )]
        row_metadata = []
        if include_metadata:
            pairs = []
            for index, row in enumerate(rows):
                metadata = build_row_metadata(
                    schema, row, row_index=offset + index,
                    row_key=f'source:{datasource.id}:{resolved_ref}:{offset + index}',
                    include_issues=include_issues, source='schema_validation_page',
                )
                if matches_issue_filter(metadata, issue_filter):
                    pairs.append((row, metadata))
            rows = [row for row, _ in pairs]
            row_metadata = [metadata for _, metadata in pairs]
        local_filter = bool(keep_scope or (filters and not page.filters_pushed_down) or issue_filter != 'all')
        if local_filter:
            pagination.update(total_count=None, total_known=False, supports_page_jump=False, filter_scope='current_page')
        if columns:
            rows = [{key: row[key] for key in columns if key in row} for row in rows]
        return SourceReadResult(
            datasource_id=datasource.id, datasource_name=datasource.name, datasource_type=datasource.type,
            table_name=table_name, table_ref=resolved_ref,
            columns=columns or page.columns or self._columns_from_schema(schema, rows), rows=rows,
            total_count=pagination['total_count'], returned_count=len(rows),
            limit=pagination['page_size'], offset=offset, strategy=strategy or 'live_query',
            sampled=purpose != 'preview', storage_mode='live_connector',
            schema_summary={
                'schema_name': schema_name or getattr(schema, 'schema_name', None),
                'row_count': getattr(schema, 'row_count', None),
            },
            pagination=pagination,
            sampling_meta={
                'purpose': purpose, 'source': 'live_connector', 'has_more': pagination['has_more'],
                'pagination_mode': pagination['mode'],
                'filter_scope': pagination['filter_scope'],
                'pushdown': {
                    'filters': ('client_side' if local_filter else 'server_side' if page.filters_pushed_down else 'none'),
                    'order_by': 'server_side' if page.sort_pushed_down else 'requested_but_skipped' if order_by else 'none',
                    'columns': 'projected' if page.columns_pushed_down else 'client_side' if columns else 'all',
                },
                **({'client_side_filter': True, 'filter_pushed_down': False,
                    'source_total_count': source_total} if local_filter else {}),
                **self._sampling_meta_patch(
                    requested_strategy=self._normalize_sampling_strategy(strategy),
                    effective_strategy='live_page', candidate_count=len(page.rows), returned_count=len(rows),
                    storage_mode='live_connector', fallback_reason='接口数据源按提供方分页契约读取。',
                ),
            },
            row_metadata=row_metadata, issue_scope='page' if include_metadata else 'none',
            filtered_count=len(rows) if include_metadata and issue_filter != 'all' else None,
        )

    async def _read_live_connector(self, **kwargs: Any) -> SourceReadResult:
        datasource = kwargs["datasource"]
        table_name = kwargs["table_name"]
        limit = kwargs["limit"]
        offset = kwargs["offset"]
        purpose = kwargs["purpose"]
        strategy = kwargs.get("strategy")
        order_by: list[dict[str, Any]] = list(kwargs.get("order_by") or [])
        columns_projection: list[str] = list(kwargs.get("columns") or [])
        sampling_seed = kwargs.get("sampling_seed")
        schema_name = kwargs.get("schema_name")
        table_ref = kwargs.get("table_ref")
        issue_filter = str(kwargs.get("issue_filter") or "all").strip().lower()
        include_issues = bool(kwargs.get("include_issues", True))
        include_metadata = bool(kwargs.get("include_metadata", False))
        filters: list[dict[str, Any]] = list(kwargs.get("filters") or [])
        keep_scope: Optional[dict[str, Any]] = kwargs.get("keep_scope")

        schema = await self._get_table_schema(
            datasource.id,
            table_name,
            schema_name=schema_name,
            table_ref=table_ref,
        )
        resolved_table_ref = table_ref or (getattr(schema, "table_ref", None) if schema else None) or table_name
        runtime_config = await hydrate_datasource_config(
            self.db,
            project_id=datasource.project_id,
            connector_key=datasource.type,
            config=datasource.config,
            datasource_id=datasource.id,
        )
        connector_config, preview_table_name, selected_schema = self._database_connector_read_target(
            datasource_type=datasource.type,
            datasource_config=runtime_config,
            table_name=table_name,
            resolved_table_ref=resolved_table_ref,
            schema_name=schema_name,
        )
        connector = connector_manager.get_connector(datasource.type, connector_config)
        if datasource.type == "postgresql" and selected_schema:
            setattr(connector, "schema", selected_schema)

        allowed_columns: set[str] = {
            str(col.get("name") or col.get("column_name") or "").strip()
            for col in (getattr(schema, "columns", None) or [])
            if isinstance(col, dict)
        }
        allowed_columns.discard("")

        # 受控过滤：结构化 filter → 安全 WHERE 下推（connector 支持时）或 Python 兜底
        connector_kwargs: dict[str, Any] = {
            "table_name": preview_table_name,
            "limit": limit,
            "offset": offset,
        }
        # 请求级 filters 与数据源级行范围（排除条件）都编译成"保留"两侧的 WHERE 片段，
        # 二者 AND 合并；数据源级规则先于请求条件生效，请求只能进一步收窄。
        where_parts: list[str] = []
        if filters:
            requested_where = build_sql_where(filters, allowed_columns)
            if requested_where:
                where_parts.append(requested_where)
        keep_where = ""
        if keep_scope:
            try:
                keep_where = build_keep_sql_where(
                    keep_scope.get("exclusions") or [],
                    allowed_columns,
                    match_mode=keep_scope.get("match_mode") or "any",
                )
            except Exception:
                # 正式扫描不能在范围契约失效时悄悄扩大到全表。
                if str(purpose).startswith("sync_") or purpose in {"tool_export", "tool_key_lookup"}:
                    raise
                keep_where = ""
            if keep_where:
                where_parts.append(keep_where)
        has_connector_filters = (
            bool(where_parts)
            and datasource.type not in API_SOURCE_TYPES
            and connector_supports_filters(connector.preview_data)
        )
        where_clause = " AND ".join(f"({part})" for part in where_parts)
        if has_connector_filters and where_clause:
            connector_kwargs["filters"] = where_clause

        order_by_clause, order_by_note = self._resolve_order_by_clause(
            order_by=order_by,
            allowed_columns=allowed_columns,
            has_filters=bool(filters) or bool(keep_scope),
            row_count=getattr(schema, "row_count", None),
            source_type=datasource.type,
        )
        if order_by_clause:
            connector_kwargs["order_by"] = order_by_clause
        projection = ""
        if columns_projection:
            try:
                projection = build_projection(
                    dialect_for_source_type(datasource.type), columns_projection, allowed_columns
                )
            except ValueError as exc:
                raise BadRequestException(str(exc)) from exc
            if projection != "*" and datasource.type not in API_SOURCE_TYPES and datasource.type != "mongodb":
                connector_kwargs["columns"] = projection

        requested_strategy_normalized = self._normalize_sampling_strategy(strategy)
        key_sampled: Optional[Dict[str, Any]] = None
        query_timed_out = False

        try:
            if (
                requested_strategy_normalized in {"spread", "random", "reservoir"}
                and datasource.type not in API_SOURCE_TYPES
            ):
                key_sampled = await self._read_live_key_sample(
                    connector=connector,
                    datasource=datasource,
                    schema=schema,
                    table_ref=resolved_table_ref,
                    limit=limit,
                    projection=projection,
                    where_clause=where_clause,
                    requested_strategy=requested_strategy_normalized,
                    sampling_seed=sampling_seed,
                )
            if key_sampled is None:
                raw_preview = await self._await_with_query_timeout(connector.preview_data(**connector_kwargs))
                preview = normalize_preview_result(raw_preview, limit=limit)
            else:
                preview = key_sampled["preview"]
        except asyncio.TimeoutError as exc:
            # 预览可返回带诊断的空页；发布扫描和样例试跑的空页意味着读取不确定，
            # 必须让调用方重试/失败，不能把一次慢查询记录成来源正常读完。
            if str(purpose).startswith("sync_") or purpose in {"mapping_rule_dry_run", "tool_export", "tool_key_lookup"}:
                raise TimeoutError(
                    f"来源查询超时: datasource={datasource.id}, table={resolved_table_ref}, offset={offset}"
                ) from exc
            query_timed_out = True
            preview = normalize_preview_result([], limit=limit)
            key_sampled = None
            order_by_note = order_by_note or "源库查询超时，已放弃本次下推并返回空页。"
        finally:
            close = getattr(connector, "close", None)
            if close:
                close_result = close()
                if inspect.isawaitable(close_result):
                    await close_result

        raw_rows = [dict(row) for row in (preview.rows or [])]
        # 受控过滤兜底：连接器未下推 WHERE 的源，对当前页做客户端过滤。
        # 此时 total_count / pagination 为未过滤近似值，sampling_meta 标注差异。
        filter_pushed_down = has_connector_filters and bool(connector_kwargs.get("filters"))
        if (filters or keep_scope) and not filter_pushed_down:
            if filters:
                raw_rows = apply_to_rows(raw_rows, filters)
            if keep_scope:
                exclusions = keep_scope.get("exclusions") or []
                match_mode = keep_scope.get("match_mode") or "any"
                raw_rows = [
                    row for row in raw_rows
                    if row_is_kept(row, exclusions, match_mode=match_mode)
                ]
        local_projection = bool(projection and projection != '*' and 'columns' not in connector_kwargs)
        raw_metadata = [
            build_row_metadata(
                schema,
                row,
                row_key=f"source:{datasource.id}:{resolved_table_ref}:{int(offset or 0) + index}",
                row_index=int(offset or 0) + index,
                include_issues=include_issues,
                source="schema_validation_page",
            )
            for index, row in enumerate(raw_rows)
        ] if include_metadata else []
        filtered_pairs = [
            (row, metadata)
            for row, metadata in zip(raw_rows, raw_metadata)
            if matches_issue_filter(metadata, issue_filter)
        ] if include_metadata else [(row, None) for row in raw_rows]
        rows = [row for row, _metadata in filtered_pairs]
        row_metadata = [metadata for _row, metadata in filtered_pairs if metadata is not None]
        if local_projection:
            rows = [{column: row[column] for column in columns_projection if column in row} for row in rows]
        columns = columns_projection if local_projection else list(preview.columns or self._columns_from_schema(schema, rows))
        # DB connectors return only current-page rows; normalize_preview_result
        # sets total_count=len(rows) which is just the page size, not the real
        # table row count. Use schema.row_count from fetch_schemas (which runs
        # SELECT COUNT(*) live per table) for the true total.
        total_count = preview.total_count
        if str(datasource.type or '').lower() not in API_SOURCE_TYPES and schema is not None and schema.row_count is not None:
            total_count = schema.row_count
        elif total_count is None:
            total_count = len(rows)

        return SourceReadResult(
            datasource_id=datasource.id,
            datasource_name=datasource.name,
            datasource_type=datasource.type,
            table_name=table_name,
            table_ref=resolved_table_ref,
            columns=columns,
            rows=rows,
            total_count=int(total_count),
            returned_count=len(rows),
            limit=limit,
            offset=offset,
            strategy=strategy or "live_query",
            sampled=purpose != "preview",
            storage_mode="live_connector",
            schema_summary={
                "schema_name": schema_name or (getattr(schema, "schema_name", None) if schema else None),
                "row_count": getattr(schema, "row_count", None) if schema else None,
            },
            sampling_meta={
                "purpose": purpose,
                "source": "live_connector",
                "has_more": bool(getattr(preview, "has_more", False)),
                "pushdown": {
                    "filters": "server_side" if filter_pushed_down else ("client_side" if filters or keep_scope else "none"),
                    "order_by": ("server_side" if order_by_clause else ("requested_but_skipped" if order_by else "none")),
                    "columns": ("client_side" if local_projection else "projected" if projection and projection != "*" else "all"),
                },
                **({"order_by_note": order_by_note} if order_by_note else {}),
                **({"query_timed_out": True} if query_timed_out else {}),
                **({
                    "issue_scope": "page",
                    "issue_filter": issue_filter,
                    "filtered_count": len(rows) if issue_filter != "all" else None,
                } if include_metadata else {}),
                **(
                    {"pagination_mode": "provider_cursor"}
                    if datasource.type in API_SOURCE_TYPES
                    else {}
                ),
                **(
                    {
                        "client_side_filter": True,
                        "filter_scope": "current_page",
                        "total_count_scope": "unfiltered_source",
                        "filter_pushed_down": False,
                    }
                    if filters and not filter_pushed_down
                    else {}
                ),
                **(
                    app_key_sampling_meta
                    if (app_key_sampling_meta := (key_sampled or {}).get("sampling_meta"))
                    else self._sampling_meta_patch(
                        requested_strategy=requested_strategy_normalized,
                        effective_strategy="live_page",
                        candidate_count=len(rows),
                        returned_count=len(rows),
                        storage_mode="live_connector",
                        fallback_reason=(
                            "分层抽样需要源端分组扫描，当前仅支持索引友好的主键区间随机/值域等距；"
                            "已退化为受控分页（可改用 filters 定向 + 分页）。"
                            if requested_strategy_normalized == "stratified"
                            else "在线数据源按受控分页读取（未在源端执行全表随机/排序）；"
                                 "如需代表性抽样请用随机主键抽样或对文件型源抽样。"
                        ),
                    )
                ),
            },
            row_metadata=row_metadata,
            issue_scope="page" if include_metadata else "none",
            filtered_count=len(rows) if include_metadata and issue_filter != "all" else None,
        )

    def _resolve_order_by_clause(
        self,
        *,
        order_by: list[dict[str, Any]],
        allowed_columns: set[str],
        has_filters: bool,
        row_count: Optional[int],
        source_type: str,
    ) -> tuple[str, Optional[str]]:
        """校验 ORDER BY 下推；无过滤且表很大时主动放弃（避免全表排序打源库）。"""
        if not order_by:
            return "", None
        max_rows = int(getattr(settings, "SOURCE_SAMPLE_ORDER_BY_MAX_ROWS", 200_000) or 200_000)
        if not has_filters and row_count is not None and int(row_count) > max_rows:
            return "", (
                f"该表约 {int(row_count)} 行，未带 filters 的排序可能触发全表排序，"
                f"已忽略 order_by（阈值 {max_rows} 行）；请先用 filters 收窄范围。"
            )
        try:
            dialect = dialect_for_source_type(source_type)
            clauses = build_order_by_clause(dialect, order_by, allowed_columns)
        except ValueError as exc:
            raise BadRequestException(str(exc)) from exc
        return clauses, None

    async def _await_with_query_timeout(self, awaitable: Any) -> Any:
        """给单次源库调用加超时护栏（驱动取消语义不同，超时统一降级为受控分页）。"""
        timeout = float(getattr(settings, "SOURCE_SAMPLE_QUERY_TIMEOUT_SECONDS", 15) or 15)
        if timeout <= 0:
            return await awaitable
        return await asyncio.wait_for(awaitable, timeout=timeout)

    async def _read_live_key_sample(
        self,
        *,
        connector: Any,
        datasource: DataSource,
        schema: Any,
        table_ref: str,
        limit: Optional[int],
        projection: str,
        where_clause: str,
        requested_strategy: str,
        sampling_seed: Optional[int],
    ) -> Optional[Dict[str, Any]]:
        """索引友好的主键抽样：MIN/MAX 主键 + seed 生成 key + 逐个索引 seek。

        - `random`/`reservoir` → 主键区间随机（可复现），`effective_strategy=random_key`；
        - `spread` → 主键值域等距（确定性），`effective_strategy=spread_key_range`。
        无单列整数主键、连接器不支持 execute_query、或源库报错时返回 None（如实降级为受控分页）。
        """
        if limit is None or int(limit) <= 0:
            return None
        if not hasattr(connector, "execute_query"):
            return None
        primary_key = is_integer_primary_key(schema)
        if not primary_key:
            return None
        max_seeks = max(1, int(getattr(settings, "SOURCE_RANDOM_KEY_MAX_SEEKS", 30) or 30))
        want = min(int(limit), max_seeks)
        dialect = dialect_for_source_type(datasource.type)
        projection_clause = projection or "*"
        try:
            bounds = await self._await_with_query_timeout(
                connector.execute_query(
                    build_min_max_sql(dialect, table_ref, primary_key, where_clause), limit=1
                )
            )
        except asyncio.TimeoutError:
            raise
        except Exception as exc:  # 源端方言/权限不支持时降级，不阻断预览
            logger.info("primary-key sampling bounds failed for %s.%s: %s", datasource.id, table_ref, exc)
            return None
        if not bounds:
            return None
        raw_min = (bounds[0] or {}).get("min_key")
        raw_max = (bounds[0] or {}).get("max_key")
        if raw_min is None or raw_max is None:
            return None
        try:
            min_key, max_key = int(raw_min), int(raw_max)
        except (TypeError, ValueError):
            return None

        random_seed = sampling_seed
        if requested_strategy == "spread":
            keys = generate_spread_keys(min_key, max_key, want)
            effective_strategy = "spread_key_range"
            reason = (
                f"按主键值域等距取 {len(keys)} 个 key（区间 {min_key}~{max_key}）后各做一次索引 seek；"
                "值域等距不等同于行数等距（数据分布不均时行间距会有差异）。"
            )
        else:
            keys = generate_random_keys(min_key, max_key, want, random_seed)
            effective_strategy = "random_key"
            reason = (
                f"主键区间随机（索引友好）：在 {min_key}~{max_key} 内抽 {len(keys)} 个 key 各做一次索引 seek；"
                "未执行全表随机排序。"
            )

        rows: list[Dict[str, Any]] = []
        seen: set[Any] = set()
        for key in keys:
            try:
                fetched = await self._await_with_query_timeout(
                    connector.execute_query(
                        build_key_seek_sql(dialect, table_ref, primary_key, key, projection_clause, where_clause),
                        limit=1,
                    )
                )
            except asyncio.TimeoutError:
                raise
            except Exception as exc:
                logger.info("primary-key seek failed for %s.%s key=%s: %s", datasource.id, table_ref, key, exc)
                continue
            for row in fetched or []:
                marker = row.get(primary_key)
                if marker in seen:
                    continue
                seen.add(marker)
                rows.append(dict(row))
            if len(rows) >= int(limit):
                break

        projected = projection and projection != "*"
        if projected:
            names = [name.strip() for name in projection.split(",") if name.strip()]
            rows = [{name: row.get(name) for name in names} for row in rows]
        preview = normalize_preview_result(rows, limit=limit)
        return {
            "preview": preview,
            "sampling_meta": {
                "requested_strategy": requested_strategy,
                "effective_strategy": effective_strategy,
                "selection_reason": reason,
                "storage_mode": "live_connector_key_sample",
                "primary_key": primary_key,
                "key_count": len(keys),
                "key_range": [min_key, max_key],
                "candidate_row_count": None,
                **({"random_seed": int(random_seed)} if random_seed is not None else {}),
                **({"keys_truncated_to": max_seeks} if int(limit) > max_seeks else {}),
                "selection_basis": "primary_key_value_domain",
                "projection": projected,
            },
        }

    @staticmethod
    def _database_connector_read_target(
        *,
        datasource_type: str,
        datasource_config: Optional[Dict[str, Any]],
        table_name: str,
        resolved_table_ref: str,
        schema_name: Optional[str],
    ) -> tuple[Dict[str, Any], str, Optional[str]]:
        config = dict(datasource_config or {})
        if datasource_type in SCHEMA_REF_PREVIEW_TYPES:
            return config, resolved_table_ref, None
        if datasource_type == "postgresql":
            schema_part = schema_name
            table_part = table_name
            if "." in resolved_table_ref:
                schema_part, table_part = resolved_table_ref.split(".", 1)
            if schema_part:
                config["schema"] = schema_part
            return config, table_part, schema_part
        return config, table_name, None
