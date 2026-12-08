"""共享执行器 PID 1：分进程重启、日志前缀、单活调度及优雅停止。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from uuid import uuid4


def process_definitions() -> dict:
    python = sys.executable
    celery = [python, "-m", "celery", "-A", "services.tasks.celery_app.celery_app"]
    sync_python = os.environ.get("EXECUTOR_SYNC_PYTHON", "/opt/sync-python/bin/python")
    sync_root = os.environ.get("EXECUTOR_SYNC_ROOT", "/opt/data-sync")
    # data-sync API 与内置同步 worker 必须使用同一把 SECRET_KEY 加解密
    # 目标凭据/运行 auth_header；后端 AI 运行时仍使用后端自己的 SECRET_KEY。
    sync_secret = os.environ.get("EXECUTOR_SYNC_SECRET_KEY") or os.environ.get("SECRET_KEY", "")
    sync_env = {"PYTHONHOME": "/opt/sync-python", "PYTHONPATH": sync_root,
                "DATA_SYNC_UI_ROOT": "", "SECRET_KEY": sync_secret}
    sync_library_path = os.environ.get("EXECUTOR_SYNC_LD_LIBRARY_PATH")
    if sync_library_path:
        sync_env["LD_LIBRARY_PATH"] = sync_library_path
    definitions = {
        "ai": (celery + ["worker", "--loglevel=INFO", "--queues=datagov-heavy", "--hostname=ai@%h",
               "--concurrency=" + os.environ.get("EXECUTOR_AI_CONCURRENCY", "4"), "--max-tasks-per-child=50"], "/app", {"SERVICE_ROLE": "ai-worker"}),
        "data": (celery + ["worker", "--loglevel=INFO", "--hostname=data@%h",
                 "--queues=datagov-file-onboarding,datagov-file-materialization,datagov-quality-profile",
                 "--concurrency=" + os.environ.get("EXECUTOR_DATA_CONCURRENCY", "4"), "--max-tasks-per-child=50"], "/app", {"SERVICE_ROLE": "data-worker"}),
        "control": (celery + ["worker", "--loglevel=INFO", "--queues=datagov-control", "--hostname=control@%h", "--concurrency=1"], "/app", {"SERVICE_ROLE": "scheduled-control-worker"}),
        "scheduler": (celery + ["beat", "--loglevel=INFO", "--schedule=/tmp/celerybeat-schedule"], "/app", {"SERVICE_ROLE": "scheduler"}),
        "sync": ([sync_python, "-m", "app.worker"], sync_root, {**sync_env, "DATA_SYNC_SERVICE_ROLE": "worker"}),
        "dag": ([sync_python, "-m", "app.dag_worker"], sync_root, dict(sync_env)),
    }
    enabled = set(os.environ.get("EXECUTOR_PROCESSES", "ai,data,control,scheduler,sync,dag").split(","))
    unknown = enabled - definitions.keys()
    if unknown:
        raise ValueError("Unknown execution processes: " + ",".join(sorted(unknown)))
    return {k: v for k, v in definitions.items() if k in enabled}


def relay(name, pipe):
    for line in iter(pipe.readline, ""):
        print(f"[{name}] {line.rstrip()}", flush=True)


def process_memory(pid):
    """读取主进程 RSS，不冒充含所有 fork 子进程的容器总内存。"""
    try:
        for line in Path(f'/proc/{pid}/status').read_text().splitlines():
            if line.startswith('VmRSS:'):return int(line.split()[1])*1024
    except (OSError,ValueError):pass
    return None


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=60)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait()


def serve():
    import redis
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.set())
    definitions = process_definitions()
    processes, restarts, retry_at = {}, {}, {}
    state_path = Path(os.environ.get("EXECUTOR_STATE_PATH", "/tmp/datagov-executor.json"))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    owner = uuid4().hex
    cache = redis.Redis.from_url(os.environ["REDIS_URL"]) if "scheduler" in definitions else None
    telemetry = redis.Redis.from_url(os.environ['REDIS_URL'],socket_timeout=1,socket_connect_timeout=1)
    import socket
    instance=socket.gethostname()
    started={}
    # 锁作用于调度数据所在 Redis DB，避免不同项目争用无关任务。
    lock_key = "datagov:execution:scheduler"
    while not stopping.is_set():
        for name, (command, directory, overrides) in definitions.items():
            allowed = True
            if name == "scheduler":
                try:
                    allowed = not Path('/tmp/datagov-scheduler-paused').exists() and bool(cache.eval("""if redis.call('get',KEYS[1])==ARGV[1] then
                        return redis.call('expire',KEYS[1],30) else
                        return redis.call('set',KEYS[1],ARGV[1],'NX','EX',30) end""", 1, lock_key, owner))
                except redis.RedisError:
                    allowed = False
            process = processes.get(name)
            if not allowed:
                if process and process.poll() is None:
                    stop(process)
                continue
            if process is not None and process.poll() is None:
                marker = Path(f'/tmp/datagov-loop-{name}')
                if name in {'sync','dag'} and time.time()-started.get(name,time.time())>90:
                    try: stale=time.time()-float(marker.read_text())>45
                    except (OSError,ValueError): stale=True
                    if stale:
                        print(f'[{name}] 事件循环心跳过期，停止后单独恢复',flush=True)
                        stop(process)
                continue
            if time.monotonic() < retry_at.get(name, 0):
                continue
            restarts[name] = restarts.get(name, -1) + 1
            retry_at[name] = time.monotonic() + min(30, 2 ** min(restarts[name], 5))
            identity = {}
            if os.name == "posix" and os.geteuid() == 0:
                import pwd
                account = pwd.getpwnam("appuser")
                # 原同步镜像 appuser 为 1000；主服务系统用户通常为 999。
                # 保持各自卷属主，不对已有大文件卷做全量递归 chown。
                sync_root = Path(os.environ.get("EXECUTOR_SYNC_ROOT", "/opt/data-sync"))
                runtime_uid = sync_root / "runtime-uid"
                runtime_gid = sync_root / "runtime-gid"
                uid, gid = (
                    (int(runtime_uid.read_text()), int(runtime_gid.read_text()))
                    if name in {"sync", "dag"} and runtime_uid.is_file() and runtime_gid.is_file()
                    else (account.pw_uid, account.pw_gid)
                )
                identity = {"user": uid, "group": gid, "extra_groups": []}
                home = Path(f"/tmp/datagov-worker-home-{uid}")
                if home.is_symlink():
                    raise RuntimeError("执行器 HOME 不能是符号链接")
                home.mkdir(mode=0o700, exist_ok=True)
                os.chown(home, uid, gid)
                overrides = {**overrides, "HOME": str(home)}
            marker=Path(f'/tmp/datagov-loop-{name}')
            if marker.exists(): marker.unlink()
            process = subprocess.Popen(command, cwd=directory, env={**os.environ, **overrides,
                'EXECUTOR_LOOP_HEARTBEAT':str(marker)},
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                start_new_session=os.name == "posix", **identity)
            processes[name] = process
            started[name]=time.time()
            threading.Thread(target=relay, args=(name, process.stdout), daemon=True).start()
        state = {"heartbeat_at": time.time(), "processes": {name: {
            "pid": processes[name].pid if name in processes else None,
            "running": name in processes and processes[name].poll() is None,
            "restarts": restarts.get(name, 0), 'started_at':started.get(name),
            'exit_code':processes[name].poll() if name in processes else None,
            'rss_bytes':process_memory(processes[name].pid) if name in processes else None,
            'concurrency':int(os.getenv('EXECUTOR_AI_CONCURRENCY','4')) if name=='ai' else
                int(os.getenv('EXECUTOR_DATA_CONCURRENCY','4')) if name=='data' else
                int(os.getenv('ONN_EXECUTION_CONCURRENCY','2')) if name=='sync' else
                int(os.getenv('SCRIPT_NODE_CONCURRENCY','2')) if name=='dag' else 1,
            'queues':{'ai':['datagov-heavy'],'data':['datagov-file-onboarding','datagov-file-materialization','datagov-quality-profile'],
                      'control':['datagov-control'],'sync':['onn','release','reference-recheck'],'dag':['script-build','dag']}.get(name,[])
            } for name in definitions}}
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        temporary.replace(state_path)
        try:
            telemetry.set('datagov:execution:instance:'+instance,json.dumps(state),ex=30)
        except redis.RedisError:
            pass  # 可观测故障不影响消费，现场健康仍可读取本地状态。
        stopping.wait(2)
    # 所有进程同时收到关停信号，随后等待，避免逐进程增加停机时长。
    for process in processes.values():
        if process.poll() is None:
            process.terminate()
    for process in processes.values():
        stop(process)
    if cache:
        try:
            cache.eval("if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) end", 1, lock_key, owner)
        except redis.RedisError:
            pass


def health() -> bool:
    path = Path(os.environ.get("EXECUTOR_STATE_PATH", "/tmp/datagov-executor.json"))
    try:
        state = json.loads(path.read_text())
        # 调度器可能因其他副本持锁待机；其余进程必须存活。
        return time.time() - state["heartbeat_at"] < 15 and all(
            value["running"] for name, value in state["processes"].items() if name != "scheduler")
    except (OSError, ValueError, KeyError):
        return False


if __name__ == "__main__":
    if "--health" in sys.argv:
        raise SystemExit(0 if health() else 1)
    serve()
