"""Unified Skill scaffolding and import service."""

from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from services.ai_runtime.asset_contracts import AssetManifestError
from services.ai_runtime.asset_manifest import (
    build_portable_card,
    load_skill_manifest,
    validate_agent_skill_frontmatter,
)
from services.tools.registry import get_tool_registry


MAX_IMPORT_FILES = 256
# A Skill package may legitimately contain references, templates, scripts and
# small assets.  One megabyte made those standard packages fail before their
# contents were validated.  Keep a bounded total for ZIP-bomb protection, but
# allow a practical package size.
MAX_IMPORT_UNCOMPRESSED_BYTES = 10 * 1024 * 1024
MAX_IMPORT_COMPRESSION_RATIO = 250
STANDARD_DIRS: tuple[str, ...] = ()
RECOMMENDED_FIELDS = (
    "when_to_use",
    "not_when_to_use",
    "tool_policy",
    "output_contract",
)
DANGEROUS_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bsubprocess\b", "subprocess"),
    (r"\bos\.system\b", "os.system"),
    (r"\bsocket\b", "socket"),
    (r"\beval\s*\(", "eval()"),
    (r"\bexec\s*\(", "exec()"),
    (r"\b__import__\s*\(", "__import__()"),
)


@dataclass(frozen=True)
class ImportedFile:
    path: str
    content: bytes


