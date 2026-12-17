"""数据源「表身份键」的唯一解析与写入口径。

> 命名说明：同目录的 `source_identity.py` 是**源标识归一化**（表名/字段名 token 化），
> 与本模块的"表身份键"不是一回事，两者不要混用。

## 为什么需要这个模块

一张表的身份在库里曾经有四个存储位置，四个面各读一套，于是出现
"用户在页面/对话里配了业务键，健康检查认了、但本体建模和质量评估不认、
发布照样判缺少身份规则"（真机 conv_6115f5f237e6 的 8 张表就是这样）。

| 存储位置 | 语义 | 历史读取方 |
|---|---|---|
| `data_sources.config.quality_identity_keys` | **用户确认的业务键**（带确认人/时间/理由） | 只有 GET 接口（以及已退役的行键计算） |
| `table_schemas.primary_key` | 表级声明主键（DDL 或用户确认后回写） | 健康检查、身份就绪、建模预扫 |
| `columns[].primary_key` | 列级 DDL 主键标记 | 直映射生成 `identity_rule`、质量评估 |
| `columns[].business_key` | **用户确认业务键的列级标记**（本模块新增） | 本模块 |

本模块是该概念的唯一入口：

- `resolve_table_identity()`：按固定优先级给出"这张表的身份字段是什么、依据是什么"；
- `apply_table_identity()`：把确认结果写成**表级 + 列级**两份，写入方统一调用；
- `merge_identity_on_schema_refresh()`：结构刷新时保护用户确认的业务键。

## 优先级（从高到低）

1. **用户确认业务键**（`quality_identity_keys`，只认列名仍存在的字段；全部悬空则降级）；
2. **表级声明主键**（`TableSchema.primary_key`，连接器/DDL/自动定稿写入）；
3. **列级标记**（`columns[].business_key` 优先于 `columns[].primary_key`，后者是 DDL 事实）。

排除身份校验（`quality_identity_check_exclusions`）是独立判断，不走这条优先级：
`excluded=True` 表示用户明确要求该表不参与身份/唯一性校验。

## 不做的事

- **不修改 `columns[].primary_key` 的语义**：那是"数据库/文件声明的物理主键"事实，
  用户确认业务键只追加 `business_key` 标记，不覆盖 DDL 事实；
- 不在这里做跨表推断、不调模型：只读已有事实。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Sequence

#: 身份来源：用户确认的业务键（最高优先级）。
IDENTITY_SOURCE_USER_CONFIRMED = "user_confirmed"
#: 身份来源：表级声明主键（DDL / 自动定稿 / 人工 curation 回写）。
IDENTITY_SOURCE_TABLE_DECLARED = "table_declared"
#: 身份来源：列级标记（`business_key` 或 DDL `primary_key`）。
IDENTITY_SOURCE_COLUMN_MARKED = "column_marked"
#: 没有可用身份依据。
IDENTITY_SOURCE_NONE = "none"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def table_column_names(schema: Any) -> set[str]:
    """一张表可用列名集合（忽略平台合成列）。"""

    from services.synthetic_row_identity import is_synthetic_source_field

    names: set[str] = set()
    for column in _as_list(getattr(schema, "columns", None)):
        if not isinstance(column, Mapping):
            continue
        name = _text(column.get("name") or column.get("field_name"))
        if not name or is_synthetic_source_field(column):
            continue
        names.add(name)
    return names


def confirmed_identity_keys(config: Optional[Mapping[str, Any]]) -> dict[str, dict]:
    """用户确认的业务键表：`{table_name: {fields, note, confirmed_by, confirmed_at}}`。"""

    if not isinstance(config, Mapping):
        return {}
    raw = config.get("quality_identity_keys")
    if not isinstance(raw, Mapping):
        return {}
    return {str(name): dict(entry) for name, entry in raw.items() if isinstance(entry, Mapping)}


def identity_check_exclusions(config: Optional[Mapping[str, Any]]) -> dict[str, dict]:
    """用户明确要求「不参与身份/唯一性校验」的表。"""

    if not isinstance(config, Mapping):
        return {}
    raw = config.get("quality_identity_check_exclusions")
    if not isinstance(raw, Mapping):
        return {}
    return {str(name): dict(entry) for name, entry in raw.items() if isinstance(entry, Mapping)}


def _declared_fields(entry: Mapping[str, Any]) -> list[str]:
    return [field for field in (_text(item) for item in _as_list(entry.get("fields"))) if field]


def resolve_table_identity(
    schema: Any,
    *,
    config: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """解析一张表的身份口径（唯一入口）。

    返回::

        {
          "table_name": str,
          "fields": list[str],          # 身份字段（可能为空）
          "source": "user_confirmed" | "table_declared" | "column_marked" | "none",
          "excluded": bool,             # 用户要求不参与身份校验
          "exclusion_note": str,
          "confirmed_at": str,          # 用户确认时间（source=user_confirmed 时有）
          "dropped_fields": list[str],  # 配置里已不存在的列（悬空字段，需要提示）
          "note": str,
        }
    """

    table_name = _text(getattr(schema, "table_name", ""))
    column_names = table_column_names(schema)
    result: dict[str, Any] = {
        "table_name": table_name,
        "fields": [],
        "source": IDENTITY_SOURCE_NONE,
        "excluded": False,
        "exclusion_note": "",
        "confirmed_at": "",
        "dropped_fields": [],
        "note": "",
    }

    exclusions = identity_check_exclusions(config)
    exclusion = exclusions.get(table_name)
    if exclusion and exclusion.get("excluded"):
        result["excluded"] = True
        result["exclusion_note"] = _text(exclusion.get("note"))
        return result

    # ① 用户确认业务键
    confirmed = confirmed_identity_keys(config).get(table_name)
    if confirmed:
        declared = _declared_fields(confirmed)
        valid = [field for field in declared if field in column_names]
        dropped = [field for field in declared if field not in column_names]
        if valid:
            result.update(
                {
                    "fields": valid,
                    "source": IDENTITY_SOURCE_USER_CONFIRMED,
                    "confirmed_at": _text(confirmed.get("confirmed_at")),
                    "note": _text(confirmed.get("note")),
                    "dropped_fields": dropped,
                }
            )
            return result
        # 配置里的字段全都悬空（列被删/改名）：保留悬空记录，降级到声明主键。
        result["dropped_fields"] = dropped

    # ② 表级声明主键
    declared_fields = []
    for field in _as_list(getattr(schema, "primary_key", None)):
        name = _text(field)
        if name and name in column_names:
            declared_fields.append(name)
    if declared_fields:
        result.update({"fields": declared_fields, "source": IDENTITY_SOURCE_TABLE_DECLARED})
        return result

    # ③ 列级标记：用户确认标记优先于 DDL 主键标记
    business_marked: list[str] = []
    primary_marked: list[str] = []
    for column in _as_list(getattr(schema, "columns", None)):
        if not isinstance(column, Mapping):
            continue
        name = _text(column.get("name") or column.get("field_name"))
        if not name or name not in column_names:
            continue
        if column.get("business_key") is True:
            business_marked.append(name)
        elif column.get("primary_key") is True:
            primary_marked.append(name)
    for marked in (business_marked, primary_marked):
        if marked:
            result.update({"fields": marked, "source": IDENTITY_SOURCE_COLUMN_MARKED})
            return result

    return result


def build_identity_columns(columns: Iterable[Any], fields: Sequence[str]) -> list:
    """返回新的 columns：给 `fields` 打 `business_key=True`，其余列清除该标记。

    **不动 `primary_key`**：列级 `primary_key` 是 DDL/物理事实，用户确认业务键不能改写它
    （否则"源库主键"与"用户业务键"混成一个，刷新时无法区分谁是谁）。
    """

    wanted = {_text(field) for field in fields if _text(field)}
    updated: list = []
    for column in columns:
        if not isinstance(column, Mapping):
            updated.append(column)
            continue
        item = dict(column)
        name = _text(item.get("name") or item.get("field_name"))
        if name in wanted:
            item["business_key"] = True
        else:
            item.pop("business_key", None)
        updated.append(item)
    return updated


def apply_table_identity(
    schema: Any,
    fields: Sequence[str],
    *,
    note: str = "",
    confirmed_by: Optional[int] = None,
    confirmed_at: str = "",
) -> dict[str, Any]:
    """把确认的业务键写成**表级 + 列级**两份（写入方统一调用）。

    返回 `{"applied", "fields", "dropped_fields"}`；字段全都不存在时不写入并返回错误信息，
    避免把悬空字段写进表结构。
    """

    wanted = [_text(field) for field in fields if _text(field)]
    column_names = table_column_names(schema)
    valid = [field for field in wanted if field in column_names]
    dropped = [field for field in wanted if field not in column_names]
    if wanted and not valid:
        return {
            "applied": False,
            "fields": [],
            "dropped_fields": dropped,
            "error": f"字段不存在：{'、'.join(dropped)}",
        }

    schema.primary_key = list(valid)
    schema.columns = build_identity_columns(_as_list(getattr(schema, "columns", None)), valid)
    return {
        "applied": True,
        "fields": list(valid),
        "dropped_fields": dropped,
        "note": note,
        "confirmed_by": confirmed_by,
        "confirmed_at": confirmed_at,
    }


def clear_table_identity(schema: Any, *, config: Optional[dict] = None) -> None:
    """清空业务键：表级主键腾空、列级清除 `business_key` 标记。

    注意不清 `columns[].primary_key`——那是 DDL 事实，不是用户配置。
    """

    schema.primary_key = []
    schema.columns = build_identity_columns(_as_list(getattr(schema, "columns", None)), [])
    if config is not None:
        keys = dict(config.get("quality_identity_keys") or {})
        keys.pop(_text(getattr(schema, "table_name", "")), None)
        config["quality_identity_keys"] = keys


def merge_identity_on_schema_refresh(
    schema: Any,
    *,
    incoming_primary_key: Sequence[str],
    config: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """结构刷新后决定表级主键与列级标记（保护用户确认的业务键）。

    调用方必须在**已经更新 `schema.columns`** 之后调用（本函数依据最新列判断悬空）。

    规则：
    - 用户确认过业务键 → 保留确认值（列仍存在时），连接器主键不覆盖；
      确认字段全部悬空 → 记录 `dropped_fields` 并回退到连接器声明主键；
    - 没确认过 → 用连接器声明主键（原有行为），并清掉旧的 `business_key` 标记。
    """

    table_name = _text(getattr(schema, "table_name", ""))
    incoming = [_text(field) for field in _as_list(incoming_primary_key) if _text(field)]
    column_names = table_column_names(schema)
    confirmed = confirmed_identity_keys(config).get(table_name)
    declared = _declared_fields(confirmed) if confirmed else []
    resolved = [field for field in declared if field in column_names]
    dropped = [field for field in declared if field not in column_names]

    if resolved:
        schema.primary_key = list(resolved)
        schema.columns = build_identity_columns(
            _as_list(getattr(schema, "columns", None)), resolved
        )
        return {"fields": resolved, "source": "user_confirmed", "dropped_fields": dropped}

    schema.primary_key = list(incoming)
    schema.columns = build_identity_columns(
        _as_list(getattr(schema, "columns", None)), []
    )
    return {
        "fields": list(incoming),
        "source": "connector_declared" if incoming else "none",
        "dropped_fields": dropped,
    }


#: 唯一性校验的比较口径说明——平台只能按**自己存储的值**严格比较，这是能力边界，
#: 必须写出来，否则用户会以为"平台说唯一 = 业务上唯一"。
IDENTITY_COMPARISON_SCOPE = (
    "按平台已存储的值做严格比较（区分大小写与首尾空格）。源库若大小写不敏感、"
    "忽略尾随空格，或同一日期有多种写法（2024/1/1 与 2024-01-01），"
    "实际重复可能比这里更多，需要在源库侧再确认一次"
)


async def verify_identity_fields(
    db: Any,
    *,
    datasource: Any,
    table_name: str,
    fields: Sequence[str],
) -> dict[str, Any]:
    """校验这组字段能不能真的当身份：**唯一性 + 空值率**。

    为什么必须有：真机压测（identity_stress 的 `c_dup_business_code` 100 行只有 10 个
    不同编码、`c_null_heavy` 大量空值）里，平台对这些业务键**照单全收**。在线库源暂时
    没事（不持久化行），但文件型源配了重复业务键会让多行算出**同一个 `row_key`**，
    去重/增量对账/发布全部错乱。

    口径：
    - 只对**持久化行**的数据源（文件/托管源）能算；在线库源返回 `not_verified` 并说明原因，
      不假装验证过；
    - **不阻断写入**：重复或空值只作为风险提示返回，用户可能有正当理由；
    - 只统计 `row_state='active'` 的行（软删除行不参与身份）；
    - 比较口径是"平台存储值严格比较"，边界写在 `comparison_scope` 里（见上）。
    """

    from sqlalchemy import text as sa_text

    result: dict[str, Any] = {
        "status": "not_verified",
        "total_rows": 0,
        "distinct_keys": 0,
        "duplicate_rows": 0,
        "empty_rows": 0,
        "reason": "",
        "warning": "",
    }
    names = [_text(field) for field in fields if _text(field)]
    if not names:
        result["reason"] = "没有可校验的字段"
        return result

    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    datasource_type = str(getattr(datasource, "type", "") or "").strip().lower()
    if datasource_type not in LOCAL_STRUCTURED_SOURCE_TYPES:
        result["reason"] = (
            "在线库数据源不持久化行数据，本平台无法校验唯一性；请在源库侧确认后再用"
        )
        return result

    key_expr = " || '\x01' || ".join(
        f"(row_data ->> :f{index})" for index in range(len(names))
    )
    empty_expr = " or ".join(
        f"coalesce(btrim(row_data ->> :f{index}), '') = ''" for index in range(len(names))
    )
    params: dict[str, Any] = {f"f{index}": name for index, name in enumerate(names)}
    params.update({"ds": int(getattr(datasource, "id", 0) or 0), "tbl": table_name})
    row = (
        await db.execute(
            sa_text(
                "select count(*) as total,"
                f" count(*) filter (where {empty_expr}) as empty_rows,"
                f" count(distinct ({key_expr})) as distinct_keys"
                " from datasource_rows"
                " where datasource_id = :ds and table_name = :tbl"
                " and row_state = 'active'"
            ),
            params,
        )
    ).first()
    total = int(getattr(row, "total", 0) or 0)
    empty_rows = int(getattr(row, "empty_rows", 0) or 0)
    distinct_keys = int(getattr(row, "distinct_keys", 0) or 0)
    non_empty = total - empty_rows
    duplicate_rows = max(non_empty - distinct_keys, 0)

    result.update(
        {
            "total_rows": total,
            "distinct_keys": distinct_keys,
            "duplicate_rows": duplicate_rows,
            "empty_rows": empty_rows,
        }
    )
    if total == 0:
        result.update(
            {
                "status": "empty_table",
                "reason": "表里还没有行数据，唯一性需等数据写入后再验证",
            }
        )
        return result
    if duplicate_rows > 0:
        result.update(
            {
                "status": "duplicates",
                "warning": (
                    f"这组字段在 {total} 行里有 {duplicate_rows} 行重复"
                    f"（不同值只有 {distinct_keys} 个）：多行会算出同一个行身份，"
                    "去重/增量对账/发布会错乱。要么换一组唯一字段，要么确认这些重复是"
                    "预期的（此时身份应由另一组字段承担）"
                ),
            }
        )
        return result
    if empty_rows > 0:
        result.update(
            {
                "status": "empty_values",
                "warning": (
                    f"这组字段有 {empty_rows} 行是空值：空值行的行身份只能退化成整行哈希"
                    "（临时身份），业务键变更或列顺序变化会导致身份漂移；建议补默认值或换字段"
                ),
            }
        )
        return result
    result.update({"status": "verified_unique", "comparison_scope": IDENTITY_COMPARISON_SCOPE})
    return result


__all__ = [
    "IDENTITY_SOURCE_COLUMN_MARKED",
    "IDENTITY_SOURCE_NONE",
    "IDENTITY_SOURCE_TABLE_DECLARED",
    "IDENTITY_SOURCE_USER_CONFIRMED",
    "apply_table_identity",
    "build_identity_columns",
    "clear_table_identity",
    "confirmed_identity_keys",
    "identity_check_exclusions",
    "merge_identity_on_schema_refresh",
    "resolve_table_identity",
    "table_column_names",
    "verify_identity_fields",
]
