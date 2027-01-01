import sys
from pathlib import Path
sys.path.insert(0, str(Path('services/sync-engine/backend').resolve()))
from app.platform_target_source import _jdbc_connection
import app.platform_target_source as mod

def test_jdbc_connection_parses_postgres_and_mysql():
    pg = _jdbc_connection('postgresql', {'url': 'jdbc:postgresql://db.local:5433/ontotest1214?ssl=false', 'user': 'root', 'password': 'pw'})
    assert pg == {'target_type': 'postgresql', 'host': 'db.local', 'port': 5433, 'database': 'ontotest1214', 'schema': 'public', 'username': 'root', 'password': 'pw'}
    my = _jdbc_connection('mysql', {'url': 'jdbc:mysql://mysql:3307/demo', 'user': 'u', 'password': 'p'})
    assert my['target_type'] == 'mysql' and my['port'] == 3307 and my['schema'] == ''
    assert _jdbc_connection('postgresql', {'url': 'not-a-jdbc-url'}) is None


def test_apply_platform_datasource_uses_selected_candidate_without_exposing_secret(monkeypatch):
    candidates = [
        {'source_id': 'multi:a', 'label': 'A', 'target_type': 'postgresql', 'host': 'a', 'port': 5432, 'database': 'adb', 'schema': 'public', 'username': 'ua', 'password': 'pa'},
        {'source_id': 'multi:b', 'label': 'B', 'target_type': 'postgresql', 'host': 'b', 'port': 5433, 'database': 'bdb', 'schema': 'public', 'username': 'ub', 'password': 'pb'},
    ]
    monkeypatch.setattr(mod, 'platform_datasource_candidates', lambda project_id, target_type='': candidates)
    endpoint, config, auth = mod.apply_platform_datasource(7, 'postgresql', '', {'use_platform_datasource': True, 'platform_source_id': 'multi:b'}, {})
    assert endpoint == 'b:5433'
    assert config['host'] == 'b' and config['database'] == 'bdb' and config['platform_source_id'] == 'multi:b'
    assert auth == {'username': 'ub', 'user': 'ub', 'password': 'pb'}
    public = mod.public_platform_datasources(7, 'postgresql')
    assert public['available'] and 'password' not in public['candidates'][0]


def test_native_project_disables_platform_database_datasource(monkeypatch):
    from app import main
    monkeypatch.setattr(main.settings, "GEWU_NATIVE_PROJECT_ID", 7)
    assert mod.platform_datasource_candidates(7) == []
    public = mod.public_platform_datasources(7)
    assert public == {"available": False, "candidates": [], "items": [], "total": 0, "protected_count": 0}


def _candidate(name, host="db.local"):
    return dict(source_id="multi:" + name, label=name, target_type="postgresql", host=host,
                port=5432, database="demo", schema="public", username="user", password="fixture")


def test_candidate_key_pins_scope_and_destination_and_not_credentials(monkeypatch):
    import pytest
    original = _candidate("one")
    key = mod.platform_candidate_key(7, original)
    assert key != mod.platform_candidate_key(8, original)
    assert key == mod.platform_candidate_key(7, dict(original, password="rotated"))
    monkeypatch.setattr(mod, "platform_datasource_candidates", lambda *args: [_candidate("one", "changed")])
    with pytest.raises(ValueError, match="平台目标已变化"):
        mod.apply_platform_datasource(7, "postgresql", "", {
            "use_platform_datasource": True, "platform_source_id": "multi:one", "expected_candidate_key": key,
        }, {})


def test_platform_target_selection_and_receipt(monkeypatch):
    import asyncio
    import pytest
    from app import main

    a, b = _candidate("one"), _candidate("two")
    selected = mod.platform_candidate_key(7, b)
    monkeypatch.setattr(mod, "platform_datasource_candidates", lambda project, target_type="": [a, b])
    calls = []

    async def bind(project, chosen, key):
        calls.append((project, chosen["source_id"], key))
        return 31, True

    async def probe(project, target):
        calls.append((project, target))

    monkeypatch.setattr(main, "_bind_platform_target", bind)
    monkeypatch.setattr(main, "run_target_connection_test", probe)
    assert asyncio.run(main.get_platform_datasource_targets(7)).data["items"][1]["candidate_key"] == selected
    with pytest.raises(main.HTTPException) as stale:
        asyncio.run(main.ensure_platform_datasource_target(8, selected))
    assert stale.value.status_code == 409 and calls == []
    result = asyncio.run(main.ensure_platform_datasource_target(7, selected))
    assert calls == [(7, "multi:two", selected), (7, 31)]
    assert result.data == {"id": 31, "candidate_key": selected, "auto_created": True, "last_test_status": "success"}

    async def failed_probe(*args):
        raise RuntimeError("private connection detail")

    monkeypatch.setattr(main, "run_target_connection_test", failed_probe)
    with pytest.raises(main.HTTPException) as failed:
        asyncio.run(main.ensure_platform_datasource_target(7, selected))
    assert failed.value.status_code == 409 and "private" not in failed.value.detail


def test_reuse_only_active_platform_target_not_manual_same_endpoint(monkeypatch):
    import asyncio
    from contextlib import nullcontext
    from unittest.mock import MagicMock
    from app import main

    candidate = _candidate("two")
    key = mod.platform_candidate_key(7, candidate)
    rows = [{"id": 1, "is_active": True, "target_type": "postgresql",
             "config": {"host": candidate["host"], "port": 5432, "database": "demo"}}]
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = rows
    monkeypatch.setattr(main, "db_conn", lambda: nullcontext(db))
    monkeypatch.setattr(main, "public_target_dict", lambda row: row)
    calls = []

    async def create(project, payload):
        assert project == 7 and payload.config["expected_candidate_key"] == key
        calls.append(payload.config["platform_source_id"])
        rows.append(dict(id=2, target_type=payload.target_type, is_active=True, config=payload.config))
        return main.BaseResponse(data={"id": 2})

    monkeypatch.setattr(main, "create_target", create)
    monkeypatch.setattr(main, "update_target_record", lambda project, target, payload, partial: calls.append((target, partial)))
    assert asyncio.run(main._bind_platform_target(7, candidate, key)) == (2, True)
    assert asyncio.run(main._bind_platform_target(7, candidate, key)) == (2, False)
    assert calls == ["multi:two", (2, True)]
    assert not main.manifest()["frontend_entries"] and not main.manifest()["integration"]["ui_proxy"]["enabled"]


def test_domain_candidates_use_only_active_writable_sources(monkeypatch):
    connection = {"url": "jdbc:postgresql://db.local/demo", "user": "test"}
    one = {"id": "a", "adapterType": "postgresql", "connection": connection}
    content = {"dataAdapter": "multi", "multiDataSource": {"dataSources": [
        one, dict(one, id="readonly", readOnly=True), dict(one, id="ledger", builtin=True),
    ]}, "dataAdapterConnections": {"postgresql": connection}}
    assert [c["source_id"] for c in mod._configured_candidates(content)] == ["multi:a"]
    assert mod._configured_candidates(dict(content, dataAdapter="mysql")) == []
    assert mod._configured_candidates(dict(content, dataAdapter="postgresql"))[0]["source_id"] == "adapter:postgresql"
    protected = dict(_candidate("x"), password="enc:v1:fixture")
    monkeypatch.setattr(mod, "platform_datasource_candidates", lambda *args: [protected])
    assert mod.public_platform_datasources(7)["items"] == []
    assert mod.public_platform_datasources(7)["protected_count"] == 1
