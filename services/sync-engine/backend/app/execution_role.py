"""部署角色；缺省 combined 保证旧部署升级后仍然消费任务。"""
from __future__ import annotations

import os


def execution_role() -> str:
    role = os.environ.get("DATA_SYNC_SERVICE_ROLE", "combined").strip().lower()
    if role not in {"combined", "api", "worker"}:
        raise ValueError("DATA_SYNC_SERVICE_ROLE must be combined, api or worker")
    return role


def runs_workers() -> bool:
    return execution_role() in {"combined", "worker"}
