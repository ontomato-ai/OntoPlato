"""一键同步「本次变更」预览的纯函数装配。

三层语义必须分开陈述，避免误导用户：

- ``ontology``：**本体变更**——工作稿 vs 最近已发布候选（对象/属性/关系的增删改）。
  这是「我改了什么」，也是下游同步的唯一触发源；源侧 DDL 变更融合后同样落到这里。
- ``target_structure``：**目标收敛动作**——本次会对目标系统做哪些结构增删改。
  MySQL/PostgreSQL 走建表/补列/删列/改类型/外键的真实 diff（能力比 M3 更全）；
  M3 只在它支持的能力范围内给出动作，不支持的项以 ``capability_notes`` 说明。
- ``data_impact``：**数据行影响**——每个对象/关系本次会写多少条、目标现有多少条。

本模块只做装配与文案，所有 I/O（读目标库、算 M3 diff）由调用方完成后传入。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

# 各目标类型在「结构收敛」上的能力边界，用于向用户解释「为什么没有这一项」。
_TARGET_CAPABILITY_NOTES: dict[str, list[str]] = {
    "m3": [
        "M3 不支持修改字段类型（需 drop column + add column 会丢数据），类型不一致会在预检直接阻断。",
        "M3 不支持类重命名；字段重命名依赖目标端实现，平台按需触发。",
        "M3 删类会先清空该类全部对象数据再 drop class（不可逆）；关系边没有独立删边语句。",
    ],
    "mysql": [
        "MySQL 支持建表、补列、删列、删表、外键增补；不支持列重命名以外的类型原地变更（类型变更按破坏性变更门禁处理）。",
        "删表/删列只针对「上次本平台同步发布过」的对象，不会触碰库里其它系统的表。",
    ],
    "postgresql": [
        "PostgreSQL 支持建表、补列、删列、删表、外键增补；类型变更按破坏性变更门禁处理。",
        "删表/删列只针对「上次本平台同步发布过」的对象，不会触碰库里其它系统的表。",
    ],
}


def _as_list(value: Any) -> list[Any]:
    return [item for item in value if isinstance(item, (dict, str))] if isinstance(value, list) else []


def _name_of(item: Any, *keys: str) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in keys:
            value = str(item.get(key) or "").strip()
            if value:
                return value
    return ""


def _brief_attribute(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {"name": _name_of(item)}
    before = item.get("before") if isinstance(item.get("before"), dict) else {}
    after = item.get("after") if isinstance(item.get("after"), dict) else {}
    return {
        "name": _name_of(item, "attr_key", "field_name", "attribute_key", "name", "name_en"),
        "entity_key": _name_of(item, "entity_key", "class_name"),
        "before": before or None,
        "after": after or None,
        "data_type": item.get("data_type") or item.get("type") or after.get("data_type"),
    }


def ontology_change_preview(publication_plan: dict[str, Any] | None) -> dict[str, Any]:
    """本体变更（工作稿 vs 本次同步的已发布版本）。无变更时 ``has_changes`` 为 False。

    ``available`` 区分「读了但没有变更」与「根本没有发布计划可比」——两者文案完全不同，
    前端不能靠 ``has_changes`` 兼作可得性判断（那会把「无变更」误报成「读不到」）。

    数据来源分两份（真机缺陷 2026-09-20，项目 226）：
    - ``draft_structure_changes``：**展示口径**——工作稿相对本次同步版本的差异，
      也就是"还有哪些改动没发布、本次不会同步"。没有新改动时就是 0 项。
    - ``structure_changes``：**执行口径**——被同步版本相对其上一版的差异，
      驱动数据收窄判定（``structure_change_impact``）。它会在之后每次同步里
      重复出现（"本版相对上一版改了什么"），不能拿来当"本次有没有变更"展示。
    老计划没有 ``draft_structure_changes`` 时退回执行口径，并在文案里标明基线。
    """
    if not isinstance(publication_plan, dict) or not publication_plan:
        return {
            "available": False,
            "reason": "本次预检没有可用的发布计划，无法比对本体变更。",
            "has_changes": False,
            "objects": {"added": [], "removed": [], "renamed": []},
            "attributes": {"added": [], "removed": [], "renamed": [], "type_changed": []},
            "relationships": {"added": [], "removed": [], "renamed": []},
            "counts": {},
        }
    ontology = (publication_plan or {}).get("ontology") if isinstance((publication_plan or {}).get("ontology"), dict) else {}
    execution_changes = ontology.get("structure_changes") if isinstance(ontology.get("structure_changes"), dict) else {}
    draft_changes = ontology.get("draft_structure_changes") if isinstance(ontology.get("draft_structure_changes"), dict) else None
    baseline_version = str(ontology.get("draft_changes_baseline") or "").strip()
    if draft_changes is not None:
        changes = draft_changes
        object_renames = draft_changes.get("object_renamed") if isinstance(draft_changes.get("object_renamed"), dict) else {}
        attribute_renames = draft_changes.get("attribute_renamed") if isinstance(draft_changes.get("attribute_renamed"), dict) else {}
        baseline_label = (
            f"工作稿相对本次同步版本 {baseline_version}；未发布的改动不会进入本次同步"
            if baseline_version
            else "工作稿相对本次同步版本；未发布的改动不会进入本次同步"
        )
    else:
        changes = execution_changes
        object_renames = ontology.get("object_renames") if isinstance(ontology.get("object_renames"), dict) else {}
        attribute_renames = ontology.get("attribute_renames") if isinstance(ontology.get("attribute_renames"), dict) else {}
        baseline_label = "本次同步版本相对其上一个已发布版本（历史计划口径）"

    def _assemble(changes: dict, object_renames: dict, attribute_renames: dict) -> dict:
        objects = {
            "added": _as_list(changes.get("object_added")),
            "removed": _as_list(changes.get("object_removed")),
            "renamed": [
                {"from": str(old), "to": str(new)}
                for old, new in object_renames.items()
            ] or _as_list(changes.get("object_renamed")),
        }
        attributes = {
            "added": [_brief_attribute(item) for item in _as_list(changes.get("attribute_added"))],
            "removed": [_brief_attribute(item) for item in _as_list(changes.get("attribute_removed"))],
            "renamed": [
                {"entity_key": str(entity), "from": str(old), "to": str(new)}
                for entity, renames in attribute_renames.items()
                if isinstance(renames, dict)
                for old, new in renames.items()
            ] or [_brief_attribute(item) for item in _as_list(changes.get("attribute_renamed"))],
            "type_changed": [_brief_attribute(item) for item in _as_list(changes.get("attribute_type_changed"))],
        }
        relationships = {
            "added": _as_list(changes.get("relationship_added")),
            "removed": _as_list(changes.get("relationship_removed")),
            "renamed": _as_list(changes.get("relationship_renamed")),
        }
        counts = {
            "object_added": len(objects["added"]),
            "object_removed": len(objects["removed"]),
            "object_renamed": len(objects["renamed"]),
            "attribute_added": len(attributes["added"]),
            "attribute_removed": len(attributes["removed"]),
            "attribute_renamed": len(attributes["renamed"]),
            "attribute_type_changed": len(attributes["type_changed"]),
            "relationship_added": len(relationships["added"]),
            "relationship_removed": len(relationships["removed"]),
            "relationship_renamed": len(relationships["renamed"]),
        }
        return {
            "has_changes": any(counts.values()),
            "objects": objects,
            "attributes": attributes,
            "relationships": relationships,
            "counts": counts,
        }

    assembled = _assemble(changes, object_renames, attribute_renames)
    payload = {
        "available": True,
        # 注意：这里没有变更 ≠ 本次不写数据；全量同步仍会重写所选对象的全部行。
        "baseline": baseline_label,
        **assembled,
    }
    if draft_changes is not None:
        # 「本版相对上一版改了什么」（发布说明口径）也要能在同步页看到：
        # 它解释了 data-sync 为什么按"纯删除/只写受影响类"收窄数据范围，
        # 但**不代表本次还有改动**，因此单独一块、单独标基线。
        execution_object_renames = ontology.get("object_renames") if isinstance(ontology.get("object_renames"), dict) else {}
        execution_attribute_renames = ontology.get("attribute_renames") if isinstance(ontology.get("attribute_renames"), dict) else {}
        execution_assembled = _assemble(
            execution_changes, execution_object_renames, execution_attribute_renames
        )
        version_baseline = str(ontology.get("structure_changes_baseline") or "").strip()
        payload["version_changes"] = {
            "available": True,
            "baseline": (
                f"本次同步版本相对上一版的变更（{version_baseline}），发布说明口径；不代表本次还有改动"
                if version_baseline
                else "本次同步版本相对上一版的变更，发布说明口径；不代表本次还有改动"
            ),
            **execution_assembled,
        }
    return payload


def m3_structure_preview(ontology_diff: dict[str, Any] | None) -> dict[str, Any]:
    """M3 目标结构收敛动作（来自 ``build_ontology_diff``，只读、不执行）。"""
    diff = ontology_diff if isinstance(ontology_diff, dict) else {}
    classes = diff.get("classes") if isinstance(diff.get("classes"), dict) else {}
    relations = diff.get("relations") if isinstance(diff.get("relations"), dict) else {}
    create_classes = []
    for item in _as_list(classes.get("added")):
        create_classes.append({
            "class": _name_of(item, "class_name", "name", "entity_key"),
            "alias": _name_of(item, "name_zh", "class_alias") or None,
            "fields": len(item.get("properties") or item.get("attributes") or []) if isinstance(item, dict) else 0,
        })
    drop_classes = [
        {"class": _name_of(item, "class_name", "name", "entity_key")}
        for item in _as_list(classes.get("removed"))
    ]
    modify_classes = []
    for entry in _as_list(classes.get("modified")):
        if not isinstance(entry, dict):
            continue
        local = entry.get("local") if isinstance(entry.get("local"), dict) else {}
        modify_classes.append({
            "class": _name_of(local, "class_name", "name", "entity_key"),
            "added_fields": [str(item.get("name") or "") for item in (entry.get("added_fields") or []) if isinstance(item, dict)],
            "removed_fields": [str(item.get("name") or "") for item in (entry.get("removed_fields") or []) if isinstance(item, dict)],
        })
    type_mismatches = []
    for entry in _as_list(classes.get("type_mismatches")):
        local = entry.get("local") if isinstance(entry, dict) and isinstance(entry.get("local"), dict) else {}
        type_mismatches.append({
            "class": _name_of(local, "class_name", "name", "entity_key"),
            "fields": [
                {"field": str(item.get("name") or ""), "local": item.get("local_type"), "remote": item.get("remote_type")}
                for item in (entry.get("fields") or [])
                if isinstance(item, dict)
            ],
        })
    create_relations = [{"edge": _name_of(item, "name", "edge_name")} for item in _as_list(relations.get("added"))]
    drop_relations = [{"edge": _name_of(item, "name", "edge_name")} for item in _as_list(relations.get("removed"))]
    summary = {
        "create_class": len(create_classes),
        "drop_class": len(drop_classes),
        "modify_class": len(modify_classes),
        "add_column": sum(len(item["added_fields"]) for item in modify_classes),
        "drop_column": sum(len(item["removed_fields"]) for item in modify_classes),
        "type_change": sum(len(item["fields"]) for item in type_mismatches),
        "create_relation": len(create_relations),
        "drop_relation": len(drop_relations),
    }
    return {
        "target_kind": "m3",
        "available": bool(diff),
        "summary": summary,
        "has_actions": any(summary.values()),
        "create_classes": create_classes,
        "drop_classes": drop_classes,
        "modify_classes": modify_classes,
        "type_mismatches": type_mismatches,
        "create_relations": create_relations,
        "drop_relations": drop_relations,
        "capability_notes": list(_TARGET_CAPABILITY_NOTES["m3"]),
    }


def sql_structure_preview(
    convergence: dict[str, Any] | None,
    target_kind: str,
    *,
    ddl_mode: str = "review",
) -> dict[str, Any]:
    """MySQL/PostgreSQL 目标结构收敛动作（来自 sink 的只读 preview，不执行）。

    ``ddl_mode`` 决定破坏性动作（删表/删列/改类型）**到底会不会执行**：
    只列动作不说门禁，会让用户以为删表已经发生/即将发生（review 是默认值，实际不执行）。
    """
    data = convergence if isinstance(convergence, dict) else {}
    mode = str(ddl_mode or "review").strip().lower()
    # auto 才执行破坏性 DDL；block 会阻断整次发布；review/ddl_only 只记录。
    destructive_applies = mode == "auto"
    create_tables = _as_list(data.get("create_tables"))
    drop_tables = _as_list(data.get("drop_tables"))
    add_columns = _as_list(data.get("add_columns"))
    drop_columns = _as_list(data.get("drop_columns"))
    rename_columns = _as_list(data.get("rename_columns"))
    rename_tables = _as_list(data.get("rename_tables"))
    type_changes = _as_list(data.get("type_changes"))
    add_foreign_keys = _as_list(data.get("add_foreign_keys"))
    summary = {
        "create_table": len(create_tables),
        "drop_table": len(drop_tables),
        "rename_table": len(rename_tables),
        "add_column": len(add_columns),
        "drop_column": len(drop_columns),
        "rename_column": len(rename_columns),
        "type_change": len(type_changes),
        "add_foreign_key": len(add_foreign_keys),
    }
    # 破坏性动作按门禁标注「是否会执行」，并把当前策略作为具体结论说出来。
    destructive_count = len(drop_tables) + len(drop_columns) + len(type_changes)
    gate_notes: list[str] = []
    if destructive_count:
        if mode == "auto":
            gate_notes.append(
                f"当前目标 DDL 策略为 auto：上面的删除/改类型（{destructive_count} 项）"
                "**会直接执行且不可逆**。"
            )
        elif mode == "block":
            gate_notes.append(
                f"当前目标 DDL 策略为 block：检测到 {destructive_count} 项破坏性结构差异，"
                "**本次发布会被阻断**，需先把策略改为 review 或 auto。"
            )
        else:
            gate_notes.append(
                f"当前目标 DDL 策略为 {mode}：上面的删除/改类型（{destructive_count} 项）"
                "**本次不会执行**，只会记为待处理差异；需要执行请把策略改成 auto。"
            )
    return {
        "target_kind": target_kind,
        "available": bool(data),
        "summary": summary,
        "has_actions": any(summary.values()),
        "ddl_mode": mode,
        # 破坏性动作（删表/删列/改类型）在当前策略下是否会真正执行。
        "destructive_applies": destructive_applies,
        "create_tables": create_tables,
        "drop_tables": drop_tables,
        "rename_tables": rename_tables,
        "add_columns": add_columns,
        "drop_columns": drop_columns,
        "rename_columns": rename_columns,
        "type_changes": type_changes,
        "add_foreign_keys": add_foreign_keys,
        "existing_table_count": data.get("existing_table_count"),
        "model_table_count": data.get("model_table_count"),
        "capability_notes": [*list(_TARGET_CAPABILITY_NOTES.get(target_kind, [])), *gate_notes],
    }


def data_impact_preview(
    data_scope: dict[str, Any] | None,
    *,
    target_row_counts: dict[str, int] | None = None,
    delete_mode: str = "block",
    scope_type: str = "full",
) -> dict[str, Any]:
    """数据行影响：每个对象/关系本次写入条数 + 目标现有条数。

    只给「全量口径」的确定数字：本次会写多少条、目标现在有多少条。
    「新增/更新/删除」的精确拆分需要拿源数据行与目标行逐条比对（预检阶段不读源数据），
    因此这里只按删除策略给出确定的删除说明，不编造拆分数字。
    """
    scope = data_scope if isinstance(data_scope, dict) else {}
    counts = target_row_counts if isinstance(target_row_counts, dict) else {}
    classes: list[dict[str, Any]] = []
    total_rows = 0
    relation_row_count = 0
    relation_rows_known = False
    for item in _as_list(scope.get("classes")):
        if not isinstance(item, dict):
            continue
        class_name = _name_of(item, "class_name", "entity_key")
        table_name = _name_of(item, "table_name") or class_name
        planned = int(item.get("row_count") or 0)
        relations = []
        for relation in _as_list(item.get("relations")):
            if not isinstance(relation, dict):
                continue
            raw_rows = relation.get("row_count")
            rows = int(raw_rows) if raw_rows is not None else None
            if rows is not None:
                relation_row_count += rows
                relation_rows_known = True
            relations.append({
                "relationship_key": _name_of(relation, "relationship_key", "edge_name"),
                "edge_name": _name_of(relation, "edge_name"),
                "alias": _name_of(relation, "edge_alias", "predicate_zh") or None,
                "from_class": _name_of(relation, "from_class"),
                "to_class": _name_of(relation, "to_class"),
                # 关系写入条数 = 两端对象在本次范围内的匹配结果，预检不读源数据时无法预知，
                # 这里如实给 None，绝不写成 0（0 会被读成「不写关系」）。
                "row_count": rows,
            })
        total_rows += planned
        classes.append({
            "class_name": class_name,
            "class_alias": _name_of(item, "class_alias", "name_zh") or None,
            "table_name": table_name,
            "planned_rows": planned,
            "target_rows": counts.get(table_name),
            "row_limit": int(item.get("row_limit") or 0) or None,
            "auto_carried": bool(item.get("auto_included") or item.get("auto_carried")),
            "relations": relations,
        })
    return {
        "available": bool(classes),
        "scope_type": scope_type,
        "delete_mode": delete_mode,
        "totals": {
            "class_count": len(classes),
            "planned_rows": total_rows,
            "relation_count": sum(len(item["relations"]) for item in classes),
            "relation_row_count": relation_row_count if relation_rows_known else None,
        },
        "classes": classes,
        "notes": [
            "对象条数为「本次将写入目标」的全量口径（按对象主键幂等 upsert），不代表「只写变动的行」。",
            "目标现有条数取自目标库当前快照；精确的增/改/删拆分请点「计算影响明细」按需逐行比对"
            "（预检本身不读源数据）。",
            "关系写入条数取决于关系两端对象在本次范围内的匹配结果，预检阶段无法预知（显示为未知）；"
            "该关系的承载对象行数可作上界参考。",
            "删除行只在目标删除策略允许时发生；当前策略为 "
            + ("block（不删除）" if delete_mode == "block" else delete_mode)
            + "。",
            *([] if scope_type != "full" else [
                "本次为全量范围：结构变更不会缩小写入范围，所选对象的每一行都会被重写一遍。"
            ]),
        ],
    }


def source_change_window_preview(
    window: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """源侧「数据变更窗口」的展示口径：水位字段、变更集行数、删除与覆盖边界。

    窗口事实由主服务随发布计划下发（只放确定性内容）；**渲染截止时刻**
    ``cutoff = now - safety_delay`` 在这里现场推导——计划 checksum 覆盖
    ``release_scope``，预检与执行两次装配必须逐字节一致，所以绝不能在计划里写 now()。
    """
    raw = dict(window or {}) if isinstance(window, dict) else {}
    if not raw:
        return {
            "available": False,
            "reason": "本次发布计划没有携带源侧变更窗口，无法给出水位与变更集口径。",
            "tables": [],
            "notes": [],
        }
    safety_delay = int(raw.get("safety_delay_seconds") or 0)
    moment = now or datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = moment - timedelta(seconds=safety_delay)
    tables = [
        {
            "table_name": str(item.get("table_name") or "").strip(),
            "insert": int(item.get("insert") or 0),
            "update": int(item.get("update") or 0),
            "delete": int(item.get("delete") or 0),
        }
        for item in _as_list(raw.get("tables"))
        if isinstance(item, dict) and str(item.get("table_name") or "").strip()
    ]
    totals = dict(raw.get("totals") or {}) if isinstance(raw.get("totals"), dict) else {}
    notes = [str(value) for value in _as_list(raw.get("notes")) if str(value).strip()]
    if raw.get("available"):
        notes.append(
            "变更集里没有出现的行不会被删除，也不会被回写成旧值——增量同步只处理变更集覆盖到的行。"
        )
        delete_count = int(totals.get("delete") or 0)
        if raw.get("delete_capability") is False:
            notes.append(
                f"删除策略 {raw.get('delete_mode') or 'block'}：源侧真实删除（CDC delete）不会下发，"
                f"目标有、变更集里没有的行保持原样（变更集识别到 {delete_count} 行）；"
                "「目标有、变更集没有」不等于删除，需要人工确认。"
            )
        else:
            notes.append(
                f"删除策略 {raw.get('delete_mode') or 'block'}：变更集里捕获到的 {delete_count} 行"
                " delete 事件会下发删除；窗口之外的删除留给下一轮。"
            )
        notes.append(
            f"展示截止时刻 {cutoff.isoformat(timespec='seconds')} 由「当前时间 − 安全延迟 {safety_delay} 秒」现场推导，"
            "此后的变更默认留给下一轮。"
        )
    return {
        "available": bool(raw.get("available")),
        "scope_type": str(raw.get("scope_type") or "full"),
        "data_mode": str(raw.get("data_mode") or "disabled"),
        "policy_revision": raw.get("policy_revision"),
        "watermark_field": raw.get("watermark_field"),
        "watermark_value": raw.get("watermark_value"),
        "window_start": raw.get("window_start"),
        "cutoff": cutoff.isoformat(timespec="seconds"),
        "overlap_seconds": int(raw.get("overlap_seconds") or 0),
        "safety_delay_seconds": safety_delay,
        "delete_mode": str(raw.get("delete_mode") or "block"),
        "delete_capability": raw.get("delete_capability"),
        "batch_id": raw.get("batch_id"),
        "batch_status": raw.get("batch_status"),
        "approval_status": raw.get("approval_status"),
        "batch_created_at": raw.get("batch_created_at"),
        "tables": tables,
        "totals": {
            "insert": int(totals.get("insert") or 0),
            "update": int(totals.get("update") or 0),
            "delete": int(totals.get("delete") or 0),
            "events": int(totals.get("events") or 0),
        },
        "notes": notes,
    }


_TARGET_LABELS: dict[str, str] = {
    "m3": "ONN/M3",
    "onn": "ONN/M3",
    "mysql": "MySQL",
    "postgresql": "PostgreSQL",
    "dm": "达梦",
    "dameng": "达梦",
}


def _target_action_labels(target_kind: str) -> dict[str, str]:
    """目标端的动作词：M3 说"类/字段/关系类型"，数据库说"表/列/外键"。"""
    if target_kind in {"m3", "onn"}:
        return {
            "object_add": "建类", "object_remove": "删类（先清空该类数据）", "object_rename": "类重命名",
            "attr_add": "补字段", "attr_remove": "删字段", "attr_rename": "字段重命名", "attr_type": "改字段类型",
            "relation_add": "建关系类型", "relation_remove": "删关系类型",
        }
    return {
        "object_add": "建表", "object_remove": "删表", "object_rename": "表重命名",
        "attr_add": "补列", "attr_remove": "删列", "attr_rename": "列重命名", "attr_type": "改列类型",
        "relation_add": "补外键 / 建关联表", "relation_remove": "删外键 / 删关联表",
    }


def sync_effect_preview(
    *,
    target_kind: str,
    ontology: dict[str, Any] | None,
    structure: dict[str, Any] | None,
    scope_type: str = "full",
    delete_mode: str = "block",
    data_scope_decision: dict[str, Any] | None = None,
    target_is_database: bool | None = None,
) -> dict[str, Any]:
    """「本次同步将发生什么」：按目标系统给出结构 / 对象数据 / 关系数据三组事实。

    用户要的不是"本体 diff 本身"，而是"这次同步会在**这个目标**上做什么"。
    不同目标的动作词、支持能力与门禁都不一样，所以同一份本体变更在这里必须
    按 target_kind 重新表述：

    - M3：不支持改字段类型、不支持类重命名（前者预检阻断，后者忽略）；
          删类是"先清空数据再 drop class"，不可逆；边没有独立删边语句。
    - MySQL/PostgreSQL：支持改列类型、表/列重命名；删表删列改类型受目标
      DDL 策略（ddl_mode）门禁，默认 review 只提示不执行。
    """
    kind = str(target_kind or "").strip().lower()
    labels = _target_action_labels(kind)
    counts = dict((ontology or {}).get("counts") or {})
    summary = dict((structure or {}).get("summary") or {})
    target_label = _TARGET_LABELS.get(kind, kind or "目标系统")
    is_m3 = kind in {"m3", "onn"}
    is_sql = bool(target_is_database) if target_is_database is not None else kind in {"mysql", "postgresql", "dm", "dameng"}

    def action(count: int, key: str) -> dict[str, Any] | None:
        if not count:
            return None
        return {"key": key, "label": labels[key], "count": count}

    structure_actions = [
        item
        for item in (
            action(summary.get("create_class") or summary.get("create_table") or 0, "object_add"),
            action(summary.get("drop_class") or summary.get("drop_table") or 0, "object_remove"),
            action(summary.get("rename_table") or 0, "object_rename"),
            action(summary.get("add_column") or 0, "attr_add"),
            action(summary.get("drop_column") or 0, "attr_remove"),
            action(summary.get("rename_column") or 0, "attr_rename"),
            action(summary.get("type_change") or 0, "attr_type"),
            action(summary.get("create_relation") or 0, "relation_add"),
            action(summary.get("drop_relation") or 0, "relation_remove"),
        )
        if item
    ]

    # 本体里发生、但该目标不支持的变更：必须显式说出来，否则用户会以为已经同步。
    unsupported: list[dict[str, Any]] = []
    if is_m3:
        if counts.get("attribute_type_changed"):
            unsupported.append({
                "key": "attr_type",
                "count": int(counts["attribute_type_changed"]),
                "label": "改字段类型",
                "reason": "M3 不支持修改字段类型；本次预检会直接阻断，需要换命名空间或改回原类型。",
            })
        if counts.get("object_renamed"):
            unsupported.append({
                "key": "object_rename",
                "count": int(counts["object_renamed"]),
                "label": "类重命名",
                "reason": "M3 不支持类重命名；平台不会改名，需要你确认目标端是否手工处理。",
            })

    notes: list[str] = []
    ontology_changed = any(int(value or 0) for value in counts.values())
    scope_decision = dict(data_scope_decision or {})
    # 「本次不写数据」已由统一叙事与对象数据组表达，这里不再重复第三遍；
    # 机器可见的原因仍在 release_scope_decision / data_scope_decision 里。
    # 「本体没改，但目标端还没有这些结构」是最容易被读成自相矛盾的情形：
    # 两层比的是不同基线（工作稿 vs 已发布候选 / 本次本体 vs 目标当前结构），必须讲明。
    if structure_actions and not ontology_changed:
        notes.append(
            f"本体相对最近已发布候选没有结构性变更，但 {target_label} 当前还没有这些结构："
            "本次会把它们补齐。两层比对基线不同——上面是「你改了什么」，这里是「目标还差什么」。"
        )
    if is_m3:
        notes.append(
            "M3 上：删类会先清空该类全部对象数据再 drop class（不可逆）；"
            "关系边没有独立删边语句，删除端点对象时边会随之消失。"
        )
    if is_sql:
        notes.append(
            "数据库目标上：删表/删列/改列类型属于破坏性 DDL，受目标同步策略的 DDL 策略门禁"
            "（auto 执行 / review 只提示 / block 阻断发布）；建表、补列、表与列重命名会立即执行。"
        )
        notes.append("删表/删列只针对「上次由本平台同步发布过」的对象，不会触碰库里其他系统的表。")
    # 「数据按全量口径、未变更的行也会重写一遍」已由对象数据组与统一叙事表达，
    # 这里不再重复第三遍；退回全量的具体原因由主服务的 release_scope_decision 给出。
    if delete_mode and str(delete_mode).strip().lower() == "block":
        notes.append("本次同步不会删除目标端多余的对象行（目标删除策略为 block）。")

    return {
        "target_kind": kind,
        "target_label": target_label,
        "available": bool((ontology or {}).get("available")) or bool((structure or {}).get("available")),
        "structure": {
            "changed": bool(structure_actions),
            "actions": structure_actions,
            "unsupported": unsupported,
            "has_unsupported": bool(unsupported),
            # 「读不到目标结构」与「目标结构与本体一致」是两件事：前者不能报成"不需要动作"。
            "readable": bool((structure or {}).get("available")),
            "unavailable_reason": (structure or {}).get("unavailable_reason") or "",
            # 对比基线必须随事实一起给出，否则用户会把"目标还差什么"读成"本体改了什么"。
            "baseline": f"本次本体 vs {target_label} 当前结构",
        },
        # 三处结构信息的对比基线（前端的层标题直接展示，避免看起来互相矛盾）。
        "baselines": {
            "ontology": "工作稿 vs 最近已发布候选",
            "structure": f"本次本体 vs {target_label} 当前结构",
            "data": "源侧变更集 vs 目标现有行" if is_sql or is_m3 else "",
        },
        "object_data": {
            "scope_type": str(scope_type or "full"),
            # skipped = 结构变更全是删除，数据步骤整步不执行：叙事与分组都不能再说"全量写入"。
            "mode": (
                "skipped"
                if scope_decision.get("skip_data")
                else (
                    "structure_only"
                    if scope_decision.get("structure_only")
                    else ("full_rewrite" if str(scope_type or "full").strip().lower() == "full" else "incremental")
                )
            ),
            "skipped": bool(
                scope_decision.get("skip_data") or scope_decision.get("structure_only")
            ),
            # 数据库目标专有：数据步骤仍会执行（结构收敛发生在它内部），但不写入任何行。
            "structure_only": bool(scope_decision.get("structure_only")),
            "objects_changed": int(counts.get("object_added") or 0) + int(counts.get("object_removed") or 0),
            # 条数一律以「同步对象与数据量」区块为准，这里不重复给数字。
            "note": (
                ""
                if scope_decision.get("skip_data")
                else "对象数据写入条数以「同步对象与数据量」区块为准。"
            ),
        },
        "relation_data": {
            "relations_changed": int(counts.get("relationship_added") or 0) + int(counts.get("relationship_removed") or 0),
            "carrier": "m3_edge" if is_m3 else ("link_table" if is_sql else "unknown"),
            "carrier_note": (
                "关系以 M3 关系边承载，条数取决于两端对象在本次范围内的匹配结果。"
                if is_m3
                else "关系以关联表 + 外键承载，条数取决于两端对象在本次范围内的匹配结果。"
            ),
        },
        "notes": notes,
    }


def build_change_preview(
    *,
    publication_plan: dict[str, Any] | None,
    data_scope: dict[str, Any] | None,
    target_kind: str,
    m3_diff: dict[str, Any] | None = None,
    sql_convergence: dict[str, Any] | None = None,
    target_row_counts: dict[str, int] | None = None,
    target_reason: str = "",
    delete_mode: str = "block",
    ddl_mode: str = "review",
    scope_type: str = "full",
    data_scope_decision: dict[str, Any] | None = None,
    target_is_database: bool | None = None,
) -> dict[str, Any]:
    """装配「本次变更」预览。任一层不可得时该层 ``available`` 为 False 并给出原因。"""
    ontology = ontology_change_preview(publication_plan)
    if target_kind in {"m3", "onn"}:
        structure = m3_structure_preview(m3_diff)
    elif target_is_database is True or (
        target_is_database is None and target_kind in {"mysql", "postgresql", "dm", "dameng"}
    ):
        structure = sql_structure_preview(sql_convergence, target_kind, ddl_mode=ddl_mode)
    else:
        structure = {"target_kind": target_kind, "available": False, "summary": {}, "has_actions": False}
    if target_reason:
        structure["unavailable_reason"] = target_reason
    impact = data_impact_preview(
        data_scope,
        target_row_counts=target_row_counts,
        delete_mode=delete_mode,
        scope_type=scope_type,
    )
    release_scope = (
        publication_plan.get("release_scope")
        if isinstance(publication_plan, dict) and isinstance(publication_plan.get("release_scope"), dict)
        else {}
    )
    return {
        "available": True,
        "ontology": ontology,
        "target_structure": structure,
        "data_impact": impact,
        # 「本次同步将发生什么」：按目标系统重述结构/对象数据/关系数据三组事实。
        "sync_effect": sync_effect_preview(
            target_kind=target_kind,
            ontology=ontology,
            structure=structure,
            scope_type=scope_type,
            delete_mode=delete_mode,
            data_scope_decision=data_scope_decision,
            target_is_database=target_is_database,
        ),
        # 源侧变更窗口：与同步策略 / 变更策略同一口径（水位、变更集行数、删除边界）。
        "source_change": source_change_window_preview(release_scope.get("source_change_window")),
    }


__all__ = [
    "build_change_preview",
    "data_impact_preview",
    "m3_structure_preview",
    "ontology_change_preview",
    "source_change_window_preview",
    "sql_structure_preview",
    "sync_effect_preview",
]


