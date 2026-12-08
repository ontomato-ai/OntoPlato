"""结构类字段的**展开草稿**（json_extract 半自动展开，只读、不写规则）。

背景（2026-10-11，用户"让 AI 读样本生成 json_extract 规则草稿"）：
`json/jsonb/array/struct` 这类列在目标端只能按文本存（`type_disposition` 标 lossy），
正解是在映射层展开成多个属性。此前界面只给一句"去规则里展开"，用户还得自己想路径。

这里只做**确定性草稿**：读该列的受控样本（文件源读本地行，在线源走同一 reader 的采样），
按样本统计出顶层键的覆盖率与观察类型，给出 `$.key` 路径与表达式示例。
**不写任何规则/属性**——落库交给规则画布或 Harness 的写工具（人在环）。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import select

from app.models import TableSchema
from services.field_type_contract import canonical_governance_type, type_disposition

logger = logging.getLogger(__name__)

# 能"按键展开"的来源类型（其余不适用本草稿）
STRUCTURED_RAW_TYPES = {
    "json", "jsonb", "array", "list", "struct", "map", "object", "nested", "variant",
}
DEFAULT_SAMPLE_LIMIT = 200
MAX_PROPOSED_PROPERTIES = 40


def _value_kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "numeric"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    text = str(value).strip()
    if not text:
        return "empty"
    lowered = text.lower()
    if lowered in {"true", "false", "是", "否"}:
        return "boolean"
    try:
        float(text.replace(",", ""))
        return "numeric"
    except ValueError:
        pass
    for parser in (lambda item: datetime.fromisoformat(item.replace("Z", "+00:00")), date.fromisoformat):
        try:
            parser(text)
            return "datetime"
        except (ValueError, TypeError):
            continue
    return "text"


def _parse_value(raw: Any) -> tuple[Any, bool]:
    """返回值与"是否解析成功"；字符串先按 JSON 解析，失败则原样返回。"""

    if isinstance(raw, (dict, list)):
        return raw, True
    text = str(raw or "").strip()
    if not text:
        return None, True
    try:
        return json.loads(text), True
    except (ValueError, TypeError):
        return text, False


def _is_identifier(name: str) -> bool:
    return bool(name) and (name[0].isalpha() or name[0] == "_") and all(
        char.isalnum() or char == "_" for char in name
    )


async def build_structured_expansion_draft(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
    field_name: str,
    sample_limit: int = DEFAULT_SAMPLE_LIMIT,
) -> dict[str, Any]:
    """读样本 → 生成 json_extract 展开草稿（只读）。"""

    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(datasource_id),
                TableSchema.table_name == str(table_name or "").strip(),
            )
        )
    ).scalars().first()
    if schema is None:
        return {"supported": False, "reason": "table_not_found", "message": "找不到该表的结构记录。"}

    column = next(
        (
            item
            for item in (schema.columns or [])
            if isinstance(item, dict)
            and str(item.get("name") or "").strip() == str(field_name or "").strip()
        ),
        None,
    )
    if column is None:
        return {"supported": False, "reason": "column_not_found", "message": "找不到该字段。"}

    raw_type = str(column.get("type") or column.get("physical_type") or column.get("data_type") or "").strip()
    disposition = type_disposition(raw_type)
    base_raw = raw_type.split("(", 1)[0].strip().lower()
    if base_raw not in STRUCTURED_RAW_TYPES:
        return {
            "supported": False,
            "reason": "not_structured",
            "source_type": raw_type,
            "canonical_type": canonical_governance_type(raw_type),
            "disposition": disposition,
            "message": f"来源类型 {raw_type or '未登记'} 不是结构类字段，无需按键展开。",
        }

    from services.source_data_reader import SourceDataReader

    limit = max(1, min(int(sample_limit or DEFAULT_SAMPLE_LIMIT), 1000))
    read = await SourceDataReader(db).read_table_sample(
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        table_name=str(table_name or "").strip(),
        limit=limit,
        purpose="structured_expansion_advice",
        columns=[str(field_name or "").strip()],
    )
    rows = list(getattr(read, "rows", None) or [])

    values: list[Any] = []
    parse_failures = 0
    for row in rows:
        raw_value = None
        if isinstance(row, dict):
            raw_value = row.get(field_name)
        else:  # 兼容 ORM/对象行
            raw_value = getattr(row, field_name, None)
        parsed, ok = _parse_value(raw_value)
        if not ok:
            parse_failures += 1
            continue
        if parsed is None:
            continue
        values.append(parsed)

    objects = [value for value in values if isinstance(value, dict)]
    arrays = [value for value in values if isinstance(value, list)]
    kind = "object_expand" if objects else ("array_expand" if arrays else "unparsed")
    if not values:
        return {
            "supported": False,
            "reason": "no_sample_values",
            "source_type": raw_type,
            "disposition": disposition,
            "sample_rows": len(rows),
            "parse_failures": parse_failures,
            "message": "该字段没有可用样本（在线源请先做一次受控采样画像，或改用预览数据）。",
        }

    # 顶层键统计（对象直接取键；数组内的对象按键路径 $[*].key 提示，但注明"需展开为多行"）
    key_stats: dict[str, dict[str, Any]] = {}
    array_of_objects = [item for value in arrays for item in value if isinstance(item, dict)]
    for container in (objects, array_of_objects):
        total = len(container)
        if not total:
            continue
        for record in container:
            for key, item in record.items():
                stat = key_stats.setdefault(str(key), {"present": 0, "kinds": {}, "samples": []})
                stat["present"] += 1
                kind_name = _value_kind(item)
                stat["kinds"][kind_name] = stat["kinds"].get(kind_name, 0) + 1
                if len(stat["samples"]) < 3 and item not in (None, "", [], {}):
                    stat["samples"].append(item if not isinstance(item, (dict, list)) else json.dumps(item, ensure_ascii=False)[:80])

    denominator = len(objects) or len(array_of_objects) or 1
    prefix = "$" if objects else "$[*]"
    properties: list[dict[str, Any]] = []
    for key, stat in key_stats.items():
        dominant_kind = max(stat["kinds"].items(), key=lambda item: item[1])[0] if stat["kinds"] else "unknown"
        properties.append({
            "name": key,
            "name_is_identifier": _is_identifier(key),
            "json_path": f"{prefix}.{key}" if _is_identifier(key) else f"{prefix}['{key}']",
            "observed_type": dominant_kind,
            "coverage": round(stat["present"] / denominator, 4),
            "sample_values": stat["samples"],
        })
    properties.sort(key=lambda item: (-item["coverage"], item["name"]))
    properties = properties[:MAX_PROPOSED_PROPERTIES]

    notes = [
        f"依据为**样本** {len(values)} 行（不是全量）；覆盖率按样本统计。",
        "键名不是合法标识符的字段需要在本体里改业务名（路径用中括号写法）。",
    ]
    warnings: list[str] = []
    if parse_failures:
        warnings.append(f"{parse_failures} 行样本不是合法 JSON，已跳过（该列可能混有非结构化值）。")
    if arrays and not objects:
        warnings.append("样本是数组：按 $[*].key 展开需要目标端支持「一行拆多行」，当前 M3 是扁平结构，建议先确认展开方式。")
    if len(key_stats) > MAX_PROPOSED_PROPERTIES:
        warnings.append(f"样本键过多（{len(key_stats)} 个），只列出覆盖率最高的 {MAX_PROPOSED_PROPERTIES} 个。")

    return {
        "supported": True,
        "kind": kind,
        "source_type": raw_type,
        "canonical_type": canonical_governance_type(raw_type),
        "disposition": disposition,
        "basis": "controlled_sample",
        "sample_rows": len(rows),
        "parsed_rows": len(values),
        "parse_failures": parse_failures,
        "object_rows": len(objects),
        "array_rows": len(arrays),
        "properties": properties,
        "expression_hint": "json_extract({table}.{field}, '{path}')",
        "notes": notes,
        "warnings": warnings,
        "next_action": "在规则画布按此草稿建立属性与 json_extract 规则；草稿不会自动落库。",
    }
