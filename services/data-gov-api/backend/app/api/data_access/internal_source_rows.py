"""Internal bounded page read for external database sources consumed by data-sync.

关系型在线数据源只在平台保存元数据、Schema 和受控采样，凭据不离开平台。
data-sync 的 ReleaseBatch 管道通过本接口分页读取源库行，替代直连源库。
"""

from __future__ import annotations

import hmac
import json
import logging
import uuid
from contextlib import aclosing
from time import monotonic
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import DataSource
from app.schemas_base import BaseResponse
from services.datasource_types import DATABASE_SOURCE_TYPES, RELATION_CONTEXT_SOURCE_TYPES
from services.connector_manager import connector_manager
from services.source_data_reader import SourceDataReader
from services.source_wire_values import WIRE_CONTRACT, SourceWireValueError, encode_wire_value, decode_wire_value
from services.source_scan_sessions import NativeSourceScan, SourceScanError, scan_fingerprint, source_scan_sessions
from services.source_scan_owner import ensure_owner, forward_to_owner
from services.source_read_limiter import source_read_slot

router = APIRouter(prefix="/internal/source-rows", tags=["内部来源行读取"])
logger = logging.getLogger(__name__)


def _relation_context_default(key: str) -> int:
    """平台请求默认值跟随内部硬上限（运维可用 env 调整，data-sync 不再逐批下发）。"""

    from services.source_relation_contexts import current_limits

    return int(current_limits()[key])


def _json_native(value: Any) -> Any:
    """Convert connector-native values into JSON-native wire values.

    Decimal 使用精确文本、容器递归保持形状；正式来源接口还返回 wire_types，
    接收方按 source-values/v2 还原类型，避免浮点舍入和二进制歧义。
    """
    return encode_wire_value(value)[0]


class SourceRowsPageRequest(BaseModel):
    project_id: int = Field(gt=0)
    table_name: str = Field(min_length=1, max_length=500)
    batch_size: int = Field(default=1000, ge=1, le=5000)
    after_row_index: int = Field(default=-1, ge=-1)
    fields: list[str] = Field(default_factory=list, max_length=500)
    table_ref: str | None = Field(default=None, max_length=500)
    schema_name: str | None = Field(default=None, max_length=500)
    source_cursor: dict[str, Any] | None = None
    read_context: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = Field(default=None, min_length=1, max_length=128)


class RelationContextRequest(BaseModel):
    """多表关系上下文请求：本批驱动行的字段值 + data-sync 下发的连接规格。

    预算字段只做**下限**校验：data-sync 会把自己的批预算原样下发，而部署包
    `.env.example` 的默认值是 1000000 行 / 2147483648 字节。旧实现在这里写了
    `le=200_000` / `le=256MiB`，内网首次跑多表关系就 422
    「Input should be less than or equal to 200000」。超上限由服务层 clamp
    （响应 `effective_limits` 如实回传），不在这里拒绝。
    """

    project_id: int = Field(gt=0)
    driver_table: str = Field(min_length=1, max_length=500)
    # {行号: {字段: 值}}：在线关系型数据源的行不落平台库，必须由调用方把驱动行带过来。
    driver_rows: dict[str, dict[str, Any]] = Field(default_factory=dict)
    relation_specs: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    max_fanout_per_row: int = Field(
        default_factory=lambda: _relation_context_default("max_fanout"),
        ge=1,
    )
    # 终态（2026-10-23）：data-sync 不再下发每批预算，平台默认值跟随内部硬上限。
    # 之前默认 10000 行/64MiB，导致现场「明明没配预算」却报 limit=64MiB / 10001。
    max_context_rows: int = Field(
        default_factory=lambda: _relation_context_default("max_rows"),
        ge=1,
    )
    max_context_bytes: int = Field(
        default_factory=lambda: _relation_context_default("max_bytes"),
        ge=1,
    )
    batch_size: int = Field(default=1000, ge=1, le=5000)
    request_id: str = Field(default_factory=lambda: uuid.uuid4().hex, min_length=1, max_length=128)
    driver_wire_types: dict[str, dict[str, str]] = Field(default_factory=dict)
    source_cursor: dict[str, Any] | None = None


