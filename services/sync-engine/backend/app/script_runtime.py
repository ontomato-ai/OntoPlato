"""受信任脚本的子进程执行。进程隔离不等于不可信代码安全沙箱。"""
from __future__ import annotations

import base64
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.parse import quote, quote_plus

from .snapshot_contract import checksum
from .script_contracts import runtime_contract, validate_schema, validate_value

LANGUAGES = {"python", "java", "javascript"}
MAX_SOURCE_BYTES = 256 * 1024
MAX_OUTPUT_BYTES = 128 * 1024


def capabilities() -> dict:
    result = {"python": {"available": True, "executable": sys.executable},
            "javascript": {"available": bool(shutil.which("node"))},
            "java": {"available": bool(shutil.which("java")), "compiler": bool(shutil.which("javac"))}}
    for language, capability in result.items():
        if capability['available']:
            capability['runtime'] = runtime_contract(language)
    return result


def validate_script(value: dict) -> dict:
    language = str(value.get("language") or "").lower()
    if language not in LANGUAGES:
        raise ValueError("仅支持 python、java、javascript")
    source = value.get("source")
    if not isinstance(source, str) or not source.strip() or len(source.encode()) > MAX_SOURCE_BYTES:
        raise ValueError("脚本不能为空或超过 256KB")
    entry = str(value.get("entrypoint") or "Main")
    if language == "java" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", entry):
        raise ValueError("Java 入口必须为无包名的 public class 名称")
    timeout = int(value.get("timeout_seconds") or 300)
    if not 1 <= timeout <= 7200:
        raise ValueError("脚本超时必须在 1~7200 秒")
    target_ids = sorted({int(v) for v in value.get("target_ids", [])})
    if any(v <= 0 for v in target_ids):
        raise ValueError("连接引用无效")
    origin = str(value.get("origin") or "").strip()
    if origin and origin not in {"manual", "ai_generated", "uploaded"}:
        raise ValueError("origin 仅支持 manual / ai_generated / uploaded")
    version_group = str(value.get("version_group") or "").strip()
    change_note = str(value.get("change_note") or "").strip()
    version_no = value.get("version_no")
    manifest = {"contract": "data-sync-script/v1", "language": language, "source": source,
                "entrypoint": entry, "timeout_seconds": timeout, "target_ids": target_ids,
                **({"origin": origin} if origin else {}),
                **({"version_group": version_group} if version_group else {}),
                **({"version_no": int(version_no)} if isinstance(version_no, int) and version_no > 0 else {}),
                **({"change_note": change_note} if change_note else {}),
                "lineage_refs": list(value.get("lineage_refs") or []),
                "retry_safe": bool(value.get("retry_safe", False)),
                "lineage_checksum": str(value.get("lineage_checksum") or ""),
                "connection_bindings": list(value.get("connection_bindings") or []),
                "source_refs": list(value.get("source_refs") or []),
                "source_bindings": list(value.get("source_bindings") or []),
                "source_plan_context": dict(value.get("source_plan_context") or {})}
    # 老脚本没有这些字段时保留旧 checksum，升级不改写历史版本。
    for key in ('input_schema','output_schema'):
        if key in value: manifest[key] = validate_schema(value[key])
    if 'resource_budget' in value:
        budget = value['resource_budget']
        if not isinstance(budget,dict) or set(budget)-{'memory_mb','cpu_seconds'}:
            raise ValueError('资源预算仅支持 memory_mb/cpu_seconds')
        if any(type(v) is not int or not 1 <= v <= 1048576 for v in budget.values()):
            raise ValueError('资源预算必须为正整数')
        manifest['resource_budget'] = budget
    manifest["checksum"] = checksum(manifest)
    return manifest


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "posix":
        os.killpg(process.pid, signal.SIGTERM)
    else:
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait()


def _redact_log(log, env):
    if env.get('DATAGOV_SOURCE_GRANT'):log=log.replace(env['DATAGOV_SOURCE_GRANT'],'***')
    for key,raw in env.items():
        if 'CONNECTION' not in key:continue
        try:
            auth=json.loads(raw).get('auth_config',{})
            for name,secret in auth.items():
                if secret and any(term in name.lower() for term in ('password','token','secret','pwd')):
                    for variant in {str(secret),quote(str(secret),safe=''),quote_plus(str(secret))}:
                        log=log.replace(variant,'***')
        except (ValueError,AttributeError):pass
    return log


