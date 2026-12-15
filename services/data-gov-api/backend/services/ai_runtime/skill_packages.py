"""Skill package contracts loaded from portable SKILL.md files."""

from __future__ import annotations

import hashlib
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

from .asset_contracts import AssetManifestError
from .asset_manifest import load_skill_manifest
from .builtin_skill_markdown import published_skill_file, read_publications


# Explicit page actions preload the primary Skill before business tools run.
# Keep enough room for a substantive main contract while leaving long examples
# and case libraries in references for progressive disclosure.
# 30000 (up from 26000, which was up from 24000): the ontology_modeling main card
# legitimately carries ~27.2k chars of runtime invariants (identity strategy /
# field terminality / quality red lines / 治本工具指引 / text_structuring 候选
# 核查流程), which must stay self-contained for lossless disclosure; trimming
# them would force an extra read_file round-trip on every modeling run. 其余
# Skill 均 <19k，不受影响。
SKILL_BODY_EXCERPT_CHARS = 30000


class SkillPackage(BaseModel):
    """Runtime view of a portable Skill Card.

    Standard `SKILL.md` frontmatter supplies the portable card. Optional
    `.data-gov/manifest.yaml` and the generated catalog supply platform
    governance fields; this model normalizes both for context assembly.
    """

    skill_key: str
    name: str
    display_name: str = ""
    standard_name: str = ""
    provider_id: str = "builtin"
    compatibility: str = "data-gov-harness"
    revision: str = ""
    replaces: str | None = None
    project_id: int | None = None
    description: str = ""
    when_to_use: list[str] = Field(default_factory=list)
    not_when_to_use: list[str] = Field(default_factory=list)
    module: str
    stage: str | None = None
    status: str = "active"
    version: str = "1.0.0"
    skill_type: str = "business"
    category: str = "general"
    tags: list[str] = Field(default_factory=list)
    runtime_requirements: list[str] = Field(default_factory=list)
    platform_support: dict[str, Any] = Field(default_factory=dict)
    workbench_support: dict[str, Any] = Field(default_factory=dict)
    dependencies: list[str] = Field(default_factory=list)
    entry_actions: list[str] = Field(default_factory=list)
    recommended_tool_keys: list[str] = Field(default_factory=list)
    tool_policy: dict[str, list[str]] = Field(default_factory=dict)
    entry_tool_policy: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    intent_policies: list[dict[str, Any]] = Field(default_factory=list)
    output_contract: dict[str, Any] = Field(default_factory=dict)
    response_format: dict[str, Any] = Field(default_factory=dict)
    rubric: str = ""
    rubric_max_iterations: int | None = None
    rubric_criteria: list[str] = Field(default_factory=list)
    quality_policy: dict[str, Any] = Field(default_factory=dict)
    subagents: list[dict[str, Any]] = Field(default_factory=list)
    memory_profiles: list[str] = Field(default_factory=list)
    deepagents_memory_sources: list[str] = Field(default_factory=list)
    permissions: list[Any] = Field(default_factory=list)
    # 事后完成门禁已退役（2026-09-16）：Skill 不再声明完成契约；
    # 业务刷新信号保留在顶层 refresh_events。
    business_refresh_events: list[str] = Field(default_factory=list)
    artifact_types: list[str] = Field(default_factory=list)
    prompt_refs: list[str] = Field(default_factory=list)
    rule_refs: list[str] = Field(default_factory=list)
    path: str = ""
    body_excerpt: str = ""
    body_complete: bool = True
    search_text: str = ""
    source_scope: str = "builtin"

    def model_pack(self) -> dict[str, Any]:
        return self.model_dump()


