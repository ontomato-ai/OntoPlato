"""Skill catalog and filesystem governance API.

Runtime Skill loading is handled by DeepAgents native `skills=` support after
SkillAssetResolver materializes portable SKILL.md packages. This router is only
a control-plane view over those packages.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Literal, Optional
import shutil
import tempfile
import zipfile

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.log_config import get_logger
from services.ai_runtime.builtin_skill_markdown import (
    MAX_MARKDOWN_BYTES,
    list_markdown,
    publish_markdown,
    read_markdown,
)
from app.schemas_base import BaseResponse
from services.ai_runtime.workspace_paths import project_workspace_root
from app.services.authz.project_access import verify_project_access
from services.ai_runtime.skill_packages import (
    SkillPackage,
    SkillPackageResolver,
    clear_skill_package_cache,
)
from services.ai_runtime.skill_assets import clear_skill_asset_cache
from services.ai_runtime.deepagents_kernel import clear_deepagents_kernel_cache
from services.ai_runtime.skill_scaffold import SkillScaffoldService, normalize_skill_id

router = APIRouter(prefix="/skills", tags=["技能管理"])
logger = get_logger(__name__)


class SkillCreateReq(BaseModel):
    name: str
    skill_id: str
    description: str
    system_prompt: str = ""
    category: str = "general"
    agent_type: str = "chat"
    # 路由提示（可迁移卡片字段）：会被注入模型的 Skill 目录，渲染成「（适用：…）」。
    # 缺省时技能仍可用，但模型只看到 description，可发现性弱于内置技能。
    when_to_use: list[str] = []
    not_when_to_use: list[str] = []


class SkillFileUpdateRequest(BaseModel):
    file_path: str
    content: str
    project_id: Optional[int] = None


class BuiltinMarkdownUpdateRequest(BaseModel):
    file_path: str = Field(min_length=1, max_length=512)
    content: str = Field(max_length=MAX_MARKDOWN_BYTES)
    expected_revision: str = Field(pattern=r"^[a-f0-9]{64}$")


def get_scaffold_service() -> SkillScaffoldService:
    return SkillScaffoldService()


def _resolver(
    project_id: int | None = None, user_id: int | None = None
) -> SkillPackageResolver:
    return SkillPackageResolver(project_id=project_id, user_id=user_id)


def _clear_skill_runtime_caches() -> None:
    clear_skill_package_cache()
    clear_skill_asset_cache()
    clear_deepagents_kernel_cache()


def _package_payload(package: SkillPackage) -> dict[str, Any]:
    return {
        "skill_id": package.skill_key,
        "name": package.name,
        "display_name": package.display_name,
        "standard_name": package.standard_name,
        "provider_id": package.provider_id,
        "compatibility": package.compatibility,
        "revision": package.revision,
        "replaces": package.replaces,
        "project_id": package.project_id,
        "version": package.version,
        "description": package.description,
        "when_to_use": package.when_to_use,
        "not_when_to_use": package.not_when_to_use,
        "entry_actions": package.entry_actions,
        "dimension": package.source_scope,
        "source_scope": package.source_scope,
        "skill_type": package.skill_type,
        "category": package.category,
        "module": package.module,
        "stage": package.stage,
        "status": package.status,
        "tags": package.tags,
        "dependencies": package.dependencies,
        "required_skills": [],
        "agent_type": package.module,
        "file_path": package.path,
        "lifecycle": {"status": package.status},
        "references": {},
        "rule_domains": package.rule_refs,
        "rule_refs": package.rule_refs,
        "tool_refs": package.recommended_tool_keys,
        "memory_profiles": package.memory_profiles,
        "runtime_requirements": package.runtime_requirements,
        "platform_support": package.platform_support,
        "workbench_support": package.workbench_support,
        "graph_unit_type": "skill",
        "config": {
            "skill_type": package.skill_type,
            "category": package.category,
            "runtime_requirements": package.runtime_requirements,
            "platform_support": package.platform_support,
            "workbench_support": package.workbench_support,
            "tool_policy": package.tool_policy,
            "output_contract": package.output_contract,
            "rubric_max_iterations": package.rubric_max_iterations,
            "artifact_types": package.artifact_types,
            "business_refresh_events": package.business_refresh_events,
            "subagents": package.subagents,
            "permissions": package.permissions,
        },
    }


def _find_package(skill_id: str, project_id: int | None = None, user_id: int | None = None) -> SkillPackage:
    candidates = [skill_id, skill_id.replace("-", "_"), normalize_skill_id(skill_id)]
    for candidate in candidates:
        package = _resolver(project_id, user_id).resolve(candidate)
        if package:
            return package
    raise NotFoundException("Skill", skill_id)


def _skill_user_id(package: SkillPackage) -> int | None:
    """从 user 作用域 skill 的存储路径里提取 user_id（如 storage/user/1/skills/...）。"""
    path = str(package.path).replace("\\", "/")
    parts = path.split("/")
    for i, part in enumerate(parts[:-3]):
        if (
            part.lower() == "storage"
            and i + 3 < len(parts)
            and parts[i + 1] == "user"
            and parts[i + 3] == "skills"
        ):
            try:
                return int(parts[i + 2])
            except (ValueError, TypeError):
                return None
    return None


async def _assert_skill_mutable(package: SkillPackage, current_user, db: AsyncSession) -> None:
    """确保当前用户有权限修改/删除该 Skill（禁止改内置，区分作用域权限）。"""
    scope = str(package.source_scope or "").strip().lower()
    if scope == "builtin":
        raise BadRequestException(
            "内置 Skill 不可修改或删除——如需调整请直接在服务器端编辑 backend/skills 目录文件"
        )
    if scope == "system_published":
        if not getattr(current_user, "is_superuser", False):
            raise BadRequestException("只有管理员可以修改或删除全系统 Skill")
    if scope == "user_published":
        uid = _skill_user_id(package)
        if uid is not None and int(uid) != int(getattr(current_user, "id", 0) or 0):
            raise BadRequestException("只能修改或删除自己的私人 Skill")
    if scope == "project_published" and package.project_id is not None:
        await verify_project_access(int(package.project_id), current_user, db)


def _skill_root(package: SkillPackage) -> Path:
    return Path(package.path).parent


def _safe_relative_path(relative_path: str) -> Path:
    raw = str(relative_path or "").replace("\\", "/").strip().lstrip("/")
    path = Path(raw)
    if not raw or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise BadRequestException("非法 Skill 文件路径")
    if path.parts == ("SKILL.md",):
        return path
    if path.parts[0] in {"references", "prompts", "scripts", "templates", "assets", "subagents"}:
        return path
    raise BadRequestException(
        "仅允许访问 SKILL.md 以及 references/prompts/scripts/templates/assets/subagents 下的文件"
    )


def _safe_package_file(package: SkillPackage, relative_path: str) -> Path:
    root = _skill_root(package).resolve()
    target = (root / _safe_relative_path(relative_path)).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise BadRequestException("非法 Skill 文件路径") from exc
    return target


def _list_package_dir(package: SkillPackage, relative_dir: str) -> list[dict[str, Any]]:
    directory = _safe_package_file(package, f"{relative_dir}/.keep").parent
    if not directory.exists() or not directory.is_dir():
        return []
    return [
        {
            "name": item.name,
            "path": str(item.relative_to(_skill_root(package))).replace("\\", "/"),
            "size": item.stat().st_size,
            "modified_at": datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc).isoformat(),
        }
        for item in sorted(directory.iterdir())
        if item.is_file()
    ]


def _write_skill_archive(
    root: Path,
    zip_path: Path,
    *,
    export_format: Literal["agent-skills", "data-gov"],
) -> None:
    if export_format not in {"agent-skills", "data-gov"}:
        raise BadRequestException("不支持的 Skill 导出格式")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(root.rglob("*"), key=lambda path: path.as_posix()):
            if not item.is_file():
                continue
            relative = item.relative_to(root)
            if export_format == "agent-skills" and relative.parts[0] == ".data-gov":
                continue
            archive.write(item, relative.as_posix())


def _delete_export_file(path: str) -> None:
    Path(path).unlink(missing_ok=True)


@router.get("")
async def list_skills(
    dimension: Optional[str] = Query(None),
    agent_type: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    project_id: Optional[int] = Query(None),
    current_user=Depends(get_current_user),
    include_builtin: bool = False,
):
    resolver = _resolver(project_id, getattr(current_user, "id", None))
    resolved = resolver.list_packages()
    if include_builtin and getattr(current_user, "is_superuser", False):
        visible = {package.skill_key for package in resolved if package.source_scope == "builtin"}
        resolved += [
            package for package in SkillPackageResolver(skills_roots=[resolver.skills_root]).list_packages()
            if package.skill_key not in visible
        ]
    packages = [_package_payload(package) for package in resolved]
    if dimension:
        packages = [item for item in packages if item["dimension"] == dimension or item["source_scope"] == dimension]
    if agent_type:
        packages = [item for item in packages if item["agent_type"] == agent_type or item["module"] == agent_type]
    if tag:
        packages = [item for item in packages if tag in item.get("tags", [])]
    return {"skills": packages, "total": len(packages)}


@router.post("/create")
async def create_skill(request: SkillCreateReq, current_user=Depends(get_current_user)):
    if not getattr(current_user, "is_superuser", False):
        raise BadRequestException("只有管理员可以创建全系统 Skill——如需创建个人 Skill 请使用上传导入")
    result = get_scaffold_service().create_skill(
        name=request.name,
        skill_id=request.skill_id,
        description=request.description,
        body=request.system_prompt,
        scope="system",
        category=request.category,
        created_by=getattr(current_user, "id", None),
        metadata={"agent_type": request.agent_type},
        when_to_use=request.when_to_use,
        not_when_to_use=request.not_when_to_use,
    )
    _clear_skill_runtime_caches()
    return BaseResponse.ok(message=f"Skill '{request.name}' 创建成功", data=result)


@router.post("/import")
async def import_skill(
    file: UploadFile = File(...),
    project_id: Optional[int] = Query(None),
    scope: Optional[str] = Query(None, description="生效范围：system=全系统 / project=本项目 / user=仅自己全局"),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # 未显式指定 scope 时沿用旧语义：有 project_id 即项目范围，否则全系统（需管理员）。
    normalized_scope = (scope or "").strip().lower() or (
        "project" if project_id else "system"
    )
    if normalized_scope not in {"system", "project", "user"}:
        raise BadRequestException("scope 必须是 system / project / user")
    if normalized_scope == "system" and not getattr(current_user, "is_superuser", False):
        raise BadRequestException("只有管理员可以把 Skill 发布到全系统")
    if normalized_scope == "project" and not project_id:
        raise BadRequestException("项目范围必须提供 project_id")
    if normalized_scope == "project":
        await verify_project_access(project_id, current_user, db)
    try:
        result = get_scaffold_service().import_skill_bytes(
            filename=file.filename or "SKILL.md",
            content=await file.read(),
            project_id=project_id,
            scope=normalized_scope,
            user_id=getattr(current_user, "id", None),
            imported_by=getattr(current_user, "id", None),
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    _clear_skill_runtime_caches()
    return BaseResponse.ok(message=f"Skill '{result['name']}' 导入成功", data=result)


@router.post("/check-syntax")
async def check_python_syntax(request: dict):
    import ast

    script = str((request or {}).get("script") or "")
    if not script.strip():
        return BaseResponse.ok(data={"valid": True, "errors": []})
    try:
        ast.parse(script)
    except SyntaxError as exc:
        return BaseResponse.ok(data={"valid": False, "errors": [{"line": exc.lineno or 0, "col": exc.offset or 0, "msg": exc.msg}]})
    return BaseResponse.ok(data={"valid": True, "errors": []})


@router.post("/run-script")
async def run_adhoc_script(request: dict, current_user=Depends(get_current_user)):
    script = str((request or {}).get("script") or "")
    if not script:
        raise BadRequestException("缺少 script")
    pid = (request or {}).get("project_id", 0)
    from app.config import settings
    from services.sandbox.restricted_process_sandbox import RestrictedProcessSandbox

    # 项目级：技能脚本属于项目资产（不是会话私有生成物），按项目共享工作区执行。
    workspace = project_workspace_root(pid)
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "outputs").mkdir(exist_ok=True)
    result = await RestrictedProcessSandbox(workspace_root=str(workspace)).run(script)
    return BaseResponse.ok(data={
        "exit_code": result.exit_code,
        "stdout": result.stdout[:10000] if result.stdout else "",
        "stderr": result.stderr[:5000] if result.stderr else "",
        "artifacts": result.artifacts,
    })


@router.get("/{skill_id}")
async def get_skill(skill_id: str, project_id: Optional[int] = Query(None), current_user=Depends(get_current_user)):
    return _package_payload(_find_package(skill_id, project_id))


def _builtin_for_markdown(skill_id: str, current_user) -> tuple[SkillPackage, Path]:
    if not getattr(current_user, "is_superuser", False):
        raise ForbiddenException("只有系统管理员可以管理内置 Skill 内容")
    resolver = SkillPackageResolver()
    root = resolver.skills_root.resolve()
    # 显式定位内置包，避免同名的个人、项目或系统上传包被读写。
    package = SkillPackageResolver(skills_roots=[root]).resolve(skill_id)
    if package is None or package.source_scope != "builtin":
        raise NotFoundException("内置 Skill", skill_id)
    base = root / Path(package.path).parent.name / "SKILL.md"
    if base.parent.is_symlink() or base.is_symlink() or not base.is_file():
        raise NotFoundException("内置 Skill", skill_id)
    return package, base


@router.get("/{skill_id}/builtin-markdown")
def list_builtin_markdown(skill_id: str, current_user=Depends(get_current_user)):
    package, _ = _builtin_for_markdown(skill_id, current_user)
    return BaseResponse.ok(data=list_markdown(Path(package.path)))


@router.get("/{skill_id}/builtin-markdown/file")
def get_builtin_markdown(skill_id: str, file_path: str = Query(..., max_length=512), current_user=Depends(get_current_user)):
    package, _ = _builtin_for_markdown(skill_id, current_user)
    return BaseResponse.ok(data=read_markdown(Path(package.path), file_path))


@router.put("/{skill_id}/builtin-markdown/file")
def update_builtin_markdown(skill_id: str, request: BuiltinMarkdownUpdateRequest, current_user=Depends(get_current_user)):
    package, base = _builtin_for_markdown(skill_id, current_user)
    result = publish_markdown(base, request.file_path, request.content, request.expected_revision, current_user.id)
    logger.info(
        "builtin_skill_markdown_saved user_id=%s skill_key=%s file=%r previous_revision=%s revision=%s",
        current_user.id, package.skill_key, request.file_path, request.expected_revision, result["revision"],
    )
    return BaseResponse.ok(message="Skill Markdown 已保存并生效", data=result)


@router.get("/{skill_id}/content")
async def get_skill_content(skill_id: str, project_id: Optional[int] = Query(None), current_user=Depends(get_current_user)):
    package = _find_package(skill_id, project_id)
    path = Path(package.path)
    content = path.read_text(encoding="utf-8-sig")
    return BaseResponse.ok(data={"content": content, "size": path.stat().st_size}).model_dump()


@router.get("/{skill_id}/files")
async def get_skill_files(skill_id: str, project_id: Optional[int] = Query(None), current_user=Depends(get_current_user)):
    package = _find_package(skill_id, project_id)
    root = _skill_root(package)
    files = []
    for item in root.rglob("*"):
        if item.is_file():
            files.append({
                "path": str(item.relative_to(root)).replace("\\", "/"),
                "name": item.name,
                "type": "file",
                "size": item.stat().st_size,
                "updated_at": datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc).isoformat(),
            })
    return BaseResponse.ok(data=files)


@router.get("/{skill_id}/files/{file_path:path}")
async def get_skill_file_content(
    skill_id: str,
    file_path: str,
    project_id: Optional[int] = Query(None),
    current_user=Depends(get_current_user),
):
    package = _find_package(skill_id, project_id)
    target = _safe_package_file(package, file_path)
    if not target.exists() or not target.is_file():
        raise NotFoundException("SkillFile", file_path)
    content = target.read_text(encoding="utf-8-sig")
    return BaseResponse.ok(data={"path": file_path, "content": content, "size": target.stat().st_size})


@router.put("/{skill_id}/files")
async def update_skill_file(skill_id: str, request: SkillFileUpdateRequest, current_user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    package = _find_package(skill_id, request.project_id, getattr(current_user, "id", None))
    await _assert_skill_mutable(package, current_user, db)
    target = _safe_package_file(package, request.file_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(request.content, encoding="utf-8")
    _clear_skill_runtime_caches()
    return BaseResponse.ok(data={"path": request.file_path, "size": target.stat().st_size})


@router.get("/{skill_id}/scripts")
async def get_skill_scripts(skill_id: str, project_id: Optional[int] = Query(None), current_user=Depends(get_current_user)):
    return BaseResponse.ok(data={"scripts": _list_package_dir(_find_package(skill_id, project_id), "scripts")}).model_dump()


@router.get("/{skill_id}/scripts/{script_name}")
async def get_skill_script_content(skill_id: str, script_name: str, project_id: Optional[int] = Query(None), current_user=Depends(get_current_user)):
    return await get_skill_file_content(skill_id, f"scripts/{script_name}", project_id, current_user)


@router.get("/{skill_id}/references")
async def get_skill_references(skill_id: str, project_id: Optional[int] = Query(None), current_user=Depends(get_current_user)):
    refs = _list_package_dir(_find_package(skill_id, project_id), "references")
    return BaseResponse.ok(data={"references": [{"name": item["name"], "preview": "", "size": item["size"], "path": item["path"]} for item in refs]}).model_dump()


@router.get("/{skill_id}/references/{ref_name}")
async def get_skill_reference_content(skill_id: str, ref_name: str, project_id: Optional[int] = Query(None), current_user=Depends(get_current_user)):
    return await get_skill_file_content(skill_id, f"references/{ref_name}", project_id, current_user)


@router.delete("/{skill_id}")
async def delete_skill(skill_id: str, project_id: Optional[int] = Query(None), scope: Optional[str] = Query(None), current_user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    package = _find_package(skill_id, project_id, getattr(current_user, "id", None))
    await _assert_skill_mutable(package, current_user, db)
    # 从 package 的作用域推导删除目标，不信任客户端传入的 scope（防越权删其它作用域同名 skill）
    effective_scope = {
        "system_published": "system",
        "project_published": "project",
        "user_published": "user",
    }.get(str(package.source_scope or "").strip(), "system")
    deleted = get_scaffold_service().delete_skill(
        skill_id,
        project_id=project_id,
        scope=effective_scope,
        user_id=getattr(current_user, "id", None),
    )
    if not deleted:
        raise NotFoundException("Skill", skill_id)
    _clear_skill_runtime_caches()
    return BaseResponse.ok(data={"skill_id": skill_id, "deleted": True})


@router.get("/{skill_id}/download")
async def download_skill(
    skill_id: str,
    project_id: Optional[int] = Query(None),
    export_format: Literal["agent-skills", "data-gov"] = Query(
        "agent-skills", alias="format"
    ),
    current_user=Depends(get_current_user),
):
    package = _find_package(skill_id, project_id)
    root = _skill_root(package)
    temp_dir = Path(tempfile.gettempdir()) / "data_gov_skill_downloads"
    temp_dir.mkdir(parents=True, exist_ok=True)
    descriptor, archive_name = tempfile.mkstemp(
        prefix=f"{package.skill_key}-{export_format}-",
        suffix=".zip",
        dir=temp_dir,
    )
    os.close(descriptor)
    zip_path = Path(archive_name)
    try:
        _write_skill_archive(root, zip_path, export_format=export_format)
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise
    download_name = package.standard_name or package.skill_key
    if export_format == "data-gov":
        download_name = f"{download_name}-data-gov"
    return FileResponse(
        path=str(zip_path),
        filename=f"{download_name}.zip",
        media_type="application/zip",
        background=BackgroundTask(_delete_export_file, str(zip_path)),
    )