def _run(command: list[str], root: Path, *, timeout: int, payload: dict | None = None,
         env: dict | None = None, cancel: threading.Event | None = None, budget: dict | None = None, progress=None) -> dict:
    # 不继承主服务的数据库密码、内部 token 等环境。PATH 只用于解释器及原生依赖定位。
    child_env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "JAVA_HOME", "LD_LIBRARY_PATH")
                 if k in os.environ}
    child_env.update({"TZ": "Asia/Shanghai", "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8",
                      "PYTHONUNBUFFERED": "1", **(env or {})})
    if os.name == "posix" and sys.prefix.startswith("/opt/sync-python"):
        child_env["PYTHONHOME"] = sys.prefix
    if budget:
        command = [sys.executable, str(Path(__file__).with_name('script_limits.py')), json.dumps(budget), *command]
    with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as output:
        stdin.write(json.dumps(payload or {}, ensure_ascii=False).encode())
        stdin.seek(0)
        process = subprocess.Popen(command, cwd=root, env=child_env, stdin=stdin,
                                   stdout=output, stderr=subprocess.STDOUT,
                                   start_new_session=os.name == "posix")
        deadline = time.monotonic() + timeout
        next_progress = time.monotonic()
        try:
            while process.poll() is None:
                if cancel is not None and cancel.is_set():
                    raise RuntimeError("脚本已取消")
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"脚本执行超过 {timeout} 秒")
                if os.fstat(output.fileno()).st_size > MAX_OUTPUT_BYTES:
                    raise RuntimeError("脚本日志超过 128KB，请使用分批进度而非打印数据集")
                if progress and hasattr(os,'pread') and time.monotonic()>=next_progress:
                    # pread 不改变与子进程共享的文件游标；实时日志也必须先脱敏。
                    progress(_redact_log(os.pread(output.fileno(),MAX_OUTPUT_BYTES,0).decode('utf-8',errors='replace'),env or {}))
                    next_progress=time.monotonic()+1
                time.sleep(0.05)
        finally:
            _stop(process)
        output.seek(0)
        log = output.read(MAX_OUTPUT_BYTES).decode("utf-8", errors="replace")
        log=_redact_log(log,env or {})
        if process.returncode:
            raise RuntimeError(f"脚本退出码 {process.returncode}: {log[-4000:]}")
        return {"exit_code": process.returncode, "log": log}


def build_script(manifest: dict, *, cancel: threading.Event | None = None) -> dict:
    """发布阶段完成语法检查及 Java 编译，将产物冻结，执行阶段绝不编译。"""
    language, entry = manifest["language"], manifest["entrypoint"]
    with tempfile.TemporaryDirectory(prefix="datagov-build-") as temp:
        root = Path(temp)
        suffix = {"python": ".py", "javascript": ".js", "java": ".java"}[language]
        file = root / (entry + suffix)
        file.write_text(manifest["source"], encoding="utf-8")
        if language == "python":
            compile(manifest["source"], str(file), "exec")
            modules = set()
            for node in ast.walk(ast.parse(manifest["source"])):
                if isinstance(node, ast.Import):
                    modules.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    modules.add(node.module.split(".")[0])
            missing = [module for module in sorted(modules) if importlib.util.find_spec(module) is None]
            if missing:
                raise ValueError("执行器缺少离线 Python 依赖：" + ", ".join(missing))
            artifacts = {}
        elif language == "javascript":
            node = shutil.which("node")
            if not node:
                raise ValueError("执行器没有安装 Node.js")
            _run([node, "--check", str(file)], root, timeout=30, cancel=cancel)
            modules=sorted(set(re.findall(r'''(?:require\(\s*|from\s+|import\s+)['"]([^'"]+)['"]''',manifest['source'])))
            if modules:
                _run([node,'-e','for (const name of JSON.parse(process.argv[1])) require.resolve(name)',json.dumps(modules)],
                    root,timeout=30,cancel=cancel,env={'NODE_PATH':os.getenv('SCRIPT_NODE_MODULES','/opt/datagov/script-dependencies/node_modules')})
            artifacts = {}
        else:
            javac = shutil.which("javac")
            if not javac:
                raise ValueError("执行器没有安装 Java 编译环境")
            _run([javac, "-encoding", "UTF-8", "-cp", _java_classpath(root), "-d", str(root), str(file)], root, timeout=60, cancel=cancel)
            artifacts = {p.name: base64.b64encode(p.read_bytes()).decode() for p in root.glob("*.class")}
        body = {"manifest":manifest,"artifacts":artifacts,"runtime":runtime_contract(language)}
        return {**body,"checksum":checksum(body)}


