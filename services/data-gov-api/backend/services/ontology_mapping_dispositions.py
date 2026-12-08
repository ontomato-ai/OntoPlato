"""字段处置在「源字段」与「本体属性」两个维度上的统一判据（2026-10-12 口径归一）。

背景（会话 `conv_c495fe8cb8f8` / 项目 395 / ontology 356 真机）：同一个「依据不足」处置
在两侧给出了相反结论 —— 源字段维度（覆盖率清单）写的是「不阻断建模与发布」（info），
发布门禁却按**属性维度**报「2 个属性尚未完成字段映射」而阻断。落差不在文案，而在落点：

- 处置只落在源字段（`unresolved_fields[]` 没给 `target`，落库后 `attribute_id` 为空）
  → 只解决源字段覆盖，属性维度仍要求该属性自己有映射或处置；
- 处置落到具体属性（`target` 指向该属性，落库后 `attribute_id` 非空）且带真实理由
  → 该属性是「已处置（依据不足）」，不再算「尚未完成字段映射」。

本模块是该判据的唯一事实源，供三处共同消费，避免两套口径：

1. `services.ontology_workbench_coverage.build_workbench_coverage_summary`
   （属性覆盖率：已处置的不计入 unmapped，但要单列留痕）；
2. `services.ontology_workbench_quality`（手动建模就绪度 / 发布门禁 blocker）；
3. `services.tools.adapters.ontology._source_backed_attribute_without_field_mapping_issues`
   （完成校验里的属性级缺口）。

刻意不做名字/语义匹配：属性与源字段的关联只认**落库时写明的作用域**（`attribute_id`），
不靠同名字段猜。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

# 源字段维度的「待确认（依据不足）」状态（与 ontology_workbench_coverage 同口径）
UNRESOLVED_MAPPING_STATUSES = frozenset({"unresolved"})

# 终态「不映射」状态：属性维度按有意不映射处理（由调用方另行决定是否计入已处置）
TERMINAL_UNMAPPED_STATUSES = frozenset({"ignored", "deleted", "rejected"})


def mapping_status(row: Any) -> str:
    """映射行状态（小写、去空白）；None 表示正常映射。"""

    return str(getattr(row, "status", "") or "").strip().lower()


def has_evidence_missing_reason(mapping: Any) -> bool:
    """unresolved 行是否携带真实「依据不足」处置理由。

    真实处置经 `unresolved_fields` 契约写入：`semantic_mapping.mapping_type` 为
    `field_unresolved` 且 `reasoning_summary` 必填；兼容历史路径在 `raw_payload` 顶层
    直接记录 `reason` / `resolution_note` / `exception_reason` 的行。无理由的 unresolved
    是恢复流程 / 历史直写留下的未处置残留，按未处理口径统计（阻断候选收集与同步预检）。
    """

    raw_payload = getattr(mapping, "raw_payload", None)
    raw_payload = raw_payload if isinstance(raw_payload, dict) else {}
    semantic = raw_payload.get("semantic_mapping")
    if isinstance(semantic, dict):
        # 严格限定 mapping_type：漂移/恢复把普通映射置回 unresolved 时，
        # 其 semantic_mapping 仍是 direct/llm_structuring 等，不能误豁免。
        if (
            str(semantic.get("mapping_type") or "").strip().lower() == "field_unresolved"
            and str(semantic.get("reasoning_summary") or "").strip()
        ):
            return True
    for key in ("reason", "resolution_note", "exception_reason"):
        value = raw_payload.get(key)
        if isinstance(value, str) and value.strip():
            return True
    return False


def attribute_counts_as_handled(row: Any) -> bool:
    """单条映射行能否让它的目标属性按「已处置」计（属性维度判据）。"""

    attribute_id = getattr(row, "attribute_id", None)
    if not attribute_id:
        return False
    if bool(getattr(row, "scope_suppressed", False)):
        return False
    status = mapping_status(row)
    if status in TERMINAL_UNMAPPED_STATUSES:
        return False
    if status in UNRESOLVED_MAPPING_STATUSES:
        # 只有「带理由 + 落到该属性」的依据不足处置才算已处置；
        # 无理由的 unresolved 是未处置残留（与源字段维度同口径）。
        return has_evidence_missing_reason(row)
    return True


def handled_attribute_ids(mappings: Iterable[Any]) -> set[int]:
    """属性维度「已处置」的属性 id 集合（真实映射 + 依据不足落定处置）。"""

    ids: set[int] = set()
    for row in mappings or []:
        if attribute_counts_as_handled(row):
            ids.add(int(getattr(row, "attribute_id")))
    return ids


def unresolved_disposition_attribute_ids(mappings: Iterable[Any]) -> set[int]:
    """仅由「依据不足」处置落定（没有真实映射行）的属性 id 集合，用于单列留痕。"""

    ids: set[int] = set()
    for row in mappings or []:
        attribute_id: Optional[int] = getattr(row, "attribute_id", None)
        if not attribute_id:
            continue
        if bool(getattr(row, "scope_suppressed", False)):
            continue
        if mapping_status(row) not in UNRESOLVED_MAPPING_STATUSES:
            continue
        if not has_evidence_missing_reason(row):
            continue
        ids.add(int(attribute_id))
    return ids
