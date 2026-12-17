"""问数外部本体同步的确定性快照与三方差异工具。

该模块不执行远端请求，也不写本体表。它只负责把协议快照归一化、计算
稳定校验和，并按对象/属性/关系的技术身份计算 base/local/remote 差异。
"""

from __future__ import annotations

import hashlib
import json
import logging
from copy import deepcopy
from typing import Any, Iterable

from services.field_type_contract import UNKNOWN_TYPE_FALLBACK
from services.ontology_technical_identity import normalize_technical_identifier
from services.ontology_enum_contract import sanitize_public_description
from services.property_descriptions import property_enum_suffix, strip_legacy_enum_suffix

logger = logging.getLogger(__name__)


# ── 与 data-sync-service 的 M3 投影保持一致 ─────────────────────────────
# 问数 JSONRule 里的技术名是 M3 归一化后的产物（类型映射、保留字 f_ 前缀、
# 关系名小写）。回读比对时必须做同样的归一化，否则会把平台自身的投影差异
# 误判成「问数更新」。改 data-sync-service 的 m3_type / m3_identifier /
# m3_relation_type_name / resolve_relation_edge_names 时需同步这里。
_M3_TYPE_MAP = {
    "string": "varchar", "varchar": "varchar", "char": "varchar", "text": "text",
    "reference": "varchar", "enum": "varchar", "int": "int", "integer": "int",
    "smallint": "int", "bigint": "bigint", "long": "bigint", "number": "double",
    "float": "double", "double": "double", "decimal": "double", "numeric": "double",
    "date": "date", "datetime": "timestamp", "timestamp": "timestamp",
    "boolean": "boolean", "bool": "boolean", "json": "text", "array": "text", "object": "text",
}

_M3_RESERVED_WORDS = frozenset({
    "keys", "indexs", "values", "order", "group", "select", "insert",
    "update", "delete", "create", "drop", "from", "to", "by", "with",
    "as", "where", "limit", "offset", "and", "or", "not", "null",
    "true", "false", "is",
})


def _canonical_type(value: Any) -> str:
    raw = str(value or "").split("(", 1)[0].strip().lower()
    if not raw:
        return UNKNOWN_TYPE_FALLBACK
    mapped = _M3_TYPE_MAP.get(raw)
    if mapped:
        return mapped
    # 未登记的属性类型不能悄悄变成 varchar：M3 必须有具体类型，这里兜底，但写日志，
    # 否则「模型里出现了平台不认识的类型」这条事实会被静默洗掉（2026-09-17 审计）。
    logger.warning(
        "external ontology sync: unknown attribute type %r projected to %s",
        raw,
        UNKNOWN_TYPE_FALLBACK,
    )
    return UNKNOWN_TYPE_FALLBACK


