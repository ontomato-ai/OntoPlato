"""Transactional adapter for the native GeWu structural operation (no harness)."""
import hashlib
import hmac
import json
import time
from uuid import uuid4

from sqlalchemy import select

from app.models import (
    ExternalIdentity, OntologyAttribute, OntologyChangeSet, OntologyDomain, OntologyEntity,
    OntologyFieldMapping, OntologyLock, OntologyModelingDraft, OntologyRelationship, Project,
)
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
from app.models.ontology_modeling_scope import OntologyModelingScopeState
from services.generated_identity_attribute_contract import validate_identity_step_params
from app.models.knowledge_v2 import OntologyKnowledgeReference
from app.models.relationship_bridge_declaration import RelationshipBridgeDeclaration
from app.models.relationship_validation_job import RelationshipValidationJob
from app.schemas.field_mapping import mapping_definition_is_inactive
from app.gewu_session import session_key
from services.active_ontology import resolve_active_ontology
from services.gewu_structure import ENDS, KEYS, KINDS, digest, plan_structure, require, text
from services.ontology_governance_dispositions import drop_waiver_tokens, load_dispositions
from services.modeling_operation_feedback import lock_modeling_write
from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard, collect_source_refs
from services.ontology_repository import OntologyRepository

TABLES = dict(domain=OntologyDomain, entity=OntologyEntity, attribute=OntologyAttribute,
              relationship=OntologyRelationship, mapping=OntologyFieldMapping)
PROOF_PREFIX = 'gewu.structure.v1:'


def verify_proof(proof, secret, project, ontology, session, effect, *, prefix=PROOF_PREFIX):
    # Workbench signs the server-computed effect only after claiming a confirmed intent.
    require(type(proof) is str and secret and len(proof) < 3000, '缺少平台确认')
    signature, _, body = proof.partition('.')
    expected = hmac.new(secret, (prefix + body).encode(), hashlib.sha256).hexdigest()
    require(hmac.compare_digest(signature.encode(), expected.encode()), '平台确认无效')
    pid, oid, sid, token, domain, user, run, intent, question, expires = json.loads(body)
    require((pid, oid, sid, token) == (project, ontology, session, effect)
            and all(text(s) for s in (domain, user, run, intent, question))
            and ':' not in domain + user and time.time() < expires <= time.time() + 120, '确认目标不符或已过期')
    return dict(domain=domain, user=user, run=run, intent=intent, question=question)


def columns(row):
    return {c.key: getattr(row, c.key) for c in row.__table__.columns}


async def read_rows(db, model, lock):
    graph, rows = {}, {}
    for kind, cls in TABLES.items():
        query = select(cls).where(cls.ontology_id == model.id).order_by(cls.id).execution_options(populate_existing=True)
        entries = (await db.execute(query.with_for_update() if lock else query)).scalars().all()
        rows[kind] = {r.id: r for r in entries}
        graph[kind] = {}
        for r in entries:
            require(getattr(r, 'project_id', model.project_id) == model.project_id, '跨项目结构引用')
            item = columns(r)
            key = text(item[KEYS.get(kind, 'mapping_key')])
            if kind == 'domain':
                item['parent_key'] = rows[kind][r.parent_domain_id].domain_key if r.parent_domain_id else None
            if kind == 'entity':
                item['domain_key'] = rows['domain'][r.domain_id].domain_key if r.domain_id else None
            if kind == 'attribute':
                item['entity_key'] = rows['entity'][r.entity_id].entity_key
                key = (item['entity_key'], key)
            if kind == 'relationship':
                item[ENDS[0]] = rows['entity'][r.source_entity_id].entity_key
                item[ENDS[1]] = rows['entity'][r.target_entity_id].entity_key
            if kind == 'mapping':
                item['entity_key'] = rows['entity'][r.entity_id].entity_key if r.entity_id else None
                attr = rows['attribute'][r.attribute_id] if r.attribute_id else None
                item['attr_key'] = attr.attr_key if attr else None
                require(not attr or attr.entity_id == r.entity_id, '字段映射归属异常')
                target = (r.raw_payload or {}).get('target') or {}
                require(all(not target.get(k) or target[k] == item['entity_key'] for k in ('class_name', 'entity_key', 'entityKey'))
                        and (not target.get('attribute_name') or target['attribute_name'] == item['attr_key']), '映射目标与实际外键不符')
            require(key not in graph[kind], '工作稿稳定键不唯一')
            graph[kind][key] = item
    return graph, rows


