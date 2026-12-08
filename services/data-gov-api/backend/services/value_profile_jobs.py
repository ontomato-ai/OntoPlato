"""表/字段/值画像（值域标签）的排程入口。

在线关系型/API 源的结构识别只拉元数据、不做值域画像；逐表受控采样是远端往返，
不能挂在读表结构/结构识别的请求路径上，因此排到后台 Worker：按受控样本跑同一套
确定性累加器，把「空率 / 唯一率 / 最高频值 / 疑似枚举与枚举值域 / 取值范围 /
长度区间」打成标签写进列画像（basis=controlled_sample）。

文件型源的新画像在物化时已经按全量值域产出，这里的入口只用于**存量回填**。

排程失败只记日志，不影响结构识别结果；读表结构拿不到标签时如实回 `null`（兼容
口径），不会假装有依据。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

from services.tasks.celery_app import celery_app, is_celery_runtime_available

logger = logging.getLogger(__name__)

VALUE_PROFILE_REFRESH_TASK = "datagov.field_value_profile.refresh"


def enqueue_value_profile_refresh(
    *,
    project_id: int,
    datasource_ids: Iterable[int] | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """尽力排程一次值域画像刷新；排不出队时返回 scheduled=False，不抛异常。"""
    normalized_ids = []
    for item in datasource_ids or []:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in normalized_ids:
            normalized_ids.append(value)
    outcome: dict[str, Any] = {
        "scheduled": False,
        "project_id": int(project_id),
        "datasource_ids": normalized_ids,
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
            VALUE_PROFILE_REFRESH_TASK,
            kwargs={
                "project_id": int(project_id),
                "datasource_ids": normalized_ids,
                "reason": outcome["reason"],
            },
            queue=celery_app.conf.task_default_queue,
        )
    except Exception as exc:  # noqa: BLE001 - 排程失败只影响自动画像时机
        logger.warning(
            "value profile refresh dispatch failed project_id=%s: %s",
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
