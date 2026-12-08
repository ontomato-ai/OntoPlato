"""字段级取值契约（value_binding）索引与优先级合并。

2026-10-23 远程提交引入 ``table_schemas.columns[].value_binding``，并在写关系时把它
固化成 ``relationship_rule.value_bindings``。现场问题：先有关系、后改字段路径时旧规则不会
自动更新；而「字段路径」属于数据源物化层，用户改完应该立即影响校验/发布计划/同步。

本模块负责两件事：

1. 从当前项目 ``table_schemas`` 读取列级 binding，建立 ``(表,字段) -> binding`` 索引；
2. 把列级 binding 合并进关系规则/对象身份规则，优先级：
   **列级 value_binding > 规则级 value_bindings > 自动识别**。

只读投影，不修改 TableSchema，也不改原始值。后端与 data-sync 的解析器保持同源。
"""

from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy import select

from app.models import DataSource, TableSchema
from services.relation_fetch_spec import parse_relation_conditions
from services.source_identity import canonical_source_token
from services.source_value_binding import resolve_single


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _field_token(value: Any) -> str:
    return _text(value).casefold()


def _table_tokens(table_ref: Any, table_name: Any) -> set[str]:
    tokens: set[str] = set()
    for value in (table_ref, table_name):
        text = _text(value)
        if not text:
            continue
        tokens.add(canonical_source_token(text))
        tail = text.rsplit(".", 1)[-1]
        tokens.add(canonical_source_token(tail))
    return {token for token in tokens if token}


def _columns_of(table: TableSchema) -> list[Any]:
    columns = table.columns or []
    if isinstance(columns, dict):
        columns = columns.get("columns") or columns.get("fields") or []
    return list(columns) if isinstance(columns, list) else []


def _column_binding(column: Mapping[str, Any]) -> dict[str, Any] | None:
    binding = column.get("value_binding")
    if not isinstance(binding, Mapping) or not binding:
        return None
    return dict(binding)


def _column_field_tokens(column: Mapping[str, Any]) -> set[str]:
    tokens: set[str] = set()
    metadata = column.get("metadata") if isinstance(column.get("metadata"), Mapping) else {}
    raw = metadata.get("raw") if isinstance(metadata.get("raw"), Mapping) else {}
    for key in ("name", "field_name", "source_key", "source_field", "display_name", "alias"):
        value = _text(column.get(key))
        if value:
            tokens.add(_field_token(value))
    for key in ("alias", "name", "id"):
        value = _text(raw.get(key))
        if value:
            tokens.add(_field_token(value))
    return tokens


async def build_column_binding_index(
    db: Any,
    *,
    project_id: int,
) -> dict[tuple[Any, str, str], dict[str, Any]]:
    """返回 ``(datasource_id|None, table_token, field_token) -> binding``。

    同时保留无 datasource 的键作为回退；同项目同表名跨数据源时优先命中精确键。
    """

    rows = (
        await db.execute(
            select(TableSchema, DataSource.id)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == int(project_id))
        )
    ).all()
    index: dict[tuple[Any, str, str], dict[str, Any]] = {}
    for table, datasource_id in rows:
        table_tokens = _table_tokens(table.table_ref, table.table_name)
        if not table_tokens:
            continue
        for column in _columns_of(table):
            if not isinstance(column, Mapping):
                continue
            binding = _column_binding(column)
            if binding is None:
                continue
            field_tokens = _column_field_tokens(column)
            for table_token in table_tokens:
                for field_token in field_tokens:
                    index[(int(datasource_id), table_token, field_token)] = binding
                    index.setdefault((None, table_token, field_token), binding)
    return index


def lookup_column_binding(
    index: Mapping[tuple[Any, str, str], dict[str, Any]],
    *,
    table: Any,
    field: Any,
    datasource_id: Any = None,
) -> dict[str, Any] | None:
    field_token = _field_token(field)
    if not field_token:
        return None
    table_tokens = _table_tokens(table, table)
    if not table_tokens:
        return None
    try:
        ds_id = int(datasource_id) if datasource_id not in (None, "") else None
    except (TypeError, ValueError):
        ds_id = None
    for table_token in table_tokens:
        if ds_id is not None:
            binding = index.get((ds_id, table_token, field_token))
            if binding is not None:
                return dict(binding)
        binding = index.get((None, table_token, field_token))
        if binding is not None:
            return dict(binding)
    return None


def _datasource_by_table(relationship: Mapping[str, Any]) -> dict[str, Any]:
    """从 source_field_refs / materialization_driver 建立表 -> datasource_id 映射。"""

    mapping: dict[str, Any] = {}
    refs = relationship.get("source_field_refs") or relationship.get("source_fields") or []
    for ref in refs if isinstance(refs, list) else []:
        if not isinstance(ref, Mapping):
            continue
        datasource_id = ref.get("datasource_id")
        for value in (ref.get("table_name"), ref.get("table_ref")):
            for token in _table_tokens(value, value):
                if token:
                    mapping[token] = datasource_id
    rule = relationship.get("relationship_rule") if isinstance(relationship.get("relationship_rule"), Mapping) else {}
    driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), Mapping) else {}
    driver_id = driver.get("datasource_id")
    for value in (driver.get("table"), driver.get("table_ref")):
        for token in _table_tokens(value, value):
            if token:
                mapping[token] = driver_id
    return mapping