def _assert_data_sync_token(token: str) -> None:
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected or not hmac.compare_digest(str(token or ""), expected):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")


_TRANSIENT_SOURCE_DISCONNECT_TOKENS = (
    "server disconnected",
    "connection reset",
    "connection aborted",
    "lost connection",
    "can't connect",
    "cannot connect",
    "connection refused",
    "broken pipe",
)


def _is_transient_source_disconnect(exc: BaseException | None) -> bool:
    """判断是否在线源连接在查询中瞬时断开（可安全重试只读分页）。"""

    message = str(exc or "").strip().lower()
    return any(token in message for token in _TRANSIENT_SOURCE_DISCONNECT_TOKENS)


def _scan_contract_fingerprint(schema: Any, request: SourceRowsPageRequest,
                               datasource_id: int, row_scope: Any) -> str:
    from services.release_validation_service import build_table_schema_fingerprint
    return scan_fingerprint({
        "project_id": request.project_id, "datasource_id": datasource_id,
        "table_ref": schema.table_ref or schema.table_name, "schema_name": schema.schema_name,
        "schema_fingerprint": build_table_schema_fingerprint(schema.columns),
        "fields": sorted(request.fields), "row_scope": row_scope, "read_context": request.read_context,
    })


@router.post("/{datasource_id}/stream", response_model=BaseResponse)
async def stream_datasource_rows(
    datasource_id: int,
    request: SourceRowsPageRequest,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    _assert_data_sync_token(x_data_sync_token)

    forwarded = await forward_to_owner(request.source_cursor, datasource_id=datasource_id,
                                       endpoint="stream", body=request.model_dump(mode="json"))
    if forwarded is not None:
        return forwarded

    connector_manager.refresh_plugin_connectors_if_stale()
    datasource = await db.scalar(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == request.project_id,
        )
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    if str(datasource.type or "").strip().lower() not in DATABASE_SOURCE_TYPES:
        raise HTTPException(
            status_code=409,
            detail=f"该数据源类型不支持同步管道分页读取：{datasource.type or '<empty>'}",
        )

    reader = SourceDataReader(db)
    from services.connectors.source_sampling_sql import build_identity_scan_sql, dialect_for_source_type, quote_identifier, build_projection
    from services.datasource_secret_service import hydrate_datasource_config
    from services.source_row_scope import build_keep_sql_where, resolve_row_scope_from_config

    schema = await reader._get_table_schema(
        datasource.id, request.table_name, schema_name=request.schema_name, table_ref=request.table_ref,
    )
    if schema is None:
        raise HTTPException(status_code=409, detail={"code": "source_scan_schema_missing", "restart_required": False})
    allowed = {
        str(column.get("name") or column.get("field_name") or "")
        for column in schema.columns or [] if isinstance(column, dict) and not column.get("synthetic")
    } - {""}
    row_scope = resolve_row_scope_from_config(datasource.config)
    if "row_scope" in request.read_context:
        frozen_scope = resolve_row_scope_from_config({"row_scope": request.read_context["row_scope"]})
        if frozen_scope != row_scope:
            raise HTTPException(status_code=409, detail={"code": "source_scan_scope_changed", "restart_required": True})
        row_scope = frozen_scope
    anchor = request.read_context.get("identity_anchor")
    # Cardinality evidence uses the same authorized scope and statement snapshot as the driver.
    count_alias = "__dg_identity_group_count"
    text_fields = {column.get("name") or column.get("field_name") for column in schema.columns or []
                   if isinstance(column, dict) and any(token in str(column.get("data_type") or column.get("type") or "").lower()
                                                     for token in ("char", "text", "string", "int", "decimal", "number", "numeric"))}
    if (not isinstance(anchor, str) or anchor not in text_fields or anchor not in allowed or (request.fields and anchor not in request.fields)
            or count_alias.lower() in {field.lower() for field in allowed}
            or str(datasource.type).lower() not in {"mysql", "postgresql", "postgres", "mariadb", "dm", "dameng", "oracle", "sqlserver"}):
        anchor = None
    fingerprint = _scan_contract_fingerprint(schema, request, datasource_id, row_scope)
    cursor = request.source_cursor
    try:
        if cursor is None:
            if request.after_row_index != -1:
                raise SourceScanError("缺少来源快照游标，不能用行偏移恢复扫描", code="source_scan_cursor_required", restart_required=True)
            runtime_config = await hydrate_datasource_config(
                db, project_id=datasource.project_id, connector_key=datasource.type,
                config=datasource.config, datasource_id=datasource.id,
            )
            config, table_name, selected_schema = reader._database_connector_read_target(
                datasource_type=datasource.type, datasource_config=runtime_config,
                table_name=schema.table_name, resolved_table_ref=schema.table_ref or schema.table_name,
                schema_name=schema.schema_name,
            )
            dialect = dialect_for_source_type(datasource.type)
            table_ref = f"{selected_schema}.{table_name}" if selected_schema and "." not in table_name else table_name
            projection = build_projection(dialect, request.fields or sorted(allowed), allowed)
            source_from = f"FROM {quote_identifier(dialect, table_ref)}"
            if row_scope:
                where = build_keep_sql_where(row_scope["exclusions"], allowed, match_mode=row_scope["match_mode"])
                if where:
                    source_from += f" WHERE {where}"
            sql = build_identity_scan_sql(dialect, projection, source_from, anchor, count_alias)
            connector = connector_manager.get_connector(datasource.type, config)
            owner = await ensure_owner(router)
            # 快照扫描替代偏移分页；建连与取页仍共用远程新增的来源并发上限。
            async with source_read_slot():
                cursor = await source_scan_sessions.start(
                    fingerprint=fingerprint, scan=NativeSourceScan(connector, str(datasource.type), sql),
                    project_id=request.project_id, datasource_id=datasource_id,
                    request_id=request.request_id,
                )
            cursor["owner"] = owner
        async with source_read_slot():
            page = await source_scan_sessions.page(
                cursor, fingerprint=fingerprint, after_row_index=request.after_row_index,
                batch_size=request.batch_size, project_id=request.project_id, datasource_id=datasource_id,
            )
    except SourceScanError as exc:
        raise HTTPException(status_code=503 if exc.code == "source_scan_capacity_exceeded" else 409,
                            detail={"code": exc.code, "message": str(exc), "restart_required": exc.restart_required}) from exc
    for row in page["rows"]:
        try:
            if anchor:
                count = row['row_data'].pop(count_alias, None)
                if count is not None:
                    row['identity_group_count'] = int(count)
            row["row_data"], row["wire_types"] = encode_wire_value(row["row_data"])
        except SourceWireValueError as exc:
            # A first-page error never delivers the cursor to the client, so
            # the server owns cleanup rather than leaving it to the TTL.
            try:
                await source_scan_sessions.close(str(cursor["session_id"]))
            except Exception:
                logger.warning("invalid source value snapshot cleanup failed", exc_info=True)
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc),
                                "row_index": row["row_index"], "path": exc.path, "retryable": False}) from exc
    return BaseResponse.ok(message="来源快照分页读取完成", data={
        **page, "datasource_id": datasource_id, "table_name": request.table_name,
        "wire_contract": WIRE_CONTRACT,
        "next_row_index": page["rows"][-1]["row_index"] if page["rows"] else request.after_row_index,
        "total_count": schema.row_count, "storage_mode": "native_source_snapshot",
    })


