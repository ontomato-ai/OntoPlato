"""In-memory native API/service integration. Requires this backend's test dependencies."""

import copy
import hashlib
import hmac
import json
import time
from uuid import uuid4
from unittest.mock import AsyncMock, patch

from sqlalchemy import func, select

from app import models
from app.api.ontology import core
from app.exceptions import BadRequestException, ForbiddenException
from tests.test_gewu_native_write import GeWuNativeWrite
from services.gewu_mapping_contract import mapping_effect


def mapping_proof(payload, *, session="fixture", domain="d", user="u", expires=60, oid=9):
    effect = mapping_effect(7, oid, session, payload)
    body = json.dumps([7, oid, session, effect, domain, user, "run", uuid4().hex, "ask", int(time.time()) + expires],
                      separators=(",", ":"))
    return hmac.new(b"fixture", ("gewu.mapping.v1:" + body).encode(), hashlib.sha256).hexdigest() + "." + body


class GeWuNativeMappings(GeWuNativeWrite):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch("app.api.platform_bridge._secret", return_value=b"fixture"))
        async with self.session() as db:
            driver = (await (await db.connection()).get_raw_connection()).driver_connection
            # SQLite has no advisory locks. Exercise the real saver with a local no-op SQL function.
            await driver.create_function("pg_advisory_xact_lock", 2, lambda *args: None)
            project = await db.get(models.Project, 7)
            project.config = {**project.config, "platform_domain_id": "d"}
            db.add(models.ExternalIdentity(provider="ontoplato", local_user_id=4, external_user_id="d:u"))
            await db.commit()

    async def execute(self, action, payload, oid=9, *, proof=None):
        if action != "field_mappings":
            return await super().execute(action, payload, oid)
        request = core.OntologyWrite(action=action, payload=payload, session_id="fixture",
                                     approval=proof if proof is not None else mapping_proof(payload, oid=oid))
        async with self.session() as db:
            return await core.write_ontology(oid, 7, request, self.user, db)

    async def seed_mapping_fixture(self):
        async with self.session() as db:
            db.add(models.DataSource(id=12, project_id=7, name="fixture", type="postgresql",
                                     config={}, status="connected"))
            db.add(models.TableSchema(data_source_id=12, table_name="orders", columns=[
                {"name": f"field_{i}", "type": "varchar"} for i in range(120)]))
            db.add(models.OntologyEntity(id=21, project_id=7, ontology_id=9,
                entity_key="Order", name_en="Order", name_zh="订单",
                source_refs=[{"datasource_id": 12, "table_name": "orders"}]))
            await db.flush()
            for i in range(134):
                source = {"datasource_id": 12, "table_name": "orders", "field_name": f"field_{i}"}
                db.add(models.OntologyAttribute(id=1000 + i, entity_id=21, ontology_id=9,
                    attr_key=f"attr_{i:03}", name_en=f"attr_{i:03}", name_zh=f"属性{i}",
                    data_type="varchar", source_field_refs=source if i < 120 else {}))
                if i < 34:
                    definition = {"id": f"manual_{i}", "source": source,
                        "target": {"class_name": "Order", "attribute_name": f"attr_{i:03}"},
                        "semantic_mapping": {"mapping_type": "direct", "is_manual": True}}
                    db.add(models.OntologyFieldMapping(project_id=7, ontology_id=9,
                        datasource_id=12, table_name="orders", field_name=f"field_{i}",
                        entity_id=21, attribute_id=1000 + i, mapping_key=f"manual_{i}",
                        mapping_type="direct", raw_payload=definition))
            await db.commit()

    async def diagnostic(self, **query):
        async with self.session() as db:
            result = await core.mapping_diagnostic(9, 7, current_user=self.user, db=db, **query)
            return result.data

    async def mapping_request(self):
        diagnostic = await self.diagnostic(limit=200)
        return {"scope_hash": diagnostic["scope_hash"], "expected_revision": diagnostic["expected_revision"],
                "field_mappings": [i["proposal"] for i in diagnostic["items"] if i["proposal"]]}

    async def test_native_mapping_diagnostic_is_read_only_and_complete(self):
        await self.seed_mapping_fixture()
        first = await self.diagnostic()
        second = await self.diagnostic(offset=100, expected_revision=first["expected_revision"])
        self.assertEqual(first["totals"]["attributes"], 134)
        self.assertEqual(first["totals"]["definition_present"], 34)
        self.assertEqual(first["totals"]["deterministic_candidates"], 86)
        self.assertEqual(first["totals"]["reason_counts"]["no_source_reference"], 14)
        self.assertEqual(len(first["items"] + second["items"]), 134)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 34)
        self.assertEqual(first["expected_revision"], second["expected_revision"])

    async def test_real_native_mapping_save_compile_readback_and_idempotency(self):
        await self.seed_mapping_fixture()
        request = await self.mapping_request()
        result = await self.execute("field_mappings", request)
        self.assertEqual(result.code, 200, result.message)
        self.assertEqual(result.data["saved_mapping_count"], 86)
        self.assertTrue(result.data["verification"]["verified"])
        self.assertIn("compile", result.data["deterministic_completion"])
        compile_result = result.data["deterministic_completion"]["compile"]
        self.assertFalse(compile_result.get("error"), compile_result)
        self.assertEqual(compile_result["generated_count"], 86, compile_result)
        self.assertEqual(compile_result["rejected_count"], 0, compile_result)
        after = await self.diagnostic(limit=200)
        self.assertEqual(after["totals"]["definition_present"], 120)
        self.assertEqual(after["totals"]["rule_executable"], 86)
        self.assertEqual(after["totals"]["reason_counts"]["no_source_reference"], 14)
        repeated = await self.execute("field_mappings", request)
        self.assertEqual(repeated.code, 200, repeated.message)
        self.assertEqual(repeated.data["saved_mapping_count"], 0)
        self.assertEqual(len(repeated.data["unchanged_mapping_keys"]), 86)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyAttribute)), 134)
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 120)
            manual = (await db.execute(select(models.OntologyFieldMapping).where(
                models.OntologyFieldMapping.mapping_key.like("manual_%")))).scalars().all()
            self.assertEqual(len(manual), 34)
            self.assertTrue(all(m.raw_payload["semantic_mapping"]["is_manual"] for m in manual))

    async def test_confirmed_type_cast_compiles_and_runs_real_sample_validation(self):
        from app.services.mapping_rule_canvas_service import MappingRuleCanvasService
        from app.models.mapping_rule_canvas import OntologyMappingRuleValidationRun, OntologyMappingRuleValidationResult
        await self.seed_mapping_fixture()
        async with self.session() as db:
            attr = await db.get(models.OntologyAttribute, 1034)
            attr.data_type = 'integer'
            attr.evidence_refs = ['fixture-source-type-profile']
            await db.commit()
        diagnostic = await self.diagnostic()
        request = {'scope_hash': diagnostic['scope_hash'], 'expected_revision': diagnostic['expected_revision'],
                   'field_mappings': [{'id': 'cast_034',
                       'source': {'datasource_id': 12, 'table_name': 'orders', 'field_name': 'field_34'},
                       'target': {'class_name': 'Order', 'attribute_name': 'attr_034'},
                       'evidence_refs': ['fixture-source-type-profile'],
                       'semantic_mapping': {'mapping_type': 'type_cast'}}]}
        # Only the source transport is synthetic. Compilation, value conversion and persisted
        # validation observations execute the production deterministic implementation.
        sample = AsyncMock(return_value=([{'field_34': '12'}, {'field_34': '7'}],
                                        {'sample_source': 'controlled_source'}))
        converted = []
        execute_rows = MappingRuleCanvasService.execute_rule_rows

        async def observe_execution(service, *args, **kwargs):
            rows = await execute_rows(service, *args, **kwargs)
            converted.extend(row['final_value'] for row in rows)
            return rows

        with patch.object(MappingRuleCanvasService, '_load_persisted_sample_rows_with_diagnostics', sample), \
             patch.object(MappingRuleCanvasService, 'execute_rule_rows', observe_execution):
            result = await self.execute('field_mappings', request)
        self.assertEqual(result.code, 200, result.message)
        compile_result = result.data['deterministic_completion']['compile']
        self.assertEqual(compile_result['generated_count'], 1, compile_result)
        self.assertTrue(compile_result['validation']['performed'], compile_result)
        self.assertEqual(compile_result['validation']['passed_rule_count'], 1, compile_result)
        sample.assert_awaited()
        async with self.session() as db:
            runs = (await db.scalars(select(OntologyMappingRuleValidationRun))).all()
            self.assertTrue(runs)
            self.assertEqual(runs[0].summary['passed_rows'], 2)
            self.assertEqual(runs[0].summary['sample_detail_policy'], 'exceptions_only')
            values = (await db.scalars(select(OntologyMappingRuleValidationResult.final_value).order_by(
                OntologyMappingRuleValidationResult.id))).all()
            self.assertEqual(values, [])
        self.assertEqual(converted, [12, 7])

    async def test_stale_locked_cross_model_and_forged_inputs_do_not_write(self):
        await self.seed_mapping_fixture()
        request = await self.mapping_request()
        async with self.session() as db:
            attr = await db.get(models.OntologyAttribute, 1034)
            attr.description = "concurrent change"
            await db.commit()
        stale = await self.execute("field_mappings", request)
        self.assertEqual(stale.code, 409)
        request = await self.mapping_request()
        async with self.session() as db:
            db.add(models.OntologyLock(ontology_id=9, project_id=7,
                                       target_type="attribute", target_key="Order.attr_034"))
            await db.commit()
        locked = await self.execute("field_mappings", request)
        self.assertEqual(locked.code, 409)
        with self.assertRaises(BadRequestException):
            await self.execute("field_mappings", request, oid=10)
        with self.assertRaises(BadRequestException):
            await self.execute("field_mappings", {**request, "user_confirmed": True})
        with self.assertRaises(BadRequestException):
            await self.execute("field_mappings", {**request, "remove_mapping_keys": ["manual_0"]})
        self.user.is_superuser = False
        with patch("app.api.ontology._common._has_project_permission", AsyncMock(return_value=False)):
            with self.assertRaises(ForbiddenException):
                await self.execute("field_mappings", request)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 34)

    async def test_late_save_failure_rolls_back_every_mapping(self):
        await self.seed_mapping_fixture()
        request = await self.mapping_request()
        from services.gewu_native_mappings import ontology_mapping_service
        original = ontology_mapping_service.save_mapping_definitions

        async def fail_after_save(*args, **kwargs):
            await original(*args, **kwargs)
            raise ValueError("synthetic failure after the save")

        with patch.object(ontology_mapping_service, "save_mapping_definitions", fail_after_save):
            result = await self.execute("field_mappings", request)
        self.assertEqual(result.code, 409)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 34)

    async def test_existing_manual_mapping_cannot_be_replaced_with_new_id(self):
        await self.seed_mapping_fixture()
        request = await self.mapping_request()
        forged = copy.deepcopy(request["field_mappings"][0])
        forged["id"] = "try_overwrite"
        forged["target"]["attribute_name"] = "attr_000"
        forged["source"]["field_name"] = "field_0"
        result = await self.execute("field_mappings", {**request, "field_mappings": [forged]})
        self.assertEqual(result.code, 409)

    async def test_unexpected_compile_error_rolls_back_saved_additions(self):
        await self.seed_mapping_fixture()
        request = await self.mapping_request()
        for result in (None, {"error": "synthetic compiler failure"}):
            with patch("services.tools.adapters.ontology._auto_compile_mapping_rules_after_write",
                       AsyncMock(return_value=result)):
                response = await self.execute("field_mappings", request)
            self.assertEqual(response.code, 409)
            async with self.session() as db:
                self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 34)

    async def test_unrelated_structure_side_effect_rolls_back_the_batch(self):
        await self.seed_mapping_fixture()
        request = await self.mapping_request()
        from services.gewu_native_mappings import ontology_mapping_service
        original = ontology_mapping_service.save_mapping_definitions

        async def change_unrelated_structure(db, *args, **kwargs):
            result = await original(db, *args, **kwargs)
            entity = await db.get(models.OntologyEntity, 21)
            entity.description = "synthetic unrelated side effect"
            await db.flush()
            return result

        with patch.object(ontology_mapping_service, "save_mapping_definitions", change_unrelated_structure):
            response = await self.execute("field_mappings", request)
        self.assertEqual(response.code, 409)
        async with self.session() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(models.OntologyFieldMapping)), 34)
            self.assertNotEqual((await db.get(models.OntologyEntity, 21)).description,
                                "synthetic unrelated side effect")

    async def test_strict_native_conversion_envelope(self):
        from services.gewu_native_mappings import validate_native_definition
        await self.seed_mapping_fixture()
        definition = (await self.mapping_request())["field_mappings"][0]
        for edit in (
            lambda d: d.update(source_fields=4),
            lambda d: d.update(source_fields={"datasource_id": 12}),
            lambda d: d.update(semantic_mapping={"mapping_type": "llm_structuring"}),
            lambda d: d.update(semantic_mapping={"mapping_type": "enum_map", "enum_mappings": {"1": "2"}}),
            lambda d: d.update(semantic_mapping={"mapping_type": "direct", "is_manual": True}),
        ):
            changed = copy.deepcopy(definition)
            edit(changed)
            with self.assertRaises(ValueError):
                validate_native_definition(changed)

    async def test_read_only_scope_projection_omits_connection_credentials(self):
        from services.gewu_native_mappings import MetadataScopeService
        from services.ontology_modeling_scope import OntologyModelingScopeService
        from sqlalchemy import event
        await self.seed_mapping_fixture()
        queries = []
        async with self.session() as db:
            connection = await db.connection()
            def record(_conn, _cursor, statement, *_args):
                queries.append(statement)
            event.listen(connection.sync_connection, "before_cursor_execute", record)
            projected = await MetadataScopeService(db).resolve_project(7)
            event.remove(connection.sync_connection, "before_cursor_execute", record)
            original = await OntologyModelingScopeService(db).resolve_project(7)
            self.assertEqual(projected.scope_hash, original.scope_hash)
            self.assertTrue(all("JSON_QUOTE(JSON_EXTRACT" in query or "data_sources.config" not in query
                                for query in queries))

    async def test_attribute_intents_report_every_unmatched_stable_key(self):
        await self.seed_mapping_fixture()
        from services.tools.adapters.ontology import _apply_attribute_mapping_intents
        async with self.session() as db:
            result = await _apply_attribute_mapping_intents(db, project_id=7, ontology_id=9, attributes=[
                {"entity_key": "Order", "attr_key": f"attr_{i:03}",
                 "source_field_refs": {"datasource_id": 12, "table_name": "orders", "field_name": f"field_{i}"},
                 "mapping_intent": {"mapping_type": "regex_extract", "pattern": "(.*)", "group": 1}}
                for i in range(120)])
            self.assertEqual(result["unmatched_count"], 120)
            self.assertEqual(len(result["unmatched"]), 120)
            self.assertEqual(sum(i["reason"] == "no_auto_mapping_row" for i in result["unmatched"]), 86)
            self.assertTrue(all(i["entity_key"] == "Order" and i["attr_key"] for i in result["unmatched"]))


