"""按业务键装配完整证据组，执行已保存的结构化规则并校验每个输出字段。"""
from collections import Counter, defaultdict
from contextlib import aclosing, asynccontextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import or_, select, tuple_

from app.models import DatasourceRow
from services.canvas_composition_dataset import Contract
from services.sample_evidence import digest
from services.source_row_scope import resolve_row_scope_from_config, row_is_kept
from services.sql_dataset_service import SqlDatasetError, json_safe_row
from services.typed_values import decode_persisted_row

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Fields = Annotated[list[Name], Field(min_length=1, max_length=50)]
FIELD_EVIDENCE = '__field_evidence'


class EvidenceWindow(Contract):
    field: Name
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode='after')
    def ordered(self):
        if self.start >= self.end:
            raise ValueError('时间范围必须满足 start < end')
        return self


class EvidenceSource(Contract):
    role: Name
    datasource_id: int = Field(gt=0, strict=True)
    table_name: Name
    row_key_fields: Fields
    fields: Fields
    parent_role: Name = 'anchor'
    driver_fields: Fields
    match_fields: Fields
    time_window: EvidenceWindow | None = None
    required: bool = False
    expected_rows: int | None = Field(default=None, ge=0)


class JointExtraction(Contract):
    sources: list[EvidenceSource] = Field(default_factory=list, max_length=16)
    group_fields: list[Name] = Field(default_factory=list, max_length=50)
    group_keys: list[list[str]] | None = Field(default=None, min_length=1, max_length=10000)
    key_matching: Literal['trimmed', 'exact'] = Field(default='trimmed', exclude_if=lambda mode: mode == 'trimmed')
    group_window: EvidenceWindow | None = Field(default=None, description='按主表活动时间选择业务组；入选组保留完整主表历史。')
    instructions: str = Field(default='', max_length=4000)
    cardinality: Literal['one', 'many'] = 'one'
    member_key_fields: list[Name] = Field(default_factory=list, max_length=10)
    evidence_roles: dict[Name, Fields] = Field(default_factory=dict, max_length=32)

    @field_validator('group_keys', mode='before')
    @classmethod
    def normalize_keys(cls, value):
        if value is None:
            return None
        if (not isinstance(value, list) or any(not isinstance(key, list) or
                any(type(item) not in (int, float, str) or not str(item).strip() for item in key) for key in value)):
            raise ValueError('group_keys 必须是非空标量组成的业务键列表')
        return sorted([str(item) for item in key] for key in value)

    @model_validator(mode='after')
    def validate_graph(self):
        if self.group_keys and self.key_matching == 'trimmed':
            self.group_keys = sorted([[v.strip() for v in key] for key in self.group_keys])
        seen = {'anchor'}
        for index, source in enumerate(self.sources):
            if source.role == 'anchor':
                raise ValueError(f'sources[{index}].role=anchor 重复声明了主表。主表由 table_name 和 source_key_fields 定义；'
                                 '请从 sources 移除该项，其他直接关联主表的来源使用 parent_role=anchor。')
            if source.role in seen:
                raise ValueError(f'sources[{index}].role={source.role} 已经声明，请为不同的关联路径使用不同角色名')
            if source.parent_role not in seen:
                raise ValueError(f'sources[{index}].parent_role={source.parent_role} 尚未声明，可选上游为 {sorted(seen)}。'
                                 '多跳关联请先声明中间表角色。')
            if len(source.driver_fields) != len(source.match_fields):
                raise ValueError(f'角色 {source.role} 的关联键两侧字段数不一致：父角色 {source.parent_role} 的 '
                                 f'driver_fields 有 {len(source.driver_fields)} 列，本角色 match_fields 有 '
                                 f'{len(source.match_fields)} 列。请按相同顺序逐列配对。')
            for fields in (source.row_key_fields, source.fields, source.driver_fields, source.match_fields):
                if len(fields) != len(set(fields)):
                    raise ValueError('来源字段声明不能重复')
            seen.add(source.role)
        if (self.cardinality == 'many') != bool(self.member_key_fields):
            raise ValueError('多结果需要声明成员稳定键 member_key_fields，单结果仅使用业务键')
        if any(not set(roles) <= seen for roles in self.evidence_roles.values()):
            raise ValueError('字段证据角色必须在计划中声明')
        return self