@router.post("/{datasource_id}/close")
async def close_datasource_scan(
    datasource_id: int,
    request: SourceRowsPageRequest,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
):
    _assert_data_sync_token(x_data_sync_token)
    forwarded = await forward_to_owner(request.source_cursor, datasource_id=datasource_id,
                                       endpoint="close", body=request.model_dump(mode="json"))
    if forwarded is not None:
        return forwarded
    if request.source_cursor:
        try:
            source_scan_sessions.get(request.source_cursor, project_id=request.project_id, datasource_id=datasource_id)
        except SourceScanError as exc:
            if exc.code != "source_scan_expired":
                raise HTTPException(status_code=409, detail={"code": exc.code}) from exc
        else:
            await source_scan_sessions.close(str(request.source_cursor["session_id"]))
    return BaseResponse.ok(message="来源扫描会话已释放", data={})


async def _relation_context_frames(events, request_id, disconnected):
    """Keep individual NDJSON events intact while bounding ASGI sends and disconnect checks."""
    sequence = 0
    buffer = bytearray()
    frame_events = 0
    last_send = monotonic()
    async with aclosing(events):
        try:
            async for event in events:
                context, wire_types = encode_wire_value(event["context"])
                line = json.dumps({"type": "context", **event, "context": context,
                                   "wire_types": wire_types, "sequence": sequence + 1,
                                   "request_id": request_id}, ensure_ascii=False, allow_nan=False,
                                  separators=(",", ":")).encode("utf-8") + b"\n"
                sequence += 1
                buffer.extend(line)
                frame_events += 1
                if sequence == 1 or len(buffer) >= 64 * 1024 or frame_events >= 128 or monotonic() - last_send >= 0.1:
                    if await disconnected():
                        return
                    yield bytes(buffer)
                    buffer.clear()
                    frame_events = 0
                    last_send = monotonic()
        except Exception:
            if buffer:
                yield bytes(buffer)
            raise
    if buffer:
        yield bytes(buffer)
    yield json.dumps({"type": "done", "request_id": request_id, "context_count": sequence}) + "\n"