class SkillPackageResolver:
    """Resolve Skill packages from `*/SKILL.md` plus optional extension manifests.

    This follows the common DeepAgents/OpenAI-style Skill shape: lightweight
    metadata is discovered first, while the full markdown remains available for
    prompt injection and on-demand model reading.
    """

    def __init__(
        self,
        *,
        skills_root: Path | None = None,
        skills_roots: list[Path] | None = None,
        storage_root: Path | None = None,
        project_id: int | None = None,
        user_id: int | None = None,
        packages: dict[str, SkillPackage] | None = None,
    ) -> None:
        self.skills_root = (
            Path(skills_root) if skills_root is not None else _default_skills_root()
        )
        self.storage_root = (
            Path(storage_root) if storage_root is not None else Path("storage")
        )
        self.project_id = project_id
        self.user_id = user_id
        self.skills_roots = (
            [Path(root) for root in skills_roots]
            if skills_roots is not None
            else self._default_roots(project_id, user_id)
        )
        self._packages = packages

    def resolve(self, skill_key: str | None) -> SkillPackage | None:
        if not skill_key:
            return None
        packages = self._load_packages()
        requested = str(skill_key).strip()
        package = packages.get(requested)
        if package is not None:
            return package
        portable_name = _standard_skill_name(requested)
        for candidate in packages.values():
            if candidate.standard_name == portable_name:
                return candidate
        return None

    def resolve_first(self, skill_keys: list[str]) -> SkillPackage | None:
        for key in skill_keys:
            package = self.resolve(key)
            if package is not None:
                return package
        return None

    def list_packages(self) -> list[SkillPackage]:
        return list(self._load_packages().values())

    def for_project(
        self, project_id: int | None, user_id: int | None = None
    ) -> "SkillPackageResolver":
        if (
            project_id == self.project_id
            and user_id == self.user_id
        ):
            return self
        return SkillPackageResolver(
            skills_root=self.skills_root,
            storage_root=self.storage_root,
            project_id=project_id,
            user_id=user_id,
        )

    def _load_packages(self) -> dict[str, SkillPackage]:
        if self._packages is not None:
            return self._packages
        return _load_packages_from_roots(tuple(str(root) for root in self.skills_roots))

    def _default_roots(
        self, project_id: int | None, user_id: int | None = None
    ) -> list[Path]:
        roots = [self.skills_root, self.storage_root / "0" / "skills"]
        if user_id is not None:
            roots.append(self.storage_root / "user" / str(user_id) / "skills")
        if project_id is not None:
            roots.append(self.storage_root / str(project_id) / "skills")
        return roots


def _default_skills_root() -> Path:
    return Path(__file__).resolve().parents[2] / "skills"


