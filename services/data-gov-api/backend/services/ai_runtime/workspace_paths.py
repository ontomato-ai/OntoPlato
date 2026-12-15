"""工作区路径的唯一事实源：**项目级共享输入 / 会话私有生成物**（用户 2026-09-25 拍板）。

背景（为什么要分会话）：
    以前所有 AI 工作区都是 ``storage/<project_id>/workspace`` 一个根，模型拿到的工作区契约是
    ``read_policy: workspace_only``。于是同一项目的两个会话**共享同一批文件**——
    A 会话写的方案/进度文件会被 B 会话读到，导致串读、甚至理解错会话目标。

现在的两级布局::

    storage/<project_id>/workspace                                  # 项目共享 / 历史区（AI 不再读）
    storage/<project_id>/conversations/<safe_conversation_id>/workspace   # 会话私有工作区

注意路径长度：会话工作区比旧的 ``<pid>/workspace`` 多一层，会话目录名由
``safe_conversation_dirname`` 截断到有界长度，避免在 Windows（MAX_PATH≈260）下 mkdir ENOENT。

约定：
    - ``inputs/ uploads/ work/ scripts/ outputs/ artifacts/ temp/`` 都建在**会话工作区**里；
      上传文件、知识资产、数据源结构等「项目级输入」由运行时按需拷入本会话工作区（每轮重建），
      仍然属于项目资产，跨会话共享；
    - **AI 生成的过程文件与产物只在本会话工作区**，其它会话看不到（含 ``artifacts/deliverables``）；
    - 存量 ``storage/<project_id>/workspace`` 原样保留，作为「项目共享/历史」区，只给非 AI 场景
      （历史产物下载、质量报告等）使用，AI 读取一律走会话工作区。

本模块是唯一事实源：**不要再在别处拼 ``/ "workspace"`` 字符串**（历史上有 ~15 处硬编码，
新增一处漏改就会重新打开串读口子）。
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path, PurePosixPath

from app.config import settings

#: 项目共享 / 历史工作区目录名（保持历史值，存量文件不动）
LEGACY_WORKSPACE_DIRNAME = "workspace"
#: 会话工作区的父目录名
CONVERSATIONS_DIRNAME = "conversations"
#: 会话工作区里要保证存在的标准目录（与 context_assembly 的工作区契约一致）
#:
#: ``outputs/`` 是「脚本产物交给平台业务工具」的唯一目录（register_file / import_sql_dump /
#: import_normalized_workbook 只读 uploads|outputs；2026-10-15 起 manage_source_data 不再读文件）。
#: 2026-09-21 之前这里没建、提示词也没提，模型只在 work/ 里造文件，平台读不到 →
#: 真机上「脚本造数 → 登记数据源」这条路反复失败；目录清单集中到这里后不要再各处分头维护。
WORKSPACE_DIRECTORIES: tuple[str, ...] = (
    "inputs",
    "inputs/artifacts",
    "inputs/datasources",
    "uploads",
    "work",
    "scripts",
    "outputs",
    "artifacts",
    "artifacts/internal",
    "artifacts/deliverables",
    "temp",
)

_SAFE_CONVERSATION_RE = re.compile(r"[^A-Za-z0-9._-]+")
#: 会话目录名前缀上限（超长一律截断 + 短哈希）。
#: 注意 Windows 的 MAX_PATH≈260：会话目录比旧的 ``<pid>/workspace`` 多一层，
#: 目录名必须**有界**，否则开发机/Windows 现场的长 tmp 路径下 mkdir 会 ENOENT。
_MAX_CONVERSATION_DIRNAME = 24


def storage_root(settings_obj: object | None = None) -> Path:
    """存储根：``STORAGE_ROOT`` 环境变量优先（compose 契约：它与 ``FILE_STORAGE_PATH`` 必须同一卷），
    其次传入的 settings 对象（工具/测试会 mock 自己那份 settings），最后全局 settings / ``storage``。"""

    environment_root = str(os.getenv("STORAGE_ROOT") or "").strip()
    if environment_root:
        return Path(environment_root).expanduser().resolve()
    source = settings_obj if settings_obj is not None else settings
    configured = str(getattr(source, "FILE_STORAGE_PATH", "") or "").strip()
    return Path(configured or "storage").expanduser().resolve()


def require_project_id(project_id: int | str | None) -> int:
    pid = int(project_id or 0)
    if pid <= 0:
        raise ValueError("项目 ID 无效")
    return pid


def safe_conversation_dirname(conversation_id: str | None) -> str:
    """把会话 ID 映射成安全、确定、唯一、**长度有界**的目录名。

    - 只保留 ``[A-Za-z0-9._-]``，其余（``/``、``\\``、中文、空格…）替换成 ``_``；
    - 去掉前导点，避免生成隐藏目录；拒绝空值；
    - 一旦发生替换、或超过 ``_MAX_CONVERSATION_DIRNAME``，就截断并追加会话 ID 的短哈希，
      保证不同会话不会撞到同一个目录，也保证路径总长可控（Windows MAX_PATH 限制）。
    """

    raw = str(conversation_id or "").strip()
    if not raw:
        raise ValueError("缺少会话 ID：会话级工作区必须带会话")
    sanitized = _SAFE_CONVERSATION_RE.sub("_", raw).strip("_")
    sanitized = sanitized.lstrip(".") or "session"
    if sanitized == raw and len(sanitized) <= _MAX_CONVERSATION_DIRNAME:
        return sanitized
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    return f"{sanitized[:_MAX_CONVERSATION_DIRNAME]}-{digest}"


def _resolve_base(base: object | None = None, settings_obj: object | None = None) -> Path:
    """解析存储根：调用方显式传入 base 优先，否则按 storage_root 的优先级。"""

    if base is not None and str(base).strip():
        return Path(str(base)).expanduser().resolve()
    return storage_root(settings_obj)


def project_workspace_root(
    project_id: int | str | None,
    *,
    base: object | None = None,
    settings_obj: object | None = None,
) -> Path:
    """项目共享 / 历史工作区（``storage/<project_id>/workspace``）。非 AI 场景用。"""

    pid = require_project_id(project_id)
    return (_resolve_base(base, settings_obj) / str(pid) / LEGACY_WORKSPACE_DIRNAME).resolve()


def conversation_workspace_root(
    project_id: int | str | None,
    conversation_id: str | None,
    *,
    base: object | None = None,
    settings_obj: object | None = None,
) -> Path:
    """会话私有工作区（``storage/<project_id>/conversations/<safe_id>/workspace``）。"""

    pid = require_project_id(project_id)
    safe_id = safe_conversation_dirname(conversation_id)
    return (
        _resolve_base(base, settings_obj)
        / str(pid)
        / CONVERSATIONS_DIRNAME
        / safe_id
        / LEGACY_WORKSPACE_DIRNAME
    ).resolve()


def resolve_workspace_root(
    project_id: int | str | None,
    conversation_id: str | None = None,
    *,
    supplied_root: object | None = None,
    require_conversation: bool = False,
    base: object | None = None,
    settings_obj: object | None = None,
) -> Path:
    """解析工作区根：给会话 ID 就取会话私有根，否则取项目共享根。

    ``supplied_root`` 是调用方（工具 payload / 会话上下文）带下来的根，必须与解析结果一致，
    否则报错——这条断言就是"工作区不属于当前项目/会话"的守卫，历史上它只校验项目，
    现在连会话一起校验，避免旧会话根被复用到新会话上。

    ``base`` / ``settings_obj`` 让调用方用**自己那份** settings 指定存储根（工具测试会 mock settings）。
    """

    expected = (
        conversation_workspace_root(project_id, conversation_id, base=base, settings_obj=settings_obj)
        if conversation_id
        else project_workspace_root(project_id, base=base, settings_obj=settings_obj)
    )
    if require_conversation and not conversation_id:
        raise ValueError("缺少会话 ID：会话级工作区必须带会话")
    if supplied_root is not None and str(supplied_root).strip():
        actual = Path(str(supplied_root)).expanduser().resolve()
        if actual != expected:
            raise ValueError("工作区不属于当前项目或会话")
    return expected


def resolve_table_input_file(root: Path, value: str) -> tuple[str, Path]:
    """Resolve a Harness read_path under the supplied conversation workspace."""
    path = PurePosixPath(str(value).replace("\\", "/").removeprefix("/"))
    folders = path.parts
    allowed = folders[:1] in {("uploads",), ("outputs",)} or folders[:2] == (
        "inputs", "turn_attachments",
    )
    if not allowed or ".." in folders:
        raise ValueError("请选择当前会话 uploads/、outputs/ 或 inputs/turn_attachments/ 下的文件")
    resolved = (root / path).resolve()
    allowed_root = root.joinpath(*folders[:2]) if folders[0] == "inputs" else root / folders[0]
    if not resolved.is_relative_to(allowed_root) or not resolved.is_file():
        raise ValueError(f"会话文件不存在或不可读：{path}")
    return path.as_posix(), resolved


def ensure_workspace_layout(workspace_root: Path | str) -> tuple[list[str], list[dict[str, str]]]:
    """建出标准目录，返回 ``(directories, errors)``（errors 用于把失败透出给模型/审计）。"""

    root = Path(workspace_root).resolve()
    directories = list(WORKSPACE_DIRECTORIES)
    errors: list[dict[str, str]] = []
    for directory in directories:
        try:
            (root / directory).mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # pragma: no cover - 依赖真实磁盘状态
            errors.append({"directory": directory, "error": str(exc)[:300]})
    return directories, errors
