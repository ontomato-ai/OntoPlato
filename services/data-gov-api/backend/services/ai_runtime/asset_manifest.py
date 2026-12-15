"""Load governed AI manifests and freeze the legacy Skill/Prompt inventory."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from services.ai_runtime.asset_contracts import AssetManifestError


SUPPORTED_SCHEMA_VERSION = "1"
ASSET_SCHEMA_ROOT = Path(__file__).resolve().parents[2] / "asset_schemas"
_PROMPT_SCHEMA = "prompt-package.schema.json"
_SKILL_SCHEMA = "data-gov-skill-manifest.schema.json"
_VARIABLE_PATTERN = re.compile(
    r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\}\}"
)
_SECTIONED_PROMPT_HEADING = re.compile(
    r"^##[ \t]*(系统提示词|用户消息模板)[ \t]*$",
    re.MULTILINE,
)
_PRODUCTION_SUFFIXES = {".js", ".py", ".ts", ".tsx", ".vue"}
_AGENT_SKILL_NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# ── 可迁移 Skill 卡片（SKILL.md frontmatter）的唯一定义 ──────────────────────
# 这里同时服务三处，避免再出现「三份标准」：
#   1. 导入校验 `validate_agent_skill_frontmatter`（外部技能只要求 CARD_REQUIRED_FIELDS）；
#   2. 平台脚手架 `skill_scaffold.render_standard_skill_md`（用户创建技能时按此写卡片）；
#   3. 历史迁移脚本 `scripts/migrate_skill_manifests.py`（重跑时按此还原标准卡片）。
#
# 判定依据：字段对**任何平台**都有意义（可迁移）就进卡片；属于本平台治理的进
# `.data-gov/manifest.yaml`。因此 `when_to_use`/`not_when_to_use`（「何时用我」）
# 属卡片，而 `skill_key`/`provider_id`/`source_scope`/`module`/`entry_actions`/
# `completion`/`quality_policy` 等属 manifest。
CARD_REQUIRED_FIELDS: tuple[str, ...] = ("name", "description")
CARD_OPTIONAL_FIELDS: tuple[str, ...] = (
    "compatibility",
    "metadata",
    "when_to_use",
    "not_when_to_use",
    "version",
    "status",
)
# 渲染顺序：与内置技能卡片既有键序一致（先身份，再路由提示，最后平台版本信息）。
CARD_FIELD_ORDER: tuple[str, ...] = CARD_REQUIRED_FIELDS + CARD_OPTIONAL_FIELDS


def _card_text_items(value: Any) -> list[str]:
    """卡片文本列表归一：字符串按单条处理，序列逐条去空。"""

    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def build_portable_card(
    *,
    name: str,
    description: str,
    skill_key: str = "",
    compatibility: str = "data-gov-harness",
    when_to_use: list[str] | None = None,
    not_when_to_use: list[str] | None = None,
    version: str = "1.0.0",
    status: str = "active",
    extra_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造标准卡片，供脚手架与迁移脚本共用（字段与顺序一处定义）。"""

    metadata: dict[str, str] = {
        "data-gov/skill-key": str(skill_key or name).strip(),
        "data-gov/manifest": ".data-gov/manifest.yaml",
    }
    for key, value in (extra_metadata or {}).items():
        if key in metadata or value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            metadata[str(key)] = str(value)

    card: dict[str, Any] = {
        "name": str(name).strip(),
        "description": str(description).strip(),
        "compatibility": str(compatibility or "data-gov-harness").strip(),
        "metadata": metadata,
    }
    # 传进来的可能是单个字符串（会话内 create_skill 直接给文本时）：按 1 条处理，
    # 绝不能逐字符展开成 ['验','证',…]。
    when = _card_text_items(when_to_use)
    not_when = _card_text_items(not_when_to_use)
    if when:
        card["when_to_use"] = when
    if not_when:
        card["not_when_to_use"] = not_when
    card["version"] = str(version or "1.0.0").strip()
    card["status"] = str(status or "active").strip()
    return {key: card[key] for key in CARD_FIELD_ORDER if key in card}


