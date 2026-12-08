"""从冻结属性约束渲染供目标消费的枚举说明。"""

from __future__ import annotations

import json
import math
import re
from typing import Any


_ENUM_LABELS = {"confirmed": "可选值", "observed": "样本已观察值"}
_LEGACY_ENUM_PREFIX = re.compile(r"[（(]\s*(?:可选值|值域|样本值|样本已观察值)\s*[:：]")


def _value_text(value: Any) -> str | None:
    if isinstance(value, str):
        # 空字符串、首尾空格和清单分隔符必须可辨认，否则不能据此构造等值条件。
        if not value or value != value.strip() or re.search(r'[、,，;；=＝\s"\\]', value):
            return json.dumps(value, ensure_ascii=False)
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (bool, int, float)):
        return json.dumps(value)
    return None


def property_enum_suffix(prop: dict[str, Any]) -> str:
    constraints = prop.get("constraint_spec")
    if not isinstance(constraints, dict):
        return ""

    allowed = constraints.get("enum")
    if isinstance(allowed, dict):
        allowed = allowed.get("values")
    allowed_values = list(dict.fromkeys(
        text for value in allowed if (text := _value_text(value)) is not None
    )) if isinstance(allowed, list) else []
    allowed_suffix = f"（可选值：{'、'.join(allowed_values)}）" if allowed_values else ""

    dictionary = constraints.get("enum_dictionary")
    if isinstance(dictionary, dict):
        items = dictionary.get("items")
        completeness = dictionary.get("completeness")
        if isinstance(items, list) and isinstance(completeness, str) and completeness in _ENUM_LABELS:
            labels_by_value: dict[str, set[str]] = {}
            for item in items:
                if not isinstance(item, dict):
                    continue
                value = item.get("value")
                value_text = _value_text(value)
                if value_text is None:
                    continue
                evidence_labels = labels_by_value.setdefault(value_text, set())
                label = item.get("label")
                if isinstance(label, str) and label.strip() and label != value:
                    evidence_labels.add(label)
            if labels_by_value:
                values = [
                    f"{value}＝{next(iter(labels))}" if len(labels) == 1 else value
                    for value, labels in labels_by_value.items()
                ]
                dictionary_suffix = f"（{_ENUM_LABELS[completeness]}：{'、'.join(values)}）"
                if completeness == "observed":
                    return allowed_suffix + dictionary_suffix
                return dictionary_suffix

    return allowed_suffix


def strip_legacy_enum_suffix(description: str) -> str:
    """只剥离结尾的显式枚举括注，保留业务正文及其它括注。"""
    text = description.rstrip()
    while text.endswith((")", "）")):
        # 支持旧枚举的值或标签中也包含括号。
        depth = 0
        for index in range(len(text) - 1, -1, -1):
            char = text[index]
            if char in ")）":
                depth += 1
            elif char in "(（":
                depth -= 1
                if depth == 0:
                    break
        else:
            return text
        if not _LEGACY_ENUM_PREFIX.match(text, index):
            return text
        text = text[:index].rstrip()
    return text
