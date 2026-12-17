"""对象身份表达式的类名 token 对齐（2026-11-06）。

背景（真机项目 56）：对象技术键从旧语义别名改为当前 `entity_key` 后，
`identity_rule.id_expression` 里的 `{namespace}_OldAlias:` 前缀没有跟着改；
M3 同步按当前类名推 nickname，RID 前缀仍是旧别名 →
`m3_object_rid_class_mismatch`，整批写出 0 行。

根因：`id_expression` 的类名前缀是一份**静态副本**，而对象技术键是事实源；
平台原有 `rename_entity` 只覆盖显式改名一条路，仓库写入 / 包导入 / AI 批量写入 /
历史数据都能绕过。本模块提供单一实现：

- `identity_class_token` / `normalized_identity_token`：技术键与 token 的互转；
- `replace_identity_class_token` / `rewrite_identity_json_class_tokens`：按旧键重写（兼容既有 rename）；
- `align_identity_expression_class_token`：按**当前** entity_key 纠正表达式（存量自愈用）；
- `align_entity_identity_class_tokens`：按项目/本体批量对齐（发布候选创建前收尾）。

口径：类名前缀不是业务语义，是技术派生值；确定性场景（表达式里只有一个不同类名 token）
自动改写；出现多个不同类名 token 时无法判断归属，返回 unresolved 交给上层报告，
绝不静默乱改。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

# 与发布/关系链路共用的身份表达式字段（递归重写时只碰这些键）。
IDENTITY_CLASS_TOKEN_FIELDS = (
    "id_expression",
    "identity_expression",
    "from_id_expression",
    "to_id_expression",
)

# `{namespace}_Class:` / `{master_data}_Class:` 里的类 token。
# 只匹配 `{...}_<Token>:` 形态，字段 token `{table.field}` 不在这个形态里，不会被误改。
_IDENTITY_CLASS_PREFIX_RE = re.compile(r"(\{[^{}]+\})_([A-Za-z0-9_]+)(?=:)")


def identity_class_token(entity_key: Any) -> str:
    """把 entity_key 渲染成身份表达式里的类 token（下划线分词 → 首字母大写拼接）。

    与 ``normalized_identity_token`` 互为逆（归一化后相等）：
    ``company_news`` → ``CompanyNews``；``process_route_v2`` → ``ProcessRouteV2``。
    """
    parts = [
        part
        for part in re.split(r"[^A-Za-z0-9]+", str(entity_key or "").strip())
        if part
    ]
    return "".join(part[:1].upper() + part[1:] for part in parts)


def normalized_identity_token(value: Any) -> str:
    """把类名/技术键归一化成可比较形式（CamelCase → snake_case，小写）。"""
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.rsplit("/", 1)[-1]
    text = text.split(":", 1)[0]
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return text.lower()


def replace_identity_class_token(
    expression: Any,
    old_entity_key: Any,
    new_entity_key: Any,
) -> Any:
    """把表达式里"归一化后等于旧类名"的类 token 换成新类名 token（显式 rename 用）。"""
    text = str(expression or "")
    if not text or ":" not in text:
        return expression
    old_token = normalized_identity_token(old_entity_key)
    new_token = identity_class_token(new_entity_key)
    if not old_token or not new_token or old_token == normalized_identity_token(new_token):
        return expression

    def replace(match: re.Match[str]) -> str:
        prefix, token = match.group(1), match.group(2)
        if normalized_identity_token(token) == old_token:
            return f"{prefix}_{new_token}"
        return match.group(0)

    return _IDENTITY_CLASS_PREFIX_RE.sub(replace, text)


def rewrite_identity_json_class_tokens(
    value: Any,
    old_entity_key: Any,
    new_entity_key: Any,
) -> tuple[Any, int]:
    """递归重写字典/列表里身份字段的类 token，返回 (新值, 改写条数)。"""
    changed = 0
    if isinstance(value, dict):
        updated: dict[Any, Any] = {}
        for key, item in value.items():
            if key in IDENTITY_CLASS_TOKEN_FIELDS and isinstance(item, str):
                replacement = replace_identity_class_token(
                    item, old_entity_key, new_entity_key
                )
                if replacement != item:
                    changed += 1
                updated[key] = replacement
                continue
            new_item, nested = rewrite_identity_json_class_tokens(
                item, old_entity_key, new_entity_key
            )
            changed += nested
            updated[key] = new_item
        return updated, changed
    if isinstance(value, list):
        updated_items = []
        for item in value:
            new_item, nested = rewrite_identity_json_class_tokens(
                item, old_entity_key, new_entity_key
            )
            changed += nested
            updated_items.append(new_item)
        return updated_items, changed
    return value, changed


def align_identity_expression_class_token(
    expression: Any,
    entity_key: Any,
) -> tuple[str, dict[str, Any] | None]:
    """按当前 entity_key 纠正身份表达式的类名前缀。

    - 表达式里没有 `{...}_Class:` 类 token（如纯 `hash_v1({t.f1},{t.f2})`）→ 原样返回；
    - 只有一个不同的类名 token → 自动改写为当前 entity_key 的 token；
    - 多个不同类名 token → 无法判断归属，原样返回并给出 unresolved 说明。

    返回 ``(新表达式, change_or_none)``；change 为 None 表示无需改写或无法改写。
    """
    text = str(expression or "")
    if not text or ":" not in text:
        return text, None
    matches = list(_IDENTITY_CLASS_PREFIX_RE.finditer(text))
    if not matches:
        return text, None
    tokens = {match.group(2) for match in matches}
    normalized_tokens = {normalized_identity_token(token) for token in tokens}
    expected_token = identity_class_token(entity_key)
    expected_normalized = normalized_identity_token(expected_token)
    if not expected_normalized:
        return text, None
    if normalized_tokens == {expected_normalized}:
        return text, None
    if len(normalized_tokens) > 1:
        return text, {
            "status": "unresolved",
            "reason": "identity_expression_multiple_class_tokens",
            "entity_key": str(entity_key or "").strip(),
            "tokens": sorted(normalized_tokens),
        }
    old_token = next(iter(tokens))

    def replace(match: re.Match[str]) -> str:
        prefix, token = match.group(1), match.group(2)
        if normalized_identity_token(token) == normalized_identity_token(old_token):
            return f"{prefix}_{expected_token}"
        return match.group(0)

    updated = _IDENTITY_CLASS_PREFIX_RE.sub(replace, text)
    if updated == text:
        return text, None
    return updated, {
        "status": "aligned",
        "entity_key": str(entity_key or "").strip(),
        "before_token": old_token,
        "after_token": expected_token,
    }


def align_identity_rule_to_entity(
    identity_rule: Any,
    entity_key: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """对齐一个 identity_rule 的 `id_expression`（其它字段原样保留）。

    返回 ``(rule, changes, unresolved)``；unresolved 表示表达式里出现多个不同类名 token，
    无法判断归属，交给上层报告/阻断，不能静默改。
    """
    if not isinstance(identity_rule, dict):
        return {}, [], []
    rule = dict(identity_rule)
    changes: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    expression = rule.get("id_expression")
    if isinstance(expression, str) and expression.strip():
        updated, change = align_identity_expression_class_token(expression, entity_key)
        if change and change.get("status") == "aligned":
            rule["id_expression"] = updated
            changes.append(change)
        elif change and change.get("status") == "unresolved":
            unresolved.append(change)
    return rule, changes, unresolved


def align_entity_payload_identity(
    source_refs: Any,
    entity_key: Any,
) -> tuple[Any, list[dict[str, Any]], list[dict[str, Any]]]:
    """对齐实体 payload 里顶层/嵌套 `identity_rule[*].id_expression`。

    只处理 source_refs 内嵌 identity_rule（写仓库前的规范承载）；
    返回 ``(新 source_refs, changes, unresolved)``。
    """
    changes: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    if isinstance(source_refs, dict):
        rule = source_refs.get("identity_rule")
        if isinstance(rule, dict):
            updated_rule, rule_changes, rule_unresolved = align_identity_rule_to_entity(
                rule, entity_key
            )
            unresolved.extend(rule_unresolved)
            if rule_changes:
                updated = dict(source_refs)
                updated["identity_rule"] = updated_rule
                changes.extend(rule_changes)
                return updated, changes, unresolved
        return source_refs, changes, unresolved
    if not isinstance(source_refs, list):
        return source_refs, changes, unresolved
    updated_refs: list[Any] = []
    for ref in source_refs:
        if not isinstance(ref, dict):
            updated_refs.append(ref)
            continue
        rule = ref.get("identity_rule")
        if not isinstance(rule, dict):
            updated_refs.append(ref)
            continue
        updated_rule, rule_changes, rule_unresolved = align_identity_rule_to_entity(
            rule, entity_key
        )
        unresolved.extend(rule_unresolved)
        if not rule_changes:
            updated_refs.append(ref)
            continue
        updated_ref = dict(ref)
        updated_ref["identity_rule"] = updated_rule
        updated_refs.append(updated_ref)
        changes.extend(rule_changes)
    return updated_refs, changes, unresolved


async def align_entity_identity_class_tokens(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    dry_run: bool = False,
) -> dict[str, Any]:
    """把项目/本体内所有对象身份表达式的类名 token 对齐到当前 entity_key。

    用于发布候选创建前的确定性收尾；只改 `source_refs[].identity_rule.id_expression`，
    不改对象技术键、不改字段引用。返回 ``{aligned_count, aligned, unresolved_count, unresolved}``。
    """
    from app.models import OntologyEntity

    rows = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    aligned: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for entity in rows:
        entity_key = str(getattr(entity, "entity_key", "") or "").strip()
        if not entity_key:
            continue
        source_refs = getattr(entity, "source_refs", None)
        updated_refs, changes, entity_unresolved = align_entity_payload_identity(
            source_refs, entity_key
        )
        if entity_unresolved:
            unresolved.extend(
                {
                    **item,
                    "entity_key": entity_key,
                }
                for item in entity_unresolved
            )
        if not changes:
            continue
        record = {
            "entity_key": entity_key,
            "changes": changes,
        }
        aligned.append(record)
        if not dry_run:
            entity.source_refs = updated_refs
    if aligned and not dry_run:
        await db.flush()
    return {
        "aligned_count": len(aligned),
        "aligned": aligned,
        "unresolved_count": len(unresolved),
        "unresolved": unresolved,
    }


__all__ = [
    "IDENTITY_CLASS_TOKEN_FIELDS",
    "align_entity_identity_class_tokens",
    "align_entity_payload_identity",
    "align_identity_expression_class_token",
    "align_identity_rule_to_entity",
    "identity_class_token",
    "normalized_identity_token",
    "replace_identity_class_token",
    "rewrite_identity_json_class_tokens",
]