async def serve_fixture():
    """Synthetic SQLite transport for the actual native CLI and trusted callback test."""
    import sys
    from urllib.parse import urlsplit, parse_qs
    from fastapi.encoders import jsonable_encoder
    case = GeWuNativeMappings('test_real_native_mapping_save_compile_readback_and_idempotency')
    await case.asyncSetUp()
    try:
        case.enterContext(patch('app.api.platform_bridge._secret',
                               return_value=b'mapping-confirmation-fixture-only'))
        async with case.session() as db:
            project = await db.get(models.Project, 7)
            project.config = {**project.config, 'platform_domain_id': 'fixture'}
            identity = await db.scalar(select(models.ExternalIdentity))
            identity.external_user_id = 'fixture:reader'
            await db.commit()
        await case.seed_mapping_fixture()
        for line in sys.stdin:
            path, body = json.loads(line)
            url = urlsplit(path)
            if url.path == 'mapping-diagnostic':
                query = {key: (int(values[0]) if key in ('offset', 'limit') else values[0])
                         for key, values in parse_qs(url.query).items() if key != 'project_id'}
                value = await case.diagnostic(**query)
            elif url.path == 'write-ontology':
                async with case.session() as db:
                    result = await core.write_ontology(9, 7, core.OntologyWrite(**body), case.user, db)
                    assert result.code == 200, result.message
                    value = result.data
            else:
                raise AssertionError('unknown synthetic route')
            print(json.dumps(jsonable_encoder(value)), flush=True)
    finally:
        await case.session.kw['bind'].dispose()
        case.doCleanups()


if __name__ == '__main__':
    import asyncio
    asyncio.run(serve_fixture())
