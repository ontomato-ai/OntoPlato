"""在线关系型/API 源的「来源声明类型」证据（DDL 权威）。

为什么需要（2026-10-19 真机，项目 577 / 属性 `customer_source.is_online`）：
- 在线关系型源按设计**不产出** `columns[].type_evidence`（只存 DDL 声明类型 + 受控样本画像）；
- 属性写入后的自动映射、映射规则编译、属性弹框的三态提示如果都只看 `type_evidence`，
  就会把「int 列 → boolean 属性」当成未知来源，自动物化成 direct、编译也放过，
  而属性弹框又按 DDL 判成「类型对不上」——同一份事实三套结论。

本模块把「DDL 声明类型 + 受控样本画像」合成一份与 `field_type_evidence/v1` 同形的证据，
供上述三处共用：
- `declared_type` / `recommended_type`：DDL 类型归一后的治理类型（权威）；
- `observed_types` / `raw_value_types`：按受控样本画像估算的物理值类型计数；
- `boolean_like`：int/bigint 且样本值只在 {0,1}（MySQL `tinyint(1)` 布尔列），
  供确定性转换层判定「0/1 → true/false」的 `type_cast` 是否可自动生成。

注意：这里**不是**猜测语义，只把来源自己的声明与受控样本翻译成治理类型证据；
`status=confirmed` 表示「来源声明已确认」，不代表平台做了值域全量校验。
"""

from __future__ import annotations

from typing import Any, Mapping

_DECLARED_EVIDENCE_BASIS = "source_ddl_declared"


def _governance_type(raw: Any) -> str:
    from services.field_type_contract import canonical_governance_type

    return canonical_governance_type(raw)


def _raw_value_kind(governance_type: str) -> str:
    return {
        "int": "integer",
        "bigint": "integer",
        "double": "decimal",
        "decimal": "decimal",
        "boolean": "boolean",
        "date": "date",
        "timestamp": "timestamp",
    }.get(governance_type, "text")


_TRUE_TEXT_VALUES = frozenset({"true", "t", "yes", "y", "1", "是"})
_FALSE_TEXT_VALUES = frozenset({"false", "f", "no", "n", "0", "否"})
_BOOLEAN_TEXT_VALUES = _TRUE_TEXT_VALUES | _FALSE_TEXT_VALUES


def _profile_text_values(profile: Mapping[str, Any]) -> list[str]:
    values: list[str] = []
    rows = profile.get("top_values")
    for row in rows if isinstance(rows, list) else []:
        value = row.get("value") if isinstance(row, Mapping) else row
        if value is not None and str(value).strip():
            values.append(str(value).strip())
    enum = profile.get("enum")
    if isinstance(enum, Mapping):
        for value in enum.get("values") or []:
            if value is not None and str(value).strip():
                values.append(str(value).strip())
    return values


def _profile_numbers(profile: Mapping[str, Any]) -> list[float]:
    """从受控样本画像里取可比较的数值（top_values / enum）。"""
    numbers: list[float] = []
    top_values = profile.get("top_values")
    rows = top_values if isinstance(top_values, list) else []
    for row in rows:
        value = row.get("value") if isinstance(row, Mapping) else row
        try:
            numbers.append(float(value))
        except (TypeError, ValueError):
            continue
    enum = profile.get("enum")
    if isinstance(enum, Mapping):
        for value in enum.get("values") or []:
            try:
                numbers.append(float(value))
            except (TypeError, ValueError):
                continue
    return numbers


def build_declared_source_evidence(
    column: Mapping[str, Any] | None,
    *,
    datasource_type: str = "",
) -> dict[str, Any] | None:
    """把在线源的 DDL 声明类型 + 受控样本画像合成为类型证据；无法归一返回 None。"""
    if not isinstance(column, Mapping):
        return None
    declared_raw = str(column.get("type") or column.get("data_type") or "").strip()
    declared = _governance_type(declared_raw)
    if not declared:
        return None

    profile = column.get("value_profile")
    profile = profile if isinstance(profile, Mapping) else {}
    try:
        sampled_rows = int(profile.get("sampled_rows") or 0)
    except (TypeError, ValueError):
        sampled_rows = 0
    try:
        null_rate = float(profile.get("null_rate") or 0.0)
    except (TypeError, ValueError):
        null_rate = 0.0
    if sampled_rows > 0:
        non_null_count = max(0, int(round(sampled_rows * (1.0 - null_rate))))
    else:
        # 没有样本画像时按「有一条声明事实」处理；类型判断仍以 DDL 为准。
        non_null_count = 1

    raw_kind = _raw_value_kind(declared)
    observed = {raw_kind: non_null_count} if non_null_count > 0 else {}
    evidence: dict[str, Any] = {
        "contract": "field_type_evidence/v1",
        "status": "confirmed",
        "basis": _DECLARED_EVIDENCE_BASIS,
        "declared_type": declared_raw,
        "recommended_type": declared,
        "non_null_count": non_null_count,
        "observed_types": observed,
        "raw_value_types": dict(observed),
        "sample_values": [],
        "datasource_type": str(datasource_type or "").strip().lower(),
    }

    # 0/1 整数布尔列（MySQL tinyint(1) / SQL Server bit 归一后）：
    # 只依据受控样本里出现过的数值判断；样本只含 0/1 才标记，避免把普通枚举整数误判。
    if declared in {"int", "bigint"}:
        numbers = _profile_numbers(profile)
        if numbers and set(numbers) <= {0.0, 1.0}:
            evidence["boolean_like"] = True
            evidence["boolean_like_basis"] = "controlled_sample_values_subset_0_1"
    # 文本承载的布尔列（是/否、true/false、yes/no）：受控样本全部是可识别布尔文本时，
    # 允许确定性 type_cast；这是中文业务表非常常见的"是/否"列。
    if declared in {"varchar", "text", "char"}:
        texts = _profile_text_values(profile)
        normalized = {item.casefold() for item in texts}
        if normalized and normalized <= _BOOLEAN_TEXT_VALUES:
            evidence["boolean_text_like"] = True
            evidence["boolean_text_like_basis"] = "controlled_sample_values_boolean_text"
    return evidence


def declared_type_of(column: Mapping[str, Any] | None) -> str:
    """列的 DDL 原始类型（展示/血缘用），无声明返回空串。"""
    if not isinstance(column, Mapping):
        return ""
    return str(column.get("type") or column.get("data_type") or "").strip()