@lru_cache(maxsize=8)
def _load_skill_catalog(root_text: str | Path) -> dict[str, dict[str, Any]]:
    """Load the platform catalog adjacent to a builtin Skill root."""

    root = Path(root_text)
    catalog_path = root.parent / "skill_catalog.yaml"
    if not catalog_path.exists():
        return {}
    try:
        document = yaml.safe_load(catalog_path.read_text(encoding="utf-8-sig"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Skill catalog 读取失败：{catalog_path}") from exc
    if not isinstance(document, dict) or document.get("schema_version") != "1":
        raise ValueError(f"Skill catalog schema_version 不受支持：{catalog_path}")
    records = document.get("skills")
    if not isinstance(records, list):
        raise ValueError(f"Skill catalog.skills 必须是数组：{catalog_path}")
    by_key: dict[str, dict[str, Any]] = {}
    names: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError(f"Skill catalog 存在非对象条目：{catalog_path}")
        skill_key = str(record.get("skill_key") or "").strip()
        standard_name = str(
            record.get("standard_name") or record.get("name") or ""
        ).strip()
        if not skill_key or not standard_name:
            raise ValueError(
                f"Skill catalog 条目缺少 skill_key/standard_name：{catalog_path}"
            )
        if skill_key in by_key or standard_name in names:
            raise ValueError(f"Skill catalog 存在重复身份：{skill_key}/{standard_name}")
        by_key[skill_key] = dict(record)
        names.add(standard_name)
    return by_key


def _frontmatter_skill_key(skill_md: Path) -> str:
    extension = _load_skill_extension(skill_md)
    if extension.get("skill_key"):
        return str(extension["skill_key"]).strip()
    try:
        metadata, _body = _split_frontmatter(skill_md.read_text(encoding="utf-8-sig"))
    except OSError:
        return skill_md.parent.name
    namespaced = metadata.get("metadata")
    namespaced_key = (
        namespaced.get("data-gov/skill-key") if isinstance(namespaced, dict) else None
    )
    return str(
        metadata.get("skill_key")
        or namespaced_key
        or metadata.get("name")
        or skill_md.parent.name
    ).strip()


def _standard_skill_name(skill_key: str) -> str:
    return str(skill_key or "").strip().lower().replace("_", "-")


def skill_package_revision(skill_md: Path) -> str:
    """Hash the complete portable package plus its platform manifest.

    Arbitrary safe sidecars are part of an Agent Skill package and therefore
    part of its immutable run revision. Platform metadata is limited to the
    declared extension manifest; other ``.data-gov`` files are not portable.
    """

    digest = hashlib.sha256()
    digest.update(b"data-gov-skill-package/v2\0")
    for path in _skill_revision_files(skill_md.parent):
        relative_path = path.relative_to(skill_md.parent).as_posix()
        content = path.read_bytes()
        try:
            normalized_content = (
                content.decode("utf-8-sig")
                .replace("\r\n", "\n")
                .replace("\r", "\n")
                .encode("utf-8")
            )
        except UnicodeDecodeError:
            normalized_content = content
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(normalized_content)
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def _skill_revision(skill_md: Path) -> str:
    return skill_package_revision(skill_md)


def _skill_revision_files(skill_dir: Path) -> list[Path]:
    if not skill_dir.exists():
        return []
    files: list[Path] = []
    pending = [skill_dir]
    while pending:
        directory = pending.pop()
        for item in sorted(
            directory.iterdir(), key=lambda path: path.name, reverse=True
        ):
            if directory == skill_dir and item.name == ".data-gov":
                manifest = item / "manifest.yaml"
                if item.is_symlink() or manifest.is_symlink():
                    raise ValueError(f"Skill 包不允许符号链接：{item}")
                if manifest.is_file():
                    files.append(manifest)
                continue
            if item.is_symlink():
                raise ValueError(f"Skill 包不允许符号链接：{item}")
            if item.is_dir():
                pending.append(item)
            elif item.is_file():
                files.append(item)
    return sorted(files, key=lambda path: path.relative_to(skill_dir).as_posix())


def _usable_catalog_record(
    governance: dict[str, Any] | None,
    skill_md: Path,
) -> dict[str, Any] | None:
    """Ignore stale active overlays while keeping disablement fail-closed."""

    if not governance:
        return None
    declared_revision = str(governance.get("revision") or "").strip()
    if not declared_revision or declared_revision == _skill_revision(skill_md):
        return governance
    if (
        governance.get("retired") is True
        or str(governance.get("status") or "active").strip().lower() != "active"
        or governance.get("enabled_for_harness") is False
    ):
        return governance
    return None


def _skills_roots_fingerprint(root_texts: tuple[str, ...]) -> tuple[tuple[str, float], ...]:
    """Cheap change fingerprint (max asset mtime) for hot-reload.

    The process-local lru_cache would otherwise never observe edits to
    SKILL.md / .data-gov/manifest.yaml / skill_catalog.yaml on disk. Including
    the fingerprint in the cache key lets the next load re-scan on any change
    without a manual clear_skill_package_cache() or a process restart.
    """
    fingerprint: list[tuple[str, float]] = []
    for root_text in root_texts:
        root = Path(root_text)
        latest = 0.0
        if root.exists():
            for skill_md in root.glob("*/SKILL.md"):
                try:
                    latest = max(latest, skill_md.stat().st_mtime)
                except OSError:
                    continue
            for manifest in root.glob("*/.data-gov/manifest.yaml"):
                try:
                    latest = max(latest, manifest.stat().st_mtime)
                except OSError:
                    continue
            catalog = root.parent / "skill_catalog.yaml"
            try:
                latest = max(latest, catalog.stat().st_mtime)
            except OSError:
                pass
        fingerprint.append((str(root), latest))
    return tuple(fingerprint)


def _load_packages_from_root(root_text: str) -> dict[str, SkillPackage]:
    return _load_packages_from_roots((root_text,))


def _load_packages_from_roots(root_texts: tuple[str, ...]) -> dict[str, SkillPackage]:
    publications = read_publications() if any(
        Path(root).resolve() == _default_skills_root().resolve() for root in root_texts
    ) else ()
    return _load_packages_from_roots_cached(
        root_texts, _skills_roots_fingerprint(root_texts), publications
    )


@lru_cache(maxsize=16)
def _load_packages_from_roots_cached(
    root_texts: tuple[str, ...],
    fingerprint: tuple[tuple[str, float], ...],
    publications: tuple[tuple[str, str, str], ...] = (),
) -> dict[str, SkillPackage]:
    published = {name: (base_revision, version) for name, base_revision, version in publications}
    candidates: list[SkillPackage] = []
    for root_text in root_texts:
        root = Path(root_text)
        if not root.exists():
            continue
        catalog = _load_skill_catalog(root)
        source_scope = _source_scope(root)
        for skill_md in sorted(root.glob("*/SKILL.md")):
            skill_key = _frontmatter_skill_key(skill_md)
            governance = _usable_catalog_record(catalog.get(skill_key), skill_md)
            extension = _load_skill_extension(skill_md)
            declared_scope = str(extension.get("source_scope") or "").strip()
            if declared_scope and declared_scope != source_scope:
                raise ValueError(
                    f"Skill manifest source_scope 与存储作用域不一致：{skill_md} "
                    f"manifest={declared_scope} root={source_scope}"
                )
            active_skill = skill_md
            publication = published.get(skill_md.parent.name) if root.resolve() == _default_skills_root().resolve() else None
            if publication and publication[0] == _skill_revision(skill_md):
                active_skill = published_skill_file(skill_md.parent.name, publication[1])
                # 索引保留原版治理字段，正文、描述和 revision 取发布版。
                governance = {key: value for key, value in (governance or {}).items() if key not in {'revision', 'description'}}
                extension = {key: value for key, value in extension.items() if key not in {'revision', 'description'}}
            package = _load_package(
                active_skill,
                root,
                extension=extension,
                governance=governance,
            )
            if package is None:
                continue
            package.source_scope = source_scope
            if source_scope != "builtin" and package.provider_id == "builtin":
                package.provider_id = "platform"
            root_project_id = _project_id_from_root(root)
            if source_scope == "project_published":
                if (
                    package.project_id is not None
                    and package.project_id != root_project_id
                ):
                    raise ValueError(
                        f"Skill project_id 与存储作用域不一致：{skill_md} "
                        f"manifest={package.project_id} root={root_project_id}"
                    )
                package.project_id = root_project_id
            candidates.append(package)
    return _select_scoped_packages(candidates)


def _load_packages_from_single_root(root_text: str) -> dict[str, SkillPackage]:
    root = Path(root_text)
    packages: list[SkillPackage] = []
    if not root.exists():
        return {}

    source_scope = _source_scope(root)
    for skill_md in sorted(root.glob("*/SKILL.md")):
        extension = _load_skill_extension(skill_md)
        declared_scope = str(extension.get("source_scope") or "").strip()
        if declared_scope and declared_scope != source_scope:
            raise ValueError(
                f"Skill manifest source_scope 与存储作用域不一致：{skill_md} "
                f"manifest={declared_scope} root={source_scope}"
            )
        package = _load_package(skill_md, root, extension=extension)
        if package is None:
            continue
        package.source_scope = source_scope
        if package.source_scope != "builtin" and package.provider_id == "builtin":
            package.provider_id = "platform"
        if package.source_scope == "project_published":
            package.project_id = _project_id_from_root(root)
        packages.append(package)
    return _select_scoped_packages(packages)


def _source_scope(root: Path) -> str:
    parts = [part.lower() for part in root.parts]
    if len(parts) >= 4 and parts[-1] == "skills" and parts[-3] == "user" and parts[-4] == "storage":
        return "user_published"
    if len(parts) >= 3 and parts[-1] == "skills" and parts[-3] == "storage":
        return "system_published" if parts[-2] == "0" else "project_published"
    return "builtin"


def _project_id_from_root(root: Path) -> int | None:
    parts = list(root.parts)
    for index, part in enumerate(parts[:-2]):
        if str(part).lower() != "storage" or str(parts[index + 2]).lower() != "skills":
            continue
        try:
            return int(parts[index + 1])
        except (TypeError, ValueError):
            return None
    return None


def _select_scoped_packages(candidates: list[SkillPackage]) -> dict[str, SkillPackage]:
    if not candidates:
        return {}

    identity_seen: dict[tuple[str, str, str], SkillPackage] = {}
    for package in candidates:
        identity = (package.provider_id, package.source_scope, package.skill_key)
        previous = identity_seen.get(identity)
        if previous is not None:
            raise ValueError(
                "Skill 同一 provider/scope/skill_key 重复："
                f"{identity} ({previous.path}, {package.path})"
            )
        identity_seen[identity] = package

    groups = _collision_groups(candidates)
    selected: dict[str, SkillPackage] = {}
    for group in groups:
        ordered = sorted(
            group,
            key=lambda package: _scope_priority(package.source_scope),
            reverse=True,
        )
        highest_priority = _scope_priority(ordered[0].source_scope)
        if (
            len(ordered) > 1
            and _scope_priority(ordered[1].source_scope) == highest_priority
        ):
            raise ValueError(
                "Skill 同名/同 key 的作用域优先级无法确定："
                f"{ordered[0].standard_name}"
            )
        # 跨作用域覆盖（同名 skill）不再强制声明 replaces（2026-09-10 放宽）：
        # 高作用域直接胜出（user > project > system > builtin），用户导入同名
        # skill 即覆盖内置，无需写 revision 哈希——对齐「内网 DSH 随便用」手感。
        # replaces 字段仍保留为可选提示（不校验），便于追溯覆盖意图。
        if len(ordered) > 1:
            winner = ordered[0]
            shadowed = ", ".join(
                f"{p.provider_id}:{p.skill_key}@{p.source_scope}"
                for p in ordered[1:]
            )
            logger.info(
                "Skill 跨作用域覆盖（无需 replaces）：%s 覆盖 [%s]",
                f"{winner.provider_id}:{winner.skill_key}@{winner.source_scope}",
                shadowed,
            )
        selected[ordered[0].skill_key] = ordered[0]
    return selected


def _collision_groups(candidates: list[SkillPackage]) -> list[list[SkillPackage]]:
    parent = list(range(len(candidates)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    token_owner: dict[tuple[str, str], int] = {}
    for index, package in enumerate(candidates):
        for token in (("key", package.skill_key), ("name", package.standard_name)):
            previous = token_owner.get(token)
            if previous is not None:
                union(index, previous)
            else:
                token_owner[token] = index

    grouped: dict[int, list[SkillPackage]] = {}
    for index, package in enumerate(candidates):
        grouped.setdefault(find(index), []).append(package)
    return list(grouped.values())


def _scope_priority(source_scope: str) -> int:
    return {
        "builtin": 10,
        "plugin": 20,
        "system_published": 30,
        "project_published": 40,
        "user_published": 50,
    }.get(str(source_scope), 0)


def clear_skill_package_cache() -> None:
    _load_packages_from_roots_cached.cache_clear()
    _load_skill_catalog.cache_clear()


def _load_package(
    skill_md: Path,
    skills_root: Path,
    *,
    extension: dict[str, Any] | None = None,
    governance: dict[str, Any] | None = None,
) -> SkillPackage | None:
    text = skill_md.read_text(encoding="utf-8-sig")
    meta, body = _split_frontmatter(text)
    meta = _merge_skill_metadata(meta, extension)
    meta = _merge_skill_metadata(meta, governance)
    status = str(meta.get("status") or "active").strip().lower()
    if status != "active":
        return None
    if meta.get("retired") is True or meta.get("enabled_for_harness") is False:
        return None

    namespaced = meta.get("metadata")
    namespaced_key = (
        namespaced.get("data-gov/skill-key") if isinstance(namespaced, dict) else None
    )
    skill_key = str(
        meta.get("skill_key")
        or namespaced_key
        or meta.get("name")
        or skill_md.parent.name
    ).strip()
    if not skill_key:
        return None

    tool_policy = _normalize_tool_policy(meta)
    entry_tool_policy = _normalize_entry_tool_policy(meta)
    recommended_tool_keys = _unique(
        [
            *_flatten(
                tool_policy.get(key, [])
                for key in ("evidence", "draft", "commit", "utility")
            ),
            *_as_list(meta.get("tool_refs")),
        ]
    )
    output_contract = dict(meta.get("output_contract") or {})
    response_format = dict(meta.get("response_format") or {})
    rubric_max_iterations = meta.get("rubric_max_iterations")
    if rubric_max_iterations is None:
        rubric_max_iterations = meta.get("max_rubric_iterations")
    try:
        rubric_max_iterations = (
            int(rubric_max_iterations) if rubric_max_iterations is not None else None
        )
    except (TypeError, ValueError):
        rubric_max_iterations = None
    entry_actions = _as_list(meta.get("entry_actions"))
    artifact_types = _unique(
        [
            *_as_list(meta.get("artifact_types")),
            *(
                [str(output_contract.get("draft_artifact_type"))]
                if output_contract.get("draft_artifact_type")
                else []
            ),
        ]
    )
    rule_refs = _unique(
        [*_as_list(meta.get("rule_refs")), *_as_list(meta.get("rule_domains"))]
    )
    prompt_refs = _as_list(meta.get("prompt_refs"))
    description = str(meta.get("description") or "").strip()
    body_excerpt = _truncate(body, SKILL_BODY_EXCERPT_CHARS)
    body_complete = len(body) <= SKILL_BODY_EXCERPT_CHARS
    standard_name = str(
        meta.get("standard_name")
        or meta.get("portable_name")
        or meta.get("name")
        or _standard_skill_name(skill_key)
    ).strip()
    provider_id = str(meta.get("provider_id") or "builtin").strip() or "builtin"
    revision = str(meta.get("revision") or _skill_revision(skill_md)).strip()

    return SkillPackage(
        skill_key=skill_key,
        name=str(meta.get("display_name") or meta.get("name") or skill_key).strip(),
        display_name=str(
            meta.get("display_name") or meta.get("name") or skill_key
        ).strip(),
        standard_name=standard_name,
        provider_id=provider_id,
        compatibility=str(meta.get("compatibility") or "data-gov-harness").strip(),
        revision=revision,
        replaces=str(meta.get("replaces") or "").strip() or None,
        project_id=meta.get("project_id"),
        description=description,
        when_to_use=_as_list(meta.get("when_to_use")),
        not_when_to_use=_as_list(meta.get("not_when_to_use")),
        module=str(meta.get("module") or skill_key).strip(),
        stage=str(meta.get("stage") or "").strip() or None,
        status=status,
        version=str(meta.get("version") or "1.0.0"),
        skill_type=str(meta.get("skill_type") or meta.get("type") or "business").strip()
        or "business",
        category=str(meta.get("category") or "general").strip() or "general",
        tags=_as_list(meta.get("tags")),
        runtime_requirements=_as_list(meta.get("runtime_requirements")),
        platform_support=dict(meta.get("platform_support") or {}),
        workbench_support=dict(meta.get("workbench_support") or {}),
        dependencies=_as_list(meta.get("dependencies")),
        entry_actions=entry_actions,
        recommended_tool_keys=recommended_tool_keys,
        tool_policy=tool_policy,
        entry_tool_policy=entry_tool_policy,
        intent_policies=_as_dict_list(meta.get("intent_policies")),
        output_contract=output_contract,
        response_format=response_format,
        rubric=str(meta.get("rubric") or "").strip(),
        rubric_max_iterations=rubric_max_iterations,
        rubric_criteria=_as_list(
            meta.get("rubric_criteria") or meta.get("quality_gates")
        ),
        quality_policy=dict(meta.get("quality_policy") or {}),
        subagents=_as_dict_list(meta.get("subagents")),
        memory_profiles=_as_list(meta.get("memory_profiles")),
        deepagents_memory_sources=_as_list(
            meta.get("deepagents_memory_sources") or meta.get("memory")
        ),
        permissions=_as_raw_list(meta.get("permissions")),
        # 业务刷新信号（前端 done.business_refresh_events 消费）：顶层 refresh_events，
        # 兼容历史别名 business_refresh_events。事后完成门禁已退役，不再有 completion 段。
        business_refresh_events=_as_list(
            meta.get("refresh_events") or meta.get("business_refresh_events")
        ),
        artifact_types=artifact_types,
        prompt_refs=prompt_refs,
        rule_refs=rule_refs,
        path=str(skill_md),
        body_excerpt=body_excerpt,
        body_complete=body_complete,
        search_text=_search_text(meta, body),
    )


def _merge_skill_metadata(
    frontmatter: dict[str, Any],
    governance: dict[str, Any] | None,
) -> dict[str, Any]:
    """Apply the catalog snapshot as an explicit governance overlay.

    The catalog is generated from the same Skill package, but is kept as a
    separate source so platform policy can be published without making the
    portable ``SKILL.md`` depend on platform-only fields.  A missing catalog
    field never erases a field supplied by the Skill file; a present field is
    authoritative, including explicit empty lists/dicts.
    """

    merged = dict(frontmatter or {})
    if governance:
        merged.update(governance)
    return merged


def _load_skill_extension(skill_md: Path) -> dict[str, Any]:
    manifest_path = skill_md.parent / ".data-gov" / "manifest.yaml"
    if not manifest_path.is_file():
        return {}
    try:
        return load_skill_manifest(manifest_path)
    except AssetManifestError as exc:
        raise ValueError(
            f"Skill 扩展 manifest 读取失败：{manifest_path}：{exc}"
        ) from exc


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
    if not isinstance(meta, dict):
        meta = {}
    return meta, parts[2].strip()


def _normalize_tool_policy(meta: dict[str, Any]) -> dict[str, list[str]]:
    raw_policy = meta.get("tool_policy")
    if isinstance(raw_policy, dict):
        return {str(key): _as_list(value) for key, value in raw_policy.items()}

    runtime_flow = meta.get("runtime_flow")
    phases = runtime_flow.get("phases") if isinstance(runtime_flow, dict) else []
    policy: dict[str, list[str]] = {
        "evidence": [],
        "draft": [],
        "commit": [],
        "utility": [],
    }
    if isinstance(phases, list):
        for phase in phases:
            if not isinstance(phase, dict):
                continue
            phase_key = str(phase.get("phase") or phase.get("key") or "").lower()
            tools = _as_list(phase.get("tools"))
            if not tools:
                continue
            if any(
                token in phase_key
                for token in ("collect", "evidence", "profile", "gather")
            ):
                policy["evidence"].extend(tools)
            elif any(token in phase_key for token in ("persist", "commit", "save")):
                policy["commit"].extend(tools)
            elif any(
                token in phase_key
                for token in (
                    "draft",
                    "assemble",
                    "diagnose",
                    "generate",
                    "model",
                    "mapping",
                )
            ):
                policy["draft"].extend(tools)
            else:
                policy["utility"].extend(tools)
    return {key: _unique(values) for key, values in policy.items()}


def _normalize_entry_tool_policy(
    meta: dict[str, Any]
) -> dict[str, dict[str, list[str]]]:
    raw = meta.get("entry_tool_policy")
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, dict[str, list[str]]] = {}
    for action, policy in raw.items():
        action_key = str(action or "").strip()
        if not action_key or not isinstance(policy, dict):
            continue
        normalized[action_key] = {
            str(layer): _as_list(keys)
            for layer, keys in policy.items()
            if str(layer or "").strip()
        }
    return normalized


def _search_text(meta: dict[str, Any], body: str) -> str:
    selected_meta = {
        key: meta.get(key)
        for key in (
            "name",
            "skill_key",
            "description",
            "when_to_use",
            "not_when_to_use",
            "module",
            "stage",
            "tags",
            "skill_type",
            "category",
            "runtime_requirements",
            "platform_support",
            "workbench_support",
            "dependencies",
            "tool_refs",
            "prompt_refs",
            "rule_refs",
            "output_contract",
            "intent_policies",
        )
        if meta.get(key)
    }
    return f"{yaml.safe_dump(selected_meta, allow_unicode=True, sort_keys=True)}\n{body}".lower()


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for item in value:
            if isinstance(item, dict):
                key = (
                    item.get("tool_key")
                    or item.get("key")
                    or item.get("name")
                    or item.get("phase")
                )
                if key:
                    result.append(str(key))
            elif item is not None:
                text = str(item).strip()
                if text:
                    result.append(text)
        return result
    return [str(value).strip()] if str(value).strip() else []


def _as_raw_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return [item for item in value if item is not None]
    if isinstance(value, (tuple, set)):
        return [item for item in value if item is not None]
    return [value]


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    return [item for item in _as_raw_list(value) if isinstance(item, dict)]


def _flatten(values: Any) -> list[str]:
    result: list[str] = []
    for value in values:
        result.extend(_as_list(value))
    return result


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        item = str(value).strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 40] + "\n...<truncated>"
