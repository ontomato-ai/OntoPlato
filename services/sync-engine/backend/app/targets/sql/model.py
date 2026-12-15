"""Compile a publication plan into a dialect-neutral relational model."""

from __future__ import annotations

from app.publication.published_release import published_release_is_legacy
from app.relation_cardinality import relation_cardinality

from dataclasses import dataclass, field, replace
import hashlib
import json
from typing import Any

from .identifiers import safe_identifier
from .decimal_contract import decimal_attribute_type
from app.publication.context import (
    is_publishable_relationship,
    waived_relationship_keys as _waived_relationship_keys_from_plan,
)
from app.pipeline.identity_attribute_contract import IDENTITY_ATTRIBUTE_CONTRACT_VERSION, is_generated_identity_attribute

from app.targets.field_writers import CAPABILITIES, field_writer


_WRITE_ROLE_TYPES = {
    "stable_uuid": {"varchar", "string", "text"},
    "sync_revision": {"integer"},
    "logical_delete": {"bool", "boolean"},
    "write_origin": {"varchar", "string", "text"},
}


@dataclass(frozen=True)
class SQLColumn:
    name: str
    data_type: str = "text"
    nullable: bool = True
    unique: bool = False
    comment: str = ""


@dataclass(frozen=True)
class SQLForeignKey:
    name: str
    column: str
    target: tuple[str, str]
    comment: str = ""
    relationship_key: str = ""


@dataclass(frozen=True)
class SQLRelationProjection:
    relationship_key: str
    from_table: str
    to_table: str
    table: str
    kind: str
    column: str = ""
    owner_side: str = ""
    from_column: str = ""
    to_column: str = ""
    cardinality: str = ""


@dataclass
class SQLTable:
    name: str
    columns: dict[str, SQLColumn] = field(default_factory=dict)
    primary_key: tuple[str, ...] = ()
    foreign_keys: list[SQLForeignKey] = field(default_factory=list)
    comment: str = ""
    kind: str = "object"
    attribute_columns: dict[str, str] | None = None
    identity_attributes: frozenset[str] = frozenset()
    write_roles: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Direct SQL declarations already name their physical columns. Ontology
        # compilation supplies its exact logical keys instead of guessing case.
        if self.attribute_columns is None:
            self.attribute_columns = {name: name for name in self.columns if name != "object_id"}
        physical = list(self.attribute_columns.values())
        if len(physical) != len(set(physical)):
            raise ValueError(f"sql_attribute_column_collision: {self.name}")
        if any(column not in self.columns for column in physical):
            raise ValueError(f"sql_attribute_column_missing: {self.name}")
        if any(column == "object_id" and name not in self.identity_attributes for name, column in self.attribute_columns.items()):
            raise ValueError(f"sql_attribute_column_collision: {self.name}.object_id")


@dataclass
class SQLTargetModel:
    tables: dict[str, SQLTable]
    metadata_tables: tuple[str, ...] = (
        "_datagov_ontology_classes",
        "_datagov_ontology_fields",
        "_datagov_ontology_relations",
        "_datagov_ontology_publications",
        "_datagov_relation_query_views",
    )
    metadata_rows: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    relations: dict[str, SQLRelationProjection] = field(default_factory=dict)


SQL_RELATION_PROJECTION_CONTRACT = "relationship-rid/v2"
SQL_ATTRIBUTE_PROJECTION_CONTRACT = "attribute-column-map/v1"


