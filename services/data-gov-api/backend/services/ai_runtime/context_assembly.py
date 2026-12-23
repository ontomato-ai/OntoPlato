"""Assemble EntryEvent into HarnessSessionContext."""

from __future__ import annotations

import asyncio
import os
import json
import re
import platform
import shutil
import time
import hashlib
from pathlib import Path
from typing import Any, NamedTuple
from uuid import uuid4

from sqlalchemy import or_, select

from app.config import settings
from app.log_config import get_logger
from app.models import ArtifactBundle, ArtifactItem, DataSource, File, Project, User
from app.services.authz.snapshot_service import resolve_harness_tool_authorization
from app.models.ai_runtime import (
    ConversationAttachment,
    ConversationContextItem,
    ConversationGoal,
    ConversationMessage,
    ConversationSession,
    ExecutionContextSnapshot,
)
from services.memory.multi_dimension_retriever import (
    MemoryDimension,
    MultiDimensionMemoryRetriever,
)
from services.ai_runtime.agent_profiles import (
    narrow_skill_keys_for_agent,
    narrow_tool_keys_for_agent,
    resolve_agent_profile,
)
from services.ai_runtime.contracts import (
    DATASOURCE_INGESTION_SKILL_KEYS,
    EntryEvent,
    is_datasource_ingestion_task,
)
from services.ai_runtime.harness_context import HarnessSessionContext
from services.ai_runtime.capability_context import (
    ConfiguredLLMSkillReranker,
    SkillGuidanceRetriever,
)
from services.ai_runtime.asset_registry import AssetRegistry, AssetRegistrySnapshot
from services.ai_runtime.prompt_assets import PromptAssetSnapshot
from services.ai_runtime.skill_packages import SkillPackageResolver
from services.ai_runtime.quality_policy import (
    QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS,
    QUALITY_REVIEW_MAX_ITERATIONS,
    compile_runtime_quality_policy,
)
from services.tools.registry import get_tool_registry
from services.connector_manager import connector_manager
from services.object_storage import object_storage_service
from services.ai_runtime.workspace_paths import (
    ensure_workspace_layout,
    project_workspace_root,
    resolve_workspace_root,
)

_TOOL_DEFINITION_CACHE: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}

def clear_context_assembly_cache() -> None:
    """Clear process-local context assembly caches after tool assets mutate."""
    _TOOL_DEFINITION_CACHE.clear()


def _coerce_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class IntentPolicyResult(NamedTuple):
    skill_keys: list[str]
    remove_tool_keys: list[str]
    matched_policy_keys: list[str]
    mutation_denied_by_user: bool


def _apply_intent_policies(
    skill_keys: list[str],
    *,
    user_text: str,
    module: str | None = None,
    resolver: SkillPackageResolver | None = None,
) -> IntentPolicyResult:
    active_resolver = resolver or SkillPackageResolver()
    augmented: list[str] = []
    for key in skill_keys:
        if key and key not in augmented:
            augmented.append(key)
    remove_tool_keys: list[str] = []
    matched_policy_keys: list[str] = []
    mutation_denied_by_user = False

    for skill_key in list(augmented):
        package = active_resolver.resolve(skill_key)
        policies = getattr(package, "intent_policies", None) or [] if package else []
        for policy in policies:
            if not _intent_policy_matches(
                policy,
                user_text=user_text,
                module=module,
                selected_skill_keys=augmented,
            ):
                continue
            policy_key = str(policy.get("key") or "").strip()
            if policy_key and policy_key not in matched_policy_keys:
                matched_policy_keys.append(policy_key)
            for key in _policy_list(policy, "remove_tool_keys"):
                if key not in remove_tool_keys:
                    remove_tool_keys.append(key)
            if policy.get("mutation_denied_by_user") is True:
                mutation_denied_by_user = True

    return IntentPolicyResult(
        skill_keys=augmented,
        remove_tool_keys=remove_tool_keys,
        matched_policy_keys=matched_policy_keys,
        mutation_denied_by_user=mutation_denied_by_user,
    )


def _intent_policy_matches(
    policy: dict[str, Any],
    *,
    user_text: str,
    module: str | None,
    selected_skill_keys: list[str],
) -> bool:
    normalized_text = str(user_text or "").strip().lower()
    module_key = str(module or "").strip().lower()
    selected = {str(key or "").strip().lower() for key in selected_skill_keys if key}

    if _policy_list(policy, "module_any") and module_key not in _lower_set(
        _policy_list(policy, "module_any")
    ):
        return False
    if _policy_list(policy, "selected_skill_any") and not selected.intersection(
        _lower_set(_policy_list(policy, "selected_skill_any"))
    ):
        return False
    if _policy_list(policy, "require_any") and not _contains_any(
        normalized_text, _policy_list(policy, "require_any")
    ):
        return False
    if _policy_list(policy, "when_any") and not _contains_non_negated_any(
        normalized_text, _policy_list(policy, "when_any")
    ):
        return False
    if _policy_list(policy, "unless_any") and _contains_non_negated_any(
        normalized_text, _policy_list(policy, "unless_any")
    ):
        return False
    return True


_INTENT_NEGATION_PREFIX = re.compile(
    r"(?:不要|不能|不可|不应|不该|不是|并非|并不|并未|别|不只|不仅|无需|无须|禁止)\s*$"
)

# 工作区附件落盘：≥ 该阈值优先硬链接（O(1)、不占额外空间），小于它走真实拷贝，
# 这样既不会再为几百 MB/GB 的附件做全量复制，也不让 Agent 改写小文件时动到源文件。
ATTACHMENT_HARDLINK_MIN_BYTES = 16 * 1024 * 1024


logger = get_logger(__name__)


