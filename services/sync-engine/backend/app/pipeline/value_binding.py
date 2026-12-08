"""关系/身份取值的**唯一解析口径**：把来源里的嵌套值投影成可比较的键。

背景（2026-10-23，项目 317 真机）：明道云等 API 的「关联记录」返回
``[{"sid": "…", "name": "…"}]``，``sid`` 恰好就是目标行的 ``rowid``；而平台此前把整个
数组 ``str()`` 成字符串参与 join / 身份比较 → 受控样本 0 命中、关系无法物化。
同一份真实样本归一化后实测 **15/15 命中**，所以问题在平台取值，不在数据源。

设计口径（provider 无关，泛化到任意 API 形态）：

- **不改原始值**：只在 join / 身份解析时投影；展示、JSON 属性、文本映射仍用原值。
- **自动识别**：list-of-dict 按键优先序取键；list-of-scalar 原样；JSON 文本先解析；
  dict 取键优先序第一个可用键。
- **显式覆盖**：``value_binding = {"key_path": "[*].sid"}``（路径语法与平台
  ``json_extract`` 同形：``$.a[0].b`` / ``items[*].id``），显式优先于自动识别。
- **多值**：统一返回列表；join 侧 P0 只接受单值，身份键必须单值——
  宁可显式报「多值歧义」，也不静默取第一个写错关系。

``data-sync-service/backend/app/pipeline/value_binding.py`` 是**逐字对齐**的实现，
两侧必须保持一致（由金文件测试锁定），否则会出现「校验说连得上、同步发不出边」。
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

# 键优先序：先业务稳定键，再通用主键；name 这类展示字段不作为键（不稳定）。
KEY_PRIORITY: tuple[str, ...] = (
    "sid",
    "id",
    "uuid",
    "code",
    "key",
    "value",
    "rowid",
    "_id",
)

_PATH_TOKEN_RE = re.compile(r"\.?([^.\[\]]+)|\[(\d+|\*)\]")


def canonical_identity_value(value: Any) -> Any:
    """Normalize typed numbers only; business strings remain exact identities."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return value
    if isinstance(value, int):
        return value
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    if not number.is_finite():
        return value
    if number == 0:
        return 0
    fixed = format(number, "f")
    if "." in fixed:
        fixed = fixed.rstrip("0").rstrip(".")
    return int(fixed) if "." not in fixed else fixed


def canonical_key_text(value: Any) -> str:
    value = canonical_identity_value(value)
    return "" if value is None else str(value).strip()


def composite_lookup_key(values: Sequence[Any]) -> str:
    """Encode ordered scalar components without delimiter collisions."""
    if any(not isinstance(value, (str, bool, int, float, Decimal)) for value in values):
        return ""
    parts = [canonical_key_text(value) for value in values]
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":")) if parts and all(parts) else ""


def _text(value: Any) -> str:
    return canonical_key_text(value)


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def path_tokens(path: Any) -> list[Any]:
    """路径 → 令牌（``str`` 键 / ``int`` 下标 / ``"*"`` 通配）。

    支持 ``$.a.b`` / ``a.b`` / ``items[0].id`` / ``[0].name`` / ``[*].sid``。
    """

    raw = _text(path)
    if raw.startswith("$"):
        raw = raw[1:]
    tokens: list[Any] = []
    for match in _PATH_TOKEN_RE.finditer(raw):
        index = match.group(2)
        if index is not None:
            tokens.append("*" if index == "*" else int(index))
            continue
        name = _text(match.group(1))
        if name:
            tokens.append(name)
    return tokens


def _json_text(value: Any) -> Any:
    """JSON 文本 → 对象；解析失败原样返回（脏数据不在这里抛异常）。"""

    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text or text[0] not in "[{":
        return value
    try:
        return json.loads(text, parse_float=Decimal)
    except (TypeError, ValueError):
        return value


def _iter_path(values: Iterable[Any], tokens: Sequence[Any]) -> list[Any]:
    current: list[Any] = list(values)
    for token in tokens:
        expanded: list[Any] = []
        for item in current:
            if token == "*":
                if isinstance(item, (list, tuple)):
                    expanded.extend(item)
                continue
            if isinstance(token, int):
                if isinstance(item, (list, tuple)) and -len(item) <= token < len(item):
                    expanded.append(item[token])
                continue
            if isinstance(item, Mapping) and token in item:
                expanded.append(item[token])
        current = expanded
        if not current:
            return []
    return current


