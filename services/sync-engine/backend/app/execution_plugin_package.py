"""DAG 能力包契约。上传只登记声明，不从 ZIP 执行任意代码或下载运行时。

执行引擎属于受控共享执行器；包声明其使用的 ABI 和语言，缺包时引擎禁止领任务。
包登记保存在同步数据库，API 和 worker 看到相同状态，不依赖各容器本地文件。
"""
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
import zipfile

PLUGIN_NAME = "sync.script_dag"
PACKAGE_ID = "script-dag-package"
MANIFEST = {"name": PLUGIN_NAME, "display_name": "DAG 脚本执行插件", "version": "1.0.0",
    "plugin_type": "data_sync_extension", "runtime": "shared-executor/v1",
    "capabilities": ["script.publish", "dag.execute"], "languages": ["java", "python", "javascript"]}

def validate_package(content: bytes) -> dict:
    if len(content) > 1024 * 1024:
        raise ValueError("DAG 能力包不能超过 1 MiB")
    with zipfile.ZipFile(BytesIO(content)) as archive:
        files = archive.infolist()
        if len(files) > 30 or sum(f.file_size for f in files) > 2 * 1024 * 1024:
            raise ValueError("DAG 能力包解压大小或文件数超限")
        names = set()
        for item in files:
            if item.flag_bits & 1:
                raise ValueError('插件包不支持加密 ZIP')
            path = PurePosixPath(item.filename)
            if path.is_absolute() or '..' in path.parts or '\\' in item.filename or item.filename in names:
                raise ValueError("DAG 能力包包含非法或重复路径")
            if item.filename not in {"plugin.json", "使用说明.md"}:
                raise ValueError("此能力包只支持 plugin.json 和使用说明.md；运行引擎由离线执行器提供")
            names.add(item.filename)
        manifest = json.loads(archive.read("plugin.json"))
    if not isinstance(manifest, dict) or any(manifest.get(k) != MANIFEST[k] for k in
        ('name', 'plugin_type', 'runtime', 'capabilities', 'languages')):
        raise ValueError("DAG 插件身份、运行契约或语言声明不受支持")
    if not re.fullmatch(r'\d+\.\d+\.\d+', str(manifest.get('version', ''))):
        raise ValueError("插件版本必须为三段数字")
    return {**manifest, 'display_name': MANIFEST['display_name']}

def build_package() -> bytes:
    result = BytesIO()
    with zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('plugin.json', json.dumps(MANIFEST, ensure_ascii=False, indent=2))
        archive.writestr('使用说明.md', '在插件管理上传此包后启用。脚本与 DAG 使用共享执行器的离线 Java/Python/JS 环境；不需要新容器。\n停用或卸载前须等待或取消活动任务。卸载保留脚本及历史日志。内置数据、ontomap、术语和知识同步不依赖本插件。\n')
    return result.getvalue()

def package_row(conn, *, lock=False):
    return conn.execute("select status,payload from execution_assets where project_id=0 and id=?"
        + (" for update" if lock else ""), (PACKAGE_ID,)).fetchone()

def package_enabled(conn, *, lock=False):
    if lock:
        conn.execute("select pg_advisory_xact_lock(73129410)")
    row = package_row(conn, lock=lock)
    return bool(row and row['status'] == 'enabled')
