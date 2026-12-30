"""Synthetic draft only. No service, credentials, assets or persistent DB required."""
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.schema import CreateTable

from app import models as m
from app.api.ontology import core
from app.exceptions import BadRequestException, ForbiddenException
from app.models import mapping_rule_canvas as rules
from app.models.ontology_modeling_scope import OntologyModelingScopeRule, OntologyModelingScopeState
from services import gewu_structure_store as store
from services.ontology_repository import OntologyRepository


KEPT = dict(member='会员', shop='门店', sale='零售订单', grant_log='优惠券发放记录', supplier='供应商',
            purchase_line='采购明细', product='商品', shipment='配送', region='区域', untouched='无关对象')
MERGES = dict(channel=('渠道店铺', 'shop'), location=('收货地点', 'shipment'), account=('会员账户', 'member'),
              coupon=('优惠券', 'grant_log'), purchase=('采购单', 'purchase_line'),
              agreement=('采购合同', 'supplier'), acceptance=('到货验收单', 'purchase_line'))
DEFINITION = dict(version='object-relationship/v1', realization='deferred', match={})
SCOPE = dict(project_id=7, ontology_id=9)


def plan():
    changes = []
    for key, (_, dest) in MERGES.items():
        changes.extend([dict(op='move_attribute', entity_key=key, attr_key=key + '_ref', to_entity_key=dest,
                             mapping_keys=['map_' + key]), dict(op='delete_entity', entity_key=key, merge_into=dest)])
    for key, src, dst, zh, en in [('places', 'member', 'sale', '下单', 'places'),
                                  ('registers', 'member', 'shop', '登记于', 'registers'),
                                  ('grants', 'grant_log', 'member', '发给', 'grants'),
                                  ('accepts', 'supplier', 'purchase_line', '承接', 'accepts')]:
        changes.append(dict(op='update_relationship', relationship_key=key, source_entity_key=src,
                            target_entity_key=dst, predicate_zh=zh, predicate_en=en, relationship_definition=DEFINITION))
    changes.extend(dict(op='delete_relationship', relationship_key=f'old_{i}') for i in range(8))
    for src, dst, zh, en in [('sale', 'product', '包含', 'includes'), ('shop', 'region', '位于', 'resides'),
                            ('shipment', 'sale', '运送', 'delivers'), ('purchase_line', 'product', '订购', 'orders')]:
        changes.append(dict(op='add_relationship', relationship_key=en, source_entity_key=src, target_entity_key=dst,
                            predicate_zh=zh, predicate_en=en, cardinality='many_to_one', relationship_definition=DEFINITION))
    return changes


class StructureTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = self.engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        engine.dialect.type_compiler_instance.visit_JSONB = engine.dialect.type_compiler_instance.visit_JSON
        tables = {t.__table__ for t in (*store.TABLES.values(), m.Project, m.OntologyModel, m.ExternalIdentity,
                  m.ProjectMember, m.OntologyLock, m.OntologyModelingDraft, m.OntologyChangeSet, m.OntologyModelingReport, m.OntologyVersion, m.DataSource, m.TableSchema, m.OntologyGraphLayout,
                  store.OntologyKnowledgeReference,
                  OntologyModelingScopeRule, OntologyModelingScopeState, m.GovernanceQualityFinding, m.OntologyQualityFinding,
                  rules.OntologyMappingRuleVersion, rules.OntologyMappingRuleNode, rules.OntologyMappingRuleEdge,
                  rules.OntologyMappingRuleValidationRun, rules.OntologyMappingRuleValidationResult)}
        tables.update(t for t in m.Project.metadata.tables.values() if any(
            fk.target_fullname in {c.__tablename__ + '.id' for c in store.TABLES.values()} for fk in t.foreign_keys))
        async with engine.begin() as conn:
            driver = (await conn.get_raw_connection()).driver_connection
            await driver.create_function('jsonb_typeof', 1, lambda raw: 'array' if isinstance(json.loads(raw), list) else 'object')
            await driver.create_function('jsonb_array_length', 1, lambda raw: len(json.loads(raw)))
            for table in tables:
                await conn.exec_driver_sql(str(CreateTable(table).compile(dialect=engine.dialect)).replace('::jsonb', ''))
        db = self.db = AsyncSession(engine, expire_on_commit=False, autoflush=False)
        self.addAsyncCleanup(db.close)
        self.user = SimpleNamespace(id=4, is_superuser=False)
        self.enterContext(patch.object(core, 'verify_project_access', AsyncMock()))
        self.grant = self.enterContext(patch('app.api.ontology._common._has_project_permission', AsyncMock(return_value=True)))
        self.enterContext(patch('app.api.platform_bridge._secret', return_value=b'fixture'))
        db.add_all([m.Project(id=7, name='fixture', work_dir='.', config={'active_ontology_id': 9, 'platform_domain_id': 'd'}),
                    m.ProjectMember(project_id=7, user_id=4),
                    m.ExternalIdentity(provider='ontoplato', local_user_id=4, external_user_id='d:u'),
                    m.OntologyModel(id=9, project_id=7, namespace='fixture', model_json={'classes': []}),
                    m.OntologyDomain(**SCOPE, id=1, domain_key='retail', name_zh='零售', entity_count_cache=17),
                    m.DataSource(id=12, project_id=7, name='fixture', type='postgresql', config={}, status='connected'),
                    m.TableSchema(data_source_id=12, table_name='facts', primary_key=['id'],
                                  columns=[dict(name='id', type='integer', primary_key=True)] +
                                          [dict(name=k + '_ref', type='varchar') for k in MERGES])])
        entities = {**KEPT, **{key: pair[0] for key, pair in MERGES.items()}}
        ids = {key: i for i, key in enumerate(entities, 1)}
        for k, v in entities.items():
            db.add(m.OntologyEntity(**SCOPE, id=ids[k], entity_key=k, name_en=k, name_zh=v, domain_id=1,
                   platform_identity_uid='objtype_' + format(ids[k], '032x'),
                   source_refs=[dict(table_name='facts', datasource_id=12, identity_rule=dict(
                       rule_type='single_table', primary_source_table='facts', source_key_fields=['id'], datasource_id=12))]))
            field = k + '_ref'
            ref = dict(table_name='facts', field_name=field, datasource_id=12)
            db.add(m.OntologyAttribute(ontology_id=9, entity_id=ids[k], id=ids[k], attr_key=field, name_en=field,
                                       name_zh=v + '编号', data_type='varchar', source_field_refs=ref if k in MERGES else {}))
            if k in MERGES:
                db.add(m.OntologyFieldMapping(**SCOPE, **ref, entity_id=ids[k], attribute_id=ids[k], mapping_key='map_' + k,
                       status='mapped', raw_payload={'source': ref, 'target': dict(class_name=k, attribute_name=field)}))
        links = [('places', 'account', 'sale'), ('registers', 'member', 'channel'), ('grants', 'coupon', 'account'),
                 ('accepts', 'supplier', 'purchase'), ('kept', 'shop', 'product'), ('kept_two', 'shop', 'sale')]
        links.extend((f'old_{i}', k, 'product') for i, k in enumerate([*MERGES, 'channel']))
        for i, (key, left, right) in enumerate(links):
            db.add(m.OntologyRelationship(**SCOPE, relationship_key=key, source_entity_id=ids[left], target_entity_id=ids[right],
                                          predicate_zh='关联' + str(i), predicate_en='relates', relationship_definition=DEFINITION))
        await db.commit()

    async def graph(self):
        data, _ = await store.read_rows(self.db, await self.db.get(m.OntologyModel, 9), False)
        return data

    async def preview(self, changes):
        req = core.StructurePreview(session_id='s', operations=changes)
        return (await core.structure_impact(9, 7, req, self.user, self.db)).data

    async def assert_blocked(self, changes, category=None):
        before = await self.graph()
        result = await self.preview(changes)
        self.assertEqual(result['outcome'], 'blocked')
        self.assertTrue(result['zero_writes'])
        self.assertNotIn('effect', result)
        self.assertIn(result['blocker']['category'], {'invalid_plan', 'identity_mismatch', 'physical_relationship',
                                                     'mapping_migration', 'dependency_migration'})
        if category:
            self.assertEqual(result['blocker']['category'], category)
        self.assertEqual(before, await self.graph())
        self.assertEqual(await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)), 0)
        return result

    def proof(self, effect, user='u', domain='d', expires=60):
        body = json.dumps([7, 9, 's', effect, domain, user, 'r', 'i', 'q', int(time.time()) + expires], separators=(',', ':'))
        return hmac.new(b'fixture', ('gewu.structure.v1:' + body).encode(), hashlib.sha256).hexdigest() + '.' + body

    async def apply(self, changes, effect, proof=None):
        req = core.OntologyWrite(action='apply_operations', payload=dict(operations=changes, expected_effect=effect),
                                 session_id='s', approval=self.proof(effect) if proof is None else proof)
        return (await core.write_ontology(9, 7, req, self.user, self.db)).data

    async def snapshot(self):
        return await OntologyRepository(self.db).export_snapshot(**SCOPE, prepare_legacy=False,
            validate_relationships=False, include_modeling_report=False)

    async def generated_plan(self):
        from services.ontology_identity_compatibility import prepare_platform_identity
        repo = OntologyRepository(self.db)
        for entity in (await self.db.scalars(select(m.OntologyEntity))).all():
            ref = entity.source_refs[0]
            rule = prepare_platform_identity(ref['identity_rule'], entity.platform_identity_uid)
            entity.source_refs = [dict(ref, identity_rule=rule)]
            await repo.ensure_identity_attribute(ontology_id=9, entity=entity, identity_rule=rule)
        await self.db.flush()
        await repo._ensure_identity_field_mappings(**SCOPE, entity_keys=list(KEPT) + list(MERGES))
        await store.compile_moves(self.db, repo, SCOPE, ['map_' + k for k in MERGES], self.user.id)
        await self.db.commit()
        changes = plan()
        for item in changes:
            if item['op'] == 'delete_entity':
                item['identity_merge'] = dict(attr_key='id', keep_attr_key='id',
                    mapping_key='identity_' + item['entity_key'] + '_id_rid',
                    keep_mapping_key='identity_' + item['merge_into'] + '_id_rid')
        return changes

    async def test_generated_identities(self):
        changes = await self.generated_plan()
        original = await self.graph()
        await self.assert_blocked(plan())
        invalid = dict(changes[1], identity_merge=dict(changes[1]['identity_merge'], keep_mapping_key='identity_sale_id_rid'))
        await self.assert_blocked([changes[0], invalid, *changes[2:]])
        preview = await self.preview(changes)
        self.assertEqual(original, await self.graph())
        self.assertEqual(len(preview['impact']['identity_replacements']), len(MERGES))
        result = await self.apply(changes, preview['effect'])
        final = await self.graph()
        self.assertEqual(result['readback'], dict(entity=len(KEPT), attribute=len(KEPT) + len(original['entity']),
            relationship=len(original['relationship']) + preview['impact']['net']['relationship'], domain=1,
            mapping=len(original['mapping'])))
        self.assertEqual(set(original['mapping']), set(final['mapping']))
        for old, retained in preview['impact']['identity_replacements'].items():
            row = final['mapping'][old]
            self.assertEqual(row['status'], 'ignored')
            self.assertEqual(row['raw_payload']['identity_retirement']['replacement_mapping_key'], retained)
            self.assertEqual(row['raw_payload']['source_fields'], original['mapping'][old]['raw_payload']['source_fields'])
            self.assertEqual(row['attribute_id'], final['mapping'][retained]['attribute_id'])
            self.assertEqual(final['mapping'][retained], original['mapping'][retained])
        self.assertTrue(all((m['entity_key'], m['attr_key']) in final['attribute'] for m in final['mapping'].values()))
        definitions = (await OntologyRepository(self.db).list_field_mappings(**SCOPE, prepare_legacy=False,
                       include_effective_ir=True))['mapping_definitions']
        active = [d for d in definitions if d.get('has_executable_rule') and not store.mapping_definition_is_inactive(d)]
        self.assertEqual(len(active), len(KEPT) + len(MERGES))
        for entity in KEPT:
            self.assertEqual(sum(d['target']['class_name'] == entity and d['target']['attribute_name'] == 'id'
                                 for d in active), 1)
        self.assertEqual(len((await self.snapshot())['classes']), len(KEPT))

    async def test_rollback_after_compilation(self):
        changes = await self.generated_plan()
        before = await self.graph()
        rules_before = await self.rule_versions()
        preview = await self.preview(changes)
        async def fail_audit(repo, **_):
            self.assertEqual(len((await self.graph())['entity']), len(KEPT))
            self.assertGreater(len(await self.rule_versions()), len(rules_before))
            raise ValueError('audit unavailable')
        with patch.object(OntologyRepository, 'create_change_set', fail_audit), self.assertRaises(BadRequestException):
            await self.apply(changes, preview['effect'])
        self.assertEqual(before, await self.graph())
        self.assertEqual(rules_before, await self.rule_versions())
        self.assertEqual(await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)), 0)

    async def rule_versions(self):
        return {v.id: store.columns(v) for v in (await self.db.scalars(select(rules.OntologyMappingRuleVersion))).all()}

    async def test_source_mismatch(self):
        row = await self.db.scalar(select(m.OntologyFieldMapping).where(m.OntologyFieldMapping.mapping_key == 'map_channel'))
        row.raw_payload = dict(row.raw_payload, source=dict(row.raw_payload['source'], field_name='id'))
        await self.db.commit()
        await self.assert_blocked(plan())
        entity = await self.db.scalar(select(m.OntologyEntity).where(m.OntologyEntity.entity_key == 'shop'))
        entity.source_refs = []
        await self.db.commit()
        await self.assert_blocked(plan())

    async def test_preview_blockers_are_structured_and_contain_only_authorized_stable_keys(self):
        entity = await self.db.scalar(select(m.OntologyEntity).where(m.OntologyEntity.entity_key == 'channel'))
        entity.source_datasource_ids = [999]
        await self.db.commit()
        blocked = await self.assert_blocked([dict(op='delete_entity',entity_key='channel',merge_into='shop')],
                                            'identity_mismatch')
        self.assertEqual(blocked['blocker']['targets'],
                         [dict(kind='entity',key='channel'),dict(kind='entity',key='shop')])
        self.assertNotIn('999', json.dumps(blocked))
        edge = await self.db.scalar(select(m.OntologyRelationship).where(m.OntologyRelationship.relationship_key == 'places'))
        edge.relationship_definition = dict(DEFINITION,realization='materialize')
        await self.db.commit()
        blocked = await self.assert_blocked([dict(op='delete_relationship',relationship_key='places')],
                                            'physical_relationship')
        self.assertEqual(blocked['blocker']['targets'], [dict(kind='relationship',key='places')])
        with patch.object(store, 'plan_structure', side_effect=ValueError('PRIVATE_ERROR_BODY execute shell')):
            blocked = await self.assert_blocked([dict(op='delete_relationship',relationship_key='places')], 'invalid_plan')
        self.assertNotIn('PRIVATE_ERROR_BODY', json.dumps(blocked))

    async def test_compression(self):
        # Simulate an already modeled draft with executable direct rules, not just bare mapping rows.
        keys = ['map_' + k for k in MERGES]
        await store.compile_moves(self.db, OntologyRepository(self.db), SCOPE, keys, self.user.id)
        await self.db.commit()
        original = await self.graph()
        changes = plan()
        preview = await self.preview(changes)
        self.assertEqual(original, await self.graph())
        self.assertEqual(len(preview['impact']['cascade_already_explicit']), sum(
            item['op'] == 'delete_relationship' for item in changes))
        result = await self.apply(changes, preview['effect'])
        final = await self.graph()
        self.assertEqual(result['readback'], {k: len(v) for k, v in final.items()})
        self.assertEqual(len(final['entity']), len(KEPT))
        versions = (await self.db.scalars(select(rules.OntologyMappingRuleVersion))).all()
        self.assertEqual(len(versions), 2 * len(MERGES))
        for version in versions:
            src = version.mapping_definition_id.removeprefix('map_')
            target = version.ir_snapshot['mapping_ir']['target_ref']
            self.assertEqual(target['entity_key'], src if version.version_no == 1 else MERGES[src][1])
        snapshot = await self.snapshot()
        self.assertEqual(len(snapshot['classes']), len(KEPT))
        self.assertEqual(len(snapshot['relationships']), len(final['relationship']))
        self.assertEqual(len(final['relationship']), len(original['relationship']) + preview['impact']['net']['relationship'])
        self.assertEqual(original['entity']['untouched'], final['entity']['untouched'])
        self.assertEqual(original['relationship']['kept'], final['relationship']['kept'])
        for key, (_, target) in MERGES.items():
            self.assertEqual(final['mapping']['map_' + key]['entity_key'], target)
            self.assertEqual(original['attribute'][key, key + '_ref']['source_field_refs'],
                             final['attribute'][target, key + '_ref']['source_field_refs'])
            self.assertEqual(original['entity'][target]['source_refs'], final['entity'][target]['source_refs'])
            self.assertEqual(original['entity'][target]['platform_identity_uid'], final['entity'][target]['platform_identity_uid'])
        for op in changes:
            if op['op'] == 'update_relationship':
                for field in store.ENDS:
                    self.assertEqual(final['relationship'][op['relationship_key']][field], op[field])
        with self.assertRaises(BadRequestException):
            await self.apply(changes, preview['effect'])
        self.assertEqual(await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)), 1)

    async def test_rollback(self):
        changes = plan()
        before = await self.graph()
        preview = await self.preview(changes)
        async def fail_after_flush(*args):
            self.assertEqual(len((await self.graph())['entity']), len(KEPT))
            raise ValueError('compile rejected')
        with patch.object(store, 'compile_moves', fail_after_flush), self.assertRaises(BadRequestException):
            await self.apply(changes, preview['effect'])
        self.assertEqual(before, await self.graph())
        self.assertEqual(await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)), 0)

    async def test_change_after_preview(self):
        changes = plan()
        effect = (await self.preview(changes))['effect']
        entity = await self.db.get(m.OntologyEntity, 1)
        entity.description = 'independent change'
        await self.db.commit()
        current = await self.graph()
        with self.assertRaises(BadRequestException):
            await self.apply(changes, effect)
        self.assertEqual(current, await self.graph())
        self.assertNotEqual(effect, (await self.preview(changes))['effect'])

    async def test_authorization(self):
        changes = plan()
        original = await self.graph()
        effect = (await self.preview(changes))['effect']
        for proof in ['', 'confirmed', self.proof(effect, user='other'), self.proof(effect, domain='other'),
                      self.proof(effect, expires=-1), self.proof('changed')]:
            with self.assertRaises(BadRequestException):
                await self.apply(changes, effect, proof)
        with self.assertRaises(BadRequestException):
            await self.apply(list(reversed(changes)), effect)
        self.grant.return_value = False
        with self.assertRaises(ForbiddenException):
            await self.apply(changes, effect)
        self.grant.return_value = True
        self.db.add(m.OntologyLock(**SCOPE, target_type='attribute', target_key='channel.channel_ref'))
        await self.db.commit()
        with self.assertRaises(BadRequestException):
            await self.apply(changes, effect)
        self.assertEqual(original, await self.graph())
        self.assertEqual(await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)), 0)

    async def test_lost_authorization_after_lock_and_invalid_active_pointer(self):
        changes = plan()
        original = await self.graph()
        effect = (await self.preview(changes))['effect']
        self.grant.side_effect = [True, True, False]
        with self.assertRaises(ForbiddenException):
            await self.apply(changes, effect)
        self.grant.side_effect = None
        project = await self.db.get(m.Project, 7)
        project.config = dict(project.config, active_ontology_id=12345)
        await self.db.commit()
        with self.assertRaises(BadRequestException):
            await self.apply(changes, effect)
        self.assertEqual(original, await self.graph())
        self.assertEqual(await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)), 0)

    async def test_refuse_implicit_changes(self):
        original = await self.graph()
        for changes in [plan()[1:], [dict(plan()[0], mapping_keys=[]), *plan()[1:]],
                        [dict(plan()[0], deleted=True), *plan()[1:]], plan()[:-5] + plan()[-4:],
                        [dict(op='delete_attribute', entity_key='channel', attr_key='channel_ref')],
                        [dict(op='cleanup_ontology_artifacts')], [dict(op='delete_entity', entity_key='渠道店铺')],
                        [dict(op='delete_domain', domain_key='retail')],
                        [dict(op='delete_entity', entity_key=k, merge_into='member') for k in original['entity']],
                        [dict(op='update_relationship', relationship_key='places', relationship_definition=dict(
                            DEFINITION, match=dict(kind='attribute_match', conditions=[dict(operator='eq',
                            source_attribute='missing', target_attribute='sale_ref')])))]]:
            await self.assert_blocked(changes)
        self.assertEqual(original, await self.graph())

    async def test_mixed_edits(self):
        self.db.add(m.OntologyDomain(**SCOPE, id=2, name_zh='空域', domain_key='empty'))
        self.db.add(m.OntologyDomain(**SCOPE, id=3, name_zh='示例域', domain_key='empty_two'))
        await self.db.commit()
        changes = [dict(op='add_domain', domain_key='new', name_zh='新域'),
                   dict(op='add_entity', entity_key='extra', domain_key='new', name_zh='其他'),
                   dict(op='add_attribute', entity_key='extra', attr_key='title', name_zh='名称', data_type='string'),
                   dict(op='rename_entity', entity_key='sale', name_zh='订单'),
                   dict(op='update_entity', entity_key='channel', name_zh='渠道', description='渠道说明'),
                   dict(op='update_attribute', entity_key='channel', attr_key='channel_ref', name_zh='渠道标识'),
                   dict(op='update_domain', domain_key='empty_two', description='测试说明'),
                   dict(op='rename_attribute', entity_key='sale', attr_key='sale_ref', name_zh='订单号'),
                   dict(op='rename_relationship', relationship_key='kept', predicate_zh='提供'),
                   dict(op='rename_domain', domain_key='retail', name_zh='线下'),
                   dict(op='move_entity_to_domain', entity_key='sale', domain_key='new'),
                   dict(op='delete_domain', domain_key='empty'),
                   dict(op='delete_attribute', entity_key='shipment', attr_key='shipment_ref')]
        effect = (await self.preview(changes))['effect']
        await self.apply(changes, effect)
        final = await self.graph()
        self.assertEqual(final['entity']['sale']['domain_key'], 'new')
        self.assertEqual(final['entity']['sale']['name_zh'], '订单')
        self.assertEqual(final['attribute']['sale', 'sale_ref']['name_zh'], '订单号')
        self.assertNotIn(('shipment', 'shipment_ref'), final['attribute'])
        self.assertIn(('extra', 'title'), final['attribute'])
        self.assertNotIn('empty', final['domain'])
        self.assertEqual(final['relationship']['kept']['predicate_zh'], '提供')
        self.assertEqual(final['domain']['retail']['name_zh'], '线下')
        self.assertEqual(final['domain']['empty_two']['description'], '测试说明')
        target = final['mapping']['map_channel']['raw_payload']['target']
        self.assertEqual([target[k] for k in ('class_alias', 'attribute_alias', 'domain_name')], ['渠道', '渠道标识', '线下'])


