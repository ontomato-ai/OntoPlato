"""L0 本体技术身份契约：技术键格式守卫、确定性归一化与存量盘点。

本体模型是面向所有同步目标的通用层。对象 ``entity_key``、属性 ``attr_key``
与关系 ``relationship_key`` 是物理标识的唯一来源；``name_en``/``name_zh``
只是展示名，永远不进入物理标识路径（见
docs/superpowers/specs/2026-08-26-发布目标投影契约设计.md）。

本模块提供：

- ``validate_entity_key`` / ``validate_attribute_key`` /
  ``validate_relationship_key``：写入守卫，非法输入抛出带稳定错误码的
  ``TechnicalIdentifierError``，不猜测、不静默改写。
- ``normalize_technical_identifier``：确定性归一化助手，供"输入端可能携带
  展示名"的调用方（Harness 工具、外部本体同步）在写入前显式调用。对已是
  合法技术标识的输入保持幂等（原样返回），因此既不会破坏存量 camelCase
  键，也不会让外部同步的往返身份漂移。
- ``list_technical_key_violations``：只读盘点存量非法键，供迁移前评估。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    OntologyAttribute,
    OntologyEntity,
    OntologyRelationship,
)

TECHNICAL_IDENTIFIER_MAX_LENGTH = 64
RELATIONSHIP_KEY_MAX_LENGTH = 128

_TECHNICAL_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# 跨库最兼容的规范技术键：全小写 snake_case（postgres/mysql/sqlserver/oracle12.2+/
# hive/spark/snowflake/bigquery/M3 均可原样使用、无需引号、无需大小写转换）
_CANONICAL_SNAKE_CASE = re.compile(r"^[a-z][a-z0-9_]*$")

# 跨库保留字并集：SQL-92 保留字 + PostgreSQL/MySQL/SQL Server/Oracle 各家
# 确实保留的关键字（只收“不用引号就出语法错”的词；id/name/type/date 等
# 常用标识符不是保留字，不在集合内，避免业务字段被无谓加前缀）。
CROSS_DB_RESERVED_WORDS = frozenset({
    "all", "and", "any", "as", "asc", "at", "authorization", "begin",
    "between", "both", "by", "case", "cast", "check", "collate", "column",
    "commit", "constraint", "create", "cross", "current", "current_date",
    "current_time", "current_timestamp", "current_user", "cursor", "database",
    "declare", "default", "delete", "desc", "distinct", "drop", "else", "end",
    "escape", "except", "exec", "execute", "exists", "false", "fetch", "first",
    "for", "foreign", "from", "full", "function", "grant", "group", "having",
    "if", "in", "index", "inner", "insert", "intersect", "into", "is", "join",
    "key", "last", "left", "like", "limit", "natural", "not", "null", "offset",
    "on", "only", "or", "order", "outer", "over", "primary", "procedure",
    "references", "return", "returns", "revoke", "right", "rollback", "row",
    "rows", "savepoint", "schema", "select", "set", "some", "table", "then",
    "to", "transaction", "trigger", "true", "union", "unique", "update", "user",
    "using", "values", "view", "when", "where", "while", "with",
})


class TechnicalIdentifierError(ValueError):
    """Raised when a technical key violates the L0 identity contract."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def is_valid_technical_identifier(value: Any) -> bool:
    text = str(value or "").strip()
    return bool(text) and bool(_TECHNICAL_IDENTIFIER.fullmatch(text))


def is_canonical_snake_case(value: Any) -> bool:
    """全小写 snake_case：所有目标库都可原样使用的规范格式。

    属性技术键在写入时还会避开跨库保留字（见 canonical_technical_key
    的 avoid_reserved 参数），这里只检查格式。
    """
    text = str(value or "").strip()
    return bool(text) and bool(_CANONICAL_SNAKE_CASE.fullmatch(text))


