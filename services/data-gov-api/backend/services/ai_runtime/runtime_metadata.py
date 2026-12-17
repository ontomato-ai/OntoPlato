"""Stable LangChain runnable metadata owned by the platform runtime."""

from __future__ import annotations

from typing import Any

from services.ai_runtime.harness_context import HarnessSessionContext


def enrich_runnable_config(config: dict[str, Any], ctx: HarnessSessionContext) -> dict[str, Any]:
    enriched = dict(config)
    existing_tags = [str(item) for item in enriched.get("tags") or [] if item]
    tags = [
        "data-gov",
        "harness-agent",
        f"module:{ctx.module or 'unknown'}",
    ]
    skill_key = _first_skill_key(ctx)
    if skill_key:
        tags.append(f"skill:{skill_key}")
    enriched["tags"] = _unique([*existing_tags, *tags])

    metadata = dict(enriched.get("metadata") or {})
    metadata.update(
        {
            "conversation_id": ctx.session_id,
            "turn_id": ctx.turn_id,
            "source_message_id": ctx.entry.source_message_id or ctx.entry.entry_id,
            "execution_snapshot_id": ctx.execution_snapshot_id,
            "project_id": ctx.project_id,
            "user_id": ctx.user_id,
            "module": ctx.module,
            "stage": ctx.stage,
            "skill_key": skill_key,
            "skill_keys": _skill_keys(ctx),
            "available_tool_keys": _tool_keys(ctx),
            "source": ctx.entry.source,
        }
    )
    enriched["metadata"] = metadata
    return enriched


def _first_skill_key(ctx: HarnessSessionContext) -> str | None:
    keys = _skill_keys(ctx)
    if keys:
        return keys[0]
    candidates = _guidance_candidates(ctx)
    if candidates and isinstance(candidates[0], dict):
        value = candidates[0].get("skill_key")
        return str(value) if value else None
    return None


def _skill_keys(ctx: HarnessSessionContext) -> list[str]:
    skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
    keys = skill_pack.get("skill_keys") or skill_pack.get("selected_skill_keys") or []
    return [str(key) for key in keys if key] if keys else []


def _guidance_candidates(ctx: HarnessSessionContext) -> list[Any]:
    skill_pack = ctx.skill_pack if isinstance(ctx.skill_pack, dict) else {}
    candidates = skill_pack.get("guidance_candidates") or []
    return candidates if isinstance(candidates, list) else []


def _tool_keys(ctx: HarnessSessionContext) -> list[str]:
    tool_pack = ctx.tool_pack if isinstance(ctx.tool_pack, dict) else {}
    keys = tool_pack.get("tool_keys") or []
    return [str(key) for key in keys if key] if isinstance(keys, list) else []


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