def same_field(mapping, source):
    if not isinstance(source, dict):
        return False
    return (str(source.get('datasource_id')) == str(mapping['datasource_id'])
            and (source.get('table_name') or source.get('table')) == mapping['table_name']
            and (source.get('field_name') or source.get('field')) == mapping['field_name'])


async def guard_dependencies(db, model, before, after, impact, lock):
    async def exists(query):
        return (await db.scalar(query.limit(1))) is not None

    oid = model.id
    require(not await exists(select(OntologyLock.id).where(OntologyLock.ontology_id == oid,
                                                           OntologyLock.unlocked_at.is_(None))), '工作稿存在有效锁')
    require(not await exists(select(OntologyModelingDraft.id).where(OntologyModelingDraft.ontology_id == oid,
                                                                   OntologyModelingDraft.status == 'draft')), '请先处理独立画布草稿')
    changed_keys = set(impact['explicit_deletes'] + impact['rewired'])
    changed_keys.update('attribute:' + src + '.' + attr for src, attr, _ in impact['moved'])
    replacements = impact['identity_replacements']
    changed_keys.update('mapping:' + key for key in [*impact['migrated'], *impact['relabeled'], *replacements])
    if changed_keys:
        dispositions = await load_dispositions(db, project_id=model.project_id)
        _, waived = drop_waiver_tokens(dispositions, dropped_tokens=changed_keys, dropped_token_prefixes=())
        require(not waived, '存在关联治理豁免，请先复核')
        refs = select(OntologyKnowledgeReference).where(OntologyKnowledgeReference.ontology_id == oid)
        for ref in (await db.execute(refs.with_for_update() if lock else refs)).scalars():
            kind = {'object': 'entity', 'relation': 'relationship'}.get(ref.target_type, ref.target_type)
            require((kind + ':' + ref.target_key).casefold() not in {k.casefold() for k in changed_keys},
                    '存在关联知识引用，请先明确迁移')
    # Do not let CASCADE/SET NULL silently change capabilities, validation jobs or history.
    for kind, cls in TABLES.items():
        affected = [v['id'] for k, v in before[kind].items() if v != after[kind].get(k)]
        if not affected:
            continue
        if kind == 'relationship':
            for dependency in (RelationshipBridgeDeclaration, RelationshipValidationJob):
                require(not await exists(select(dependency.id).where(dependency.relationship_id.in_(affected))),
                        '关系存在绑定声明或验证任务。请先读取并评审绑定声明或任务依赖的迁移方案；本次整批保持不变，不自动删除桥接声明或验证历史',
                        category='dependency_migration', targets=tuple(('relationship', k) for k, v in before[kind].items()
                                                                     if v['id'] in affected))
        for table in cls.metadata.tables.values():
            if table in [RelationshipBridgeDeclaration.__table__, RelationshipValidationJob.__table__]:
                continue
            for fk in table.foreign_keys:
                if fk.target_fullname == cls.__tablename__ + '.id':
                    references = select(fk.parent).where(fk.parent.in_(affected))
                    if table in [t.__table__ for t in TABLES.values()]:
                        # All in-draft edges are checked in the stable-key graph. Never cascade outside it.
                        references = references.where(table.c.ontology_id != oid)
                    require(not await exists(references),
                            '存在额外依赖，须另行处理：' + table.name + '。请明确该依赖的迁移或保留方案并重新预览，本次整批不执行')
    if impact['explicit_deletes'] or impact['moved']:
        require(not any(a.get('derivation') or a.get('measure_contract') for a in after['attribute'].values()),
                '派生属性依赖需要专门迁移')
        for e in after['relationship'].values():
            if e.get('relationship_rule') or e.get('relationship_mapping'):
                for entity, attr in before['attribute'].keys() - after['attribute'].keys():
                    require(entity not in [e[f] for f in ENDS], '存量关系规则可能依赖待迁移属性')
    for key in impact['migrated']:
        m = before['mapping'][key]
        attr = before['attribute'][m['entity_key'], m['attr_key']]
        source = OntologyRepository._direct_attribute_source_field(attr['source_field_refs'])
        require(same_field(m, source), '字段映射与属性来源不一致', category='mapping_migration',
                targets=(('attribute', m['entity_key'] + '.' + m['attr_key']),))
        raw = m['raw_payload'] or {}
        semantic = raw.get('semantic_mapping') or {}
        require(same_field(m, raw.get('source')) and (not raw.get('source_fields') or
                (len(raw['source_fields']) == 1 and same_field(m, raw['source_fields'][0]))), '映射来源不明确')
        require(semantic.get('mapping_type', 'direct') == 'direct'
                and not any(semantic.get(k) for k in ('steps', 'expression', 'lookup', 'pattern', 'fields', 'json_path'))
                and not mapping_definition_is_inactive(m) and not raw.get('semantic_extraction_profile'),
                '非活动或复杂映射不能按直接映射迁移。请逐条提供来源、转换步骤、目标字段和样例验证结果，并评审专用迁移方案；当前入口保留原映射并拒绝整批执行',
                category='mapping_migration', targets=(('attribute', m['entity_key'] + '.' + m['attr_key']),))
    # Bind the actual scope, not a caller-provided hash. This path must not initialize scope state.
    if lock:
        await db.execute(select(OntologyModelingScopeState.project_id).where(
            OntologyModelingScopeState.project_id == model.project_id).with_for_update())
    refs = collect_source_refs([*before['entity'].values(), *before['attribute'].values(), *before['mapping'].values()])
    scope = await OntologyModelingScopeGuard(db).validate_refs(project_id=model.project_id, refs=refs, read_only=True)
    require(not scope.stale_rules, '建模范围存在失效规则')
    rules = select(OntologyMappingRuleVersion).where(OntologyMappingRuleVersion.ontology_id == oid).order_by(OntologyMappingRuleVersion.id)
    versions = (await db.execute(rules.with_for_update() if lock else rules)).scalars().all()
    require(all(v.project_id == model.project_id and v.status in ('ready', 'retired')
                and not v.ontology_revision_id and not v.published_at
                for v in versions if v.mapping_definition_id in replacements), '不能退役已固化或发布的身份规则')
    stamps = [digest(columns(r)) for r in versions]
    latest = {v.mapping_definition_id: v for v in sorted(versions, key=lambda v: v.version_no)}
    for key in set(impact['migrated']) | replacements.keys() | set(replacements.values()):
        row = before['mapping'][key]
        if key not in latest and row['mapping_type'] == 'direct':
            continue
        version = latest.get(key)
        require(version and version.project_id == model.project_id and version.status == 'ready', '缺少可迁移的工作稿规则')
        ir = (version.ir_snapshot or {}).get('mapping_ir') or {}
        target = ir.get('target_ref') or {}
        require(ir.get('status') == 'ready' and ir.get('mapping_type') == row['mapping_type']
                and target.get('entity_key') == row['entity_key'] and target.get('attribute_key') == row['attr_key']
                and not ir.get('conditions'), '原规则存在条件或目标不一致')
        steps = ir.get('execution_plan') or []
        if row['mapping_type'] == 'direct':
            sources = ir.get('source_refs') or []
            require(not steps and len(sources) == 1 and same_field(row, sources[0]), '原执行规则并非直接映射')
        else:
            require(len(steps) == 1 and steps[0].get('type') == 'identity', '系统身份规则不唯一')
            params = validate_identity_step_params(steps[0].get('params'))
            require(params['identity_rule'] == row['raw_payload']['identity_rule'] and params['entity_key'] == row['entity_key'],
                    '身份映射与已编译规则不一致')
    return scope.scope_hash, scope.revision, stamps