def _binding_key(table: Any, field: Any) -> str:
    table_text = _text(table)
    field_text = _text(field)
    return f"{table_text}.{field_text}" if table_text and field_text else ""


def _merge_bindings(
    relationship: Mapping[str, Any],
    index: Mapping[tuple[Any, str, str], dict[str, Any]],
) -> dict[str, Any] | None:
    rule = relationship.get("relationship_rule")
    if not isinstance(rule, Mapping) or not rule:
        return None
    merged = {
        str(key): dict(value)
        for key, value in (rule.get("value_bindings") or {}).items()
        if isinstance(value, Mapping)
    }
    datasources = _datasource_by_table(relationship)
    changed = False

    def merge_for(table: Any, field: Any) -> None:
        nonlocal changed
        key = _binding_key(table, field)
        if not key:
            return
        datasource_id = None
        for token in _table_tokens(table, table):
            if token in datasources:
                datasource_id = datasources[token]
                break
        binding = lookup_column_binding(
            index,
            table=table,
            field=field,
            datasource_id=datasource_id,
        )
        if binding is not None and merged.get(key) != binding:
            merged[key] = binding
            changed = True

    for hop in parse_relation_conditions(rule)["hops"]:
        merge_for(hop.get("left_table"), hop.get("left_field"))
        merge_for(hop.get("right_table"), hop.get("right_field"))
    # 端点身份表达式里的 {表.字段} 也可能是嵌套值。
    import re

    for expression_key in ("from_id_expression", "to_id_expression"):
        for token in re.findall(r"\{([^{}:\s]+)\}", str(rule.get(expression_key) or "")):
            if token.count(".") == 1:
                table, field = token.split(".", 1)
                merge_for(table, field)
    if not changed:
        return None
    updated = dict(relationship)
    updated_rule = dict(rule)
    updated_rule["value_bindings"] = merged
    updated["relationship_rule"] = updated_rule
    return updated


def _merge_identity_bindings(
    class_item: Mapping[str, Any],
    index: Mapping[tuple[Any, str, str], dict[str, Any]],
) -> dict[str, Any] | None:
    identity = class_item.get("identity_rule")
    if not isinstance(identity, Mapping) or not identity:
        return None
    table = identity.get("primary_source_table") or identity.get("table")
    datasource_id = identity.get("datasource_id")
    fields = identity.get("source_key_fields") or identity.get("source_columns") or identity.get("key_fields") or []
    if not table or not isinstance(fields, list):
        return None
    merged = {
        str(key): dict(value)
        for key, value in (identity.get("value_bindings") or {}).items()
        if isinstance(value, Mapping)
    }
    changed = False
    for field in fields:
        binding = lookup_column_binding(
            index,
            table=table,
            field=field,
            datasource_id=datasource_id,
        )
        key = _binding_key(table, field)
        if binding is not None and key and merged.get(key) != binding:
            merged[key] = binding
            changed = True
    if not changed:
        return None
    updated = dict(class_item)
    updated_identity = dict(identity)
    updated_identity["value_bindings"] = merged
    updated["identity_rule"] = updated_identity
    return updated


async def apply_column_bindings_to_relationship(
    db: Any,
    *,
    project_id: int,
    relationship: Mapping[str, Any],
    index: Mapping[tuple[Any, str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """返回带列级覆盖后的关系 payload；列级优先于规则级。"""

    if index is None:
        index = await build_column_binding_index(db, project_id=project_id)
    updated = _merge_bindings(relationship, index)
    return updated if updated is not None else dict(relationship)


async def apply_column_bindings_to_ontology(
    db: Any,
    *,
    project_id: int,
    ontology_snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    """把列级 binding 合并进快照里的关系规则和对象身份规则（返回新 dict）。"""

    index = await build_column_binding_index(db, project_id=project_id)
    snapshot = dict(ontology_snapshot or {})
    relationships_key = "relationships" if isinstance(snapshot.get("relationships"), list) else "relations"
    relationships = snapshot.get(relationships_key)
    if isinstance(relationships, list):
        merged_relationships = []
        for item in relationships:
            if isinstance(item, Mapping):
                updated = _merge_bindings(item, index)
                merged_relationships.append(updated if updated is not None else dict(item))
            else:
                merged_relationships.append(item)
        snapshot[relationships_key] = merged_relationships
    classes_key = "classes" if isinstance(snapshot.get("classes"), list) else "entities"
    classes = snapshot.get(classes_key)
    if isinstance(classes, list):
        merged_classes = []
        for item in classes:
            if isinstance(item, Mapping):
                updated = _merge_identity_bindings(item, index)
                merged_classes.append(updated if updated is not None else dict(item))
            else:
                merged_classes.append(item)
        snapshot[classes_key] = merged_classes
    return snapshot


def resolve_identity_value(
    value: Any,
    bindings: Mapping[str, Any] | None,
    *,
    table: str,
    field: str,
) -> tuple[Any, str]:
    """按 ``表.字段`` 取 binding 并对身份值做单值解析；未声明时自动识别。"""

    binding = None
    for key, candidate in (bindings or {}).items():
        if str(key).strip().casefold() == f"{table}.{field}".casefold() and isinstance(candidate, Mapping):
            binding = dict(candidate)
            break
    return resolve_single(value, binding)
