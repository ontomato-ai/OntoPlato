"""Governed prompt asset composition for the Harness runtime."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from services.ai_runtime.harness_context import HarnessSessionContext
from services.ai_runtime.asset_index import (
    PromptAssetSnapshotManager,
    default_prompt_snapshot_manager,
)
from services.ai_runtime.prompt_assets import (
    PromptAssetNotFoundError,
    PromptAssetSnapshot,
)


_DOUBLE_BRACE_PATTERN = re.compile(r"\{\{\s*([a-zA-Z_][\w\.]*)\s*\}\}")

SYSTEM_PROMPT_PARTS = (
    "core.md",
    "file_workspace.md",
    "skill_protocol.md",
    "memory.md",
    "artifact_policy.md",
    "communication.md",
)

_RUNTIME_PROMPT_KEYS = {
    "context_envelope.md": "ai_workbench_runtime.context_envelope",
    "profile_constraints.md": "ai_workbench_runtime.profile_constraints",
    "runtime_profile_constraints.md": "ai_workbench_runtime.profile_constraints",
    "rubric_process_narration.md": "ai_workbench_runtime.rubric_process_narration",
    "rubric_reviewer.md": "ai_workbench_runtime.rubric_reviewer",
    "skill_reranker.md": "ai_workbench_runtime.skill_reranker",
}

_SYSTEM_PART_KEYS = {
    "artifact_policy.md": "ai_workbench_runtime.system.artifact_policy",
    "communication.md": "ai_workbench_runtime.system.communication",
    "core.md": "ai_workbench_runtime.system.core",
    "file_workspace.md": "ai_workbench_runtime.system.file_workspace",
    "memory.md": "ai_workbench_runtime.system.memory",
    "skill_protocol.md": "ai_workbench_runtime.system.skill_protocol",
}

#: 领域包（提示词第二层）：**按本次任务的 Skill / 入口 / Agent 声明**追加在基座之后，
#: 不是按"agent 身份"硬编码。键是领域包路径，值是 Prompt 资产的 prompt_key（快照路径用）。
DOMAIN_PACK_KEYS = {
    "domains/ontology_modeling": "ai_workbench_runtime.domain.ontology_modeling",
    "domains/data_governance": "ai_workbench_runtime.domain.data_governance",
    "domains/general_office": "ai_workbench_runtime.domain.general_office",
}

#: 缺省**不加载**领域包：纯问答/材料类任务只给基座，避免把某个领域的方法论喂给每一次对话。
#: 领域包由 `ContextAssembly` 按任务判定、或由用户自定义 Agent 显式声明后传入。
DEFAULT_DOMAIN_PACK = ""


class HarnessPromptComposer:
    """Load and render Harness prompt layers from governed markdown assets."""

    def __init__(
        self,
        prompts_dir: Path | None = None,
        *,
        snapshot: PromptAssetSnapshot | None = None,
        snapshot_manager: PromptAssetSnapshotManager | None = None,
    ) -> None:
        if prompts_dir is not None and (
            snapshot is not None or snapshot_manager is not None
        ):
            raise ValueError("prompts_dir 不能与 Prompt snapshot 同时提供")
        if snapshot is not None and snapshot_manager is not None:
            raise ValueError("snapshot 与 snapshot_manager 不能同时提供")
        self._snapshot = snapshot
        self._snapshot_manager = (
            snapshot_manager
            if snapshot_manager is not None
            else (
                default_prompt_snapshot_manager()
                if prompts_dir is None and snapshot is None
                else None
            )
        )
        self.prompts_dir = (
            Path(prompts_dir)
            if prompts_dir
            else Path(__file__).resolve().parents[2]
            / "prompt_assets"
            / "ai-workbench-runtime"
        )

    def compose_system_prompt(self, ctx: HarnessSessionContext) -> str:
        runtime_prompt = (
            ctx.prompt_pack.get("system_prompt")
            if isinstance(ctx.prompt_pack, dict)
            else None
        )
        return (
            str(runtime_prompt).strip()
            if runtime_prompt
            else self.compose_system_prompt_from_parts()
        )

    def compose_system_prompt_from_parts(
        self,
        *,
        domain_pack_key: str = "",
        domain_pack_keys: list[str] | None = None,
        persona: str = "",
        instructions: str = "",
    ) -> str:
        """基座六段 + 领域包（0..N）+ Agent 人设/指令（方案 §5.3 组装顺序）。

        `domain_pack_keys` 由 `ContextAssembly` 按**本次任务的 Skill / 入口 / Agent 声明**
        判定后传入；空 = 只给基座（纯问答/材料类任务不会拿到某个领域的方法论）。
        `persona` / `instructions` 来自用户自定义 Agent，叠加在领域包之后、Skill 目录之前。
        """

        requested: list[str] = []
        if domain_pack_keys:
            requested = [str(item or "").strip() for item in domain_pack_keys]
        else:
            requested = [str(domain_pack_key or "").strip()]
        if not any(requested):
            default_pack = str(DEFAULT_DOMAIN_PACK or "").strip()
            requested = [default_pack] if default_pack else []
        deduped_keys: list[str] = []
        for key in requested:
            if key and key not in deduped_keys:
                deduped_keys.append(key)

        snapshot = self._snapshot_for_operation()
        if snapshot is not None:
            parts = [
                self._load_key(_SYSTEM_PART_KEYS[name], snapshot=snapshot)
                for name in SYSTEM_PROMPT_PARTS
            ]
            domain_texts = [
                self._load_domain_pack(key, snapshot=snapshot) for key in deduped_keys
            ]
        else:
            parts_dir = self.prompts_dir / "system_parts"
            if not parts_dir.exists():
                raise FileNotFoundError(
                    f"Harness system prompt parts directory missing: {parts_dir}"
                )
            parts = []
            for name in SYSTEM_PROMPT_PARTS:
                path = parts_dir / name
                if not path.exists():
                    raise FileNotFoundError(
                        f"Harness system prompt part missing: {path}"
                    )
                parts.append(
                    _strip_frontmatter(path.read_text(encoding="utf-8-sig")).strip()
                )
            domain_texts = [self._load_domain_pack(key) for key in deduped_keys]

        for text in domain_texts:
            if text:
                parts.append(text)
        persona_text = str(persona or "").strip()
        if persona_text:
            parts.append("## Agent 人设\n\n" + persona_text)
        instructions_text = str(instructions or "").strip()
        if instructions_text:
            parts.append("## Agent 指令\n\n" + instructions_text)
        return "\n\n".join(part for part in parts if part).strip()

    def _load_domain_pack(
        self,
        domain_pack_key: str,
        *,
        snapshot: PromptAssetSnapshot | None = None,
    ) -> str:
        """加载领域包正文；未知键/旧快照缺条目时**只给基座**（记 warning，不报错）。

        旧快照兼容很重要：已发布的资产索引里可能还没有领域包（当时内容就在 core.md 里），
        固定旧快照的会话（回放、老部署）不能因为加载不到就整体组装失败。
        """

        prompt_key = DOMAIN_PACK_KEYS.get(domain_pack_key)
        if prompt_key is None:
            import logging

            logging.getLogger(__name__).warning(
                "未知的 domain_pack_key=%s，本次只组装基座", domain_pack_key
            )
            return ""
        if snapshot is not None:
            try:
                return self._load_key(prompt_key, snapshot=snapshot)
            except (FileNotFoundError, PromptAssetNotFoundError):
                import logging

                logging.getLogger(__name__).warning(
                    "固定 Prompt 快照缺少领域包 %s，本次只组装基座", prompt_key
                )
                return ""
        path = self.prompts_dir / f"{domain_pack_key}.md"
        if not path.exists():
            return ""
        return _strip_frontmatter(path.read_text(encoding="utf-8-sig")).strip()

    def compose_profile_base_system_prompt(self) -> str:
        return self.load("runtime_profile_constraints.md")

    def compose_context_message(self, payload: dict[str, Any]) -> str:
        return self.render(
            self.load("context_envelope.md"),
            {
                "context_json": json.dumps(
                    payload, ensure_ascii=False, default=str, separators=(",", ":")
                )
            },
        )

    def skill_reranker_system_prompt(self) -> str:
        return self.load("skill_reranker.md")

    def load(self, name: str) -> str:
        snapshot = self._snapshot_for_operation()
        if snapshot is not None:
            prompt_key = _RUNTIME_PROMPT_KEYS.get(name)
            if prompt_key is None:
                raise FileNotFoundError(f"Harness Prompt key 未注册：{name}")
            return self._load_key(prompt_key, snapshot=snapshot)
        path = self.prompts_dir / name
        if not path.exists():
            raise FileNotFoundError(f"Harness prompt asset not found: {path}")
        return _strip_frontmatter(path.read_text(encoding="utf-8-sig")).strip()

    def _load_key(
        self,
        prompt_key: str,
        *,
        snapshot: PromptAssetSnapshot | None = None,
    ) -> str:
        pinned = snapshot or self._snapshot_for_operation()
        payload = pinned.load_payload(prompt_key) if pinned else None
        if payload is None:
            raise FileNotFoundError(f"Harness Prompt snapshot 未加载：{prompt_key}")
        return str(
            payload["system_prompt_template"] or payload["user_prompt_template"] or ""
        ).strip()

    def _snapshot_for_operation(self) -> PromptAssetSnapshot | None:
        if self._snapshot is not None:
            return self._snapshot
        if self._snapshot_manager is not None:
            return self._snapshot_manager.snapshot_for_run()
        return None

    def render(self, template: str, variables: dict[str, Any]) -> str:
        def replace(match: re.Match[str]) -> str:
            value = variables.get(match.group(1))
            if value is None:
                return ""
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False, default=str, indent=2)
            return str(value)

        return _DOUBLE_BRACE_PATTERN.sub(replace, template).strip()


default_harness_prompt_composer = HarnessPromptComposer()


def _strip_frontmatter(text: str) -> str:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return normalized
    return parts[2]
