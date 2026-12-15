"""关系基数（cardinality）的唯一口径。

背景（2026-11-01 收敛）：关系基数长期是自由文本——DB 无 CHECK 约束、工具 schema 无
枚举，全库先后出现过 ``1:N`` / ``one_to_many`` / ``many_to_one`` / ``N:1`` / ``N:M``
等十余种写法，且约六成关系为空。下游（导出清单、图谱筛选、质量调查的
``expected_cardinality``）因此无法可靠分组，导出只能原样透传。

本模块只做两件事：给出**标准取值域**、把历史/别名写法**归一**到标准值。
三处复用（改口径只改这里）：

1. **写入契约**：``backend/tools/write_ontology/schema.json``、
   ``backend/tools/commit_ontology_modeling_plan/schema.json`` 的 ``cardinality``
   enum（AI 调用时由参数校验强制）；
2. **写入实现**：页面 API（``app/api/ontology/relations.py``）与仓储
   （``OntologyRepository.upsert_relationships``）落库前归一，避免页面旧写法
   继续产出脏值；
3. **样例造数**：``ontology_generation_service._normalize_cardinality`` 复用同一
   映射，保持"造数看到的基数"和"落库的基数"同口径。

刻意**不做**的两件事：
- 不回填存量数据（那是一次性迁移，不属于本模块）；
- 不给"未声明"造默认值。基数缺失本身就是待处理的建模事实，默认成
  ``many_to_one`` 会让"没声明"与"声明为多对一"无法区分。
"""

from __future__ import annotations

from typing import Any

#: 标准取值域。顺序即前端选择器/文档展示顺序，新增取值必须同步：
#: 三个工具的 schema enum、导出字段说明、以及本模块别名表。
CARDINALITY_VALUES: tuple[str, ...] = (
    "one_to_one",
    "one_to_many",
    "many_to_one",
    "many_to_many",
)

#: 历史写法 / 别名 → 标准值。键统一按 ``normalize`` 的预处理口径书写
#: （小写、``:``/``-``/空白 换成 ``_``、去掉多余下划线）。
CARDINALITY_ALIASES: dict[str, str] = {
    # one_to_one
    "1_1": "one_to_one",
    "o2o": "one_to_one",
    # one_to_many
    "1_n": "one_to_many",
    "1_m": "one_to_many",
    "1_to_n": "one_to_many",
    "one_to_n": "one_to_many",
    "1_many": "one_to_many",
    # many_to_one
    "n_1": "many_to_one",
    "m_1": "many_to_one",
    "many_1": "many_to_one",
    "many_to_1": "many_to_one",
    "n_to_1": "many_to_one",
    # many_to_many
    "n_n": "many_to_many",
    "n_m": "many_to_many",
    "m_n": "many_to_many",
    "n_to_m": "many_to_many",
    "m_to_n": "many_to_many",
    "many_to_m": "many_to_many",
}


def _key(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    for separator in (":", "-", " ", "/", "\\"):
        text = text.replace(separator, "_")
    while "__" in text:
        text = text.replace("__", "_")
    return text.strip("_")


def normalize_cardinality(value: Any) -> str:
    """把任意历史写法归一成标准值；空值或无法识别时返回空串。

    返回空串（而不是默认值）是有意的：调用方据此区分"未声明"与"已声明"。
    """

    text = _key(value)
    if not text:
        return ""
    if text in CARDINALITY_VALUES:
        return text
    return CARDINALITY_ALIASES.get(text, "")


def normalize_cardinality_or_none(value: Any) -> str | None:
    """归一化后直接给数据库列用：无法识别一律 ``None``。

    ``None`` 表示"本条关系没有可用的基数声明"，与列本身可空语义一致。
    """

    normalized = normalize_cardinality(value)
    return normalized or None


def is_canonical_cardinality(value: Any) -> bool:
    """是否为标准取值（不做别名归一），用于契约校验与脏值排查。"""

    return str(value or "").strip().lower() in CARDINALITY_VALUES


def single_peer_sides(value: Any) -> tuple[str, ...]:
    return {"one_to_one": ("from", "to"), "one_to_many": ("to",),
            "many_to_one": ("from",)}.get(normalize_cardinality(value), ())


__all__ = [
    "CARDINALITY_ALIASES",
    "CARDINALITY_VALUES",
    "is_canonical_cardinality",
    "normalize_cardinality",
    "normalize_cardinality_or_none",
]