def check_saved(expected, saved):
    for kind in KINDS:
        require(expected[kind].keys() == saved[kind].keys(), f'{kind} 回读键不一致')
        ignored = {'updated_at', 'entity_count_cache', 'domain_id', 'entity_id', 'source_entity_id', 'target_entity_id'}
        for key, desired in expected[kind].items():
            actual = saved[kind][key]
            require(all(actual.get(k) == v for k, v in desired.items() if k not in ignored), f'{key} 回读不一致')


async def compile_moves(db, repo, scope, keys, actor):
    if not keys:
        return
    from app.services.ontology_mapping_service import ontology_mapping_service

    async def definitions():
        current = await repo.list_field_mappings(**scope, prepare_legacy=False)
        return [item for item in current['mapping_definitions'] if item['id'] in keys]

    selected = await definitions()
    require(len(selected) == len(keys), '迁移映射不完整')
    result = await ontology_mapping_service.compile_selected_rule_canvases(
        db, **scope, definitions=selected, updated_by=str(actor), commit_at_end=False)
    require(not result.get('rejected_items') and {i['mapping_definition_id'] for i in result['generated_items']} == set(keys),
            '迁移后映射未全部重新编译')
    compiled = await repo.list_field_mappings(**scope, prepare_legacy=False, include_effective_ir=True)
    verified = set()
    for definition in compiled['mapping_definitions']:
        if definition['id'] not in keys:
            continue
        ir = definition.get('_mapping_ir') or {}
        target = ir.get('target_ref') or {}
        require(definition.get('has_executable_rule') and target.get('entity_key') == definition['target']['class_name']
                and target.get('attribute_key') == definition['target']['attribute_name'], '迁移映射不可执行或仍指向原对象')
        verified.add(definition['id'])
    require(verified == set(keys), '迁移映射回读缺失')


