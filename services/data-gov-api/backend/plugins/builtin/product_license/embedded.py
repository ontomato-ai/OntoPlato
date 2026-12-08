"""进程内 Java SDK 适配。没有 HTTP 服务、Java 子进程或业务模块依赖。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import platform
import threading

_lock = threading.RLock()
_service = None
_mapper = None
_pid = None


def _initialize():
    global _service, _mapper, _pid
    if _pid is not None and _pid != os.getpid():
        raise RuntimeError("授权 JVM 不允许跨 fork 复用，请在 API 子进程启动后初始化")
    if _service is not None:
        return _service
    import jpype
    root = Path(os.environ.get("LICENSE_EMBEDDED_ROOT", "/opt/datagov/license"))
    native = root / "native" / ("win32-x86-64" if os.name == "nt" else
                                "linux-aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "linux-x86-64")
    classes = root / "classes"
    jars = sorted((root / "lib").glob("*.jar"))
    if not classes.is_dir() or not jars:
        raise RuntimeError("进程内授权 SDK 未随镜像交付")
    if not jpype.isJVMStarted():
        jpype.startJVM("-Duser.timezone=Asia/Shanghai", f"-Djna.library.path={native}",
                      f"-Djava.library.path={native}", classpath=[str(classes), str(native),
                      os.environ.get("LICENSE_SECRET_CLASSPATH", "/app/license-secret"), *map(str, jars)],
                      convertStrings=True)
    _pid = os.getpid()
    props = jpype.JClass("com.uino.datagov.licenseadapter.config.LicenseAdapterProperties")()
    props.setLicenseFilePath(os.environ.get("LICENSE_FILE_PATH", "/app/license/license.code"))
    props.setStateDir(os.environ.get("LICENSE_STATE_DIR", "/app/license-state"))
    log_file_path = Path(os.environ.get("LICENSE_LOG_FILE_PATH", "/app/logs/license/license-adapter.log"))
    # 兼容旧部署把变量误配成目录；SDK 只接受文件路径。
    if log_file_path.exists() and log_file_path.is_dir():
        log_file_path = log_file_path / "license-adapter.log"
    props.setLogFilePath(str(log_file_path))
    props.setAuthCenterUrl(os.environ.get("LICENSE_AUTH_CENTER_URL", ""))
    for env, setter, default in (
        ("LICENSE_INVALID_CONFIRMATION_COUNT", "setInvalidConfirmationCount", 3),
        ("LICENSE_INVALID_CONFIRMATION_SECONDS", "setInvalidConfirmationSeconds", 10),
        ("LICENSE_LAST_KNOWN_GOOD_GRACE_SECONDS", "setLastKnownGoodGraceSeconds", 300),
        ("LICENSE_AUTO_RESTORE_RETRY_SECONDS", "setAutoRestoreRetrySeconds", 5),
    ):
        getattr(props, setter)(int(os.environ.get(env, default)))
    props.setAutoRestoreEnabled(os.environ.get("LICENSE_AUTO_RESTORE_ENABLED", "true").lower() == "true")
    _mapper = jpype.JClass("com.fasterxml.jackson.databind.ObjectMapper")()
    # Spring 原先自动注册 Java 时间模块；进程内构造 mapper 时须显式恢复，
    # 否则状态中的 Instant 无法序列化，SDK 已有效也会被误报不可用。
    _mapper.findAndRegisterModules()
    bridge = jpype.JClass("com.uino.datagov.licenseadapter.sdk.ProductAuthSdkBridge")(_mapper, props)
    _service = jpype.JClass("com.uino.datagov.licenseadapter.service.LicenseService")(bridge)
    return _service


def _invoke(path: str, payload: dict | None):
    # 复用 Java 内部已有的确认窗口/最后有效状态，不重新实现第二套授权状态机。
    with _lock:
        service = _initialize()
        method = path.rsplit("/", 1)[-1]
        if method == "activate":
            import jpype
            request = jpype.JClass("com.uino.datagov.licenseadapter.model.LicenseActivateRequest")()
            request.setLic(str((payload or {}).get("lic") or ""))
            result = service.activate(request)
        else:
            name = {"status": "status", "machine-code": "machineCode", "transfer": "transfer",
                    "revoke": "revoke", "deployment-log": "printDeploymentLog"}.get(method)
            if not name:
                raise ValueError("不支持的授权操作")
            result = getattr(service, name)()
        return json.loads(str(_mapper.writeValueAsString(result)))


async def request(path: str, payload: dict | None = None) -> dict:
    if os.name == "posix":
        from .embedded_worker import worker
        return await asyncio.to_thread(worker.invoke, path, payload)
    return await asyncio.to_thread(_invoke, path, payload)