class SQLNameConflict(ValueError):
    """保留原编译错误文本，并向预检提供准确的逻辑与物理名称。"""

    def __init__(
        self, message: str, *, code: str, entity: str, table: str, physical_name: str,
        attribute: str = "", conflicting_name: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.entity = entity
        self.table = table
        self.physical_name = physical_name
        self.attribute = attribute
        self.conflicting_name = conflicting_name


class SQLAttributeBindingError(ValueError):
    """A plan/record mismatch must fail instead of silently dropping values."""
    code = "sql_attribute_binding_invalid"


def bind_object_values(table: SQLTable, record: dict[str, Any]) -> dict[str, Any]:
    raw_values = record.get("values")
    if raw_values is None:
        raw_values = {}
    if not isinstance(raw_values, dict):
        raise SQLAttributeBindingError(f"sql_attribute_binding_invalid: {table.name} values must be an object")
    bound = {"object_id": record.get("object_id")}
    bindings = table.attribute_columns or {}
    for logical_name, value in raw_values.items():
        physical = bindings.get(logical_name)
        if physical is None:
            raise SQLAttributeBindingError(f"sql_attribute_binding_invalid: undeclared attribute {table.name}.{logical_name}")
        if logical_name in table.identity_attributes:
            # 身份列只认管线生成的 object_id。映射表达式里的 {namespace} 取自
            # ontology.publish_namespace，可能与本次同步的 scope namespace 不一致
            # （历史项目两者不同），既不能拿它覆盖主键，也不能让必填的身份列留空。
            bound[physical] = record.get("object_id")
            continue
        if physical in bound:
            raise SQLAttributeBindingError(f"sql_attribute_binding_invalid: duplicate column {table.name}.{physical}")
        # Preserve shape: absent fields remain absent; NULL, empty, zero and
        # false remain explicit writes rather than being dropped by truthiness.
        bound[physical] = value
    return bound


def sql_canonical_type(value: str) -> str:
    normalized = str(value or "text").strip().lower()
    return {"bigint": "integer", "int64": "integer", "long": "integer", "int": "integer",
            "jsonb": "json", "object": "json", "array": "json"}.get(normalized, normalized)


def relation_rid_column(relationship_key: str) -> str:
    """Stable, dialect-safe RID namespace; never reuse a business attribute."""
    if not str(relationship_key).strip():
        raise ValueError("sql_relation_key_required")
    return "rid_" + hashlib.sha256(str(relationship_key).encode("utf-8")).hexdigest()[:24]


def relation_query_view_name(relationship_key: str) -> str:
    """查询层技术视图独立命名，不改变已冻结 link 表及其复合主键。"""
    return "qrel_" + hashlib.sha256(str(relationship_key).encode("utf-8")).hexdigest()[:24]


def relation_fk_name(relationship_key: str) -> str:
    return "fk_rid_" + hashlib.sha256(str(relationship_key).encode("utf-8")).hexdigest()[:20]


def sql_relation_parts(model: SQLTargetModel, record: dict[str, Any]):
    """Resolve the declared relation, not the first FK between two classes."""
    source = safe_identifier(str(record.get("from_class") or ""))
    target = safe_identifier(str(record.get("to_class") or ""))
    key = str(record.get("relationship_key") or "").strip()
    projection = model.relations.get(key) if key else None
    if not key:
        candidates = [item for item in model.relations.values() if (item.from_table, item.to_table) == (source, target)]
        if len(candidates) == 1:
            projection = candidates[0]
    if projection is None or (projection.from_table, projection.to_table) != (source, target):
        raise ValueError(f"sql_relation_projection_missing_or_ambiguous: {key or '<missing>'} {source}->{target}")
    first, second = record.get("from_id"), record.get("to_id")
    if first is None or second is None or not str(first).strip() or not str(second).strip():
        raise ValueError(f"sql_relation_endpoint_id_required: {projection.relationship_key}")
    if projection.kind == "link":
        return ("link", projection.table, projection.from_column, projection.to_column, (first, second))
    owner_id, reference_id = (first, second) if projection.owner_side == "from" else (second, first)
    return ("foreign_key", projection.table, projection.column, owner_id, reference_id)


def compile_sql_target_model(plan: dict[str, Any], *, target_type: str | None = None) -> SQLTargetModel:
    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    tables: dict[str, SQLTable] = {}
    relations: dict[str, SQLRelationProjection] = {}
    class_names: dict[str, str] = {}
    table_entities: dict[str, str] = {}
    for raw_class in ontology.get("classes") or []:
        if not isinstance(raw_class, dict):
            continue
        # L0/L2 契约：表名唯一来源是对象技术键（entity_key/class_name）；
        # name_en 是展示名，不得进入 SQL 物理标识路径。
        class_key = str(
            raw_class.get("entity_key")
            or raw_class.get("class_name")
            or ""
        ).strip()
        if not class_key:
            continue
        table_name = safe_identifier(class_key)
        if table_name in tables:
            raise SQLNameConflict(
                f"sql_class_table_collision: {class_key} -> {table_name}",
                code="sql_class_table_collision", entity=class_key, table=table_name,
                physical_name=table_name, conflicting_name=table_entities[table_name],
            )
        table_entities[table_name] = class_key
        class_names[class_key] = table_name
        class_names.setdefault(str(raw_class.get("class_name") or "").strip(), table_name)
        columns: dict[str, SQLColumn] = {
            "object_id": SQLColumn(
                name="object_id",
                data_type="string",
                nullable=False,
                unique=True,
                comment="稳定对象 ID",
            )
        }
        attribute_columns: dict[str, str] = {}
        column_attributes: dict[str, str] = {}
        identity_attributes: set[str] = set()
        write_roles = {}
        for raw_attr in raw_class.get("attributes") or []:
            if not isinstance(raw_attr, dict):
                continue
            # L0/L2 契约：列名唯一来源是属性技术键（field_name=attr_key 恒等
            # 拷贝，或 attr_key 本身）；name_en 是展示名，不得进入物理标识。
            raw_name = str(
                raw_attr.get("field_name")
                or raw_attr.get("attr_key")
                or ""
            ).strip()
            if not raw_name:
                continue
            column_name = safe_identifier(raw_name)
            role = field_writer(plan, class_key, raw_attr, target_type)
            if role is not None and target_type and (
                    target_type == "postgresql" or isinstance(role, str) and role in CAPABILITIES.get(target_type, ())):
                column_type = sql_canonical_type(str(raw_attr.get("canonical_type") or raw_attr.get("data_type") or raw_attr.get("type") or ""))
                if (not isinstance(role, str) or column_type not in _WRITE_ROLE_TYPES.get(role, ())
                        or role in write_roles or column_name == "object_id"):
                    label = "PostgreSQL" if target_type == "postgresql" else target_type
                    raise ValueError(f"无效或重复的 {label} 维护字段：{class_key}.{raw_name} ({role})")
                write_roles[role] = column_name
            generation_spec = raw_attr.get("generation_spec")
            generation_spec = generation_spec if isinstance(generation_spec, dict) else {}
            # 旧发布绑定（legacy-published）与部分计划快照不带 ontology 级
            # identity_attribute_contract，但属性自身已声明 system_generated +
            # identity-attribute-rid/v1，这就是平台生成的身份列，落到保留列
            # object_id 上不算业务列冲突（154 项目 52 实测）。
            declares_rid_identity = (
                generation_spec.get("system_generated") is True
                and str(generation_spec.get("identity_attribute_contract") or "") == IDENTITY_ATTRIBUTE_CONTRACT_VERSION
            )
            generated_identity = is_generated_identity_attribute(raw_attr) and not published_release_is_legacy(ontology, plan.get("project_id"))
            if column_name in columns:
                if (column_name == "object_id"
                        and (generated_identity or declares_rid_identity)
                        and (ontology.get("identity_attribute_contract") == IDENTITY_ATTRIBUTE_CONTRACT_VERSION or declares_rid_identity)
                        and column_name not in attribute_columns.values()):
                    attribute_columns[raw_name] = column_name
                    column_attributes[column_name] = raw_name
                    identity_attributes.add(raw_name)
                    continue
                conflicting_name = column_attributes.get(column_name, "")
                raise SQLNameConflict(
                    f"sql_attribute_column_collision: {class_key}.{raw_name} -> {column_name}",
                    code="sql_reserved_column_name" if column_name == "object_id" else "sql_attribute_column_collision",
                    entity=class_key, table=table_name, physical_name=column_name,
                    attribute=raw_name, conflicting_name=conflicting_name,
                )
            attribute_columns[raw_name] = column_name
            column_attributes[column_name] = raw_name
            if generated_identity:
                identity_attributes.add(raw_name)
            columns[column_name] = SQLColumn(
                name=column_name,
                # L1 契约：canonical_type 是唯一类型事实源，其余键仅为旧计划兼容。
                data_type=decimal_attribute_type(raw_attr, sql_canonical_type(str(
                    raw_attr.get("canonical_type")
                    or raw_attr.get("data_type")
                    or raw_attr.get("target_type")
                    or "text"
                ))),
                nullable=not bool(raw_attr.get("required") or raw_attr.get("nullable") is False),
                unique=bool(raw_attr.get("unique") or raw_attr.get("is_unique")),
                comment=_attribute_comment(raw_attr),
            )
        tables[table_name] = SQLTable(
            name=table_name,
            columns=columns,
            primary_key=("object_id",),
            comment=_class_comment(raw_class),
            attribute_columns=attribute_columns,
            identity_attributes=frozenset(identity_attributes),
            write_roles=write_roles,
        )

    # 用户在治理待办里忽略过的关系（`relationship:<key>`）不再阻断，也不进入投影（2026-09-21 ③）
    waived_relationship_keys = _waived_relationship_keys_from_plan(plan)
    publishable = [item for item in ontology.get("relationships") or [] if isinstance(item, dict)
                   and is_publishable_relationship(item, waived_relationship_keys=waived_relationship_keys,
                allow_legacy_published=published_release_is_legacy(ontology, plan.get("project_id")) and not item.get("relationship_definition"))
                   and not _is_semantic_only_relation(item)]
    link_pairs: dict[tuple[str, str], int] = {}
    for item in publishable:
        if _is_many_to_many(item):
            raw_from = str(item.get("from_class") or item.get("source_entity_key") or "")
            raw_to = str(item.get("to_class") or item.get("target_entity_key") or "")
            pair = (class_names.get(raw_from) or safe_identifier(raw_from), class_names.get(raw_to) or safe_identifier(raw_to))
            link_pairs[pair] = link_pairs.get(pair, 0) + 1
    for raw_relation in publishable:
        relation_key = str(raw_relation.get("relationship_key") or raw_relation.get("relation_key") or "").strip()
        if not relation_key or relation_key in relations:
            raise ValueError(f"sql_relation_key_missing_or_duplicate: {relation_key}")
        source_key = str(raw_relation.get("from_class") or raw_relation.get("source_entity_key") or "").strip()
        target_key = str(raw_relation.get("to_class") or raw_relation.get("target_entity_key") or "").strip()
        source_table = class_names.get(source_key) or safe_identifier(source_key)
        target_table = class_names.get(target_key) or safe_identifier(target_key)
        if source_table not in tables or target_table not in tables:
            raise ValueError(f"sql_relation_endpoint_class_missing: {relation_key} {source_table}->{target_table}")
        if _is_many_to_many(raw_relation):
            if (source_table == target_table or link_pairs.get((source_table, target_table), 0) > 1) and ontology.get("sql_relation_projection_contract") != SQL_RELATION_PROJECTION_CONTRACT:
                raise ValueError("sql_relation_projection_upgrade_required: changed link projection requires relationship-rid/v2")
            link_name = ("lnk_" + hashlib.sha256(relation_key.encode("utf-8")).hexdigest()[:24]
                         if link_pairs.get((source_table, target_table), 0) > 1 else safe_identifier(f"{source_table}_{target_table}_link"))
            if link_name in tables:
                raise ValueError(f"sql_relation_table_collision: {relation_key} -> {link_name}")
            source_column = f"{source_table}_id" if source_table != target_table else "from_object_id"
            target_column = f"{target_table}_id" if source_table != target_table else "to_object_id"
            tables[link_name] = SQLTable(
                name=link_name,
                columns={
                    source_column: SQLColumn(source_column, "string", False, comment=f"关系 {relation_key} 源对象 ID"),
                    target_column: SQLColumn(target_column, "string", False, comment=f"关系 {relation_key} 目标对象 ID"),
                },
                primary_key=(source_column, target_column),
                foreign_keys=[
                    SQLForeignKey(f"fk_{link_name}_{source_table if source_table != target_table else 'from'}", source_column, (source_table, "object_id"), _relation_comment(raw_relation), relation_key),
                    SQLForeignKey(f"fk_{link_name}_{target_table if source_table != target_table else 'to'}", target_column, (target_table, "object_id"), _relation_comment(raw_relation), relation_key),
                ],
                comment=_relation_comment(raw_relation),
                kind="many_to_many_link",
                attribute_columns={},
            )
            relations[relation_key] = SQLRelationProjection(relation_key, source_table, target_table, link_name, "link",
                from_column=source_column, to_column=target_column, cardinality="many_to_many")
            continue
        if ontology.get("sql_relation_projection_contract") != SQL_RELATION_PROJECTION_CONTRACT:
            raise ValueError("sql_relation_projection_upgrade_required: create a new release with relationship-rid/v2")
        owner, reference, owner_column, reference_column = _ordinary_relation_shape(
            raw_relation,
            source_table,
            target_table,
        )
        if owner not in tables or reference not in tables:
            continue
        owner_column = relation_rid_column(relation_key)
        if owner_column in tables[owner].columns:
            attribute = next((logical for logical, physical in (tables[owner].attribute_columns or {}).items()
                              if physical == owner_column), "")
            message = f"sql_relation_rid_column_collision: {owner}.{owner_column}"
            if attribute:
                raise SQLNameConflict(
                    message, code="sql_reserved_column_name", entity=table_entities[owner], table=owner,
                    physical_name=owner_column, attribute=attribute, conflicting_name=relation_key,
                )
            raise ValueError(message)
        tables[owner].columns[owner_column] = SQLColumn(
                owner_column,
                "string",
                True,
                comment=_relation_comment(raw_relation),
            )
        reference_existing = tables[reference].columns.get(reference_column)
        if reference_existing is not None and _is_text_like(reference_existing.data_type):
            tables[reference].columns[reference_column] = _as_identifier_column(reference_existing)
        tables[owner].foreign_keys.append(
            SQLForeignKey(
                name=relation_fk_name(relation_key),
                column=owner_column,
                target=(reference, reference_column),
                comment=_relation_comment(raw_relation),
                relationship_key=relation_key,
            )
        )
        relations[relation_key] = SQLRelationProjection(relation_key, source_table, target_table, owner, "foreign_key",
            column=owner_column, owner_side=_ordinary_relation_owner_side(raw_relation, source_table, target_table),
            cardinality=relation_cardinality(raw_relation))
    metadata_rows: dict[str, list[tuple[str, str]]] = {
        "_datagov_ontology_classes": [],
        "_datagov_ontology_fields": [],
        "_datagov_ontology_relations": [],
        "_datagov_ontology_publications": [],
    }
    for table in tables.values():
        # 关联表（kind != "object"）也必须登记进栅栏：关系被本体删除后，目标库里遗留的空关联表
        # 才能被 _reconcile_schema 认出来并按 ddl_mode 收敛。只登记 object 表会让关联表永远留下
        # （真实缺陷：删表栅栏 previous_classes 读的就是这张元数据表）。
        # 只登记类，不登记其内部 id 列——关联表整体 drop 时列自然消失。
        if table.kind != "object":
            metadata_rows["_datagov_ontology_classes"].append(
                (
                    table.name,
                    json.dumps(
                        {"table": table.name, "comment": table.comment, "kind": table.kind},
                        ensure_ascii=False,
                    ),
                )
            )
            continue
        metadata_rows["_datagov_ontology_classes"].append(
            (table.name, json.dumps({"table": table.name, "comment": table.comment}, ensure_ascii=False))
        )
        logical_fields = {physical: name for name, physical in (table.attribute_columns or {}).items()}
        for column in table.columns.values():
            metadata_rows["_datagov_ontology_fields"].append(
                (
                    f"{table.name}.{column.name}",
                    json.dumps(
                        {
                            "table": table.name,
                            "column": column.name,
                            "logical_field": logical_fields.get(column.name),
                            "data_type": column.data_type,
                            "nullable": column.nullable,
                            "unique": column.unique,
                            "comment": column.comment,
                        },
                        ensure_ascii=False,
                    ),
                )
            )
        for foreign_key in table.foreign_keys:
            metadata_rows["_datagov_ontology_relations"].append(
                (
                    foreign_key.name,
                    json.dumps(
                        {
                            "table": table.name,
                            "column": foreign_key.column,
                            "relationship_key": foreign_key.relationship_key,
                            "target_table": foreign_key.target[0],
                            "target_column": foreign_key.target[1],
                            "comment": foreign_key.comment,
                        },
                        ensure_ascii=False,
                    ),
                )
            )
    metadata_rows["_datagov_ontology_publications"].append(
        (
            "model",
            json.dumps(
                {
                    "plan_id": plan.get("plan_id"),
                    "plan_checksum": plan.get("plan_checksum"),
                    "table_count": len(tables),
                    "business_table_count": sum(1 for table in tables.values() if table.kind == "object"),
                    "relation_count": sum(len(table.foreign_keys) for table in tables.values()),
                },
                ensure_ascii=False,
            ),
        )
    )
    return SQLTargetModel(tables=tables, metadata_rows=metadata_rows, relations=relations)


def _ordinary_relation_shape(raw_relation: dict[str, Any], source_table: str, target_table: str) -> tuple[str, str, str, str]:
    if _ordinary_relation_owner_side(raw_relation, source_table, target_table) == "from":
        return source_table, target_table, f"{target_table}_id", "object_id"
    return target_table, source_table, f"{source_table}_id", "object_id"


def _ordinary_relation_owner_side(raw_relation: dict[str, Any], source_table: str, target_table: str) -> str:
    cardinality = str(raw_relation.get("cardinality") or raw_relation.get("relation_type") or "").strip().lower()
    # 外键放在只能引用一个对端的对象表。驱动物理行可能重复同一个对象 ID。
    declared = relation_cardinality(raw_relation)
    if declared in {'one_to_many', 'many_to_one'}:
        return 'to' if declared == 'one_to_many' else 'from'
    # 单对单及未声明基数沿用原有驱动侧选择。
    rule = raw_relation.get("relationship_rule") if isinstance(raw_relation.get("relationship_rule"), dict) else {}
    driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), dict) else {}
    driver_table = str(driver.get("table") or "").strip()
    if driver_table:
        normalized_driver = safe_identifier(driver_table)
        if source_table != target_table and normalized_driver == source_table:
            return "from"
        if source_table != target_table and normalized_driver == target_table:
            return "to"
    driver_side = str(driver.get("side") or "").strip().lower()
    if driver_side == "from":
        return "from"
    if driver_side == "to":
        return "to"
    if "many_to_one" in cardinality or cardinality in {"n:1", "n-1"}:
        return "from"
    return "to"