def _file_sha256(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()
_SELF_NEGATING_INTENT_MARKERS = (
    "不",
    "别",
    "无需",
    "无须",
    "禁止",
)


def _contains_non_negated_any(text: str, markers: list[str]) -> bool:
    """Match an intent phrase without reversing a preceding negation.

    Intent policies use short natural-language markers.  A raw substring match
    treats ``不要只检查`` as if the user had requested ``只检查`` and can revoke
    every mutating Tool even when the same request asks the Agent to save
    corrections.  Markers that are themselves negative (for example
    ``不保存``) remain explicit and continue to match.
    """

    normalized_text = str(text or "").lower()
    for raw_marker in markers:
        marker = str(raw_marker or "").strip().lower()
        if not marker:
            continue
        start = 0
        while True:
            index = normalized_text.find(marker, start)
            if index < 0:
                break
            if marker.startswith(_SELF_NEGATING_INTENT_MARKERS):
                return True
            prefix = normalized_text[max(0, index - 8) : index]
            if not _INTENT_NEGATION_PREFIX.search(prefix):
                return True
            start = index + len(marker)
    return False


def _filter_tool_keys_for_user_intent(
    tool_keys: list[str],
    *,
    user_text: str,
    skill_keys: list[str],
    module: str | None = None,
    resolver: SkillPackageResolver | None = None,
) -> tuple[list[str], list[str]]:
    policy_result = _apply_intent_policies(
        skill_keys,
        user_text=user_text,
        module=module,
        resolver=resolver,
    )
    blocked_tool_keys = set(policy_result.remove_tool_keys)
    if not blocked_tool_keys:
        return list(tool_keys), []
    filtered: list[str] = []
    removed: list[str] = []
    for key in tool_keys:
        if key in blocked_tool_keys:
            removed.append(key)
            continue
        filtered.append(key)
    return filtered, removed


ONTOLOGY_MODELING_WRITE_TOOLS = {
    "write_ontology",
    "assign_entities_to_domains",
    "save_ontology_knowledge_references",
    "save_ontology_question_references",
    "persist_ontology_modeling_report",
    "commit_ontology_change_set",
    "commit_ontology_modeling_plan",
}


def _contains_any(text: str, markers: list[str]) -> bool:
    return any(
        str(marker or "").strip().lower() in text
        for marker in markers
        if str(marker or "").strip()
    )


def _lower_set(values: list[str]) -> set[str]:
    return {
        str(value or "").strip().lower() for value in values if str(value or "").strip()
    }


def _policy_list(policy: dict[str, Any], key: str) -> list[str]:
    value = policy.get(key)
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


class HarnessContextAssembler:
    def __init__(
        self,
        db: Any,
        *,
        skill_package_resolver: SkillPackageResolver | None = None,
        skill_guidance_retriever: SkillGuidanceRetriever | None = None,
        asset_registry: AssetRegistry | None = None,
    ):
        self.db = db
        self.skill_package_resolver = skill_package_resolver or SkillPackageResolver()
        self.asset_registry = asset_registry or AssetRegistry(
            skill_resolver=self.skill_package_resolver
        )
        if skill_guidance_retriever is not None:
            self.skill_guidance_retriever = skill_guidance_retriever
        else:
            embedder = None
            llm_reranker = ConfiguredLLMSkillReranker(db=db)
            if os.getenv("AI_RUNTIME_DEEP_SKILL_RETRIEVAL", "").strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }:
                try:
                    from services.memory.embedder import RemoteConfiguredEmbedder

                    embedder = RemoteConfiguredEmbedder(allow_placeholder=False)
                except Exception:
                    embedder = None
            self.skill_guidance_retriever = SkillGuidanceRetriever(
                resolver=self.skill_package_resolver,
                embedder=embedder,
                llm_reranker=llm_reranker,
            )

    async def assemble(self, entry: EntryEvent) -> HarnessSessionContext:
        def timed_sync(stage: str, operation):
            started_at = time.perf_counter()
            value = operation()
            logger.info(
                "[HarnessPerf] context.%s_ms conversation=%s ms=%.1f",
                stage,
                entry.conversation_id,
                (time.perf_counter() - started_at) * 1000,
            )
            return value

        async def timed_async(stage: str, operation):
            started_at = time.perf_counter()
            value = await operation
            logger.info(
                "[HarnessPerf] context.%s_ms conversation=%s ms=%.1f",
                stage,
                entry.conversation_id,
                (time.perf_counter() - started_at) * 1000,
            )
            return value

        asset_snapshot = self.asset_registry.snapshot_for_run(entry.project_id)
        run_skill_resolver = asset_snapshot.skill_resolver()
        conversation = await timed_async(
            "load_conversation", self._load_conversation(entry.conversation_id)
        )
        profile = await timed_async(
            "resolve_profile", self._resolve_agent_profile(entry, conversation)
        )
        conversation_pack = await timed_async(
            "conversation_pack", self._build_conversation_pack(conversation)
        )
        page_context_pack = await timed_async(
            "page_context_pack", self._build_page_context_pack(conversation, entry)
        )
        skill_pack = await timed_async(
            "skill_pack",
            self._build_skill_pack(
                entry,
                profile,
                conversation_pack=conversation_pack,
                resolver=run_skill_resolver,
                prompt_snapshot=asset_snapshot.prompt_snapshot,
            ),
        )
        skill_pack = self._apply_agent_skill_scope(skill_pack, profile)
        skill_pack["asset_snapshot_revision"] = asset_snapshot.revision
        skill_pack["skill_snapshot_revision"] = asset_snapshot.skill_revision
        connector_context = await timed_async(
            "connector_context",
            self._connector_capability_context(
                entry,
                page_context_pack=page_context_pack,
            ),
        )
        authorization_pack = timed_sync(
            "authorization_pack",
            lambda: self._build_authorization_pack(
                entry,
                conversation,
                skill_pack=skill_pack,
            ),
        )
        tool_authorization = await timed_async(
            "tool_authorization",
            self._resolve_entry_tool_authorization(entry, conversation),
        )
        tool_pack = timed_sync(
            "tool_pack",
            lambda: self._build_tool_pack(
                entry,
                profile,
                skill_pack,
                connector_context=connector_context,
                resolver=run_skill_resolver,
                authorization_pack=authorization_pack,
                **tool_authorization,
            ),
        )
        runtime_quality_policy = compile_runtime_quality_policy(
            entry=entry,
            skill_pack=skill_pack,
            tool_pack=tool_pack,
        )
        skill_pack["runtime_quality_policy"] = runtime_quality_policy
        quality_policy = dict(skill_pack.get("quality_policy") or {})
        quality_policy.update(
            {
                "mode": runtime_quality_policy["activation"]["mode"],
                "triggered": runtime_quality_policy["activation"]["triggered"],
                "trigger_reasons": list(
                    runtime_quality_policy["activation"]["trigger_reasons"]
                ),
                "policy_hash": runtime_quality_policy["policy_hash"],
            }
        )
        skill_pack["quality_policy"] = quality_policy
        prompt_pack = timed_sync(
            "prompt_pack",
            lambda: self._build_prompt_pack(
                entry,
                profile,
                skill_pack,
                asset_snapshot=asset_snapshot,
            ),
        )
        file_pack = await timed_async(
            "file_pack", self._build_file_pack(conversation, entry)
        )
        artifact_pack = await timed_async(
            "artifact_pack", self._build_artifact_pack(entry)
        )
        workspace_pack = await timed_async(
            "workspace_pack", self._build_workspace_pack(entry)
        )
        rule_pack = timed_sync(
            "rule_pack", lambda: self._build_rule_pack(entry, skill_pack)
        )
        memory_pack = await timed_async(
            "memory_pack",
            self._build_memory_pack(entry, conversation_pack, skill_pack),
        )
        goal_pack = await timed_async(
            "goal_pack", self._build_goal_pack(entry)
        )
        context_summary = timed_sync(
            "context_summary",
            lambda: self._build_context_summary(
                entry,
                page_context_pack,
                conversation_pack=conversation_pack,
                file_pack=file_pack,
                artifact_pack=artifact_pack,
                workspace_pack=workspace_pack,
                skill_pack=skill_pack,
                tool_pack=tool_pack,
                rule_pack=rule_pack,
                memory_pack=memory_pack,
            ),
        )
        context_summary["asset_snapshot"] = asset_snapshot.audit_record()
        checkpoint_thread_id = self._checkpoint_thread_id(entry, conversation=conversation)
        runtime_options = (
            entry.runtime_options if isinstance(entry.runtime_options, dict) else {}
        )
        checkpoint_ns = str(
            runtime_options.get("checkpoint_ns")
            or f"{profile.profile_key}:harness_unified_v2"
        ).strip()
        langgraph_config = {
            "configurable": {
                "thread_id": checkpoint_thread_id,
                "checkpoint_ns": checkpoint_ns,
            }
        }

        snapshot = ExecutionContextSnapshot(
            execution_context_id=f"exec_ctx_{uuid4().hex[:12]}",
            conversation_id=entry.conversation_id,
            runtime_id=entry.entry_id,
            runtime_type=entry.action or profile.profile_key,
            execution_status="assembled",
            prompt_pack=prompt_pack,
            memory_pack=memory_pack,
            rule_pack=rule_pack,
            skill_pack=self._snapshot_skill_pack(skill_pack),
            tool_pack=self._snapshot_tool_pack(tool_pack),
            policy_pack={"authorization": authorization_pack},
            context_summary=context_summary,
        )
        self.db.add(snapshot)
        await timed_async("snapshot_commit", self.db.commit())
        await timed_async("snapshot_refresh", self.db.refresh(snapshot))

        return HarnessSessionContext(
            entry=entry,
            session_id=entry.conversation_id,
            turn_id=entry.entry_id,
            project_id=entry.project_id or getattr(conversation, "project_id", None),
            user_id=entry.user_id or getattr(conversation, "owner_user_id", None),
            module=entry.module,
            stage=entry.stage,
            agent_profile=profile,
            conversation_pack=conversation_pack,
            page_context_pack=page_context_pack,
            file_pack=file_pack,
            workspace_pack=workspace_pack,
            artifact_pack=artifact_pack,
            skill_pack=skill_pack,
            tool_pack=tool_pack,
            rule_pack=rule_pack,
            memory_pack=memory_pack,
            goal_pack=goal_pack,
            authorization_pack=authorization_pack,
            prompt_pack=prompt_pack,
            langgraph_config=langgraph_config,
            execution_snapshot_id=snapshot.id,
        )

    @staticmethod
    def _build_authorization_pack(
        entry: EntryEvent,
        conversation: ConversationSession | None,
        *,
        skill_pack: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        structured = (
            entry.structured_input if isinstance(entry.structured_input, dict) else {}
        )
        intent_policy = (
            skill_pack.get("intent_policy")
            if isinstance(skill_pack, dict)
            and isinstance(skill_pack.get("intent_policy"), dict)
            else {}
        )
        envelope = structured.get("authorization_envelope")
        if isinstance(envelope, dict):
            scopes = (
                envelope.get("allowed_memory_scopes")
                or envelope.get("memory_scopes")
                or []
            )
        else:
            scopes = (
                structured.get("allowed_memory_scopes")
                or structured.get("memory_scopes")
                or []
            )
        if isinstance(scopes, str):
            scopes = [scopes]
        if not isinstance(scopes, list) or not scopes:
            scopes = ["session"]
            if entry.user_id or getattr(conversation, "owner_user_id", None):
                scopes.append("user")
            if entry.project_id or getattr(conversation, "project_id", None):
                scopes.append("project")
        normalized_scopes: list[str] = []
        for scope in scopes:
            value = str(scope or "").strip()
            if value and value not in normalized_scopes:
                normalized_scopes.append(value)
        return {
            "allowed_memory_scopes": normalized_scopes,
            "allowed_memory_domains": list(
                structured.get("allowed_memory_domains") or []
            ),
            "mutation_denied_by_user": bool(
                structured.get("mutation_denied_by_user")
                or structured.get("mutationDeniedByUser")
                or intent_policy.get("mutation_denied_by_user") is True
            ),
        }

    async def _load_conversation(
        self, conversation_id: str
    ) -> ConversationSession | None:
        result = await self.db.execute(
            select(ConversationSession).where(
                ConversationSession.conversation_id == conversation_id
            )
        )
        return result.scalar_one_or_none()

    async def _resolve_entry_is_superuser(
        self,
        entry: EntryEvent,
        conversation: ConversationSession | None,
    ) -> bool:
        """Resolve the entry user's superuser flag for tool-pool gating.

        ``_build_tool_pack`` must not hardcode ``is_superuser=False``：否则
        risk_level=high 的原生工具（如 commit_api_source_draft）对超管也被
        从原生注入池剔除，模型自路由时只能经 invoke_tool 调用，而挂起型工具
        又禁止经 invoke_tool 转发 → 提交步骤彻底无法完成。
        """
        authorization = await self._resolve_entry_tool_authorization(entry, conversation)
        return bool(authorization.get("is_superuser"))

    async def _resolve_entry_tool_authorization(
        self,
        entry: EntryEvent,
        conversation: ConversationSession | None,
    ) -> dict[str, object]:
        """Resolve the owner and active project RBAC sets for tool gating."""
        return await resolve_harness_tool_authorization(
            self.db,
            user_id=entry.user_id or getattr(conversation, "owner_user_id", None),
            project_id=entry.project_id or getattr(conversation, "project_id", None),
        )

    async def _resolve_agent_profile(self, entry: EntryEvent, conversation: Any) -> Any:
        """解析本次运行的 Agent 装配（会话绑定优先；未知/未绑定回落默认线）。

        用户自建 Agent 的已发布版本快照由 `agent_registry.resolve_conversation_agent`
        解析；镜像表不可用（迁移未跑/测试环境）时回落代码内置线，保证"开不了聊"不会发生。
        """

        agent_key = getattr(conversation, "agent_key", None)
        try:
            from services.ai_runtime.agent_registry import resolve_conversation_agent
        except Exception:  # noqa: BLE001 - 旧部署/单测环境可能没有 agent_registry
            return resolve_agent_profile(entry, agent_key=agent_key)
        try:
            resolved = await resolve_conversation_agent(self.db, conversation)
        except Exception:  # noqa: BLE001 - 镜像/CK 不可用不能阻断会话
            resolved = None
        profile = getattr(resolved, "profile", None) if resolved is not None else None
        if profile is not None:
            return profile
        return resolve_agent_profile(entry, agent_key=agent_key)

    async def _build_conversation_pack(
        self, conversation: ConversationSession | None
    ) -> dict[str, Any]:
        if conversation is None:
            return {"messages": []}

        result = await self.db.execute(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_pk_id == conversation.id)
            .order_by(
                ConversationMessage.created_at.desc(), ConversationMessage.id.desc()
            )
            .limit(20)
        )
        messages = [
            {"role": msg.role, "content": msg.content, "message_id": msg.message_id}
            for msg in reversed(result.scalars().all())
        ]
        execution_result = await self.db.execute(
            select(ExecutionContextSnapshot)
            .where(
                ExecutionContextSnapshot.conversation_id
                == conversation.conversation_id
            )
            .order_by(
                ExecutionContextSnapshot.created_at.desc(),
                ExecutionContextSnapshot.id.desc(),
            )
            .limit(1)
        )
        latest_execution = execution_result.scalars().first()
        latest_skill_pack = (
            latest_execution.skill_pack
            if latest_execution is not None
            and isinstance(latest_execution.skill_pack, dict)
            else {}
        )
        latest_tool_pack = (
            latest_execution.tool_pack
            if latest_execution is not None
            and isinstance(latest_execution.tool_pack, dict)
            else {}
        )
        return {
            "conversation_id": conversation.conversation_id,
            "module": conversation.module,
            "stage": conversation.stage,
            "current_summary": _safe_conversation_summary(
                getattr(conversation, "current_summary", None)
            ),
            "message_count": len(messages),
            "messages": messages,
            "latest_execution": (
                {
                    "execution_snapshot_id": latest_execution.id,
                    "execution_status": latest_execution.execution_status,
                    "runtime_id": latest_execution.runtime_id,
                    "primary_skill_key": latest_skill_pack.get(
                        "primary_skill_key"
                    ),
                    "active_skill_keys": list(
                        latest_skill_pack.get("active_skill_keys") or []
                    ),
                    "initial_tool_keys": list(
                        latest_tool_pack.get("initial_tool_keys") or []
                    ),
                    "registered_tool_keys": list(
                        latest_tool_pack.get("registered_tool_keys") or []
                    ),
                }
                if latest_execution is not None
                else None
            ),
        }

    async def _build_page_context_pack(
        self,
        conversation: ConversationSession | None,
        entry: EntryEvent,
    ) -> dict[str, Any]:
        merged = dict(entry.page_context or {})
        if conversation is not None:
            result = await self.db.execute(
                select(ConversationContextItem)
                .where(
                    ConversationContextItem.conversation_pk_id == conversation.id,
                    ConversationContextItem.item_type == "page_context",
                    ConversationContextItem.is_active == True,
                )
                .order_by(ConversationContextItem.created_at.desc())
                .limit(1)
            )
            item = result.scalars().first()
            if item and isinstance(item.normalized_content, dict):
                merged = {**item.normalized_content, **merged}

        # Never trust a live-state summary supplied by the page or retained from a prior turn.
        merged.pop("verified_ontology_working_copy", None)
        project_id = entry.project_id or getattr(conversation, "project_id", None)
        if project_id is not None:
            result = await self.db.execute(
                select(Project).where(Project.id == project_id)
            )
            project = result.scalar_one_or_none()
            if project is not None:
                project_identity = {
                    "id": project.id,
                    "name": project.name,
                    "description": project.description,
                    "status": project.status,
                }
                merged.update(
                    {
                        "project_id": project.id,
                        "project_name": project.name,
                        "project": project_identity,
                    }
                )
                page = entry.page_context or merged
                runtime = page.get("runtimeSummary") or page.get("runtime_summary") or {}
                structured = entry.structured_input or {}
                ontology_id = _coerce_int(structured.get("ontology_id") or page.get("ontology_id") or
                                          (runtime.get("ontology_id") if isinstance(runtime, dict) else None))
                if ontology_id and ontology_id > 0:
                    from services.ontology_working_copy import working_copy_context
                    facts = await working_copy_context(self.db, project.id, ontology_id)
                    if facts:
                        merged["verified_ontology_working_copy"] = facts
        return merged

    async def _build_skill_pack(
        self,
        entry: EntryEvent,
        profile,
        *,
        conversation_pack: dict[str, Any] | None = None,
        resolver: SkillPackageResolver | None = None,
        prompt_snapshot: PromptAssetSnapshot | None = None,
    ) -> dict[str, Any]:
        resolver = resolver or self.skill_package_resolver.for_project(
            entry.project_id, entry.user_id,
        )
        retriever = self.skill_guidance_retriever
        if resolver is not self.skill_package_resolver:
            llm_reranker = getattr(self.skill_guidance_retriever, "llm_reranker", None)
            pin_prompt = getattr(llm_reranker, "with_system_prompt", None)
            if prompt_snapshot is not None and callable(pin_prompt):
                from services.ai_runtime.prompt_composer import HarnessPromptComposer

                llm_reranker = pin_prompt(
                    HarnessPromptComposer(
                        snapshot=prompt_snapshot
                    ).skill_reranker_system_prompt()
                )
            retriever = SkillGuidanceRetriever(
                resolver=resolver,
                embedder=getattr(self.skill_guidance_retriever, "embedder", None),
                llm_reranker=llm_reranker,
            )
        skill_keys: list[str] = []
        selected = await retriever.aretrieve(
            entry,
            limit=8,
            min_score=8.0,
            allow_llm_rerank=self._allow_llm_skill_rerank(entry),
        )
        selected_keys = self._scope_selected_skill_keys(entry, selected)
        action = str(
            entry.action or (entry.structured_input or {}).get("action") or ""
        ).strip()
        evidence_primary_skill_key = self._entry_evidence_primary_skill_key(
            entry,
            selected_skill_keys=selected_keys,
        )
        if not action and evidence_primary_skill_key is None:
            return self._build_agent_self_routing_skill_pack(
                entry,
                profile,
                resolver=resolver,
                guidance_candidates=selected,
                conversation_pack=conversation_pack,
            )
        for key in [*selected_keys, *profile.skill_keys]:
            if key and key not in skill_keys:
                skill_keys.append(key)
        intent_policy_result = _apply_intent_policies(
            skill_keys,
            user_text=self._intent_policy_text(
                entry, conversation_pack=conversation_pack
            ),
            module=entry.module,
            resolver=resolver,
        )
        skill_keys = intent_policy_result.skill_keys
        skill_keys = self._expand_skill_keys_with_dependencies(skill_keys, resolver)
        expanded_policy_result = _apply_intent_policies(
            skill_keys,
            user_text=self._intent_policy_text(
                entry, conversation_pack=conversation_pack
            ),
            module=entry.module,
            resolver=resolver,
        )
        skill_keys = self._expand_skill_keys_with_dependencies(
            expanded_policy_result.skill_keys, resolver
        )
        intent_policy_result = IntentPolicyResult(
            skill_keys=skill_keys,
            remove_tool_keys=self._unique_flat(
                [
                    intent_policy_result.remove_tool_keys,
                    expanded_policy_result.remove_tool_keys,
                ]
            ),
            matched_policy_keys=self._unique_flat(
                [
                    intent_policy_result.matched_policy_keys,
                    expanded_policy_result.matched_policy_keys,
                ]
            ),
            mutation_denied_by_user=(
                intent_policy_result.mutation_denied_by_user
                or expanded_policy_result.mutation_denied_by_user
            ),
        )
        action_primary_skill_key = self._entry_action_primary_skill_key(
            entry,
            skill_keys=skill_keys,
            resolver=resolver,
        )
        resolved_primary_skill_key = (
            action_primary_skill_key or evidence_primary_skill_key
        )
        phase_skill_keys: list[str] = []
        if (
            resolved_primary_skill_key == "mapping_rule_design"
            and action
            in {
                "generate_mapping_rules",
                "generate_mapping_rule_canvas",
                "optimize_mapping_rule_canvas",
                "bulk_generate_mapping_rules",
            }
            and resolver.resolve("ontology_modeling") is not None
        ):
            phase_skill_keys.append("ontology_modeling")
            skill_keys = self._expand_skill_keys_with_dependencies(
                [*skill_keys, *phase_skill_keys], resolver
            )
        if resolved_primary_skill_key == "ontology_modeling":
            skill_keys = [
                key for key in skill_keys if key != "ontology_modeling_report"
            ]
        if resolved_primary_skill_key in skill_keys:
            skill_keys = [
                resolved_primary_skill_key,
                *[key for key in skill_keys if key != resolved_primary_skill_key],
            ]
            intent_policy_result = intent_policy_result._replace(skill_keys=skill_keys)
        packages = [
            package
            for package in (resolver.resolve(key) for key in skill_keys)
            if package is not None
        ]
        if not packages:
            return {
                "primary_skill_key": None,
                "selected_skill_keys": skill_keys,
                "skill_keys": skill_keys,
                "guidance_candidates": [candidate.__dict__ for candidate in selected],
                "profile_key": profile.profile_key,
                "skill_sources": [
                    self._load_skill_source(key, resolver=resolver)
                    for key in skill_keys[:3]
                ],
                "skill_source": self._load_skill_source(
                    skill_keys[0] if skill_keys else None, resolver=resolver
                ),
                "recommended_tool_keys": [],
                "tool_policy": {},
                "primary_tool_policy": {},
                "output_contract": {},
                "response_format": {},
                "rubric": "",
                "rubric_criteria": [],
                "active_supporting_skill_keys": [],
                "deepagents_memory_sources": [],
                "memory_profiles": [],
                "permissions": [],
                "subagents": [],
                "business_refresh_events": [],
                "artifact_types": [],
                "prompt_refs": [],
                "rule_refs": [],
                "intent_policy": {
                    "matched_policy_keys": intent_policy_result.matched_policy_keys,
                    "removed_tool_keys": intent_policy_result.remove_tool_keys,
                    "mutation_denied_by_user": intent_policy_result.mutation_denied_by_user,
                },
            }
        merged_tool_policy = self._merge_tool_policy(packages)
        entry_tool_policy = self._entry_tool_policy(entry, packages, merged_tool_policy)
        entry_tool_policy_active = self._entry_tool_policy_active(entry, packages)
        primary_skill_key = packages[0].skill_key if packages else None
        primary_package_policy = getattr(packages[0], "tool_policy", None) or {}
        selected_primary_policy = (
            entry_tool_policy if entry_tool_policy_active else primary_package_policy
        )
        primary_formal_contract_active = not (
            entry_tool_policy_active
            and not _policy_list(selected_primary_policy, "commit")
        )
        primary_tool_policy = {
            str(layer): self._unique_flat([keys])
            for layer, keys in selected_primary_policy.items()
            if keys
        }

        active_supporting_skill_keys = self._active_supporting_skill_keys(
            entry,
            packages,
            primary_skill_key=primary_skill_key,
            matched_policy_keys=intent_policy_result.matched_policy_keys,
        )
        executable_supporting_skill_keys = list(
            dict.fromkeys([*active_supporting_skill_keys, *phase_skill_keys])
        )
        active_skill_keys = [primary_skill_key] if primary_skill_key else []
        if is_datasource_ingestion_task(
            action=action,
            structured_input=entry.structured_input,
        ):
            active_skill_keys.extend(active_supporting_skill_keys)
        active_skill_keys = list(dict.fromkeys(active_skill_keys))
        if executable_supporting_skill_keys:
            for package in packages[1:]:
                if package.skill_key not in executable_supporting_skill_keys:
                    continue
                support_policy = getattr(package, "tool_policy", None) or {}
                for layer, keys in support_policy.items():
                    primary_tool_policy.setdefault(str(layer), [])
                    for key in keys or []:
                        value = str(key or "").strip()
                        if value and value not in primary_tool_policy[str(layer)]:
                            primary_tool_policy[str(layer)].append(value)
        skill_tool_keys: dict[str, list[str]] = {}
        skill_contracts: dict[str, dict[str, Any]] = {}
        for package in packages:
            package_key = str(package.skill_key or "").strip()
            standard_name = str(package.standard_name or package_key).strip()
            refs = [
                str(tool_key).strip()
                for tool_key in package.recommended_tool_keys
                if str(tool_key).strip()
            ]
            contract = package.model_dump(exclude={"body_excerpt", "search_text"})
            if (
                package_key == primary_skill_key
                and not primary_formal_contract_active
            ):
                # A page action can deliberately open a read-only or draft-only
                # capability. Do not let reading its Skill reactivate the
                # package-wide formal output contract.
                contract.update(
                    {
                        "tool_policy": dict(selected_primary_policy),
                        "output_contract": {},
                        "response_format": {},
                    }
                )
            for alias in {package_key, standard_name}:
                normalized_alias = alias.lower().replace("_", "-")
                skill_tool_keys[normalized_alias] = refs
                skill_contracts[normalized_alias] = dict(contract)
        return {
            "primary_skill_key": primary_skill_key,
            "selected_skill_keys": skill_keys,
            "skill_keys": skill_keys,
            "guidance_candidates": [candidate.__dict__ for candidate in selected],
            "profile_key": profile.profile_key,
            "skill_sources": [
                self._load_skill_source(package.skill_key, resolver=resolver)
                for package in packages
            ],
            "skill_source": self._load_skill_source(
                packages[0].skill_key, resolver=resolver
            ),
            "recommended_tool_keys": self._unique_flat(primary_tool_policy.values()),
            "tool_policy": entry_tool_policy,
            "primary_tool_policy": primary_tool_policy,
            "default_tool_policy": merged_tool_policy,
            "entry_tool_policy_active": entry_tool_policy_active,
            "output_contract": (
                self._primary_output_contract(packages)
                if primary_formal_contract_active
                else {}
            ),
            "output_contracts": (
                self._indexed_output_contracts(packages)
                if primary_formal_contract_active
                else {}
            ),
            "output_contract_tool_contracts": (
                self._output_contract_tool_contracts(packages)
                if primary_formal_contract_active
                else []
            ),
            "response_format": (
                self._primary_response_format(packages)
                if primary_formal_contract_active
                else {}
            ),
            "rubric": self._merge_rubric(packages),
            "rubric_criteria": self._unique_flat(
                package.rubric_criteria for package in packages
            ),
            "rubric_max_iterations": self._primary_rubric_iterations(packages),
            "quality_policy": self._quality_policy(packages),
            "active_supporting_skill_keys": active_supporting_skill_keys,
            "active_skill_keys": active_skill_keys,
            "phase_skill_keys": phase_skill_keys,
            "skill_tool_keys": skill_tool_keys,
            "skill_contracts": skill_contracts,
            "deepagents_memory_sources": self._unique_flat(
                package.deepagents_memory_sources for package in packages
            ),
            "memory_profiles": self._unique_flat(
                package.memory_profiles for package in packages
            ),
            "permissions": self._unique_raw_flat(
                package.permissions for package in packages
            ),
            "subagents": self._subagents_for_primary_skill(
                packages,
                primary_skill_key=primary_skill_key,
            ),
            "business_refresh_events": self._unique_flat(
                package.business_refresh_events for package in packages
            ),
            "artifact_types": self._unique_flat(
                package.artifact_types for package in packages
            ),
            "prompt_refs": self._unique_flat(
                package.prompt_refs for package in packages
            ),
            "rule_refs": self._unique_flat(package.rule_refs for package in packages),
            "intent_policy": {
                "matched_policy_keys": intent_policy_result.matched_policy_keys,
                "removed_tool_keys": intent_policy_result.remove_tool_keys,
                "mutation_denied_by_user": intent_policy_result.mutation_denied_by_user,
            },
            "packages": [package.model_pack() for package in packages],
            # 全量 Skill 目录（对齐 DSH catalog）：明确路由也注入，让模型每轮
            # 能看到可用 Skill 目录 + 自主加载，不依赖「按 entry 路由」决定。
            "skill_catalog": self._build_skill_catalog(resolver),
        }

    @staticmethod
    def _allow_llm_skill_rerank(entry: EntryEvent) -> bool:
        setting = os.getenv("AI_RUNTIME_DEEP_SKILL_LLM_RERANK", "").strip().lower()
        if setting:
            return setting not in {"0", "false", "no", "off"}
        action = str(
            entry.action or (entry.structured_input or {}).get("action") or ""
        ).strip()
        return bool(
            action
            or HarnessContextAssembler._has_unregistered_tabular_attachment(entry)
        )

    @staticmethod
    def _apply_agent_skill_scope(
        skill_pack: dict[str, Any],
        profile: Any,
    ) -> dict[str, Any]:
        """按 Agent 声明收窄 Skill 面（只减不增；默认线全量时原样返回）。

        收窄范围：Skill 目录、skill_keys、主/建议 Skill、支撑 Skill、Skill 契约与
        skill_tool_keys。工具面的收窄由 `_build_tool_pack` 单独做（两者求交即生效能力）。
        """

        if not isinstance(skill_pack, dict):
            return skill_pack
        catalog = skill_pack.get("skill_catalog")
        catalog = catalog if isinstance(catalog, list) else []
        catalog_keys: list[str] = []
        for entry in catalog:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("skill_key") or entry.get("name") or "").strip()
            if key:
                catalog_keys.append(key)
        all_keys = list(
            dict.fromkeys(
                [
                    *catalog_keys,
                    *[
                        str(key).strip()
                        for key in (skill_pack.get("skill_keys") or [])
                        if str(key or "").strip()
                    ],
                    *[
                        str(key).strip()
                        for key in (skill_pack.get("selected_skill_keys") or [])
                        if str(key or "").strip()
                    ],
                    *[
                        str(key).strip()
                        for key in (skill_pack.get("available_skill_keys") or [])
                        if str(key or "").strip()
                    ],
                ]
            )
        )
        allowed = set(narrow_skill_keys_for_agent(all_keys, profile))
        if set(all_keys) <= allowed:
            return skill_pack
        scoped = dict(skill_pack)

        def _keep(keys: Any) -> list[str]:
            return [
                key
                for key in (str(item).strip() for item in (keys or []))
                if key and key in allowed
            ]

        scoped["skill_catalog"] = [
            entry
            for entry in catalog
            if isinstance(entry, dict)
            and str(entry.get("skill_key") or entry.get("name") or "").strip() in allowed
        ]
        for field in (
            "skill_keys",
            "selected_skill_keys",
            "available_skill_keys",
            "active_supporting_skill_keys",
            "active_skill_keys",
            "phase_skill_keys",
        ):
            if field in scoped:
                scoped[field] = _keep(scoped.get(field))
        primary = str(scoped.get("primary_skill_key") or "").strip()
        if primary and primary not in allowed:
            scoped["primary_skill_key"] = None
            scoped["skill_source"] = {}
            scoped["skill_sources"] = []
            scoped["primary_tool_policy"] = {}
            scoped["output_contract"] = {}
            scoped["output_contracts"] = {}
            scoped["response_format"] = {}
            scoped["rubric"] = ""
            scoped["rubric_criteria"] = []
        recommended = str(scoped.get("recommended_skill_key") or "").strip()
        if recommended and recommended not in allowed:
            scoped["recommended_skill_key"] = None
        if isinstance(scoped.get("skill_tool_keys"), dict):
            scoped["skill_tool_keys"] = {
                key: value
                for key, value in scoped["skill_tool_keys"].items()
                if key in allowed or key.replace("_", "-") in allowed or key.replace("-", "_") in allowed
            }
        if isinstance(scoped.get("skill_contracts"), dict):
            scoped["skill_contracts"] = {
                key: value
                for key, value in scoped["skill_contracts"].items()
                if key in allowed or key.replace("_", "-") in allowed
            }
        scoped["agent_removed_skill_keys"] = [
            key for key in all_keys if key not in allowed
        ]
        return scoped

    @staticmethod
    def _build_skill_catalog(resolver: Any) -> list[dict[str, Any]]:
        """组装全量已发布 Skill 目录（对齐 DSH catalog：name/description/when_to_use）。

        明确路由与 self-routing 两条路径共用，注入 system prompt 让模型每轮
        都能看到「有哪些 Skill 可用」并自主加载，而不是由意图路由预先决定。
        """
        catalog: list[dict[str, Any]] = []
        seen: set[str] = set()
        for package in resolver.list_packages():
            key = str(package.skill_key or "").strip()
            if not key or key in seen:
                continue
            seen.add(key)
            catalog.append({
                "skill_key": key,
                "name": package.name,
                "display_name": package.display_name,
                "standard_name": package.standard_name,
                "description": package.description,
                "when_to_use": list(package.when_to_use),
                "not_when_to_use": list(package.not_when_to_use),
                "module": package.module,
                "stage": package.stage,
                "source_scope": package.source_scope,
                "path": package.path,
            })
        return catalog

    def _build_agent_self_routing_skill_pack(
        self,
        entry: EntryEvent,
        profile,
        *,
        resolver: SkillPackageResolver,
        guidance_candidates: list[Any],
        conversation_pack: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Expose the published Skill catalog without choosing a business Skill.

        The main DeepAgents model receives Skill metadata through native
        ``SkillsMiddleware`` and reads the selected ``SKILL.md`` progressively.
        This assembly step only applies project visibility and creates the
        audit/catalog data needed by the runtime middleware.
        """
        packages = resolver.list_packages()
        skill_keys: list[str] = []
        skill_tool_keys: dict[str, list[str]] = {}
        skill_contracts: dict[str, dict[str, Any]] = {}
        catalog: list[dict[str, Any]] = self._build_skill_catalog(resolver)
        # 自路由模式下主 Agent 不预选业务 Skill，但仍把「所有已发布 Skill 引用的
        # 工具」合并成推荐集：让治本工具（manage_source_data / configure_quality_identity
        # 等）在工具目录和原生工具里置顶，避免模型靠 query 关键词猜不到它们。
        all_recommended_tool_keys: list[str] = []
        merged_tool_policy: dict[str, list[str]] = {}
        for package in packages:
            key = str(package.skill_key or "").strip()
            if not key or key in skill_keys:
                continue
            skill_keys.append(key)
            refs = [
                str(tool_key).strip()
                for tool_key in package.recommended_tool_keys
                if str(tool_key).strip()
            ]
            skill_tool_keys[key] = refs
            skill_tool_keys[str(package.standard_name or key).strip()] = refs
            for tool_key in refs:
                if tool_key not in all_recommended_tool_keys:
                    all_recommended_tool_keys.append(tool_key)
            policy = getattr(package, "tool_policy", None)
            policy = policy if isinstance(policy, dict) else {}
            for layer, values in policy.items():
                if not isinstance(values, list):
                    continue
                merged_tool_policy.setdefault(str(layer), [])
                for value in values:
                    name = str(value or "").strip()
                    if name and name not in merged_tool_policy[str(layer)]:
                        merged_tool_policy[str(layer)].append(name)
            contract = package.model_dump(exclude={"body_excerpt", "search_text"})
            skill_contracts[key.strip().lower().replace("_", "-")] = contract
            skill_contracts[
                str(package.standard_name or key).strip().lower().replace("_", "-")
            ] = contract

        intent_policy_result = _apply_intent_policies(
            skill_keys,
            user_text=self._intent_policy_text(
                entry,
                conversation_pack=conversation_pack,
            ),
            module=entry.module,
            resolver=resolver,
        )
        # 用户不会精准说“用 ontology-modeling Skill”；项目工作台页面本身就是
        # 语义上下文。这里只给**页面建议**（不自动加载、不替模型选业务 Skill），
        # 让 catalog 里有一个明确的优先项，减少“继续建模”却完全不加载 Skill 的概率。
        page_skill_key = (
            "ontology_modeling"
            if entry.module == "project_workbench"
            and resolver.resolve("ontology_modeling") is not None
            else None
        )
        return {
            "agent_self_routing": True,
            "primary_skill_key": None,
            "recommended_skill_key": page_skill_key,
            "selected_skill_keys": [],
            "available_skill_keys": list(skill_keys),
            "skill_keys": list(skill_keys),
            "guidance_candidates": [
                candidate.__dict__ for candidate in guidance_candidates
            ],
            "profile_key": profile.profile_key,
            "skill_sources": [],
            "skill_source": {},
            "recommended_tool_keys": list(all_recommended_tool_keys),
            "tool_policy": dict(merged_tool_policy),
            "primary_tool_policy": dict(merged_tool_policy),
            "default_tool_policy": dict(merged_tool_policy),
            "entry_tool_policy_active": False,
            "output_contract": {},
            "output_contracts": {},
            "output_contract_tool_contracts": {},
            "response_format": {},
            "rubric": "",
            "rubric_criteria": [],
            "rubric_max_iterations": None,
            "quality_policy": {},
            "active_supporting_skill_keys": [],
            "active_skill_keys": [],
            "routing_preference_keys": [],
            "deepagents_memory_sources": [],
            "memory_profiles": [],
            "permissions": [],
            "subagents": HarnessContextAssembler._unique_subagents(packages),
            "business_refresh_events": [],
            "artifact_types": [],
            "prompt_refs": [],
            "rule_refs": [],
            "skill_tool_keys": skill_tool_keys,
            "skill_contracts": skill_contracts,
            "skill_catalog": catalog,
            "packages": catalog,
            "intent_policy": {
                "matched_policy_keys": intent_policy_result.matched_policy_keys,
                "removed_tool_keys": intent_policy_result.remove_tool_keys,
                "mutation_denied_by_user": intent_policy_result.mutation_denied_by_user,
            },
        }

    @staticmethod
    def _intent_policy_text(
        entry: EntryEvent, *, conversation_pack: dict[str, Any] | None = None
    ) -> str:
        texts: list[str] = []
        for value in (entry.user_input, entry.content):
            text = str(value or "").strip()
            if text and text not in texts:
                texts.append(text)
        structured = (
            entry.structured_input if isinstance(entry.structured_input, dict) else {}
        )
        for key in ("user_input", "content", "message", "query", "prompt"):
            text = str(structured.get(key) or "").strip()
            if text and text not in texts:
                texts.append(text)
        messages = (
            (conversation_pack or {}).get("messages")
            if isinstance(conversation_pack, dict)
            else []
        )
        for message in reversed(messages or []):
            if (
                not isinstance(message, dict)
                or str(message.get("role") or "").lower() != "user"
            ):
                continue
            text = str(message.get("content") or "").strip()
            if text and text not in texts:
                texts.append(text)
            break
        for text in HarnessContextAssembler._document_context_policy_texts(entry):
            if text and text not in texts:
                texts.append(text)
        return "\n".join(texts)

    @staticmethod
    def _document_context_policy_texts(entry: EntryEvent) -> list[str]:
        document_names: list[str] = []
        for item in HarnessContextAssembler._iter_policy_attachment_candidates(entry):
            if not isinstance(item, dict):
                continue
            name = str(
                item.get("file_name")
                or item.get("name")
                or item.get("filename")
                or item.get("display_name")
                or item.get("object_key")
                or ""
            ).strip()
            source_type = str(
                item.get("source_type") or item.get("type") or item.get("kind") or ""
            ).lower()
            if HarnessContextAssembler._looks_like_business_document(
                name, source_type=source_type
            ):
                document_names.append(name or source_type)
        if not document_names:
            return []
        unique_names = HarnessContextAssembler._unique_flat([document_names])
        preview = "、".join(unique_names[:8])
        if len(unique_names) > 8:
            preview = f"{preview} 等 {len(unique_names)} 个文件"
        return [f"本轮包含业务文档附件，可作为知识提取依据：{preview}"]

    @staticmethod
    def _iter_policy_attachment_candidates(entry: EntryEvent) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        structured = (
            entry.structured_input if isinstance(entry.structured_input, dict) else {}
        )
        page_context = (
            entry.page_context if isinstance(entry.page_context, dict) else {}
        )
        for value in (
            entry.attachments,
            structured.get("attachments"),
            structured.get("files"),
            structured.get("selected_files"),
            structured.get("selected_datasources"),
            structured.get("datasources"),
            page_context.get("attachments"),
            page_context.get("files"),
            page_context.get("selected_files"),
            page_context.get("selected_datasources"),
            page_context.get("datasources"),
        ):
            if isinstance(value, list):
                candidates.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                candidates.append(value)
        return candidates

    @staticmethod
    def _looks_like_business_document(name: str, *, source_type: str = "") -> bool:
        normalized_name = str(name or "").strip().lower()
        normalized_type = str(source_type or "").strip().lower()
        if normalized_type in {
            "document_source",
            "document",
            "knowledge_document",
            "doc",
        }:
            return True
        document_suffixes = (
            ".doc",
            ".docx",
            ".pdf",
            ".md",
            ".markdown",
            ".txt",
            ".rtf",
            ".html",
            ".htm",
        )
        return any(normalized_name.endswith(suffix) for suffix in document_suffixes)

    @staticmethod
    def _expand_skill_keys_with_dependencies(
        skill_keys: list[str], resolver: SkillPackageResolver
    ) -> list[str]:
        expanded: list[str] = []
        seen: set[str] = set()

        def add(key: str) -> None:
            normalized = str(key or "").strip()
            if not normalized or normalized in seen:
                return
            package = resolver.resolve(normalized)
            if package is None:
                return
            for dependency in package.dependencies:
                add(dependency)
            seen.add(normalized)
            expanded.append(normalized)

        for skill_key in skill_keys:
            add(skill_key)
        return expanded

    @staticmethod
    def _scope_selected_skill_keys(entry: EntryEvent, selected: list[Any]) -> list[str]:
        selected_keys = [item.skill_key for item in selected]
        action = str(
            entry.action or (entry.structured_input or {}).get("action") or ""
        ).strip()
        if not action:
            if (
                "ai_schema_recognition" in selected_keys
                and HarnessContextAssembler._has_unregistered_tabular_attachment(entry)
            ):
                core_keys = [
                    key
                    for key in (
                        "ai_schema_recognition",
                        "knowledge_extraction",
                    )
                    if key in selected_keys
                ]
                if core_keys:
                    return core_keys
            return selected_keys[:3]
        if is_datasource_ingestion_task(
            action=action,
            structured_input=entry.structured_input,
        ):
            return list(DATASOURCE_INGESTION_SKILL_KEYS)
        if action in {
            "generate_mapping_rules",
            "generate_mapping_rule_canvas",
            "optimize_mapping_rule_canvas",
            "bulk_generate_mapping_rules",
        }:
            return ["mapping_rule_design"]
        if action == "generate_modeling_report":
            return ["ontology_modeling_report"]
        if action in {
            "assess_quality",
            "start_quality_run",
            "explain_quality_run",
            "review_quality_run",
            "investigate_quality_finding",
        }:
            return [
                key
                for key in ("data_quality_assessment", *selected_keys)
                if key in selected_keys or key == "data_quality_assessment"
            ][:3]
        if action == "validate_business_questions":
            return ["ontology_question_validation"]
        if str(entry.module or "") != "ontology_modeling":
            return selected_keys
        if (
            "ontology_modeling" in selected_keys
            and action in {
                "model_ontology",
                "recognize_ontology",
                "modeling_preparation_guidance",
            }
        ):
            scoped = ["ontology_modeling"]
            for item in selected:
                if item.skill_key != "knowledge_extraction":
                    continue
                reasons = item.matched_reasons or []
                if any(
                    HarnessContextAssembler._is_modeling_knowledge_candidate_reason(
                        reason
                    )
                    for reason in reasons
                ):
                    scoped.append("knowledge_extraction")
                break
            return scoped
        explicit = [
            item.skill_key
            for item in selected
            if any(
                reason == f"context:entry_action_evidence:{action}"
                for reason in (item.matched_reasons or [])
            )
        ]
        if explicit:
            return explicit[:6]
        return selected_keys[:3]

    @staticmethod
    def _entry_action_primary_skill_key(
        entry: EntryEvent,
        *,
        skill_keys: list[str],
        resolver: SkillPackageResolver,
    ) -> str | None:
        action = str(
            entry.action or (entry.structured_input or {}).get("action") or ""
        ).strip()
        if not action:
            return None
        for skill_key in skill_keys:
            package = resolver.resolve(skill_key)
            if package is not None and action in set(package.entry_actions or []):
                return skill_key
        return None

    @staticmethod
    def _entry_evidence_primary_skill_key(
        entry: EntryEvent,
        *,
        selected_skill_keys: list[str],
    ) -> str | None:
        """Promote a retrieved Skill only when the current turn proves it is required."""

        if (
            "ai_schema_recognition" in selected_skill_keys
            and HarnessContextAssembler._has_unregistered_tabular_attachment(entry)
        ):
            return "ai_schema_recognition"
        return None

    @staticmethod
    def _has_unregistered_tabular_attachment(entry: EntryEvent) -> bool:
        structured = (
            entry.structured_input if isinstance(entry.structured_input, dict) else {}
        )
        candidates: list[dict[str, Any]] = []
        for value in (
            entry.attachments,
            structured.get("attachments"),
            structured.get("files"),
            structured.get("uploaded_file_datasources"),
        ):
            if isinstance(value, list):
                candidates.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                candidates.append(value)

        tabular_suffixes = {
            ".xlsx",
            ".xls",
            ".csv",
            ".tsv",
            ".json",
            ".jsonl",
            ".parquet",
        }
        tabular_mime_markers = (
            "spreadsheet",
            "excel",
            "csv",
            "tab-separated-values",
            "json",
            "parquet",
        )
        for item in candidates:
            if _coerce_int(
                item.get("datasource_id")
                or item.get("data_source_id")
                or item.get("source_id")
            ) is not None:
                continue
            file_name = str(
                item.get("file_name")
                or item.get("name")
                or item.get("filename")
                or item.get("object_key")
                or item.get("file_path")
                or ""
            ).strip().lower()
            file_type = str(
                item.get("file_type")
                or item.get("mime_type")
                or item.get("content_type")
                or ""
            ).strip().lower()
            if Path(file_name).suffix in tabular_suffixes or any(
                marker in file_type for marker in tabular_mime_markers
            ):
                return True
        return False

    @staticmethod
    def _is_modeling_knowledge_candidate_reason(reason: str) -> bool:
        return str(reason or "").strip() in {
            "context:business_document_evidence",
            "context:modeling_evidence_candidates",
            "context:project_knowledge_evidence",
        }

    @staticmethod
    def _active_supporting_skill_keys(
        entry: EntryEvent,
        packages: list[Any],
        *,
        primary_skill_key: str | None,
        matched_policy_keys: list[str] | None = None,
    ) -> list[str]:
        """Return the small set of supporting Skills whose tools are executable.

        Dependencies remain guidance-only by default. Explicit composite entry
        actions and ontology evidence collaborators promote only the supporting
        packages required by the current turn into the executable tool policy.
        """
        supporting_packages = packages[1:]
        available = {package.skill_key for package in supporting_packages}
        available_order = [package.skill_key for package in supporting_packages]
        action = str(
            entry.action or (entry.structured_input or {}).get("action") or ""
        ).strip()
        active: list[str] = []
        if is_datasource_ingestion_task(
            action=action,
            structured_input=entry.structured_input,
        ):
            if "knowledge_extraction" in available:
                active.append("knowledge_extraction")
        elif (
            primary_skill_key == "ai_schema_recognition"
            and HarnessContextAssembler._has_unregistered_tabular_attachment(entry)
        ):
            active.extend(
                key
                for key in available_order
                if key == "knowledge_extraction"
            )
        if primary_skill_key == "ontology_modeling":
            if "knowledge_extraction" in available:
                active.append("knowledge_extraction")
            if action == "model_ontology" and "data_quality_assessment" in available:
                active.append("data_quality_assessment")
        return [key for key in dict.fromkeys(active) if key in available]

    @staticmethod
    def _merge_rubric(packages) -> str:
        primary = (packages or [None])[0]
        if primary is None:
            return ""
        rubric = str(getattr(primary, "rubric", "") or "").strip()
        if rubric:
            return rubric
        criteria = getattr(primary, "rubric_criteria", None) or []
        return "\n".join(f"- {item}" for item in criteria)

    @staticmethod
    def _primary_rubric_iterations(packages) -> int | None:
        for package in packages:
            if package.rubric_max_iterations is not None:
                return package.rubric_max_iterations
        return None

    @staticmethod
    def _quality_policy(packages) -> dict[str, Any]:
        primary = (packages or [None])[0]
        raw_policy: dict[str, Any] = {}
        candidate = getattr(primary, "quality_policy", None) if primary else None
        if isinstance(candidate, dict) and candidate:
            raw_policy = dict(candidate)
        rubric = HarnessContextAssembler._merge_rubric(packages)
        criteria = list(getattr(primary, "rubric_criteria", None) or []) if primary else []
        mode = (
            str(
                raw_policy.get("mode")
                or ("optional" if rubric or criteria else "disabled")
            )
            .strip()
            .lower()
        )
        if mode not in {"required", "optional", "disabled"}:
            mode = "optional" if rubric or criteria else "disabled"
        raw_iterations = raw_policy.get("max_iterations")
        if raw_iterations is None:
            raw_iterations = getattr(primary, "rubric_max_iterations", None) if primary else None
        try:
            max_iterations = int(
                raw_iterations
                if raw_iterations is not None
                else QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
            )
        except (TypeError, ValueError):
            max_iterations = QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
        return {
            "mode": mode,
            "max_iterations": max(
                1,
                min(max_iterations, QUALITY_REVIEW_MAX_ITERATIONS),
            ),
            "rubric": str(raw_policy.get("rubric") or rubric).strip(),
            "criteria": HarnessContextAssembler._unique_flat(
                [
                    raw_policy.get("criteria") or [],
                    criteria,
                ]
            ),
            "tools": [],
        }

    @staticmethod
    def _primary_response_format(packages) -> dict[str, Any]:
        for package in packages:
            response_format = getattr(package, "response_format", None)
            if isinstance(response_format, dict) and response_format:
                return response_format
        return {}

    @staticmethod
    def _checkpoint_thread_id(entry: Any, conversation: Any = None) -> str:
        """决定本轮 LangGraph thread：正常路径由入口显式指定，兜底才看会话状态。

        **正常路径是 `runtime_options["checkpoint_thread_id"]`**（入口创建 EntryEvent 时
        写入）：`/stream` 在"已确认没有别的轮次在跑"之后写会话级 thread（让上下文接着
        涨），`/resume`、模型请求重试、增量注入各写自己该接的 thread。这里的兜底
        （resume 关键字 / 按 `last_execution_status` 判断）只服务于没显式指定 thread 的
        调用方。

        ⚠️ 兜底里的 `conversation.last_execution_status` **不可信**：本轮入队时 API 已经把它
        置为 running（`_sync_conversation_execution_state(..., "running")` 发生在 worker
        组装上下文之前），所以它无法区分"上一轮还在跑"和"就是本轮"。2026-09-30 之前
        依赖它做续接判定，结果每一轮都新建 `{conversation_id}:{entry_id}` 线程，用户看到
        上下文每发一条消息就从 0 开始（conv_0d39bfa540e8 实测 382K → 31K）。要判断
        "上一轮是否真在跑"，只能用 `_active_primary_harness_runs` 那类"活跃 run + 租约"
        事实，不能用这个字段。
        """

        conversation_id = str(getattr(entry, "conversation_id", "") or "").strip()
        runtime_options = getattr(entry, "runtime_options", None)
        if not isinstance(runtime_options, dict):
            runtime_options = {}
        persisted_thread_id = str(
            runtime_options.get("checkpoint_thread_id") or ""
        ).strip()
        if persisted_thread_id:
            return persisted_thread_id
        if "resume" in runtime_options or not conversation_id:
            return conversation_id
        # F2b 修复：上一轮已经结束（ended / waiting_user_input 等终态）的会话，
        # 复用 conversation_id 作为 thread_id，让新一轮从上一轮的 checkpoint 恢复
        # tool 结果（例如 fetch_schemas 读到的 schema 明细），这样自然语言的
        # 「继续」无需重读资源。这是「会话级续接」语义，不是按「继续」关键词特判；
        # 任何自然语言续接（接着来 / 再查一下 / 基于上面的结果…）都同等生效。
        last_status = str(
            getattr(conversation, "last_execution_status", "") or ""
        ).strip().lower()
        if last_status and last_status not in {"running", "queued"}:
            return conversation_id
        entry_id = str(getattr(entry, "entry_id", "") or "").strip()
        if entry_id:
            return f"{conversation_id}:{entry_id}"
        return conversation_id

    @staticmethod
    def _unique_raw_flat(groups) -> list[Any]:
        result: list[Any] = []
        seen: set[str] = set()
        for group in groups:
            for item in group or []:
                key = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
                if key in seen:
                    continue
                seen.add(key)
                result.append(item)
        return result

    @staticmethod
    def _unique_subagents(packages) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for package in packages:
            for item in getattr(package, "subagents", None) or []:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                description = str(item.get("description") or "").strip()
                system_prompt = str(
                    item.get("system_prompt") or item.get("prompt") or ""
                ).strip()
                system_prompt_file = (
                    HarnessContextAssembler._resolve_subagent_prompt_file(
                        package, item, name
                    )
                )
                # 不再按名字过滤 reviewer/auditor：那是「质检只能走固定 rubric
                # 中间件」时代的配套约束，与「Harness 自主动态分派子 agent（对齐
                # DSH）」直接冲突，并让 ontology_reviewer 这类声明沦为死配置。
                # 现在「声明即送达」，是否委派由模型按实际需要判断。
                if (
                    not name
                    or not description
                    or (not system_prompt and not system_prompt_file)
                    or name in seen
                ):
                    continue
                seen.add(name)
                normalized = {
                    "name": name,
                    "description": description,
                    "system_prompt": system_prompt,
                }
                # 按需加载：system_prompt 未内联时，记录解析后的绝对路径，
                # 由内核在构建子代理规格时读取，避免把长 Prompt 塞进 skill_pack。
                if system_prompt_file:
                    normalized["system_prompt_file"] = system_prompt_file
                # 只读研究者子代理：透传工具键清单，供内核解析为 tools 覆盖父级工具。
                if isinstance(item.get("tool_refs"), list):
                    normalized["tool_refs"] = [
                        str(key)
                        for key in item["tool_refs"]
                        if str(key or "").strip()
                    ]
                if isinstance(item.get("response_format"), dict) and item.get(
                    "response_format"
                ):
                    normalized["response_format"] = dict(item["response_format"])
                if item.get("model"):
                    normalized["model"] = item.get("model")
                if isinstance(item.get("permissions"), list):
                    normalized["permissions"] = list(item["permissions"])
                result.append(normalized)
        return result

    @staticmethod
    def _resolve_subagent_prompt_file(
        package, item: dict[str, Any], name: str
    ) -> str:
        """把 subagent system_prompt 从 subagents/*.md 解析为绝对路径。

        manifest 的 subagents 条目可用 ``system_prompt_file`` 显式声明相对
        skill 包根目录的路径；缺省按约定 ``subagents/{name}.md`` 解析。
        返回空串表示文件不存在（调用方据此退回内联 system_prompt 判定）。
        """
        declared = str(item.get("system_prompt_file") or "").strip()
        candidate = declared or (f"subagents/{name}.md" if name else "")
        if not candidate or package is None or not getattr(package, "path", None):
            return ""
        target = (Path(package.path).parent / candidate).resolve()
        return str(target) if target.is_file() else ""

    @staticmethod
    def _subagents_for_primary_skill(
        packages,
        *,
        primary_skill_key: str | None,
    ) -> list[dict[str, Any]]:
        if str(primary_skill_key or "").strip() == "mapping_rule_design":
            return []
        return HarnessContextAssembler._unique_subagents(packages)

    def _build_tool_pack(
        self,
        entry: EntryEvent,
        profile,
        skill_pack: dict[str, Any],
        *,
        connector_context: dict[str, Any] | None = None,
        resolver: SkillPackageResolver | None = None,
        authorization_pack: dict[str, Any] | None = None,
        system_permissions: set[str] | None = None,
        project_permissions: set[str] | None = None,
        is_superuser: bool = False,
    ) -> dict[str, Any]:
        registry = get_tool_registry()
        runtime_tool_keys: list[str] = registry.get_harness_tool_keys(
            system_permissions=set(system_permissions or set()),
            project_permissions=set(project_permissions or set()),
            is_superuser=is_superuser,
        )
        # 旧分项入口已删除；统一入口直接来自工具注册表，无需再过滤隐藏 key。
        runtime_definitions = self._build_tool_definitions(runtime_tool_keys)
        globally_available_tool_keys = [
            key
            for key in runtime_tool_keys
            if str(
                runtime_definitions.get(key, {}).get("availability_scope") or ""
            ).strip().lower()
            == "global"
        ]
        agent_self_routing = skill_pack.get("agent_self_routing") is True
        # Registration is scoped by the user, project and Agent. Skills describe the work.
        definitions = runtime_definitions
        filtered_tool_keys, agent_removed_tool_keys = narrow_tool_keys_for_agent(
            list(runtime_tool_keys), profile, definitions=definitions,
        )
        connector_context = dict(connector_context or {})
        filtered_tool_keys, connector_removed_tool_keys = (
            self._filter_tools_by_connector_capabilities(
                filtered_tool_keys,
                definitions=definitions,
                available_capabilities=set(
                    connector_context.get("available_capabilities") or []
                ),
                capability_scope_active=bool(connector_context.get("scope_active")),
            )
        )
        mutation_removed_tool_keys: list[str] = []
        if bool((authorization_pack or {}).get("mutation_denied_by_user")):
            mutation_removed_tool_keys = [
                key
                for key in filtered_tool_keys
                if self._tool_definition_is_mutating(definitions.get(key, {}))
            ]
            mutation_removed_set = set(mutation_removed_tool_keys)
            filtered_tool_keys = [
                key for key in filtered_tool_keys if key not in mutation_removed_set
            ]
        registered_tool_keys = list(filtered_tool_keys)
        globally_available_tool_keys = [
            key for key in globally_available_tool_keys if key in filtered_tool_keys
        ]
        initial_tool_keys = (
            [
                *globally_available_tool_keys,
                *self._self_routed_business_question_tools(
                    entry,
                    registered_tool_keys=registered_tool_keys,
                    definitions=definitions,
                ),
            ]
            if agent_self_routing
            else list(filtered_tool_keys)
        )
        return {
            "toolsets": list(profile.toolsets),
            "tool_keys": initial_tool_keys,
            "registered_tool_keys": registered_tool_keys,
            "initial_tool_keys": initial_tool_keys,
            "globally_available_tool_keys": list(globally_available_tool_keys),
            "tool_scope": "authorized_runtime_registry",
            "recommended_tool_keys": [],
            "filtered_out_tool_keys": [
                *[f"{key}:agent_scope" for key in agent_removed_tool_keys],
                *[
                    f"{key}:connector_capability_boundary"
                    for key in connector_removed_tool_keys
                ],
                *[
                    f"{key}:user_mutation_denied"
                    for key in mutation_removed_tool_keys
                ],
            ],
            "definitions": {
                key: definitions[key]
                for key in registered_tool_keys
                if key in definitions
            },
            "tool_policy": dict(skill_pack.get("tool_policy") or {}),
            "business_refresh_events": list(
                skill_pack.get("business_refresh_events") or []
            ),
            "artifact_types": list(skill_pack.get("artifact_types") or []),
            "connector_capability_context": connector_context,
        }

    @staticmethod
    def _self_routed_business_question_tools(
        entry: EntryEvent,
        *,
        registered_tool_keys: list[str],
        definitions: dict[str, Any],
    ) -> list[str]:
        """Expose the safe data lookup and row read tools for direct tool calling."""

        if (
            str(entry.module or "").strip().lower() != "data_governance"
            or str(entry.stage or "").strip().lower() != "business_question"
        ):
            return []
        allowed = {"fetch_datasources", "fetch_schemas", "export_source_rows"}
        registered = set(registered_tool_keys)
        return [
            key
            for key in ("fetch_datasources", "fetch_schemas", "export_source_rows")
            if key in allowed
            and key in registered
            and isinstance(definitions.get(key), dict)
            and definitions[key].get("operation_type") == "read"
            and definitions[key].get("mutates_business_state") is not True
        ]

    @staticmethod
    def _tool_definition_is_mutating(definition: dict[str, Any] | None) -> bool:
        definition = definition if isinstance(definition, dict) else {}
        # 单一权威信号：mutates_business_state 或 commit 层写入（与 gateway._is_mutating_tool 对齐）。
        return bool(
            definition.get("mutates_business_state")
            or str(definition.get("tool_layer") or "").strip().lower() == "commit"
        )

    async def _connector_capability_context(
        self,
        entry: EntryEvent,
        *,
        page_context_pack: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payloads = [
            entry.structured_input if isinstance(entry.structured_input, dict) else {},
            entry.page_context if isinstance(entry.page_context, dict) else {},
            page_context_pack if isinstance(page_context_pack, dict) else {},
        ]
        datasource_ids: set[int] = set()
        datasource_types: set[str] = set()
        id_keys = {"datasource_id", "data_source_id", "source_id"}
        type_keys = {"datasource_type", "data_source_type", "source_type"}

        def visit(value: Any) -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    normalized_key = str(key or "").strip().lower()
                    if normalized_key in id_keys:
                        parsed = _coerce_int(item)
                        if parsed is not None and parsed > 0:
                            datasource_ids.add(parsed)
                    elif normalized_key in type_keys:
                        text = str(item or "").strip().lower()
                        if text:
                            datasource_types.add(text)
                    visit(item)
            elif isinstance(value, list):
                for item in value:
                    visit(item)
            elif isinstance(value, str) and value.lower().startswith("datasource:"):
                parsed = _coerce_int(value.split(":", 1)[1])
                if parsed is not None and parsed > 0:
                    datasource_ids.add(parsed)

        for payload in payloads:
            visit(payload)
        if datasource_ids:
            result = await self.db.execute(
                select(DataSource.type).where(
                    DataSource.project_id == entry.project_id,
                    DataSource.id.in_(sorted(datasource_ids)),
                )
            )
            datasource_types.update(
                str(value or "").strip().lower()
                for value in result.scalars().all()
                if str(value or "").strip()
            )
        available_capabilities: set[str] = set()
        for datasource_type in datasource_types:
            available_capabilities.update(
                connector_manager.get_connector_capabilities(datasource_type)
            )
        return {
            "scope_active": bool(datasource_types),
            "datasource_ids": sorted(datasource_ids),
            "datasource_types": sorted(datasource_types),
            "available_capabilities": sorted(available_capabilities),
        }

    @staticmethod
    def _filter_cross_skill_write_tools(
        tool_keys: list[str],
        *,
        entry: EntryEvent,
        skill_pack: dict[str, Any],
    ) -> list[str]:
        # 最正确的架构：不再按 skill 确定性收窄写工具。写边界由调用时门禁保证
        # （ToolGateway._ensure_allowed_by_user_authorization + mutates_business_state），
        # 模型通过工具摘要/两段式发现自主选择，方法论（SKILL.md）约束它做什么。
        return list(tool_keys)

    @staticmethod
    def _filter_primary_skill_tool_scope(
        tool_keys: list[str],
        *,
        skill_pack: dict[str, Any],
    ) -> list[str]:
        # 最正确的架构：Skill 不与平台 Tool 做确定性匹配，工具由 AI 驱动发现。
        # tool_policy 已从 manifest 移除，开关已卸下——全部工具通过 agent_self_routing
        # 或工具摘要+两段式发现暴露，写工具有调用时门禁（mutates_business_state +
        # mutation_denied_by_user）兜底，不在此层按 skill 缩减暴露。
        return list(tool_keys)

    @staticmethod
    def _filter_tools_by_connector_capabilities(
        tool_keys: list[str],
        *,
        definitions: dict[str, dict[str, Any]],
        available_capabilities: set[str],
        capability_scope_active: bool,
    ) -> tuple[list[str], list[str]]:
        if not capability_scope_active:
            return list(tool_keys), []
        normalized_capabilities = {
            str(item).strip().lower()
            for item in available_capabilities
            if str(item or "").strip()
        }
        filtered: list[str] = []
        removed: list[str] = []
        for tool_key in tool_keys:
            definition = definitions.get(tool_key) or {}
            required_any = {
                str(item).strip().lower()
                for item in (
                    definition.get("required_connector_capabilities_any") or []
                )
                if str(item or "").strip()
            }
            if required_any and not required_any.intersection(normalized_capabilities):
                removed.append(tool_key)
                continue
            filtered.append(tool_key)
        return filtered, removed

    def _load_skill_source(
        self, skill_key: str | None, *, resolver: SkillPackageResolver | None = None
    ) -> dict[str, Any]:
        if not skill_key:
            return {}
        active_resolver = resolver or self.skill_package_resolver
        package = active_resolver.resolve(str(skill_key))
        skill_path = (
            Path(package.path)
            if package and package.path
            else Path(__file__).resolve().parents[2]
            / "skills"
            / str(skill_key).strip().lower().replace("_", "-")
            / "SKILL.md"
        )
        if not skill_path.exists():
            return {
                "format": "SKILL.md",
                "skill_key": str(skill_key),
                "path": str(skill_path),
                "read_path": f"/skills/{skill_path.parent.name}/SKILL.md",
                "status": "missing",
                "body_excerpt": "",
                "body_complete": False,
            }
        if package and package.body_excerpt:
            # body_excerpt 已在 SkillPackage 加载期从磁盘解析并截断，直接复用，
            # 避免每次装配主 Skill 时重复读取并拆解整份 SKILL.md。
            body_excerpt = str(package.body_excerpt)
            body_complete = bool(package.body_complete)
        else:
            text = skill_path.read_text(encoding="utf-8")
            body = _strip_frontmatter(text)
            body_excerpt = self._truncate(body, 6000)
            body_complete = len(body_excerpt) >= len(body)
        return {
            "format": "SKILL.md",
            "skill_key": str(skill_key),
            "path": str(skill_path),
            "read_path": f"/skills/{skill_path.parent.name}/SKILL.md",
            "status": "loaded",
            "body_excerpt": body_excerpt,
            "body_complete": body_complete,
            "revision": str(package.revision or "") if package else "",
        }

    def _build_tool_definitions(self, tool_keys: list[str]) -> dict[str, Any]:
        if not tool_keys:
            return {}
        cache_key = tuple(str(key) for key in tool_keys if key)
        cached = _TOOL_DEFINITION_CACHE.get(cache_key)
        now = time.monotonic()
        if cached is not None:
            expires_at, definitions = cached
            if expires_at > now:
                return {key: dict(value) for key, value in definitions.items()}
        definitions: dict[str, Any] = {}
        try:
            registry = get_tool_registry()
            registry_summaries = {
                item.get("tool_key"): item
                for item in registry.get_tool_summaries(tool_keys)
                if isinstance(item, dict) and item.get("tool_key")
            }
        except Exception:
            registry_summaries = {}
        for tool_key in tool_keys:
            summary = registry_summaries.get(tool_key)
            if summary is None:
                continue
            definitions[tool_key] = {
                "tool_key": summary.get("tool_key") or tool_key,
                "name": summary.get("name") or tool_key,
                "description": summary.get("description") or "",
                "tool_prompt": summary.get("description") or "",
                "category": summary.get("category") or "",
                "toolset": summary.get("toolset") or "",
                "tool_layer": summary.get("tool_layer") or "",
                "operation_type": summary.get("operation_type") or "read",
                "availability_scope": summary.get("availability_scope") or "skill",
                "suspends_run": bool(summary.get("suspends_run", False)),
                "may_interrupt": bool(summary.get("may_interrupt", False)),
                "safety": summary.get("safety") or "idempotent",
                # 确认契约必须一起传：ToolGateway 的确认门禁读的就是这两个字段，
                # 少传就等于「删除数据源要先 ask」这类门禁静默失效。
                "requires_confirmation": bool(summary.get("requires_confirmation", False)),
                "confirmation_operations": [
                    str(value).strip()
                    for value in (summary.get("confirmation_operations") or [])
                    if str(value).strip()
                ],
                "capability_domain": summary.get("capability_domain") or "",
                "source_scope": summary.get("source_scope") or "business",
                "skill_keys": list(summary.get("skill_keys") or []),
                "contains_llm_call": bool(summary.get("contains_llm_call", False)),
                "governed_model_task": bool(
                    summary.get("governed_model_task", False)
                ),
                "model_scene": summary.get("model_scene"),
                "enabled_for_harness": bool(summary.get("enabled_for_harness", True)),
                "langchain_compatible": bool(summary.get("langchain_compatible", True)),
                "input_schema": dict(summary.get("input_schema") or {}),
                "output_schema": dict(summary.get("output_schema") or {}),
                "mutates_business_state": bool(
                    summary.get("mutates_business_state", False)
                ),
                "business_refresh_events": list(
                    summary.get("business_refresh_events") or []
                ),
                "required_connector_capabilities_any": list(
                    summary.get("required_connector_capabilities_any") or []
                ),
                "asset_status": summary.get("asset_status") or "missing",
                "asset_path": summary.get("asset_path") or "",
            }
        _TOOL_DEFINITION_CACHE[cache_key] = (
            now
            + _context_cache_ttl_seconds(
                "AI_RUNTIME_TOOL_DEFINITION_CACHE_TTL_SECONDS", 300
            ),
            {key: dict(value) for key, value in definitions.items()},
        )
        return definitions

    @staticmethod
    def _snapshot_skill_pack(skill_pack: dict[str, Any]) -> dict[str, Any]:
        default_skill_source = (
            skill_pack.get("skill_source")
            if isinstance(skill_pack.get("skill_source"), dict)
            else {}
        )
        primary_skill_key = str(skill_pack.get("primary_skill_key") or "").strip()
        normalized_primary_skill_key = primary_skill_key.lower().replace("_", "-")
        skill_source = next(
            (
                source
                for source in (skill_pack.get("skill_sources") or [])
                if isinstance(source, dict)
                and str(source.get("skill_key") or "")
                .strip()
                .lower()
                .replace("_", "-")
                == normalized_primary_skill_key
            ),
            default_skill_source,
        )
        primary_skill_delivery = (
            {
                "mode": "catalog",
                "skill_key": primary_skill_key,
                "revision": skill_source.get("revision"),
                "read_path": skill_source.get("read_path"),
                "body_complete": skill_source.get("body_complete") is True,
            }
            if primary_skill_key and skill_source
            else {}
        )
        packages = (
            skill_pack.get("packages")
            if isinstance(skill_pack.get("packages"), list)
            else []
        )
        package_refs: list[dict[str, Any]] = []
        for package in packages:
            if not isinstance(package, dict):
                continue
            package_refs.append(
                {
                    "skill_key": package.get("skill_key"),
                    "name": package.get("name"),
                    "standard_name": package.get("standard_name"),
                    "provider_id": package.get("provider_id"),
                    "description": package.get("description"),
                    "version": package.get("version"),
                    "revision": package.get("revision"),
                    "project_id": package.get("project_id"),
                    "replaces": package.get("replaces"),
                    "path": package.get("path"),
                    "source_scope": package.get("source_scope"),
                }
            )
        return {
            "agent_self_routing": skill_pack.get("agent_self_routing") is True,
            "asset_snapshot_revision": skill_pack.get("asset_snapshot_revision"),
            "skill_snapshot_revision": skill_pack.get("skill_snapshot_revision"),
            "primary_skill_key": skill_pack.get("primary_skill_key"),
            "routing_preference_keys": list(
                skill_pack.get("routing_preference_keys") or []
            ),
            "primary_skill_delivery": primary_skill_delivery,
            "selected_skill_keys": list(skill_pack.get("selected_skill_keys") or []),
            "available_skill_keys": list(skill_pack.get("available_skill_keys") or []),
            "skill_keys": list(skill_pack.get("skill_keys") or []),
            "active_supporting_skill_keys": list(
                skill_pack.get("active_supporting_skill_keys") or []
            ),
            "active_skill_keys": list(skill_pack.get("active_skill_keys") or []),
            "phase_skill_keys": list(skill_pack.get("phase_skill_keys") or []),
            "guidance_candidates": [
                {
                    "skill_key": item.get("skill_key"),
                    "score": item.get("score"),
                    "matched_reasons": item.get("matched_reasons"),
                    "context_role": item.get("context_role"),
                }
                for item in (skill_pack.get("guidance_candidates") or [])
                if isinstance(item, dict)
            ],
            "profile_key": skill_pack.get("profile_key"),
            "skill_refs": package_refs,
            "recommended_tool_keys": list(
                skill_pack.get("recommended_tool_keys") or []
            ),
            "tool_policy": dict(skill_pack.get("tool_policy") or {}),
            "primary_tool_policy": dict(
                skill_pack.get("primary_tool_policy") or {}
            ),
            "has_output_contract": bool(skill_pack.get("output_contract")),
            "has_response_format": bool(skill_pack.get("response_format")),
            "has_rubric": bool(
                skill_pack.get("rubric") or skill_pack.get("rubric_criteria")
            ),
            "rubric_max_iterations": skill_pack.get("rubric_max_iterations"),
            "quality_policy": dict(skill_pack.get("quality_policy") or {}),
            "runtime_quality_policy": dict(
                skill_pack.get("runtime_quality_policy") or {}
            ),
            "memory_profiles": list(skill_pack.get("memory_profiles") or []),
            "deepagents_memory_sources": list(
                skill_pack.get("deepagents_memory_sources") or []
            ),
            "permissions": list(skill_pack.get("permissions") or []),
            "subagents": [
                {
                    "name": item.get("name"),
                    "description": item.get("description"),
                }
                for item in (skill_pack.get("subagents") or [])
                if isinstance(item, dict)
            ],
            "business_refresh_events": list(
                skill_pack.get("business_refresh_events") or []
            ),
            "artifact_types": list(skill_pack.get("artifact_types") or []),
            "prompt_refs": list(skill_pack.get("prompt_refs") or []),
            "rule_refs": list(skill_pack.get("rule_refs") or []),
            "intent_policy": dict(skill_pack.get("intent_policy") or {}),
            "snapshot_mode": "audit_summary",
        }

    @staticmethod
    def _snapshot_tool_pack(tool_pack: dict[str, Any]) -> dict[str, Any]:
        definitions = (
            tool_pack.get("definitions")
            if isinstance(tool_pack.get("definitions"), dict)
            else {}
        )
        recommended = [
            str(key) for key in tool_pack.get("recommended_tool_keys") or [] if key
        ]
        tool_keys = [str(key) for key in tool_pack.get("tool_keys") or [] if key]
        audit_keys = [
            key for key in [*recommended, *tool_keys[:8]] if key in definitions
        ]
        definition_refs: dict[str, dict[str, Any]] = {}
        for key in audit_keys:
            definition = definitions.get(key)
            if not isinstance(definition, dict):
                continue
            definition_refs[str(key)] = {
                "tool_key": definition.get("tool_key") or key,
                "name": definition.get("name") or definition.get("display_name") or key,
                "display_name": definition.get("display_name")
                or definition.get("name")
                or key,
                "category": definition.get("category") or "",
                "toolset": definition.get("toolset") or "",
                "tool_layer": definition.get("tool_layer") or "",
                "capability_domain": definition.get("capability_domain") or "",
                "operation_type": definition.get("operation_type") or "read",
                "safety": definition.get("safety") or "idempotent",
                "module": definition.get("module"),
                "stage": definition.get("stage"),
                "enabled_for_harness": bool(
                    definition.get("enabled_for_harness", True)
                ),
                "contains_llm_call": bool(definition.get("contains_llm_call", False)),
                "langchain_compatible": bool(
                    definition.get("langchain_compatible", True)
                ),
                "mutates_business_state": bool(
                    definition.get("mutates_business_state", False)
                ),
                "business_refresh_events": list(
                    definition.get("business_refresh_events") or []
                ),
                "asset_path": definition.get("asset_path") or "",
                "asset_status": definition.get("asset_status") or "",
                "input_schema_ref": "TOOL.md/schema.json",
                "output_schema_ref": "TOOL.md/schema.json",
            }
        definition_hash = (
            hashlib.sha1(
                json.dumps(
                    {
                        key: {
                            "description": value.get("description"),
                            "input_schema": value.get("input_schema"),
                            "output_schema": value.get("output_schema"),
                        }
                        for key, value in definitions.items()
                        if isinstance(value, dict)
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    default=str,
                ).encode("utf-8")
            ).hexdigest()
            if definitions
            else ""
        )
        return {
            "toolsets": list(tool_pack.get("toolsets") or []),
            "tool_keys": tool_keys,
            "initial_tool_keys": [
                str(key) for key in tool_pack.get("initial_tool_keys") or [] if key
            ],
            "registered_tool_keys": [
                str(key)
                for key in tool_pack.get("registered_tool_keys") or tool_keys
                if key
            ],
            "tool_scope": tool_pack.get("tool_scope") or "global_runtime_policy",
            "recommended_tool_keys": recommended,
            "filtered_out_tool_keys": list(
                tool_pack.get("filtered_out_tool_keys") or []
            ),
            "definitions": definition_refs,
            "definition_count": len(definitions),
            "definition_ref_count": len(definition_refs),
            "definition_hash": definition_hash,
            "tool_policy": dict(tool_pack.get("tool_policy") or {}),
            "business_refresh_events": list(
                tool_pack.get("business_refresh_events") or []
            ),
            "artifact_types": list(tool_pack.get("artifact_types") or []),
            "snapshot_mode": "audit_summary_compact",
        }

    #: 领域包（提示词第二层，`prompt_assets/ai-workbench-runtime/domains/`）
    ONTOLOGY_DOMAIN_PACK = "domains/ontology_modeling"
    DATA_GOVERNANCE_DOMAIN_PACK = "domains/data_governance"
    GENERAL_OFFICE_DOMAIN_PACK = "domains/general_office"
    #: 命中这些 Skill 前缀 = 本次任务是本体/映射类（要带本体建模方法论）
    _ONTOLOGY_SKILL_PREFIXES = ("ontology", "mapping")
    #: 入口 module/stage/action 里出现这些片段，同样按本体/映射类处理
    _ONTOLOGY_ENTRY_HINTS = ("ontology", "mapping", "cleaning", "modeling")
    #: 这些入口属于数据治理主线；没有更具体领域包时叠加数据治理领域包
    _DATA_GOVERNANCE_MODULES = frozenset(
        {
            "project_workbench",
            "data_access",
            "knowledge",
            "knowledge_extraction",
            "data_sync",
            "application",
            "quality",
            "data_quality",
        }
    )

    @classmethod
    def resolve_domain_prompt_keys(
        cls,
        entry: EntryEvent,
        skill_pack: dict[str, Any],
        *,
        agent_domain_pack_key: str = "",
    ) -> list[str]:
        """领域包选择（**按任务 / Agent 声明，不按 agent 身份硬编码**）。

        优先级：
        1. 用户自定义 Agent 显式声明 `domain_pack_key`（一个或多个）→ 用声明值；
        2. 本体/映射类任务 → `domains/ontology_modeling`；
        3. 数据治理类入口 → `domains/data_governance`；
        4. 其余 → 只给基座。

        **为什么只看主 Skill，不看"本轮选中的任意 Skill"（2026-09-25 收紧）**：检索器在本平台
        几乎每轮都会捎带选出本体族 Skill 作为**辅助**候选，用"任意命中"会让领域包事实上每轮都加载。
        主 Skill 表达的是"这轮真正在做什么"，与 `module/stage` 一起构成够用的判据。
        """

        declared = str(agent_domain_pack_key or "").strip()
        if declared:
            # 允许 Agent 用逗号/管道分隔声明多个包，保持顺序去重
            raw_items = re.split(r"[,;|\s]+", declared)
            keys = [item for item in (part.strip() for part in raw_items) if item]
            if keys:
                return list(dict.fromkeys(keys))

        primary = str(skill_pack.get("primary_skill_key") or "").strip()
        if primary:
            normalized = primary.lower().replace("_", "-")
            if normalized.startswith(cls._ONTOLOGY_SKILL_PREFIXES):
                return [cls.ONTOLOGY_DOMAIN_PACK]
        entry_parts = [
            str(entry.module or ""),
            str(entry.stage or ""),
            str(getattr(entry, "action", "") or ""),
        ]
        haystack = " ".join(entry_parts).lower()
        if any(hint in haystack for hint in cls._ONTOLOGY_ENTRY_HINTS):
            return [cls.ONTOLOGY_DOMAIN_PACK]
        if str(entry.module or "").strip().lower() in cls._DATA_GOVERNANCE_MODULES:
            return [cls.DATA_GOVERNANCE_DOMAIN_PACK]
        return []

    @classmethod
    def resolve_domain_prompt_key(cls, entry: EntryEvent, skill_pack: dict[str, Any]) -> str:
        """兼容单领域包调用点的旧接口（返回首个领域包；无则空串）。"""

        keys = cls.resolve_domain_prompt_keys(entry, skill_pack)
        return keys[0] if keys else ""

    def _build_prompt_pack(
        self,
        entry: EntryEvent,
        profile,
        skill_pack: dict[str, Any],
        *,
        asset_snapshot: AssetRegistrySnapshot | None = None,
    ) -> dict[str, Any]:
        pinned_snapshot = asset_snapshot or self.asset_registry.snapshot_for_run(
            entry.project_id
        )
        from services.ai_runtime.prompt_composer import HarnessPromptComposer

        composer = HarnessPromptComposer(snapshot=pinned_snapshot.prompt_snapshot)
        # 领域包按**本次任务的 Skill / 入口 / 用户自定义 Agent 声明**选择（不是 agent 身份）。
        # 未绑定 Agent 的会话与旧行为对齐：本体/映射类任务给本体包，数据治理入口给数据治理包，
        # 其余只给基座。Agent 声明优先（用户可为任意垂直领域定制）。
        agent_domain_pack_key = str(getattr(profile, "domain_pack_key", "") or "").strip()
        agent_persona = str(getattr(profile, "persona", "") or "").strip()
        agent_instructions = str(getattr(profile, "instructions", "") or "").strip()
        domain_prompt_keys = self.resolve_domain_prompt_keys(
            entry,
            skill_pack,
            agent_domain_pack_key=agent_domain_pack_key,
        )
        domain_prompt_key = domain_prompt_keys[0] if domain_prompt_keys else ""
        system_prompt = composer.compose_system_prompt_from_parts(
            domain_pack_keys=domain_prompt_keys,
            persona=agent_persona,
            instructions=agent_instructions,
        )
        governed_model_tasks: dict[str, str] = {}
        return {
            "system_role": "harness_agent",
            "system_prompt": system_prompt,
            "domain_prompt_key": domain_prompt_key,
            "domain_prompt_keys": domain_prompt_keys,
            "agent_persona_in_prompt": bool(agent_persona),
            "agent_instructions_in_prompt": bool(agent_instructions),
            "asset_snapshot_revision": pinned_snapshot.revision,
            "prompt_snapshot_revision": pinned_snapshot.prompt_revision,
            "skill_snapshot_revision": pinned_snapshot.skill_revision,
            "asset_providers": pinned_snapshot.audit_record()["prompt_providers"],
            "runtime_prompts": {
                "context_envelope": composer.load("context_envelope.md"),
                "profile_constraints": composer.compose_profile_base_system_prompt(),
                "rubric_process_narration": composer.load(
                    "rubric_process_narration.md"
                ),
                "rubric_reviewer": composer.load("rubric_reviewer.md"),
                "skill_reranker": composer.skill_reranker_system_prompt(),
            },
            "governed_model_tasks": governed_model_tasks,
            "profile_key": profile.profile_key,
            "model_profile": profile.model_profile,
            "max_steps": profile.max_steps,
            "module": entry.module,
            "stage": entry.stage,
            "prompt_refs": list(skill_pack.get("prompt_refs") or []),
            "instruction_layers": [
                "system_prompt",
                "conversation",
                "page_context",
                "skill_pack",
                "tool_pack",
                "file_pack",
                "artifact_pack",
                "workspace_pack",
                "rule_pack",
                "memory_pack",
            ],
            "dynamic_context_as_message": True,
            "platform_boundaries": {
                "storage_boundary": "外部在线数据源不搬运全量数据；用户上传的 Excel、CSV、JSON、Parquet 等文件型数据源全量解析并按项目隔离持久化。",
                "visible_entry_policy": "只能说明当前页面上下文、工具返回或产物卡片中明确存在的查看入口，不得编造模块、菜单、页面、下载入口或报告中心。",
                "internal_identifier_policy": {
                    "examples": [
                        "report_id",
                        "artifact_id",
                        "bundle_id",
                        "execution_snapshot_id",
                        "qr_",
                    ],
                    "rule": "内部标识不是用户查询入口；除非工具明确返回用户可见 URL、路由或产物卡片，否则不要让用户用这些 ID 查询。",
                },
            },
        }

    def _build_rule_pack(
        self, entry: EntryEvent, skill_pack: dict[str, Any]
    ) -> dict[str, Any]:
        rule_domains = list(skill_pack.get("rule_refs") or [])
        if not rule_domains and skill_pack.get("selected_skill_keys"):
            rule_domains = [
                str(key) for key in skill_pack["selected_skill_keys"] if key
            ]
        return {
            "rule_domains": rule_domains,
            "module": entry.module,
            "stage": entry.stage,
            "rules": [
                {
                    "rule_key": "no_full_source_storage",
                    "summary": "Only use schema, metadata, governed samples, reports, mappings, and artifacts; do not request or store full source data in the platform.",
                    "scope": "system",
                },
                {
                    "rule_key": "deterministic_persistence",
                    "summary": "Persistence and page refresh decisions must come from commit tools and returned ids, not assistant text.",
                    "scope": "harness",
                },
            ],
            "completion_contract": dict(skill_pack.get("output_contract") or {}),
        }

    async def _build_file_pack(
        self,
        conversation: ConversationSession | None,
        entry: EntryEvent,
    ) -> dict[str, Any]:
        attachments: list[dict[str, Any]] = []
        file_ids: list[str] = []
        file_paths: list[str] = []
        attachment_ids: list[str] = []
        attachment_id_by_file_id: dict[str, str] = {}
        current_turn_attachment_keys = self._current_turn_attachment_keys(entry)
        if conversation is not None:
            result = await self.db.execute(
                select(ConversationAttachment)
                .where(
                    ConversationAttachment.conversation_pk_id == conversation.id,
                    ConversationAttachment.is_included_in_context == True,
                )
                .order_by(ConversationAttachment.created_at.desc())
                .limit(20)
            )
            for attachment in result.scalars().all():
                attachments.append(
                    {
                        "attachment_id": attachment.attachment_id,
                        "file_id": attachment.file_id,
                        "file_name": attachment.file_name,
                        "file_type": attachment.file_type,
                        "domain": attachment.domain,
                        "visibility": attachment.visibility,
                        "sensitivity_level": attachment.sensitivity_level,
                        "summary": attachment.summary,
                        "object_key": attachment.object_key,
                    }
                )
                attachment_ids.append(str(attachment.attachment_id))
                if attachment.file_id:
                    file_ids.append(str(attachment.file_id))
                    attachment_id_by_file_id[str(attachment.file_id)] = str(
                        attachment.attachment_id
                    )
                self._append_file_path_variants(file_paths, attachment.object_key)

        structured = entry.structured_input or {}
        self._extend_unique(file_ids, structured.get("file_ids"))
        structured_params = structured.get("params")
        structured_params = (
            structured_params if isinstance(structured_params, dict) else {}
        )
        for value in (
            entry.attachments,
            structured.get("attachments"),
            structured.get("files"),
            structured.get("selected_files"),
            # 数据接入入口把「本轮上传文件」放在这两个位置（structured_input 就是 execution_context
            # 的副本）：漏读会让只登记在这里的文件既不在上下文里、也不会被落盘，
            # 正是 conv_855eff367f33「上传 3 个只找到 2 个」的一半原因。
            structured.get("uploaded_file_datasources"),
            structured_params.get("uploaded_file_datasources"),
        ):
            self._extend_file_reference_keys(
                file_ids=file_ids, file_paths=file_paths, values=value
            )
        selected = await self._resolve_selected_context_file_selectors(entry)
        self._extend_unique(file_ids, selected["file_ids"])
        for value in selected["file_paths"]:
            self._append_file_path_variants(file_paths, value)
        selected_attachment_ids = selected["attachment_ids"]
        attachment_ids.extend(
            item for item in selected_attachment_ids if item not in attachment_ids
        )

        # The client may only send attachment_id. Resolve it before querying
        # files; otherwise the File row is invisible to the current turn.
        if attachment_ids and entry.project_id is not None:
            attachment_query = select(ConversationAttachment).where(
                ConversationAttachment.attachment_id.in_(
                    list(dict.fromkeys(attachment_ids))
                ),
                ConversationAttachment.project_id == int(entry.project_id),
            )
            if conversation is not None:
                attachment_query = attachment_query.where(
                    ConversationAttachment.conversation_pk_id == conversation.id
                )
            attachment_result = await self.db.execute(attachment_query)
            for attachment in attachment_result.scalars().all():
                if (
                    str(attachment.attachment_id) in current_turn_attachment_keys
                    and attachment.object_key
                ):
                    current_turn_attachment_keys.add(str(attachment.object_key))
                if attachment.file_id:
                    self._append_unique_string(file_ids, attachment.file_id)
                    attachment_id_by_file_id[str(attachment.file_id)] = str(
                        attachment.attachment_id
                    )
                self._append_file_path_variants(file_paths, attachment.object_key)

        selected_datasource_ids = set(selected["datasource_ids"])
        files: list[dict[str, Any]] = []
        datasource_file_refs = await self._build_datasource_workspace_file_refs(
            entry, datasource_ids=selected_datasource_ids
        )
        explicit_file_context = bool(
            file_ids
            or entry.attachments
            or (entry.structured_input or {}).get("attachments")
            or (entry.structured_input or {}).get("uploaded_file_datasources")
            or structured_params.get("uploaded_file_datasources")
            or selected["file_ids"]
            or selected["file_paths"]
        )
        has_file_filters = bool(file_ids or file_paths)
        if entry.project_id is not None and explicit_file_context and has_file_filters:
            conditions = [
                File.project_id == entry.project_id,
                File.is_active == True,
                File.deleted_at.is_(None),
            ]
            identity_conditions = []
            if file_ids:
                identity_conditions.append(File.file_id.in_(file_ids))
            if file_paths:
                path_values = []
                for value in file_paths:
                    self._append_file_path_variants(path_values, value)
                identity_conditions.append(File.file_path.in_(path_values))
            if identity_conditions:
                conditions.append(or_(*identity_conditions))
            result = await self.db.execute(
                select(File)
                .where(*conditions)
                .order_by(File.created_at.desc())
                # The filter is already project-scoped and explicit. Keep
                # older selected files addressable even when a conversation
                # has more than the recent-history attachment window.
                .limit(max(50, min(200, len(file_ids) + len(file_paths) + 20)))
            )
            for file in result.scalars().all():
                normalized_file_path = str(file.file_path or "").replace("\\", "/")
                source = "conversation_attachment"
                if (
                    str(file.file_id) in {str(value) for value in selected["file_ids"]}
                    or normalized_file_path in {
                        str(value).replace("\\", "/")
                        for value in selected["file_paths"]
                    }
                ):
                    source = "selected_context_file"
                files.append(
                    {
                        "file_id": file.file_id,
                        "module": file.module,
                        "entity_type": file.entity_type,
                        "entity_id": file.entity_id,
                        "file_name": file.file_name,
                        "file_type": file.file_type,
                        "file_size": file.file_size,
                        "file_path": file.file_path,
                        "object_key": file.file_path,
                        "attachment_id": attachment_id_by_file_id.get(
                            str(file.file_id)
                        ),
                        "checksum": file.checksum,
                        "version": file.version,
                        "metadata": file.extra_data or {},
                        "source": source,
                    }
                )
        # A KnowledgeSource can be persisted without a File row (for example,
        # imported legacy evidence). Keep a valid storage URI usable when the
        # physical file is still present.
        files.extend(
            await self._build_unregistered_selected_file_refs(
                entry=entry,
                # Include explicit attachment/file paths as well as selected
                # resource paths; legacy attachment rows may not have a File
                # record but can still point to a valid project object.
                file_paths=file_paths,
                known_paths={
                    str(item.get("file_path") or "").replace("\\", "/")
                    for item in files
                },
            )
        )
        raw_files = list(files)
        current_turn_attachments = self._build_current_turn_attachment_refs(
            entry=entry,
            files=raw_files,
            attachment_keys=current_turn_attachment_keys,
        )
        materialized_files = [
            self._materialize_workspace_file_reference(item, entry=entry)
            for item in raw_files
        ]
        materialized_files = [item for item in materialized_files if item]
        files = self._merge_workspace_file_refs(
            current_turn_attachments + datasource_file_refs + materialized_files
        )
        unreadable_files = [
            {
                key: item.get(key)
                for key in ("file_id", "file_name", "file_path", "read_error")
                if item.get(key) is not None
            }
            for item in files
            if item.get("read_error") or not item.get("read_path")
        ]
        file_by_id = {
            str(item.get("file_id")): item
            for item in files
            if item.get("file_id")
        }
        file_by_path = {
            str(item.get("object_key") or item.get("original_file_path") or "")
            .replace("\\", "/"): item
            for item in files
            if item.get("object_key") or item.get("original_file_path")
        }
        for attachment in attachments:
            ref = file_by_id.get(str(attachment.get("file_id") or ""))
            if ref is None:
                ref = file_by_path.get(
                    str(attachment.get("object_key") or "").replace("\\", "/")
                )
            if ref is not None:
                for key in (
                    "workspace_path",
                    "read_path",
                    "registration_path",
                    "registration_file_path",
                    "read_via_workspace",
                ):
                    if ref.get(key) is not None:
                        attachment[key] = ref[key]
        return {
            "readable_files": [
                {
                    key: item.get(key)
                    for key in (
                        "file_id",
                        "file_name",
                        "read_path",
                        "workspace_path",
                        "registration_path",
                        "source",
                    )
                    if item.get(key) is not None
                }
                for item in files
                if item.get("read_path")
            ],
            "unreadable_files": unreadable_files,
            "attachments": attachments,
            "files": files,
            "current_turn_attachments": current_turn_attachments,
            "current_turn_uploads_dir": (
                f"/inputs/turn_attachments/{entry.entry_id}"
                if current_turn_attachments
                else None
            ),
            "current_turn_file_count": len(current_turn_attachments),
            "registered_file_ids": file_ids,
        }

    async def _resolve_selected_context_file_selectors(
        self, entry: EntryEvent
    ) -> dict[str, list[Any]]:
        """Resolve @-selected resources into project-scoped file selectors.

        Context mentions are references, not files. Resolve only the selected
        source material/data source records so the Agent gets a concrete path
        without scanning the whole project storage tree.
        """
        result: dict[str, list[Any]] = {
            "file_ids": [],
            "file_paths": [],
            "attachment_ids": [],
            "datasource_ids": [],
        }
        if entry.project_id is None:
            return result
        refs: list[dict[str, Any]] = []
        structured = entry.structured_input or {}
        for key in ("datasource_id", "datasource_ids"):
            values = structured.get(key)
            values = values if isinstance(values, list) else [values]
            for value in values:
                datasource_id = _coerce_int(value)
                if (
                    datasource_id is not None
                    and datasource_id not in result["datasource_ids"]
                ):
                    result["datasource_ids"].append(datasource_id)
        for value in (
            structured.get("context_refs"),
            structured.get("contextRefs"),
            entry.page_context.get("context_refs")
            if isinstance(entry.page_context, dict)
            else None,
        ):
            if isinstance(value, list):
                refs.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                refs.append(value)
        for key in ("knowledge_source_id", "knowledge_source_ids"):
            values = structured.get(key)
            values = values if isinstance(values, list) else [values]
            for value in values:
                source_id = _coerce_int(value)
                if source_id is not None:
                    refs.append({"type": "source_material", "id": source_id})
        source_type = str(
            structured.get("source_type") or structured.get("source_kind") or ""
        ).strip().lower()
        if source_type in {"document", "document_source", "knowledge_document"}:
            source_id = _coerce_int(
                structured.get("source_id") or structured.get("knowledge_source_id")
            )
            if source_id is not None:
                refs.append({"type": "source_material", "id": source_id})

        def add_selector(key: str, value: Any) -> None:
            text = str(value or "").strip()
            if not text:
                return
            if text not in result[key]:
                result[key].append(text)

        for ref in refs:
            resource_type = str(ref.get("type") or "").strip().lower()
            if resource_type in {"datasource", "data_source"}:
                datasource_id = _coerce_int(ref.get("id"))
                if datasource_id is not None and datasource_id not in result["datasource_ids"]:
                    result["datasource_ids"].append(datasource_id)
                continue
            resource_id = str(ref.get("id") or "").strip()
            if resource_type in {"file", "attachment", "source_file"}:
                if resource_type == "attachment":
                    add_selector("attachment_ids", resource_id)
                else:
                    add_selector("file_ids", resource_id)
                continue
            if resource_type == "artifact":
                # Registered workspace outputs use an artifact presentation but
                # keep their canonical File id. ArtifactItem ids are resolved
                # separately by _build_artifact_pack.
                if resource_id.startswith("file_"):
                    add_selector("file_ids", resource_id)
                continue
            if resource_type not in {
                "source_material",
                "knowledge_source",
            }:
                continue

            if resource_type in {"source_material", "knowledge_source"}:
                source_id = _coerce_int(
                    ref.get("id")
                )
                if source_id is None:
                    continue
                from app.models.knowledge_v2 import KnowledgeSource

                source = await self.db.scalar(
                    select(KnowledgeSource).where(
                        KnowledgeSource.id == source_id,
                        KnowledgeSource.project_id == int(entry.project_id),
                    )
                )
                if source is None:
                    continue
                add_selector("file_paths", source.source_uri)
                for kind, selector in self._nested_selector_values(
                    source.metadata_json or {}
                ):
                    add_selector(kind, selector)
        return result

    @staticmethod
    def _nested_selector_values(value: Any) -> list[tuple[str, str]]:
        selectors: list[tuple[str, str]] = []
        if isinstance(value, dict):
            for key, item in value.items():
                normalized = str(key or "").strip().lower()
                if normalized in {"file_id", "fileid"} and item:
                    selectors.append(("file_ids", str(item)))
                elif normalized in {"file_ids", "fileids"}:
                    values = item if isinstance(item, list) else [item]
                    selectors.extend(("file_ids", str(item)) for item in values if item)
                elif normalized in {"attachment_id", "attachmentid"} and item:
                    selectors.append(("attachment_ids", str(item)))
                elif normalized in {
                    "file_path",
                    "filepath",
                    "object_key",
                    "objectkey",
                    "source_uri",
                    "sourceuri",
                    "workspace_path",
                    "workspacepath",
                    "workspace_object_key",
                    "workspaceobjectkey",
                } and item:
                    selectors.append(("file_paths", str(item)))
                else:
                    selectors.extend(HarnessContextAssembler._nested_selector_values(item))
        elif isinstance(value, list):
            for item in value:
                selectors.extend(HarnessContextAssembler._nested_selector_values(item))
        return selectors

    async def _build_unregistered_selected_file_refs(
        self,
        *,
        entry: EntryEvent,
        file_paths: list[str],
        known_paths: set[str],
    ) -> list[dict[str, Any]]:
        if entry.project_id is None:
            return []
        storage_root = self._storage_root()
        refs: list[dict[str, Any]] = []
        seen: set[str] = set()
        attachment_by_path: dict[str, dict[str, Any]] = {}
        structured = entry.structured_input or {}
        for value in (
            entry.attachments,
            structured.get("attachments"),
            structured.get("files"),
        ):
            values = value if isinstance(value, list) else [value]
            for item in values:
                if not isinstance(item, dict):
                    continue
                path = str(
                    item.get("file_path") or item.get("object_key") or ""
                ).replace("\\", "/").strip()
                if path:
                    attachment_by_path[path] = item
        for raw_path in file_paths:
            normalized = str(raw_path or "").replace("\\", "/").strip()
            if not normalized or normalized in known_paths or normalized in seen:
                continue
            source_path = self._resolve_storage_file_path(
                normalized, storage_root, project_id=entry.project_id,
                conversation_id=entry.conversation_id,
            )
            if source_path is None:
                identity = attachment_by_path.get(normalized) or {}
                refs.append(
                    {
                        "file_id": identity.get("file_id"),
                        "attachment_id": identity.get("attachment_id"),
                        "file_name": Path(normalized).name or normalized,
                        "file_path": normalized,
                        "object_key": normalized,
                        "source": "selected_context_file",
                        "read_error": "源文件不存在或不属于当前项目",
                    }
                )
                seen.add(normalized)
                continue
            seen.add(normalized)
            identity = attachment_by_path.get(normalized) or {}
            refs.append(
                {
                    "file_id": identity.get("file_id"),
                    "attachment_id": identity.get("attachment_id"),
                    "file_name": source_path.name,
                    "file_type": source_path.suffix.lstrip(".") or "unknown",
                    "file_size": source_path.stat().st_size,
                    "file_path": normalized,
                    "object_key": normalized,
                    "source": "selected_context_file",
                }
            )
        return refs

    def _materialize_workspace_file_reference(
        self, file: dict[str, Any], *, entry: EntryEvent
    ) -> dict[str, Any]:
        if entry.project_id is None:
            return file
        storage_root = self._storage_root()
        workspace_root = resolve_workspace_root(entry.project_id, entry.conversation_id)
        original_path = file.get("original_file_path") or file.get("file_path") or file.get("object_key")
        source_path = self._resolve_storage_file_path(
            original_path, storage_root, project_id=entry.project_id,
            conversation_id=entry.conversation_id,
        )
        if source_path is None:
            return {
                **file,
                "read_error": file.get("read_error")
                or "源文件不存在或当前 Worker 无法访问",
            }
        try:
            relative = source_path.relative_to(workspace_root).as_posix()
        except ValueError:
            relative = ""
        if relative and (
            relative.startswith("uploads/")
            or relative.startswith("inputs/")
            or relative.startswith("work/")
            or relative.startswith("artifacts/")
        ):
            return {
                **file,
                "original_file_path": str(original_path),
                "file_path": relative,
                "workspace_path": relative,
                "read_path": f"/{relative}",
                "read_via_workspace": True,
                "source": file.get("source") or "workspace_file",
            }

        target_name = self._safe_workspace_file_name(
            file.get("file_name") or source_path.name,
            prefix=str(file.get("file_id") or entry.entry_id),
        )
        target_path = (workspace_root / "uploads" / target_name).resolve()
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            self._stage_file(
                source_path,
                target_path,
                checksum=str(file.get("checksum") or "") or None,
            )
            relative = target_path.relative_to(workspace_root).as_posix()
            return {
                **file,
                "original_file_path": str(original_path),
                "file_path": relative,
                "workspace_path": relative,
                "read_path": f"/{relative}",
                "read_via_workspace": True,
                "registration_path": relative,
                "registration_file_path": relative,
                "source": file.get("source") or "selected_context_file",
            }
        except (OSError, ValueError):
            return {
                **file,
                "read_error": "无法将文件镜像到当前项目工作区",
            }

    @staticmethod
    def _merge_workspace_file_refs(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in files:
            key = str(
                item.get("file_id")
                or item.get("datasource_id")
                or item.get("read_path")
                or item.get("file_path")
                or ""
            )
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            merged.append(item)
        return merged

    @staticmethod
    def _safe_workspace_file_name(value: Any, *, prefix: str) -> str:
        raw = Path(str(value or "file")).name
        safe = "".join(
            ch if ch.isalnum() or ch in {".", "_", "-"} else "_" for ch in raw
        ).strip("._")
        safe = safe or "file"
        safe_prefix = "".join(
            ch if ch.isalnum() or ch in {".", "_", "-"} else "_"
            for ch in str(prefix or "file")
        ).strip("._") or "file"
        return f"{safe_prefix}_{safe}"

    @staticmethod
    def _stage_file(
        source_path: Path, target_path: Path, *, checksum: str | None = None
    ) -> str:
        """把一个已存在的文件落到工作区，返回落地方式（``hardlink``/``copied``/``reused``/``in_place``）。

        2026-09-16 改（会话 conv_855eff367f33 复盘）：
        - 以前是无条件 ``shutil.copy2``：一个 2.2GB 的附件上传就要再拷一份 2.2GB，worker 卡在
          装配阶段被判定 lease 过期，工作区只留下 **半份文件**（截断的 xqzl），后续轮次
          于是"只找到两个文件"。
        - 现在：同一个 inode 或大小/校验和一致 → 直接复用（不搬数据）；大文件优先
          ``os.link`` 硬链接（同卷 O(1)、不占额外空间，路径仍在工作区里，沙箱照常可读）；
          小文件仍走真实拷贝（便宜，且 Agent 万一改写输入文件也不会动到源文件）。
        - 任何落地都先写**临时名**、校验大小后再 ``os.replace`` 原子改名：读者永远不会看到
          半份文件，中断只会留下一个待清理的临时文件。
        """
        source = Path(source_path).resolve()
        target = Path(target_path).resolve()
        if source == target:
            return "in_place"
        source_stat = source.stat()
        if target.exists():
            target_stat = target.stat()
            if (
                target_stat.st_ino == source_stat.st_ino
                and target_stat.st_dev == source_stat.st_dev
            ):
                return "reused"
            if (
                target_stat.st_size == source_stat.st_size
                and target_stat.st_mtime_ns == source_stat.st_mtime_ns
            ):
                return "reused"
            if checksum and _file_sha256(target) == checksum:
                return "reused"
            # 大小/校验不一致 → 可能是上次被打断留下的半份文件，重新落地（os.replace 会覆盖）
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_path = target.with_name(
            f".{target.name}.staging-{os.getpid()}-{uuid4().hex[:8]}"
        )
        strategy = "copied"
        try:
            if source_stat.st_size >= ATTACHMENT_HARDLINK_MIN_BYTES:
                try:
                    os.link(source, temp_path)
                    strategy = "hardlink"
                except OSError:
                    strategy = "copied"
            if strategy == "copied":
                shutil.copy2(source, temp_path)
            staged_stat = temp_path.stat()
            if staged_stat.st_size != source_stat.st_size:
                raise OSError(
                    f"落盘大小不一致：期望 {source_stat.st_size}，实际 {staged_stat.st_size}"
                )
            os.replace(temp_path, target)
            return strategy
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _storage_root() -> Path:
        configured = str(getattr(settings, "FILE_STORAGE_PATH", "") or "").strip()
        environment_root = str(os.getenv("STORAGE_ROOT") or "").strip()
        if environment_root:
            return Path(environment_root).expanduser().resolve()
        return Path(configured or "storage").expanduser().resolve()

    def _current_turn_attachment_keys(self, entry: EntryEvent) -> set[str]:
        keys: set[str] = set()
        candidates: list[Any] = []
        candidates.extend(entry.attachments or [])
        structured = entry.structured_input or {}
        params = structured.get("params")
        params = params if isinstance(params, dict) else {}
        for source in (
            structured.get("attachments"),
            structured.get("files"),
            structured.get("uploaded_file_datasources"),
            params.get("uploaded_file_datasources"),
        ):
            if isinstance(source, list):
                candidates.extend(source)
        for item in candidates:
            if not isinstance(item, dict):
                continue
            for key in ("attachment_id", "file_id", "object_key"):
                value = item.get(key)
                if value:
                    keys.add(str(value))
        return keys

    def _build_current_turn_attachment_refs(
        self,
        *,
        entry: EntryEvent,
        files: list[dict[str, Any]],
        attachment_keys: set[str],
    ) -> list[dict[str, Any]]:
        if entry.project_id is None or not attachment_keys:
            return []
        storage_root = self._storage_root()
        workspace_root = resolve_workspace_root(entry.project_id, entry.conversation_id)
        turn_dir = workspace_root / "inputs" / "turn_attachments" / entry.entry_id
        uploads_dir = workspace_root / "uploads"
        current: list[dict[str, Any]] = []
        seen: set[str] = set()
        for file in files:
            identifiers = {
                str(file.get("file_id") or ""),
                str(file.get("attachment_id") or ""),
                str(file.get("file_path") or ""),
                str(file.get("object_key") or ""),
            }
            if not (attachment_keys & {item for item in identifiers if item}):
                continue
            source_path = self._resolve_storage_file_path(
                file.get("file_path"),
                storage_root,
                project_id=entry.project_id,
                conversation_id=entry.conversation_id,
            )
            if source_path is None:
                # 源文件不在/不可达时以前是静默 continue：文件既不在上下文、也不会有日志。
                # 现在如实标成 unreadable，让模型知道「这轮少了一个文件」而不是自己猜。
                logger.warning(
                    "本轮附件源文件不可用 file_id=%s name=%s path=%s",
                    file.get("file_id"),
                    file.get("file_name"),
                    file.get("file_path"),
                )
                current.append(
                    {
                        **file,
                        "source": "current_turn_attachment",
                        "read_error": "源文件不存在或当前 Worker 无法访问",
                    }
                )
                continue
            file_id = str(file.get("file_id") or source_path)
            if file_id in seen:
                continue
            seen.add(file_id)
            target_name = self._safe_turn_attachment_name(
                file.get("file_name"), len(current) + 1
            )
            target_path = (turn_dir / target_name).resolve()
            try:
                turn_dir.mkdir(parents=True, exist_ok=True)
                strategy = self._stage_file(
                    source_path,
                    target_path,
                    checksum=str(file.get("checksum") or "") or None,
                )
            except OSError as exc:
                # 以前这里 `continue`：文件既不在上下文里、也没有任何日志，Agent 只能靠猜，
                # 于是出现「上传了 3 个只找到 2 个」。现在如实上报为 unreadable，让模型知道缺什么。
                logger.warning(
                    "本轮附件未能落到工作区 file_id=%s name=%s err=%s",
                    file.get("file_id"),
                    file.get("file_name"),
                    exc,
                )
                current.append(
                    {
                        **file,
                        "source": "current_turn_attachment",
                        "read_error": f"本轮附件未能在工作区就绪：{exc}"[:300],
                    }
                )
                continue
            if strategy == "copied":
                logger.info(
                    "本轮附件已复制到工作区 file_id=%s name=%s size=%s",
                    file.get("file_id"),
                    file.get("file_name"),
                    source_path.stat().st_size,
                )
            workspace_path = str(target_path.relative_to(workspace_root)).replace(
                "\\", "/"
            )
            registration_path = self._resolve_workspace_registration_path(
                file=file,
                source_path=source_path,
                storage_root=storage_root,
                workspace_root=workspace_root,
                uploads_dir=uploads_dir,
                target_name=target_name,
            )
            current.append(
                {
                    **file,
                    "workspace_path": workspace_path,
                    "file_path": workspace_path,
                    "read_path": f"/{workspace_path}",
                    "registration_path": registration_path,
                    "registration_file_path": registration_path,
                    "source": "current_turn_attachment",
                }
            )
        return current

    def _resolve_workspace_registration_path(
        self,
        *,
        file: dict[str, Any],
        source_path: Path,
        storage_root: Path,
        workspace_root: Path,
        uploads_dir: Path,
        target_name: str,
    ) -> str | None:
        metadata = (
            file.get("metadata") if isinstance(file.get("metadata"), dict) else {}
        )
        for value in (
            file.get("workspace_path"),
            file.get("workspace_object_key"),
            metadata.get("workspace_path"),
            metadata.get("workspace_object_key"),
        ):
            workspace_path = self._workspace_upload_relative_path(
                value,
                storage_root=storage_root,
                workspace_root=workspace_root,
            )
            if workspace_path:
                return workspace_path

        workspace_path = self._workspace_upload_relative_path(
            str(source_path),
            storage_root=storage_root,
            workspace_root=workspace_root,
        )
        if workspace_path:
            return workspace_path

        target_path = (uploads_dir / target_name).resolve()
        try:
            uploads_dir.mkdir(parents=True, exist_ok=True)
            self._stage_file(
                source_path,
                target_path,
                checksum=str(file.get("checksum") or "") or None,
            )
            return str(target_path.relative_to(workspace_root)).replace("\\", "/")
        except OSError as exc:
            logger.warning(
                "工作区落盘失败（%s -> %s）：%s",
                source_path,
                target_path,
                exc,
            )
            return None

    def _workspace_upload_relative_path(
        self,
        value: Any,
        *,
        storage_root: Path,
        workspace_root: Path,
    ) -> str | None:
        raw = str(value or "").replace("\\", "/").strip()
        if not raw:
            return None
        candidates = [Path(raw)]
        if not Path(raw).is_absolute():
            candidates.append(storage_root / raw)
            candidates.append(workspace_root / raw)
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
                relative = resolved.relative_to(workspace_root).as_posix()
            except (OSError, ValueError):
                continue
            if (
                relative.startswith("uploads/")
                and resolved.exists()
                and resolved.is_file()
            ):
                return relative
        if raw.startswith("uploads/"):
            candidate = (workspace_root / raw).resolve()
            try:
                if candidate.exists() and candidate.is_file():
                    return raw
            except OSError:
                return None
        marker = "/workspace/uploads/"
        if marker in raw:
            tail = raw.split(marker, 1)[1]
            candidate = (workspace_root / "uploads" / tail).resolve()
            try:
                if candidate.exists() and candidate.is_file():
                    return f"uploads/{tail}"
            except OSError:
                return None
        return None

    def _resolve_storage_file_path(
        self,
        value: Any,
        storage_root: Path,
        *,
        project_id: int | None = None,
        conversation_id: str | None = None,
    ) -> Path | None:
        file_path = str(value or "").replace("\\", "/").strip()
        if not file_path:
            return None
        source_path = Path(file_path)
        project_root = (
            storage_root / str(project_id)
            if project_id is not None
            else storage_root
        ).resolve()
        # 候选顺序：显式项目级路径 → 本会话工作区（上传/附件按轮拷进来的副本就在这里）
        # → 项目共享/历史工作区（存量文件的兜底；AI 自己的工作区根不是它，读不到别人的生成物）。
        candidates: list[Path] = []
        if source_path.is_absolute():
            candidates.append(source_path)
        else:
            candidates.append(project_root / source_path)
            if project_id is not None and conversation_id:
                candidates.append(
                    resolve_workspace_root(project_id, conversation_id) / source_path
                )
            candidates.append(project_workspace_root(project_id) / source_path if project_id is not None else storage_root / source_path)
            parts = source_path.parts
            if project_id is not None and parts and str(parts[0]) == str(project_id):
                candidates.insert(0, storage_root / source_path)
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
                resolved.relative_to(project_root)
                if resolved.exists() and resolved.is_file():
                    return resolved
            except (OSError, ValueError):
                continue
        return None

    def _safe_turn_attachment_name(self, value: Any, index: int) -> str:
        raw = Path(str(value or f"attachment_{index}")).name
        safe = "".join(
            ch if ch.isalnum() or ch in {".", "_", "-"} else "_" for ch in raw
        ).strip("._")
        return safe or f"attachment_{index}"

    async def _build_datasource_workspace_file_refs(
        self, entry: EntryEvent, *, datasource_ids: set[int] | None = None
    ) -> list[dict[str, Any]]:
        """Expose the current file datasource as a workspace-relative read path.

        DeepAgents file and shell/workspace tools are sandboxed to the project
        workspace. Data access uploads live under the governed storage tree, so
        the runtime mirrors only the explicitly selected datasource file into
        workspace/uploads and gives the model that relative path.
        """
        if entry.project_id is None:
            return []
        structured = entry.structured_input or {}
        selected_ids = set(datasource_ids or set())

        def add_datasource_id(value: Any) -> None:
            try:
                parsed = int(value)
            except (TypeError, ValueError):
                return
            if parsed > 0:
                selected_ids.add(parsed)

        add_datasource_id(structured.get("datasource_id"))
        add_datasource_id(structured.get("data_source_id"))
        for container in (structured, entry.page_context or {}):
            for key in ("selected_datasources", "datasources"):
                values = container.get(key)
                values = values if isinstance(values, list) else [values]
                for item in values:
                    if isinstance(item, dict):
                        add_datasource_id(
                            item.get("datasource_id")
                            or item.get("data_source_id")
                            or item.get("id")
                        )
        if not selected_ids:
            return []
        result = await self.db.execute(
            select(DataSource).where(
                DataSource.id.in_(sorted(selected_ids)),
                DataSource.project_id == int(entry.project_id),
            )
        )
        datasources = result.scalars().all()
        storage_root = self._storage_root()
        workspace_root = resolve_workspace_root(entry.project_id, entry.conversation_id)
        upload_dir = workspace_root / "inputs" / "datasources"
        refs: list[dict[str, Any]] = []
        supported_types = {
            "excel",
            "csv",
            "json",
            "parquet",
            "txt",
            "doc",
            "docx",
            "pdf",
            "document_source",
        }
        for datasource in datasources:
            datasource_id_int = int(datasource.id)
            datasource_type = str(datasource.type or "").lower()
            if datasource_type not in supported_types:
                continue
            config = datasource.config or {}
            source_file = str(
                config.get("file_path")
                or config.get("object_key")
                or config.get("file")
                or ""
            ).replace("\\", "/").strip()
            if not source_file:
                continue
            source_path = self._resolve_storage_file_path(
                source_file,
                storage_root,
                project_id=entry.project_id,
                conversation_id=entry.conversation_id,
            )
            if source_path is None:
                continue
            checksum = None
            file_id = config.get("file_id")
            if file_id:
                file_record = await self.db.scalar(
                    select(File).where(
                        File.project_id == int(entry.project_id),
                        File.file_id == str(file_id),
                        File.is_active.is_(True),
                        File.deleted_at.is_(None),
                    )
                )
                if file_record is not None:
                    checksum = file_record.checksum
            try:
                upload_dir.mkdir(parents=True, exist_ok=True)
                suffix = source_path.suffix or f".{datasource_type}"
                target_name = f"datasource_{datasource_id_int}{suffix}"
                target_path = (upload_dir / target_name).resolve()
                self._stage_file(
                    source_path, target_path, checksum=checksum
                )
                workspace_path = target_path.relative_to(workspace_root).as_posix()
            except (OSError, ValueError) as exc:
                logger.warning(
                    "数据源文件未能落到工作区 datasource_id=%s err=%s",
                    datasource_id_int,
                    exc,
                )
                continue
            refs.append(
                {
                    "file_id": f"datasource:{datasource_id_int}",
                    "module": "data_access",
                    "entity_type": "datasource",
                    "entity_id": str(datasource_id_int),
                    "file_name": Path(
                        str(
                            config.get("filename")
                            or config.get("file_name")
                            or source_path.name
                        )
                    ).name,
                    "file_type": datasource_type,
                    "file_size": target_path.stat().st_size,
                    "original_file_path": source_file,
                    "file_path": workspace_path,
                    "object_key": source_file,
                    "workspace_path": workspace_path,
                    "read_path": f"/{workspace_path}",
                    "read_via_workspace": True,
                    "source": "datasource_file_mirror",
                    "datasource_id": datasource_id_int,
                    "metadata": {
                        "datasource_name": datasource.name,
                        "datasource_type": datasource.type,
                        "read_via_workspace": True,
                    },
                }
            )
        return refs

    async def _build_artifact_pack(self, entry: EntryEvent) -> dict[str, Any]:
        if entry.project_id is None:
            return {"bundles": [], "items": []}

        structured = entry.structured_input or {}
        artifact_item_ids: list[int] = []
        bundle_pk_ids: list[int] = []
        bundle_public_ids: list[str] = []

        def add_int(target: list[int], value: Any) -> None:
            values = value if isinstance(value, list) else [value]
            for candidate in values:
                parsed = _coerce_int(candidate)
                if parsed is not None and parsed > 0 and parsed not in target:
                    target.append(parsed)

        def add_bundle(value: Any) -> None:
            values = value if isinstance(value, list) else [value]
            for candidate in values:
                text = str(candidate or "").strip()
                if not text:
                    continue
                parsed = _coerce_int(text)
                if parsed is not None and parsed > 0:
                    if parsed not in bundle_pk_ids:
                        bundle_pk_ids.append(parsed)
                elif text not in bundle_public_ids:
                    bundle_public_ids.append(text)

        if entry.source in {"system_trigger", "scheduled_task"}:
            add_int(artifact_item_ids, structured.get("artifact_id"))
            add_int(artifact_item_ids, structured.get("artifact_ids"))
        add_bundle(structured.get("bundle_id"))
        add_bundle(structured.get("bundle_ids"))

        context_refs: list[dict[str, Any]] = []
        for value in (
            structured.get("context_refs"),
            structured.get("contextRefs"),
            entry.page_context.get("context_refs")
            if isinstance(entry.page_context, dict)
            else None,
        ):
            if isinstance(value, list):
                context_refs.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                context_refs.append(value)
        for ref in context_refs:
            if str(ref.get("type") or "").strip().lower() != "artifact":
                continue
            # Artifact-backed File rows are resolved by the file pack. Only
            # ArtifactItem identities belong in the artifact pack.
            resource_id = str(ref.get("id") or "").strip()
            if resource_id.startswith("file_"):
                continue
            add_int(
                artifact_item_ids,
                ref.get("id"),
            )

        datasource_id = structured.get("datasource_id")
        explicit_artifact_context = bool(
            datasource_id
            or artifact_item_ids
            or bundle_pk_ids
            or bundle_public_ids
        )
        if not explicit_artifact_context and not _env_flag(
            "AI_RUNTIME_LOAD_RECENT_ARTIFACTS"
        ):
            return {"bundles": [], "items": []}

        bundles_by_id: dict[int, ArtifactBundle] = {}
        selected_items_by_id: dict[int, ArtifactItem] = {}
        if artifact_item_ids:
            selected_result = await self.db.execute(
                select(ArtifactItem, ArtifactBundle)
                .join(ArtifactBundle, ArtifactItem.bundle_id == ArtifactBundle.id)
                .where(
                    ArtifactItem.id.in_(artifact_item_ids),
                    ArtifactBundle.project_id == int(entry.project_id),
                    ArtifactBundle.status == "completed",
                )
            )
            for item, bundle in selected_result.all():
                selected_items_by_id[int(item.id)] = item
                bundles_by_id[int(bundle.id)] = bundle

        should_load_bundle_scope = bool(
            datasource_id
            or bundle_pk_ids
            or bundle_public_ids
            or not artifact_item_ids
        )
        conditions = [ArtifactBundle.project_id == int(entry.project_id)]
        datasource_id_int = _coerce_int(datasource_id)
        if datasource_id_int is not None:
            conditions.append(ArtifactBundle.data_source_id == datasource_id_int)
        bundle_identity_conditions = []
        if bundle_pk_ids:
            bundle_identity_conditions.append(ArtifactBundle.id.in_(bundle_pk_ids))
        if bundle_public_ids:
            bundle_identity_conditions.append(ArtifactBundle.bundle_id.in_(bundle_public_ids))
        if bundle_identity_conditions:
            conditions.append(or_(*bundle_identity_conditions))
        if should_load_bundle_scope:
            bundle_scope_conditions = list(conditions)
            # 用户 2026-09-25：**自动**带进来的产物只给本会话，避免两个会话串读对方
            # 生成的方案/进度类产物；用户在界面上显式选中的产物（context_refs / bundle ids /
            # 数据源页上下文）不受此限。
            loads_recent_project_artifacts = not (
                datasource_id or bundle_pk_ids or bundle_public_ids
            )
            if loads_recent_project_artifacts and str(entry.conversation_id or "").strip():
                bundle_scope_conditions.append(
                    ArtifactBundle.conversation_id == str(entry.conversation_id).strip()
                )
            bundle_result = await self.db.execute(
                select(ArtifactBundle)
                .where(*bundle_scope_conditions)
                .order_by(ArtifactBundle.created_at.desc())
                .limit(10)
            )
            for bundle in bundle_result.scalars().all():
                bundles_by_id[int(bundle.id)] = bundle

        bundles = sorted(
            bundles_by_id.values(),
            key=lambda item: (
                item.created_at is not None,
                item.created_at,
                int(item.id or 0),
            ),
            reverse=True,
        )
        bundle_rows = [
            {
                "id": bundle.id,
                "bundle_id": bundle.bundle_id,
                "data_source_id": bundle.data_source_id,
                "analysis_run_id": bundle.analysis_run_id,
                "bundle_type": bundle.bundle_type,
                "status": bundle.status,
                "risk_level": bundle.risk_level,
                "recommended_next_action": bundle.recommended_next_action,
                "manifest_uri": bundle.manifest_uri,
                "summary": bundle.summary or {},
                "revision": bundle.revision,
            }
            for bundle in bundles
        ]
        bundle_ids = [bundle.id for bundle in bundles]
        item_rows: list[dict[str, Any]] = []
        if bundle_ids:
            items_by_id = dict(selected_items_by_id)
            if should_load_bundle_scope:
                item_result = await self.db.execute(
                    select(ArtifactItem)
                    .where(
                        ArtifactItem.bundle_id.in_(bundle_ids),
                        ArtifactItem.is_latest == True,
                    )
                    .order_by(ArtifactItem.created_at.desc())
                    .limit(30)
                )
                for item in item_result.scalars().all():
                    items_by_id[int(item.id)] = item
            bundle_by_pk = {int(bundle.id): bundle for bundle in bundles}
            for item in sorted(
                items_by_id.values(),
                key=lambda value: (
                    value.created_at is not None,
                    value.created_at,
                    int(value.id or 0),
                ),
                reverse=True,
            ):
                inline_summary = item.inline_summary or {}
                bundle = bundle_by_pk.get(int(item.bundle_id))
                file_name = str(
                    inline_summary.get("file_name")
                    or inline_summary.get("filename")
                    or Path(str(item.storage_uri or "artifact")).name
                    or f"artifact-{item.id}"
                )
                row = {
                    "artifact_id": item.id,
                    "bundle_pk_id": item.bundle_id,
                    "bundle_id": bundle.bundle_id if bundle is not None else None,
                    "artifact_type": item.artifact_type,
                    "artifact_version": item.artifact_version,
                    "storage_uri": item.storage_uri,
                    "mime_type": item.mime_type,
                    "content_size": item.content_size,
                    "file_name": file_name,
                    "inline_summary": inline_summary,
                    "workspace_path": inline_summary.get("workspace_path"),
                    "artifact_protocol": inline_summary.get("artifact_protocol"),
                }
                if int(item.id) in artifact_item_ids:
                    row.update(
                        await self._materialize_selected_artifact(
                            entry=entry,
                            item=item,
                            file_name=file_name,
                        )
                    )
                item_rows.append(row)
        return {"bundles": bundle_rows, "items": item_rows}

    async def _materialize_selected_artifact(
        self,
        *,
        entry: EntryEvent,
        item: ArtifactItem,
        file_name: str,
    ) -> dict[str, Any]:
        """Mirror one explicitly referenced artifact into this session's workspace."""
        try:
            source_path = object_storage_service.resolve_local_path(item.storage_uri)
            # 会话私有工作区（用户 2026-09-25）：显式引用的产物只拷进本会话，跨会话不共享。
            workspace_root = resolve_workspace_root(entry.project_id, entry.conversation_id)
            target_dir = (workspace_root / "inputs" / "artifacts").resolve()
            await asyncio.to_thread(target_dir.mkdir, parents=True, exist_ok=True)
            target_name = self._safe_workspace_file_name(
                file_name,
                prefix=f"artifact_{item.id}",
            )
            target_path = (target_dir / target_name).resolve()
            target_path.relative_to(target_dir)
            await asyncio.to_thread(
                self._stage_file,
                source_path,
                target_path,
                checksum=item.content_hash,
            )
            workspace_path = target_path.relative_to(workspace_root).as_posix()
            return {
                "workspace_path": workspace_path,
                "read_path": f"/{workspace_path}",
                "read_via_workspace": True,
                "source": "selected_context_artifact",
            }
        except (OSError, ValueError) as exc:
            return {
                "read_error": str(exc)[:300],
                "source": "selected_context_artifact",
            }

    async def _build_workspace_pack(self, entry: EntryEvent) -> dict[str, Any]:
        if entry.project_id is None:
            return {"workspace_root": None, "directories": []}
        # 会话私有工作区（用户 2026-09-25）：目录清单的唯一事实源在 workspace_paths，
        # 这里只额外补本轮附件目录；别再在别处拼 "workspace" 路径。
        workspace_root = resolve_workspace_root(entry.project_id, entry.conversation_id)
        directories, workspace_errors = ensure_workspace_layout(workspace_root)
        turn_attachments_dir = f"inputs/turn_attachments/{entry.entry_id}"
        directories.append(turn_attachments_dir)
        try:
            (workspace_root / turn_attachments_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            workspace_errors.append({"directory": turn_attachments_dir, "error": str(exc)[:300]})
        agent_helper = self._ensure_agent_paths_module(workspace_root, entry)
        try:
            from services.sandbox.restricted_process_sandbox import (
                ALLOWED_IMPORTS_DEFAULT,
            )

            allowed_python_imports = sorted(ALLOWED_IMPORTS_DEFAULT)
        except Exception:
            allowed_python_imports = []
        env_contract = {
            "AGENT_WORKSPACE": str(workspace_root),
            "AGENT_INPUTS_DIR": str(workspace_root / "inputs"),
            "AGENT_TURN_UPLOADS_DIR": str(
                workspace_root / "inputs" / "turn_attachments" / entry.entry_id
            ),
            "AGENT_UPLOADS_DIR": str(workspace_root / "uploads"),
            "AGENT_WORK_DIR": str(workspace_root / "work"),
            "AGENT_SCRIPTS_DIR": str(workspace_root / "scripts"),
            "AGENT_INTERNAL_ARTIFACTS_DIR": str(
                workspace_root / "artifacts" / "internal"
            ),
            "AGENT_DELIVERABLES_DIR": str(
                workspace_root / "artifacts" / "deliverables"
            ),
        }
        if agent_helper:
            env_contract["PYTHONPATH"] = str(agent_helper.parent)
        return {
            "workspace_root": str(workspace_root),
            "workspace_ready": not workspace_errors,
            "workspace_errors": workspace_errors,
            "virtual_root": "/",
            "inputs_dir": "/inputs",
            "current_turn_uploads_dir": f"/inputs/turn_attachments/{entry.entry_id}",
            "uploads_dir": "/uploads",
            "work_dir": "/work",
            "scripts_dir": "/scripts",
            "internal_artifacts_dir": "/artifacts/internal",
            "deliverables_dir": "/artifacts/deliverables",
            "artifact_delivery": {
                "protocol": "governed_artifact_v1",
                "deliverables_dir": "/artifacts/deliverables",
                "required_ref_fields": [
                    "artifact_id",
                    "artifact_group_id",
                    "artifact_type",
                    "title",
                    "summary",
                    "file_name",
                    "mime_type",
                    "content_size",
                    "workspace_path",
                    "preview_url",
                    "download_url",
                    "artifact_protocol",
                ],
                "grouping_rule": "同一份用户交付物的多个文件共享 artifact_group_id",
            },
            "directories": directories,
            "read_policy": "workspace_only",
            "write_policy": "workspace_only",
            "path_policy": {
                "preferred": "deepagents_virtual_path",
                "readable_dirs": [
                    "inputs/",
                    "uploads/",
                    "work/",
                    "scripts/",
                    "artifacts/",
                    "temp/",
                ],
                "writable_dirs": [
                    "work/",
                    "scripts/",
                    "artifacts/internal/",
                    "artifacts/deliverables/",
                    "temp/",
                ],
                "virtual_absolute_prefixes": [
                    "/inputs/",
                    "/uploads/",
                    "/work/",
                    "/scripts/",
                    "/artifacts/",
                    "/temp/",
                ],
                "forbidden": [
                    "absolute_system_paths",
                    "path_traversal",
                    "environment_secrets",
                    "project_external_files",
                ],
            },
            "scope": {
                "isolation": "conversation",
                "note": (
                    "工作区按项目 + 会话两级隔离（用户 2026-09-25）：本会话的 /work、/scripts、/outputs、"
                    "/artifacts/* 只属于本会话，其它会话看不到、你也看不到其它会话写的文件；"
                    "/inputs、/uploads 里的用户上传件、数据源文件、知识素材是项目级共享资产，由平台按需挂载到本会话。"
                    "跨会话复用交付物走产物/资料库（用户在界面上选择后挂进本会话 /inputs/artifacts/）。"
                ),
                "shared_project_inputs": ["inputs/", "uploads/"],
                "conversation_private": [
                    "work/",
                    "scripts/",
                    "outputs/",
                    "artifacts/",
                    "temp/",
                ],
            },
            "path_contract": (
                "不要根据文件名猜路径，先使用 file_context.readable_files[].read_path；"
                f"本轮上传的附件优先读取 /inputs/turn_attachments/{entry.entry_id}，通常以其中的 read_path 为准；"
                "/uploads 可能包含同一会话历史附件或用户选择的知识素材，不要把历史同名文件当成本轮上传。"
                "DeepAgents 文件工具使用 /inputs、/uploads、/work、/scripts、/artifacts/internal、"
                "/artifacts/deliverables 等虚拟路径；execute/Python 脚本不能直接使用这些虚拟绝对路径，必须使用相对路径、"
                "AGENT_* 环境变量或 agent_paths 模块定位真实目录。禁止扫描 /app/storage、其他项目目录或**其他会话的工作区目录**"
                "来寻找本轮文件；别的会话写过的方案/进度类文件不存在于你的工作区。"
            ),
            "script_runtime": {
                "language": "python",
                "current_directory": "project_workspace",
                "os": platform.system(),
                "platform": platform.platform(),
                "containerized": _looks_containerized(),
                "env_contract": env_contract,
                "agent_paths_module": {
                    "import_name": "agent_paths",
                    "file_path": str(agent_helper) if agent_helper else "",
                    "helper_dir": str(agent_helper.parent) if agent_helper else "",
                },
                "allowed_imports": allowed_python_imports,
                "blocked_operations": [
                    "subprocess",
                    "network_requests",
                    "os_system",
                    "eval_exec_compile",
                    "file_or_directory_delete",
                    "fork_multiprocessing_threading",
                    "secrets_or_environment_dump",
                ],
            },
        }

    @staticmethod
    def _ensure_agent_paths_module(
        workspace_root: Path, entry: EntryEvent
    ) -> Path | None:
        helper_dir = workspace_root / "work" / ".agent"
        helper_path = helper_dir / "agent_paths.py"
        try:
            helper_dir.mkdir(parents=True, exist_ok=True)
            helper_path.write_text(
                "\n".join(
                    [
                        '"""Helpers for DeepAgents workspace file processing scripts."""',
                        "from __future__ import annotations",
                        "",
                        "import os",
                        "from pathlib import Path",
                        "",
                        "",
                        "def _path(name: str) -> Path:",
                        "    return Path(os.environ[name]).resolve()",
                        "",
                        "",
                        "def workspace_dir() -> Path:",
                        "    return _path('AGENT_WORKSPACE')",
                        "",
                        "",
                        "def inputs_dir() -> Path:",
                        "    return _path('AGENT_INPUTS_DIR')",
                        "",
                        "",
                        "def turn_uploads_dir() -> Path:",
                        "    return _path('AGENT_TURN_UPLOADS_DIR')",
                        "",
                        "",
                        "def uploads_dir() -> Path:",
                        "    return _path('AGENT_UPLOADS_DIR')",
                        "",
                        "",
                        "def work_dir() -> Path:",
                        "    return _path('AGENT_WORK_DIR')",
                        "",
                        "",
                        "def scripts_dir() -> Path:",
                        "    return _path('AGENT_SCRIPTS_DIR')",
                        "",
                        "",
                        "def internal_artifacts_dir() -> Path:",
                        "    return _path('AGENT_INTERNAL_ARTIFACTS_DIR')",
                        "",
                        "",
                        "def deliverables_dir() -> Path:",
                        "    return _path('AGENT_DELIVERABLES_DIR')",
                        "",
                        "",
                        "def current_turn_files(pattern: str = '*') -> list[Path]:",
                        "    return sorted(path for path in turn_uploads_dir().glob(pattern) if path.is_file())",
                        "",
                        "",
                        f"ENTRY_ID = {entry.entry_id!r}",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            return helper_path
        except OSError:
            return None

    async def _build_memory_pack(
        self,
        entry: EntryEvent,
        conversation_pack: dict[str, Any],
        skill_pack: dict[str, Any],
    ) -> dict[str, Any]:
        messages = (
            conversation_pack.get("messages")
            if isinstance(conversation_pack, dict)
            else []
        )
        recent_messages = messages[-8:] if isinstance(messages, list) else []
        query = entry.user_input or entry.content or entry.action or ""
        if not _should_retrieve_memory(entry, skill_pack, query):
            return _empty_memory_pack(
                entry,
                conversation_pack,
                query=query,
                skipped_reason="not_requested_on_hot_path",
            )
        domain = None
        rule_refs = (
            skill_pack.get("rule_refs") if isinstance(skill_pack, dict) else None
        )
        if isinstance(rule_refs, list) and rule_refs:
            domain = str(rule_refs[0])
        items: list[dict[str, Any]] = []
        summary: dict[str, Any] = {}
        dimensions = _memory_dimensions(entry, skill_pack, query)
        try:
            retriever = MultiDimensionMemoryRetriever(self.db)
            result = await retriever.search(
                query_text=query,
                dimensions=dimensions,
                domain=domain,
                limit=_memory_limit(query),
                project_id=entry.project_id,
                user_id=entry.user_id,
                session_id=(
                    entry.conversation_id
                    if MemoryDimension.SESSION in dimensions
                    else None
                ),
            )
            if result.total == 0 and (
                _env_flag("AI_RUNTIME_MEMORY_EMPTY_QUERY_FALLBACK")
                or _should_fallback_to_recent_memory(entry, skill_pack)
            ):
                result = await retriever.search(
                    query_text="",
                    dimensions=dimensions,
                    domain=domain,
                    limit=_memory_limit(query),
                    project_id=entry.project_id,
                    user_id=entry.user_id,
                    session_id=(
                        entry.conversation_id
                        if MemoryDimension.SESSION in dimensions
                        else None
                    ),
                )
            items = [
                {
                    "id": item.id,
                    "dimension": item.dimension.value,
                    "memory_type": item.memory_type.value,
                    "domain": item.domain,
                    "content": item.content,
                    "metadata": item.metadata,
                }
                for item in result.memories
            ]
            summary = {
                "total": result.total,
                "dimension_breakdown": result.dimension_breakdown,
            }
        except Exception as exc:
            summary = {"total": 0, "error": str(exc)}
        runtime_items = await _runtime_memory_items(
            dimensions=dimensions,
            limit=_memory_limit(query),
            project_id=entry.project_id,
            user_id=entry.user_id,
            session_id=(
                entry.conversation_id if MemoryDimension.SESSION in dimensions else None
            ),
        )
        if runtime_items:
            existing_keys = {
                str(
                    item.get("id") or item.get("memory_id") or item.get("content") or ""
                )
                for item in items
            }
            for item in runtime_items:
                key = str(
                    item.get("id") or item.get("memory_id") or item.get("content") or ""
                )
                if key and key in existing_keys:
                    continue
                existing_keys.add(key)
                items.append(item)
            summary["runtime_store_total"] = len(runtime_items)
            summary["total"] = max(int(summary.get("total") or 0), len(items))
            breakdown = dict(summary.get("dimension_breakdown") or {})
            for item in runtime_items:
                dimension = str(item.get("dimension") or "runtime")
                breakdown[dimension] = int(breakdown.get(dimension) or 0) + 1
            summary["dimension_breakdown"] = breakdown
        return {
            "retrieval_order": ["session", "project", "user", "system", "case"],
            "query": query,
            "session": {
                "conversation_id": entry.conversation_id,
                "recent_messages": recent_messages,
                "current_summary": (
                    conversation_pack.get("current_summary")
                    if isinstance(conversation_pack, dict)
                    else None
                ),
            },
            "items": items,
            "summary": summary,
        }

    async def _build_goal_pack(self, entry: EntryEvent) -> dict[str, Any]:
        """把当前会话的持久目标（ConversationGoal）装入本轮上下文。

        对齐 DSH：目标随用户新消息变、随生随灭。每轮把当前 active 目标注入
        system prompt，让模型结合新语境判断「是否要 set 替换 objective / 继续
        当前目标」，而不是盲目沿用旧目标或盲目重建。
        """
        conversation_id = str(entry.conversation_id or "").strip()
        if not conversation_id:
            return {}
        try:
            result = await self.db.execute(
                select(ConversationGoal).where(
                    ConversationGoal.conversation_id == conversation_id
                )
            )
            goal = result.scalars().first()
        except Exception:
            return {}
        if goal is None:
            return {}
        return {
            "goal_id": goal.goal_id,
            "objective": goal.objective,
            "phase": str(goal.phase or ""),
            "stage": goal.stage,
            "revision": goal.revision,
            "rounds_started": goal.rounds_started,
            "max_goal_rounds": goal.max_goal_rounds,
            "blocked_reason": goal.blocked_reason,
        }

    def _extend_unique(self, target: list[str], values: Any) -> None:
        if not values:
            return
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list):
            return
        for value in values:
            if not value:
                continue
            key = str(value)
            if key not in target:
                target.append(key)

    def _extend_file_reference_keys(
        self,
        *,
        file_ids: list[str],
        file_paths: list[str],
        values: Any,
    ) -> None:
        if not values:
            return
        if isinstance(values, dict):
            candidates = [values]
        elif isinstance(values, list):
            candidates = [item for item in values if isinstance(item, dict)]
        else:
            return
        for item in candidates:
            for key in ("file_id", "fileId"):
                self._append_unique_string(file_ids, item.get(key))
            attachment_id = str(
                item.get("attachment_id") or item.get("attachmentId") or ""
            ).strip()
            if attachment_id.startswith("file_"):
                self._append_unique_string(file_ids, attachment_id)
            for key in (
                "file_path",
                "filePath",
                "object_key",
                "objectKey",
                "workspace_path",
                "workspacePath",
            ):
                self._append_file_path_variants(file_paths, item.get(key))

    def _append_file_path_variants(self, target: list[str], value: Any) -> None:
        raw = str(value or "").strip()
        if not raw:
            return
        self._append_unique_string(target, raw)
        self._append_unique_string(target, raw.replace("\\", "/"))
        self._append_unique_string(target, raw.replace("/", "\\"))

    @staticmethod
    def _append_unique_string(target: list[str], value: Any) -> None:
        if not value:
            return
        key = str(value).strip()
        if key and key not in target:
            target.append(key)

    @staticmethod
    def _unique_flat(groups: Any) -> list[str]:
        values: list[str] = []
        for group in groups or []:
            if isinstance(group, str):
                iterable = [group]
            else:
                iterable = group or []
            for item in iterable:
                if not item:
                    continue
                key = str(item)
                if key not in values:
                    values.append(key)
        return values

    @staticmethod
    def _merge_tool_policy(packages: list[Any]) -> dict[str, list[str]]:
        merged: dict[str, list[str]] = {
            "evidence": [],
            "draft": [],
            "commit": [],
            "utility": [],
        }
        for package in packages:
            policy = package.tool_policy or {}
            for layer, keys in policy.items():
                merged.setdefault(str(layer), [])
                for key in keys or []:
                    if key and key not in merged[str(layer)]:
                        merged[str(layer)].append(str(key))
        return {key: value for key, value in merged.items() if value}

    @staticmethod
    def _entry_tool_policy(
        entry: EntryEvent, packages: list[Any], fallback: dict[str, list[str]]
    ) -> dict[str, list[str]]:
        action = str(
            entry.action or (entry.structured_input or {}).get("action") or ""
        ).strip()
        requested_capability = str(
            (entry.structured_input or {}).get("requested_capability") or ""
        ).strip()
        candidates = [value for value in (action, requested_capability) if value]
        if not candidates:
            return dict(fallback)
        for package in packages:
            entry_policy = getattr(package, "entry_tool_policy", None) or {}
            if not isinstance(entry_policy, dict):
                continue
            for candidate in candidates:
                policy = entry_policy.get(candidate)
                if isinstance(policy, dict) and policy:
                    return {
                        str(layer): HarnessContextAssembler._unique_flat([keys])
                        for layer, keys in policy.items()
                        if keys
                    }
        primary_package = packages[0] if packages else None
        if (
            primary_package is not None
            and str(getattr(primary_package, "module", "") or "").strip()
            == "ontology_modeling"
            and action in set(getattr(primary_package, "entry_actions", None) or [])
        ):
            primary_policy = getattr(primary_package, "tool_policy", None) or {}
            if isinstance(primary_policy, dict) and primary_policy:
                return {
                    str(layer): HarnessContextAssembler._unique_flat([keys])
                    for layer, keys in primary_policy.items()
                    if keys
                }
        return dict(fallback)

    @staticmethod
    def _entry_tool_policy_active(entry: EntryEvent, packages: list[Any]) -> bool:
        action = str(
            entry.action or (entry.structured_input or {}).get("action") or ""
        ).strip()
        requested_capability = str(
            (entry.structured_input or {}).get("requested_capability") or ""
        ).strip()
        candidates = {value for value in (action, requested_capability) if value}
        if not candidates:
            return False
        primary_package = packages[0] if packages else None
        if (
            primary_package is not None
            and str(getattr(primary_package, "module", "") or "").strip()
            == "ontology_modeling"
            and action in set(getattr(primary_package, "entry_actions", None) or [])
        ):
            return True
        return any(
            bool(
                candidates.intersection(
                    set((getattr(package, "entry_tool_policy", None) or {}).keys())
                )
            )
            for package in packages
        )

    @staticmethod
    def _primary_output_contract(packages: list[Any]) -> dict[str, Any]:
        if not packages:
            return {}
        contract = packages[0].output_contract or {}
        return dict(contract) if isinstance(contract, dict) else {}

    @staticmethod
    def _indexed_output_contracts(packages: list[Any]) -> dict[str, Any]:
        return {
            package.skill_key: package.output_contract
            for package in packages
            if package.output_contract
        }

    @staticmethod
    def _output_contract_tool_contracts(packages: list[Any]) -> list[dict[str, Any]]:
        contracts: list[dict[str, Any]] = []
        for package in packages or []:
            output_contract = getattr(package, "output_contract", None)
            if not isinstance(output_contract, dict) or not output_contract:
                continue
            policy = getattr(package, "tool_policy", None) or {}
            trigger_tools = HarnessContextAssembler._unique_flat(
                [
                    policy.get("commit") if isinstance(policy, dict) else [],
                    policy.get("draft") if isinstance(policy, dict) else [],
                ]
            )
            contracts.append(
                {
                    "skill_key": getattr(package, "skill_key", None),
                    "output_contract": output_contract,
                    "trigger_tools": trigger_tools,
                }
            )
        return contracts

    def _build_context_summary(
        self,
        entry: EntryEvent,
        page_context_pack: dict[str, Any],
        *,
        conversation_pack: dict[str, Any],
        file_pack: dict[str, Any],
        artifact_pack: dict[str, Any],
        workspace_pack: dict[str, Any],
        skill_pack: dict[str, Any],
        tool_pack: dict[str, Any],
        rule_pack: dict[str, Any],
        memory_pack: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "entry_id": entry.entry_id,
            "action": entry.action,
            "module": entry.module,
            "stage": entry.stage,
            "project_id": entry.project_id,
            "datasource_id": entry.structured_input.get("datasource_id"),
            "context_refs": entry.structured_input.get("context_refs") or [],
            "page_context": page_context_pack,
            "conversation": {
                "message_count": conversation_pack.get("message_count", 0),
                "has_summary": bool(conversation_pack.get("current_summary")),
            },
            "file_context": {
                "attachment_count": len(file_pack.get("attachments") or []),
                "file_count": len(file_pack.get("files") or []),
            },
            "artifact_context": {
                "bundle_count": len(artifact_pack.get("bundles") or []),
                "item_count": len(artifact_pack.get("items") or []),
                "protocol": "governed_artifact_v1",
            },
            "workspace_context": {
                "workspace_root": workspace_pack.get("workspace_root"),
                "directories": list(workspace_pack.get("directories") or []),
                "artifact_delivery": dict(workspace_pack.get("artifact_delivery") or {}),
            },
            "skills": list(skill_pack.get("skill_keys") or []),
            "tools": list(tool_pack.get("tool_keys") or []),
            "rule_domains": list(rule_pack.get("rule_domains") or []),
            "memory_retrieval_order": list(memory_pack.get("retrieval_order") or []),
            "memory_item_count": len(memory_pack.get("items") or []),
        }

    @staticmethod
    def _truncate(text: str, max_chars: int) -> str:
        if len(text) <= max_chars:
            return text
        return text[: max_chars - 16] + "\n...<truncated>"


def _safe_conversation_summary(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    noisy_markers = (
        "我需要修正参数格式错误",
        "execution_context 需要是完整的 JSON 对象",
        "让我重新构造",
        "让我简化调用",
        "save_knowledge_candidates 返回显示本次提交 0 项",
    )
    if any(marker in text for marker in noisy_markers):
        return ""
    max_length = 1200
    return text if len(text) <= max_length else text[:max_length].rstrip() + "..."


def _env_flag(name: str, *, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _looks_containerized() -> bool:
    if Path("/.dockerenv").exists():
        return True
    try:
        cgroup = Path("/proc/1/cgroup")
        if cgroup.exists():
            text = cgroup.read_text(encoding="utf-8", errors="ignore").lower()
            return any(
                marker in text for marker in ("docker", "kubepods", "containerd")
            )
    except OSError:
        return False
    return False


def _context_cache_ttl_seconds(name: str, default: float) -> float:
    raw = os.getenv(name, str(default))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = default
    return max(0.0, min(value, 3600.0))


def _strip_frontmatter(text: str) -> str:
    normalized = str(text or "").lstrip("\ufeff")
    if not normalized.startswith("---"):
        return normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return normalized
    return parts[2].strip()


def _should_retrieve_memory(
    entry: EntryEvent, skill_pack: dict[str, Any], query: str
) -> bool:
    from app.config import settings as _settings
    if not bool(getattr(_settings, "MEMORY_ENABLED", False)):
        return False
    if _env_flag("AI_RUNTIME_ALWAYS_RETRIEVE_MEMORY"):
        return True
    structured = (
        entry.structured_input if isinstance(entry.structured_input, dict) else {}
    )
    if (
        structured.get("memory")
        or structured.get("memory_context")
        or structured.get("include_memory")
    ):
        return True
    if skill_pack.get("deepagents_memory_sources") or skill_pack.get("memory_profiles"):
        return True
    if entry.project_id is not None or entry.user_id is not None:
        if entry.module not in {"general_ai", "global_ai_workbench"}:
            return True
        if structured or entry.attachments or entry.page_context:
            return True
    text = str(query or "").strip()
    memory_markers = (
        "记住",
        "记忆",
        "偏好",
        "以后",
        "上次",
        "之前",
        "历史",
        "remember",
        "memory",
        "preference",
    )
    return bool(text and any(marker in text.lower() for marker in memory_markers))


def _memory_dimensions(
    entry: EntryEvent, skill_pack: dict[str, Any], query: str
) -> list[MemoryDimension]:
    structured = (
        entry.structured_input if isinstance(entry.structured_input, dict) else {}
    )
    explicit = bool(
        structured.get("memory")
        or structured.get("memory_context")
        or structured.get("include_memory")
        or _env_flag("AI_RUNTIME_FULL_MEMORY_RETRIEVAL")
    )
    text = str(query or "").strip().lower()
    asks_history = any(
        marker in text
        for marker in ("上次", "之前", "历史", "记忆", "remember", "history", "memory")
    )
    if explicit or asks_history:
        return [
            MemoryDimension.SESSION,
            MemoryDimension.PROJECT,
            MemoryDimension.USER,
            MemoryDimension.SYSTEM,
            MemoryDimension.CASE,
        ]
    return [MemoryDimension.PROJECT, MemoryDimension.USER, MemoryDimension.SYSTEM]


def _memory_limit(query: str) -> int:
    if _env_flag("AI_RUNTIME_FULL_MEMORY_RETRIEVAL"):
        return 10
    return 5 if len(str(query or "")) >= 12 else 3


def _should_fallback_to_recent_memory(
    entry: EntryEvent, skill_pack: dict[str, Any]
) -> bool:
    structured = (
        entry.structured_input if isinstance(entry.structured_input, dict) else {}
    )
    if (
        structured.get("memory")
        or structured.get("memory_context")
        or structured.get("include_memory")
    ):
        return True
    if skill_pack.get("memory_profiles") or skill_pack.get("deepagents_memory_sources"):
        return True
    if entry.page_context or entry.attachments:
        return bool(entry.project_id is not None or entry.user_id is not None)
    return bool(
        entry.project_id is not None
        and entry.module not in {"general_ai", "global_ai_workbench"}
    )


async def _runtime_memory_items(
    *,
    dimensions: list[MemoryDimension],
    limit: int,
    project_id: int | None,
    user_id: int | None,
    session_id: str | None,
) -> list[dict[str, Any]]:
    try:
        from services.memory.persistent_store import PersistentMemoryStore

        memories = await PersistentMemoryStore().search_runtime_store(
            dimensions=dimensions,
            user_id=user_id,
            project_id=project_id,
            session_id=session_id,
            limit=limit,
        )
    except Exception:
        return []
    return [
        {
            "id": item.get("memory_id") or item.get("id"),
            "dimension": item.get("dimension"),
            "memory_type": item.get("memory_type"),
            "domain": item.get("domain"),
            "content": item.get("content"),
            "metadata": item.get("metadata") or {},
        }
        for item in memories
        if item.get("content")
    ]


def _empty_memory_pack(
    entry: EntryEvent,
    conversation_pack: dict[str, Any],
    *,
    query: str,
    skipped_reason: str,
) -> dict[str, Any]:
    messages = (
        conversation_pack.get("messages") if isinstance(conversation_pack, dict) else []
    )
    recent_messages = messages[-8:] if isinstance(messages, list) else []
    return {
        "retrieval_order": ["session", "project", "user", "system", "case"],
        "query": query,
        "session": {
            "conversation_id": entry.conversation_id,
            "recent_messages": recent_messages,
            "current_summary": (
                conversation_pack.get("current_summary")
                if isinstance(conversation_pack, dict)
                else None
            ),
        },
        "items": [],
        "summary": {"total": 0, "skipped_reason": skipped_reason},
    }
