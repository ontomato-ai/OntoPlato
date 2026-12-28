"""Thin native API contract around the existing logical composition service."""
import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api.ontology import composition
from app.api.ontology.composition import ObjectCompositionRequest
from app.exceptions import BadRequestException


class _DB:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


def _request(**extra):
    return ObjectCompositionRequest(
        ontology_id=9,
        composition_target="channel_store",
        composition_plan={"kind": "union", "target": "channel_store", "sources": ["1::a", "2::b"]},
        key_fields=["channel_store_key"],
        **extra,
    )


def _patch_access(monkeypatch):
    seen = []

    async def verify(project_id, user, db):
        seen.append(("verify", project_id, user.id))

    async def edit(db, user, project_id):
        seen.append(("edit", project_id, user.id))

    monkeypatch.setattr(composition, "verify_project_access", verify)
    from app.api.ontology import core
    monkeypatch.setattr(core, "_ensure_global_ontology_edit", edit)
    return seen


def test_request_is_strict_and_project_is_bound_by_the_route(monkeypatch):
    request = _request(project_id=99, replace_existing_mappings=False)
    payload = composition._payload(request, 7)
    assert payload["project_id"] == 7
    assert payload["ontology_id"] == 9
    assert payload["composition_target"] == "channel_store"
    with pytest.raises(ValidationError):
        _request(current_user_id=42)
    with pytest.raises(ValidationError):
        _request(project_id="not-an-int")


def test_logical_preview_passes_scope_and_does_not_write(monkeypatch):
    seen = _patch_access(monkeypatch)
    db = _DB()
    user = SimpleNamespace(id=42)
    received = {}

    async def preview(db_arg, payload, conversation):
        received.update(payload=payload, conversation=conversation)
        return {"success": True, "outcome": "preview_only", "feedback": {"plan_digest": "a" * 64}}, "completed", True

    monkeypatch.setattr(composition, "preview_composition", preview)
    response = asyncio.run(composition.preview_object_composition(7, _request(), user, db))
    assert response.data["outcome"] == "preview_only"
    assert received["payload"]["project_id"] == 7
    assert received["conversation"].project_id == 7 and received["conversation"].user_id == 42
    assert seen == [("verify", 7, 42)]
    assert db.commits == 0 and db.rollbacks == 0


def test_logical_preview_refusal_never_reports_success(monkeypatch):
    _patch_access(monkeypatch)

    async def preview(*_args):
        return {"success": False, "error": "组合来源不可见"}, "validation_failed", False

    monkeypatch.setattr(composition, "preview_composition", preview)
    with pytest.raises(BadRequestException, match="组合来源不可见"):
        asyncio.run(composition.preview_object_composition(7, _request(), SimpleNamespace(id=42), _DB()))


def test_logical_materialize_is_scoped_committed_once_and_returns_identity_receipt(monkeypatch):
    seen = _patch_access(monkeypatch)
    db = _DB()
    user = SimpleNamespace(id=42)
    received = {}
    receipt = {"success": True, "outcome": "applied", "target": "channel_store",
               "identity_rule": {"strategy": "multi_table_merge"}, "mapping_count": 2}

    async def materialize(db_arg, payload, conversation):
        received.update(payload=payload, conversation=conversation)
        return receipt, "completed", True

    monkeypatch.setattr(composition, "materialize", materialize)
    response = asyncio.run(composition.materialize_object_composition(7, _request(), user, db))
    assert response.data == receipt
    assert received["payload"]["project_id"] == 7
    assert received["conversation"].user_id == 42
    assert seen == [("verify", 7, 42), ("edit", 7, 42)]
    assert db.commits == 1 and db.rollbacks == 0


def test_logical_materialize_refusal_and_exception_roll_back(monkeypatch):
    _patch_access(monkeypatch)

    async def refused(*_args):
        return {"success": False, "error": "不能替换旧映射"}, "validation_failed", False

    monkeypatch.setattr(composition, "materialize", refused)
    db = _DB()
    with pytest.raises(BadRequestException, match="不能替换旧映射"):
        asyncio.run(composition.materialize_object_composition(7, _request(), SimpleNamespace(id=42), db))
    assert db.commits == 0 and db.rollbacks >= 1

    async def broken(*_args):
        raise RuntimeError("database failed")

    monkeypatch.setattr(composition, "materialize", broken)
    db = _DB()
    with pytest.raises(RuntimeError, match="database failed"):
        asyncio.run(composition.materialize_object_composition(7, _request(), SimpleNamespace(id=42), db))
    assert db.commits == 0 and db.rollbacks >= 1