def _is_semantic_only_relation(raw_relation: dict[str, Any]) -> bool:
    """关系是否明确声明为不落数据：没有实例数据的关系不该建物理列。"""
    mode = str(raw_relation.get("materialization_mode") or "").strip().lower()
    return mode in {"semantic_only", "deferred"}


def _is_many_to_many(raw_relation: dict[str, Any]) -> bool:
    value = str(raw_relation.get("cardinality") or raw_relation.get("relation_type") or "").strip().lower()
    return value in {"many_to_many", "many-to-many", "n:n", "n-n", "m:n"} or bool(raw_relation.get("many_to_many"))


_STRING_LIKE_TYPES = frozenset({"string", "str", "varchar", "char", "id", "identifier"})
_TEXT_LIKE_TYPES = frozenset({"text", "longtext", "clob", "nclob", "mediumtext", "tinytext"})


def _is_string_like(data_type: Any) -> bool:
    """判断 SQL 列类型是否与 object_id(string) 兼容（用于外键列类型一致性检查）。"""
    value = str(data_type or "").strip().lower()
    return value in _STRING_LIKE_TYPES or value in _TEXT_LIKE_TYPES


def _is_text_like(data_type: Any) -> bool:
    return str(data_type or "").strip().lower() in _TEXT_LIKE_TYPES


