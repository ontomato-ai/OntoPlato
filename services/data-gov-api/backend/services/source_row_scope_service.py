# -*- coding: utf-8 -*-
"""数据源「行范围」配置的读写与影响预览（MVP：存 data_sources.config.row_scope）。

口径（2026-10-31 用户拍板）：**前端以「排除」表达**——配置里存的是"要排除哪些行"，
读取层编译成"保留谓词"。本服务只负责配置的持久化、校验与影响预览，不参与过滤执行
（执行在 `SourceDataReader`，编译在 `services.source_row_scope`）。
"""

from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import BadRequestException, NotFoundException
from app.models import DataSource, DatasourceRow, TableSchema
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.source_row_scope import (
    RowScopeError,
    build_keep_jsonb_expression,
    normalize_exclusions,
    normalize_match_mode,
    resolve_row_scope_from_config,
    suggest_soft_delete_exclusion,
    validate_row_scope_columns,
)

ROW_SCOPE_CONFIG_KEY = "row_scope"


def _serialize(scope: Mapping[str, Any] | None) -> dict[str, Any]:
    if not scope:
        return {"enabled": False, "match_mode": "any", "exclusions": []}
    return {
        "enabled": True,
        "match_mode": scope.get("match_mode") or "any",
        "exclusions": list(scope.get("exclusions") or []),
    }


