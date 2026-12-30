import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from fastapi import HTTPException

from app.gewu_operations import Save, Draft, ReadOntologyModel, ReadMappings, Request, execute_draft, isolation_for, verify_operation, operation_key
from app.gewu_session import session_key, validate_tables


class ModelingTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.secret = secrets.token_bytes(32)
        self.scope = dict(project_id=1, ontology_id=2, draft_id=str(uuid.uuid4()))
        self.data = dict(operation="save_modeling_draft", **self.scope, confirmed=True,
                         expected_revision=0, payload={"objects": [{"name": "Customer"}]})
        self.lock = AsyncMock()
        self.service = SimpleNamespace(
            read_draft=AsyncMock(return_value={"draft_exists": False}),
            save_draft=AsyncMock(return_value={"success": True}),
            compile_draft=AsyncMock(return_value={"success": True}),
        )

    def signed(self, data, ttl=20, aud="gewu.modeling.v1"):
        body = json.dumps(dict(aud=aud, request_id=str(uuid.uuid4()), domain="d", user="u", input=data))
        packed = base64.urlsafe_b64encode(body.encode()).decode().strip("=")
        raw = f"{packed}.{int(time.time()) + ttl}"
        return raw + "." + hmac.new(self.secret, raw.encode(), hashlib.sha256).hexdigest()

    def test_modeling_does_not_accept_login_signatures(self):
        with self.assertRaises(HTTPException):
            verify_operation(self.signed(self.data), operation_key(self.secret))
        with self.assertRaises(HTTPException):
            operation_key(b"")

    def test_envelope(self):
        self.assertEqual(verify_operation(self.signed(self.data), self.secret).input.operation, self.data["operation"])
        for invalid in [
            self.signed(self.data, -1), self.signed(self.data, 300), self.signed(self.data, aud="session"),
            self.signed(self.data) + "a", self.signed({**self.data, "operation": "apply_modeling_draft"}),
            self.signed({**self.data, "confirmed": False}), self.signed({**self.data, "user": "admin"}),
            self.signed({**self.data, "payload": {"remapping": {}}}),
        ]:
            with self.assertRaises(HTTPException):
                verify_operation(invalid, self.secret)

    def test_ontology_snapshot_reads_are_separate_named_functions(self):
        model = Request(aud="gewu.modeling.v1", domain="d", user="u", request_id=uuid.uuid4(),
                        input=dict(operation="read_ontology_model", project_id=71, ontology_id=101))
        mappings = Request(aud="gewu.modeling.v1", domain="d", user="u", request_id=uuid.uuid4(),
                           input=dict(operation="read_field_mappings", project_id=71, ontology_id=101))
        self.assertIsInstance(model.input, ReadOntologyModel)
        self.assertIsInstance(mappings.input, ReadMappings)
        # Ordinary reads accept positive IDs. It is the isolated scope, not the read schema,
        # which excludes the production project and any other project outside the binding.
        scope = json.dumps(dict(domain="d", user="u", project_id=71, ontology_id=101, datasource_ids=[3]))
        for operation in ("read_ontology_model", "read_field_mappings"):
            for project_id in (0, -1, "1", True):
                with self.assertRaises(ValueError):
                    Request(aud="gewu.modeling.v1", domain="d", user="u", request_id=uuid.uuid4(),
                            input=dict(operation=operation, project_id=project_id, ontology_id=101))
            for project_id in (1, 72):
                outside = Request(aud="gewu.modeling.v1", domain="d", user="u", request_id=uuid.uuid4(),
                                  input=dict(operation=operation, project_id=project_id, ontology_id=101))
                with self.assertRaises(HTTPException) as denied:
                    isolation_for(outside, scope)
                self.assertEqual(denied.exception.status_code, 403)

    async def run_op(self, op, user=5):
        return await execute_draft(None, op, user, service=self.service, lock=self.lock)

    def test_run_cannot_supply_scope_or_generate_without_isolation(self):
        body = dict(aud="gewu.modeling.v1", domain="d", user="u", request_id=uuid.uuid4(),
                    input=dict(operation="generate_session_draft", datasource_id=3,
                               table_names=["orders"], expected_revision=0, scope_hash="s",
                               decision="event_or_fact_object", reason="Order fact"))
        scope = dict(domain="d", user="u", project_id=71, ontology_id=101, datasource_ids=[3])
        execution = dict(session_id=uuid.uuid4(), run_id=uuid.uuid4())
        valid = Request(**body, execution=execution)
        self.assertEqual(isolation_for(valid, json.dumps(scope)).ontology_id, 101)
        for request, policy in [
            (Request(**body), scope), (Request(**body, execution=dict(execution, run_id=None)), scope),
            (valid, dict(scope, domain="other")), (valid, dict(scope, user="another")),
            (valid, dict(scope, ontology_id=1)), (valid, dict(scope, project_id=1)), (valid, {}),
        ]:
            with self.assertRaises(HTTPException):
                isolation_for(request, json.dumps(policy))
        with self.assertRaises(ValueError):
            Request(**dict(body, input=dict(body["input"], ontology_id=1)), execution=execution)
        self.assertNotEqual(session_key(1, execution["session_id"]), session_key(2, execution["session_id"]))
        items = [
            dict(target_type="table", resource_key="orders", datasource_id=3, table_name="orders",
                 effective_state="include", parent_key="source"),
            dict(target_type="field", parent_key="orders", field_name="amount", effective_state="include"),
        ]
        inventory = SimpleNamespace(scope_hash="s", stale_rules=[], to_record=lambda: {"items": items})
        tables = [dict(datasource_id=3, table_name="orders", columns=[dict(name="amount")])]
        validate_tables(valid.input, inventory, tables)
        with self.assertRaises(HTTPException):
            validate_tables(valid.input, inventory, tables * 2)
        items[-1]["effective_state"] = "exclude"
        with self.assertRaises(HTTPException):
            validate_tables(valid.input, inventory, tables)

    async def test_save_and_replay(self):
        op = Save(**self.data)
        await self.run_op(op)
        self.lock.assert_awaited_once()
        self.assertEqual(self.service.save_draft.await_args.kwargs["user_id"], 5)
        self.service.read_draft.return_value = {
            "draft_exists": True, "draft": {"created_by": 5, "project_id": 1, "revision": 1},
        }
        for actor, status in [(5, 409), (6, 403)]:
            with self.assertRaises(HTTPException) as exc:
                await self.run_op(op, actor)
            self.assertEqual(exc.exception.status_code, status)
        self.service.save_draft.assert_awaited_once()

    async def test_read_isolation(self):
        op = Draft(**self.scope, operation="preview_modeling_draft")
        await self.run_op(op)
        await self.run_op(op, 6)
        reads = self.service.read_draft.await_args_list
        self.assertNotEqual(reads[0].kwargs["draft_key"], reads[1].kwargs["draft_key"])
        self.assertFalse(self.service.compile_draft.await_args.kwargs["record_preview"])
        self.service.save_draft.assert_not_awaited()
        self.lock.assert_not_awaited()
