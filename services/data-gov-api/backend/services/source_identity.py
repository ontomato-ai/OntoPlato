"""源标识（表名/字段名）的权威归一化。

全链路的「源标识」归一化必须统一走这里，禁止各层各自实现不同的 token 化：
- 表名：``canonical_source_token``（casefold + 删除分隔符 + 保留 Unicode 中文）。
- 字段名：``canonical_field_token``（casefold + 保留标点，因字段名里的下划线/点号是技术名的一部分）。

历史问题：中文表名 / 哈希表名 / 下划线 / 连字符在「接入 → 物化 → 工具返回 → 写入 →
校验 → 字段映射 → 数据映射 → 发布 → data-sync」各层被不同函数归一化
（有的删下划线、有的只 casefold、有的删中文），导致同一张表在不同层对不上。
"""

from __future__ import annotations

from typing import Any


def canonical_source_token(value: Any) -> str:
    """表名的权威归一化：casefold + 删分隔符 + 保留 Unicode 中文。

    ``customer_service`` == ``customer-service`` == ``customer service``
    == ``CUSTOMER_SERVICE``；中文「会话」原样保留。
    """
    return "".join(
        ch for ch in str(value or "").strip().casefold() if ch.isalnum()
    )


def canonical_field_token(value: Any) -> str:
    """字段名的权威归一化：casefold + 保留标点。

    字段名的下划线 / 点号等是技术名的一部分（``order_id`` 与 ``order.id`` 不同），
    只做大小写归一化，不删分隔符。
    """
    return str(value or "").strip().casefold()
