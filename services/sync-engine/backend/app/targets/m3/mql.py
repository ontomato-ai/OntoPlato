"""M3 data statements backed by the shared schema protocol contract."""

from __future__ import annotations

from app.publication.published_release import published_release_is_legacy

from typing import Any

from app.m3_incremental import build_delete_object_mql, build_object_upsert_mql, m3_strict_literal
from app.pipeline.mapping_ir import _class_identity_rule
from app.targets.field_writers import field_writer, system_values, CAPABILITIES
from app.publication.context import (
    is_publishable_relationship,
    waived_relationship_keys as _waived_relationship_keys_from_plan,
)

from .schema import (
    build_m3_class_fields,
    build_schema_ddl,
    m3_class_name,
    m3_field_name,
    m3_identifier,
    m3_object_rid,
    m3_rid_token_issue,
    relation_definition_m3_edge_name,
    resolve_relation_edge_names,
)

# 留痕里保留的样例条数上限（计数不受限）：够排障，又不把运行结果撑大。
_UNQUERYABLE_RID_SAMPLE_LIMIT = 20


class M3MQLContract:
    def __init__(self, plan: dict[str, Any]) -> None:
        ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
        self.namespace = m3_identifier(
            ontology.get("publish_namespace") or ontology.get("namespace"),
            fallback="default",
        )
        classes = [
            item
            for item in (ontology.get("classes") or [])
            if isinstance(item, dict)
        ]
        # 用户在治理待办里忽略过的关系（`relationship:<key>`）不再阻断，也不进入投影（2026-09-21 ③）
        self.project_id = plan.get("project_id")
        self.release_scope = plan.get("release_scope") or {}
        self.system_roles = {}
        for entity in classes:
            key = entity.get("entity_key") or entity.get("class_name")
            roles = {}
            for attr in entity.get("attributes") or []:
                field = attr.get("field_name") or attr.get("attr_key")
                op = field_writer(plan, key, attr, "m3")
                if field and op and m3_field_name(field) != "id":
                    roles[op] = field
            if roles:
                self.system_roles[m3_class_name(entity)] = roles
        waived_relationship_keys = _waived_relationship_keys_from_plan(plan)
        relationships = [
            item
            for item in (ontology.get("relationships") or [])
            if isinstance(item, dict)
            and is_publishable_relationship(
                item, waived_relationship_keys=waived_relationship_keys,
                allow_legacy_published=published_release_is_legacy(ontology, plan.get("project_id")) and not item.get("relationship_definition")
            )
        ]
        schema = build_schema_ddl(self.namespace, classes, relationships)
        self.namespace_ddl = schema["namespace_ddl"]
        self._class_ddls = list(zip(
            (m3_class_name(item) for item in classes if m3_class_name(item)),
            schema["class_ddls"], strict=True,
        ))
        self._remaining_ddls = [*schema["class_alter_ddls"], *schema["edge_ddls"]]

        resolved_relation_names = resolve_relation_edge_names(relationships)
        reserved_fields = set(resolved_relation_names)
        self.classes: dict[str, dict[str, Any]] = {}
        self.column_types: dict[str, dict[str, str]] = {}
        for item in classes:
            class_name = m3_class_name(item)
            self.classes[class_name] = item
            self.column_types[class_name] = {
                field_name: field_type
                for field_name, field_type, _comment in build_m3_class_fields(
                    item,
                    reserved_fields,
                )
            }

        self.relation_names: dict[str, str] = {}
        # 身份表达式可以使用历史简称（Limitation），而目标类是 research_limitation。
        # 只接受本类发布规则明确声明的固定前缀，不按后缀猜测，也不改写源侧稳定身份。
        self.identity_prefixes: dict[str, frozenset[str]] = {}
        for class_name, item in self.classes.items():
            expression = str(_class_identity_rule(item).get("id_expression") or "")
            prefix, separator, _ = expression.partition(":")
            prefix = prefix.replace("{namespace}", self.namespace).strip()
            if separator and prefix and "{" not in prefix and "}" not in prefix:
                self.identity_prefixes[class_name] = frozenset({prefix})
        self.relations: dict[str, dict[str, Any]] = {}
        for relation, resolved_name in zip(relationships, resolved_relation_names):
            key = str(
                relation.get("relationship_key")
                or relation.get("relation_key")
                or ""
            ).strip()
            if not key:
                raise ValueError("本体关系缺少 relationship_key")
            self.relation_names[key] = resolved_name
            self.relations[key] = relation
        # 「身份不可精确回查」的对象写入留痕（2026-10-11 分级口径，见 `m3_object_rid`）。
        # 存量现场不该因为新校验断流，但也不能静默：这批对象一旦参与关系或按 ID 删除就会失败，
        # 必须让运行记录/执行摘要能查到"哪些对象的身份不可回查、为什么"。
        self.unqueryable_object_identities: list[dict[str, Any]] = []
        self.unqueryable_object_identity_count = 0

    def schema_statements(self) -> list[str]:
        return [self.namespace_ddl, *self.schema_after_namespace({})]

    def schema_after_namespace(self, existing_classes: dict[str, set[str]]) -> list[str]:
        missing = [ddl for name, ddl in self._class_ddls if name not in existing_classes]
        return missing + self._remaining_ddls

    def object_rid(self, class_name: Any, object_id: Any, *, require_queryable: bool = True) -> str:
        """对象写入、关系端点、删除和回读共用已发布的身份前缀契约。"""
        technical_name = m3_class_name(class_name)
        if technical_name not in self.classes:
            raise ValueError(f"发布计划未声明对象类：{class_name}")
        return m3_object_rid(
            self.namespace, class_name, object_id,
            require_queryable=require_queryable,
            identity_prefixes=self.identity_prefixes.get(technical_name, frozenset()),
        )

    def object_statement(self, record: dict[str, Any]) -> str:
        class_name = m3_class_name(record.get("class_name"))
        if class_name not in self.column_types:
            raise ValueError(f"发布计划未声明对象类：{record.get('class_name')}")
        raw_values = record.get("values") if isinstance(record.get("values"), dict) else {}
        # 写入对象这一步**不因身份不可回查而阻断**（存量现场优先，见 `m3_object_rid` 文档），
        # 但必须留痕：这类对象以后参与关系或按 ID 删除时一定失败。
        object_rid = self.object_rid(
            record.get("class_name"),
            record.get("object_id"),
            require_queryable=False,
        )
        rid_issue = m3_rid_token_issue(object_rid)
        if rid_issue is not None:
            self.unqueryable_object_identity_count += 1
            if len(self.unqueryable_object_identities) < _UNQUERYABLE_RID_SAMPLE_LIMIT:
                self.unqueryable_object_identities.append({
                    "kind": "unqueryable_object_identity",
                    "class": class_name,
                    "object_id": str(record.get("object_id") or ""),
                    "rid": object_rid,
                    "reason": rid_issue,
                    "impact": "该对象已按原样写入；一旦它参与关系（MATCH 回读）或按 ID 删除就会失败，"
                              "请改用稳定业务键或 hash_v1 规范化身份",
                })
        roles = self.system_roles.get(class_name, {})
        if roles:
            if set(roles) - CAPABILITIES["m3"]:
                raise ValueError(f"M3 不支持 {class_name} 的事务型字段维护语义")
            raw_values = {**raw_values, **system_values(roles, self.project_id, self.release_scope, record)}
        values = {"id": object_rid}
        column_types = {"id": "varchar"}
        for raw_name, value in raw_values.items():
            field_name = m3_field_name(raw_name)
            field_type = self.column_types[class_name].get(field_name)
            if field_type is None:
                raise ValueError(f"对象 {class_name} 包含本体契约外字段：{raw_name}")
            values[field_name] = value
            column_types[field_name] = field_type
        # The ontology identity expression owns the M3 id. A source mapping
        # may also expose a raw ``id`` field, but it must never replace the
        # namespace/class-scoped RID used by objects and relation endpoints.
        values["id"] = object_rid
        return build_object_upsert_mql(
            self.namespace,
            class_name,
            values,
            column_types,
        )

    def delete_object_statement(self, record: dict[str, Any]) -> str:
        """生成按稳定身份删除单个 M3 对象的语句（幂等，id 不存在时 success=0）。

        实测 M3 ``delete from /ns/cls where id='rid'`` 会真正移除对象（回读 count
        减少），其返回体中的 ``success`` 数值不可靠，删除结果以回读为准。
        """
        class_name = m3_class_name(record.get("class_name"))
        if class_name not in self.column_types:
            raise ValueError(f"发布计划未声明对象类：{record.get('class_name')}")
        object_rid = self.object_rid(
            record.get("class_name"),
            record.get("object_id"),
        )
        return build_delete_object_mql(self.namespace, class_name, object_rid)

    def relation_statement(self, record: dict[str, Any]) -> str:
        key = str(record.get("relationship_key") or "").strip()
        relation_name = self.relation_names.get(key)
        if relation_name is None:
            raise ValueError(f"发布计划未声明关系：{key or '<empty>'}")
        relation = self.relations[key]
        from_class = str(record.get("from_class") or "").strip()
        to_class = str(record.get("to_class") or "").strip()
        expected_from = str(relation.get("from_class") or "").strip()
        expected_to = str(relation.get("to_class") or "").strip()
        if not from_class or not to_class:
            raise ValueError(f"关系 {key} 缺少端点类")
        if m3_class_name(from_class) != m3_class_name(expected_from):
            raise ValueError(f"关系 {key} 的 from_class 与发布计划不一致")
        if m3_class_name(to_class) != m3_class_name(expected_to):
            raise ValueError(f"关系 {key} 的 to_class 与发布计划不一致")
        from_id = self.object_rid(from_class, record.get("from_id"))
        to_id = self.object_rid(to_class, record.get("to_id"))
        return (
            f"create ({m3_strict_literal(from_id, 'varchar')})"
            f"-[:{relation_name}]->({m3_strict_literal(to_id, 'varchar')})"
        )


__all__ = ["M3MQLContract"]