def execute_script(package: dict, payload: dict, *, connections: dict | None = None,
                   cancel: threading.Event | None = None, source_access: dict | None = None, progress=None) -> dict:
    body = {"manifest": package["manifest"], "artifacts": package["artifacts"]}
    if 'runtime' in package: body['runtime'] = package['runtime']
    if checksum(body) != package.get("checksum"):
        raise ValueError("脚本产物校验和不一致")
    manifest = package["manifest"]
    if validate_script(manifest) != manifest:
        raise ValueError("脚本清单校验失败")
    language, entry = manifest["language"], manifest["entrypoint"]
    if package.get('runtime') and package['runtime']['fingerprint'] != runtime_contract(language)['fingerprint']:
        raise ValueError('运行环境或驱动版本已变化，请重新验证并发布脚本')
    validate_value(payload,manifest.get('input_schema',{}))
    with tempfile.TemporaryDirectory(prefix="datagov-script-") as temp:
        root = Path(temp)
        if language == "java":
            for name, value in package["artifacts"].items():
                if Path(name).name != name or not name.endswith(".class"):
                    raise ValueError("Java 产物路径无效")
                (root / name).write_bytes(base64.b64decode(value, validate=True))
            command = [shutil.which("java") or "java", "-Duser.timezone=Asia/Shanghai", "-cp", _java_classpath(root), entry]
        else:
            file = root / ("main.py" if language == "python" else "main.js")
            file.write_text(manifest["source"], encoding="utf-8")
            command = [sys.executable if language == "python" else (shutil.which("node") or "node"), str(file)]
        env = {"NODE_PATH": os.environ.get("SCRIPT_NODE_MODULES", "/opt/datagov/script-dependencies/node_modules")}
        if source_access:
            env.update({"DATAGOV_SOURCE_ENDPOINT": source_access["endpoint"],
                        "DATAGOV_SOURCE_GRANT": source_access["grant"]})
        for key, value in (connections or {}).items():
            env[f"DATAGOV_CONNECTION_{key}"] = json.dumps(value, ensure_ascii=False)
            config, auth = value.get("config") or {}, value.get("auth_config") or {}
            host = str(config.get("host") or "localhost")
            host = f"[{host}]" if ":" in host and not host.startswith("[") else host
            env[f"DATAGOV_CONNECTION_{key}_JDBC_URL"] = (
                f"jdbc:{value.get('target_type')}://{host}:{int(config.get('port') or 5432)}/{config.get('database', '')}")
            env[f"DATAGOV_CONNECTION_{key}_USERNAME"] = str(auth.get("username") or "")
            env[f"DATAGOV_CONNECTION_{key}_PASSWORD"] = str(auth.get("password") or "")
        result_file = root / 'result.json'
        env['DATAGOV_RESULT_PATH'] = str(result_file)
        result = _run(command, root, timeout=manifest["timeout_seconds"], payload=payload, env=env, cancel=cancel,
                      budget=manifest.get('resource_budget'),progress=progress)
        output = None
        if result_file.exists():
            if not result_file.is_file() or result_file.is_symlink() or result_file.stat().st_size > MAX_OUTPUT_BYTES:
                raise ValueError('脚本结构化结果路径或大小无效')
            output = json.loads(result_file.read_text(encoding='utf-8'))
        validate_value(output,manifest.get('output_schema',{}))
        return {**result,'output':output}


def _java_classpath(root: Path) -> str:
    dependencies = os.environ.get("SCRIPT_JAVA_DEPENDENCIES", "/opt/datagov/script-dependencies/java")
    return str(root) + os.pathsep + str(Path(dependencies) / "*")


def validate_dag(value: dict, scripts: dict[str, dict]) -> list[dict]:
    nodes = value.get("nodes")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 100:
        raise ValueError("DAG 必须包含 1~100 个节点")
    indexed = {}
    for node in nodes:
        if not isinstance(node,dict): raise ValueError('DAG 节点必须为对象')
        key = node.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or key in indexed:
            raise ValueError("DAG 节点 ID 无效或重复")
        kind = node.get("kind", "script")
        if kind == "script" and str(node.get("script_id")) not in scripts:
            raise ValueError("脚本版本不存在或尚未发布")
        if kind not in {"script", "condition", "summary"}:
            raise ValueError("不支持的 DAG 节点类型：标准同步是独立完整管道，不作为流程节点")
        if kind == 'condition':
            condition = node.get('condition')
            if (not isinstance(condition,dict) or set(condition)-{'source','path','equals'}
                    or not isinstance(condition.get('path'),list) or 'equals' not in condition):
                raise ValueError('条件节点需声明 source/path/equals，不执行任意表达式')
            if any(not isinstance(part,str) for part in condition['path']):
                raise ValueError('条件路径必须为字段名列表')
            if condition.get('source') not in list(node.get('depends_on') or []):
                raise ValueError('条件来源必须声明为上游依赖')
        indexed[key] = {**node, "kind": kind, "depends_on": list(node.get("depends_on") or [])}
    ordered = []
    while indexed:
        ready = [key for key, node in indexed.items()
                 if all(dependency in {n["id"] for n in ordered} for dependency in node["depends_on"])]
        if not ready:
            raise ValueError("DAG 存在循环或未知依赖")
        for key in ready:
            ordered.append(indexed.pop(key))
    return ordered
