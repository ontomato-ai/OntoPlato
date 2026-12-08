from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app import target_index_worker as worker
from app.targets.sql.index_ddl import IndexInfo
from app.targets.sql.index_policy import index_name, index_policy_revision, index_write_location


@pytest.mark.asyncio
@pytest.mark.parametrize('authoritative,fail_build', [(True, False), (False, False), (True, True)])
async def test_index_replacement_creates_before_dropping_and_preserves_manual(monkeypatch, authoritative, fail_build):
    table = 'edges'
    old = index_name(table, ['to_id', 'stamp'])
    new = index_name(table, ['to_id'])
    old_definition = {'table': table, 'columns': ['to_id', 'stamp'], 'owner_token': 'prior'}
    manifest = {old: {'state': 'owned', 'definition': old_definition}}
    actual = {
        old: IndexInfo(old, ('to_id', 'stamp'), owner_token='prior'),
        'manual': IndexInfo('manual', ('stamp',)),
    }
    events = []

    def record(job, scope, name, definition, *, proven=False):
        manifest[name] = {'state': 'owned' if proven else 'intent', 'definition': definition}
        return True

    class DDL:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def inventory(self, schema, table, *, name=None):
            rows = list(actual.values())
            return [row for row in rows if name is None or row.name == name]
        async def create(self, schema, table_name, name, columns, *, owner_token):
            events.append(('create', name))
            if fail_build:
                raise RuntimeError('timeout')
            actual[name] = IndexInfo(name, tuple(columns), owner_token=owner_token)
        async def drop(self, schema, table_name, name, *, expected):
            events.append(('drop', name))
            actual.pop(name)
            return True
        async def drop_invalid(self, schema, table_name, name):
            existing = actual.get(name)
            if existing is None or existing.valid:
                return False
            events.append(('drop_invalid', name))
            actual.pop(name)
            return True

    monkeypatch.setattr(worker, 'IndexDDL', DDL)
    queue = SimpleNamespace(scope_lock=lambda scope: nullcontext(True), is_current=lambda job: True,
        get_manifest=lambda *args: dict(manifest), record_ownership=record,
        remove_ownership=lambda job, scope, name, definition: manifest.pop(name))
    sink = SimpleNamespace(target_type='postgresql', schema='public',
        target={'endpoint': 'postgresql://localhost/db'})
    schema, scope = index_write_location(sink)
    job = {'project_id': 1, 'target': '2', 'payload': {'schema': schema, 'scope': scope, 'target_type': 'postgresql',
        'enabled': True, 'authoritative': authoritative, 'prune': True, 'tables': [table],
        'policy_revision': index_policy_revision(sink.target),
        'indexes': [{'table': table, 'columns': ['to_id'], 'name': new}]}}
    result = await worker.reconcile_target_indexes(queue, job, sink)
    expected = [('create', new)] if authoritative else []
    if authoritative and not fail_build:
        expected.append(('drop', old))
    assert events == expected
    assert result['status'] == ('failed' if fail_build else 'completed')
    assert 'manual' in actual


def _reconcile_harness(monkeypatch, *, manifest, actual, job_indexes, authoritative=True, prune=True):
    events = []

    def record(job, scope, name, definition, *, proven=False):
        manifest[name] = {'state': 'owned' if proven else 'intent', 'definition': definition}
        return True

    class DDL:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def inventory(self, schema, table, *, name=None):
            return [row for row in actual.values() if name is None or row.name == name]
        async def create(self, schema, table_name, name, columns, *, owner_token):
            events.append(('create', name))
            actual[name] = IndexInfo(name, tuple(columns), owner_token=owner_token)
        async def drop(self, schema, table_name, name, *, expected):
            events.append(('drop', name))
            actual.pop(name, None)
            return True
        async def drop_invalid(self, schema, table_name, name):
            existing = actual.get(name)
            if existing is None or existing.valid:
                return False
            events.append(('drop_invalid', name))
            actual.pop(name, None)
            return True

    monkeypatch.setattr(worker, 'IndexDDL', DDL)
    queue = SimpleNamespace(scope_lock=lambda scope: nullcontext(True), is_current=lambda job: True,
        get_manifest=lambda *args: dict(manifest), record_ownership=record,
        remove_ownership=lambda job, scope, name, definition: manifest.pop(name, None))
    sink = SimpleNamespace(target_type='postgresql', schema='public',
        target={'endpoint': 'postgresql://localhost/db'})
    schema, scope = index_write_location(sink)
    job = {'project_id': 1, 'target': '2', 'payload': {'schema': schema, 'scope': scope,
        'target_type': 'postgresql', 'enabled': True, 'authoritative': authoritative, 'prune': prune,
        'tables': ['edges'], 'policy_revision': index_policy_revision(sink.target), 'indexes': job_indexes}}
    return events, manifest, actual, worker.reconcile_target_indexes(queue, job, sink)


@pytest.mark.asyncio
async def test_invalid_leftover_from_failed_concurrent_build_is_replaced(monkeypatch):
    """并发建索引失败留下的 INVALID 对象不能把同名重建永久堵死。"""
    table = 'edges'
    name = index_name(table, ['to_id'])
    manifest = {name: {'state': 'intent', 'definition': {'table': table, 'columns': ['to_id'], 'owner_token': 'own'}}}
    actual = {name: IndexInfo(name, ('to_id',), valid=False, plain=True)}
    events, manifest, actual, coroutine = _reconcile_harness(
        monkeypatch, manifest=manifest, actual=actual, authoritative=False,
        job_indexes=[{'table': table, 'columns': ['to_id'], 'name': name}],
    )
    result = await coroutine
    assert events == [('drop_invalid', name), ('create', name)]
    assert result['status'] == 'completed' and result['counts'] == {'created': 1}
    assert actual[name].owner_token == 'own'


@pytest.mark.asyncio
async def test_same_name_without_matching_intent_is_never_dropped(monkeypatch):
    """名字相同但 manifest 没有同列意图：一律当冲突，不动别人的对象。"""
    table = 'edges'
    name = index_name(table, ['to_id'])
    actual = {name: IndexInfo(name, ('to_id',), valid=False, plain=True)}
    events, _manifest, actual, coroutine = _reconcile_harness(
        monkeypatch, manifest={}, actual=actual, authoritative=False,
        job_indexes=[{'table': table, 'columns': ['to_id'], 'name': name}],
    )
    result = await coroutine
    assert events == []
    assert result['status'] == 'failed'
    assert result['errors'][0]['error'] == 'RuntimeError'
    assert name in actual
