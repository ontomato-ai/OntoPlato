"""建模决策清单：**一份契约**，两个生产者（扫描判据 / AI 建议），一个裁决面（画布）。

口径与背景（2026-10-01 用户拍板"归一化"）：
- 平台本来有两套互不相认的"建议"——`services/manual_canvas_advice.py` 的**画布 AI 建议**
  （受控 LLM 产出：建议拆分/合并/忽略/对象候选，只在画布上上色打徽章）与本轮新增的
  **前置扫描**（确定性判据产出：排除候选/宽表/重叠簇/码表/机械可直映，只给 AI 工具、没有 UI）。
  两者回答的是同一个问题："这张表该建成对象、并进属性、只做关系依据，还是忽略"。
- 本模块把它收敛成**一份决策清单**，避免第三套词汇表：

  - **边界决策 `boundary`**：**直接复用写门禁已有的词表**
    （`boundary_decisions` 允许值：core_object / event_or_fact_object / enum_dictionary_merge /
    attribute_extension / relationship_evidence_only / technical_ignore）——这样清单里定稿的
    边界决策**就是**写门禁要求的那份 `object_decisions`，不必再翻译一次。
  - **结构处置 `actions`**：需要额外动作的判断（拆宽表/合并簇/身份规则/长文本结构化/
    语义补全/确认排除/关系语义）。这一轴是"要不要做某件事"，与"它是什么"分开。

- 清单是**提案**：`state` 默认 `proposed`；写不写、怎么写仍由人在画布上裁决（沿用 advise 的职责边界）。
- 生产规则**全部确定性**（零 LLM）；AI 建议作为第二个生产者按同一契约合并进来（同 target 合并证据）。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

DECISION_VERSION = "modeling_decisions/v1"

# 边界决策：与 `services/tools/adapters/ontology._object_boundary_decisions_by_table` 的允许值**逐字一致**
BOUNDARY_DECISIONS = (
    "core_object",
    "event_or_fact_object",
    "enum_dictionary_merge",
    "attribute_extension",
    "relationship_evidence_only",
    "technical_ignore",
)

# 结构处置：与扫描的 `needs[].judgment` 对齐
STRUCTURAL_ACTIONS = (
    "split_wide_table",
    "merge_cluster",
    "identity_rule",
    "embed_code_table",
    "text_structuring",
    "semantic_backfill",
    "relationship_semantics",
    "confirm_exclusion",
    # 以下两个来自画布 AI 建议（字段/属性粒度，扫描判据算不出来）
    "ignore_field",
    "derive_attribute",
)

SOURCES = ("scan", "advice", "human", "seed")
STATES = ("proposed", "accepted", "rejected", "deferred")

# 建议正文（`advise_manual_canvas` 的返回）里属于本契约的键：见 `advice_payload_from_result`
ADVICE_PAYLOAD_KEYS = (
    "objects",
    "splits",
    "merges",
    "ignored_tables",
    "ignored_fields",
    "derivations",
)

# 扫描信号 → 结构处置
SIGNAL_ACTIONS = {
    "A_WIDE_TABLE": "split_wide_table",
    "A_FIELD_OVERLAP_CLUSTER": "merge_cluster",
    "A_NO_PRIMARY_KEY": "identity_rule",
    "A_LONG_TEXT_COLUMN": "text_structuring",
    "A_COLUMNS_WITHOUT_COMMENT": "semantic_backfill",
    "A_COMMENT_NO_SEMANTIC_GAIN": "semantic_backfill",
    "A_NO_RELATION_EVIDENCE": "relationship_semantics",
}

# 扫描信号 → 边界决策（能直接判定的那些；判定不了的一律留空，交人/建议）
SIGNAL_BOUNDARIES = {
    "A_CODE_TABLE": "enum_dictionary_merge",
}

# "判断类型"里其实等价于**边界决策**的那些：进了边界就不再重复记成结构处置，
# 否则同一个意思会同时出现在两轴（清单读起来像两件事，实际是一件事）。
JUDGMENT_BOUNDARIES = {
    "embed_code_table": "enum_dictionary_merge",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _evidence(detail: str, *, kind: str = "machine", ref: str = "") -> dict[str, Any]:
    return {"type": kind, "detail": detail, "ref": ref}


def build_decisions_for_table(plan: Mapping[str, Any]) -> dict[str, Any]:
    """**纯函数**：一张表的扫描计划 → 一条决策（可同时带边界与多个处置）。"""
    plan = plan or {}
    datasource_id = int(plan.get("datasource_id") or 0)
    table_name = _text(plan.get("table_name"))
    disposition = _text(plan.get("disposition"))
    signals = [_text((item or {}).get("code")) for item in _as_list(plan.get("signals"))]
    evidence: list[dict[str, Any]] = []
    actions: list[str] = []
    boundary = ""

    for signal in signals:
        action = SIGNAL_ACTIONS.get(signal)
        if action and action not in actions:
            actions.append(action)
        mapped = SIGNAL_BOUNDARIES.get(signal)
        if mapped and not boundary:
            boundary = mapped

    # 高置信纯桥表只提出“关系依据”边界，不能被一表一对象的机械直映覆盖。
    # 普通疑似桥表仍交给业务裁决，不按名字/列数自动创建或删除对象。
    if any(isinstance(item, Mapping) and item.get("code") == "A_BRIDGE_TABLE"
           and item.get("strict_junction") is True
           and item.get("recommended_object_decision") == "relationship_evidence_only"
           for item in _as_list(plan.get("signals"))):
        boundary = "relationship_evidence_only"
        if "relationship_semantics" not in actions:
            actions.append("relationship_semantics")

    if disposition == "mechanical_direct":
        boundary = boundary or "core_object"
        if boundary == "core_object":
            evidence.append(_evidence(
                "判据：有主键、字段有注释、列数不宽、不与其它表字段重叠 → 可按来源表直接建为核心对象"
            ))
    elif disposition == "exclude_candidate":
        boundary = boundary or "technical_ignore"
        if "confirm_exclusion" not in actions:
            actions.append("confirm_exclusion")
        for reason in _as_list(plan.get("exclude_reasons")):
            evidence.append(_evidence(_text((reason or {}).get("message")) or "命中排除候选判据", ref=_text((reason or {}).get("code"))))

    for item in _as_list(plan.get("signals")):
        item = item or {}
        code = _text(item.get("code"))
        message = _text(item.get("message"))
        if message and code not in {"A_FIELD_OVERLAP_CLUSTER"}:
            evidence.append(_evidence(message, ref=code))
    for item in _as_list(plan.get("needs")):
        item = item or {}
        judgment = _text(item.get("judgment"))
        why = _text(item.get("why"))
        mapped_boundary = JUDGMENT_BOUNDARIES.get(judgment)
        if mapped_boundary:
            boundary = boundary or mapped_boundary
        elif judgment and judgment not in actions:
            actions.append(judgment)
        if why:
            evidence.append(_evidence(why, kind="machine", ref=judgment))

    return {
        "target": {"kind": "table", "datasource_id": datasource_id, "table_name": table_name},
        "table_comment": _text(plan.get("table_comment")),
        "boundary": boundary,
        "actions": actions,
        "sources": ["scan"],
        "evidence": evidence,
        "confidence": None,
        "state": "proposed",
        "decided_by": None,
        "decided_at": None,
    }


def build_decision_list(scan_report: Mapping[str, Any]) -> dict[str, Any]:
    """**纯函数**：扫描报告 → 建模决策清单（含分布摘要）。"""
    report = scan_report or {}
    decisions = [
        build_decisions_for_table(plan)
        for plan in _as_list(report.get("table_plans"))
        if isinstance(plan, Mapping) and _text(plan.get("table_name"))
    ]
    boundary_counts: dict[str, int] = {}
    action_counts: dict[str, int] = {}
    for item in decisions:
        if item["boundary"]:
            boundary_counts[item["boundary"]] = boundary_counts.get(item["boundary"], 0) + 1
        for action in item["actions"]:
            action_counts[action] = action_counts.get(action, 0) + 1
    # 只看边界的表（不需要额外处置）越多，说明越能一条命令铺完
    plain = sum(1 for item in decisions if item["boundary"] and not item["actions"])
    return {
        "engine": DECISION_VERSION,
        "decisions": decisions,
        "summary": {
            "decision_count": len(decisions),
            "boundary_counts": boundary_counts,
            "action_counts": action_counts,
            "boundary_without_action_count": plain,
            "all_proposed": all(item["state"] == "proposed" for item in decisions),
        },
    }


def decisions_from_advice(advice: Mapping[str, Any]) -> dict[str, Any]:
    """**纯函数**：画布 AI 建议（`manual_canvas_advice.normalize_canvas_advice` 的输出）→ 同一份决策契约。

    归一化的关键一步：建议**不再自成一套**，而是作为第二个生产者（`sources=["advice"]`，
    证据 `type="semantic"`）进同一份清单，交给 `merge_decision_lists` 与扫描判据合并。
    映射规则：

    | 建议 | → 决策 |
    |---|---|
    | `objects[].tables[]` | 边界 `core_object`（对象候选覆盖到的每张表） |
    | `splits[]` | 处置 `split_wide_table`（附对象候选 key） |
    | `merges[].tables[]` | 处置 `merge_cluster`（每张表各一条） |
    | `ignored_tables[]` | 边界 `technical_ignore` + 处置 `confirm_exclusion` |
    | `ignored_fields[]` | 字段级处置 `ignore_field`（`target.kind="field"`） |
    | `derivations[]` | 字段级处置 `derive_attribute`（建议拆出派生属性） |
    """
    advice = advice or {}
    by_key: dict[tuple[str, int, str], dict[str, Any]] = {}
    order: list[tuple[str, int, str]] = []

    def entry(kind: str, datasource_id: Any, table_name: Any, field_name: str = "") -> dict[str, Any] | None:
        table = _text(table_name)
        if not table:
            return None
        try:
            ds_id = int(datasource_id or 0)
        except (TypeError, ValueError):
            ds_id = 0
        key = (kind, ds_id, table if kind == "table" else f"{table}.{field_name}")
        if key not in by_key:
            target: dict[str, Any] = {"kind": kind, "datasource_id": ds_id, "table_name": table}
            if kind == "field":
                target["field_name"] = field_name
            by_key[key] = {
                "target": target,
                "table_comment": "",
                "boundary": "",
                "actions": [],
                "sources": ["advice"],
                "evidence": [],
                "confidence": None,
                "state": "proposed",
                "decided_by": None,
                "decided_at": None,
            }
            order.append(key)
        return by_key[key]

    def annotate(item: dict[str, Any] | None, *, boundary: str = "", action: str = "", reason: str = "",
                 ref: str = "", confidence: Any = None) -> None:
        if item is None:
            return
        if boundary and not item["boundary"]:
            item["boundary"] = boundary
        if action and action not in item["actions"]:
            item["actions"].append(action)
        if reason:
            item["evidence"].append(_evidence(reason, kind="semantic", ref=ref))
        value = _confidence(confidence)
        if value is not None and (item["confidence"] is None or value > item["confidence"]):
            item["confidence"] = value

    for obj in _as_list(advice.get("objects")):
        if not isinstance(obj, Mapping):
            continue
        reasons = [_text(item) for item in _as_list(obj.get("reasons")) if _text(item)]
        reason = "；".join(reasons) or f"建议建成对象：{_text(obj.get('name_zh')) or _text(obj.get('name_en')) or _text(obj.get('key'))}"
        for table_ref in _as_list(obj.get("tables")):
            if not isinstance(table_ref, Mapping):
                continue
            annotate(
                entry("table", table_ref.get("datasource_id"), table_ref.get("table_name")),
                boundary="core_object", reason=reason, ref=f"advice.object:{_text(obj.get('key'))}",
                confidence=obj.get("confidence"),
            )

    for split in _as_list(advice.get("splits")):
        if not isinstance(split, Mapping):
            continue
        refs = ", ".join(_text(item) for item in _as_list(split.get("objects")) if _text(item))
        annotate(
            entry("table", split.get("datasource_id"), split.get("table_name")),
            action="split_wide_table",
            reason=_text(split.get("reason")) or "建议拆分为多个对象",
            ref=f"advice.split:{refs}", confidence=split.get("confidence"),
        )

    for merge in _as_list(advice.get("merges")):
        if not isinstance(merge, Mapping):
            continue
        reason = _text(merge.get("reason")) or "建议合并为一个对象"
        for table_ref in _as_list(merge.get("tables")):
            if not isinstance(table_ref, Mapping):
                continue
            annotate(
                entry("table", table_ref.get("datasource_id"), table_ref.get("table_name")),
                action="merge_cluster", reason=reason,
                ref=f"advice.merge:{_text(merge.get('object_key'))}", confidence=merge.get("confidence"),
            )

    for item in _as_list(advice.get("ignored_tables")):
        if not isinstance(item, Mapping):
            continue
        annotate(
            entry("table", item.get("datasource_id"), item.get("table_name")),
            boundary="technical_ignore", action="confirm_exclusion",
            reason=_text(item.get("reason")) or "建议忽略该表", ref="advice.ignore_table",
            confidence=item.get("confidence"),
        )

    for item in _as_list(advice.get("ignored_fields")):
        if not isinstance(item, Mapping):
            continue
        annotate(
            entry("field", item.get("datasource_id"), item.get("table_name"), _text(item.get("field_name"))),
            action="ignore_field", reason=_text(item.get("reason")) or "建议忽略该字段", ref="advice.ignore_field",
            confidence=item.get("confidence"),
        )

    for item in _as_list(advice.get("derivations")):
        if not isinstance(item, Mapping):
            continue
        attributes = [_text((row or {}).get("name_zh") or (row or {}).get("name_en")) for row in _as_list(item.get("attributes")) if isinstance(row, Mapping)]
        annotate(
            entry("field", item.get("datasource_id"), item.get("table_name"), _text(item.get("field_name"))),
            action="derive_attribute",
            reason=_text(item.get("reason")) or f"建议拆出派生属性：{'、'.join(name for name in attributes if name)}",
            ref="advice.derivation", confidence=item.get("confidence"),
        )

    decisions = [by_key[key] for key in order]
    return {
        "engine": DECISION_VERSION,
        "decisions": decisions,
        "summary": {
            "decision_count": len(decisions),
            "boundary_counts": _count_by(decisions, "boundary"),
            "action_counts": _count_actions(decisions),
            "all_proposed": all(item["state"] == "proposed" for item in decisions),
            "dropped_reference_count": len(_as_list(advice.get("dropped_references"))),
        },
    }


def _confidence(value: Any) -> float | None:
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


def merge_decision_lists(*lists: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """**纯函数**：按 target 合并多份清单（扫描 + AI 建议 + 人的裁决），证据累加。

    合并规则（向前合并，不覆盖别人的判断）：
    - `boundary`：已有非空则不覆盖（先到先得，人的裁决排在最前由调用方决定顺序）；
    - `actions`：并集；
    - `sources`：并集；`evidence`：拼接（machine 与 semantic 并列保留）；
    - `state`：非 `proposed` 的优先（已经有人裁决过就保留裁决）。
    """
    merged: dict[tuple[str, int, str], dict[str, Any]] = {}
    order: list[tuple[str, int, str]] = []
    for items in lists:
        for raw in items or []:
            if not isinstance(raw, Mapping):
                continue
            target = raw.get("target") or {}
            key = (
                _text(target.get("kind")) or "table",
                int(target.get("datasource_id") or 0),
                _text(target.get("table_name")),
            )
            if key not in merged:
                entry = {
                    "target": dict(target),
                    "table_comment": _text(raw.get("table_comment")),
                    "boundary": _text(raw.get("boundary")),
                    "actions": list(dict.fromkeys(_text(item) for item in _as_list(raw.get("actions")) if _text(item))),
                    "sources": list(dict.fromkeys(_text(item) for item in _as_list(raw.get("sources")) if _text(item))),
                    "evidence": [dict(item) for item in _as_list(raw.get("evidence")) if isinstance(item, Mapping)],
                    "confidence": _confidence(raw.get("confidence")),
                    "state": _text(raw.get("state")) or "proposed",
                    "decided_by": raw.get("decided_by"),
                    "decided_at": raw.get("decided_at"),
                }
                merged[key] = entry
                order.append(key)
                continue
            entry = merged[key]
            if not entry["boundary"] and _text(raw.get("boundary")):
                entry["boundary"] = _text(raw.get("boundary"))
            for action in _as_list(raw.get("actions")):
                action = _text(action)
                if action and action not in entry["actions"]:
                    entry["actions"].append(action)
            for source in _as_list(raw.get("sources")):
                source = _text(source)
                if source and source not in entry["sources"]:
                    entry["sources"].append(source)
            evidence_keys = {(_text(item.get("ref")), _text(item.get("detail"))) for item in entry["evidence"]}
            for item in _as_list(raw.get("evidence")):
                if not isinstance(item, Mapping):
                    continue
                key2 = (_text(item.get("ref")), _text(item.get("detail")))
                if key2 not in evidence_keys:
                    entry["evidence"].append(dict(item))
                    evidence_keys.add(key2)
            if entry["state"] == "proposed" and _text(raw.get("state")) not in ("", "proposed"):
                entry["state"] = _text(raw.get("state"))
                entry["decided_by"] = raw.get("decided_by")
                entry["decided_at"] = raw.get("decided_at")
            incoming_confidence = _confidence(raw.get("confidence"))
            if incoming_confidence is not None and (entry.get("confidence") is None or incoming_confidence > entry["confidence"]):
                entry["confidence"] = incoming_confidence
            if not entry["table_comment"]:
                entry["table_comment"] = _text(raw.get("table_comment"))
    decisions = [merged[key] for key in order]
    return {"engine": DECISION_VERSION, "decisions": decisions, "summary": {
        "decision_count": len(decisions),
        "boundary_counts": _count_by(decisions, "boundary"),
        "action_counts": _count_actions(decisions),
        "all_proposed": all(item["state"] == "proposed" for item in decisions),
    }}


def _count_by(decisions: Iterable[Mapping[str, Any]], field: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in decisions:
        value = _text(item.get(field))
        if value:
            counts[value] = counts.get(value, 0) + 1
    return counts


def _count_actions(decisions: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in decisions:
        for action in _as_list(item.get("actions")):
            action = _text(action)
            if action:
                counts[action] = counts.get(action, 0) + 1
    return counts


def advice_payload_from_result(result: Mapping[str, Any] | None) -> dict[str, Any]:
    """**纯函数**：从 `advise_manual_canvas` 的返回里**显式投影**出建议正文。

    口径（2026-10-01 修）：建议键（`objects`/`splits`/`merges`/`ignored_tables`/`ignored_fields`/
    `derivations`/`dropped_references`）在返回值的**顶层**（成功、仅缓存、失败三种返回都是这个形状，
    成功时由 `{**payload, ...}` 直接摊平），**没有 `advice` 这层壳**。原实现按
    `result["advice"]` 取，取到的是空字典——"建议永远合并不进来"，而且不报错。
    这里改成只挑契约里认识的键，包一层也不会取出错，多了 meta 也不会污染。
    """
    data = dict(result or {})
    payload: dict[str, Any] = {
        key: data[key] for key in ADVICE_PAYLOAD_KEYS if key in data
    }
    if "dropped_references" in data:
        payload["dropped_references"] = data["dropped_references"]
    return payload


def persisted_decisions_from_draft(draft_result: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """**纯函数**：从草稿读取结果（`read_draft` 的输出）取出**人已定稿的裁决**。

    两个坑（2026-10-01 实测）：
    - `_find_draft` 不过滤 `status`，`discard_draft` 只改状态、正文还在——已丢弃的草稿
      不能再当裁决用，否则用户「丢弃草稿」之后清单会继续按一份作废稿显示接受/拒绝。
    - 裁决落在 `payload.decisions`（不新增表），非列表/脏数据一律当没有，别把 UI 带崩。
    """
    result = draft_result or {}
    if result.get("success") is False:
        return []
    body = result.get("draft") or {}
    # 与 `ontology_modeling_draft.DRAFT_STATUS_DISCARDED` 同值；此处不 import 是为了避免循环依赖
    if _text(body.get("status")) == "discarded":
        return []
    payload = body.get("payload") or {}
    stored = payload.get("decisions") if isinstance(payload, Mapping) else None
    if not isinstance(stored, list):
        return []
    return [dict(item) for item in stored if isinstance(item, Mapping)]


def to_object_boundary_decisions(decisions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把**已定稿**的清单折成写门禁要的 `object_decisions`（`{source_table, decision, reason}`）。

    只有 `boundary ∈ {core_object, event_or_fact_object}` 且 `state=accepted` 的条目才会输出——
    这正是 `adapter_upsert_ontology_entities` 的 `missing_object_boundary_decisions` 门禁要的东西，
    所以"清单定稿"与"允许批量写入"是同一件事的两种表达，不需要再翻译一遍。
    """
    output: list[dict[str, Any]] = []
    for item in decisions or []:
        if _text(item.get("state")) != "accepted":
            continue
        boundary = _text(item.get("boundary"))
        if boundary not in ("core_object", "event_or_fact_object"):
            continue
        target = item.get("target") or {}
        table = _text(target.get("table_name"))
        if not table:
            continue
        reasons = [str(ev.get("detail") or "").strip() for ev in _as_list(item.get("evidence")) if isinstance(ev, Mapping)]
        output.append({
            "source_table": table,
            "decision": boundary,
            "reason": "；".join(text for text in reasons if text) or "建模决策清单已定稿",
        })
    return output


__all__ = [
    "ADVICE_PAYLOAD_KEYS",
    "BOUNDARY_DECISIONS",
    "DECISION_VERSION",
    "SIGNAL_ACTIONS",
    "SOURCES",
    "STATES",
    "STRUCTURAL_ACTIONS",
    "advice_payload_from_result",
    "build_decision_list",
    "build_decisions_for_table",
    "decisions_from_advice",
    "merge_decision_lists",
    "persisted_decisions_from_draft",
    "to_object_boundary_decisions",
]