def canonical_technical_key(
    value: Any,
    *,
    existing_keys: set[str] | frozenset[str] | None = None,
    max_length: int = TECHNICAL_IDENTIFIER_MAX_LENGTH,
    avoid_reserved: bool = False,
) -> str:
    """写入时的新键风格收敛：新键一律折成跨库最兼容的全小写 snake_case。

    - 已是库内既有键的输入保持原样（身份幂等，不破坏存量 camelCase 键与映射引用）；
    - 输入的规范形式与某个既有键的规范形式一致时，返回该既有键（防止
      AI 一会儿写 camelCase、一会儿写 snake_case 把同一对象拆成两条身份）；
    - 新键（或从未见过的输入）确定性归一化：camelCase→snake_case、全小写、
      非 ASCII 折叠并附加稳定哈希后缀、数字开头加 ``t_`` 前缀；
    - ``avoid_reserved=True``（属性技术键＝目标端裸字段名）时，命中跨库保留字
      并集再加 ``f_`` 前缀；对象/关系键在目标端带发布命名空间前缀，无需避开。

    这样新建的本体对象/属性/关系的技术键在建模阶段就是目标端标准格式，
    后续字段映射、同步与 M3 投影不再需要任何大小写或分隔符转换。
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    # existing_keys 为 None 表示“未知存量”，从严处理：一律按新键收敛；
    # 调用方（写入适配器）总是传入库内既有键集合，保证存量键身份幂等
    if existing_keys is not None:
        if raw in existing_keys:
            return raw
        raw_canonical = normalize_technical_identifier(raw, force_fold=True)
        if raw_canonical:
            for existing in existing_keys:
                if (
                    normalize_technical_identifier(existing, force_fold=True)
                    == raw_canonical
                ):
                    # 输入是既有键的另一种大小写/分隔符写法：沿用既有键，
                    # 避免同一语义被拆成两条身份
                    return existing
    folded = normalize_technical_identifier(raw, force_fold=True)
    if folded and folded[0].isdigit():
        folded = f"t_{folded}"
    if avoid_reserved and folded.casefold() in CROSS_DB_RESERVED_WORDS:
        folded = f"f_{folded}"
    return folded[:max_length]


def sql_projection_name(key: str) -> str:
    """Match SQL target identifier folding for validated technical keys."""
    folded = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key or '').strip()).strip('_').lower()
    return f'_{folded}' if folded and folded[0].isdigit() else folded


def sql_projection_name_issue(kind, key, *, existing_keys=(), entity_key=None, include_exact=False):
    physical = sql_projection_name(key)
    if not physical:
        return None
    reserved = (
        physical == 'object_id' if kind == 'attribute'
        else physical.startswith(('datagov_', 'data_gov_'))
    )
    conflicts = sorted({other for other in existing_keys if (include_exact or other != key) and sql_projection_name(other) == physical})
    if not reserved and not conflicts:
        return None
    occupied = {sql_projection_name(other) for other in existing_keys}
    base = ('business_' + physical if kind == 'attribute' else 'biz_' + physical)[:56].rstrip('_')
    suggested = base
    index = 2
    while suggested in occupied:
        suggested = f'{base}_{index}'
        index += 1
    parameter = 'attr_key' if kind == 'attribute' else 'entity_key'
    return {
        'code': 'platform_reserved_projection_name' if reserved else 'sql_projection_name_collision',
        'kind': kind, 'key': key, 'physical_name': physical, 'entity_key': entity_key,
        'conflicting_keys': conflicts, 'suggested_key': suggested, 'parameter': parameter,
        'message': (f'技术名 {key} 投影为 {physical}，该名称由平台保留。' if reserved
                    else f'技术名 {key} 投影为 {physical}，与 {"、".join(conflicts)} 冲突。'),
        'next_action': f'将 {parameter} 改为 {suggested} 或其他可用技术名，再提交。',
    }


class ProjectionNameConflict(TechnicalIdentifierError):
    def __init__(self, issue):
        super().__init__(issue['code'], issue['message'] + ' ' + issue['next_action'])
        self.issue = issue

    def as_detail(self):
        return {**self.issue, 'message': str(self)}


def _validate_key(
    value: Any,
    *,
    code: str,
    label: str,
    max_length: int,
) -> str:
    key = str(value or "").strip()
    if not key:
        raise TechnicalIdentifierError(
            f"missing_{code}",
            f"缺少技术标识 {label}；请从英文技术名确定性归一化生成，"
            "不能使用中文展示名（name_zh/name_en）。",
        )
    if not _TECHNICAL_IDENTIFIER.fullmatch(key):
        raise TechnicalIdentifierError(
            f"invalid_{code}",
            f"技术标识 {label}='{key}' 不是合法标识：仅允许 "
            "[A-Za-z_][A-Za-z0-9_]*。展示名请写入 name_zh/name_en，"
            "或先经 normalize_technical_identifier 归一化。",
        )
    if len(key) > max_length:
        raise TechnicalIdentifierError(
            f"invalid_{code}",
            f"技术标识 {label}='{key[:32]}…' 长度 {len(key)} 超过上限 {max_length}。",
        )
    return key


def validate_entity_key(value: Any) -> str:
    """Validate an object technical key (entity_key)."""

    return _validate_key(
        value,
        code="entity_key",
        label="entity_key",
        max_length=TECHNICAL_IDENTIFIER_MAX_LENGTH,
    )


def validate_attribute_key(value: Any) -> str:
    """Validate an attribute technical key (attr_key)."""

    return _validate_key(
        value,
        code="attribute_key",
        label="attr_key",
        max_length=TECHNICAL_IDENTIFIER_MAX_LENGTH,
    )


def validate_relationship_key(value: Any) -> str:
    """Validate a relationship technical key (relationship_key)."""

    return _validate_key(
        value,
        code="relationship_key",
        label="relationship_key",
        max_length=RELATIONSHIP_KEY_MAX_LENGTH,
    )


def normalize_technical_identifier(
    value: Any,
    *,
    fallback: str = "",
    force_fold: bool = False,
) -> str:
    """Deterministically fold display text into a legal technical identifier.

    Already-valid technical identifiers are returned unchanged (idempotent),
    so camelCase legacy keys and external-sync round trips stay stable. Only
    non-identifier input (CJK, spaces, punctuation, overlong text) is folded:
    NFKD → ASCII 折叠 → camelCase 切分 → 非标识符字符替换 → 小写；对含非
    ASCII 或超长的输入附加稳定哈希后缀防止碰撞。

    ``force_fold=True`` 始终执行样式归一化（含合法输入的小写/切分），供
    目标投影前"必须输出规范 snake_case"的边界使用；调用方必须保证该结果
    不会回写技术键，否则会破坏幂等性。
    """
    source = str(value or "").strip()
    if not source:
        return fallback
    if _TECHNICAL_IDENTIFIER.fullmatch(source) and not force_fold:
        return source
    normalized_source = unicodedata.normalize("NFKD", source)
    ascii_source = normalized_source.encode("ascii", "ignore").decode("ascii")
    contains_non_ascii = any(ord(char) > 127 for char in source)
    ascii_source = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", ascii_source)
    ascii_source = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", ascii_source)
    text = re.sub(r"[^0-9A-Za-z_]+", "_", ascii_source).strip("_").lower()
    if text and text[0].isdigit():
        text = f"t_{text}"
    requires_suffix = contains_non_ascii or len(text) > TECHNICAL_IDENTIFIER_MAX_LENGTH
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:10]
    if not text:
        text = f"field_{digest}"
    elif requires_suffix:
        suffix = f"_{digest}"
        text = f"{text[:TECHNICAL_IDENTIFIER_MAX_LENGTH - len(suffix)].rstrip('_')}{suffix}"
    return text[:TECHNICAL_IDENTIFIER_MAX_LENGTH]


async def list_technical_key_violations(
    db: AsyncSession,
    *,
    project_id: int | None = None,
    ontology_id: int | None = None,
) -> dict[str, Any]:
    """Read-only inventory of stored keys that violate the L0 identity contract.

    Returns counts plus up to 100 samples per table so a migration can be
    planned without touching data. A key violates the contract when it is
    empty, contains characters outside ``[A-Za-z_][A-Za-z0-9_]*``, or exceeds
    the per-concept length limit.
    """
    conditions = []
    if project_id is not None:
        conditions.append(OntologyEntity.project_id == int(project_id))
    if ontology_id is not None:
        conditions.append(OntologyEntity.ontology_id == int(ontology_id))

    def _violation(key: Any, max_length: int) -> str | None:
        text = str(key or "").strip()
        if not text:
            return "missing"
        if not _TECHNICAL_IDENTIFIER.fullmatch(text):
            return "invalid_format"
        if len(text) > max_length:
            return "too_long"
        return None

    entity_rows = (
        await db.execute(
            select(OntologyEntity.id, OntologyEntity.entity_key, OntologyEntity.name_zh)
            .where(*conditions)
            .order_by(OntologyEntity.id)
            .limit(2000)
        )
    ).all()
    entity_samples = [
        {
            "id": int(row.id),
            "entity_key": str(row.entity_key or ""),
            "name_zh": str(row.name_zh or ""),
            "violation": _violation(row.entity_key, TECHNICAL_IDENTIFIER_MAX_LENGTH),
        }
        for row in entity_rows
        if _violation(row.entity_key, TECHNICAL_IDENTIFIER_MAX_LENGTH)
    ]

    attribute_conditions = []
    if project_id is not None:
        attribute_conditions.append(OntologyEntity.project_id == int(project_id))
    if ontology_id is not None:
        attribute_conditions.append(OntologyAttribute.ontology_id == int(ontology_id))
    attribute_rows = (
        await db.execute(
            select(OntologyAttribute.id, OntologyAttribute.attr_key, OntologyAttribute.name_zh)
            .join(OntologyEntity, OntologyAttribute.entity_id == OntologyEntity.id)
            .where(*attribute_conditions)
            .order_by(OntologyAttribute.id)
            .limit(2000)
        )
    ).all()
    attribute_samples = [
        {
            "id": int(row.id),
            "attr_key": str(row.attr_key or ""),
            "name_zh": str(row.name_zh or ""),
            "violation": _violation(row.attr_key, TECHNICAL_IDENTIFIER_MAX_LENGTH),
        }
        for row in attribute_rows
        if _violation(row.attr_key, TECHNICAL_IDENTIFIER_MAX_LENGTH)
    ]

    relationship_conditions = []
    if project_id is not None:
        relationship_conditions.append(OntologyRelationship.project_id == int(project_id))
    if ontology_id is not None:
        relationship_conditions.append(OntologyRelationship.ontology_id == int(ontology_id))
    relationship_rows = (
        await db.execute(
            select(
                OntologyRelationship.id,
                OntologyRelationship.relationship_key,
                OntologyRelationship.predicate_zh,
            )
            .where(*relationship_conditions)
            .order_by(OntologyRelationship.id)
            .limit(2000)
        )
    ).all()
    relationship_samples = [
        {
            "id": int(row.id),
            "relationship_key": str(row.relationship_key or ""),
            "predicate_zh": str(row.predicate_zh or ""),
            "violation": _violation(row.relationship_key, RELATIONSHIP_KEY_MAX_LENGTH),
        }
        for row in relationship_rows
        if _violation(row.relationship_key, RELATIONSHIP_KEY_MAX_LENGTH)
    ]

    return {
        "scope": {"project_id": project_id, "ontology_id": ontology_id},
        "counts": {
            "entities": len(entity_samples),
            "attributes": len(attribute_samples),
            "relationships": len(relationship_samples),
        },
        "samples": {
            "entities": entity_samples[:100],
            "attributes": attribute_samples[:100],
            "relationships": relationship_samples[:100],
        },
    }


__all__ = [
    "CROSS_DB_RESERVED_WORDS",
    "RELATIONSHIP_KEY_MAX_LENGTH",
    "TECHNICAL_IDENTIFIER_MAX_LENGTH",
    "TechnicalIdentifierError",
    "canonical_technical_key",
    "is_canonical_snake_case",
    "is_valid_technical_identifier",
    "list_technical_key_violations",
    "normalize_technical_identifier",
    "validate_attribute_key",
    "validate_entity_key",
    "validate_relationship_key",
]
