"""知识资产的**落点**与**有效状态**（状态是决定，落点是事实）。

为什么要分开（2026-09-19 用户拍板"先做 1 和 2"）：

- 知识层长期用"候选对象/候选关系/…"称呼资产，但表里**没有状态字段**——"候选"只是措辞。
  加 `status` 之后它是**决定**：`candidate`（尚未采纳，默认）/ `deprecated`（明确不用了）。
- "这条有没有被本体用上"是**事实**，事实源是 `ontology_knowledge_references`：
  本体对象/属性/关系/域/映射规则引用某条知识资产作为定义、语义或依据时，它就是**已采纳**。
  事实不做冗余存储，实时聚合；也不允许人工把 `status` 直接写成 `adopted`（两份真相必漂移）。

对外只暴露一个词：`effective_status`——`deprecated` 优先，其次看有没有落点，最后是 `candidate`。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_v2 import OntologyKnowledgeReference

STATUS_CANDIDATE = "candidate"
STATUS_ADOPTED = "adopted"
STATUS_DEPRECATED = "deprecated"

# 允许人工设置的状态：`adopted` 由平台按落点维护，不接受手填
MANUAL_STATUSES = (STATUS_CANDIDATE, STATUS_DEPRECATED)
ALL_STATUSES = (STATUS_CANDIDATE, STATUS_ADOPTED, STATUS_DEPRECATED)

STATUS_LABELS = {
    STATUS_CANDIDATE: "候选",
    STATUS_ADOPTED: "已采纳",
    STATUS_DEPRECATED: "已废弃",
}

# 落点指向的本体元素类型 → 中文标签（与 ontology_knowledge_references.target_type 对齐）
TARGET_TYPE_LABELS = {
    "object": "本体对象",
    "attribute": "本体属性",
    "relation": "本体关系",
    "domain": "业务域",
    "mapping_rule": "映射规则",
}

# 引用角色 → 中文说明（reference_role 的既有取值）
REFERENCE_ROLE_LABELS = {
    "object_definition": "对象定义依据",
    "attribute_semantics": "属性语义依据",
    "relationship_evidence": "关系依据",
    "domain_semantics": "业务域语义依据",
    "mapping_evidence": "映射依据",
}

KNOWLEDGE_TYPE_LABELS = {
    "object": "对象",
    "term": "术语",
    "rule": "规则",
    "relation": "关系",
    "flow": "流程",
}


def normalize_status(value: Any) -> Optional[str]:
    """把外部传入的状态归一成小写合法值；非法返回 None（调用方给出可读错误）。"""

    text = str(value or "").strip().lower()
    return text if text in ALL_STATUSES else None


def stored_status(item: Any) -> str:
    """读取存的资产状态，缺列/为空一律按 `candidate`（历史数据与兼容路径）。"""

    return normalize_status(getattr(item, "status", None)) or STATUS_CANDIDATE


def adoption_fields(adoption: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """落点字段（无落点时也给确定形态，避免前端到处判空）。"""

    data = dict(adoption or {})
    targets = list(data.get("targets") or [])
    return {
        "adoption": {
            "adopted": bool(targets),
            "reference_count": int(data.get("reference_count") or len(targets)),
            "targets": targets,
        }
    }


def effective_status(status: Any, adoption: Optional[Mapping[str, Any]] = None) -> str:
    """有效状态：`deprecated` 优先（人/Agent 的决定压过引用事实），其次看落点。"""

    normalized = normalize_status(status) or STATUS_CANDIDATE
    if normalized == STATUS_DEPRECATED:
        return STATUS_DEPRECATED
    if (adoption or {}).get("targets"):
        return STATUS_ADOPTED
    return STATUS_CANDIDATE


def status_fields(
    item: Any,
    adoption: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """`status`（存的决定）+ `adoption`（落点事实）+ `effective_status`（对外唯一口径）。"""

    status = stored_status(item)
    fields = {
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        **adoption_fields(adoption),
    }
    effective = effective_status(status, adoption)
    fields["effective_status"] = effective
    fields["effective_status_label"] = STATUS_LABELS.get(effective, effective)
    return fields


async def load_adoption_index(
    session: AsyncSession,
    *,
    project_id: int,
    refs: Iterable[tuple[str, int]],
) -> dict[tuple[str, int], dict[str, Any]]:
    """一次查库算出这批知识资产的落点：{(knowledge_type, knowledge_id): {...}}。

    落点只来自本体引用（`ontology_knowledge_references`）：本体元素引用这条资产作为定义/语义/依据，
    就说明它真的被用上了。**不猜、不靠名字匹配**。
    """

    wanted: dict[str, set[int]] = {}
    for knowledge_type, knowledge_id in refs:
        if not knowledge_type or knowledge_id is None:
            continue
        wanted.setdefault(str(knowledge_type), set()).add(int(knowledge_id))
    if not wanted:
        return {}

    rows = (
        await session.execute(
            select(OntologyKnowledgeReference).where(
                OntologyKnowledgeReference.project_id == int(project_id),
                OntologyKnowledgeReference.knowledge_type.in_(sorted(wanted)),
            )
        )
    ).scalars().all()

    index: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        key = (str(row.knowledge_type), int(row.knowledge_id))
        if int(row.knowledge_id) not in wanted.get(str(row.knowledge_type), set()):
            continue
        entry = index.setdefault(key, {"reference_count": 0, "targets": [], "target_keys": set()})
        target = {
            "ontology_id": int(row.ontology_id) if row.ontology_id is not None else None,
            "target_type": str(row.target_type or ""),
            "target_type_label": TARGET_TYPE_LABELS.get(
                str(row.target_type or ""), str(row.target_type or "")
            ),
            "target_key": str(row.target_key or ""),
            "reference_role": str(row.reference_role or ""),
            "reference_role_label": REFERENCE_ROLE_LABELS.get(
                str(row.reference_role or ""), str(row.reference_role or "")
            ),
        }
        dedupe_key = (target["target_type"], target["target_key"], target["reference_role"])
        if dedupe_key in entry["target_keys"]:
            continue
        entry["target_keys"].add(dedupe_key)
        entry["targets"].append(target)
        entry["reference_count"] = len(entry["targets"])

    for entry in index.values():
        entry.pop("target_keys", None)
        entry["targets"].sort(key=lambda item: (item["target_type"], item["target_key"], item["reference_role"]))
    return index


def summarize_adoption(
    items: Sequence[Any],
    *,
    knowledge_type: str,
    index: Mapping[tuple[str, int], dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """按资产 id 取出落点（给 list/detail 用的小工具）。"""

    return {
        int(getattr(item, "id")): dict(index.get((knowledge_type, int(getattr(item, "id")))) or {})
        for item in items
        if getattr(item, "id", None) is not None
    }
