"""Prompt 解析服务。

负责从 PromptConfig / PromptVersion / PromptOverride 中解析运行时实际生效的提示词，
并提供最小可用的模板渲染与来源摘要，供各 AI 模块复用。

支持多层级提示词加载：
1. Skill Prompt Asset（Skill 包内 prompts/*.md）
2. PromptConfig 元数据（不保存内置 Prompt 正文）
3. 项目级覆盖（数据库：PromptOverride）
4. 技能级提示词（文件：skills/*/SKILL.md）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional
import json
import os
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import PromptConfig, PromptOverride, PromptVersion
from services.ai_runtime.asset_index import (
    PromptAssetSnapshotManager,
    default_prompt_snapshot_manager,
)
from services.ai_runtime.prompt_assets import PromptAssetSnapshot


_DOUBLE_BRACE_PATTERN = re.compile(r"\{\{\s*([a-zA-Z_][\w\.]*)\s*\}\}")


@dataclass
class PromptResolution:
    """运行时解析后的 Prompt 结果。"""

    prompt_key: str
    module: str
    scene: str
    node_name: Optional[str]
    stage: Optional[str]
    version: Optional[int]
    system_prompt: str
    user_prompt: str
    input_schema: Dict[str, Any] = field(default_factory=dict)
    output_contract: Dict[str, Any] = field(default_factory=dict)
    render_hints: Dict[str, Any] = field(default_factory=dict)
    quality_hints: Dict[str, Any] = field(default_factory=dict)
    metadata_json: Dict[str, Any] = field(default_factory=dict)
    source_layers: list[Dict[str, Any]] = field(default_factory=list)
    override_summary: Dict[str, Any] = field(default_factory=dict)
    used_fallback: bool = False

    def to_summary(self) -> Dict[str, Any]:
        """输出可落入运行态或业务参数的轻量摘要。"""
        return {
            "prompt_key": self.prompt_key,
            "module": self.module,
            "scene": self.scene,
            "node_name": self.node_name,
            "stage": self.stage,
            "version": self.version,
            "resolved_version": self.version,
            "used_fallback": self.used_fallback,
            "source_layers": self.source_layers,
            "override_summary": self.override_summary,
        }


class PromptResolver:
    """Prompt 配置解析器。"""
    
    def __init__(
        self,
        db: AsyncSession,
        skill_asset_roots: Optional[list[str | Path]] = None,
        asset_snapshot: Optional[PromptAssetSnapshot] = None,
        asset_snapshot_manager: Optional[PromptAssetSnapshotManager] = None,
    ):
        if asset_snapshot is not None and asset_snapshot_manager is not None:
            raise ValueError(
                "asset_snapshot 与 asset_snapshot_manager 不能同时提供"
            )
        self.db = db
        self.asset_snapshot = asset_snapshot
        self.asset_snapshot_manager = (
            asset_snapshot_manager
            if asset_snapshot_manager is not None
            else (
                default_prompt_snapshot_manager()
                if asset_snapshot is None
                else None
            )
        )
        backend_dir = Path(__file__).resolve().parent.parent
        storage_root = Path(os.getenv("FILE_STORAGE_PATH") or os.getenv("STORAGE_ROOT") or "storage")
        default_roots = [
            backend_dir / "skills",
            storage_root,
        ]
        self.skill_asset_roots = [Path(item).resolve() for item in (skill_asset_roots or default_roots)]

    async def resolve(
        self,
        *,
        prompt_key: Optional[str] = None,
        module: Optional[str] = None,
        scene: Optional[str] = None,
        node_name: Optional[str] = None,
        stage: Optional[str] = None,
        project_id: Optional[int] = None,
        variables: Optional[Dict[str, Any]] = None,
        fallback: Optional[Dict[str, Any]] = None,
    ) -> PromptResolution:
        """解析最终生效 Prompt。

        当前优先顺序：
        1. 先按 prompt_key 精确命中；
        2. 若未提供，则按 module/scene/node_name/stage 选择最佳配置；
        3. 若未命中配置，直接失败，避免运行时代码内嵌业务 Prompt。
        """

        asset_snapshot = self._snapshot_for_project(project_id)
        config = await self._load_prompt_config(
            prompt_key=prompt_key,
            module=module,
            scene=scene,
            node_name=node_name,
            stage=stage,
        )
        render_variables = self._prepare_render_variables(variables or {})

        if config is None:
            raise ValueError(f"未找到 PromptConfig：{prompt_key or module or scene}")

        self._validate_pinned_asset_ref(config, asset_snapshot)
        version = self._pick_active_version(config)
        if version is None:
            base_payload, source_layer = self._load_file_backed_prompt_payload(
                config,
                asset_snapshot=asset_snapshot,
            )
            base_version = None
        else:
            base_payload = {
                "system_prompt_template": version.system_prompt_template,
                "user_prompt_template": version.user_prompt_template,
                "input_schema": dict(version.input_schema or {}),
                "output_contract": dict(version.output_contract or {}),
                "render_hints": dict(version.render_hints or {}),
                "quality_hints": dict(version.quality_hints or {}),
            }
            source_layer = {
                "layer": "prompt_config",
                "prompt_key": config.prompt_key,
                "prompt_config_id": config.id,
                "version": version.version,
            }
            base_version = version.version

        if source_layer.get("layer") == "prompt_asset":
            asset_snapshot.validate_variables(config.prompt_key, render_variables)

        merged_payload, override_summary = self._apply_override(
            config=config,
            base_payload=base_payload,
            base_version=base_version,
            project_id=project_id,
        )

        system_prompt = self._render_template(
            str(merged_payload.get("system_prompt_template") or ""),
            render_variables,
        )
        user_prompt = self._render_template(
            str(merged_payload.get("user_prompt_template") or ""),
            render_variables,
        )

        source_layers = [source_layer]
        if override_summary.get("applied"):
            source_layers.append(
                {
                    "layer": "project_override",
                    "override_id": override_summary.get("override_id"),
                    "override_mode": override_summary.get("override_mode"),
                }
            )

        return PromptResolution(
            prompt_key=config.prompt_key,
            module=config.module,
            scene=config.scene,
            node_name=config.node_name,
            stage=config.stage,
            version=version.version if version is not None else None,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            input_schema=dict(merged_payload.get("input_schema") or {}),
            output_contract=dict(merged_payload.get("output_contract") or {}),
            render_hints=dict(merged_payload.get("render_hints") or {}),
            quality_hints=dict(merged_payload.get("quality_hints") or {}),
            metadata_json=dict(config.metadata_json or {}),
            source_layers=source_layers,
            override_summary=override_summary,
            used_fallback=False,
        )

    async def resolve_prompt(
        self,
        *,
        prompt_key: Optional[str] = None,
        module: Optional[str] = None,
        scene: Optional[str] = None,
        node_name: Optional[str] = None,
        stage: Optional[str] = None,
        project_id: Optional[int] = None,
        variables: Optional[Dict[str, Any]] = None,
        fallback: Optional[Dict[str, Any]] = None,
        fallback_system_prompt: Optional[str] = None,
        fallback_user_prompt: Optional[str] = None,
    ) -> Dict[str, Any]:
        """兼容旧调用口径，返回字典结果。

        现有多个模块仍在调用 `resolve_prompt(...)` 并按 dict 取值，
        这里统一兼容到新的 `resolve(...)` 主实现，避免各模块继续分叉。
        """
        if fallback or fallback_system_prompt is not None or fallback_user_prompt is not None:
            raise ValueError("代码兜底 Prompt 已禁用，请在 PromptConfig 或治理资产中配置提示词")

        resolution = await self.resolve(
            prompt_key=prompt_key,
            module=module,
            scene=scene,
            node_name=node_name,
            stage=stage,
            project_id=project_id,
            variables=variables,
            fallback=None,
        )
        return self.to_payload(resolution)

    def to_payload(self, resolution: PromptResolution) -> Dict[str, Any]:
        """将解析结果统一转换为字典载荷。"""
        payload = resolution.to_summary()
        payload.update(
            {
                "system_prompt": resolution.system_prompt,
                "user_prompt": resolution.user_prompt,
                "input_schema": resolution.input_schema,
                "output_contract": resolution.output_contract,
                "render_hints": resolution.render_hints,
                "quality_hints": resolution.quality_hints,
                "metadata_json": resolution.metadata_json,
            }
        )
        return payload

    async def _load_prompt_config(
        self,
        *,
        prompt_key: Optional[str],
        module: Optional[str],
        scene: Optional[str],
        node_name: Optional[str],
        stage: Optional[str],
    ) -> Optional[PromptConfig]:
        """加载最匹配的 Prompt 配置。"""
        query = (
            select(PromptConfig)
            .options(
                selectinload(PromptConfig.versions),
                selectinload(PromptConfig.overrides),
            )
            .where(PromptConfig.status == "active")
        )

        if prompt_key:
            result = await self.db.execute(query.where(PromptConfig.prompt_key == prompt_key))
            return result.scalar_one_or_none()

        if not module or not scene:
            return None

        result = await self.db.execute(
            query.where(
                PromptConfig.module == module,
                PromptConfig.scene == scene,
            )
        )
        configs = result.scalars().unique().all()
        if not configs:
            return None

        scored: list[tuple[int, PromptConfig]] = []
        for item in configs:
            score = 0
            if item.node_name == node_name and node_name:
                score += 4
            elif item.node_name is None:
                score += 1
            else:
                continue

            if item.stage == stage and stage:
                score += 2
            elif item.stage is None:
                score += 1
            else:
                continue
            scored.append((score, item))

        if not scored:
            return None
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return scored[0][1]

    def _snapshot_for_project(
        self, project_id: int | None
    ) -> PromptAssetSnapshot:
        if self.asset_snapshot is not None:
            return self.asset_snapshot
        if self.asset_snapshot_manager is None:
            raise RuntimeError("Prompt asset snapshot manager 未配置")
        return self.asset_snapshot_manager.snapshot_for_run(project_id)

    def _validate_pinned_asset_ref(
        self,
        config: PromptConfig,
        asset_snapshot: PromptAssetSnapshot,
    ) -> None:
        metadata = dict(config.metadata_json or {})
        if str(metadata.get("source_type") or "") != "prompt_asset":
            return
        descriptor = asset_snapshot.resolve(config.prompt_key)
        expected_ref = metadata.get("asset_ref")
        actual_ref = descriptor.ref.model_dump()
        if expected_ref != actual_ref:
            raise ValueError(
                f"PromptConfig {config.prompt_key} 的 asset_ref 与固定 snapshot 不一致："
                f"metadata={expected_ref} snapshot={actual_ref}"
            )

    def _pick_active_version(self, config: PromptConfig) -> Optional[PromptVersion]:
        """选择当前生效版本。"""
        versions = list(config.versions or [])
        active = [item for item in versions if item.is_active]
        if active:
            active.sort(key=lambda item: item.version, reverse=True)
            return active[0]
        if not versions:
            return None
        versions.sort(key=lambda item: item.version, reverse=True)
        return versions[0]

    def _apply_override(
        self,
        *,
        config: PromptConfig,
        base_payload: Dict[str, Any],
        base_version: Optional[int],
        project_id: Optional[int],
    ) -> tuple[Dict[str, Any], Dict[str, Any]]:
        """应用项目级覆盖。"""
        payload = dict(base_payload)
        override_summary = {"applied": False}
        if project_id is None:
            return payload, override_summary

        matched = self._select_override(
            overrides=list(config.overrides or []),
            project_id=project_id,
            base_version=base_version,
        )
        if matched is None:
            return payload, override_summary

        merged = self._merge_override_payload(
            base_payload=payload,
            override_payload=dict(matched.override_payload or {}),
            override_mode=str(matched.override_mode or "replace"),
        )
        override_summary = {
            "applied": True,
            "override_id": matched.id,
            "project_id": matched.project_id,
            "scope_type": matched.scope_type,
            "scope_id": matched.scope_id,
            "base_version": matched.base_version,
            "override_mode": matched.override_mode,
        }
        return merged, override_summary

    def _select_override(
        self,
        *,
        overrides: list[PromptOverride],
        project_id: int,
        base_version: Optional[int],
    ) -> Optional[PromptOverride]:
        """选择最匹配的项目级覆盖。"""
        candidates = [
            item
            for item in overrides
            if item.status == "active"
            and int(item.project_id or -1) == int(project_id)
            and (
                item.base_version is None
                or (base_version is not None and int(item.base_version) == int(base_version))
            )
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item.base_version is not None, item.id), reverse=True)
        return candidates[0]

    def _load_file_backed_prompt_payload(
        self,
        config: PromptConfig,
        *,
        asset_snapshot: PromptAssetSnapshot,
    ) -> tuple[Dict[str, Any], Dict[str, Any]]:
        """从受治理的 Skill 文件资产读取 Prompt 正文。"""
        metadata = dict(config.metadata_json or {})
        source_type = str(metadata.get("source_type") or "").strip()

        if source_type == "prompt_asset":
            descriptor = asset_snapshot.resolve(config.prompt_key)
            expected_ref = metadata.get("asset_ref")
            actual_ref = descriptor.ref.model_dump()
            if expected_ref and dict(expected_ref) != actual_ref:
                raise ValueError(
                    f"PromptConfig {config.prompt_key} 的 asset_ref 与 snapshot 不一致："
                    f"metadata={expected_ref} snapshot={actual_ref}"
                )
            payload = asset_snapshot.load_payload(config.prompt_key)
            source_layer = {
                "layer": "prompt_asset",
                "prompt_key": config.prompt_key,
                "prompt_config_id": config.id,
                "asset_ref": actual_ref,
                "revision": asset_snapshot.revision,
                "renderer": descriptor.renderer,
            }
            return {
                "system_prompt_template": payload["system_prompt_template"],
                "user_prompt_template": payload["user_prompt_template"],
                "input_schema": dict(metadata.get("input_schema") or {}),
                "output_contract": dict(metadata.get("output_contract") or {}),
                "render_hints": dict(metadata.get("render_hints") or {}),
                "quality_hints": dict(metadata.get("quality_hints") or {}),
            }, source_layer

        source_path = str(metadata.get("source_path") or "").strip()
        if source_type != "skill_asset" or not source_path:
            raise ValueError(f"PromptConfig {config.prompt_key} 没有可用版本")

        prompt_path = self._resolve_skill_asset_path(source_path)
        if prompt_path is None:
            raise FileNotFoundError(f"Skill Prompt 文件不存在或路径不受信任：{source_path}")

        content = prompt_path.read_text(encoding="utf-8-sig")
        system_prompt, user_prompt = _split_prompt_asset_sections(content)
        payload = {
            "system_prompt_template": system_prompt,
            "user_prompt_template": user_prompt,
            "input_schema": dict(metadata.get("input_schema") or {}),
            "output_contract": dict(metadata.get("output_contract") or {}),
            "render_hints": dict(metadata.get("render_hints") or {}),
            "quality_hints": dict(metadata.get("quality_hints") or {}),
        }
        source_layer = {
            "layer": "skill_asset",
            "prompt_key": config.prompt_key,
            "prompt_config_id": config.id,
            "source_path": source_path,
        }
        return payload, source_layer

    def _resolve_skill_asset_path(self, source_path: str) -> Optional[Path]:
        normalized = str(source_path or "").replace("\\", "/").lstrip("/")
        if not normalized or ".." in normalized.split("/"):
            return None
        for root in self.skill_asset_roots:
            candidate = (root / normalized).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            if candidate.exists() and candidate.is_file():
                return candidate
        return None

    def _merge_override_payload(
        self,
        *,
        base_payload: Dict[str, Any],
        override_payload: Dict[str, Any],
        override_mode: str,
    ) -> Dict[str, Any]:
        """按模式合并 Prompt 覆盖。"""
        merged = dict(base_payload)
        normalized_mode = (override_mode or "replace").strip().lower()
        for key, value in override_payload.items():
            if value is None:
                continue
            if normalized_mode == "append" and isinstance(value, str) and isinstance(merged.get(key), str):
                current = str(merged.get(key) or "").strip()
                incoming = value.strip()
                merged[key] = f"{current}\n\n{incoming}".strip() if current else incoming
                continue
            if normalized_mode == "merge" and isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = {**dict(merged.get(key) or {}), **value}
                continue
            merged[key] = value
        return merged

    def _prepare_render_variables(self, variables: Dict[str, Any]) -> Dict[str, Any]:
        """为模板渲染准备变量。"""
        prepared: Dict[str, Any] = {}
        for key, value in variables.items():
            prepared[key] = value
            if isinstance(value, (dict, list)):
                prepared[f"{key}_json"] = json.dumps(value, ensure_ascii=False, indent=2)
            elif value is None:
                prepared[f"{key}_json"] = "null"
            else:
                prepared[f"{key}_json"] = str(value)
        return prepared

    def _render_template(self, template: str, variables: Dict[str, Any]) -> str:
        """使用双花括号占位符渲染模板，避免误伤 JSON 花括号。"""
        if not template:
            return ""

        def replace(match: re.Match[str]) -> str:
            key = match.group(1)
            value = self._lookup_variable(variables, key)
            if value is None:
                return ""
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False, indent=2)
            return str(value)

        return _DOUBLE_BRACE_PATTERN.sub(replace, template)

    def _lookup_variable(self, variables: Dict[str, Any], key: str) -> Any:
        """支持 a.b 形式的变量读取。"""
        current: Any = variables
        for part in key.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return None
        return current

prompt_resolver = PromptResolver


def _split_prompt_asset_sections(content: str) -> tuple[str, str]:
    """解析 Skill prompt 资产中的系统提示词和用户消息模板章节。"""
    system_prompt = _section_after(content, "系统提示词")
    user_prompt = _section_after(content, "用户消息模板")
    if system_prompt or user_prompt:
        return _unwrap_outer_fence(system_prompt), _unwrap_outer_fence(user_prompt)
    return "", content.strip()


def _section_after(content: str, title: str) -> str:
    heading = re.search(rf"^##\s*{re.escape(title)}\s*$", content, re.MULTILINE)
    if not heading:
        return ""
    next_heading = re.search(r"^##\s+.+$", content[heading.end() :], re.MULTILINE)
    body = content[heading.end() :]
    if next_heading:
        body = body[: next_heading.start()]
    return body.strip()


def _unwrap_outer_fence(section: str) -> str:
    if not section:
        return ""
    lines = section.strip().splitlines()
    first_index = next((i for i, line in enumerate(lines) if line.strip().startswith("```")), None)
    last_index = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip() == "```"), None)
    if first_index is None or last_index is None or last_index <= first_index:
        return section.strip()
    return "\n".join(lines[first_index + 1 : last_index]).strip()