def canonical_text_digest(content: bytes) -> str:
    """Hash UTF-8 text after BOM removal and newline normalization."""

    text = content.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return f"sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"


def split_sectioned_prompt_body(content: str) -> tuple[str, str]:
    """Validate and split the two governed sectioned-Markdown prompt layers."""

    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    matches = list(_SECTIONED_PROMPT_HEADING.finditer(normalized))
    if not matches:
        raise AssetManifestError(
            "sectioned-markdown/v1 至少需要一个受支持的章节："
            "## 系统提示词 或 ## 用户消息模板"
        )

    duplicate_sections = sorted(
        title
        for title, count in Counter(match.group(1) for match in matches).items()
        if count > 1
    )
    if duplicate_sections:
        raise AssetManifestError(
            "sectioned-markdown/v1 存在重复章节："
            f"{', '.join(duplicate_sections)}"
        )

    if normalized[: matches[0].start()].strip():
        raise AssetManifestError(
            "sectioned-markdown/v1 的首个受支持章节前存在正文"
        )

    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        next_match = matches[index + 1] if index + 1 < len(matches) else None
        sections[match.group(1)] = normalized[
            match.end() : next_match.start() if next_match else None
        ].strip()
    return sections.get("系统提示词", ""), sections.get("用户消息模板", "")


def validate_agent_skill_frontmatter(
    content: bytes | str,
    *,
    directory_name: str | None = None,
) -> dict[str, Any]:
    """Validate portable Agent Skills identity without rewriting its content."""

    if isinstance(content, bytes):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise AssetManifestError("SKILL.md 不是合法 UTF-8") from exc
    else:
        text = str(content).lstrip("\ufeff")
    if not text.startswith("---"):
        raise AssetManifestError("SKILL.md 缺少 frontmatter")
    parts = text.split("---", 2)
    if len(parts) != 3:
        raise AssetManifestError("SKILL.md frontmatter 未闭合")
    try:
        metadata = yaml.safe_load(parts[1].strip()) or {}
    except yaml.YAMLError as exc:
        raise AssetManifestError(f"SKILL.md frontmatter YAML 无效：{exc}") from exc
    if not isinstance(metadata, dict):
        raise AssetManifestError("SKILL.md frontmatter 顶层必须是对象")
    name = metadata.get("name")
    description = metadata.get("description")
    if not isinstance(name, str) or not name.strip():
        raise AssetManifestError("SKILL.md frontmatter 缺少 name")
    if len(name.strip()) > 64:
        raise AssetManifestError("Skill name 长度不能超过 64 个字符")
    if not _AGENT_SKILL_NAME_PATTERN.fullmatch(name.strip()):
        raise AssetManifestError(
            f"Skill name 必须是 kebab-case：{name!r}"
        )
    if directory_name is not None and name.strip() != str(directory_name).strip():
        raise AssetManifestError(
            "Skill 目录名与 frontmatter name 不一致："
            f"directory={directory_name!r} name={name!r}"
        )
    if not isinstance(description, str) or not description.strip():
        raise AssetManifestError("SKILL.md frontmatter 缺少 description")
    if len(description.strip()) > 1024:
        raise AssetManifestError("Skill description 长度不能超过 1024 个字符")
    metadata_block = metadata.get("metadata")
    if metadata_block is not None and not isinstance(metadata_block, dict):
        raise AssetManifestError("SKILL.md frontmatter metadata 必须是对象")
    if isinstance(metadata_block, dict) and any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in metadata_block.items()
    ):
        raise AssetManifestError(
            "SKILL.md frontmatter metadata 必须是字符串到字符串的映射"
        )
    for field in ("license", "compatibility"):
        value = metadata.get(field)
        if value is not None and not isinstance(value, str):
            raise AssetManifestError(
                f"SKILL.md frontmatter {field} 必须是字符串"
            )
    allowed_tools = metadata.get("allowed-tools", metadata.get("allowed_tools"))
    if allowed_tools is not None and not isinstance(allowed_tools, (str, list)):
        raise AssetManifestError("SKILL.md frontmatter allowed-tools 必须是字符串或数组")
    if isinstance(allowed_tools, list) and any(
        not isinstance(item, str) for item in allowed_tools
    ):
        raise AssetManifestError(
            "SKILL.md frontmatter allowed-tools 数组只能包含字符串"
        )
    return metadata