async def persist(db, model, rows, graph, impact, actor):
    scope = dict(project_id=model.project_id, ontology_id=model.id)
    repo = OntologyRepository(db)
    ids = {}
    replacements = impact['identity_replacements']
    for kind, cls in TABLES.items():
        ids[kind] = {}
        for key, item in graph[kind].items():
            record = rows[kind].get(item.get('id'))
            if record is None:
                record = cls(ontology_id=model.id)
                if kind == 'entity':
                    record.platform_identity_uid = 'objtype_' + uuid4().hex
                if kind != 'attribute':
                    record.project_id = model.project_id
                db.add(record)
            for field, value in item.items():
                if field in cls.__table__.columns and getattr(record, field) != value:
                    setattr(record, field, value)
            if kind == 'entity':
                record.domain_id = ids['domain'][item['domain_key']].id if item.get('domain_key') else None
            elif kind == 'attribute':
                record.entity_id = ids['entity'][item['entity_key']].id
            elif kind == 'relationship':
                record.source_entity_id, record.target_entity_id = [ids['entity'][item[f]].id for f in ENDS]
            elif kind == 'mapping' and key in replacements:
                record.entity_id = ids['entity'][item['entity_key']].id
                raw = record.raw_payload
                retained = graph['mapping'][replacements[key]]['raw_payload']
                record.raw_payload = item['raw_payload'] = dict(raw, target=dict(retained['target']))
            elif kind == 'mapping' and key in impact['migrated']:
                dest = ids['entity'][item['entity_key']]
                record.entity_id = dest.id
                raw = record.raw_payload or {}
                target = dict(raw.get('target') or {}, class_name=dest.entity_key, entity_key=dest.entity_key,
                              class_alias=dest.name_zh, attribute_name=item['attr_key'])
                if 'entityKey' in target:
                    target['entityKey'] = dest.entity_key
                target['domain_name'] = ids['domain'][graph['entity'][dest.entity_key]['domain_key']].name_zh if dest.domain_id else None
                semantic = dict(raw.get('semantic_mapping') or {})
                require(semantic.get('mapping_type', 'direct') == 'direct', '不支持隐式转换映射')
                semantic['mapping_type'] = 'direct'
                record.raw_payload = item['raw_payload'] = dict(raw, target=target, semantic_mapping=semantic)
            ids[kind][key] = record
        await db.flush()
    if replacements:
        # Use the same scoped retirement as generated identity upgrades. Only duplicate system
        # writers retire, never business mappings. The retained writer and history must remain.
        attrs = {ids['mapping'][key].attribute_id for key in replacements.values()}
        count = await repo._ensure_identity_field_mappings(**scope, attribute_ids=attrs)
        require(count == len(replacements), '系统身份合并范围不符')
        for key, replacement in replacements.items():
            row = ids['mapping'][key]
            raw = row.raw_payload
            require(row.status == 'ignored' and (raw.get('identity_retirement') or {}).get('replacement_mapping_key') == replacement
                    and not mapping_definition_is_inactive(ids['mapping'][replacement]), '系统身份未完成去重')
            desired = graph['mapping'][key]
            desired['status'] = 'ignored'
            desired['raw_payload'] = dict(desired['raw_payload'], identity_retirement=raw['identity_retirement'])
        versions = (await db.scalars(select(OntologyMappingRuleVersion).where(
            OntologyMappingRuleVersion.ontology_id == model.id,
            OntologyMappingRuleVersion.mapping_definition_id.in_(list(replacements))))).all()
        require({v.mapping_definition_id for v in versions} == replacements.keys()
                and all(v.status == 'retired' for v in versions), '系统身份历史核对失败')
    for kind in ('relationship', 'attribute', 'entity', 'domain'):
        keep = {record.id for record in ids[kind].values()}
        for pk in rows[kind].keys() - keep:
            await db.delete(rows[kind][pk])
        await db.flush()
    await compile_moves(db, repo, scope, impact['migrated'], actor)
    await repo.refresh_domain_counts(**scope)
    await repo._touch_model(**scope)
    await db.flush()
    saved, _ = await read_rows(db, model, True)
    check_saved(graph, saved)
    return {k: len(saved[k]) for k in KINDS}


