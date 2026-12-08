"""对象分类契约：业务关联实体是真实对象，纯技术桥表只承载关系。"""
from typing import Any, Mapping

DEFAULT_ENTITY_TYPE = "business_entity"
ENTITY_TYPE_DESCRIPTION = (
    "对象分类：business_entity 业务实体；association_entity 业务关联实体（有独立业务身份或属性，保留真实对象）；"
    "事件事实及历史自定义字符串保持兼容。纯技术桥表只作为关系映射，不得创建为对象。"
)
# 只拒绝显式技术类型，不依据对象名称、外键数量或来源表结构推断。
PURE_JUNCTION_TYPES = frozenset({"pure_junction", "pure_junction_table", "technical_junction", "technical_junction_table", "technical_bridge", "technical_bridge_table", "junction_table"})


def validate_entity_type(value: Any) -> Any:
    if isinstance(value, str) and value.strip().lower() in PURE_JUNCTION_TYPES:
        raise ValueError("纯技术桥表不是对象，请通过关系映射声明桥表；业务关联实体请显式选择 association_entity。")
    return value


def resolve_entity_type(payload: Mapping[str, Any], existing: str | None = None) -> str:
    """显式分类优先，兼容旧 type；缺省保留既有值，新增才用业务实体。"""
    value = payload.get("entity_type")
    if value is None or value == "":
        value = payload.get("type")
    validate_entity_type(value)
    return value or existing or DEFAULT_ENTITY_TYPE