def load_prompt_package(manifest_path: Path) -> dict[str, Any]:
    """Load and fully validate a Prompt package manifest and its files."""

    path = Path(manifest_path)
    document = _load_manifest_document(path)
    _validate_manifest(document, schema_name=_PROMPT_SCHEMA, manifest_path=path)

    prompts = list(document["prompts"])
    prompt_keys = [str(item["prompt_key"]) for item in prompts]
    duplicate_keys = sorted(
        key for key, count in Counter(prompt_keys).items() if count > 1
    )
    if duplicate_keys:
        duplicate_prompt = next(
            prompt for prompt in prompts if prompt["prompt_key"] == duplicate_keys[0]
        )
        raise _contextual_error(
            f"Prompt {', '.join(duplicate_keys)} 的 prompt_key 重复",
            _prompt_context(path, document, duplicate_prompt),
        )

    for prompt in prompts:
        prompt_key = str(prompt["prompt_key"])
        prompt_context = _prompt_context(path, document, prompt)
        prompt_path = _resolve_safe_path(
            path.parent,
            str(prompt["path"]),
            diagnostic=f"Prompt {prompt_key} 的路径",
            context=prompt_context,
        )
        if not prompt_path.exists() or not prompt_path.is_file():
            raise _contextual_error(
                f"Prompt {prompt_key} 指向的文件不存在：{prompt['path']}",
                prompt_context,
            )
        try:
            prompt_content = prompt_path.read_bytes()
        except OSError as exc:
            raise _contextual_error(
                f"Prompt {prompt_key} 文件读取失败：{prompt['path']}：{exc}",
                prompt_context,
            ) from exc
        try:
            actual_digest = canonical_text_digest(prompt_content)
        except UnicodeDecodeError as exc:
            raise _contextual_error(
                f"Prompt {prompt_key} 不是合法 UTF-8 文本：{prompt['path']}",
                prompt_context,
            ) from exc
        if actual_digest != prompt["content_digest"]:
            raise _contextual_error(
                f"Prompt {prompt_key} 的 content digest 不匹配："
                f"manifest_digest={prompt['content_digest']} actual_digest={actual_digest}",
                prompt_context,
            )
        frontmatter, prompt_body = _parse_prompt_frontmatter(
            prompt_content,
            prompt_context=prompt_context,
        )
        _validate_prompt_frontmatter(
            prompt,
            frontmatter,
            prompt_context=prompt_context,
        )
        variables = dict(prompt["variables"])
        overlap = sorted(set(variables["required"]) & set(variables["optional"]))
        if overlap:
            raise _contextual_error(
                f"Prompt {prompt_key} 的 variables 同时声明为 required 和 optional："
                f"{', '.join(overlap)}",
                prompt_context,
            )
        declared_variables = set(variables["required"]) | set(variables["optional"])
        variable_source = prompt_body
        if prompt["renderer"] == "sectioned-markdown/v1":
            try:
                system_prompt, user_prompt = split_sectioned_prompt_body(prompt_body)
            except AssetManifestError as exc:
                raise _contextual_error(str(exc), prompt_context) from exc
            variable_source = "\n\n".join(
                part for part in (system_prompt, user_prompt) if part
            )
        body_variables = set(_VARIABLE_PATTERN.findall(variable_source))
        missing_variables = sorted(body_variables - declared_variables)
        extra_variables = sorted(declared_variables - body_variables)
        if missing_variables or extra_variables:
            raise _contextual_error(
                f"Prompt {prompt_key} 的 variables 与正文不一致："
                f"missing={missing_variables!r} extra={extra_variables!r}",
                prompt_context,
            )

    return document


