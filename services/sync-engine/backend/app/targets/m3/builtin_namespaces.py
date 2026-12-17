# -*- coding: utf-8 -*-
"""M3 自带（系统）命名空间的判定。

为什么需要它：`从 M3 导入命名空间` 会把 M3 服务器上所有根命名空间列成候选。M3 自身
会带一批系统命名空间（真实 M3 服务器实测：`matrix`、`memory`、`my_namespace_sys`、
`my_namespace_sys_log`），它们承载 M3 的元数据/记忆/系统日志。把这些命名空间导入本
平台，用户就会对着系统数据建模、发布、甚至「清空数据 / 结构收敛」，很容易把 M3 自己的
基础设施数据写坏——所以必须在**服务端**就从候选里剔除（前端只做防御性过滤，不作为唯一判据）。

判定口径（单一事实源）：
1. 精确名单：见 `M3_BUILTIN_NAMESPACE_NAMES`；
2. 前缀族：见 `M3_BUILTIN_NAMESPACE_PREFIXES`（M3 的系统命名空间带同前缀兄弟，如
   `my_namespace_sys_log`；用「等于前缀」或「前缀 + `_`」匹配，避免误伤
   `my_namespace_system_demo` 这类用户自建名）；
3. 名字大小写不敏感，允许带前导 `/`（M3 返回的 `name` 形如 `/matrix`）。

新增系统命名空间时只改这里，`main.py` 的候选列表与批量导入两处都会生效。
"""

from __future__ import annotations

from typing import Any, Iterable

# M3 自带系统命名空间（实测于 dataagent-demo-test001 真实服务器）
M3_BUILTIN_NAMESPACE_NAMES = frozenset({
    "matrix",
    "memory",
    "my_namespace_sys",
    "my_namespace_sys_log",
})

# 系统命名空间前缀族：`<prefix>` 或 `<prefix>_*`
M3_BUILTIN_NAMESPACE_PREFIXES = ("my_namespace_sys",)


def normalize_namespace_name(value: Any) -> str:
    """把 M3 返回的名字归一化成可比较的形式：去空白、去前导 `/`、小写。"""

    text = str(value or "").strip().strip("/")
    return text.lower()


def is_m3_builtin_namespace(name: Any) -> bool:
    """该名字是否是 M3 自带的系统命名空间。"""

    normalized = normalize_namespace_name(name)
    if not normalized:
        return False
    if normalized in M3_BUILTIN_NAMESPACE_NAMES:
        return True
    return any(
        normalized == prefix or normalized.startswith(f"{prefix}_")
        for prefix in M3_BUILTIN_NAMESPACE_PREFIXES
    )


def filter_m3_builtin_namespaces(names: Iterable[Any]) -> list[str]:
    """返回 names 里属于系统命名空间的那部分（保序、去重）。"""

    seen: set[str] = set()
    filtered: list[str] = []
    for item in names:
        normalized = normalize_namespace_name(item)
        if not normalized or normalized in seen:
            continue
        if is_m3_builtin_namespace(normalized):
            seen.add(normalized)
            filtered.append(normalized)
    return filtered


__all__ = [
    "M3_BUILTIN_NAMESPACE_NAMES",
    "M3_BUILTIN_NAMESPACE_PREFIXES",
    "filter_m3_builtin_namespaces",
    "is_m3_builtin_namespace",
    "normalize_namespace_name",
]