class SourceRowScopeService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _get_datasource(self, *, project_id: int, datasource_id: int) -> DataSource:
        datasource = await self.db.get(DataSource, int(datasource_id))
        if datasource is None or int(getattr(datasource, "project_id", 0) or 0) != int(project_id):
            raise NotFoundException("数据源不存在")
        return datasource

    async def validate_scope_config(self, *, datasource_id: int, config: Mapping[str, Any]) -> None:
        """Guard explicit config patches as well as the dedicated scope API."""
        scope = config.get(ROW_SCOPE_CONFIG_KEY)
        if not isinstance(scope, Mapping) or scope.get("enabled") is False:
            return
        try:
            exclusions = normalize_exclusions(scope.get("exclusions"))
            normalize_match_mode(scope.get("match_mode"))
            if exclusions:
                validate_row_scope_columns(exclusions, await self._known_columns(datasource_id=datasource_id))
        except RowScopeError as exc:
            raise BadRequestException(str(exc)) from exc

    async def get_scope(self, *, project_id: int, datasource_id: int) -> dict[str, Any]:
        """读取当前行范围配置，并给出每一张表的列清单与软删除预设建议。"""
        datasource = await self._get_datasource(project_id=project_id, datasource_id=datasource_id)
        raw = resolve_row_scope_from_config(getattr(datasource, "config", None))
        schema_rows = (
            await self.db.execute(
                select(TableSchema)
                .where(TableSchema.data_source_id == int(datasource_id))
                .order_by(TableSchema.table_name.asc())
            )
        ).scalars().all()
        tables: list[dict[str, Any]] = []
        for schema in schema_rows:
            columns = [
                {
                    "name": str(column.get("name") or "").strip(),
                    "type": str(column.get("type") or "").strip(),
                    "comment": str(column.get("comment") or "").strip(),
                }
                for column in (getattr(schema, "columns", None) or [])
                if isinstance(column, Mapping) and str(column.get("name") or "").strip()
            ]
            suggestion = suggest_soft_delete_exclusion(columns)
            tables.append(
                {
                    "table_name": str(getattr(schema, "table_name", "") or ""),
                    "table_ref": str(getattr(schema, "table_ref", "") or ""),
                    "schema_name": str(getattr(schema, "schema_name", "") or ""),
                    "row_count": int(getattr(schema, "row_count", 0) or 0),
                    "columns": columns,
                    "soft_delete_suggestion": suggestion,
                }
            )
        return {
            "datasource_id": int(datasource_id),
            "datasource_type": str(getattr(datasource, "type", "") or ""),
            "supports_exact_preview": str(getattr(datasource, "type", "") or "").lower()
            in LOCAL_STRUCTURED_SOURCE_TYPES,
            "scope": _serialize(raw),
            "tables": tables,
        }

    async def save_scope(
        self,
        *,
        project_id: int,
        datasource_id: int,
        payload: Mapping[str, Any],
        user_id: int | None = None,
    ) -> dict[str, Any]:
        """保存行范围配置。列名必须真实存在于该数据源任一表（防手填错列）。"""
        datasource = await self._get_datasource(project_id=project_id, datasource_id=datasource_id)
        enabled = bool(payload.get("enabled", True))
        try:
            exclusions = normalize_exclusions(payload.get("exclusions"))
            match_mode = normalize_match_mode(payload.get("match_mode"))
        except RowScopeError as exc:
            raise BadRequestException(str(exc)) from exc
        if not exclusions:
            enabled = False
        known_columns = await self._known_columns(datasource_id=datasource_id)
        try:
            validate_row_scope_columns(exclusions, known_columns)
        except RowScopeError as exc:
            raise BadRequestException(str(exc)) from exc
        config = dict(getattr(datasource, "config", None) or {})
        config[ROW_SCOPE_CONFIG_KEY] = {
            "enabled": enabled,
            "match_mode": match_mode,
            "exclusions": exclusions,
        }
        datasource.config = config
        self.db.add(datasource)
        # 统一变更入口：与 AI 工具共用 apply_row_scope，自动完成 scope_hash/revision/失效/提醒。
        from services.ontology_modeling_scope import OntologyModelingScopeService

        applied = await OntologyModelingScopeService(self.db).apply_row_scope(
            project_id=project_id,
            datasource_id=datasource_id,
            row_scope=(
                {"enabled": enabled, "match_mode": match_mode, "exclusions": exclusions}
                if enabled and exclusions
                else None
            ),
            user_id=user_id,
            reason=str(payload.get("reason") or ""),
        )
        await self.db.commit()
        await self.db.refresh(datasource)
        return {
            **_serialize(resolve_row_scope_from_config(datasource.config)),
            "changed": applied["changed"],
            "scope_hash": applied["scope_hash"],
            "revision": applied["revision"],
            "invalidations": applied["invalidations"],
            "reminders": applied["reminders"],
        }

    async def preview_impact(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        exclusions: Any,
        match_mode: Any = None,
    ) -> dict[str, Any]:
        """影响预览：该表在"排除前/排除后"各多少行。

        文件型数据源行全量落在平台库，可给出**精确**行数；在线关系型只存元数据+采样，
        不做全表 COUNT（会对客户库产生重查询），返回 `exact=False` 并说明原因。
        """
        datasource = await self._get_datasource(project_id=project_id, datasource_id=datasource_id)
        try:
            normalized = normalize_exclusions(exclusions)
            mode = normalize_match_mode(match_mode)
        except RowScopeError as exc:
            raise BadRequestException(str(exc)) from exc
        schema = (
            await self.db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id == int(datasource_id),
                    TableSchema.table_name == table_name,
                )
            )
        ).scalars().first()
        if schema is None:
            raise NotFoundException("表不存在")
        datasource_type = str(getattr(datasource, "type", "") or "").lower()
        if datasource_type not in LOCAL_STRUCTURED_SOURCE_TYPES:
            return {
                "table_name": table_name,
                "exact": False,
                "before": None,
                "after": None,
                "excluded": None,
                "note": "在线关系型数据源不落全量行，未执行全表 COUNT；过滤会在读取 SQL 里下推。",
            }
        row_table_name = str(getattr(schema, "table_name", "") or table_name)
        base_where = [
            DatasourceRow.datasource_id == int(datasource_id),
            DatasourceRow.table_name == row_table_name,
            func.coalesce(DatasourceRow.row_state, "active") != "deleted",
        ]
        before = int(
            (
                await self.db.execute(
                    select(func.count(DatasourceRow.id)).where(*base_where)
                )
            ).scalar_one()
            or 0
        )
        if not normalized:
            return {
                "table_name": row_table_name,
                "exact": True,
                "before": before,
                "after": before,
                "excluded": 0,
            }
        keep_expression = build_keep_jsonb_expression(
            DatasourceRow.row_data, normalized, match_mode=mode
        )
        after = int(
            (
                await self.db.execute(
                    select(func.count(DatasourceRow.id)).where(*base_where, keep_expression)
                )
            ).scalar_one()
            or 0
        )
        return {
            "table_name": row_table_name,
            "exact": True,
            "before": before,
            "after": after,
            "excluded": max(0, before - after),
        }

    async def _known_columns(self, *, datasource_id: int) -> set[str]:
        schemas = (
            await self.db.execute(
                select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
            )
        ).scalars().all()
        columns: set[str] = set()
        for schema in schemas:
            for column in (getattr(schema, "columns", None) or []):
                if isinstance(column, Mapping):
                    name = str(column.get("name") or "").strip()
                    if name:
                        columns.add(name)
        return columns
