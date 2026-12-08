"""确定性实例数据集：受控读取、拆行或归组，再复用托管数据集落库。"""
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.models import DataSource, TableSchema
from app.schemas.field_mapping import LLMStructuringOutputField
from app.models.api_source_sync import ApiSourceResourceBinding
from services.sample_evidence import digest
from services.canvas_composition_dataset import RowRule, _evaluate_rule, _prepare_lookups
from services.joint_instance_extraction import FIELD_EVIDENCE, Fields, JointExtraction, extract_joint_instances
from services.relationship_key_projection import projection_fields
from services.sql_dataset_service import SqlDatasetError, _dataset_host, _persist_dataset_rows, dataset_table_name

MAX_INSTANCE_ROWS = 500_000
LINEAGE_FIELD = '__source_lineage'


class ExtractionBinding(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    rule_version_id: int | None = Field(default=None, gt=0)
    input_fields: Fields | None = None
    fields: list[LLMStructuringOutputField] | None = Field(default=None, min_length=1, max_length=32)
    outputs: dict[str, str] = Field(min_length=1, max_length=32)

    @model_validator(mode='after')
    def rule_source(self):
        if self.rule_version_id:
            if self.fields is not None or self.input_fields is not None:
                raise ValueError('引用规则版本时请沿用该版本的输入和输出')
        elif not self.input_fields or not self.fields:
            raise ValueError('请传规则版本，或为联合计划声明 input_fields 和 fields')
        elif len({f.attribute for f in self.fields}) != len(self.fields):
            raise ValueError('抽取输出名称不能重复')
        return self


class InstanceDerivation(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    kind: Literal['project', 'expand', 'group', 'joint_extract']
    table_name: str = Field(min_length=1, max_length=500)
    source_key_fields: list[str] = Field(min_length=1, max_length=50)
    columns: dict[str, str] = Field(max_length=200)
    column_rules: dict[str, RowRule] = Field(default_factory=dict, max_length=200)
    extraction: ExtractionBinding | None = None
    joint_extraction: JointExtraction | None = None
    array_field: str | None = None
    member_field: str | None = None
    member_columns: dict[str, str] | None = Field(default=None, min_length=1, max_length=100)
    member_key: str | None = None
    empty_array: Literal['skip', 'error'] = 'error'
    count_field: str | None = None
    expected_source_rows: int | None = Field(default=None, ge=0, le=MAX_INSTANCE_ROWS)

    @model_validator(mode='after')
    def joint_plan(self):
        if self.extraction and not self.extraction.rule_version_id and self.kind != 'joint_extract':
            raise ValueError('独立输出契约仅用于联合抽取')
        if self.member_columns and self.kind != 'expand':
            raise ValueError('member_columns 需要 kind=expand')
        if self.member_columns and self.member_key in self.member_columns:
            if self.member_columns[self.member_key] != self.member_field:
                raise ValueError(f'member_key {self.member_key} 与 member_columns 指向不同成员属性，请保留一个定义')
            self.member_columns = {name: field for name, field in self.member_columns.items() if name != self.member_key} or None
        if self.kind == 'expand':
            if not self.array_field:
                raise ValueError('array_field 需要填写父表中的数组列；member_field 填写数组成员内部的业务键')
            names = [*self.columns, *(self.member_columns or {}), self.member_key or '']
            if (any(not name.strip() or name.startswith('__') or name.casefold() == 'source_row_id' for name in names)
                    or len({name.strip().casefold() for name in names}) != len(names)
                    or any(not field.strip() for field in (self.member_columns or {}).values())):
                raise ValueError('数组展开需要独立的成员键和互不重复的业务列名')
        if self.kind == 'joint_extract':
            if self.joint_extraction is None or self.extraction is None:
                raise ValueError('联合抽取需要 joint_extraction 和 extraction；可引用已保存的规则版本或声明输入字段与输出结构')
            if self.column_rules or self.array_field or self.member_field or self.member_key or self.count_field:
                raise ValueError('联合抽取的 columns 只支持直接投影，拆行和归组由业务键及成员键声明')
        elif self.joint_extraction is not None:
            raise ValueError('joint_extraction 仅用于 joint_extract')
        return self


def stable_key(row, fields):
    values = [row.get(field) for field in fields]
    if any(value is None or isinstance(value, (dict, list, bool)) or not str(value).strip() for value in values):
        raise SqlDatasetError(f'实例键 {fields} 含空值或非标量')
    return tuple(str(value).strip() for value in values)


async def derive_rows(rows, plan, output_keys, *, limit=MAX_INSTANCE_ROWS, lookup_resolver=None):
    mode = plan.get('kind')
    fields = plan.get('source_key_fields') or []
    copies = plan.get('columns') or {}
    rules = {name: RowRule.model_validate(rule) for name, rule in (plan.get('column_rules') or {}).items()}
    if not rules.keys() <= copies.keys():
        raise SqlDatasetError('列处理规则必须引用已声明的输出列')
    if mode not in {'project', 'expand', 'group'} or not fields or not output_keys or LINEAGE_FIELD in output_keys or LINEAGE_FIELD in copies:
        raise SqlDatasetError('需要拆行或归组方式、来源键和结果稳定键')
    output = {}
    seen = set()
    for_count = 0
    async for source in rows:
        for_count += 1
        if for_count > limit:
            raise SqlDatasetError('来源超过读取预算，数据集未生成')
        source_key = stable_key(source, fields)
        if source_key in seen:
            raise SqlDatasetError('来源键重复，无法证明读取完整性')
        seen.add(source_key)
        if mode == 'expand':
            values = source.get(plan.get('array_field'))
            if isinstance(values, str):
                try:
                    values = json.loads(values)
                except ValueError as exc:
                    raise SqlDatasetError('展开字段不是有效数组') from exc
            if values is None:
                raise SqlDatasetError('展开字段缺少数组成员：值未知，不能据此判断没有成员')
            if not isinstance(values, list):
                raise SqlDatasetError('展开字段需要数组，当前值类型不匹配')
            if not values and plan.get('empty_array') != 'skip':
                raise SqlDatasetError('展开字段缺少数组成员：已确认空数组，可选择跳过空数组')
            if not plan.get('member_key') or plan.get('member_key') in copies or plan.get('member_key') == LINEAGE_FIELD:
                raise SqlDatasetError('需要独立的成员键输出列')
            for index, value in enumerate(values):
                row = {name: _evaluate_rule(source, field, rules.get(name), lookup_resolver) for name, field in copies.items()}
                for name, member_field in (plan.get('member_columns') or {}).items():
                    if not isinstance(value, dict) or member_field not in value:
                        raise SqlDatasetError(f'数组第 {index + 1} 项缺少成员字段 {member_field}')
                    row[name] = value[member_field]
                if plan.get('member_field'):
                    value = value.get(plan['member_field']) if isinstance(value, dict) else None
                row[plan['member_key']] = value
                key = stable_key(row, output_keys)
                if key in output:
                    raise SqlDatasetError('展开产生重复实例键，请核对成员与结果键')
                output[key] = {**row, LINEAGE_FIELD: [list(source_key)]}
                if FIELD_EVIDENCE in source and isinstance(source[FIELD_EVIDENCE], dict):
                    evidence = source[FIELD_EVIDENCE]
                    citations = {name: evidence[field] for name, field in copies.items() if field in evidence}
                    members = {**(plan.get('member_columns') or {}), plan['member_key']: plan.get('member_field')}
                    for name, field in members.items():
                        path = f'/{index}'
                        if field:
                            path += '/' + field.replace('~', '~0').replace('/', '~1')
                        refs = [{**r, 'source_path': r.get('source_path', r.get('path')), 'path': r['path'][len(path):]}
                                for r in evidence.get(plan['array_field'], []) if
                                r.get('path') == path or (r.get('path') or '').startswith(path + '/')]
                        if not refs:
                            # Older frozen results have citations for the array as a whole.
                            refs = [{**r, 'evidence_scope': 'source_field'} for r in evidence.get(plan['array_field'], [])
                                    if 'path' not in r]
                        if refs:
                            citations[name] = refs
                    output[key][FIELD_EVIDENCE] = citations
                    output[key][LINEAGE_FIELD] = source.get(LINEAGE_FIELD) or [list(source_key)]
        elif mode == 'project':
            row = {name: _evaluate_rule(source, field, rules.get(name), lookup_resolver) for name, field in copies.items()}
            if plan.get('extraction'):
                row.update(source['__instance_extraction__'])
            key = stable_key(row, output_keys)
            if key in output:
                raise SqlDatasetError('处理后存在重复实例键')
            output[key] = {**row, LINEAGE_FIELD: [list(source_key)]}
        else:
            row = {name: _evaluate_rule(source, field, rules.get(name), lookup_resolver) for name, field in copies.items()}
            count_field = plan.get('count_field')
            if count_field and (count_field in copies or count_field in output_keys or count_field == LINEAGE_FIELD):
                raise SqlDatasetError('汇总计数列必须是独立的非键输出列')
            key = stable_key(row, output_keys)
            aggregate = output.setdefault(key, {**row, LINEAGE_FIELD: []})
            if any(aggregate[name] != value for name, value in row.items()):
                raise SqlDatasetError('同组存在不一致的输出字段，请只保留稳定分组字段')
            aggregate[LINEAGE_FIELD].append(list(source_key))
            if count_field:
                aggregate[count_field] = len(aggregate[LINEAGE_FIELD])
        if len(output) > limit:
            raise SqlDatasetError('结果超过物化预算，数据集未生成')
    for row in output.values():
        if not row[LINEAGE_FIELD] or not isinstance(row[LINEAGE_FIELD][0], dict):
            row[LINEAGE_FIELD].sort()
    return [output[key] for key in sorted(output)], for_count


async def _source_rows(db, project_id, source, table):
    from services.api_sources.identity import is_api_source_type
    from services.source_data_reader import SourceDataReader

    if not is_api_source_type(source.type):
        async for _, row in SourceDataReader(db).iter_table_rows(
            project_id=project_id, datasource_id=source.id, table_name=table,
        ):
            yield row
        return
    binding = await db.scalar(select(ApiSourceResourceBinding.id).where(
        ApiSourceResourceBinding.project_id == project_id,
        ApiSourceResourceBinding.datasource_id == source.id,
        ApiSourceResourceBinding.remote_resource_id == table,
        ApiSourceResourceBinding.status == 'ready',
    ))
    if binding is None:
        raise SqlDatasetError('只允许读取已登记的 API 表')
    from services.connector_manager import connector_manager
    from services.datasource_secret_service import hydrate_datasource_config

    config = await hydrate_datasource_config(db, project_id=project_id, connector_key=source.type,
                                             config=source.config, datasource_id=source.id)
    connector = connector_manager.get_connector(source.type, config)
    from services.source_row_scope import resolve_row_scope_from_config, row_is_kept

    row_scope = resolve_row_scope_from_config(source.config) or {}
    try:
        async for page in connector.iter_pages(table, require_complete=True):
            for row in page:
                if row_is_kept(row, row_scope.get('exclusions', []), match_mode=row_scope.get('match_mode', 'any')):
                    yield row
    finally:
        await connector.close()


def _extraction_step(version, datasource_id, table):
    ir = ((version.ir_snapshot or {}).get('mapping_ir') or {}) if version else {}
    steps = ir.get('execution_plan') or []
    if len(steps) != 1 or steps[0].get('type') != 'llm_structuring':
        return None
    step = steps[0]
    refs = step.get('input_refs') or []
    if not refs or any(ref.get('datasource_id') != datasource_id or ref.get('table') != table
                       or not ref.get('field') for ref in refs):
        return None
    return step


async def list_extraction_versions(db, *, project_id, datasource_id, table):
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion as Version
    from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard

    versions = (await db.scalars(select(Version).where(
        Version.project_id == project_id, Version.status.in_(['ready', 'published', 'retired']),
        Version.mapping_type.in_(['llm_structuring', 'compound']),
    ).order_by(Version.id.desc()))).all()
    options = []
    for version in versions:
        step = _extraction_step(version, datasource_id, table)
        if step is None:
            continue
        fields = [field for field in (step.get('output_contract') or {}).get('fields') or [] if field.get('attribute')]
        if not fields:
            continue
        options.append({'id': version.id, 'version_no': version.version_no,
                        'mapping_definition_id': version.mapping_definition_id,
                        'input_fields': sorted({ref['field'] for ref in step['input_refs']}),
                        'outputs': [{'key': field['attribute'], 'label': field.get('label') or field['attribute'],
                                     'type': field.get('type')} for field in fields]})
    if options:
        await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, read_only=True, refs=[
            {'datasource_id': datasource_id, 'table_name': table, 'field_name': field}
            for field in sorted({field for option in options for field in option['input_fields']})
        ])
    return options


async def _load_extraction(db, *, project_id, datasource_id, table, plan):
    binding = plan['extraction']
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
    from services.release_validation_service import (
        build_llm_structuring_runtime_fingerprint, resolve_current_llm_runtime_fingerprint,
        resolve_current_prompt_fingerprint,
    )

    if binding.get('rule_version_id'):
        version = await db.scalar(select(OntologyMappingRuleVersion).where(
            OntologyMappingRuleVersion.id == binding['rule_version_id'],
            OntologyMappingRuleVersion.project_id == project_id,
            OntologyMappingRuleVersion.status.in_(['ready', 'published', 'retired']),
        ))
        saved_step = _extraction_step(version, datasource_id, table)
    else:
        saved_step = {'type': 'llm_structuring', 'node_key': 'joint_extraction',
                      'input_refs': [{'datasource_id': datasource_id, 'table': table, 'field': key}
                                     for key in binding['input_fields']],
                      'output_contract': {'fields': binding['fields']}}
    if saved_step is None:
        raise SqlDatasetError('请选择当前来源表已保存的独立文本抽取规则版本')
    step = dict(saved_step)
    refs = step['input_refs']
    fields = {column.get('attribute') for column in (step.get('output_contract') or {}).get('fields') or []}
    outputs = binding['outputs']
    if (plan['kind'] not in {'project', 'joint_extract'} or set(outputs) & (set(plan['columns']) | {LINEAGE_FIELD, FIELD_EVIDENCE})
            or set(plan['columns']) & {LINEAGE_FIELD, FIELD_EVIDENCE}
            or any(not name for name in outputs) or not set(outputs.values()) <= fields):
        raise SqlDatasetError('逐行处理的抽取输出须引用规则字段，并使用不同的结果列名')
    if plan['kind'] == 'joint_extract':
        from services.ai_runtime.prompt_assets import load_builtin_prompt

        prompt_fingerprint = digest(load_builtin_prompt('mapping_rule_design.joint_extraction')['system_prompt'])
    else:
        prompt_fingerprint = await resolve_current_prompt_fingerprint(db, project_id=project_id)
    step['cache_runtime_fingerprint'] = build_llm_structuring_runtime_fingerprint(
        llm_runtime_fingerprint=await resolve_current_llm_runtime_fingerprint(db),
        prompt_fingerprint=prompt_fingerprint,
    )
    return step, {ref['field'] for ref in refs}


async def _extract_rows(rows, *, project_id, datasource_id, table, step, plan, observed_inputs):
    from services.data_sync_plugin_client import data_sync_plugin_client
    from services.sql_dataset_service import json_safe_row

    outputs = plan['extraction']['outputs']
    input_fields = [ref['field'] for ref in step['input_refs']]
    batch, originals = [], []

    async def execute_batch():
        response = await data_sync_plugin_client.validate_llm_structuring_samples({
            'project_id': project_id, 'samples': batch,
        })
        results = response['results']
        indexed = {item['sample_id']: item for item in results}
        if len(results) != len(batch) or set(indexed) != {item['sample_id'] for item in batch}:
            raise SqlDatasetError('模型抽取返回的行与请求不一致')
        for original, sample in zip(originals, batch, strict=True):
            result = indexed[sample['sample_id']]
            if result.get('success') is not True or not isinstance(result.get('normalized_values'), dict):
                raise SqlDatasetError(f"第 {sample['row_index'] + 1} 行抽取失败，未生成数据集")
            yield {**original, '__instance_extraction__': {
                name: result['normalized_values'].get(attribute) for name, attribute in outputs.items()
            }}

    async for index, row in _enumerate_async(rows):
        if index >= 1000:
            raise SqlDatasetError('单次模型抽取超过 1000 行，未生成数据集')
        source_key = stable_key(row, plan['source_key_fields'])
        payload = json_safe_row({field: row.get(field) for field in input_fields})
        if source_key in observed_inputs:
            raise SqlDatasetError('来源键重复，无法唯一绑定抽取结果')
        observed_inputs[source_key] = digest(payload)
        sample_id = digest(source_key)
        originals.append(row)
        batch.append({'sample_id': sample_id, 'datasource_id': datasource_id, 'table_name': table,
                      'row_index': index, 'row': payload,
                      'entity_key': f"instance_rule_{plan['extraction']['rule_version_id']}", 'execution_step': step})
        if len(batch) == 16:
            async for result in execute_batch():
                yield result
            batch.clear()
            originals.clear()
    if batch:
        async for result in execute_batch():
            yield result


async def _enumerate_async(rows):
    index = 0
    async for row in rows:
        yield index, row
        index += 1


async def refresh_joint_version(db, *, project_id, datasource_id, table_name, actor_id,
                                preview=False, expected_result=None, issue_offset=0):
    schema = await db.scalar(select(TableSchema).join(DataSource, DataSource.id == TableSchema.data_source_id).where(
        DataSource.project_id == project_id, DataSource.id == datasource_id, TableSchema.table_name == table_name,
    ))
    meta = ((schema.semantic_metadata or {}).get('instance_derivation') or {}) if schema else {}
    plan = meta.get('plan') or {}
    fingerprint = str(meta.get('result_fingerprint') or '')
    if plan.get('kind') != 'joint_extract' or not fingerprint or table_name != 'ds_extract_' + fingerprint[:48]:
        raise SqlDatasetError('请引用当前项目已冻结的联合抽取版本')
    result = await upsert_instance_dataset(
        db, project_id=project_id, source_datasource_id=meta['source_datasource_id'], name=schema.table_comment,
        plan=plan, key_fields=meta['key_fields'], actor_id=actor_id, preview=preview,
        expected_result=expected_result, issue_offset=issue_offset,
    )
    return {**result, 'previous_table_name': table_name, 'previous_result_fingerprint': fingerprint,
            'result_changed': result['result_fingerprint'] != fingerprint if result['result_fingerprint'] else None,
            'mapping_changes': 0}


async def upsert_instance_dataset(db, *, project_id, source_datasource_id, name, plan, key_fields, actor_id,
                                  preview=False, expected_result=None, issue_offset=0):
    from contextlib import closing, nullcontext
    from services.joint_extraction_staging import JointRows

    plan = InstanceDerivation.model_validate(plan).model_dump(mode='json', exclude_none=True)
    if issue_offset < 0:
        raise SqlDatasetError('问题组起始位置不能为负数')
    with closing(JointRows()) if plan['kind'] == 'joint_extract' else nullcontext(None) as spool:
        return await _run_instance_dataset(
            db, project_id=project_id, source_datasource_id=source_datasource_id, name=name, plan=plan,
            key_fields=key_fields, actor_id=actor_id, preview=preview, expected_result=expected_result,
            spool=spool, issue_offset=issue_offset,
        )


async def _run_instance_dataset(db, *, project_id, source_datasource_id, name, plan, key_fields, actor_id,
                                preview, expected_result, spool, issue_offset, prepared_chunk=None, trial_groups=None):
    from services.modeling_operation_feedback import lock_modeling_write

    if not isinstance(key_fields, list) or not key_fields or any(not isinstance(key, str) or not key.strip() for key in key_fields):
        raise SqlDatasetError('请声明结果稳定键')
    if len(key_fields) != len(set(key_fields)):
        raise SqlDatasetError('结果稳定键不能包含重复字段')
    name = str(name or '').strip()
    if not name or len(name) > 80:
        raise SqlDatasetError('数据集名称应为 1 至 80 个字符')
    source = await db.scalar(select(DataSource).where(DataSource.id == source_datasource_id, DataSource.project_id == project_id))
    table = str(plan.get('table_name') or '')
    schema = await db.scalar(select(TableSchema.id).where(TableSchema.data_source_id == source_datasource_id, TableSchema.table_name == table))
    if source is None or schema is None:
        raise SqlDatasetError('来源表不存在或不属于当前项目')
    from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard

    fields = set(plan['columns'].values()) | set(plan.get('source_key_fields') or [])
    for column_name, rule in plan.get('column_rules', {}).items():
        if column_name not in plan['columns']:
            raise SqlDatasetError('列处理规则必须引用已声明的输出列')
        fields.update(projection_fields(plan['columns'][column_name], rule['steps']))
    if plan.get('array_field'):
        fields.add(plan['array_field'])
    parent = None
    parent_policy = None
    if plan['kind'] == 'expand':
        from services.joint_result_visibility import joint_metadata, review_policy
        source_schema = await db.scalar(select(TableSchema).where(TableSchema.data_source_id == source.id,
                                                                   TableSchema.table_name == table))
        parent = joint_metadata(source_schema) if source_schema else None
        if parent:
            parent_policy = await review_policy(db, project_id, parent)
    extraction_step = None
    if plan.get('extraction'):
        extraction_step, extraction_fields = await _load_extraction(
            db, project_id=project_id, datasource_id=source.id, table=table, plan=plan,
        )
        fields.update(extraction_fields)
    await OntologyModelingScopeGuard(db).validate_refs(
        project_id=project_id, read_only=True,
        refs=[{'datasource_id': source.id, 'table_name': table, 'field_name': field} for field in sorted(fields)],
    )
    lookup_fingerprint = None
    observed_inputs = {}
    coverage = {}
    run_stats = {}
    if plan['kind'] == 'joint_extract':
        rows = spool
        if prepared_chunk is not None and prepared_chunk.delivery_kind == 'preparation_complete':
            extraction_step['cache_runtime_fingerprint'] = prepared_chunk.run.snapshot['runtime']
            coverage, run_stats = await prepared_chunk.copy_delivered_rows(db, rows)
        else:
            coverage, run_stats = await extract_joint_instances(
                db, project_id=project_id, datasource_id=source.id, table=table, plan=plan,
                key_fields=key_fields, step=extraction_step, result_rows=rows, issue_offset=issue_offset, prepared_chunk=prepared_chunk, trial_groups=trial_groups,
            )
        source_count = coverage['anchor']['read_rows']
    else:
        rows, source_count, lookup_fingerprint = await _derive_source_rows(
            db, project_id, source, table, plan, key_fields, fields, extraction_step, observed_inputs,
        )
    if not trial_groups and plan.get('expected_source_rows') is not None and source_count != plan['expected_source_rows']:
        raise SqlDatasetError('实际读取行数与预期不一致')
    if not rows and not coverage and not parent:
        raise SqlDatasetError('没有生成实例，请核对来源范围和派生规则')
    fingerprint_input = [project_id, source_datasource_id, name, plan, key_fields, lookup_fingerprint,
                         extraction_step, sorted(observed_inputs.items()), rows.hasher.hexdigest() if coverage else rows]
    if parent:
        fingerprint_input.append(parent['result_fingerprint'])
    if coverage:
        # Host revision pointers cover all tables, including this output table when both sources share the host.
        fingerprint_input.append({role: entry.get('selected_scope_fingerprint', entry['scope_fingerprint'])
                                  for role, entry in coverage.items()})
    evidence = dict(source_datasource_id=source_datasource_id, source_table=table, source_row_count=source_count,
                    row_count=len(rows), completeness='complete', key_fields=list(key_fields),
                    result_fingerprint=digest(fingerprint_input))
    if coverage:
        evidence.update(source_coverage=coverage, group_count=run_stats['group_count'],
                        output_fields=extraction_step['output_contract']['fields'])
        if prepared_chunk is not None:
            evidence['input_snapshot_fingerprint'] = prepared_chunk.run.snapshot['fingerprint']
            evidence['delivery_kind'] = prepared_chunk.delivery_kind
        joint = plan['joint_extraction']
        evidence['materialization_scope'] = {'kind': 'business_keys' if joint.get('group_keys') else 'window' if joint.get('group_window') else 'full',
            **({'group_window': joint['group_window']} if joint.get('group_window') else {}),
            'group_fields': joint.get('group_fields') or plan['source_key_fields'], 'group_keys': joint.get('group_keys'),
            'absence_is_delete_evidence': False}
    if extraction_step:
        evidence['extraction_runtime_fingerprint'] = extraction_step['cache_runtime_fingerprint']
    if parent:
        evidence['frozen_parent'] = {'datasource_id': source.id, 'table_name': table,
                                     'result_fingerprint': parent['result_fingerprint']}
        evidence['materialization_scope'] = parent.get('materialization_scope') or {}
    if run_stats.get('failed_groups'):
        evidence.update(completeness='partial', result_fingerprint=None)
        if not preview and prepared_chunk is None:
            raise SqlDatasetError(f"仍有 {run_stats['failed_groups']} 个业务组未通过；可在预览查看问题并复用已完成组")
    if trial_groups:
        if not preview:
            raise SqlDatasetError('试抽仅用于读取样本')
        evidence.update(mode='trial', result_fingerprint=None, completeness='sample',
                        evidence_complete=all(item.get('read_complete', False) for item in coverage.values())
                        and all(r['evidence_complete'] for r in run_stats['group_reviews'])
                        and not coverage['anchor'].get('requested_groups_outside_observed_selection'),
                        persisted=False, absence_is_delete_evidence=False)
        evidence['materialization_scope']['kind'] = 'sample'
        evidence['next_step'] = ('可根据字段引文核对规则；正式执行会独立核对所选范围。' if evidence['evidence_complete']
            else '当前仅能解释已读证据；正式执行将补齐所选范围。若必需角色缺失，请先核对关联字段和时间条件。')
    if preview or run_stats.get('failed_groups'):
        samples = [
            {**row, LINEAGE_FIELD: row[LINEAGE_FIELD][:10], 'source_lineage_count': len(row[LINEAGE_FIELD])}
            for row in (rows.sample if coverage else rows[:10])
        ]
        if trial_groups:
            from services.joint_instance_extraction import _match_key
            from services.joint_preparation import _public_reason, group_failure
            joint = plan['joint_extraction']
            projected_keys = [next(k for k,v in plan['columns'].items() if v == f)
                              for f in joint.get('group_fields') or plan['source_key_fields']]
            for item in samples:
                item['__trial_group_id'] = digest(_match_key(item, projected_keys, joint.get('key_matching', 'trimmed')))
            for item in run_stats['group_issues']:
                item.update(group_failure(_public_reason(item.pop('reason'))))
        if parent_policy:
            from services.joint_result_visibility import review_policy
            policy = await review_policy(db, project_id, {**evidence, 'plan': plan})
            samples = [policy.project(row) for row in samples]
        if coverage:
            from services.joint_result_visibility import review_policy
            policy = await review_policy(db, project_id, {**evidence, 'plan': plan})
            samples = [policy.project(row) for row in samples]
            if policy.masked.intersection(key_fields):
                evidence['materialization_scope'] = {**evidence['materialization_scope'], 'group_keys': None}
                run_stats['group_issues'] = [{k: v for k, v in item.items() if k != 'group_key'}
                                             for item in run_stats.get('group_issues') or []]
        return {**evidence, **run_stats, 'sample': samples}
    if prepared_chunk is None and expected_result != evidence['result_fingerprint']:
        raise SqlDatasetError('实例结果已变化或尚未验证，请重新预览后生成')
    await lock_modeling_write(db, project_id)
    host = await _dataset_host(db, project_id=project_id)
    table_name = dataset_table_name('实例_' + name)
    if extraction_step or parent:
        # A published source can still reference an earlier extraction result.
        table_name = 'ds_extract_' + evidence['result_fingerprint'][:48]
        existing = await db.scalar(select(TableSchema).where(
            TableSchema.data_source_id == host.id, TableSchema.table_name == table_name,
        ))
        if existing:
            from sqlalchemy import func
            from app.models import DatasourceRow, SourceDataRevision

            existing_evidence = (existing.semantic_metadata or {}).get('instance_derivation') or {}
            revision, latest_revision, count, versioned_count = (await db.execute(select(
                func.min(DatasourceRow.data_revision_id), func.max(DatasourceRow.data_revision_id),
                func.count(DatasourceRow.id), func.count(DatasourceRow.data_revision_id),
            ).where(DatasourceRow.datasource_id == host.id, DatasourceRow.table_name == table_name,
                    DatasourceRow.row_state == 'active'))).one()
            if not rows and not count and (coverage or parent):
                revision = latest_revision = await db.scalar(select(SourceDataRevision.id).where(
                    SourceDataRevision.id == existing_evidence.get('data_revision_id'),
                    SourceDataRevision.project_id == project_id, SourceDataRevision.datasource_id == host.id,
                ))
            if (existing_evidence.get('result_fingerprint') != evidence['result_fingerprint']
                    or count != len(rows) or count != versioned_count
                    or revision is None or revision != latest_revision):
                raise SqlDatasetError('已有抽取数据版本不完整')
            if existing_evidence.get('delivery_kind') == 'preparation_partition' and evidence.get('delivery_kind') != 'preparation_partition':
                # The same immutable range can later be selected for standalone or complete consumption.
                existing.semantic_metadata = {**existing.semantic_metadata, 'instance_derivation': {
                    **existing_evidence, 'delivery_kind': evidence.get('delivery_kind', 'standalone')}}
                await db.flush()
            return {**evidence, **run_stats, 'datasource_id': host.id, 'datasource_name': host.name,
                    'table_name': table_name, 'table_ref': table_name, 'dataset_name': name,
                    'source_object_kind': 'sql_dataset', 'columns': [item['name'] for item in existing.columns],
                    'data_revision_id': revision}
    result = await _persist_dataset_rows(
        db, project_id=project_id, host=host, table_name=table_name, name=name,
        rows=rows, key_fields=list(key_fields), actor_id=actor_id,
        dataset_meta={'source_object_kind': 'sql_dataset', 'instance_derivation': {**evidence, 'plan': plan}},
        content_source=rows.hasher.hexdigest() if coverage else digest(rows), preserve_types=True,
        keys_validated=bool(coverage),
        output_columns=[*plan['columns'], *(plan.get('member_columns') or {}), *(plan.get('extraction') or {}).get('outputs', {}),
                        *([FIELD_EVIDENCE] if coverage or parent else []),
                        *[field for field in (plan.get('member_key'), plan.get('count_field'), LINEAGE_FIELD) if field]],
    )
    if parent:
        schema = await db.scalar(select(TableSchema).where(TableSchema.data_source_id == host.id, TableSchema.table_name == table_name))
        schema.semantic_metadata = {**schema.semantic_metadata, 'instance_derivation': {
            **schema.semantic_metadata['instance_derivation'], 'data_revision_id': result['data_revision_id']}}
        source_columns = {col['name']: col for col in source_schema.columns}
        item = (source_columns.get(plan['array_field'], {}).get('value_schema') or {}).get('items') or {}
        shapes = {name: item.get('properties', {}).get(field) for name, field in (plan.get('member_columns') or {}).items()}
        shapes[plan['member_key']] = item.get('properties', {}).get(plan['member_field']) if plan.get('member_field') else item
        schema.columns = [{**col, 'type': shape['type'], 'data_type': shape['type'], 'value_schema': shape}
                          if (shape := shapes.get(col['name'])) else col for col in schema.columns]
        await db.flush()
    if coverage:
        schema = await db.scalar(select(TableSchema).where(TableSchema.data_source_id == host.id, TableSchema.table_name == table_name))
        schema.semantic_metadata = {**schema.semantic_metadata, 'instance_derivation': {
            **schema.semantic_metadata['instance_derivation'], 'data_revision_id': result['data_revision_id'],
        }}
        fields_by_attr = {field['attribute']: field for field in extraction_step['output_contract']['fields']}
        declared = {name: fields_by_attr[attr] for name, attr in plan['extraction']['outputs'].items()}
        declared[FIELD_EVIDENCE] = {'type': 'json', 'label': '抽取字段的原文依据'}
        declared[LINEAGE_FIELD] = {'type': 'array', 'label': '参与本组抽取的来源记录'}
        schema.columns = [
            {**column, 'type': declared[column['name']].get('type') or 'string',
             'data_type': declared[column['name']].get('type') or 'string',
             **({'value_schema': declared[column['name']]['value_schema']} if declared[column['name']].get('value_schema') else {}),
             'display_name': declared[column['name']].get('label') or column['name']}
            if column['name'] in declared else column for column in schema.columns
        ]
        await db.flush()
    return {**evidence, **run_stats, **result}


async def _derive_source_rows(db, project_id, source, table, plan, key_fields, fields, extraction_step, observed_inputs):
    from contextlib import AsyncExitStack, aclosing

    lookup_fingerprint = None
    async with AsyncExitStack() as stack:
        source_rows = await stack.enter_async_context(aclosing(_source_rows(db, project_id, source, table)))
        if extraction_step:
            source_rows = await stack.enter_async_context(aclosing(_extract_rows(
                source_rows, project_id=project_id, datasource_id=source.id, table=table,
                step=extraction_step, plan=plan, observed_inputs=observed_inputs,
            )))
        rules = {name: RowRule.model_validate(rule) for name, rule in plan.get('column_rules', {}).items()}
        if any(step.type == 'lookup_map' and step.params.get('table') for rule in rules.values() for step in rule.steps):
            from services.typed_values import encode_typed

            buffered = []
            size = 0
            async for row in source_rows:
                scoped = {field: row[field] for field in fields | {LINEAGE_FIELD, FIELD_EVIDENCE} if field in row}
                if extraction_step:
                    scoped['__instance_extraction__'] = row['__instance_extraction__']
                size += len(json.dumps(encode_typed(scoped), ensure_ascii=False).encode('utf-8'))
                if len(buffered) >= MAX_INSTANCE_ROWS or size > 64 * 1024 * 1024:
                    raise SqlDatasetError('查表派生来源超过读取预算，数据集未生成')
                buffered.append(scoped)
            operands = [(0, plan['columns'][name], rule) for name, rule in rules.items()]
            resolver, lookup_fingerprint = await _prepare_lookups(db, project_id, operands, [buffered])

            async def prepared_rows():
                for row in buffered:
                    yield row

            rows, source_count = await derive_rows(prepared_rows(), plan, key_fields, lookup_resolver=resolver)
        else:
            rows, source_count = await derive_rows(source_rows, plan, key_fields)
    return rows, source_count, lookup_fingerprint
