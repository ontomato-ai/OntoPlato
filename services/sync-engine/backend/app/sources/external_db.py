"""Bounded external-database source reader backed by the main platform.

关系型在线数据源的凭据只在主服务保存。data-sync 通过主服务内部接口
``/data-access/internal/source-rows/{datasource_id}/stream`` 分页读取源库行，
避免在数据同步服务里复制凭据与连接器实现。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Iterator
from uuid import uuid4

import httpx

from app.config import settings
from app.relation_join_projection import ProvenProjectedContext, projections_from_hops, same_projection
from app.sources.wire_values import decode_wire_value, encode_wire_value
from app.sync_diagnostics import SourceReadDiagnostics

logger = logging.getLogger(__name__)

# 平台内部固定小批；不暴露给用户，也不要求用户计算关系请求量。
# 每次流式请求携带的驱动行数：100 表规模下每行 fan-out 会产生大量 HTTP 往返，
# 提升到 1000 可把请求数降一个数量级（真机项目 590：49.7k 行/100 表同步 >21 分钟）。
_RELATION_CONTEXT_REQUEST_ROWS = 1000
_RELATION_CONTEXT_REQUEST_BYTES = 8 * 1024 * 1024
_SOURCE_PAGE_ROWS = 5000  # platform wire contract
# 这些预算只统计当前请求所选的候选数据。整表扫描、单键扇出等无法靠减少驱动行解决。
_SPLITTABLE_RELATION_BUDGET_CODES = frozenset({
    "relation_context_driver_rows_exceeded",
    "relation_context_candidate_rows_exceeded",
    "relation_context_candidate_bytes_exceeded",
    "relation_context_projection_candidate_rows_exceeded",
    "relation_context_projection_candidate_bytes_exceeded",
    "relation_context_row_budget_exceeded",
    "relation_context_byte_budget_exceeded",
})


class SourceReadError(RuntimeError):
    def __init__(self, message: str, *, code: str = "source_read_failed", retryable: bool = False,
                 restart_required: bool = False, source_revision: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.failure_domain = "source_read"
        self.restart_required = restart_required
        self.source_revision = source_revision


_CURSOR_PREFIX = "external-cursor:"


class ExternalDatabaseSourceReader:
    def __init__(
        self,
        *,
        main_api_base: str,
        service_token: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        base = str(main_api_base or "").strip().rstrip("/")
        if not base:
            raise ValueError("MAIN_BACKEND_API_BASE 未配置，无法读取外部数据源")
        self.base_url = f"{base}/data-access/internal/source-rows"
        self.service_token = str(service_token or "")
        # 测试注入用（httpx.MockTransport）；生产为 None。
        self._transport = transport
        self.source_cursor: dict[str, Any] | None = None
        self.candidate_cursor: dict[str, Any] = {}
        self._scan_identity: dict[str, Any] = {}
        if not self.service_token:
            raise ValueError("DATA_SYNC_INTERNAL_TOKEN 未配置，无法读取外部数据源")

    def _fetch_page(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        batch_size: int,
        after_row_index: int,
        fields: list[str] | None = None,
        table_ref: str | None = None,
        schema_name: str | None = None,
        source_cursor: dict[str, Any] | None = None,
        read_context: dict[str, Any] | None = None,
        client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        attempts = max(1, int(getattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 5)))
        backoff = max(0.0, float(getattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 1.0)))
        request_id = uuid4().hex
        endpoint = f"{self.base_url}/{int(datasource_id)}/stream"
        diagnostic = SourceReadDiagnostics(
            operation="外部数据源分页读取", endpoint=endpoint, project_id=project_id,
            datasource_id=datasource_id, table=table_name, secrets=(self.service_token,),
            **{"游标": after_row_index, "请求行数": batch_size},
        )
        started = time.monotonic()
        for attempt in range(attempts):
            attempt_started = time.monotonic()
            response = None
            phase = "连接主服务 / 等待分页响应"
            try:
                request_client = client or httpx.Client(
                    timeout=httpx.Timeout(300.0, connect=10.0), transport=self._transport,
                )
                try:
                    response = request_client.post(
                        endpoint,
                        headers={"X-Data-Sync-Token": self.service_token},
                        json={
                            "project_id": int(project_id), "table_name": str(table_name),
                            "batch_size": int(batch_size), "after_row_index": int(after_row_index),
                            "fields": list(fields or []), "table_ref": table_ref,
                            "schema_name": schema_name, "source_cursor": source_cursor,
                            "read_context": read_context or {}, "request_id": request_id,
                        },
                    )
                finally:
                    if client is None:
                        request_client.close()
                if response.status_code in {429, 500, 502, 503, 504}:
                    response.raise_for_status()
                phase = "解析主服务分页响应"
                # 永久 HTTP 错误只读取结构化错误元数据，避免泄露任意响应正文。
                if response.status_code >= 400:
                    try:
                        body = response.json()
                    except ValueError:
                        body = {}
                    detail = body.get("detail") if isinstance(body, dict) else None
                    detail = detail if isinstance(detail, dict) else {}
                    raise SourceReadError(
                        f"主服务来源读取接口 HTTP {response.status_code}"
                        + (f"；{detail.get('code')}" if detail.get("code") else "")
                        + ("；请发起新的标准同步批次重新读取，当前批次不能按旧快照续传"
                           if detail.get("restart_required") is True else "")
                        + (f"\n{detail.get('message')}" if detail.get("message") else ""),
                        code=str(detail.get("code") or "source_read_failed"),
                        retryable=detail.get("retryable") is True and not detail.get("restart_required"),
                        restart_required=detail.get("restart_required") is True,
                    )
                body = response.json()
                if not isinstance(body, dict):
                    raise SourceReadError("主服务返回了无效分页载荷")
                if body.get("success") is False:
                    detail = body.get("detail") if isinstance(body.get("detail"), dict) else {}
                    raise SourceReadError(
                        str(detail.get("code") or "来源读取失败")
                        + ("；请发起新的标准同步批次重新读取，当前批次不能按旧快照续传"
                           if detail.get("restart_required") is True else "")
                        + "\n" + str(detail.get("message") or body.get("message") or "来源读取失败"),
                        code=str(detail.get("code") or "source_read_failed"),
                        retryable=detail.get("retryable") is True and not detail.get("restart_required"),
                        restart_required=detail.get("restart_required") is True,
                    )
                data = body.get("data")
                if not isinstance(data, dict):
                    raise SourceReadError("主服务返回了无效分页载荷")
                return data
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                status = response.status_code if response is not None else None
                diagnostic.record(exc, attempt=attempt + 1, elapsed=time.monotonic() - attempt_started,
                                  phase=phase, status=status)
                retryable = isinstance(exc, httpx.TransportError) or (
                    isinstance(exc, httpx.HTTPStatusError) and status in {429, 500, 502, 503, 504}
                ) or (isinstance(exc, SourceReadError) and exc.retryable and (status is None or status < 400))
                if not retryable or attempt + 1 >= attempts:
                    report = diagnostic.failure(exc, label="读取外部数据源失败", elapsed=time.monotonic() - started)
                    failure = SourceReadError(str(report), code=getattr(exc, "code", "source_read_failed"),
                                              retryable=getattr(exc, "retryable", retryable))
                    failure.source_read_boundary = {
                        "datasource_id": datasource_id, "source_table": table_name,
                        "after_row_index": after_row_index,
                        "restart_required": isinstance(exc, SourceReadError) and getattr(exc, "restart_required", False),
                    }
                    raise failure from exc
                time.sleep(min(30.0, backoff * (2 ** attempt)))

    def iter_rows(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        storage: str = "external_source",
        after_row_index: int = -1,
        after_row_key: str | None = None,
        batch_size: int = 1_000,
        incremental_data_revision_id: int | None = None,
        include_deleted: bool = False,
        fields: list[str] | None = None,
        table_ref: str | None = None,
        schema_name: str | None = None,
        read_context: dict[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        storage_mode = str(storage or "external_source").strip().lower()
        if storage_mode != "external_source":
            raise ValueError(f"ExternalDatabaseSourceReader 不支持 storage={storage_mode}")
        size = min(_SOURCE_PAGE_ROWS, max(1, int(batch_size)))
        self._scan_identity = {"project_id": int(project_id), "datasource_id": int(datasource_id),
                               "table_name": str(table_name), "table_ref": table_ref, "schema_name": schema_name}
        current_row_index = int(after_row_index)
        if after_row_key:
            if not after_row_key.startswith(_CURSOR_PREFIX):
                raise SourceReadError("来源检查点没有可恢复快照游标，需重新开始扫描", code="source_scan_restart_required")
            self.source_cursor = json.loads(after_row_key[len(_CURSOR_PREFIX):])
        with httpx.Client(timeout=httpx.Timeout(300.0, connect=10.0), transport=self._transport) as client:
          while True:
            page = self._fetch_page(
                project_id=project_id,
                datasource_id=datasource_id,
                table_name=table_name,
                batch_size=size,
                after_row_index=current_row_index,
                fields=fields,
                table_ref=table_ref,
                schema_name=schema_name,
                source_cursor=self.source_cursor,
                read_context=read_context,
                client=client,
            )
            if page.get("wire_contract") != "source-values/v2":
                raise SourceReadError("来源行协议不匹配，要求 source-values/v2", code="source_wire_contract_invalid")
            page_cursor = page.get("source_cursor")
            if isinstance(page_cursor, dict):
                self.source_cursor = dict(page_cursor)
                self.candidate_cursor = dict(page_cursor)
            rows = [item for item in (page.get("rows") or []) if isinstance(item, dict)]
            if not rows:
                if page.get("has_more"):
                    raise SourceReadError("来源返回空页但声明还有数据", code="source_page_no_progress")
                break
            for page_index, row in enumerate(rows):
                row_index = int(row["row_index"])
                if row_index <= current_row_index:
                    raise SourceReadError("来源行游标未前进", code="source_page_no_progress")
                current_row_index = max(current_row_index, row_index)
                self.source_cursor = dict(page_cursor) if isinstance(page_cursor, dict) else None
                if self.source_cursor is not None:
                    self.source_cursor["position"] = row_index + 1
                    if (read_context or {}).get('identity_anchor'):
                        self.source_cursor['identity_anchor'] = read_context['identity_anchor']
                    self.candidate_cursor = dict(self.source_cursor)
                yield {
                    "row_key": (_CURSOR_PREFIX + json.dumps(self.source_cursor, sort_keys=True, separators=(",", ":")))
                    if self.source_cursor else str(row_index),
                    "row_index": row_index,
                    **({'identity_group_count': row['identity_group_count']} if row.get('identity_group_count') else {}),
                    "data": decode_wire_value(dict(row.get("row_data") or {}), row.get("wire_types")),
                    "row_hash": row.get("row_hash"),
                    "row_version": row.get("row_version"),
                    "data_revision_id": row.get("data_revision_id"),
                    "row_state": row.get("row_state") or "active",
                    "page_end": page_index + 1 == len(rows),
                }
            if not page.get("has_more"):
                break

    def close(self) -> None:
        if not self.source_cursor:
            return
        try:
            with httpx.Client(timeout=15.0, transport=self._transport) as client:
                datasource_id = self._scan_identity.get("datasource_id")
                payload = {key: value for key, value in self._scan_identity.items() if key != "datasource_id"}
                client.post(f"{self.base_url}/{datasource_id}/close", headers={"X-Data-Sync-Token": self.service_token},
                            json={**payload, "source_cursor": self.source_cursor})
        except httpx.HTTPError:
            logger.warning("source snapshot close failed; server TTL will release it", exc_info=True)
        finally:
            self.source_cursor = None

    def resolve_relation_contexts(
        self,
        *,
        project_id: int,
        row_indices: list[int],
        relation_specs: list[dict[str, Any]],
        batch_size: int = 1_000,
        max_fanout_per_row: int | None = None,
        max_context_rows: int | None = None,
        max_context_bytes: int | None = None,
        driver_rows: dict[int, dict[str, Any]] | None = None,
    ) -> dict[int, dict[str, list[dict[str, dict[str, Any]]]]]:
        """多表关系上下文：把本批驱动行交给平台，由平台在源库做有界只读 JOIN。

        在线关系型数据源的行不落平台库、凭据也只在平台，data-sync 只按表单表分页读取，
        所以「连接条件里存在两张非驱动表之间的边 / 端点引用了非直连表字段」这类多表关系
        必须由平台侧解析（与 PostgresSourceReader 的输出契约完全一致）。
        """

        indices = list(dict.fromkeys(int(index) for index in (row_indices or [])))
        if not indices or not relation_specs:
            return {}
        supplied = {
            int(index): dict(row)
            for index, row in (driver_rows or {}).items()
            if isinstance(row, dict)
        }
        if not any(index in supplied for index in indices):
            raise RuntimeError(
                "解析外部数据源多表关系需要本批驱动行的字段值，但调用方未提供 driver_rows"
            )
        datasource_id = int(relation_specs[0].get("driver_datasource_id") or 0)
        if datasource_id <= 0:
            raise RuntimeError("关系上下文缺少驱动数据源（driver_datasource_id）")
        # 调用方明确要求聚合结果时仍走 NDJSON 流，
        # 只是在这里聚合成旧契约；不再调用旧的整批 /relation-contexts 接口。
        merged: dict[int, dict[str, list[dict[str, dict[str, Any]]]]] = {}
        request_rows = _RELATION_CONTEXT_REQUEST_ROWS
        for start in range(0, len(indices), request_rows):
            chunk = indices[start:start + request_rows]
            for event in self.iter_relation_contexts(
                project_id=int(project_id),
                row_indices=chunk,
                relation_specs=relation_specs,
                driver_rows=supplied,
                batch_size=int(batch_size),
            ):
                try:
                    row_index = int(event.get("row_index"))
                except (TypeError, ValueError):
                    continue
                relationship_key = str(event.get("relationship_key") or "").strip()
                context = event.get("context")
                if not relationship_key or not isinstance(context, dict):
                    continue
                merged.setdefault(row_index, {}).setdefault(relationship_key, []).append(context)
        return merged

    def iter_relation_contexts(
        self,
        *,
        project_id: int,
        row_indices: list[int],
        relation_specs: list[dict[str, Any]],
        driver_rows: dict[int, dict[str, Any]],
        batch_size: int = 1_000,
    ):
        """逐事件消费 v2 流并校验身份、序号与完成计数，部分交付后拒绝自动重放。

        平台按候选页读取、逐条返回 NDJSON；这里逐事件 yield，不把整批上下文放进内存。
        在线数据库和投影关系通过同一协议读取。投影关系额外校验冻结计划和逐行匹配证明。
        """

        indices = list(dict.fromkeys(int(index) for index in (row_indices or [])))
        if not indices or not relation_specs:
            return
        datasource_id = int(relation_specs[0].get("driver_datasource_id") or 0)
        if datasource_id <= 0:
            raise RuntimeError("关系上下文缺少驱动数据源（driver_datasource_id）")
        if any(projections_from_hops(spec.get("joins")) for spec in relation_specs):
            groups: dict[tuple[int, str], list[dict[str, Any]]] = {}
            for spec in relation_specs:
                source = (int(spec.get("driver_datasource_id") or 0), str(spec.get("driver_table") or ""))
                groups.setdefault(source, []).append(spec)
            if len(groups) > 1:
                for specs in groups.values():
                    yield from self.iter_relation_contexts(project_id=project_id, row_indices=indices,
                                                           relation_specs=specs, driver_rows=driver_rows,
                                                           batch_size=batch_size)
                return
        expected_proof = {}
        for spec in relation_specs:
            if projections := projections_from_hops(spec.get("joins")):
                key = str(spec.get("relationship_key") or "")
                if not key or key in expected_proof:
                    raise SourceReadError("关系投影缺少唯一关系标识", code="join_projection_invalid")
                expected_proof[key] = projections
        # The source contract accepts at most 50 specs per request.
        if len(relation_specs) > 50:
            for start in range(0, len(relation_specs), 50):
                yield from self.iter_relation_contexts(project_id=project_id, row_indices=indices,
                    relation_specs=relation_specs[start:start + 50], driver_rows=driver_rows, batch_size=batch_size)
            return
        payload_base = {
            "project_id": int(project_id),
            "driver_table": str(relation_specs[0].get("driver_table") or ""),
            "relation_specs": [dict(spec) for spec in relation_specs],
            "batch_size": min(_SOURCE_PAGE_ROWS, max(1, int(batch_size))),
        }
        # 平台内部固定小批对流式请求同样生效：驱动行多/宽时
        # 不把整个 source_batch 塞进一个 NDJSON 请求，按固定小批开流。
        request_rows = _RELATION_CONTEXT_REQUEST_ROWS
        attempts = max(1, int(getattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 5)))
        backoff = max(0.0, float(getattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 1.0)))
        endpoint = f"{self.base_url}/{datasource_id}/relation-contexts/stream"

        def stream_chunk(chunk: list[int]):
            chunk_indices = set(chunk)
            expected_projected_results = {(index, key) for index in chunk for key in expected_proof}
            if expected_proof and any(not isinstance(driver_rows.get(index), dict) for index in chunk):
                raise SourceReadError("关系投影需要当前批次的所有驱动行", code="join_projection_driver_rows_missing")
            driver_payload = {str(index): wire_rows[index][0] for index in chunk if index in wire_rows}
            row_types = {str(index): wire_rows[index][1] for index in chunk if index in wire_rows}
            payload = {
                **payload_base,
                "request_id": uuid4().hex,
                "driver_rows": driver_payload,
                "driver_wire_types": row_types,
                "source_cursor": self.source_cursor,
            }
            role = payload_base["driver_table"]
            source = (relation_specs[0].get("table_sources") or {}).get(role) or {}
            diagnostic = SourceReadDiagnostics(
                operation="解析来源多表关系", endpoint=endpoint, project_id=project_id,
                datasource_id=datasource_id, table=source.get("table_name") or role, secrets=(self.service_token,),
                **{"驱动行首尾索引": f"{chunk[0]}..{chunk[-1]}", "请求驱动行数": len(chunk),
                   "关系键": ", ".join(str(spec.get("relationship_key") or "") for spec in relation_specs)},
            )
            started = time.monotonic()
            delivered = 0

            def _iter_chunk_events():
                nonlocal delivered, phase, status, received
                seen_meta = False
                seen_projected = set()
                sequence = 0
                with httpx.Client(timeout=httpx.Timeout(300.0, connect=10.0), transport=self._transport) as client, client.stream(
                    "POST",
                    endpoint,
                    headers={"X-Data-Sync-Token": self.service_token},
                    json=payload,
                ) as response:
                    status = response.status_code
                    if response.status_code in {429, 500, 502, 503, 504}:
                        raise httpx.HTTPStatusError(
                            f"HTTP {response.status_code}",
                            request=response.request,
                            response=response,
                        )
                    if response.status_code >= 400:
                        raise SourceReadError(
                            f"主服务来源读取接口 HTTP {response.status_code}"
                        )
                    phase = "读取主服务关系流"
                    for line in response.iter_lines():
                        text = str(line or "").strip()
                        if not text:
                            continue
                        try:
                            event = json.loads(text)
                        except ValueError as exc:
                            raise SourceReadError("关系上下文流返回无效 JSON（原始数据已省略）", code="relation_stream_invalid") from None
                        if not isinstance(event, dict):
                            raise SourceReadError("关系上下文事件不是对象", code="relation_stream_invalid")
                        event_type = str(event.get("type") or "")
                        if event_type == "meta":
                            if seen_meta or event.get("stream_contract") != "relation_context_stream/v2" or event.get("request_id") != payload["request_id"]:
                                raise SourceReadError("关系上下文流协议或请求身份不匹配", code="relation_stream_invalid")
                            if expected_proof and not same_projection(event.get("join_projection_proof"), expected_proof):
                                raise SourceReadError("主服务未确认冻结关系投影", code="join_projection_proof_invalid")
                            seen_meta = True
                        elif event_type == "context":
                            if (not seen_meta or event.get("sequence") != sequence + 1
                                    or event.get("request_id") != payload["request_id"]):
                                raise SourceReadError("关系上下文事件序号或请求身份不匹配", code="relation_stream_invalid")
                            projection_key = event.get("relationship_key")
                            if isinstance(projection_key, str) and projection_key in expected_proof:
                                verdict = event.get("join_projection_match")
                                index = event.get("row_index")
                                if (type(index) is not int or index not in chunk_indices or not isinstance(verdict, dict)
                                        or type(verdict.get("matched")) is not bool
                                        or type(verdict.get("driver_blank")) is not bool
                                        or (verdict["matched"] and verdict["driver_blank"])):
                                    raise SourceReadError("逐行关系投影结果无效", code="join_projection_match_invalid")
                                seen_projected.add((index, projection_key))
                            sequence += 1
                            received += 1
                            delivered = sequence
                            event["context"] = decode_wire_value(event.get("context"), event.get("wire_types"))
                            if isinstance(projection_key, str) and projection_key in expected_proof:
                                if not isinstance(event["context"], dict):
                                    raise SourceReadError("逐行关系投影缺少原始行", code="join_projection_match_invalid")
                                event["context"] = ProvenProjectedContext(event["context"], **{
                                    "matched": verdict["matched"], "driver_blank": verdict["driver_blank"],
                                })
                            yield event
                        elif event_type == "error":
                            phase = ("主服务读取源数据库失败"
                                     if event.get("code") == "relation_context_source_read_failed"
                                     else "主服务返回关系解析错误")
                            code = str(event.get("code") or "stream_error")
                            candidate_budget_error = code in _SPLITTABLE_RELATION_BUDGET_CODES
                            if candidate_budget_error and (not seen_meta or event.get("request_id") != payload["request_id"]):
                                raise SourceReadError("关系候选预算错误缺少有效请求身份", code="relation_stream_invalid")
                            revision_error = code in {"source_data_revision_missing", "source_data_revision_changed"}
                            source_revision = None
                            if (revision_error and type(event.get("datasource_id")) is int
                                    and isinstance(event.get("table_name"), str)
                                    and type(event.get("expected_revision")) is int
                                    and (event.get("observed_revision") is None or type(event["observed_revision"]) is int)):
                                source_revision = {key: event.get(key) for key in (
                                    "datasource_id", "table_name", "expected_revision", "observed_revision",
                                )}
                            detail = str(event.get("detail") or "")
                            if type(event.get("limit")) is int and type(event.get("observed")) is int:
                                detail += f"（上限 {event['limit']}，已观察到 {event['observed']}）"
                            raise SourceReadError(
                                f"{code}: {detail}", code=code,
                                retryable=not revision_error and event.get("retryable") is True,
                                source_revision=source_revision,
                            )
                        elif event_type == "done":
                            if not seen_meta or event.get("request_id") != payload["request_id"] or event.get("context_count") != sequence:
                                raise SourceReadError("关系上下文完成计数不一致", code="relation_stream_invalid")
                            if seen_projected != expected_projected_results:
                                raise SourceReadError("关系投影结果未覆盖所有驱动行", code="join_projection_match_incomplete")
                            return
                        else:
                            raise SourceReadError("未知关系上下文事件", code="relation_stream_invalid")
                    raise SourceReadError("关系流提前结束，未收到 done 完成标记", code="relation_stream_incomplete", retryable=True)

            for attempt in range(attempts):
                attempt_started = time.monotonic()
                received = 0
                status = None
                phase = "连接主服务 / 等待关系流响应"
                try:
                    yield from _iter_chunk_events()
                    return
                except (httpx.HTTPError, SourceReadError) as exc:
                    diagnostic.record(exc, attempt=attempt + 1, elapsed=time.monotonic() - attempt_started,
                                      phase=phase, status=status, received=received)
                    if isinstance(exc, SourceReadError) and exc.code in _SPLITTABLE_RELATION_BUDGET_CODES:
                        if not delivered and len(chunk) > 1:
                            logger.info("relation context request split project=%s datasource=%s driver_rows=%s code=%s",
                                        project_id, datasource_id, len(chunk), exc.code)
                            break
                        retryable = False
                    else:
                        retryable = isinstance(exc, httpx.TransportError) or (
                            isinstance(exc, httpx.HTTPStatusError) and status in {429, 500, 502, 503, 504}
                        ) or (isinstance(exc, SourceReadError) and exc.retryable)
                    # 驱动表游标不能证明全部关系表同快照；摘要相同也仅证明已交付前缀。
                    # 当前协议缺少全关系快照证明，部分输出后一律停止，避免混合来源版本。
                    if delivered:
                        retryable = False
                        diagnostic.context["恢复限制"] = "部分关系结果已输出，无法证明全部关系表同快照，不自动重放"
                    if not retryable or attempt + 1 >= attempts:
                        report = diagnostic.failure(exc, label="解析来源多表关系失败",
                                                    elapsed=time.monotonic() - started)
                        raise SourceReadError(str(report), code=getattr(exc, "code", "source_read_failed"),
                                              retryable=retryable,
                                              source_revision=getattr(exc, "source_revision", None)) from exc
                    time.sleep(min(30.0, backoff * (2 ** attempt)))

            # 失败的连接已经关闭，子批按原顺序顺次开流并各自校验协议与证明。
            # 按行数二分使额外请求有界，单行仍超预算时直接保留原错误。
            midpoint = len(chunk) // 2
            yield from stream_chunk(chunk[:midpoint])
            yield from stream_chunk(chunk[midpoint:])

        chunk, wire_rows, byte_count = [], {}, 0
        for index in indices:
            encoded = encode_wire_value(driver_rows[index]) if index in driver_rows else None
            size = len(json.dumps(encoded, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 32
            if chunk and (len(chunk) >= request_rows or byte_count + size > _RELATION_CONTEXT_REQUEST_BYTES):
                yield from stream_chunk(chunk)
                chunk, wire_rows, byte_count = [], {}, 0
            chunk.append(index)
            byte_count += size
            if encoded is not None:
                wire_rows[index] = encoded
        if chunk:
            yield from stream_chunk(chunk)


__all__ = ["ExternalDatabaseSourceReader"]


