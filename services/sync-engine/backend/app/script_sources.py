"""脚本只读来源代理：连接器继续由现有插件负责，短期凭据只允许冻结表范围。"""
from __future__ import annotations

import base64
import hashlib
import hmac
from itertools import islice
import json
import os
import time

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .api.schemas import BaseResponse
from .config import settings
from .execution_api import decode


def _key():
    if not settings.DATA_SYNC_INTERNAL_TOKEN:
        raise ValueError("脚本来源代理未配置内部签名密钥")
    return hashlib.sha256(("script-source-grant:" + settings.DATA_SYNC_INTERNAL_TOKEN).encode()).digest()


def issue_grant(project_id, task_id, script_checksum, timeout):
    body = base64.urlsafe_b64encode(json.dumps({"project_id": project_id, "task_id": task_id,
        "script_checksum": script_checksum, "expires_at": time.time() + timeout + 30}, separators=(",", ":")).encode()).decode()
    return body + "." + hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()


def verify_grant(value):
    try:
        body, signature = value.rsplit(".", 1)
        if not hmac.compare_digest(signature, hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()):
            raise ValueError("signature")
        claims = json.loads(base64.urlsafe_b64decode(body))
        if claims["expires_at"] <= time.time():
            raise ValueError("expired")
        return claims
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(403, "脚本来源访问凭据无效或过期") from exc


class SourcePage(BaseModel):
    scan_id: str = Field(min_length=1, max_length=200)
    after_row_index: int = Field(default=-1, ge=-1)
    after_row_key: str | None = Field(default=None, max_length=2048)
    batch_size: int = Field(default=1000, ge=1, le=5000)


def build_router(connection_factory):
    router = APIRouter(prefix="/api/v1/application/script-source")

    @router.post("/rows")
    def rows(payload: SourcePage, x_script_source_grant: str = Header(default="")):
        claims = verify_grant(x_script_source_grant)
        with connection_factory() as conn:
            row = conn.execute("""select payload from execution_tasks where project_id=? and id=?
                and status='running' and lease_until>now()""", (claims["project_id"], claims["task_id"])).fetchone()
        if not row:
            raise HTTPException(403, "脚本任务已结束或租约已失效")
        scripts = ((decode(row["payload"]) or {}).get("dag") or {}).get("scripts") or {}
        package = next((p for p in scripts.values() if p.get("checksum") == claims["script_checksum"]), None)
        bindings = package["manifest"].get("source_bindings", []) if package else []
        scan = next((s for s in bindings if s.get("scan_id") == payload.scan_id), None)
        if not scan:
            raise HTTPException(403, "该来源表不在脚本冻结访问范围内")
        from .sources.postgres import PostgresSourcePool, PostgresSourceReader
        from .sources.reader_factory import build_source_reader_registry
        pool = None
        try:
            if str(scan.get("storage") or "").startswith("postgresql_view"):
                pool = PostgresSourcePool(settings.DATA_SYNC_SOURCE_DATABASE_URL, max_size=2)
            reader = build_source_reader_registry(postgres_reader=PostgresSourceReader(pool.connection) if pool else None,
                project_id=int(claims["project_id"]),
                plan={**package["manifest"].get("source_plan_context", {}), "sources": bindings},
                release_batch_id=None).create(scan)
            # 重名表必须保留冻结的 schema/table_ref，不能用裸表名猜测来源。
            extra = {key: scan[key] for key in ("table_ref", "schema_name", "fields")
                     if key in scan} if scan["storage"] == "external_source" else {}
            if scan.get("incremental_data_revision_id") is not None:
                extra["incremental_data_revision_id"] = scan["incremental_data_revision_id"]
            if scan.get("incremental_data_revision_ids"):
                extra["incremental_data_revision_ids"] = list(scan["incremental_data_revision_ids"])
            if scan["storage"] == "postgresql_view_v2":
                # v2 按稳定 row_key 排序，行号不单调，不能用 max(row_index) 翻页。
                extra["after_row_key"] = payload.after_row_key
            values = reader.iter_rows(project_id=int(claims["project_id"]), datasource_id=int(scan["datasource_id"]),
                table_name=str(scan["table_name"]), storage=str(scan["storage"]),
                after_row_index=payload.after_row_index, batch_size=payload.batch_size, **extra)
            # 只消耗一页，显式关闭生成器释放游标；不把整表装进 API 内存。
            try:
                page = list(islice(values, payload.batch_size))
            finally:
                if hasattr(values, "close"):
                    values.close()
            if len(json.dumps(page, ensure_ascii=False, default=str).encode()) > 16 * 1024 * 1024:
                raise HTTPException(422, "来源页超过 16MB，请减小 batch_size")
            return BaseResponse(data={"rows": page, "has_more": len(page) == payload.batch_size,
                "next_row_key": str(page[-1]["row_key"]) if page and page[-1].get("row_key") is not None else payload.after_row_key,
                "next_row_index": max([int(r.get("row_index", -1)) for r in page], default=payload.after_row_index)})
        finally:
            if pool:
                pool.close()

    return router