def _as_identifier_column(column: SQLColumn) -> SQLColumn:
    """关系端点列收敛为 string：保留 nullable/unique/comment，只改物理类型。"""
    return replace(column, data_type="string")


def _class_comment(raw_class: dict[str, Any]) -> str:
    return " / ".join(
        value
        for value in (
            raw_class.get("name_zh") or raw_class.get("class_alias") or raw_class.get("label"),
            raw_class.get("name_en") or raw_class.get("entity_key") or raw_class.get("class_name"),
            raw_class.get("description") or raw_class.get("comment"),
        )
        if str(value or "").strip()
    )


def _attribute_comment(raw_attr: dict[str, Any]) -> str:
    return " / ".join(
        value
        for value in (
            raw_attr.get("name_zh") or raw_attr.get("label") or raw_attr.get("title"),
            raw_attr.get("name_en") or raw_attr.get("attr_key") or raw_attr.get("field_name"),
            raw_attr.get("description") or raw_attr.get("comment"),
        )
        if str(value or "").strip()
    )


def _relation_comment(raw_relation: dict[str, Any]) -> str:
    return " / ".join(
        value
        for value in (
            raw_relation.get("predicate_zh") or raw_relation.get("relation_alias") or raw_relation.get("edge_alias"),
            raw_relation.get("predicate_en") or raw_relation.get("edge_name") or raw_relation.get("relationship_key"),
            raw_relation.get("description"),
        )
        if str(value or "").strip()
    )


__all__ = ["SQLColumn", "SQLForeignKey", "SQLTable", "SQLTargetModel", "SQLRelationProjection",
           "compile_sql_target_model", "relation_rid_column", "relation_fk_name", "sql_relation_parts", "SQL_RELATION_PROJECTION_CONTRACT",
           "bind_object_values", "SQLAttributeBindingError", "SQL_ATTRIBUTE_PROJECTION_CONTRACT"]
