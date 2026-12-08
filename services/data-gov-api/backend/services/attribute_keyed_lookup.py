"""按键取值的预览与事务内提交，供页面和建模工具共用。"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.models import DataSource, OntologyAttribute, OntologyEntity, OntologyFieldMapping, TableSchema
from app.schemas.field_mapping import MappingDefinition
from app.services.ontology_mapping_service import ontology_mapping_service
from services.mapping_lookup import MappingLookupBatch, canonical_key_text, composite_lookup_key
from services.modeling_operation_feedback import lock_modeling_write
from services.ontology_identity_compatibility import effective_entity_identity
from services.sample_evidence import digest
from services.source_data_reader import SourceDataReader


class KeyedLookupRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    entity_key: str = Field(min_length=1)
    attribute_key: str = Field(min_length=1)
    driver_fields: list[str] = Field(min_length=1, max_length=8)
    datasource_id: int = Field(gt=0)
    table_name: str = Field(min_length=1)
    match_fields: list[str] = Field(min_length=1, max_length=8)
    return_field: str = Field(min_length=1)
    cardinality: Literal['one', 'many'] = 'one'


class KeyedLookupApply(KeyedLookupRequest):
    expected_fingerprint: str = Field(min_length=64, max_length=64)


class LookupPreviewChanged(ValueError):
    pass


async def _resolve_table(db, project_id, datasource_id, table_name):
    rows = (await db.execute(select(DataSource, TableSchema).join(
        TableSchema, DataSource.id == TableSchema.data_source_id,
    ).where(DataSource.project_id == project_id, DataSource.id == datasource_id,
            TableSchema.table_name == table_name).limit(2))).all()
    if len(rows) != 1:
        raise ValueError(f'来源表无法在当前项目唯一定位：{datasource_id}.{table_name}')
    return tuple(rows[0])


def _column_names(schema):
    return {item.get('name') or item.get('field_name') for item in schema.columns or [] if isinstance(item, dict)}


def _aggregate_preview(keys, lookups, cardinality):
    stats = dict(sampled_buildings=len(keys), matched_buildings=0, unmatched_buildings=0,
                 multiple_value_buildings=0, duplicate_value_rows=0)
    samples = []
    counted_keys = set()
    for values in keys:
        key = composite_lookup_key(values) if len(values) > 1 else canonical_key_text(values[0])
        result = lookups.get(key) or {}
        distinct = result.get('distinct_value_count', 0)
        stats['matched_buildings' if distinct else 'unmatched_buildings'] += 1
        stats['multiple_value_buildings'] += int(distinct > 1)
        if key not in counted_keys:
            stats['duplicate_value_rows'] += result.get('duplicate_count', 0)
            counted_keys.add(key)
        if len(samples) < 10:
            samples.append(dict(keys=values, value=result.get('value', [] if cardinality == 'many' else None),
                                match_count=result.get('match_count', 0)))
    return stats, samples


async def preview_keyed_lookup(db, project_id, ontology_id, request, *, sample=True):
    entity, attribute = (await db.execute(select(OntologyEntity, OntologyAttribute).join(
        OntologyAttribute, OntologyAttribute.entity_id == OntologyEntity.id,
    ).where(OntologyEntity.project_id == project_id, OntologyEntity.ontology_id == ontology_id,
            OntologyEntity.entity_key == request.entity_key,
            OntologyAttribute.attr_key == request.attribute_key))).one_or_none() or (None, None)
    if entity is None:
        raise ValueError('对象或属性不存在于当前本体')
    identity = effective_entity_identity(entity)
    if attribute.attr_key in {'object_id'} or (attribute.generation_spec or {}).get('generation_rule_ref') == 'identity_rule':
        raise ValueError('系统生成的身份属性不能配置查表')
    driver_id = identity.get('datasource_id') or identity.get('data_source_id')
    driver_table = identity.get('primary_source_table')
    if not driver_id or not driver_table:
        raise ValueError('请先确认对象身份主来源')
    driver_source, driver_schema = await _resolve_table(db, project_id, int(driver_id), driver_table)
    lookup_source, lookup_schema = await _resolve_table(db, project_id, request.datasource_id, request.table_name)
    if (len(request.driver_fields) != len(request.match_fields)
            or len(set(request.driver_fields)) != len(request.driver_fields)
            or len(set(request.match_fields)) != len(request.match_fields)):
        raise ValueError('请为每个主表键配置一个不同的关联键字段')
    if (not set(request.driver_fields) <= _column_names(driver_schema)
            or not {*request.match_fields, request.return_field} <= _column_names(lookup_schema)):
        raise ValueError('选择的连接键或返回值字段不在当前来源结构中')
    from services.field_type_contract import source_field_contract_issue

    driver_columns = {item.get('name') or item.get('field_name'): item
                      for item in driver_schema.columns or [] if isinstance(item, dict)}
    issues = []
    for name in request.driver_fields:
        column = driver_columns[name]
        issue = source_field_contract_issue(
            datasource_type=driver_source.type, datasource_id=driver_source.id,
            requested_table_name=driver_schema.table_name, requested_field_name=name,
            table_found=True, column_found=True,
            evidence=column.get('type_evidence') or column.get('field_type_evidence'),
        )
        if issue:
            issues.append(issue)
    attr_type = str(attribute.data_type or '').lower().strip()
    if request.cardinality == 'many' and attr_type not in {'array', 'json', 'jsonb'}:
        issues.append({'code': 'lookup_list_attribute_type_required', 'message': '多值取值需要列表或 JSON 类型的属性。'})
    prior = (await db.scalars(select(OntologyFieldMapping).where(
        OntologyFieldMapping.ontology_id == ontology_id, OntologyFieldMapping.entity_id == entity.id,
        OntologyFieldMapping.attribute_id == attribute.id,
        OntologyFieldMapping.status.is_(None), OntologyFieldMapping.scope_suppressed.is_(False),
    ).order_by(OntologyFieldMapping.id))).all()
    config = dict(datasource_id=lookup_source.id, table=lookup_schema.table_name,
                  match_fields=request.match_fields, return_field=request.return_field,
                  cardinality=request.cardinality, driver_fields=request.driver_fields)
    for field in ('schema_name', 'table_ref'):
        if value := getattr(lookup_schema, field, None):
            config[field] = value
    def driver_field(name):
        return dict(datasource_id=driver_source.id, datasource_type=driver_source.type,
                    table_name=driver_schema.table_name, field_name=name)

    mapping_id = 'map_keyed_' + digest([ontology_id, request.entity_key, request.attribute_key])[:32]
    mapping = MappingDefinition(
        id=mapping_id, source=driver_field(request.driver_fields[0]),
        source_fields=[driver_field(field) for field in request.driver_fields],
        target=dict(entity_key=entity.entity_key, class_name=entity.entity_key, attribute_name=attribute.attr_key,
                    target_type_final=attribute.data_type),
        semantic_mapping=dict(mapping_type='lookup_map', is_manual=True, lookup=config),
    ).model_dump(exclude_none=True)
    fingerprint = digest([mapping, identity, driver_schema.columns, lookup_schema.columns,
                          driver_source.current_data_revision_id, lookup_source.current_data_revision_id,
                          [(row.mapping_key, row.updated_at, row.raw_payload) for row in prior]])
    stats, samples = {}, []
    if sample and not issues:
        rows = await SourceDataReader(db).read_table_sample(
            project_id=project_id, datasource_id=driver_source.id, table_name=driver_schema.table_name,
            schema_name=driver_schema.schema_name, table_ref=driver_schema.table_ref,
            limit=500, columns=request.driver_fields,
        )
        keys = [[row.get(field) for field in request.driver_fields] for row in rows.rows]
        try:
            batch = MappingLookupBatch(db, project_id, use_current_transaction=True)
            lookup_keys = [values if len(values) > 1 else values[0] for values in keys]
            lookup = await batch.preview(config, lookup_keys)
        except ValueError as exc:
            issues.append({'code': 'lookup_preview_unavailable', 'message': str(exc)})
        else:
            stats, samples = _aggregate_preview(keys, lookup, request.cardinality)
            stats['total_driver_rows'] = rows.total_count
    return dict(fingerprint=fingerprint, ready=not issues, issues=issues, mapping=mapping,
                driver=dict(datasource_id=driver_source.id, table_name=driver_schema.table_name),
                stats=stats, samples=samples, replace_mapping_keys=[row.mapping_key for row in prior],
                target_support=[dict(target_type=kind, supported=True, message=encoding)
                                for kind, encoding in (
                                    ('postgresql', '多值以 JSONB 数组保存。'),
                                    ('mysql', '多值以 JSON 数组保存。'),
                                    ('dm', '多值以 JSON 文本保存。'),
                                    ('m3', '多值以 JSON 文本保存。'),
                                )] if request.cardinality == 'many' else [])


async def apply_keyed_lookup(db, project_id, ontology_id, request, *, actor=None):
    await lock_modeling_write(db, project_id, ontology_id)
    preview = await preview_keyed_lookup(db, project_id, ontology_id, request)
    if request.expected_fingerprint != preview['fingerprint']:
        raise LookupPreviewChanged('来源、对象或已有映射已变化，请重新预览。')
    if not preview['ready']:
        raise ValueError(preview['issues'][0]['message'])
    result = await ontology_mapping_service.replace_mapping_definitions(
        db, project_id, ontology_id, [MappingDefinition.model_validate(preview['mapping'])],
        preview['replace_mapping_keys'], updated_by=actor, commit_at_end=False,
    )
    return {**preview, 'compile': result.get('compile'), 'saved': True}