def _match_key(row, fields, matching="trimmed"):
    values = [row.get(field) for field in fields]
    if any(value is None or str(value).strip() == '' for value in values):
        return None
    if any(isinstance(value, (dict, list, bool)) for value in values):
        raise SqlDatasetError('关联字段必须是标量业务键')
    return tuple(str(value) if matching == "exact" else str(value).strip() for value in values)


def _in_window(value, window):
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise SqlDatasetError(f'时间字段 {window.field} 缺少可比较的带时区时间，请先统一时区') from exc
    return window.start <= stamp < window.end


async def _managed_snapshot(db, tables, source_versions):
    """Read every governed managed table in the same PostgreSQL MVCC statement."""
    from services.joint_evidence_read import managed_table_name
    resolved = {}
    for key, table in tables.items():
        source, schema = table.source, table.schema
        scope = resolve_row_scope_from_config(source.config) or {}
        resolved[key] = (await managed_table_name(db, table), schema.row_count, scope)
        source_versions[key] = dict(source_revision_id=source.current_data_revision_id,
            schema_snapshot_id=source.current_schema_snapshot_id, row_scope_fingerprint=digest(scope))
    by_physical = defaultdict(list)
    for key, (physical, _, _) in resolved.items():
        by_physical[(key[0], physical)].append(key)
    query = select(DatasourceRow.datasource_id, DatasourceRow.table_name, DatasourceRow.row_data,
                   DatasourceRow.source_row_ref).where(
        tuple_(DatasourceRow.datasource_id, DatasourceRow.table_name).in_(list(by_physical)),
        or_(DatasourceRow.row_state.is_(None), DatasourceRow.row_state != 'deleted'),
    ).order_by(DatasourceRow.id).execution_options(yield_per=128)
    counts = defaultdict(int)
    stream = await db.stream(query)
    try:
        async for ds, table, data, ref in stream:
            row = decode_persisted_row(data, ref)
            for key in by_physical[(ds, table)]:
                counts[key] += 1
                scope = resolved[key][2]
                if not row_is_kept(row, scope.get('exclusions', []), match_mode=scope.get('match_mode', 'any')):
                    continue
                selected = {name: row.get(name) for name in tables[key].fields}
                yield key, selected
    finally:
        await stream.close()
    for key, (_, expected, _) in resolved.items():
        source_versions[key]['rows_examined'] = counts[key]
        if expected is None or counts[key] != expected:
            from services.joint_evidence_read import JointReadError
            raise JointReadError('source_count_mismatch', '登记行数与实际完整范围不一致',
                                 '核对该表的导入或物化结果，再执行正式抽取。', source=key, rows_examined=counts[key])


def _record(role, spec, key, row):
    return {'ref': digest([role, spec['datasource_id'], spec['table_name'], key])[:24], 'role': role,
            'datasource_id': spec['datasource_id'], 'table': spec['table_name'], 'key': list(key),
            'values': json_safe_row({field: row.get(field) for field in spec['fields']})}