def load_skill_manifest(manifest_path: Path) -> dict[str, Any]:
    """Load and validate a platform Skill extension manifest."""

    path = Path(manifest_path)
    document = _load_manifest_document(path)
    _validate_manifest(document, schema_name=_SKILL_SCHEMA, manifest_path=path)

    manifest_context = _manifest_context(path, document)
    skill_root = path.parent.parent if path.parent.name == ".data-gov" else path.parent
    if document["name"] != skill_root.name:
        raise _contextual_error(
            f"Skill manifest 的 name 与目录名不一致：name={document['name']} "
            f"directory={skill_root.name}",
            manifest_context,
        )
    # ``rule_refs`` are stable governance identifiers, not filesystem paths.
    # Only explicitly declared package resources are resolved relative to the
    # Skill root; legacy ``prompt_refs`` remain path-checked during migration.
    for field in ("declared_resources", "prompt_refs"):
        for relative_path in document.get(field, []):
            resource_path = _resolve_safe_path(
                skill_root,
                str(relative_path),
                diagnostic=f"Skill {document['skill_key']} 的 {field} 路径",
                context=manifest_context,
            )
            if not resource_path.exists():
                raise _contextual_error(
                    f"Skill {document['skill_key']} 的 {field} "
                    f"资源不存在：{relative_path}",
                    manifest_context,
                )
    return document


def build_legacy_inventory(backend_root: Path) -> dict[str, Any]:
    """Reproduce the current registry scan as deterministic migration evidence."""

    backend_root = Path(backend_root).resolve()
    skills_root = backend_root / "skills"
    if not skills_root.is_dir():
        raise AssetManifestError(f"找不到内建 Skill 目录：{skills_root}")

    skill_records: list[dict[str, Any]] = []
    prompt_records: list[dict[str, Any]] = []
    for skill_md in sorted(skills_root.glob("*/SKILL.md")):
        skill_bytes = skill_md.read_bytes()
        skill_text = _decode_inventory_text(skill_bytes, skill_md)
        skill_meta, skill_frontmatter = _frontmatter_details(skill_text)
        skill_key = str(
            skill_meta.get("skill_key")
            or skill_meta.get("name")
            or skill_md.parent.name
        ).strip()
        module = str(skill_meta.get("module") or skill_key).strip()
        stage = str(skill_meta.get("stage") or "").strip() or None
        status = str(skill_meta.get("status") or "active").strip().lower()
        declared_refs = _as_list(skill_meta.get("prompt_refs"))
        discovered_refs = _discover_prompt_refs(skill_md.parent)
        governed_refs = [
            ref
            for ref in _unique([*declared_refs, *discovered_refs])
            if _is_prompt_asset_ref(ref)
        ]

        governed_paths: list[str] = []
        for ref in governed_refs:
            prompt_path = _legacy_safe_join(skill_md.parent, ref)
            if prompt_path is None or not prompt_path.is_file():
                continue
            prompt_bytes = prompt_path.read_bytes()
            prompt_text = _decode_inventory_text(prompt_bytes, prompt_path)
            prompt_meta, prompt_frontmatter = _frontmatter_details(prompt_text)
            explicit_key = str(prompt_meta.get("prompt_key") or "").strip()
            prompt_key = explicit_key or f"{module}.{_legacy_prompt_slug(ref)}"
            repo_relative_path = _repo_relative(prompt_path, backend_root)
            governed_paths.append(repo_relative_path)
            prompt_records.append(
                {
                    "path": repo_relative_path,
                    "legacy_source_path": _relative_posix(prompt_path, skills_root),
                    "prompt_ref": ref,
                    "prompt_key": prompt_key,
                    "prompt_key_source": "frontmatter" if explicit_key else "derived",
                    "module": module,
                    "scene": str(prompt_meta.get("scene") or "skill_prompt"),
                    "node_name": str(prompt_meta.get("node_name") or Path(ref).stem),
                    "stage": str(prompt_meta.get("stage") or "").strip() or None,
                    "source_skill_key": skill_key,
                    "source_skill_name": str(
                        skill_meta.get("name") or skill_key
                    ).strip(),
                    "source_skill_path": _repo_relative(skill_md, backend_root),
                    "raw_sha256": _raw_digest(prompt_bytes),
                    "canonical_digest": canonical_text_digest(prompt_bytes),
                    "template_variables": sorted(
                        set(_VARIABLE_PATTERN.findall(prompt_text))
                    ),
                    "frontmatter": prompt_frontmatter,
                    "consumers": [],
                }
            )

        skill_records.append(
            {
                "path": _repo_relative(skill_md, backend_root),
                "directory_name": skill_md.parent.name,
                "skill_key": skill_key,
                "skill_key_source": (
                    "skill_key"
                    if str(skill_meta.get("skill_key") or "").strip()
                    else (
                        "name"
                        if str(skill_meta.get("name") or "").strip()
                        else "directory"
                    )
                ),
                "name": str(skill_meta.get("name") or skill_key).strip(),
                "module": module,
                "stage": stage,
                "status": status,
                "enabled_for_harness": skill_meta.get("enabled_for_harness")
                is not False,
                "source_scope": "builtin",
                "declared_prompt_refs": declared_refs,
                "governed_prompt_paths": sorted(governed_paths),
                "raw_sha256": _raw_digest(skill_bytes),
                "canonical_digest": canonical_text_digest(skill_bytes),
                "frontmatter": skill_frontmatter,
            }
        )

    prompt_records.sort(key=lambda item: (item["path"], item["prompt_key"]))
    duplicate_keys = sorted(
        key
        for key, count in Counter(item["prompt_key"] for item in prompt_records).items()
        if count > 1
    )
    if duplicate_keys:
        raise AssetManifestError(
            f"迁移前 Prompt inventory 存在重复 prompt_key：{', '.join(duplicate_keys)}"
        )
    source_lines = _load_production_source_lines(backend_root.parent)
    _attach_direct_consumers(prompt_records, source_lines)
    direct_prompt_assets = _build_direct_prompt_assets(backend_root, source_lines)
    skill_records.sort(key=lambda item: item["path"])

    return {
        "schema_version": "1",
        "source": "legacy_skill_prompt_registry",
        "summary": {
            "prompt_count": len(prompt_records),
            "unique_prompt_key_count": len(
                {item["prompt_key"] for item in prompt_records}
            ),
            "skill_count": len(skill_records),
            "direct_prompt_asset_count": len(direct_prompt_assets),
            "active_skill_count": sum(
                item["status"] == "active" and item["enabled_for_harness"]
                for item in skill_records
            ),
            "prompt_with_frontmatter_count": sum(
                bool(item["frontmatter"]["present"]) for item in prompt_records
            ),
            "prompt_with_direct_consumers_count": sum(
                bool(item["consumers"]) for item in prompt_records
            ),
        },
        "skills": skill_records,
        "prompts": prompt_records,
        "direct_prompt_assets": direct_prompt_assets,
    }


