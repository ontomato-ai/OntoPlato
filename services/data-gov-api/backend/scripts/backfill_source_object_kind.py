"""回填在线库数据源的「来源对象种类」（视图 / 物化视图 / 分区表）。

为什么需要
----------
`TableSchema.semantic_metadata.source_object_kind` 是本体判据判断"这是不是视图、
要不要建对象"的唯一事实源，但连接器 2026-10-10 才开始写它。实测本机库 4688 张已落库表里
只有 21 张有该标记，其余 4667 张是"未知"——预扫因此无法区分视图和普通表。

`persist_connector_table_schemas` 在**下一次结构刷新**时会带上该键（且现在不会再被整块覆盖），
所以本脚本只做一件事：对缺标记的在线库数据源触发一次结构刷新。幂等、可 dry-run。

用法（backend 目录）::

    python scripts/backfill_source_object_kind.py                 # dry-run，只报告缺口
    python scripts/backfill_source_object_kind.py --apply         # 真正刷新
    python scripts/backfill_source_object_kind.py --apply --datasource-id 724 --datasource-id 717
    python scripts/backfill_source_object_kind.py --database-url postgresql+asyncpg://...

口径
----
- 只处理**在线关系型**数据源（mysql / polardb / postgresql / oracle / sqlserver / dm）：
  文件型与 API 源没有"视图/分区表"概念。
- 刷新是幂等的：只更新源侧事实。`semantic_metadata` 现在按"新值覆盖、旧值保留"合并，
  不会把人工维护的语义字段或已有的 source_object_kind 冲掉。
- 连接失败 / 无权限 / 数据源已删除的会被跳过并计入 skipped，不影响其它源。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

ONLINE_SOURCE_TYPES = frozenset({"mysql", "polardb", "postgresql", "oracle", "sqlserver", "dm"})


def _has_source_kind(metadata: object) -> bool:
    if not isinstance(metadata, dict):
        return False
    return bool(str(metadata.get("source_object_kind") or "").strip())


async def _collect_gaps(
    db,
    *,
    datasource_ids: list[int],
    limit: int = 0,
) -> list[dict]:
    """按在线库数据源统计"缺 source_object_kind 的表"。只读，不改任何东西。"""

    from sqlalchemy import select

    from app.models import DataSource, TableSchema

    ds_stmt = select(DataSource).where(DataSource.type.in_(sorted(ONLINE_SOURCE_TYPES)))
    wanted = [int(item) for item in (datasource_ids or []) if int(item or 0) > 0]
    if wanted:
        ds_stmt = ds_stmt.where(DataSource.id.in_(wanted))
    ds_stmt = ds_stmt.order_by(DataSource.id)
    if limit:
        ds_stmt = ds_stmt.limit(int(limit))
    datasources = (await db.execute(ds_stmt)).scalars().all()

    gaps: list[dict] = []
    for datasource in datasources:
        rows = (
            await db.execute(
                select(TableSchema.id, TableSchema.table_name, TableSchema.semantic_metadata).where(
                    TableSchema.data_source_id == int(datasource.id)
                )
            )
        ).all()
        missing = [
            {"table_schema_id": int(row.id), "table_name": str(row.table_name or "")}
            for row in rows
            if not _has_source_kind(row.semantic_metadata)
        ]
        gaps.append(
            {
                "datasource_id": int(datasource.id),
                "project_id": int(datasource.project_id),
                "datasource_name": str(datasource.name or ""),
                "datasource_type": str(datasource.type or ""),
                "table_count": len(rows),
                "missing_count": len(missing),
                "missing_samples": missing[:5],
            }
        )
    return gaps


async def _apply_refresh(db, *, gaps: list[dict], dry_run: bool) -> list[dict]:
    from services.data_access_schema_refresh import refresh_datasource_schemas

    results: list[dict] = []
    for gap in gaps:
        if gap["missing_count"] <= 0:
            continue
        if dry_run:
            results.append({**gap, "status": "dry_run", "refreshed": False})
            continue
        try:
            refreshed = await refresh_datasource_schemas(
                project_id=int(gap["project_id"]),
                datasource_id=int(gap["datasource_id"]),
                db=db,
            )
            # 必须显式提交：`refresh_datasource_schemas(db=...)` 复用调用方 session，
            # 自身不 commit。不提交的话脚本一退出连接关闭就回滚——表现为"刷新成功、
            # 复查仍然缺失"（真机踩过：mysql_scm 100 张反复补不上）。
            await db.commit()
            results.append(
                {
                    **gap,
                    "status": "refreshed",
                    "refreshed": True,
                    "total": refreshed.get("total"),
                    "updated_tables": refreshed.get("updated_tables"),
                }
            )
        except Exception as exc:  # noqa: BLE001 - 单个源失败不影响其它源
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001 - 回滚失败不掩盖原始错误
                pass
            results.append(
                {
                    **gap,
                    "status": "skipped",
                    "refreshed": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                }
            )
    return results


async def _run(args: argparse.Namespace) -> int:
    from app.database import AsyncSessionLocal

    if args.database_url:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine(args.database_url, echo=False)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
    else:
        engine = None
        session_factory = AsyncSessionLocal

    async with session_factory() as db:
        gaps = await _collect_gaps(db, datasource_ids=args.datasource_id, limit=args.limit)
        total_missing = sum(item["missing_count"] for item in gaps)
        print(
            json.dumps(
                {
                    "mode": "apply" if args.apply else "dry_run",
                    "datasource_count": len(gaps),
                    "datasources_with_gap": sum(1 for item in gaps if item["missing_count"] > 0),
                    "missing_table_count": total_missing,
                    "gaps": gaps,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if not args.apply or total_missing == 0:
            return 0
        results = await _apply_refresh(db, gaps=gaps, dry_run=False)
        if args.verify:
            residual = await _collect_gaps(
                db, datasource_ids=[item["datasource_id"] for item in results]
            )
            print(
                json.dumps(
                    {
                        "results": results,
                        "verification": {
                            "still_missing_table_count": sum(
                                item["missing_count"] for item in residual
                            ),
                            "datasources": residual,
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    if engine is not None:
        await engine.dispose()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="真正触发结构刷新（默认只 dry-run）")
    parser.add_argument("--verify", action="store_true", help="apply 后复查剩余缺口")
    parser.add_argument("--datasource-id", type=int, action="append", default=[], help="只处理指定数据源，可重复")
    parser.add_argument("--limit", type=int, default=0, help="最多处理多少个数据源（0=全部）")
    parser.add_argument("--database-url", default="", help="覆盖 DATABASE_URL（宿主机跑容器库时用）")
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
