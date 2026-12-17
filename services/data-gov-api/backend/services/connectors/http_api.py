"""Generic API datasource connector delegating protocol work to a Provider."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import logging
from typing import Any, Mapping, Optional

from app.config import settings
from app.exceptions import BadRequestException
from services.api_sources.preview_pagination import decode_page_token, encode_page_token, scope_digest
from services.api_sources.definitions import compile_provider_runtime_config
from services.api_sources.providers.generic_rest import GenericRestProvider
from services.api_sources.identity import split_api_provider_config
from services.connectors.base import BaseConnector, DataPreviewResult, TableSchema

logger = logging.getLogger(__name__)


class ApiEvidenceError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass
class ApiPreviewPage:
    columns: list[str]
    rows: list[dict[str, Any]]
    total_count: int | None
    pagination: dict[str, Any]
    filters_pushed_down: bool
    columns_pushed_down: bool
    sort_pushed_down: bool = False


class HttpApiConnector(BaseConnector):
    """Stable connector boundary for all HTTP/API providers."""

    def __init__(self, config: Any):
        super().__init__(config)
        self.provider_key, self._canonical_config, provider_config = split_api_provider_config(
            "http_api",
            self.config,
        )
        if self._canonical_config.get("provider_definition_snapshot") is not None:
            provider_config = compile_provider_runtime_config(self._canonical_config)
            self.provider_version = str(
                self._canonical_config.get("provider_version") or ""
            )
        elif self.provider_key:
            raise LookupError("API 数据源必须引用项目中配置的接口提供方定义")
        else:
            provider_config = dict(provider_config)
        # Transport/runtime settings belong to the stable ``http_api`` layer.
        # Pass them into the selected Provider without making them Provider
        # identity fields or requiring every Provider form to duplicate them.
        for config_key in ("timeout", "connect_timeout", "read_timeout", "verify_tls"):
            if config_key in self._canonical_config:
                provider_config[config_key] = self._canonical_config[config_key]
        for config_key, setting_name in (
            ("allowed_hosts", "API_SOURCE_ALLOWED_HOSTS"),
            ("allow_private_hosts", "API_SOURCE_PRIVATE_HOSTS"),
        ):
            configured = {
                host.strip().lower().rstrip(".")
                for host in str(getattr(settings, setting_name, "") or "").split(",")
                if host.strip()
            }
            if configured:
                provider_config[config_key] = configured
        self.provider_version = str(
            self._canonical_config.get("provider_version") or ""
        )
        self._provider = GenericRestProvider(provider_config)

    @property
    def provider(self) -> Any:
        return self._provider

    async def connect(self) -> bool:
        return bool(await self.provider.test_connection())

    async def discover_resources(self):
        """List remote resources without eagerly reading every schema."""
        return await self.provider.discover_resources()

    def build_source_access_grant(self, *, resource_id: str, expires_at: str) -> dict[str, Any]:
        grant = dict(self.provider.build_source_access_grant(
            resource_id=resource_id,
            expires_at=expires_at,
        ))
        # The generic connector identity is used for dispatch; the provider
        # identity remains explicit for adapter selection in data-sync.
        grant["connector_key"] = "http_api"
        grant["provider_key"] = self.provider_key
        grant["provider_version"] = self.provider_version or getattr(self.provider, "version", "")
        grant["runtime_kind"] = "declarative_rest_json"
        # Provider 可能在签发 grant 时把运行时解析结果写入 provider_config
        # （例如按工作表自动解析的默认 viewId）。优先保留该结果，不能再用
        # 原始 config 覆盖，否则同步侧会重新退回未解析视图。
        grant["provider_config"] = dict(
            grant.get("provider_config")
            or getattr(self.provider, "config", {})
            or {}
        )
        return grant

    async def certify_capabilities(self, resource_id: str) -> dict[str, Any]:
        certify = getattr(self.provider, "certify_capabilities", None)
        if not callable(certify):
            raise ValueError(
                f"API source provider {self.provider_key} does not support capability certification"
            )
        report = await certify(resource_id)
        if not isinstance(report, dict):
            raise ValueError("API source provider returned an invalid capability report")
        return report

    async def fetch_schemas(self) -> list[TableSchema]:
        resources = await self.provider.discover_resources()
        selected = self._selected_resource_ids()
        logger.info(
            "HttpApiConnector.fetch_schemas: discovered=%s selected=%s",
            len(resources),
            sorted(selected) if selected else "<none>",
        )
        if selected:
            resources = [r for r in resources if str(r.resource_id) in selected]
        semaphore = asyncio.Semaphore(8)
        per_resource_timeout = self._per_resource_timeout()

        async def fetch_one(resource):
            async with semaphore:
                return await asyncio.wait_for(
                    self.provider.fetch_schema(resource.resource_id),
                    timeout=per_resource_timeout,
                )

        # 单个工作表偶发慢响应不应拖垮整轮结构识别：为每个资源限定超时，
        # 并隔离异常，失败的表仅跳过，不阻断其余表的读取与持久化。
        results = await asyncio.gather(
            *(fetch_one(resource) for resource in resources),
            return_exceptions=True,
        )
        schemas: list[TableSchema] = []
        for resource, result in zip(resources, results):
            if isinstance(result, BaseException):
                logger.warning(
                    "API 数据源结构读取失败，已跳过 resource_id=%s: %s",
                    resource.resource_id,
                    result,
                )
                continue
            if result is None:
                continue
            table = self._to_table_schema(result)
            # 结构识别持久化的表注释应使用发现到的资源名（如工作表中文名），
            # 而不是 provider 配置里笼统的 resource_name。
            resource_name = str(getattr(resource, "name", "") or "").strip()
            if resource_name:
                table.comment = resource_name
            schemas.append(table)
        return schemas

    def _selected_resource_ids(self) -> set[str]:
        """Return the resource ids the user selected when connecting, if any.

        The datasource config keeps ``resource_id`` (single) or ``resource_ids``
        (multi-select) as a scope boundary so structure recognition and sync do
        not enumerate every resource the provider can discover.
        """
        config = dict(self._canonical_config or {})
        ids: list[str] = []
        single = config.get("resource_id")
        if single:
            ids.append(str(single))
        multi = config.get("resource_ids")
        if isinstance(multi, (list, tuple)):
            ids.extend(str(item) for item in multi if item)
        return {item for item in ids if item}

    def _per_resource_timeout(self) -> float:
        """Bound a single resource's schema read so one slow worksheet cannot
        stall the whole structure recognition round."""
        raw = self._canonical_config.get("timeout") if isinstance(self._canonical_config, dict) else None
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 30.0
        return max(15.0, min(value, 120.0))

    async def fetch_schema(self, table_name: str) -> Optional[TableSchema]:
        schema = await self.provider.fetch_schema(table_name)
        return self._to_table_schema(schema) if schema else None

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
    ) -> DataPreviewResult:
        if offset:
            raise ValueError("API source preview does not support offset; use provider cursor")
        page = await self.provider.preview(table_name, limit)
        rows = [dict(item.data) for item in page.records]
        # 列顺序走 provider 的字段绑定：字段 ID 在前、未绑定的原始 key 在后，
        # 避免「字段 ID」与「行数据的 alias」同一字段出现两列（明道云真机 2026-10-20）。
        preview_columns = getattr(self.provider, "preview_columns", None)
        columns = (
            preview_columns(table_name, rows)
            if callable(preview_columns)
            else (list(rows[0].keys()) if rows else [])
        )
        return DataPreviewResult(
            columns=columns,
            rows=rows,
            total_count=int(page.metadata.get("total") or len(rows)),
            has_more=bool(page.has_more),
        )

    async def lookup_preview_key(self, table_name: str, column: str, value: Any) -> dict[str, Any] | None:
        selected = self._selected_resource_ids()
        if selected and table_name not in selected:
            raise BadRequestException("接口资源不在数据源已绑定范围内")
        return await self.provider.lookup_preview_key(table_name, column, value)

    async def preview_page(
        self,
        table_name: str,
        *,
        limit: int | None,
        scope: Mapping[str, Any],
        offset: int = 0,
        page_token: str | None = None,
        filters: list[dict[str, Any]] | None = None,
        columns: list[str] | None = None,
        order_by: list[dict[str, Any]] | None = None,
        requires_local_rows: bool = False,
    ) -> ApiPreviewPage:
        selected = self._selected_resource_ids()
        if selected and table_name not in selected:
            raise BadRequestException("接口资源不在数据源已绑定范围内")
        page_size = min(max(int(limit or 100), 1), 1000)
        capabilities = self.provider.preview_capabilities(table_name)
        mode = capabilities["mode"]
        scope_key = scope_digest({
            "scope": scope,
            "resource": table_name,
            "configuration": self.provider.config,
            "page_size": page_size,
            "filters": filters,
            "columns": columns,
            "order_by": order_by,
            "local_rows": requires_local_rows,
        })
        if page_token is not None:
            if offset:
                raise BadRequestException("预览续页凭据不能与非零 offset 同时使用")
            position = decode_page_token(page_token, scope_key)
        elif mode == "page" and offset:
            if offset % page_size:
                raise BadRequestException("接口按页码读取时，offset 必须是 limit 的整数倍")
            position = {"page": offset // page_size + 1}
        elif mode == "offset" and offset:
            position = {"offset": offset}
        elif offset:
            raise BadRequestException("该接口不支持按 offset 跳页，请使用接口预览续页凭据")
        else:
            position = None

        position = dict(position or {})
        local_index = position.pop("local_index", 0)
        local_digest = position.pop("local_digest", None)
        filter_ops = capabilities["filter_operators"]
        filter_fields = capabilities.get('filter_fields')
        push_filters = bool(filters) and all(
            item['op'] in filter_ops and (filter_fields is None or item['op'] in filter_fields.get(item['column'], []))
            for item in filters
        )
        sortable_fields = capabilities['sortable_fields']
        push_sort = bool(order_by) and all(item['column'] in sortable_fields for item in order_by)
        push_columns = bool(columns) and capabilities["projection"] and not (
            requires_local_rows or (filters and not push_filters)
        )
        request = replace(
            self.provider.read_request(table_name, page_size=page_size),
            page_token=position,
            preview_filters=tuple(filters) if push_filters else (),
            preview_fields=tuple(columns) if push_columns else (),
            preview_sort=tuple(order_by) if push_sort else (),
            preview_query=True,
        )
        page = await self.provider.read_page(request)
        next_position = page.next_page_token
        if next_position and next_position == position:
            raise ValueError("接口重复返回同一续页位置")
        if page.has_more and not next_position:
            raise ValueError("接口报告仍有数据但未提供续页位置")
        if mode in {"page", "offset"} and len(page.records) > page_size:
            raise ValueError("接口返回行数超过所请求的分页大小")
        # 游标接口可能使用固定页大小。限制展示行数时，续页须先读完同一个源端页。
        index = local_index + page_size
        has_more = page.has_more
        more_basis = page.metadata.get("has_more_basis")
        if mode == "cursor" and (local_index or index < len(page.records)):
            records_digest = scope_digest({"rows": [item.data for item in page.records]})
            if local_index and local_digest != records_digest:
                raise BadRequestException({
                    "code": "api_preview_invalid_page_token",
                    "message": "接口当前页已发生变化，请返回第一页。",
                })
            if index < len(page.records):
                has_more = True
                more_basis = "current_response"
                next_position = {**position, "local_index": index, "local_digest": records_digest}
        rows = [dict(item.data) for item in page.records[local_index:index]]
        resume = encode_page_token(next_position, scope_key) if has_more else None
        total = page.metadata.get("total")
        local_filter = bool(filters) and not push_filters
        visible_total = None if local_filter else total
        return ApiPreviewPage(
            columns=self.provider.preview_columns(table_name, rows),
            rows=rows,
            total_count=visible_total,
            filters_pushed_down=push_filters,
            columns_pushed_down=push_columns,
            sort_pushed_down=push_sort,
            pagination={
                "mode": mode,
                "page_size": page_size,
                "has_more": has_more,
                "has_more_basis": more_basis,
                "total_count": visible_total,
                "total_known": visible_total is not None,
                "next_page_token": resume,
                "supports_page_jump": mode in {"page", "offset"} and visible_total is not None,
                "filter_scope": "current_page" if local_filter or not filter_ops else "server",
                "filter_operators": filter_ops,
                "filter_fields": filter_fields,
                "sortable_fields": sortable_fields,
                "projection_scope": "server" if push_columns or (not columns and capabilities["projection"]) else "current_page",
                "truncated": len(page.records) > page_size or (mode == "single" and total is not None and total > len(rows)),
            },
        )

    async def iter_pages(
        self,
        table_name: str,
        *,
        page_size: int = 1000,
        max_pages: int | None = 10_000,
        require_complete: bool = False,
        evidence: dict | None = None,
        filters: tuple = (),
        columns: tuple = (),
    ):
        """按 provider 分页游标遍历资源行（导出/脚本兜底取数用）。

        2026-11-01：AI 需要把 API 源全量行导出到工作区交给脚本处理；
        ``preview_data`` 只读首屏（明确不支持 offset），这里用 provider 的
        ``next_page_token`` 逐页推进，页面之间不重复、不跳页。
        """

        import dataclasses

        bounded_size = max(1, min(int(page_size or 1000), 5000))
        request = self.provider.read_request(table_name, page_size=bounded_size)
        if filters or columns:
            request = dataclasses.replace(request, preview_query=True, preview_filters=filters, preview_fields=columns)
        page = await self.provider.read_page(request)
        pages = 0
        row_count = 0
        expected_total = None
        seen_tokens: set[str] = set()
        while True:
            pages += 1
            rows = [dict(item.data) for item in (page.records or [])]
            row_count += len(rows)
            if evidence is not None:
                meta = page.metadata or {}
                evidence.update(pages_read=pages, rows_examined=row_count)
                if page.has_more and not rows:
                    raise ApiEvidenceError('api_empty_continuation', '接口返回空页却声明仍有后续记录')
                if meta.get("invalid_record_count"):
                    raise ApiEvidenceError('api_record_invalid', '接口分页中存在无法解析的记录')
                if not page.has_more:
                    evidence["read_complete"] = bool(meta.get("verified_page_end") or meta.get("total") is not None)
                    if require_complete and not evidence["read_complete"]:
                        raise ApiEvidenceError('api_end_unverified', '接口未提供可验证的分页结束依据')
            if require_complete or evidence is not None:
                total = (getattr(page, 'metadata', None) or {}).get('total')
                if total is not None:
                    reported_total = int(total)
                    if expected_total is not None and reported_total != expected_total:
                        raise ApiEvidenceError('api_total_changed', '接口分页期间报告的总行数发生变化')
                    expected_total = reported_total
                if not page.has_more and expected_total is not None and row_count != expected_total:
                    raise ApiEvidenceError('api_total_mismatch', '分页读取行数与接口报告总数不一致')
            yield rows
            if not page.has_more:
                return
            if not page.next_page_token:
                if require_complete or evidence is not None:
                    raise ApiEvidenceError('api_cursor_missing', '接口仍有数据，但没有返回下一页游标')
                return
            token = str(page.next_page_token)
            if (require_complete or evidence is not None) and token in seen_tokens:
                raise ApiEvidenceError('api_cursor_repeated', '接口重复返回同一分页游标')
            seen_tokens.add(token)
            if max_pages is not None and pages >= max(1, int(max_pages)):
                if require_complete:
                    raise ValueError("接口分页超出读取预算，未取得完整数据")
                if evidence is not None:
                    return
                logger.warning(
                    "API source iter_pages stopped at max_pages=%s table=%s",
                    max_pages,
                    table_name,
                )
                return
            request = dataclasses.replace(request, page_token=page.next_page_token)
            page = await self.provider.read_page(request)

    async def execute_query(
        self,
        query: str,
        params: tuple = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("API source connectors do not execute arbitrary queries")

    async def close(self):
        close = getattr(self.provider, "close", None)
        if callable(close):
            result = close()
            if hasattr(result, "__await__"):
                await result

    @staticmethod
    def _to_table_schema(schema: Any) -> TableSchema:
        columns = [
            {
                "name": field.field_id,
                "field_id": field.field_id,
                "source_key": field.source_key or field.field_id,
                "aliases": (
                    [field.source_key]
                    if field.source_key and field.source_key != field.field_id
                    else []
                ),
                "display_name": field.name,
                "type": field.normalized_type,
                "source_type": field.source_type,
                "nullable": field.nullable,
                "metadata": dict(field.metadata or {}),
            }
            for field in schema.fields
        ]
        return TableSchema(
            table_name=schema.resource_id,
            table_ref=schema.resource_id,
            comment=schema.name,
            columns=columns,
            primary_key=schema.identity_field or "id",
        )


__all__ = ["HttpApiConnector"]