def _load_manifest_document(path: Path) -> dict[str, Any]:
    unknown_context = _manifest_context(path)
    if not path.exists() or not path.is_file():
        raise _contextual_error(f"Manifest 文件不存在：{path}", unknown_context)
    suffix = path.suffix.lower()
    if suffix not in {".json", ".yaml", ".yml"}:
        raise _contextual_error(
            f"Manifest 仅支持 YAML 或 JSON：{path.name}",
            unknown_context,
        )
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise _contextual_error(
            f"Manifest 文件读取失败：{path.name}：{exc}",
            unknown_context,
        ) from exc
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _contextual_error(
            f"Manifest 不是合法 UTF-8：{path.name}",
            unknown_context,
        ) from exc
    try:
        document = json.loads(text) if suffix == ".json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise _contextual_error(
            f"Manifest 结构化解析失败：{path.name}：{exc}",
            unknown_context,
        ) from exc
    if not isinstance(document, dict):
        raise _contextual_error(
            f"Manifest 顶层必须是对象映射：{path.name}",
            unknown_context,
        )
    return document


def _validate_manifest(
    document: dict[str, Any],
    *,
    schema_name: str,
    manifest_path: Path,
) -> None:
    manifest_context = _manifest_context(manifest_path, document)
    if document.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        raise _contextual_error(
            f"Manifest schema_version 不受支持：{document.get('schema_version')!r}，"
            f"当前仅支持 {SUPPORTED_SCHEMA_VERSION!r}",
            manifest_context,
        )
    try:
        schema = _load_schema(schema_name)
    except AssetManifestError as exc:
        raise _contextual_error(str(exc), manifest_context) from exc
    errors = sorted(
        Draft202012Validator(schema).iter_errors(document),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if not errors:
        return
    diagnostics: list[str] = []
    for error in errors:
        location = ".".join(str(part) for part in error.absolute_path) or "<root>"
        field_label = (
            f"路径字段 {location}" if location.endswith("path") else f"字段 {location}"
        )
        error_context = _schema_error_context(
            error.absolute_path,
            manifest_path,
            document,
        )
        diagnostics.append(f"{field_label}：{error.message}；{error_context}")
    raise AssetManifestError(
        f"Manifest 校验失败（{manifest_path.name}）：{'；'.join(diagnostics)}"
    )


@lru_cache(maxsize=4)
def _load_schema(schema_name: str) -> dict[str, Any]:
    schema_path = ASSET_SCHEMA_ROOT / schema_name
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    except (OSError, json.JSONDecodeError, SchemaError) as exc:
        raise AssetManifestError(
            f"AI 资产 JSON Schema 无效：{schema_path.name}：{exc}"
        ) from exc
    return schema


def _resolve_safe_path(
    root: Path,
    relative_path: str,
    *,
    diagnostic: str,
    context: str,
) -> Path:
    raw = str(relative_path or "").strip()
    posix_path = PurePosixPath(raw)
    windows_path = PureWindowsPath(raw)
    if (
        not raw
        or "\\" in raw
        or posix_path.is_absolute()
        or windows_path.is_absolute()
        or bool(windows_path.drive)
        or any(part in {".", ".."} for part in posix_path.parts)
    ):
        raise _contextual_error(
            f"{diagnostic}必须是包内安全相对路径：{relative_path!r}",
            context,
        )
    root = Path(root).resolve()
    target = (root / raw).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise _contextual_error(
            f"{diagnostic}逃逸出包目录：{relative_path!r}",
            context,
        ) from exc
    return target


def _parse_prompt_frontmatter(
    content: bytes,
    *,
    prompt_context: str,
) -> tuple[dict[str, Any], str]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _contextual_error(
            "Prompt frontmatter 所在文件不是合法 UTF-8",
            prompt_context,
        ) from exc
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return {}, normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        raise _contextual_error(
            "Prompt frontmatter 缺少结束分隔符",
            prompt_context,
        )
    try:
        metadata = yaml.safe_load(parts[1].strip())
    except yaml.YAMLError as exc:
        raise _contextual_error(
            f"Prompt frontmatter YAML 解析失败：{exc}",
            prompt_context,
        ) from exc
    if not isinstance(metadata, dict):
        raise _contextual_error(
            "Prompt frontmatter 顶层必须是对象映射",
            prompt_context,
        )
    return metadata, parts[2]


def _validate_prompt_frontmatter(
    prompt: dict[str, Any],
    frontmatter: dict[str, Any],
    *,
    prompt_context: str,
) -> None:
    legacy_selection = dict(prompt.get("legacy_selection") or {})
    expected_fields: dict[str, Any] = {"prompt_key": prompt["prompt_key"]}
    if "name" in prompt:
        expected_fields["name"] = prompt["name"]
    for field in ("module", "scene", "node_name", "stage"):
        if field in legacy_selection:
            expected_fields[field] = legacy_selection[field]
        elif field != "module" and field in prompt:
            expected_fields[field] = prompt[field]

    for field, manifest_value in expected_fields.items():
        if field not in frontmatter:
            continue
        frontmatter_value = frontmatter[field]
        if frontmatter_value == manifest_value:
            continue
        raise _contextual_error(
            "Prompt frontmatter 稳定字段冲突："
            f"field={field} manifest_value={manifest_value!r} "
            f"frontmatter_value={frontmatter_value!r}",
            prompt_context,
        )


def _contextual_error(message: str, context: str) -> AssetManifestError:
    return AssetManifestError(f"{message}；{context}")


def _manifest_context(
    manifest_path: Path,
    document: dict[str, Any] | None = None,
) -> str:
    document = document or {}
    provider_id = _diagnostic_value(document.get("provider_id"))
    source_scope = _diagnostic_value(document.get("source_scope"))
    if source_scope == "<unknown>" and provider_id == "builtin":
        source_scope = "builtin"
    revision = _diagnostic_value(document.get("revision"))
    return (
        f"manifest={Path(manifest_path).resolve()} "
        f"provider_id={provider_id} source_scope={source_scope} revision={revision}"
    )


def _prompt_context(
    manifest_path: Path,
    document: dict[str, Any],
    prompt: dict[str, Any],
) -> str:
    provider_id = _diagnostic_value(document.get("provider_id"))
    revision = _diagnostic_value(document.get("revision"))
    prompt_key = _diagnostic_value(prompt.get("prompt_key"))
    return (
        f"{_manifest_context(manifest_path, document)} "
        f"prompt_key={prompt_key} "
        f"asset_ref={provider_id}/{prompt_key}@{revision}"
    )


def _schema_error_context(
    absolute_path: Iterable[Any],
    manifest_path: Path,
    document: dict[str, Any],
) -> str:
    path_parts = list(absolute_path)
    if (
        len(path_parts) >= 2
        and path_parts[0] == "prompts"
        and isinstance(path_parts[1], int)
    ):
        prompts = document.get("prompts")
        prompt_index = path_parts[1]
        if isinstance(prompts, list) and prompt_index < len(prompts):
            prompt = prompts[prompt_index]
            if isinstance(prompt, dict):
                return _prompt_context(manifest_path, document, prompt)
    return _manifest_context(manifest_path, document)


def _diagnostic_value(value: Any) -> str:
    if value is None:
        return "<unknown>"
    text = str(value).strip()
    return text or "<unknown>"


def _decode_inventory_text(content: bytes, path: Path) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AssetManifestError(f"迁移资产不是合法 UTF-8：{path}") from exc


def _frontmatter_details(text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return {}, {
            "present": False,
            "valid_mapping": False,
            "keys": [],
            "metadata": {},
        }
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return {}, {"present": True, "valid_mapping": False, "keys": [], "metadata": {}}
    try:
        loaded = yaml.safe_load(parts[1].strip()) or {}
    except yaml.YAMLError:
        loaded = {}
        valid = False
    else:
        valid = isinstance(loaded, dict)
    metadata = loaded if isinstance(loaded, dict) else {}
    return metadata, {
        "present": True,
        "valid_mapping": valid,
        "keys": sorted(str(key) for key in metadata),
        "metadata": metadata,
    }


def _discover_prompt_refs(skill_dir: Path) -> list[str]:
    refs: list[str] = []
    for prompt_root in (skill_dir / "prompts", skill_dir / "references" / "prompts"):
        if not prompt_root.exists():
            continue
        refs.extend(
            _relative_posix(item, skill_dir)
            for item in sorted(prompt_root.rglob("*.md"))
            if item.is_file()
        )
    return refs


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _unique(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        item = str(value).strip()
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _is_prompt_asset_ref(ref: str) -> bool:
    normalized = str(ref or "").replace("\\", "/").lstrip("/")
    return normalized.startswith("prompts/") or normalized.startswith(
        "references/prompts/"
    )


def _legacy_safe_join(base: Path, relative_path: str) -> Path | None:
    normalized = str(relative_path or "").replace("\\", "/").lstrip("/")
    if not normalized or ".." in normalized.split("/"):
        return None
    target = (base / normalized).resolve()
    try:
        target.relative_to(base.resolve())
    except ValueError:
        return None
    return target


def _legacy_prompt_slug(ref: str) -> str:
    text = str(Path(ref).with_suffix("")).replace("\\", "/")
    text = re.sub(r"^(references/prompts|prompts)/", "", text)
    text = re.sub(r"[^a-zA-Z0-9_\-/]+", "_", text)
    text = text.replace("/", ".").replace("-", "_")
    return re.sub(r"_+", "_", text).strip("._") or "prompt"


def _attach_direct_consumers(
    prompts: list[dict[str, Any]],
    source_lines: list[tuple[str, int, str]],
) -> None:
    filename_counts = Counter(Path(item["path"]).name for item in prompts)
    for prompt in prompts:
        tokens = {
            "prompt_key": prompt["prompt_key"],
            "prompt_ref": prompt["prompt_ref"],
            "legacy_source_path": prompt["legacy_source_path"],
        }
        filename = Path(prompt["path"]).name
        if filename_counts[filename] == 1:
            tokens["asset_filename"] = filename
        prompt["consumers"] = _find_consumer_evidence(tokens, source_lines)


def _build_direct_prompt_assets(
    backend_root: Path,
    source_lines: list[tuple[str, int, str]],
) -> list[dict[str, Any]]:
    """Capture prompt bytes that production reads outside the current registry."""

    npc_path = backend_root / "skills" / "platform_welcome_npc" / "SKILL.md"
    if not npc_path.is_file():
        return []
    content = npc_path.read_bytes()
    text = _decode_inventory_text(content, npc_path)
    _metadata, frontmatter = _frontmatter_details(text)
    return [
        {
            "path": _repo_relative(npc_path, backend_root),
            "current_prompt_key": None,
            "planned_prompt_key": "platform_navigation.welcome_suggestions",
            "planned_domain": "platform_navigation",
            "planned_path": (
                "backend/prompt_assets/platform_navigation/welcome_suggestions.md"
            ),
            "current_registration": "direct_system_prompt_file",
            "migration_reason": (
                "SKILL.md 无标准 frontmatter，生产服务直接读取其正文作为 system prompt"
            ),
            "renderer": "plain-system/v1",
            "legacy_selection": {
                "module": "platform_navigation",
                "scene": "npc_suggestions",
                "node_name": "npc_suggestion_system_prompt",
                "stage": None,
            },
            "raw_sha256": _raw_digest(content),
            "canonical_digest": canonical_text_digest(content),
            "template_variables": sorted(set(_VARIABLE_PATTERN.findall(text))),
            "frontmatter": frontmatter,
            "consumers": _find_consumer_evidence(
                {
                    "legacy_container": "platform_welcome_npc",
                    "loader_function": "npc_suggestion_system_prompt",
                },
                source_lines,
            ),
        }
    ]


def _load_production_source_lines(repo_root: Path) -> list[tuple[str, int, str]]:
    source_lines: list[tuple[str, int, str]] = []
    for source_path in _iter_production_sources(repo_root):
        try:
            text = source_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            continue
        relative_path = _relative_posix(source_path, repo_root)
        source_lines.extend(
            (relative_path, line_number, line)
            for line_number, line in enumerate(text.splitlines(), start=1)
        )
    return source_lines


def _find_consumer_evidence(
    tokens: dict[str, str],
    source_lines: list[tuple[str, int, str]],
) -> list[dict[str, Any]]:
    consumers: list[dict[str, Any]] = []
    for source_path, line_number, line in source_lines:
        match_types = sorted(kind for kind, token in tokens.items() if token in line)
        if match_types:
            consumers.append(
                {
                    "path": source_path,
                    "line": line_number,
                    "match_types": match_types,
                }
            )
    return consumers


def _iter_production_sources(repo_root: Path) -> Iterable[Path]:
    inventory_module = Path(__file__).resolve()
    roots = (
        repo_root / "backend" / "app",
        repo_root / "backend" / "services",
        repo_root / "backend" / "scripts",
        repo_root / "frontend" / "src",
    )
    for root in roots:
        if not root.exists():
            continue
        yield from (
            path
            for path in sorted(root.rglob("*"))
            if path.is_file()
            and path.suffix.lower() in _PRODUCTION_SUFFIXES
            and "__pycache__" not in path.parts
            and path.resolve() != inventory_module
        )


def _raw_digest(content: bytes) -> str:
    return f"sha256:{hashlib.sha256(content).hexdigest()}"


def _repo_relative(path: Path, backend_root: Path) -> str:
    return _relative_posix(path, backend_root.parent)


def _relative_posix(path: Path, root: Path) -> str:
    return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