def _demangle_m3_class_name(value: Any) -> str:
    """去掉 M3 保留字的 ``f_`` 前缀，使问数端 ``f_order`` 与本地 ``order`` 匹配。"""
    text = str(value or "").strip()
    if text.startswith("f_") and text[2:] in _M3_RESERVED_WORDS:
        return text[2:]
    return text


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _clean(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def _without_runtime(value: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(value)
    for key in ("layout", "runtime_metadata", "metadata", "ui", "created_at", "updated_at"):
        result.pop(key, None)
    return result


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _attribute_name(attribute: dict[str, Any]) -> str:
    # L0 契约：技术名（attr_key/field_name/name）优先，name_en 是英文展示名、
    # 会带 CamelCase 大小写，绝不能当作属性技术身份，否则本地 AgentID 与问数
    # agent_id 会被误判成两个属性。
    return str(
        attribute.get("attr_key")
        or attribute.get("field_name")
        or attribute.get("fieldName")
        or attribute.get("name")
        or attribute.get("name_en")
        or ""
    ).strip()


def _class_name(item: dict[str, Any]) -> str:
    value = str(
        item.get("entity_key")
        or item.get("class_name")
        or item.get("className")
        or item.get("name")
        or ""
    ).strip()
    if value.startswith("/"):
        value = value.rstrip("/").rsplit("/", 1)[-1]
    return value


def _normalize_class(item: dict[str, Any]) -> dict[str, Any]:
    row = _without_runtime(item)
    row["source_name"] = str(item.get("name") or item.get("className") or item.get("class_name") or "").strip()
    # L0 技术身份契约：类名/属性名是物理标识唯一来源，写入前统一确定性
    # 归一化；已是合法标识的输入原样保留，保证外部同步往返身份不漂移。
    row["class_name"] = normalize_technical_identifier(_demangle_m3_class_name(_class_name(item)))
    row["name_en"] = str(item.get("name_en") or row["class_name"]).strip()
    row["name_zh"] = str(item.get("name_zh") or item.get("showName") or item.get("class_alias") or row["class_name"]).strip()
    row["description"] = str(item.get("description") or item.get("desc") or "")
    attrs = item.get("attributes")
    if attrs is None:
        attrs = item.get("properties")
    if attrs is None:
        attrs = item.get("attrs")
    row["attributes"] = [
        _normalize_attribute(attr)
        for attr in _as_list(attrs)
        if isinstance(attr, dict) and _attribute_name(attr)
    ]
    row["attributes"].sort(key=lambda value: value["name"])
    return row


def _normalize_attribute(item: dict[str, Any]) -> dict[str, Any]:
    row = _without_runtime(item)
    # L0 技术身份契约：attr_key 是属性物理标识唯一来源；归一化后
    # name/attr_key/field_name 保持一致，往返身份确定。
    normalized_name = normalize_technical_identifier(_attribute_name(item))
    row["name"] = normalized_name
    row["attr_key"] = normalized_name
    row["field_name"] = normalized_name
    row["name_en"] = str(item.get("name_en") or row["name"]).strip()
    row["name_zh"] = str(item.get("name_zh") or item.get("showName") or item.get("alias") or row["name"]).strip()
    row["data_type"] = str(item.get("data_type") or item.get("type") or "string").strip()
    row["description"] = str(item.get("description") or item.get("desc") or "")
    if "enable" in item and "enabled" not in row:
        row["enabled"] = item.get("enable")
    return row


def _normalize_relationship(item: dict[str, Any], key: str | None = None) -> dict[str, Any]:
    row = _without_runtime(item)
    relationship_key = str(
        item.get("relationship_key")
        or item.get("relationshipKey")
        or item.get("edge_name")
        or item.get("relationType")
        or key
        or ""
    ).strip()
    row["relationship_key"] = normalize_technical_identifier(relationship_key)
    row["from_class"] = normalize_technical_identifier(_demangle_m3_class_name(_endpoint_class_name(item.get("from_class") or item.get("fromClass"))))
    row["to_class"] = normalize_technical_identifier(_demangle_m3_class_name(_endpoint_class_name(item.get("to_class") or item.get("toClass"))))
    # 本地本体的英文谓词是 edge_name；问数回读只有 relationType（即 M3 解析后的
    # 小写关系名），两边都落到同一字段才能精确比较。
    row["predicate_en"] = str(item.get("predicate_en") or item.get("predicate") or item.get("edge_name") or relationship_key).strip()
    row["predicate_zh"] = str(item.get("predicate_zh") or item.get("edge_alias") or item.get("desc") or relationship_key).strip()
    # 问数关系里的 desc 是中文谓词（edge_alias），不是关系描述；关系描述本地才持有。
    row["description"] = str(item.get("description") or "").strip()
    return row


def _endpoint_class_name(value: Any) -> str:
    text = str(value or "").strip().rstrip("/")
    return text.rsplit("/", 1)[-1] if text.startswith("/") else text


def _class_comparable(item: dict[str, Any]) -> dict[str, Any]:
    # 只比较问数端真实承载并会回读的语义字段：中文名与描述。
    # name_en / entity_type 问数不承载（回读缺失），不参与比对，避免误报。
    return {
        "class_name": item.get("class_name") or "",
        "name_zh": item.get("name_zh") or item.get("class_alias") or item.get("showName") or item.get("alias") or "",
        "description": item.get("description") or item.get("desc") or "",
    }


def _attribute_comparable(item: dict[str, Any], class_name: str) -> dict[str, Any]:
    # 比较发布描述的投影，避免已发布的枚举括注被识别为远端编辑。
    description = item.get("description") or item.get("desc") or ""
    suffix = property_enum_suffix(item)
    if suffix:
        description = sanitize_public_description(
            strip_legacy_enum_suffix(description), item.get("name_zh") or item.get("name") or "",
        ) + suffix
    return {
        "class_name": class_name,
        "name": item.get("name") or "",
        "name_zh": item.get("name_zh") or item.get("showName") or item.get("alias") or "",
        "data_type": _canonical_type(item.get("data_type") or item.get("type") or "string"),
        "description": description,
        "enabled": item.get("enabled", item.get("enable", True)) is not False,
    }


def _relationship_comparable(item: dict[str, Any]) -> dict[str, Any]:
    # 问数关系只回读 relationType/fromClass/toClass/desc（desc=中文谓词）。
    # 英文谓词不可靠：唯一边问数会小写（basedOn→basedon），重名边 relationType
    # 直接是 relationship_key（不再是语义谓词），故英文谓词不参与比对。
    return {
        "from_class": item.get("from_class") or item.get("fromClass") or "",
        "to_class": item.get("to_class") or item.get("toClass") or "",
        "predicate_zh": item.get("predicate_zh") or item.get("edge_alias") or item.get("desc") or "",
    }


def normalize_external_snapshot(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """归一化问数 JSONRule 或主后端本体快照，保留 namespace 原值。"""

    source = snapshot if isinstance(snapshot, dict) else {}
    namespace = str(source.get("namespace") or source.get("publish_namespace") or "").strip()
    classes = source.get("classes")
    if classes is None:
        classes = source.get("ontology_classes")
    if classes is None and isinstance(source.get("classDefs"), list):
        classes = source.get("classDefs")
    normalized_classes = [
        _normalize_class(item)
        for item in _as_list(classes)
        if isinstance(item, dict) and _class_name(item)
    ]
    normalized_classes.sort(key=lambda value: value["class_name"])

    relationships = source.get("relationships")
    if relationships is None:
        relationships = source.get("relations")
    if relationships is None and isinstance(source.get("relationshipDefs"), dict):
        relationships = [
            _normalize_relationship(item, key)
            for key, item in source["relationshipDefs"].items()
            if isinstance(item, dict)
        ]
    else:
        relationships = [
            _normalize_relationship(item)
            for item in _as_list(relationships)
            if isinstance(item, dict)
        ]
    relationships = [item for item in relationships if item.get("relationship_key")]
    relationships.sort(key=lambda value: value["relationship_key"])

    return {
        "namespace": namespace,
        "version": str(source.get("version") or "").strip(),
        "classes": normalized_classes,
        "relationships": relationships,
    }


def build_snapshot_checksum(snapshot: dict[str, Any] | None) -> str:
    normalized = normalize_external_snapshot(snapshot)
    encoded = json.dumps(_clean(normalized), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _relationship_identities(normalized: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """按 JSONRule 的口径解析关系身份。

    问数回读的关系身份是 ``relationType``：edge_name 唯一时用小写 edge_name，
    出现同名谓词时用 relationship_key（与 data-sync-service 的
    ``resolve_relation_edge_names`` 一致）。本地快照同时带 edge_name 和
    relationship_key，这里按同一规则解析，使两边身份一致。
    """
    rels = normalized.get("relationships") or []
    edge_counts: dict[str, int] = {}
    for rel in rels:
        edge = str(rel.get("edge_name") or "").strip().lower()
        if edge:
            edge_counts[edge] = edge_counts.get(edge, 0) + 1
    result: list[tuple[str, dict[str, Any]]] = []
    for rel in rels:
        key = str(rel.get("relationship_key") or "").strip()
        edge = str(rel.get("edge_name") or "").strip().lower()
        identity = edge if (edge and edge_counts.get(edge, 0) == 1) else key.lower()
        if identity:
            result.append((f"relationship:{identity}", rel))
    return result


def _identity_kind(identity: str) -> str:
    if identity.startswith("class:") and ".attribute:" not in identity:
        return "class"
    if ".attribute:" in identity:
        return "attribute"
    if identity.startswith("relationship:"):
        return "relationship"
    return "unknown"


def _field_labels(kind: str) -> dict[str, str]:
    if kind == "class":
        return {"class_name": "技术名", "name_zh": "中文名", "description": "描述"}
    if kind == "attribute":
        return {"name": "属性名", "name_zh": "显示名", "data_type": "类型", "description": "描述", "enabled": "启用"}
    if kind == "relationship":
        return {
            "from_class": "起始对象",
            "to_class": "终止对象",
            "predicate_zh": "中文谓词",
        }
    return {}


def _display_name(kind: str, value: dict[str, Any]) -> str:
    if kind == "class":
        return str(value.get("name_zh") or value.get("class_name") or "").strip()
    if kind == "attribute":
        return str(value.get("name_zh") or value.get("name") or "").strip()
    if kind == "relationship":
        return str(value.get("predicate_zh") or value.get("relationship_key") or "").strip()
    return ""


def _field_changes(before: dict[str, Any] | None, after: dict[str, Any] | None, kind: str) -> list[dict[str, Any]]:
    labels = _field_labels(kind)
    before = before or {}
    after = after or {}
    changes: list[dict[str, Any]] = []
    for field in sorted(set(before) | set(after)):
        old = before.get(field)
        new = after.get(field)
        if old == new:
            continue
        changes.append({
            "field": field,
            "label": labels.get(field, field),
            "old": old,
            "new": new,
        })
    return changes


def _identity_rows(snapshot: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    normalized = normalize_external_snapshot(snapshot)
    rows: dict[str, dict[str, Any]] = {}
    for cls in normalized["classes"]:
        class_name = cls["class_name"]
        rows[f"class:{class_name}"] = _class_comparable(cls)
        for attr in cls["attributes"]:
            rows[f"class:{class_name}.attribute:{attr['name']}"] = _attribute_comparable(attr, class_name)
    for identity, rel in _relationship_identities(normalized):
        rows[identity] = _relationship_comparable(rel)
    return rows


def _identity_payload_rows(snapshot: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    normalized = normalize_external_snapshot(snapshot)
    rows: dict[str, dict[str, Any]] = {}
    for cls in normalized["classes"]:
        class_name = cls["class_name"]
        rows[f"class:{class_name}"] = deepcopy(cls)
        for attr in cls["attributes"]:
            rows[f"class:{class_name}.attribute:{attr['name']}"] = {
                **deepcopy(attr),
                "class_name": class_name,
            }
    for identity, rel in _relationship_identities(normalized):
        rows[identity] = deepcopy(rel)
    return rows


def _item(
    identity: str,
    value: dict[str, Any],
    *,
    change_type: str,
    side: str,
    kind: str | None = None,
    changes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    resolved_kind = kind or _identity_kind(identity)
    return {
        "identity": identity,
        "kind": resolved_kind,
        "name_zh": _display_name(resolved_kind, value),
        "change_type": change_type,
        "side": side,
        "value": value,
        "changes": changes or [],
    }


def classify_snapshot_diff(
    base: dict[str, Any] | None,
    local: dict[str, Any] | None,
    remote: dict[str, Any] | None,
) -> dict[str, list[dict[str, Any]]]:
    """按技术身份计算三方差异。

    remote_only/remote_deleted 是可以直接应用的远端变更候选；conflicts 表示
    本地和远端都相对 base 改过同一身份，交给用户在工作台确认，不自动覆盖。
    """

    base_rows, local_rows, remote_rows = map(_identity_rows, (base, local, remote))
    base_payloads, local_payloads, remote_payloads = map(
        _identity_payload_rows,
        (base, local, remote),
    )
    remote_only: list[dict[str, Any]] = []
    remote_deleted: list[dict[str, Any]] = []
    local_only: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    identities = sorted(set(base_rows) | set(local_rows) | set(remote_rows))
    for identity in identities:
        kind = _identity_kind(identity)
        b, l, r = base_rows.get(identity), local_rows.get(identity), remote_rows.get(identity)
        local_changed = l != b
        remote_changed = r != b
        if local_changed and remote_changed and l != r:
            conflicts.append(
                _item(
                    identity,
                    {"base": b, "local": l, "remote": r},
                    change_type="conflict",
                    side="both",
                    kind=kind,
                    changes=_field_changes(l, r, kind),
                )
            )
        elif remote_changed:
            if r is None:
                remote_deleted.append(
                    _item(
                        identity,
                        base_payloads.get(identity) or b or {},
                        change_type="delete",
                        side="remote",
                        kind=kind,
                    )
                )
            else:
                remote_only.append(
                    _item(
                        identity,
                        remote_payloads.get(identity) or r,
                        change_type="add" if b is None else "modify",
                        side="remote",
                        kind=kind,
                        changes=_field_changes(b, r, kind) if b is not None else [],
                    )
                )
        elif local_changed and l is not None and r == b:
            local_only.append(
                _item(
                    identity,
                    local_payloads.get(identity) or l,
                    change_type="local_only",
                    side="local",
                    kind=kind,
                )
            )
    return {
        "remote_only": remote_only,
        "remote_deleted": remote_deleted,
        "local_only": local_only,
        "conflicts": conflicts,
    }


def snapshot_idempotency_key(*, project_id: int, namespace: str, remote_checksum: str) -> str:
    raw = f"{int(project_id)}\0{str(namespace).strip()}\0{str(remote_checksum).strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


__all__ = [
    "build_snapshot_checksum",
    "classify_snapshot_diff",
    "normalize_external_snapshot",
    "snapshot_idempotency_key",
]
