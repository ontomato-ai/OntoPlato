"""Skill scaffold tool adapters — 让 Harness Agent 在对话里创建/导入 Skill 包。

复用 ``SkillScaffoldService``（与治理中心 API 同一事实源），并在成功后清理
Skill 运行时缓存，使新 Skill 在下一轮即可被 ``SkillPackageResolver`` 发现。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from app.config import settings
from services.ai_runtime.workspace_paths import (
    conversation_workspace_root,
    project_workspace_root,
)
from services.tools.tool_result import build_tool_result


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _payload_int(payload: dict[str, Any], key: str, conversation: Any = None) -> Optional[int]:
    value = payload.get(key) or getattr(conversation, key, None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _payload_text_list(payload: dict[str, Any], key: str) -> list[str]:
    """取字符串数组参数（用于 when_to_use / not_when_to_use 这类路由提示）。"""

    value = payload.get(key)
    if isinstance(value, str):
        value = [item for item in value.splitlines()]
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item or "").strip()]


def _payload_uid(payload: dict[str, Any], conversation: Any = None) -> Optional[int]:
    return _payload_int(payload, "current_user_id", conversation) or _payload_int(
        payload, "user_id", conversation
    )


def _clear_skill_runtime_caches() -> None:
    """Clear process-local skill caches after a scaffold mutation."""
    try:
        from services.ai_runtime.skill_packages import clear_skill_package_cache

        clear_skill_package_cache()
    except Exception:  # pragma: no cover - caches are best-effort
        pass
    try:
        from services.ai_runtime.skill_assets import clear_skill_asset_cache

        clear_skill_asset_cache()
    except Exception:  # pragma: no cover - caches are best-effort
        pass


def _resolve_runtime_file_path(
    file_path: Any,
    *,
    project_id: Optional[int] = None,
    conversation_id: str = "",
) -> str:
    """Resolve Agent-visible workspace paths to physical storage paths.

    Mirrors ``attachment._resolve_runtime_file_path``：``/inputs/...``、``/uploads/...``、
    ``uploads/...`` 等虚拟路径落到**本会话**工作区（用户 2026-09-25：文件分项目 + 分会话），
    项目共享/历史工作区只作存量兜底。
    """
    raw = str(file_path or "").strip()
    if not raw:
        return raw
    normalized = raw.replace("\\", "/").lstrip("/")
    path = Path(raw)
    if path.is_absolute():
        return str(path)
    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()
    candidates: list[Path] = []
    if project_id:
        session_root = conversation_workspace_root(
            project_id,
            str(conversation_id or "").strip() or None,
        )
        candidates.append(session_root / normalized)
        if str(conversation_id or "").strip():
            candidates.append(project_workspace_root(project_id) / normalized)
    candidates.append(storage_root / normalized)
    candidates.append(Path(normalized).resolve())
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return str(candidates[0]) if candidates else raw


async def _resolve_owner_user(db: Any, conversation: Any) -> Any:
    """从会话 owner 解析 User（只读 owner_user_id 列，避免懒加载 owner 触发 greenlet 同步 IO）。"""
    owner_id = getattr(conversation, "owner_user_id", None)
    if not owner_id and conversation is not None:
        owner_id = getattr(conversation, "user_id", None)
    if not owner_id or db is None:
        return None
    try:
        from app.models import User

        return await db.get(User, int(owner_id))
    except Exception:  # pragma: no cover - 防御性兜底
        return None


async def _assert_scope_allowed(
    db: Any,
    conversation: Any,
    *,
    scope: str,
    project_id: Optional[int],
) -> str | None:
    """返回拒绝原因；None 表示放行。scope 权限与治理中心 API 同口径：
    system=仅超管、project=项目成员、user=仅本人。"""
    owner = await _resolve_owner_user(db, conversation)
    if scope == "system":
        if not (owner is not None and getattr(owner, "is_superuser", False)):
            return "只有管理员可以创建/导入全系统 Skill"
        return None
    if scope == "project":
        if project_id is None:
            return "项目范围必须提供 project_id"
        if owner is None:
            return "无法识别当前用户，已拒绝项目范围 Skill 操作"
        try:
            from app.services.authz.project_access import verify_project_access

            await verify_project_access(int(project_id), owner, db)
        except Exception:
            return "当前用户无权在该项目内创建/导入 Skill"
        return None
    # user 作用域：仅本人，owner 即会话主人，无需额外校验
    return None


async def adapter_create_skill(
    db: Any = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    name = _payload_text(payload, "name", "display_name")
    skill_id = _payload_text(payload, "skill_id", "skill_key")
    description = _payload_text(payload, "description")
    body = _payload_text(payload, "body", "system_prompt", "content")
    category = _payload_text(payload, "category") or "general"
    if not name or not description:
        return {"error": "缺少 name 或 description"}, "missing_params", False
    if not skill_id:
        # 中文名等无法归一化为 kebab-case 时，用 name+description 的稳定哈希生成英文 id，
        # 避免 create_skill 抛 "skill_id 不能为空"。
        import hashlib

        skill_id = "skill-" + hashlib.sha256(
            f"{name}:{description}".encode("utf-8")
        ).hexdigest()[:10]

    from services.ai_runtime.skill_scaffold import SkillScaffoldService

    project_id = _payload_int(payload, "project_id", conversation)
    scope = "project" if project_id is not None else "system"
    deny_reason = await _assert_scope_allowed(
        db, conversation, scope=scope, project_id=project_id
    )
    if deny_reason:
        return {"error": deny_reason}, "forbidden", False
    service = SkillScaffoldService()
    try:
        record = service.create_skill(
            name=name,
            skill_id=skill_id,
            description=description,
            body=body,
            scope=scope,
            project_id=project_id,
            created_by=_payload_uid(payload, conversation),
            category=category,
            when_to_use=_payload_text_list(payload, "when_to_use"),
            not_when_to_use=_payload_text_list(payload, "not_when_to_use"),
        )
    except (ValueError, OSError) as exc:
        return {"error": str(exc)}, "failed", False
    _clear_skill_runtime_caches()
    return (
        build_tool_result(
            status="completed",
            summary=f"Skill '{record['name']}' 已创建",
            data={
                "skill_id": record["skill_id"],
                "name": record["name"],
                "path": record["path"],
                "source_scope": record["source_scope"],
                "scan_status": record["scan_status"],
            },
            display={"title": "创建 Skill", "summary": record["name"]},
        ),
        "completed",
        True,
    )


async def adapter_import_skill(
    db: Any = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    file_path = _payload_text(
        payload, "file_path", "read_path", "workspace_path", "registration_file_path"
    )
    file_name = _payload_text(payload, "file_name", "filename")
    if not file_path:
        return {
            "error": "缺少 file_path：请传附件在 file_context 中的 read_path"
        }, "missing_params", False

    from services.ai_runtime.skill_scaffold import SkillScaffoldService

    project_id = _payload_int(payload, "project_id", conversation)
    resolved = _resolve_runtime_file_path(
        file_path,
        project_id=project_id,
        conversation_id=_payload_text(payload, "conversation_id", "session_id")
        or str(getattr(conversation, "conversation_id", "") or ""),
    )
    try:
        content = Path(resolved).read_bytes()
    except OSError as exc:
        return {"error": f"无法读取文件：{exc}"}, "failed", False
    if not file_name:
        file_name = Path(resolved).name

    # 生效域与 import_skill_bytes 内部默认一致：有 project_id 即项目范围，否则全系统。
    effective_scope = "project" if project_id is not None else "system"
    deny_reason = await _assert_scope_allowed(
        db, conversation, scope=effective_scope, project_id=project_id
    )
    if deny_reason:
        return {"error": deny_reason}, "forbidden", False

    service = SkillScaffoldService()
    try:
        record = service.import_skill_bytes(
            filename=file_name,
            content=content,
            project_id=project_id,
            imported_by=_payload_uid(payload, conversation),
        )
    except ValueError as exc:
        return {"error": str(exc)}, "failed", False
    _clear_skill_runtime_caches()
    return (
        build_tool_result(
            status="completed",
            summary=f"Skill '{record['name']}' 已导入",
            data={
                "skill_id": record["skill_id"],
                "name": record["name"],
                "path": record["path"],
                "source_scope": record["source_scope"],
                "scan_status": record["scan_status"],
            },
            display={"title": "导入 Skill", "summary": record["name"]},
        ),
        "completed",
        True,
    )
