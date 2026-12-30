"""Cross-order SQLite integration for the native GeWu writers. All data is synthetic."""
from unittest.mock import patch

from sqlalchemy import func, select

from app import models as m
from app.api.ontology import core
from app.exceptions import BadRequestException, ForbiddenException
from services import gewu_structure_store as store
from tests.test_gewu_native_mappings import mapping_proof
from tests.test_gewu_structure import StructureTest, SCOPE


class GeWuCombined(StructureTest):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        driver = (await (await self.db.connection()).get_raw_connection()).driver_connection
        # SQLite fixture only. PostgreSQL executes the production transaction advisory lock.
        await driver.create_function('pg_advisory_xact_lock', 2, lambda *args: None)

    async def candidate(self):
        changes = await self.generated_plan()
        schema = await self.db.scalar(select(m.TableSchema))
        schema.columns = [*schema.columns, dict(name='pending', type='varchar')]
        self.db.add(m.OntologyAttribute(ontology_id=9, entity_id=1, attr_key='pending',
            name_en='pending', name_zh='补充信息', data_type='varchar',
            source_field_refs=dict(datasource_id=12, table_name='facts', field_name='pending')))
        await self.db.commit()
        return changes, await self.diagnostic()

    async def diagnostic(self):
        return (await core.mapping_diagnostic(9, 7, limit=200, current_user=self.user, db=self.db)).data

    def mapping_request(self, diagnostic):
        proposals = [item['proposal'] for item in diagnostic['items'] if item['proposal']]
        self.assertEqual(len(proposals), 1)
        return dict(scope_hash=diagnostic['scope_hash'], expected_revision=diagnostic['expected_revision'],
                    field_mappings=proposals)

    async def map(self, payload, proof=None):
        request = core.OntologyWrite(action='field_mappings', payload=payload, session_id='s',
                                    approval=proof or mapping_proof(payload, session='s'))
        return await core.write_ontology(9, 7, request, self.user, self.db)

    async def count(self):
        return {kind: await self.db.scalar(select(func.count()).select_from(cls))
                for kind, cls in store.TABLES.items()}

    async def finish(self, changes, before):
        after = await self.graph()
        self.assertEqual(len(after['entity']), 10)
        self.assertEqual(set(before['mapping']), set(after['mapping']))
        self.assertTrue(all(row['entity_key'] in after['entity'] and
                            (row['entity_key'], row['attr_key']) in after['attribute']
                            for row in after['mapping'].values()))
        self.assertTrue(all(row['source_entity_key'] in after['entity'] and row['target_entity_key'] in after['entity']
                            for row in after['relationship'].values()))
        self.assertEqual(after['entity']['untouched'], before['entity']['untouched'])
        rules = (await self.db.scalars(select(store.OntologyMappingRuleVersion))).all()
        retired = [r for r in rules if r.status == 'retired']
        self.assertEqual(len(retired), 7)
        return after

    async def test_map_then_compress(self):
        changes, diagnostic = await self.candidate()
        preview = await self.preview(changes)
        result = await self.map(self.mapping_request(diagnostic))
        self.assertEqual(result.code, 200, result.message)
        saved = await self.graph()
        with self.assertRaises(BadRequestException):
            await self.apply(changes, preview['effect'])
        self.assertEqual(saved, await self.graph())
        preview = await self.preview(changes)
        await self.apply(changes, preview['effect'])
        after = await self.finish(changes, saved)
        self.assertEqual(len(after['mapping']), 25)
        self.assertEqual((await self.diagnostic())['totals']['deterministic_candidates'], 0)

    async def test_compress_then_map(self):
        changes, diagnostic = await self.candidate()
        request = self.mapping_request(diagnostic)
        preview = await self.preview(changes)
        await self.apply(changes, preview['effect'])
        compressed = await self.graph()
        rejected = await self.map(request)
        self.assertEqual(rejected.code, 409)
        self.assertEqual(compressed, await self.graph())
        result = await self.map(self.mapping_request(await self.diagnostic()))
        self.assertEqual(result.code, 200, result.message)
        saved = await self.graph()
        await self.finish(changes, saved)
        self.assertEqual(len(saved['mapping']), 25)
        audits = (await self.db.scalars(select(m.OntologyChangeSet.change_type))).all()
        self.assertEqual(sorted(audits), ['gewu_mapping', 'gewu_structure'])

    async def test_mapping_proof_negative_and_replay(self):
        _, diagnostic = await self.candidate()
        request = self.mapping_request(diagnostic)
        before = await self.graph()
        proofs = [
            '', 'forged',
            mapping_proof(request, session='s', expires=-1),
            mapping_proof(request, session='s', domain='other'),
            mapping_proof(request, session='s', user='other'),
            mapping_proof(request, session='other'),
            mapping_proof(request, session='s', oid=10),
            mapping_proof({**request, 'scope_hash': 'tampered'}, session='s'),
        ]
        for proof in proofs:
            if not proof:
                with self.assertRaises(BadRequestException):
                    req = core.OntologyWrite(action='field_mappings', payload=request, session_id='s')
                    await core.write_ontology(9, 7, req, self.user, self.db)
            else:
                result = await self.map(request, proof)
                self.assertEqual(result.code, 409, result.message)
            self.assertEqual(before, await self.graph())
        proof = mapping_proof(request, session='s')
        self.assertEqual((await self.map(request, proof)).code, 200)
        saved = await self.graph()
        self.assertEqual((await self.map(request, proof)).code, 409)
        self.assertEqual(saved, await self.graph())
        # A fresh trusted confirmation of an identical batch is readback-only.
        self.assertEqual((await self.map(request)).data['saved_mapping_count'], 0)
        self.assertEqual(saved, await self.graph())

    async def test_mapping_permission_lost_after_lock(self):
        _, diagnostic = await self.candidate()
        request = self.mapping_request(diagnostic)
        before = await self.graph()
        async def revoke(*args):
            self.grant.return_value = False

        with patch('services.modeling_operation_feedback.lock_modeling_write', revoke):
            with self.assertRaises(ForbiddenException):
                await self.map(request)
        self.assertEqual(before, await self.graph())

    async def test_late_mapping_compile_failure_rolls_back_versions_and_audit(self):
        _, diagnostic = await self.candidate()
        request = self.mapping_request(diagnostic)
        before = await self.graph()
        versions = (await self.db.scalars(select(store.OntologyMappingRuleVersion.id))).all()
        audits = await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet))

        async def fail_audit(*args, **kwargs):
            raise ValueError('synthetic audit failure after compilation')

        with patch.object(store.OntologyRepository, 'create_change_set', fail_audit):
            self.assertEqual((await self.map(request)).code, 409)
        self.assertEqual(before, await self.graph())
        self.assertEqual(versions, (await self.db.scalars(select(store.OntologyMappingRuleVersion.id))).all())
        self.assertEqual(audits, await self.db.scalar(select(func.count()).select_from(m.OntologyChangeSet)))

    async def test_model_version_change_invalidates_mapping_batch(self):
        _, diagnostic = await self.candidate()
        request = self.mapping_request(diagnostic)
        model = await self.db.get(m.OntologyModel, 9)
        model.version = 'fixture-next'
        await self.db.commit()
        before = await self.graph()
        self.assertEqual((await self.map(request)).code, 409)
        self.assertEqual(before, await self.graph())