def _typed_result(value, field):
    kind = str(field.get('type') or 'string').lower().split('(', 1)[0]
    if value is None:
        if field.get('required'):
            raise SqlDatasetError(f"缺少必填抽取值 {field['attribute']}")
        return None
    if field.get('value_schema'):
        from services.extraction_value_contract import value_paths
        try:
            list(value_paths(value, field['value_schema']))
        except ValueError as exc:
            raise SqlDatasetError(f"{field['attribute']} {exc}") from exc
    try:
        if kind in {'integer', 'int', 'long', 'bigint', 'smallint'}:
            n = Decimal(str(value))
            if not n.is_finite() or n != n.to_integral_value():
                raise ValueError
            value = int(n)
        elif kind in {'decimal', 'number', 'numeric', 'float', 'double'}:
            value = Decimal(str(value))
            if not value.is_finite():
                raise ValueError
        elif kind in {'date'}:
            value = date.fromisoformat(value)
        elif kind in {'datetime', 'timestamp'}:
            value = datetime.fromisoformat(value)
        else:
            expected = {'object': dict, 'json': dict, 'array': list, 'list': list,
                        'boolean': bool, 'bool': bool}.get(kind, str)
            if not isinstance(value, expected) or (isinstance(value, str) and not value.strip() and field.get('required')):
                raise ValueError
    except (TypeError, ValueError, InvalidOperation, OverflowError) as exc:
        raise SqlDatasetError(f"抽取字段 {field['attribute']} 不符合类型 {kind}") from exc
    if field.get('enum_values') and value not in field['enum_values']:
        raise SqlDatasetError(f"抽取字段 {field['attribute']} 值不在规则枚举范围")
    return value


def validate_members(normalized, records, outputs, contract, joint):
    return _validated_members(normalized, records, outputs, contract, joint.cardinality,
                              joint.evidence_roles, joint.member_key_fields)


def model_evidence_group(inputs):
    fields = inputs.get('fields') or []
    if len(fields) != 1 or fields[0].get('field') != 'evidence_group':
        raise ValueError('联合抽取缺少唯一的 evidence_group 输入')
    group = json.loads(fields[0]['value'])
    if not isinstance(group, dict) or not isinstance(group.get('records'), list):
        raise ValueError('联合抽取需要可验证的来源 records')
    return group


def model_group_view(group, output_contract):
    restrictions = output_contract.get('evidence_roles') or {}
    if not restrictions:
        return group
    attributes = [field['attribute'] for field in output_contract['member_fields']]
    roles = {record['role'] for record in group['records']}
    citable = {role: [attr for attr in attributes if not restrictions.get(attr) or role in restrictions[attr]]
               for role in sorted(roles)}
    return {**group, 'citable_fields_by_role': citable,
            'records': [record for record in group['records'] if citable[record['role']]],
            'context_only_records': [record for record in group['records'] if not citable[record['role']]]}


def validate_model_group(normalized, group, output_contract):
    fields = {f['attribute']: f for f in output_contract['member_fields']}
    # The model sees attribute names. The materializer later projects them to result-column aliases.
    for _ in _validated_members(normalized, group['records'], {name: name for name in fields}, fields,
                                output_contract['cardinality'], output_contract.get('evidence_roles') or {},
                                output_contract.get('member_key_fields') or []):
        pass


