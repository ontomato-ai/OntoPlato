"""在线数据源结构识别后的「表间关系线索扫描」排程。

为什么需要单独排程：模板化文件接入有自己的确定性流水线步骤，可以在接入时就把
关系线索落库；在线关系型/API 数据源的结构识别发生在 Harness 请求路径上，逐表
远端采样与列语义嵌入都可能很慢，因此这里排到后台 Worker——先跑确定性值重叠
扫描（不启用语义召回）落库线索池，再预热列语义嵌入缓存，让建模阶段需要语义
线索时命中缓存（实测暖缓存约 2 秒，冷启动约 100 秒）。

为什么安全：扫描只做受控采样并写 `relationship_profile_runs`，不写任何本体关系、
来源关系事实或映射；排程失败只记日志，不影响结构识别结果，完成校验会如实提示
线索缺口，Harness 可随时自行补扫。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select

from app.models import DataSource, TableSchema
from services.datasource_types import (
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    DOCUMENT_SOURCE_TYPES,
)
from services.tasks.celery_app import celery_app, is_celery_runtime_available

logger = logging.getLogger(__name__)

RELATIONSHIP_CLUE_SCAN_TASK = "datagov.relationship_profiling.scan_project_clues"

# 少于两张结构化表时不存在跨表关系线索，扫描只会产生空运行记录
MIN_STRUCTURED_TABLES = 2

# 只有在线结构化源（关系型数据库 / API 源）走「结构识别后自动排程」：
# 文件源有自己的接入流水线步骤，文档源不参与关系线索扫描。
ONLINE_STRUCTURED_SOURCE_TYPES = {
    str(item).strip().lower()
    for item in (*DATABASE_SOURCE_TYPES, *API_SOURCE_TYPES)
    if str(item).strip()
}


async def count_project_structured_tables(db, *, project_id: int) -> int:
    """项目内结构化表数量（排除文档型数据源，与线索扫描范围同口径）。"""
    return int(
        await db.scalar(
            select(func.count(TableSchema.id))
            .join(DataSource, TableSchema.data_source_id == DataSource.id)
            .where(
                DataSource.project_id == int(project_id),
                ~func.lower(DataSource.type).in_(sorted(DOCUMENT_SOURCE_TYPES)),
            )
        )
        or 0
    )


def enqueue_relationship_clue_scan(
    *,
    project_id: int,
    reason: str = "",
) -> dict[str, Any]:
    """尽力排程一次项目级线索扫描；排不出队时返回 scheduled=False，不抛异常。"""
    outcome: dict[str, Any] = {
        "scheduled": False,
        "project_id": int(project_id),
        "reason": str(reason or "").strip()[:120],
    }
    if celery_app is None:
        outcome["reason_unavailable"] = "celery app unavailable"
        return outcome
    try:
        if not is_celery_runtime_available():
            outcome["reason_unavailable"] = "celery worker unavailable"
            return outcome
        result = celery_app.send_task(
            RELATIONSHIP_CLUE_SCAN_TASK,
            kwargs={
                "project_id": int(project_id),
                "reason": outcome["reason"],
            },
            queue=celery_app.conf.task_default_queue,
        )
    except Exception as exc:  # noqa: BLE001 - 排程失败只影响自动扫描时机
        logger.warning(
            "relationship clue scan dispatch failed project_id=%s: %s",
            project_id,
            str(exc)[:200],
        )
        outcome["reason_unavailable"] = "dispatch failed"
        return outcome
    outcome.update({
        "scheduled": True,
        "task_id": str(result.id),
        "queue": str(celery_app.conf.task_default_queue),
    })
    return outcome


async def schedule_clue_scan_after_structure_write(
    db,
    *,
    project_id: int,
    datasource_id: int,
    datasource_type: str,
) -> dict[str, Any]:
    """结构识别成功后的自动扫描决策：只对在线结构化源排程。

    文件源有自己的接入流水线步骤（模板化模式的确定性扫描步骤 / AI 辅助模式的关系识别步骤），
    文档源不参与关系线索扫描；两者只回报原因，不做任何数据库查询。
    """
    if str(datasource_type or "").strip().lower() not in ONLINE_STRUCTURED_SOURCE_TYPES:
        return {"scheduled": False, "reason": "not_online_structured_source"}
    structured_table_count = await count_project_structured_tables(
        db, project_id=int(project_id)
    )
    if structured_table_count < MIN_STRUCTURED_TABLES:
        return {
            "scheduled": False,
            "reason": "structured_tables_lt_2",
            "structured_table_count": structured_table_count,
        }
    return {
        **enqueue_relationship_clue_scan(
            project_id=int(project_id),
            reason=f"analyze_structure:{int(datasource_id)}",
        ),
        "structured_table_count": structured_table_count,
    }