class SkillScaffoldService:
    """Create, import, list, and delete portable SKILL.md assets."""

    def __init__(self, *, storage_root: Path | str | None = None) -> None:
        self.storage_root = Path(storage_root or "storage")

    def create_skill(
        self,
        *,
        name: str,
        skill_id: str,
        description: str,
        body: str = "",
        scope: str = "system",
        project_id: int | None = None,
        user_id: int | None = None,
        created_by: str | int | None = None,
        category: str = "general",
        metadata: dict[str, Any] | None = None,
        when_to_use: list[str] | None = None,
        not_when_to_use: list[str] | None = None,
    ) -> dict[str, Any]:
        normalized_id = normalize_skill_id(skill_id or name)
        skill_dir = self.skill_dir(
            normalized_id, scope=scope, project_id=project_id, user_id=user_id
        )
        skill_dir.mkdir(parents=True, exist_ok=True)

        skill_md = render_standard_skill_md(
            name=normalized_id,
            display_name=name,
            description=description,
            body=body,
            category=category,
            metadata=metadata or {},
            when_to_use=when_to_use,
            not_when_to_use=not_when_to_use,
        )
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
        _write_extension_manifest(
            skill_dir / ".data-gov" / "manifest.yaml",
            _build_scaffold_manifest(
                skill_key=normalized_id,
                name=normalized_id,
                display_name=name,
                category=category,
                metadata=metadata or {},
                source_scope=_manifest_scope(scope, project_id),
                project_id=project_id,
            ),
        )
        report = self.build_compatibility_report(skill_md, package_files=[])
        record = {
            "skill_id": normalized_id,
            "name": name,
            "description": description,
            "format": report["format"],
            "scan_status": report["scan_status"],
            "source_scope": _scope_name(scope, project_id),
            "category": category,
            "path": str(skill_dir / "SKILL.md"),
            "created_at": _utc_now(),
            "created_by": created_by,
            "compatibility_report": report,
        }
        self._save_registry_record(
            record, scope=scope, project_id=project_id, user_id=user_id,
        )
        return record

    def import_skill_bytes(
        self,
        *,
        filename: str,
        content: bytes,
        project_id: int | None,
        scope: str | None = None,
        user_id: int | None = None,
        imported_by: str | int | None = None,
    ) -> dict[str, Any]:
        files = _extract_import_files(filename=filename, content=content)
        skill_md_file = next((item for item in files if item.path == "SKILL.md"), None)
        if skill_md_file is None:
            raise ValueError("导入包缺少 SKILL.md")
        skill_md = skill_md_file.content.decode("utf-8-sig")
        if not skill_md.strip():
            raise ValueError("SKILL.md 内容为空")

        meta, _body = _split_frontmatter(skill_md)
        try:
            validate_agent_skill_frontmatter(
                skill_md,
                directory_name=normalize_skill_id(str(meta.get("name") or "")),
            )
        except AssetManifestError as exc:
            raise ValueError(str(exc)) from exc
        namespaced = meta.get("metadata")
        namespaced_key = (
            namespaced.get("data-gov/skill-key")
            if isinstance(namespaced, dict)
            else None
        )
        skill_name = str(
            meta.get("name") or namespaced_key or meta.get("skill_key") or ""
        ).strip()
        if not skill_name:
            raise ValueError("SKILL.md frontmatter 缺少 name 或 skill_key 字段")
        skill_id = normalize_skill_id(skill_name)

        report = self.build_compatibility_report(skill_md, package_files=files)
        if report["scan_status"] == "blocked":
            critical_issues = [
                item for item in report.get("issues") or []
                if str(item.get("level") or "").lower() == "critical"
            ]
            details = "；".join(
                f"{item.get('path') or '未知文件'}：{item.get('message') or '未通过安全规则'}"
                for item in critical_issues[:5]
            )
            remaining = len(critical_issues) - 5
            if remaining > 0:
                details += f"；另有 {remaining} 个问题"
            advice = "请移除触发规则的危险代码或文本后重新上传（脚本只允许平台沙箱白名单能力）。"
            raise ValueError(
                f"Skill 安全扫描未通过：{details or '存在不允许的危险内容'}。{advice}"
            )

        effective_scope = (
            scope
            if scope in {"system", "project", "user"}
            else ("project" if project_id is not None else "system")
        )
        skill_dir = self.skill_dir(
            skill_id, scope=effective_scope, project_id=project_id, user_id=user_id
        )
        normalized_files = _normalize_import_manifest(
            files,
            skill_name=skill_id,
            source_scope=_manifest_scope(effective_scope, project_id),
            project_id=project_id,
        )
        temporary_dir = skill_dir.with_name(f".{skill_dir.name}.importing")
        if temporary_dir.exists():
            shutil.rmtree(temporary_dir)
        temporary_dir.mkdir(parents=True)
        for imported in normalized_files:
            target = temporary_dir / imported.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(imported.content)
        previous_dir = skill_dir.with_name(f".{skill_dir.name}.previous")
        if previous_dir.exists():
            shutil.rmtree(previous_dir)
        if skill_dir.exists():
            skill_dir.replace(previous_dir)
        temporary_dir.replace(skill_dir)
        manifest_path = skill_dir / ".data-gov" / "manifest.yaml"
        try:
            if manifest_path.exists():
                load_skill_manifest(manifest_path)
        except AssetManifestError as exc:
            shutil.rmtree(skill_dir)
            if previous_dir.exists():
                previous_dir.replace(skill_dir)
            raise ValueError(f"Skill 扩展 manifest 校验失败：{exc}") from exc
        if previous_dir.exists():
            shutil.rmtree(previous_dir)

        record = {
            "skill_id": skill_id,
            "name": str(meta.get("name") or skill_id),
            "description": str(meta.get("description") or ""),
            "format": report["format"],
            "scan_status": report["scan_status"],
            "source_scope": _scope_name(effective_scope, project_id),
            "category": str(meta.get("category") or meta.get("module") or "general"),
            "path": str(skill_dir / "SKILL.md"),
            "imported_at": _utc_now(),
            "imported_by": imported_by,
            "compatibility_report": report,
        }
        self._save_registry_record(
            record, scope=effective_scope, project_id=project_id, user_id=user_id,
        )
        return record

    def list_skills(
        self,
        *,
        project_id: int | None = None,
        user_id: int | None = None,
        include_system: bool = True,
    ) -> list[dict[str, Any]]:
        scopes: list[tuple[str, int | None, int | None]] = []
        if include_system:
            scopes.append(("system", None, None))
        if user_id is not None:
            scopes.append(("user", None, user_id))
        if project_id is not None:
            scopes.append(("project", project_id, None))
        records: dict[str, dict[str, Any]] = {}
        for scope, pid, uid in scopes:
            registry = self._load_registry(scope=scope, project_id=pid, user_id=uid)
            for skill_id, record in registry.items():
                skill_dir = self.skill_dir(
                    skill_id, scope=scope, project_id=pid, user_id=uid
                )
                if not (skill_dir / "SKILL.md").exists():
                    continue
                records[skill_id] = {
                    "skill_id": skill_id,
                    "source_scope": _scope_name(scope, pid),
                    "path": str(skill_dir / "SKILL.md"),
                    **record,
                }
        return sorted(
            records.values(),
            key=lambda item: (str(item.get("source_scope")), str(item.get("skill_id"))),
        )

    def delete_skill(
        self,
        skill_id: str,
        *,
        project_id: int | None = None,
        scope: str | None = None,
        user_id: int | None = None,
    ) -> bool:
        normalized_id = normalize_skill_id(skill_id)
        effective_scope = scope or ("project" if project_id is not None else "system")
        skill_dir = self.skill_dir(
            normalized_id, scope=effective_scope, project_id=project_id, user_id=user_id
        )
        deleted = False
        if skill_dir.exists():
            shutil.rmtree(skill_dir)
            deleted = True
        registry = self._load_registry(
            scope=effective_scope, project_id=project_id, user_id=user_id
        )
        if registry.pop(normalized_id, None) is not None:
            self._write_registry(
                registry, scope=effective_scope, project_id=project_id, user_id=user_id
            )
            deleted = True
        return deleted

    def read_skill_file(
        self,
        skill_id: str,
        *,
        relative_path: str = "SKILL.md",
        project_id: int | None = None,
    ) -> Path | None:
        normalized_id = normalize_skill_id(skill_id)
        for scope, pid in [("project", project_id), ("system", None)]:
            if scope == "project" and pid is None:
                continue
            base = self.skill_dir(normalized_id, scope=scope, project_id=pid)
            target = _safe_join(base, relative_path)
            if target and target.exists() and target.is_file():
                return target
        return None

    def list_dir(
        self, skill_id: str, *, relative_dir: str, project_id: int | None = None
    ) -> list[dict[str, Any]]:
        normalized_id = normalize_skill_id(skill_id)
        for scope, pid in [("project", project_id), ("system", None)]:
            if scope == "project" and pid is None:
                continue
            base = self.skill_dir(normalized_id, scope=scope, project_id=pid)
            directory = _safe_join(base, relative_dir)
            if directory and directory.exists() and directory.is_dir():
                return [
                    {
                        "name": item.name,
                        "size": item.stat().st_size,
                        "modified_at": datetime.fromtimestamp(
                            item.stat().st_mtime, tz=timezone.utc
                        ).isoformat(),
                    }
                    for item in sorted(directory.iterdir())
                    if item.is_file()
                ]
        return []

    def build_compatibility_report(
        self, skill_md: str, *, package_files: list[ImportedFile]
    ) -> dict[str, Any]:
        meta, body = _split_frontmatter(skill_md)
        issues = _scan_issues(skill_md, package_files)
        governance = _manifest_from_files(package_files)
        effective_meta = {**meta, **governance}
        tool_refs = _collect_tool_refs(effective_meta)
        known_tool_keys = set(get_tool_registry().load_all().keys())
        unknown_tool_refs = [tool for tool in tool_refs if tool not in known_tool_keys]
        for tool in unknown_tool_refs:
            issues.append(
                {
                    "level": "warning",
                    "code": "unknown_tool_ref",
                    "message": f"工具引用未在平台 ToolRegistry 中注册：{tool}",
                    "path": "SKILL.md",
                }
            )
        # Platform governance fields are optional for standard Agent Skills.
        # Preserve the legacy warning only when an old package still declares
        # those fields directly in SKILL.md.
        missing_fields = (
            [field for field in RECOMMENDED_FIELDS if not meta.get(field)]
            if not governance and any(field in meta for field in RECOMMENDED_FIELDS)
            else []
        )
        for field in missing_fields:
            issues.append(
                {
                    "level": "warning",
                    "code": "missing_recommended_field",
                    "message": f"建议补充标准字段：{field}",
                    "path": "SKILL.md",
                }
            )
        scan_status = (
            "blocked"
            if any(item["level"] == "critical" for item in issues)
            else ("warning" if issues else "clean")
        )
        return {
            "format": _detect_format(meta, body),
            "scan_status": scan_status,
            "issues": issues,
            "missing_recommended_fields": missing_fields,
            "tool_refs": tool_refs,
            "unknown_tool_refs": unknown_tool_refs,
            "resource_counts": {
                "references": _count_prefix(package_files, "references/"),
                "prompts": 0,
                "scripts": _count_prefix(package_files, "scripts/"),
                "templates": _count_prefix(package_files, "templates/"),
                "assets": _count_prefix(package_files, "assets/"),
                "subagents": _count_prefix(package_files, "subagents/"),
            },
        }

    def skill_dir(
        self,
        skill_id: str,
        *,
        scope: str = "system",
        project_id: int | None = None,
        user_id: int | None = None,
    ) -> Path:
        return (
            self.storage_root
            / _storage_segment(scope, project_id, user_id)
            / "skills"
            / normalize_skill_id(skill_id)
        )

    def registry_path(
        self,
        *,
        scope: str = "system",
        project_id: int | None = None,
        user_id: int | None = None,
    ) -> Path:
        return (
            self.storage_root
            / _storage_segment(scope, project_id, user_id)
            / "skills"
            / "_registry.json"
        )

    def _save_registry_record(
        self,
        record: dict[str, Any],
        *,
        scope: str,
        project_id: int | None,
        user_id: int | None = None,
    ) -> None:
        registry = self._load_registry(scope=scope, project_id=project_id, user_id=user_id)
        registry[str(record["skill_id"])] = record
        self._write_registry(registry, scope=scope, project_id=project_id, user_id=user_id)

    def _load_registry(
        self,
        *,
        scope: str,
        project_id: int | None,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        path = self.registry_path(scope=scope, project_id=project_id, user_id=user_id)
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def _write_registry(
        self,
        registry: dict[str, Any],
        *,
        scope: str,
        project_id: int | None,
        user_id: int | None = None,
    ) -> None:
        path = self.registry_path(scope=scope, project_id=project_id, user_id=user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def normalize_skill_id(value: str) -> str:
    text = str(value or "").strip().lower().replace("_", "-")
    text = re.sub(r"[^a-z0-9-]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    if not text:
        raise ValueError("skill_id 不能为空")
    return text


def _storage_segment(
    scope: str, project_id: int | None, user_id: int | None
) -> str:
    if scope == "project":
        if project_id is None:
            raise ValueError("project Skill 必须提供 project_id")
        return str(project_id)
    if scope == "user":
        if user_id is None:
            raise ValueError("user Skill 必须提供 user_id")
        return f"user/{user_id}"
    # system / builtin → id=0
    return "0"


def render_standard_skill_md(
    *,
    name: str,
    display_name: str,
    description: str,
    body: str,
    category: str = "general",
    metadata: dict[str, Any] | None = None,
    when_to_use: list[str] | None = None,
    not_when_to_use: list[str] | None = None,
) -> str:
    """渲染标准卡片；字段与顺序由 `asset_manifest.build_portable_card` 一处定义。

    `when_to_use` / `not_when_to_use` 是「何时用我」的可迁移路由提示，会被注入模型的
    Skill 目录（渲染成「（适用：…）」）。内置技能一直带着它们，用户创建/导入的技能
    也必须能拿到，否则两类技能在模型眼里的可发现性不对等。
    """
    normalized_name = normalize_skill_id(name)
    card = build_portable_card(
        name=normalized_name,
        description=description,
        skill_key=normalized_name,
        when_to_use=when_to_use,
        not_when_to_use=not_when_to_use,
        extra_metadata=metadata,
    )
    body_text = body.strip() or f"# {display_name}\n\n{description}".strip()
    frontmatter = yaml.safe_dump(
        card, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).strip()
    return f"---\n{frontmatter}\n---\n\n{body_text}\n"


def _build_scaffold_manifest(
    *,
    skill_key: str,
    name: str,
    display_name: str,
    category: str,
    metadata: dict[str, Any],
    source_scope: str,
    project_id: int | None,
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "schema_version": "1",
        "skill_key": skill_key,
        "name": name,
        "provider_id": "platform",
        "source_scope": source_scope,
        "display_name": str(display_name or name),
        "compatibility": "data-gov-harness",
        "skill_type": "business",
        "category": normalize_skill_id(category or "general"),
    }
    agent_type = str(metadata.get("agent_type") or "").strip()
    if agent_type:
        manifest["module"] = normalize_skill_id(agent_type)
    if source_scope == "project_published":
        manifest["project_id"] = project_id
    return manifest


def _manifest_scope(scope: str, project_id: int | None) -> str:
    if scope == "project":
        if project_id is None:
            raise ValueError("project Skill 必须提供 project_id")
        return "project_published"
    if scope == "user":
        return "user_published"
    if scope == "system":
        return "system_published"
    if scope == "builtin":
        return "builtin"
    raise ValueError(f"不支持的 Skill scope：{scope}")


def _write_extension_manifest(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
        newline="\n",
    )


def _normalize_import_manifest(
    files: list[ImportedFile],
    *,
    skill_name: str,
    source_scope: str,
    project_id: int | None,
) -> list[ImportedFile]:
    manifest_file = next(
        (item for item in files if item.path == ".data-gov/manifest.yaml"),
        None,
    )
    if manifest_file is None:
        return files
    try:
        manifest = yaml.safe_load(manifest_file.content.decode("utf-8-sig")) or {}
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ValueError("Skill 扩展 manifest 不是合法 YAML") from exc
    if not isinstance(manifest, dict):
        raise ValueError("Skill 扩展 manifest 顶层必须是对象")
    declared_name = str(manifest.get("name") or "").strip()
    if declared_name and declared_name != skill_name:
        raise ValueError(
            f"Skill 扩展 manifest 的 name 与 SKILL.md 不一致：{declared_name} != {skill_name}"
        )
    manifest["name"] = skill_name
    manifest["skill_key"] = str(manifest.get("skill_key") or skill_name).strip()
    manifest["provider_id"] = "imported"
    manifest["source_scope"] = source_scope
    manifest.pop("revision", None)
    if source_scope == "project_published":
        manifest["project_id"] = project_id
    else:
        manifest.pop("project_id", None)
    updated = yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False).encode(
        "utf-8"
    )
    return [
        ImportedFile(
            path=item.path, content=updated if item is manifest_file else item.content
        )
        for item in files
    ]


def _manifest_from_files(files: list[ImportedFile]) -> dict[str, Any]:
    manifest_file = next(
        (item for item in files if item.path == ".data-gov/manifest.yaml"),
        None,
    )
    if manifest_file is None:
        return {}
    try:
        document = yaml.safe_load(manifest_file.content.decode("utf-8-sig")) or {}
    except (UnicodeDecodeError, yaml.YAMLError):
        return {}
    return document if isinstance(document, dict) else {}


def _extract_import_files(*, filename: str, content: bytes) -> list[ImportedFile]:
    if filename.lower().endswith(".zip"):
        return _extract_zip(content)
    return [ImportedFile(path="SKILL.md", content=content)]


def _extract_zip(content: bytes) -> list[ImportedFile]:
    try:
        with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            if len(infos) > MAX_IMPORT_FILES:
                raise ValueError(f"ZIP 文件数量超过限制：{MAX_IMPORT_FILES}")
            total_size = sum(max(0, int(info.file_size)) for info in infos)
            if total_size > MAX_IMPORT_UNCOMPRESSED_BYTES:
                raise ValueError(
                    f"ZIP 解压大小超过限制：{MAX_IMPORT_UNCOMPRESSED_BYTES} bytes"
                )
            for info in infos:
                compressed = max(1, int(info.compress_size))
                if int(info.file_size) / compressed > MAX_IMPORT_COMPRESSION_RATIO:
                    raise ValueError(f"ZIP 压缩比超过限制：{info.filename}")
                mode = (int(info.external_attr) >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValueError(f"ZIP 不允许符号链接：{info.filename}")
            names = [info.filename for info in infos]
            skill_name = next(
                (name for name in names if Path(name).name == "SKILL.md"), None
            )
            if not skill_name:
                raise ValueError("导入包缺少 SKILL.md")
            prefix = str(Path(skill_name).parent).replace("\\", "/")
            if prefix == ".":
                prefix = ""
            files: list[ImportedFile] = []
            for info in infos:
                name = info.filename
                normalized = _normalize_zip_name(name)
                if not normalized:
                    raise ValueError(f"ZIP 路径不安全：{name}")
                rel = normalized
                if prefix and normalized.startswith(prefix + "/"):
                    rel = normalized[len(prefix) + 1 :]
                if not rel or (
                    rel.startswith(".") and rel != ".data-gov/manifest.yaml"
                ):
                    raise ValueError(f"ZIP 路径不安全：{name}")
                files.append(ImportedFile(path=rel, content=archive.read(info)))
            return files
    except zipfile.BadZipFile as exc:
        raise ValueError("无效的 ZIP 文件") from exc


def _normalize_zip_name(name: str) -> str | None:
    normalized = name.replace("\\", "/").lstrip("/")
    parts = [part for part in normalized.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _safe_join(base: Path, relative_path: str) -> Path | None:
    normalized = str(relative_path or "").replace("\\", "/").lstrip("/")
    if not normalized or ".." in normalized.split("/"):
        return None
    target = (base / normalized).resolve()
    try:
        target.relative_to(base.resolve())
    except ValueError:
        return None
    return target


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return {}, normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return {}, normalized
    try:
        meta = yaml.safe_load(parts[1].strip()) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), parts[2].strip()


def _scan_issues(
    skill_md: str, package_files: list[ImportedFile]
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    targets = [("SKILL.md", skill_md)]
    for item in package_files:
        if item.path.startswith("scripts/") or item.path == "SKILL.md":
            try:
                targets.append((item.path, item.content.decode("utf-8-sig")))
            except UnicodeDecodeError:
                continue
    for path, text in targets:
        for pattern, label in DANGEROUS_PATTERNS:
            if re.search(pattern, text):
                issues.append(
                    {
                        "level": "critical",
                        "code": "dangerous_code_marker",
                        "message": f"发现危险代码标记：{label}",
                        "path": path,
                    }
                )
    return issues


def _collect_tool_refs(meta: dict[str, Any]) -> list[str]:
    values: list[str] = []
    policy = meta.get("tool_policy")
    if isinstance(policy, dict):
        for raw in policy.values():
            values.extend(_as_list(raw))
    values.extend(_as_list(meta.get("tool_refs")))
    return _unique(values)


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for item in value:
            if isinstance(item, dict):
                key = item.get("tool_key") or item.get("key") or item.get("name")
                if key:
                    result.append(str(key))
            elif item is not None and str(item).strip():
                result.append(str(item).strip())
        return result
    return [str(value).strip()] if str(value).strip() else []


def _unique(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = str(value).strip()
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _detect_format(meta: dict[str, Any], body: str) -> str:
    if meta.get("allowed-tools") or meta.get("allowed_tools"):
        return "openclaw"
    if meta.get("name") and meta.get("description"):
        return "standard_skill_md"
    return "unknown"


def _count_prefix(files: list[ImportedFile], prefix: str) -> int:
    return sum(1 for item in files if item.path.startswith(prefix))


def _scope_name(scope: str, project_id: int | None) -> str:
    if scope == "project" and project_id is not None:
        return "project"
    if scope == "user":
        return "user"
    return "system"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