@router.post("/{datasource_id}/relation-contexts/stream")
async def stream_datasource_relation_contexts(
    datasource_id: int,
    request: RelationContextRequest,
    http_request: Request,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    """逐条流式返回关系上下文（NDJSON，不受单批响应 JSON 上限约束）。

    这是关系上下文的终态入口：平台按候选页读取、逐条 yield；data-sync 按页消费、
    增量 staging/write；旧整批 JSON 接口已删除。
    """

    _assert_data_sync_token(x_data_sync_token)
    forwarded = await forward_to_owner(request.source_cursor, datasource_id=datasource_id,
                                       endpoint="relation-contexts/stream", body=request.model_dump(mode="json"), streaming=True)
    if forwarded is not None:
        return forwarded
    connector_manager.refresh_plugin_connectors_if_stale()
    datasource = await db.scalar(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == request.project_id,
        )
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    if str(datasource.type or "").strip().lower() not in RELATION_CONTEXT_SOURCE_TYPES:
        raise HTTPException(
            status_code=409,
            detail=f"该数据源类型不支持关系上下文解析：{datasource.type or '<empty>'}",
        )
    from services.source_relation_contexts import (
        RelationContextError,
        RelationContextLimitExceeded,
        RelationContextRevisionError,
        iter_relation_contexts,
        _normalized_joins,
        _validate_join_projections,
        SOURCE_SCAN_CONTEXT,
    )

    async def _stream():
        read_slot = source_read_slot()
        await read_slot.__aenter__()
        context_token = SOURCE_SCAN_CONTEXT.set(request.source_cursor)
        try:
            proofs = {}
            for spec in request.relation_specs:
                projections = {}
                joins = _normalized_joins(spec)
                _validate_join_projections(joins)
                for join in joins:
                    for side in ('left', 'right'):
                        if descriptor := join.get(side + '_projection'):
                            key = f"{join[side + '_table']}.{join[side + '_field']}"
                            if key in projections and projections[key] != descriptor:
                                raise RelationContextError('同一关系字段声明了不一致的比较规则')
                            projections[key] = descriptor
                if projections:
                    key = spec.get('relationship_key')
                    if not key or key in proofs:
                        raise RelationContextError('关系比较规则缺少唯一关系标识')
                    proofs[key] = projections
            yield json.dumps({
                "type": "meta",
                "datasource_id": int(datasource_id),
                "driver_table": request.driver_table,
                **({'join_projection_proof': proofs} if proofs else {}),
                "stream_contract": "relation_context_stream/v2",
                "request_id": request.request_id,
                "wire_contract": WIRE_CONTRACT,
            }, ensure_ascii=False) + "\n"
            events = iter_relation_contexts(
                db,
                project_id=int(request.project_id),
                datasource_id=int(datasource_id),
                driver_table=request.driver_table,
                driver_rows={
                    index: decode_wire_value(row, request.driver_wire_types.get(index))
                    for index, row in request.driver_rows.items()
                },
                relation_specs=request.relation_specs,
                candidate_page_size=1_000,
            )
            async with aclosing(_relation_context_frames(events, request.request_id, http_request.is_disconnected)) as frames:
                async for frame in frames:
                    yield frame
        except RelationContextLimitExceeded as exc:
            yield json.dumps({
                "type": "error",
                "code": exc.code,
                "detail": exc.detail,
                "limit": int(exc.limit),
                "observed": int(exc.observed),
                "request_id": request.request_id,
                "retryable": False,
            }, ensure_ascii=False) + "\n"
        except RelationContextRevisionError as exc:
            yield json.dumps({
                "type": "error",
                "code": exc.code,
                "detail": exc.message,
                "datasource_id": exc.datasource_id,
                "table_name": exc.table_name,
                "expected_revision": exc.expected_revision,
                "observed_revision": exc.observed_revision,
                "request_id": request.request_id,
                "retryable": False,
            }, ensure_ascii=False) + "\n"
        except RelationContextError as exc:
            yield json.dumps({
                "type": "error",
                "code": exc.code,
                "detail": exc.message,
                "request_id": request.request_id,
                "retryable": _is_transient_source_disconnect(exc) or isinstance(exc.__cause__, TimeoutError),
            }, ensure_ascii=False) + "\n"
        except Exception as exc:  # noqa: BLE001 - 已开始流式响应，错误必须以事件返回
            logger.exception("relation context stream failed datasource=%s", datasource_id)
            yield json.dumps({
                "type": "error",
                "code": getattr(exc, "code", "relation_context_stream_failed"),
                "detail": str(exc)[:500],
                "request_id": request.request_id,
                "retryable": _is_transient_source_disconnect(exc) or isinstance(exc, TimeoutError),
            }, ensure_ascii=False) + "\n"
        finally:
            SOURCE_SCAN_CONTEXT.reset(context_token)
            # 无论正常结束、异常还是客户端中断，都把流式期间占用的请求级 session 主动归还；
            # 依赖注入的 teardown 在客户端 abort 时可能迟迟不执行（真机连接池耗尽事故）。
            from anyio import CancelScope

            with CancelScope(shield=True):
                try:
                    await db.close()
                except Exception:  # noqa: BLE001
                    logger.warning("relation context stream session close failed", exc_info=True)
                finally:
                    await read_slot.__aexit__(None, None, None)

    return StreamingResponse(
        _stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store"},
    )


__all__ = ["router"]


class IdentityAliasLookup(BaseModel):
    project_id: int = Field(gt=0)
    ontology_id: int = Field(gt=0)
    candidate_id: int = Field(gt=0)
    pairs: list[tuple[str, str]] = Field(max_length=1000)


@router.post('/identity-aliases/resolve')
async def resolve_identity_aliases(payload: IdentityAliasLookup, x_data_sync_token: str = Header(default='', alias='X-Data-Sync-Token'), db: AsyncSession = Depends(get_db)):
    _assert_data_sync_token(x_data_sync_token)
    from app.models import OntologyReleaseCandidate, OntologyVersion
    from services.identity_rekey import execution_identity_binding, resolve_aliases
    version = await db.scalar(select(OntologyVersion).join(OntologyReleaseCandidate,
        OntologyReleaseCandidate.ontology_version_id == OntologyVersion.id).where(
        OntologyReleaseCandidate.id == payload.candidate_id, OntologyReleaseCandidate.project_id == payload.project_id,
        OntologyReleaseCandidate.ontology_id == payload.ontology_id, OntologyVersion.ontology_id == payload.ontology_id,
        OntologyVersion.release_kind == 'published', OntologyReleaseCandidate.published_at.is_not(None)))
    if not version:
        raise HTTPException(409, '身份别名需要绑定本项目已发布的版本')
    jobs, _ = await execution_identity_binding(db, payload.project_id, payload.ontology_id,
        version.semantic_revision_id, version.model_snapshot, version.change_details or {})
    resolved = await resolve_aliases(db,payload.project_id,payload.ontology_id,jobs,payload.pairs)
    return BaseResponse.ok('已解析身份别名', {'jobs':jobs, 'ids':[resolved[p] for p in payload.pairs]})