def _validated_members(normalized, records, outputs, contract, cardinality, evidence_roles, member_key_fields):
    members = normalized.get('records')
    count = normalized.get('result_count')
    if not isinstance(members, list) or type(count) is not int or len(members) != count:
        raise SqlDatasetError('抽取结果数量与成员列表不一致')
    if cardinality == 'one' and count > 1:
        raise SqlDatasetError('单结果业务组产生多条结果')
    by_ref = {record['ref']: record for record in records}
    if len(by_ref) != len(records):
        raise SqlDatasetError('来源证据引用冲突')
    allowed = set(outputs.values())
    for member in members:
        if not isinstance(member, dict) or set(member) != {'value', 'evidence'}:
            raise SqlDatasetError('抽取成员缺少值或字段证据')
        values, evidence = member['value'], member['evidence']
        if not isinstance(values, dict) or not isinstance(evidence, dict) or (set(values) | set(evidence)) - allowed:
            raise SqlDatasetError('抽取成员包含未声明的字段')
        result, citations = {}, {}
        for name, attr in outputs.items():
            if attr not in values and not contract[attr].get('required'):
                if evidence.get(attr):
                    raise SqlDatasetError(f'无输出的字段 {attr} 含引文')
                continue
            result[name] = _typed_result(values.get(attr), contract[attr])
            refs = evidence.get(attr, [])
            if result[name] is None and not refs:
                continue
            schema = contract[attr].get('value_schema')
            paths = {''}
            if schema and result[name] is not None:
                from services.extraction_value_contract import value_paths
                paths = set(value_paths(result[name], schema))
            if not isinstance(refs, list) or not refs:
                raise SqlDatasetError(f'抽取字段 {attr} 缺少可回查的证据')
            proofs = {}
            counts = Counter()
            for ref in refs:
                if (not isinstance(ref, dict) or set(ref) - {'path'} != {'ref', 'field', 'quote'}
                    or not all(isinstance(v, str) for v in ref.values())):
                    raise SqlDatasetError('字段证据须声明 ref、field、quote')
                if ('path' in ref or paths) and ref.get('path', '') not in paths:
                    raise SqlDatasetError(f'{attr} 的引文 path 未定位到叶值；应引用的路径示例为 {sorted(paths)[:6]}')
                counts[ref.get('path', '')] += 1
                if counts[ref.get('path', '')] > 32:
                    raise SqlDatasetError(f'{attr} 的单个值超过 32 条引文')
                record = by_ref.get(ref['ref'])
                roles = evidence_roles.get(name)
                if not record:
                    raise SqlDatasetError(f'抽取字段 {attr} 引用了未知 ref，请使用该业务组 input.records 中的 ref')
                if roles and record['role'] not in roles:
                    candidates = [r['ref'] for r in records if r['role'] in roles and ref['field'] in r['values']
                                  and isinstance(r['values'][ref['field']], str) and ref['quote'] in r['values'][ref['field']]]
                    raise SqlDatasetError(f'抽取字段 {attr} 引用了不符合声明的证据角色 {record["role"]}；'
                                          f'允许角色 {roles}，同字段含该原文的可用 ref {candidates[:3]}')
                value = record['values'].get(ref['field']) if record else None
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
                if value is None or not ref['quote'].strip() or ref['quote'] not in text:
                    raise SqlDatasetError(f'字段 {attr} 的引文不能在该组授权来源字段中定位')
                proof = {**{k: v for k, v in record.items() if k != 'values'}, **ref}
                proofs[digest(proof)] = proof
            missing_paths = paths - {proof.get('path', '') for proof in proofs.values()}
            if missing_paths:
                raise SqlDatasetError(f'{attr} 含未提供原文证据的成员或字段；请逐项补充 path {sorted(missing_paths)[:6]}')
            citations[name] = [proofs[k] for k in sorted(proofs)]
            if name in member_key_fields and not any(
                str(result[name]).strip() in proof['quote'] for proof in citations[name]
            ):
                raise SqlDatasetError(f'成员稳定键 {attr} 必须可在字段引文中直接定位')
        if not citations:
            raise SqlDatasetError('无字段证据的成员应返回零条结果')
        yield {**result, FIELD_EVIDENCE: citations}


def joint_source_specs(table, datasource_id, plan, step, joint):
    columns = plan['columns']
    anchor_fields = sorted({ref['field'] for ref in step['input_refs']})
    specs = {'anchor': {'datasource_id': datasource_id, 'table_name': table, 'keys': plan['source_key_fields'],
                        'fields': anchor_fields, 'expected': plan.get('expected_source_rows'),
                        'needed': set(anchor_fields) | set(columns.values()) | set(plan['source_key_fields'])}}
    if joint.group_window:
        specs['anchor']['needed'].add(joint.group_window.field)
    for source in joint.sources:
        specs[source.parent_role]['needed'].update(source.driver_fields)
        needed = set(source.row_key_fields) | set(source.fields) | set(source.match_fields)
        if source.time_window:
            needed.add(source.time_window.field)
        specs[source.role] = {'source': source, 'datasource_id': source.datasource_id, 'table_name': source.table_name,
                              'keys': source.row_key_fields, 'fields': source.fields, 'expected': source.expected_rows,
                              'needed': needed}
    return specs


