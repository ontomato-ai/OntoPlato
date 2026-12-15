"""Lightweight MLflow intent/heartbeat protocol used by the host controller.

This module deliberately does not import ``services`` or ``app.config``. It is
executed every poll interval via ``python -m app.observability_runtime_protocol``;
importing the full application here materially raises backend CPU.
"""
from __future__ import annotations

import json
import os
import sys
import time
from uuid import uuid4

DESIRED = "datagov:observability:desired"
AGENT = "datagov:observability:agent"


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def managed() -> bool:
    # 该模块会被宿主机控制器以短进程方式反复调用。这里只读少量环境变量，
    # 不能导入 app.config 或业务应用，否则每次轮询都会加载整套 Pydantic 配置。
    return str(os.getenv("OBSERVABILITY_RUNTIME_CONTROL") or "static").strip().lower() == "host-agent"


def client():
    import redis
    redis_url = str(os.getenv("REDIS_URL") or "").strip()
    if not redis_url:
        raise RuntimeError("REDIS_URL 未配置")
    return redis.Redis.from_url(redis_url, decode_responses=True,
                                 socket_connect_timeout=0.5, socket_timeout=0.5)


def state() -> dict:
    if not managed():
        return {"managed": False, "enabled": _truthy(os.getenv("AI_OBSERVABILITY_ENABLED")),
                "agent_online": False, "running": None, "error": ""}
    with client() as conn:
        wanted = json.loads(conn.get(DESIRED) or "{}")
        agent = json.loads(conn.get(AGENT) or "{}")
    online = time.time() - float(agent.get("heartbeat_at", 0)) < int(agent.get("ttl", 90))
    return {"managed": True, "enabled": bool(wanted.get("enabled", False)),
            "generation": wanted.get("generation", "initial"), "agent_online": online,
            "running": bool(agent.get("running")) if online else None,
            "applied_generation": agent.get("generation"), "error": str(agent.get("error") or "")[:500]}


def set_enabled(enabled: bool, user_id: int) -> dict:
    current = state()
    if not current["managed"] or not current["agent_online"]:
        raise ValueError("宿主机观测控制器未在线，请先启动 observability-control 脚本")
    value = {"enabled": enabled, "generation": uuid4().hex,
             "requested_by": user_id, "requested_at": time.time()}
    with client() as conn:
        conn.set(DESIRED, json.dumps(value))
    return {**current, **value}


def collection_enabled() -> bool:
    # Redis 不可用时关闭高级追踪，不拖住业务或积压待上传数据。
    try:
        current = state()
        return bool(current["enabled"] and (not current["managed"] or (
            current["running"] and current["applied_generation"] == current["generation"])))
    except Exception:
        return False


def report(running: bool, generation: str, error: str = "") -> None:
    ttl = 3 * max(10, int(os.getenv("OBSERVABILITY_POLL_SECONDS", "30")))
    with client() as conn:
        conn.set(AGENT, json.dumps({"running": running, "generation": generation,
            "heartbeat_at": time.time(), "ttl": ttl, "error": error[:500]}), ex=ttl)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["desired"]:
        current = state()
        if not current["managed"]:
            raise SystemExit("OBSERVABILITY_RUNTIME_CONTROL 未设置 host-agent")
        print(("on" if current["enabled"] else "off") + " " + current["generation"])
        return 0
    if len(args) in {3, 4} and args[0] == "report" and args[1] in {"on", "off"}:
        report(args[1] == "on", args[2], args[3] if len(args) == 4 else "")
        return 0
    raise SystemExit("用法: desired | report on|off generation [error]")


if __name__ == "__main__":
    raise SystemExit(main())
