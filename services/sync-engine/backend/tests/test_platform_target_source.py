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