async def serve_fixture():
    """In-process DataGov transport for the optional Vitest cross-language contract test."""
    import sys
    from fastapi.encoders import jsonable_encoder
    case = StructureTest('test_compression')
    await case.asyncSetUp()
    try:
        for line in sys.stdin:
            path, body = json.loads(line)
            if path == 'plan':
                value = await case.generated_plan()
            elif path == 'blocked-setup':
                if body['category'] == 'identity_mismatch':
                    row = await case.db.scalar(select(m.OntologyEntity).where(m.OntologyEntity.entity_key == 'channel'))
                    row.source_datasource_ids = [999]
                    value = [dict(op='delete_entity',entity_key='channel',merge_into='shop')]
                elif body['category'] == 'physical_relationship':
                    row = await case.db.scalar(select(m.OntologyRelationship).where(m.OntologyRelationship.relationship_key == 'places'))
                    row.relationship_definition = dict(DEFINITION,realization='materialize')
                    value = [dict(op='delete_relationship',relationship_key='places')]
                else:
                    raise AssertionError('unknown synthetic refusal category')
                await case.db.commit()
            elif path == 'state':
                graph = await case.graph()
                value = dict(revision=store.digest([list(graph[k].values()) for k in store.KINDS]),
                             audit_count=await case.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)))
            elif path == 'structure-impact':
                value = (await core.structure_impact(9, 7, core.StructurePreview(**body), case.user, case.db)).data
            elif path == 'write-ontology':
                value = (await core.write_ontology(9, 7, core.OntologyWrite(**body), case.user, case.db)).data
            elif path == '9':
                value = await core.get_ontology(7, 9, case.user, case.db)
            elif path == 'mapping-definitions':
                from app.api.ontology import field_mapping
                with patch.object(field_mapping, 'verify_project_access', AsyncMock()), \
                     patch('services.cross_source_equivalence.attach_coverage_evidence', AsyncMock(return_value={})):
                    value = (await field_mapping.list_mapping_definitions(7, 9, None, case.user, case.db)).data
            else:
                raise AssertionError('unknown fixture route')
            print(json.dumps(jsonable_encoder(value)), flush=True)
    finally:
        await case.db.close()
        await case.engine.dispose()


if __name__ == '__main__':
    import asyncio
    asyncio.run(serve_fixture())
