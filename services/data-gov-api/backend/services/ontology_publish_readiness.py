"""发布检查（工作稿级）的唯一读取入口。

口径来源（不要另算一套）：
- 页面左栏「发布检查」/ 徽标 = workbench-checks 的版本化结果；后台复用同一聚合器。
- 工具/自查 = 下述实时聚合，绝不消费页面缓存；governance-todos 保留实时读取契约。
- 本体发布弹框里「版本与发布」的候选校验 = release validation snapshot + `publish_ontology_version` 预检。

本模块只做一件事：把工作稿级发布检查的聚合结果**原样**转成工具/自查可消费的精简结构。
`can_publish`、`blocking_count`、阻断项集合都直接取自页面同一实现（`build_governance_todos_payload`），
禁止在这里复制任何检查逻辑，否则又会出现「AI 说可以、页面说不行」的口径分裂（2026-10-19 真机）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

# 阻断项里对 AI 有用的字段（页面渲染字段不重复透传，避免工具结果过大）
# 2026-11-07：补 `blocking` / `ignored` —— 本体发布弹框里每条都带「阻断 / 建议」标记，
# AI 侧必须能逐条对齐同一标记，否则又会出现"AI 说的和用户看到的不是一份清单"。
_BLOCKING_ITEM_FIELDS = (
    "todo_key",
    "kind",
    "group",
    "category",
    "severity",
    "blocking",
    "ignored",
    "issue_kind",
    "title",
    "detail",
    "suggestion",
    "target_text",
    "targets",
    "locator",
    "actions",
    "scope_source_fields",
    "scope_source_tables",
    "identity_entities",
    "attribute_targets",
    "detail_rows",
    # 规则级明细（含 mapping_definition_id / 来源表 / 来源字段）：同一属性可能有多条映射，
    # 只给 `targets = 对象.属性` 时无法区分是哪条规则没通过（2026-11-07 真机项目 64：
    # AI 修了其中一条，另三条仍不通过，检查文案一字不变 → 被误判成"读旧快照"）。
    "mapping_targets",
)


def _compact_blocking_item(item: dict[str, Any]) -> dict[str, Any]:
    return {field: item.get(field) for field in _BLOCKING_ITEM_FIELDS}


async def read_publish_readiness(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    current_user: Any,
    include_ignored: bool = False,
) -> dict[str, Any]:
    """读取工作稿级发布检查结论（与页面 `governance-todos` 同源、只读）。

    `apply_read_repairs=False`：工具调用是只读的，不能让读修复顺手 commit。
    """
    from app.api.ontology.field_mapping import build_governance_todos_payload

    payload = await build_governance_todos_payload(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        include_ignored=include_ignored,
        fast=False,
        current_user=current_user,
        apply_read_repairs=False,
    )
    stats = dict(payload.get("stats") or {})
    items = list(payload.get("items") or [])
    raw_blocking_items = [
        item for item in items if item.get("blocking") and not item.get("ignored")
    ]
    raw_hint_items = [
        item for item in items if not item.get("blocking") and not item.get("ignored")
    ]
    blocking_items = [
        {**_compact_blocking_item(item), "blocking": True, "ignored": False}
        for item in raw_blocking_items
    ]
    hints = [
        {
            "todo_key": item.get("todo_key"),
            "kind": item.get("kind"),
            "issue_kind": item.get("issue_kind"),
            "title": item.get("title"),
            "detail": item.get("detail"),
            "suggestion": item.get("suggestion"),
            # 本体发布弹框里这些条目是「建议」：标记必须带出去，AI 不能当阻断处理
            "blocking": False,
            "blocks_version_publish": bool(item.get("blocks_version_publish", False)),
            "blocks_data_sync": bool(item.get("blocks_data_sync", False)),
            "realization": item.get("realization"),
            "next_actions": item.get("next_actions") or [],
            "targets": item.get("targets") or [],
            "relationships": item.get("relationships") or [],
            "ignored": False,
        }
        for item in raw_hint_items
    ]
    return {
        "authority": "workbench_publish_check",
        "source_endpoint": f"/v1/ontology/{int(ontology_id)}/governance-todos",
        "ontology_id": int(ontology_id),
        "can_publish": bool(stats.get("can_publish")),
        "blocking_count": int(payload.get("blocking_count") or 0),
        "pending_count": int(payload.get("count") or 0),
        "ignored_count": int(payload.get("ignored_count") or 0),
        "blocking_items": blocking_items,
        "hint_items": hints[:20],
        # 逐条清单的完整计数：hint_items 有 20 条展示上限，AI 据此知道有没有被截断，
        # 需要完整清单时按 next_step_hint 读取逐条明细。
        "item_count": len(items),
        "blocking_item_count": len(raw_blocking_items),
        "hint_item_count": len(raw_hint_items),
        "counts": payload.get("counts") or {},
        "stats": stats,
        "publish_steps": payload.get("publish_steps") or [],
        "next_step_hint": "工作稿可直接发布或暂存交接。需要核对已冻结版本时，请指定其候选 ID。",
    }