async def joint_input_limits(db, step):
    from services.ai_runtime.context_budget import ContextBudgetLimits
    from services.llm_service import get_llm_service
    from services.platform_model_runtime import (
        PlatformModelError,
        build_domain_chat_config,
        is_platform_model_mode,
        resolve_verified_domain_id,
    )

    if is_platform_model_mode():
        try:
            domain_id = await resolve_verified_domain_id(db)
            profile = await build_domain_chat_config(domain_id, scene="lightweight")
        except PlatformModelError:
            profile = {}
    else:
        service = get_llm_service(db)
        profile = await service.get_config('lightweight') or await service.get_config('default') or {}
    token_limit = ContextBudgetLimits.from_config(profile.get('config') or {}).hard_input_tokens
    rule_chars = int((step.get('extraction_policy') or {}).get('max_input_chars') or 0)
    return token_limit, min(rule_chars, token_limit * 8) if rule_chars > 0 else token_limit * 8


@asynccontextmanager
async def read_joint_groups(db, project_id, specs, joint, columns, max_chars, *, capture_field_hashes=False, trial_groups=None, prefer_scope=False):
    from services.joint_extraction_staging import stage_joint_groups

    from services.joint_evidence_read import evidence_catalog, evidence_rows

    versions = {}
    async with evidence_catalog(db, project_id, specs) as catalog, aclosing(
        evidence_rows(db, project_id, catalog, specs, joint, versions, trial=trial_groups is not None,
                      prefer_scope=prefer_scope or capture_field_hashes)
    ) as rows:
        async with stage_joint_groups(db, specs, joint, rows, columns, max_chars,
                                      capture_field_hashes=capture_field_hashes, trial_groups=trial_groups) as (groups, coverage):
            for entry in coverage.values():
                entry.update(versions[entry['datasource_id'], entry['table_name']])
            yield groups, coverage


class JointResultPlanError(SqlDatasetError):
    def __init__(self, code, path, message, next_step, **facts):
        super().__init__(message)
        self.detail = {"code": code, "stage": "plan_validation", "path": path, "message": message,
                       "next_step": next_step, "retryable": False, **facts}


def validate_result_keys(plan, joint, key_fields):
    outputs, columns = plan["extraction"]["outputs"], plan["columns"]
    if len(key_fields) != len(set(key_fields)):
        raise SqlDatasetError("结果稳定键不能重复")
    if not set(joint.evidence_roles) <= set(outputs):
        raise SqlDatasetError('字段证据角色必须引用已声明的结果列')
    group_fields = joint.group_fields or plan['source_key_fields']
    if joint.group_keys is not None:
        if any(len(key) != len(group_fields) or any(not str(v).strip() for v in key) for key in joint.group_keys):
            raise SqlDatasetError('group_keys 的每个业务键必须提供所有分组列的非空标量')
        keys = [tuple(key) for key in joint.group_keys]
        if len(set(keys)) != len(keys):
            raise SqlDatasetError('group_keys 含重复业务键')
    if len(set(group_fields)) != len(group_fields) or len(set(joint.member_key_fields)) != len(joint.member_key_fields):
        raise SqlDatasetError('group_fields 和 member_key_fields 各自只能声明一次同名键')
    field_types = {field['attribute']: field['type'] for field in plan['extraction'].get('fields') or []}
    invalid_members = [name for name in joint.member_key_fields if name not in outputs or
                       field_types.get(outputs[name]) in {'array', 'list', 'object', 'json', 'boolean', 'bool'}]
    if invalid_members:
        raise JointResultPlanError('invalid_member_key', 'instance_derivation.joint_extraction.member_key_fields',
            f'成员键 {invalid_members} 必须引用顶层标量结果列。数组内部的字段用于后续展开。',
            '每个商机保留一行并包含数组时，使用 cardinality=one、member_key_fields=[]。从数组建立成员表时，再用 member_field 选择成员业务键。')
    names = [*outputs, *columns]
    collisions = [name for name, count in Counter(n.strip().casefold() for n in names).items() if count > 1]
    if collisions:
        raise JointResultPlanError('duplicate_result_columns', 'instance_derivation.columns',
            f'结果列重复 {collisions}。columns 只投影主表原字段，模型生成的结果列由 extraction.outputs 添加。',
            '从 columns 移除与 extraction.outputs 重复的生成列，保留分组键的投影；确需同名的原表列时为它起不同的结果列名。',
            conflicting_columns=collisions, projected_columns=columns, extraction_outputs=outputs)
    if reserved := [n for n in names if not n.strip() or n.strip().startswith('__') or n.strip().casefold() == 'source_row_id']:
        raise SqlDatasetError(f'结果列 {reserved} 使用了空名或平台保留名，请重命名对应的结果列和键引用')
    if missing := set(group_fields) - set(columns.values()):
        raise JointResultPlanError('unprojected_group_fields', 'instance_derivation.columns',
            f'columns 缺少主表分组字段 {sorted(missing)} 的投影。',
            '在 columns 添加“结果列名 → 主表分组字段”，将结果列名放入 key_fields。', missing_fields=sorted(missing))
    expected = [name for name, field in columns.items() if field in group_fields] + list(joint.member_key_fields)
    if set(key_fields) != set(expected):
        raise JointResultPlanError('invalid_result_key', 'key_fields',
            f'当前 key_fields 为 {key_fields}，该计划对应的结果键为 {expected}。',
            '按 expected_key_fields 修正顶层 key_fields 并重新预检。', expected_key_fields=expected)


