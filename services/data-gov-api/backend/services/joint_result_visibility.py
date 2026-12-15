"""Apply today's upstream evidence scope to a human/agent preview of frozen derived rows."""
from dataclasses import dataclass

from sqlalchemy import select, tuple_

from app.exceptions import ForbiddenException
from app.models import DataSource, TableSchema
from services.ai_runtime.observability.redaction import REDACTED, redact_payload
from services.mapping_trial_review import sensitive_review_field
from services.ontology_modeling_scope import ModelingScopeError
from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard
from services.ontology_sensitivity import collect_sensitive_columns
from services.sample_evidence import digest
from services.source_row_scope import resolve_row_scope_from_config


def joint_metadata(schema):
    metadata = (getattr(schema, "semantic_metadata", None) or {}).get("instance_derivation") or {}
    return metadata if metadata.get("frozen_parent") or (metadata.get("plan") or {}).get("kind") == "joint_extract" else None


@dataclass(frozen=True)
class JointReviewPolicy:
    masked: frozenset[str]
    stamp: str

    def project(self, row):
        return {key: REDACTED if key in self.masked else redact_payload(value, _key=key)
                for key, value in row.items()}

    def check_filters(self, filters):
        for item in filters or ():
            field = item.get("column") if isinstance(item, dict) else item
            if field in self.masked:
                raise ForbiddenException("该抽取列在当前预览中已脱敏，无法按原值筛选或排序。")


async def review_policy(db, project_id, metadata, *, _ancestors=frozenset()):
    plan = metadata["plan"]
    if parent := metadata.get("frozen_parent"):
        schema = await db.scalar(select(TableSchema).join(DataSource, DataSource.id == TableSchema.data_source_id)
                                 .where(DataSource.project_id == project_id, DataSource.id == parent["datasource_id"],
                                        TableSchema.table_name == parent["table_name"]))
        upstream = joint_metadata(schema)
        if not upstream or schema.id in _ancestors or upstream.get("result_fingerprint") != parent["result_fingerprint"]:
            raise ForbiddenException("无法核验展开成员的冻结来源版本")
        parent_policy = await review_policy(db, project_id, upstream, _ancestors=_ancestors | {schema.id})
        labels = await collect_sensitive_columns(db, project_id=project_id, include_attribute_keys=True)
        columns = {**plan["columns"], **{name: plan["array_field"] for name in
                   [plan["member_key"], *(plan.get("member_columns") or {})]}}
        masked = {name for name, origin in columns.items()
                  if origin in parent_policy.masked or sensitive_review_field(name, labels)}
        masked.update(name for name, field in {**(plan.get('member_columns') or {}),
                      plan['member_key']: plan.get('member_field')}.items() if field and sensitive_review_field(field, labels))
        if masked or "__field_evidence" in parent_policy.masked:
            masked.update({"__field_evidence", "__source_lineage"})
        return JointReviewPolicy(frozenset(masked), digest([parent_policy.stamp, sorted(masked)]))
    roles = metadata.get("source_coverage") or {}
    refs = [{"datasource_id": role["datasource_id"], "table_name": role["table_name"], "field_name": field}
            for role in roles.values() for field in role["fields"]]
    if not refs:
        raise ForbiddenException("该抽取版本缺少可核验的来源字段范围。")
    try:
        scope = await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, refs=refs, read_only=True)
    except ModelingScopeError as exc:
        raise ForbiddenException("该抽取版本使用了当前建模范围以外的来源，无法展示原文及抽取值。") from exc
    ids = {role["datasource_id"] for role in roles.values()}
    sources = dict((await db.execute(select(DataSource.id, DataSource.config).where(
        DataSource.project_id == project_id, DataSource.id.in_(ids)))).all())
    if set(sources) != ids:
        raise ForbiddenException("该抽取版本的上游来源已移除或无法读取。")
    inherited = set()
    derived = {(r["datasource_id"], r["table_name"]) for r in roles.values() if r["table_name"].startswith("ds_extract_")}
    if derived:
        upstream = (await db.scalars(select(TableSchema).where(
            tuple_(TableSchema.data_source_id, TableSchema.table_name).in_(derived)))).all()
        for schema in upstream:
            parent = joint_metadata(schema)
            if parent:
                if schema.id in _ancestors:
                    raise ForbiddenException("联合结果的来源引用存在循环，无法核验展示范围。")
                inherited_policy = await review_policy(db, project_id, parent, _ancestors=_ancestors | {schema.id})
                inherited.update((schema.data_source_id, schema.table_name, field) for field in inherited_policy.masked)
    for role in roles.values():
        rows_scope = resolve_row_scope_from_config(sources[role["datasource_id"]]) or {}
        if rows_scope.get("exclusions") and role.get("row_scope_fingerprint") != digest(rows_scope):
            raise ForbiddenException("上游行范围已改变，请按当前范围重新准备抽取版本再预览。")
    labels = await collect_sensitive_columns(db, project_id=project_id, include_attribute_keys=True)
    private = lambda field: sensitive_review_field(field, labels)
    projected = plan.get("columns") or {}
    anchor = roles["anchor"]
    masked = {name for name, original in projected.items() if private(name) or private(original)
              or (anchor["datasource_id"], anchor["table_name"], original) in inherited}
    outputs = (plan.get("extraction") or {}).get("outputs") or {}
    inputs_sensitive = any(private(ref["field_name"]) or (ref["datasource_id"], ref["table_name"], ref["field_name"]) in inherited for ref in refs)
    def sensitive_shape(shape):
        if not shape:
            return False
        return sensitive_shape(shape.get('items')) or any(private(key) or sensitive_shape(child)
            for key, child in (shape.get('properties') or {}).items())

    sensitive_outputs = {field['attribute'] for field in metadata.get('output_fields') or
                         (plan.get('extraction') or {}).get('fields') or []
                         if sensitive_shape(field.get('value_schema'))}
    masked.update(name for name, attr in outputs.items() if inputs_sensitive or private(name) or private(attr) or attr in sensitive_outputs)
    if inputs_sensitive or set(outputs).intersection(masked):
        masked.update({"__source_lineage", "__field_evidence"})
    return JointReviewPolicy(frozenset(masked), digest([scope.scope_hash, sorted(masked)]))