async def structure_change(db, *, project, ontology, actor, session, operations, authorize,
                           expected=None, proof=None, secret=None):
    execute = expected is not None
    await authorize()
    if execute:
        await lock_modeling_write(db, project, ontology)
    current = await db.get(Project, project, populate_existing=True)
    model = await resolve_active_ontology(db, project)
    require(current and model and model.id == ontology and
            str((current.config or {}).get('active_ontology_id') or ontology) == str(ontology), '当前工作稿已变化')
    await db.refresh(model)
    require(model.project_id == project and model.status == 'draft', '仅可调整当前工作稿')
    if execute:
        await authorize()
    domain = str((current.config or {}).get('platform_domain_id') or '')
    require(domain, '缺少平台域绑定')
    identity = select(ExternalIdentity.external_user_id).where(
        ExternalIdentity.provider == 'ontoplato', ExternalIdentity.local_user_id == actor,
        ExternalIdentity.external_user_id.startswith(domain + ':', autoescape=True))
    subjects = (await db.scalars(identity.with_for_update() if execute else identity)).all()
    require(len(subjects) == 1, '无法确认唯一平台身份')
    subject = subjects[0]
    require(subject and subject.startswith(domain + ':'), '平台身份不匹配')
    if execute:
        approval = verify_proof(proof, secret, project, ontology, session, expected)
        require(approval['domain'] == domain and subject == domain + ':' + approval['user'], '确认人或域不一致')
        used = await db.scalar(select(OntologyChangeSet.id).where(
            OntologyChangeSet.project_id == project, OntologyChangeSet.change_type == 'gewu_structure',
            OntologyChangeSet.change_payload['intent'].as_string() == approval['intent']))
        require(not used, '该确认已执行，请回读，勿重发')
    before, rows = await read_rows(db, model, execute)
    graph, impact = plan_structure(before, operations)
    deps = await guard_dependencies(db, model, before, graph, impact, execute)
    effect = digest(['gewu-structure-v1', project, domain, subject, actor, session, columns(model),
                     [list(before[k].values()) for k in KINDS], deps, operations, impact])
    receipt = dict(action='apply_operations', project_id=project, ontology_id=ontology,
                   version=model.version, effect=effect, impact=impact)
    if not execute:
        return dict(receipt, outcome='previewed')
    require(expected == effect, '工作稿、计划或影响已变化，请重新预览并确认')
    verify_proof(proof, secret, project, ontology, session, expected)
    counts = await persist(db, model, rows, graph, impact, actor)
    require(counts == impact['after'], '工作稿回读与预览不一致')
    audit = await OntologyRepository(db).create_change_set(
        project_id=project, ontology_id=ontology, change_type='gewu_structure', summary='工作稿局部结构调整',
        change_payload=dict(**approval, effect=effect, impact=impact, operations=operations, session=session),
        created_by=actor, conversation_id=session_key(actor, session), agent_run_id=approval['run'])
    return dict(receipt, success=True, outcome='applied', readback=counts, change_set_id=audit['change_set_id'],
                refresh_events=['refresh_ontology', 'refresh_mapping'])