async def extract_joint_instances(db, *, project_id, datasource_id, table, plan, key_fields, step, result_rows,
                                  issue_offset=0, prepared_chunk=None, trial_groups=None):
    from services.data_sync_plugin_client import data_sync_plugin_client
    from services.derived_instance_dataset import LINEAGE_FIELD, stable_key

    joint = JointExtraction.model_validate(plan['joint_extraction'])
    rule = plan['extraction']
    outputs, columns = rule['outputs'], plan['columns']
    validate_result_keys(plan, joint, key_fields)
    specs = joint_source_specs(table, datasource_id, plan, step, joint)
    fields = {field['attribute']: field for field in step['output_contract']['fields']
              if field.get('attribute') in outputs.values()}
    output_contract = {
        'contract': 'joint-extraction/v1', 'member_fields': list(fields.values()),
        'cardinality': joint.cardinality, 'instructions': joint.instructions,
        'evidence_roles': {outputs[name]: roles for name, roles in joint.evidence_roles.items()},
        'member_key_fields': [outputs[name] for name in joint.member_key_fields],
        'fields': [{'attribute': 'result_count', 'type': 'integer', 'required': True},
                   {'attribute': 'records', 'type': 'array'}],
    }
    if any(field.get('value_schema') for field in fields.values()):
        output_contract['evidence_format'] = {'path': 'JSON Pointer relative to the output field, one citation per leaf; empty collection uses ""',
                                               'ref': 'source record ref', 'field': 'source column', 'quote': 'exact source substring'}
    grouped_step = {**step, 'input_refs': [{'datasource_id': datasource_id, 'table': table, 'field': 'evidence_group'}],
                    'output_contract': output_contract}
    from services.token_budget import estimate_provider_tokens
    token_limit, max_chars = await joint_input_limits(db, step)
    # Bound the working buffer before tokenization, then check the complete gateway request estimate.
    contract_tokens = estimate_provider_tokens(json.dumps(output_contract, ensure_ascii=False))
    stats = Counter()
    issues = []
    samples, contexts = [], {}
    reviews = {}

    def issue(identity, key, reason):
        if prepared_chunk is not None:
            prepared_chunk.issues[identity] = reason
        index = stats['failed_groups']
        if issue_offset <= index < issue_offset + 50:
            issues.append({'group_id': identity, 'group_key': key, 'reason': reason})
        if identity in reviews:
            reviews[identity]['output_status'] = 'failed'
        stats['failed_groups'] += 1

    async def execute(batch):
        response = await data_sync_plugin_client.validate_llm_structuring_samples({'project_id': project_id, 'samples': batch})
        items = response['results']
        indexed = {item['sample_id']: item for item in items}
        if len(items) != len(batch) or set(indexed) != {sample['sample_id'] for sample in batch}:
            raise SqlDatasetError('联合抽取回执缺失或业务组不一致')
        return indexed

    async def flush():
        if not samples:
            return
        responses = await execute(samples)
        for sample in samples:
            identity = sample['sample_id']
            key, projection, records = contexts[identity]
            response = responses[identity]
            try:
                for attempt in range(2):
                    if response.get('success') is not True:
                        raise SqlDatasetError(response.get('message') or '模型未返回成功回执')
                    try:
                        members = list(validate_members(response.get('normalized_values') or {}, records, outputs, fields, joint))
                        break
                    except SqlDatasetError:
                        if attempt or not response.get('cache_hit'):
                            raise
                        response = (await execute([{**sample, 'force_refresh': True}]))[identity]
                batch_rows = {}
                context_lineage = [{k: v for k, v in record.items() if k != 'values'} for record in records]
                for member in members:
                    row = {**projection, **member}
                    identity_fields = stable_key(row, key_fields)
                    if identity_fields in batch_rows:
                        raise SqlDatasetError('业务组返回重复成员稳定键')
                    row[LINEAGE_FIELD] = context_lineage
                    batch_rows[identity_fields] = row
            except SqlDatasetError as exc:
                issue(identity, key, str(exc))
                continue
            for member_key in sorted(batch_rows):
                result_rows.append(batch_rows[member_key])
            if identity in reviews:
                reviews[identity].update(output_status='extracted' if batch_rows else 'no_result', output_rows=len(batch_rows))
            stats['cached_group_count'] += int(bool(response.get('cache_hit')))
            stats['completed_groups'] += 1
        samples.clear()
        contexts.clear()

    group_reader = (prepared_chunk.open(db, project_id, specs, step) if prepared_chunk is not None
                    else read_joint_groups(db, project_id, specs, joint, columns, max_chars, trial_groups=trial_groups))
    async with group_reader as (groups, coverage):
        async with aclosing(groups):
            async for identity, group_key, projection, records, failure in groups:
                index = stats['group_count']
                stats['group_count'] += 1
                if trial_groups:
                    counts = Counter(record['role'] for record in records)
                    missing = [s.role for s in joint.sources if s.required and not counts[s.role]]
                    sources_complete = all(entry.get('read_complete') for entry in coverage.values())
                    reviews[identity] = dict(group_id=identity, evidence_complete=bool(sources_complete and not failure),
                        role_records={role: counts[role] for role in specs}, missing_required_roles=missing,
                        coverage_status='missing_required_role' if missing and sources_complete else
                        'bounded_sample' if not sources_complete else 'unusable' if failure else 'complete')
                if failure:
                    issue(identity, group_key, failure)
                    continue
                payload = json.dumps({'key': group_key, 'roles': list(specs), 'records': records},
                                     ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                if len(payload) > max_chars or 2 * estimate_provider_tokens(payload) + contract_tokens > token_limit:
                    issue(identity, group_key, '完整证据超过当前模型规则的上下文容量')
                    continue
                contexts[identity] = (group_key, projection, records)
                samples.append({'sample_id': identity, 'datasource_id': datasource_id, 'table_name': table, 'row_index': index,
                                'row': {'source_record_id': identity, 'evidence_group': payload},
                                'entity_key': f"joint_rule_{rule.get('rule_version_id') or digest(rule)[:24]}", 'execution_step': grouped_step})
                if len(samples) == 16:
                    await flush()
            await flush()
    return coverage, {**{k: stats[k] for k in ('group_count', 'completed_groups', 'cached_group_count', 'failed_groups')},
                      **({'group_reviews':list(reviews.values())} if trial_groups else {}),
                      'group_issues': issues,
                      'next_issue_offset': issue_offset + len(issues) if issue_offset + len(issues) < stats['failed_groups'] else None}