def _auto_key(value: Any, key_priority: Sequence[str]) -> list[Any]:
    """自动识别：从已解析的对象/数组里按优先序取键值。"""

    if isinstance(value, Mapping):
        for key in key_priority:
            candidate = value.get(key)
            if _text(candidate):
                return [candidate]
        return []
    if isinstance(value, (list, tuple)):
        collected: list[Any] = []
        for item in value:
            if isinstance(item, Mapping):
                picked = False
                for key in key_priority:
                    candidate = item.get(key)
                    if _text(candidate):
                        collected.append(candidate)
                        picked = True
                        break
                if picked:
                    continue
                # 对象里没有可用键：保留其可读值（字符串化后参与比较，通常是 name）
                continue
            elif _text(item):
                collected.append(item)
        return collected
    if _text(value):
        return [value]
    return []


def resolve_raw_values(raw_value: Any, binding: Any = None) -> list[Any]:
    """把来源值投影成**可比较的键列表**（去空、去重保序）。

    - ``binding.key_path`` 存在 → 按路径取值（支持 ``[*]`` 多值）；
    - 否则自动识别（键优先序见 ``KEY_PRIORITY`` / ``binding.key_priority``）。
    """

    spec = _as_dict(binding)
    key_priority = tuple(
        _text(item) for item in (spec.get("key_priority") or KEY_PRIORITY) if _text(item)
    ) or KEY_PRIORITY
    payload = _json_text(raw_value)
    key_path = _text(spec.get("key_path") or spec.get("path"))
    if key_path:
        leaves = _iter_path([payload], path_tokens(key_path))
        values = [*leaves]
    else:
        values = _auto_key(payload, key_priority)
    return values


def resolve_values(raw_value: Any, binding: Any = None) -> list[str]:
    values = resolve_raw_values(raw_value, binding)
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        text = _text(item)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def resolve_single(
    raw_value: Any, binding: Any = None
) -> tuple[str | None, str]:
    """单值解析：返回 ``(值, 状态)``，状态为 ``ok`` / ``blank`` / ``ambiguous``。

    join/身份在 P0 只接受单值；多值语义（一对多扇出）留待后续能力，先显式暴露，
    避免"静默取第一个"产出错误的关系边。
    """

    values = resolve_values(raw_value, binding)
    if not values:
        return None, "blank"
    if len(values) > 1:
        return None, "ambiguous"
    return values[0], "ok"


def infer_value_binding(sample_values: Iterable[Any]) -> dict[str, Any] | None:
    """从样本推断一份可下发的取值契约（诊断/后续固化用）。

    只在样本里确实出现「对象数组 + 稳定键」时返回 ``key_path``，否则返回 ``None``
    （表示维持自动识别，不额外声明）。纯函数，便于测试与前端提示。
    """

    shapes: set[str] = set()
    key_hits: dict[str, int] = {}
    for raw in sample_values:
        value = _json_text(raw)
        if isinstance(value, (list, tuple)):
            dict_items = [item for item in value if isinstance(item, Mapping)]
            if not dict_items:
                shapes.add("list_of_scalars")
                continue
            shapes.add("list_of_objects")
            for item in dict_items:
                for key in KEY_PRIORITY:
                    if _text(item.get(key)):
                        key_hits[key] = key_hits.get(key, 0) + 1
                        break
        elif isinstance(value, Mapping):
            shapes.add("object")
        elif _text(value):
            shapes.add("scalar")
    if shapes != {"list_of_objects"} or not key_hits:
        return None
    best_key = max(key_hits, key=lambda key: key_hits[key])
    return {
        "mode": "auto",
        "shape": "list_of_objects",
        "key_path": f"[*].{best_key}",
        "key_priority": list(KEY_PRIORITY),
    }


def attach_value_bindings(
    columns: Iterable[Any],
    sample_rows: Iterable[Any],
) -> list[Any]:
    """在 schema 识别阶段为「嵌套结构」列补一份 ``value_binding``（可审阅、可覆盖）。

    - 只补**尚未声明**的列（人工/Provider 已给的契约不覆盖）；
    - 只依据受控样本推断（list-of-object 且有稳定键），普通标量列不写；
    - 结果落进 ``table_schemas.columns[]``，关系写入时再固化进规则，供校验/预览/同步共用。
    """

    rows = [row for row in (sample_rows or []) if isinstance(row, Mapping)]
    result: list[Any] = []
    for column in columns or []:
        if not isinstance(column, Mapping):
            result.append(column)
            continue
        item = dict(column)
        existing = item.get("value_binding")
        if isinstance(existing, Mapping):
            result.append(item)
            continue
        name = _text(
            item.get("name")
            or item.get("field_name")
            or item.get("column_name")
            or item.get("field")
        )
        if not name:
            result.append(item)
            continue
        binding = infer_value_binding(row.get(name) for row in rows)
        if binding:
            item["value_binding"] = {**binding, "source": "detected"}
        result.append(item)
    return result
