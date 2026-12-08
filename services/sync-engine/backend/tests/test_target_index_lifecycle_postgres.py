import asyncio
import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from app.database import PostgresRuntime
from app.target_index_queue import TargetIndexQueue
from app.target_index_worker import reconcile_target_indexes
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.index_ddl import IndexDDL
from app.targets.sql.index_policy import index_name, index_policy_revision, index_write_location


def test_postgres_index_lifecycle_with_row_changes():
    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式指定隔离 PostgreSQL 测试库')
    scope = f'idx_e2e_{uuid4().hex[:12]}'
    runtime = PostgresRuntime(url, schema=scope)
    target_schema = f'{scope}_target'
    table = sql.Identifier(target_schema, 'edges')
    with psycopg.connect(url, autocommit=True) as conn:
        try:
            runtime.initialize()
            queue = TargetIndexQueue(runtime.connection)
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(target_schema)))
            conn.execute(sql.SQL('CREATE TABLE {} (id bigint PRIMARY KEY, ref bigint, stamp bigint)').format(table))
            conn.execute(sql.SQL('INSERT INTO {} SELECT x, x % 10000, x FROM generate_series(1, 300000) x').format(table))
            conn.execute(sql.SQL('ANALYZE {}').format(table))
            target = {'id': 1, 'config': {'schema': target_schema}}
            sink = PostgreSQLSink(target, connection_factory=lambda _target: psycopg.connect(url))
            schema, location = index_write_location(sink)
            def reconcile(columns, generation):
                specs = [{'table': 'edges', 'columns': c, 'name': index_name('edges', c)} for c in columns]
                queue.enqueue(project_id=1, target='1', source_run_id=str(generation),
                              source_run_created_at=f'2026-11-25T10:00:0{generation}+08:00',
                              payload={'schema': schema, 'scope': location, 'target_type': 'postgresql',
                                       'enabled': True, 'prune': True, 'authoritative': True,
                                       'policy_revision': index_policy_revision(target), 'tables': ['edges'], 'indexes': specs})
                job = queue.claim()
                result = asyncio.run(reconcile_target_indexes(queue, job, sink))
                assert result["status"] == "completed", result
                assert queue.complete(job, result)
                return result

            query = sql.SQL('EXPLAIN (ANALYZE, FORMAT JSON) SELECT * FROM {} WHERE ref=123').format(table)
            before = conn.execute(query).fetchone()[0][0]
            assert 'Seq Scan' in str(before['Plan'])
            assert reconcile([['ref']], 1)['counts'] == {'created': 1}
            after = conn.execute(query).fetchone()[0][0]
            assert index_name('edges', ['ref']) in str(after['Plan'])
            print(f"PostgreSQL 300000 rows: {before['Execution Time']} -> {after['Execution Time']} ms")
            conn.execute(sql.SQL('UPDATE {} SET ref=123 WHERE id=1').format(table))
            conn.execute(sql.SQL('DELETE FROM {} WHERE id=123').format(table))
            assert conn.execute(sql.SQL('SELECT min(id), count(*) FROM {} WHERE ref=123').format(table)).fetchone() == (1, 30)
            assert reconcile([['ref', 'stamp']], 2)['counts'] == {'created': 1, 'dropped': 1}
            managed = index_name('edges', ['ref', 'stamp'])
            conn.execute(sql.SQL('ALTER TABLE {} RENAME COLUMN stamp TO event_stamp').format(table))
            assert reconcile([['ref', 'event_stamp']], 3)['counts'] == {'created': 1, 'dropped': 1}
            assert reconcile([], 4)['counts'] == {'dropped': 1}
            assert conn.execute('SELECT indexname FROM pg_indexes WHERE schemaname=%s', (target_schema,)).fetchall() == [('edges_pkey',)]
        finally:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(target_schema)))
            runtime.reset_schema()
            runtime.close()


def test_interrupted_concurrent_build_leftover_is_cleaned_and_rebuilt():
    """真机回归：并发建索引被中断后的 INVALID 残留必须能清掉再重建。"""
    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式指定隔离 PostgreSQL 测试库')
    scope = f'idx_invalid_{uuid4().hex[:10]}'
    target_schema = f'{scope}_target'
    table = sql.Identifier(target_schema, 'wide')
    name = index_name('wide', ['ref'])
    sink = PostgreSQLSink(
        {'id': 1, 'config': {'schema': target_schema}},
        connection_factory=lambda _target: psycopg.connect(url),
    )
    with psycopg.connect(url, autocommit=True) as conn:
        try:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(target_schema)))
            conn.execute(sql.SQL('CREATE TABLE {} (id bigint PRIMARY KEY, ref bigint)').format(table))
            conn.execute(sql.SQL('INSERT INTO {} SELECT x, x % 1000 FROM generate_series(1, 400000) x').format(table))
            # 用独立的超时会话中断并发建索引：PG 会留下 indisvalid=false 的对象，
            # 且 COMMENT 还没写入 —— 正是没有所有权标记可证明归属的那种残留。
            interrupted = psycopg.connect(url, autocommit=True)
            try:
                interrupted.execute("SET statement_timeout = '20ms'")
                with pytest.raises(Exception):
                    interrupted.execute(
                        sql.SQL('CREATE INDEX CONCURRENTLY {} ON {} (ref)').format(sql.Identifier(name), table)
                    )
            finally:
                interrupted.close()
            state = conn.execute(
                'SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(%s)',
                (f'{target_schema}.{name}',),
            ).fetchone()
            assert state == (False,)

            async def run():
                async with IndexDDL('postgresql', sink) as ddl:
                    assert not await ddl.drop_invalid(target_schema, 'wide', 'unrelated_name')
                    assert await ddl.drop_invalid(target_schema, 'wide', name)

            asyncio.run(run())
            assert conn.execute(
                'SELECT count(*) FROM pg_index WHERE indexrelid = to_regclass(%s)',
                (f'{target_schema}.{name}',),
            ).fetchone() == (0,)
        finally:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(target_schema)))


def test_catalog_bootstrap_and_recommendations_without_release_plan():
    """存量库：没有发布计划也能从目录补外键索引，并给出索引体检。"""
    from app.target_index_planning import bootstrap_target_indexes, recommend_target_indexes

    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式指定隔离 PostgreSQL 测试库')
    scope = f'idx_boot_{uuid4().hex[:10]}'
    target_schema = f'{scope}_target'
    runtime = PostgresRuntime(url, schema=scope)
    target = {'id': 9, 'target_type': 'postgresql',
              'config': {'schema': target_schema, 'index_maintenance': {'enabled': True}}}
    sink = PostgreSQLSink(target, connection_factory=lambda _target: psycopg.connect(url))
    with psycopg.connect(url, autocommit=True) as conn:
        try:
            runtime.initialize()
            queue = TargetIndexQueue(runtime.connection)
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(target_schema)))
            conn.execute(sql.SQL('CREATE TABLE {} (object_id text PRIMARY KEY)').format(
                sql.Identifier(target_schema, 'customers')))
            conn.execute(sql.SQL(
                'CREATE TABLE {} (object_id text PRIMARY KEY, customer_id text REFERENCES {}(object_id))'
            ).format(sql.Identifier(target_schema, 'orders'), sql.Identifier(target_schema, 'customers')))
            conn.execute(sql.SQL('CREATE TABLE {} (id bigint PRIMARY KEY)').format(
                sql.Identifier(target_schema, 'unrelated_business_table')))
            conn.execute(sql.SQL('INSERT INTO {} SELECT \'c\' || x FROM generate_series(1, 2000) x').format(
                sql.Identifier(target_schema, 'customers')))
            conn.execute(sql.SQL(
                'INSERT INTO {} SELECT \'o\' || x, \'c\' || (x % 2000 + 1) FROM generate_series(1, 60000) x'
            ).format(sql.Identifier(target_schema, 'orders')))
            conn.execute(sql.SQL('ANALYZE {}').format(sql.Identifier(target_schema, 'orders')))

            result = asyncio.run(bootstrap_target_indexes(queue, target, sink, project_id=1))
            assert result['queued'] is True, result
            assert result['tables'] == 2  # unrelated_business_table 不是平台表
            assert result['indexes'] == 1  # orders.customer_id
            job = queue.claim()
            assert job['payload']['prune'] is False
            reconciled = asyncio.run(reconcile_target_indexes(queue, job, sink))
            assert reconciled['status'] == 'completed', reconciled
            assert reconciled['counts'] == {'created': 1}
            names = {row[0] for row in conn.execute(
                'SELECT indexname FROM pg_indexes WHERE schemaname=%s', (target_schema,)).fetchall()}
            assert index_name('orders', ['customer_id']) in names

            report = asyncio.run(recommend_target_indexes(sink))
            assert report['tables'] == 2
            assert report['missing_primary_key'] == []
            assert report['missing_foreign_key'] == []  # 补过之后不再缺
            assert report['stats_supported'] is True
            assert all(item['table'] != 'unrelated_business_table' for item in report['unused'])
        finally:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(target_schema)))
            runtime.reset_schema()
            runtime.close()


def test_catalog_recognises_registered_legacy_tables():
    """老库对象表没有 object_id 时，靠平台自己的类登记表识别。"""
    from app.targets.sql.index_catalog import load_catalog, load_platform_tables

    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式指定隔离 PostgreSQL 测试库')
    scope = f'idx_legacy_{uuid4().hex[:10]}'
    target_schema = f'{scope}_target'
    target = {'id': 11, 'target_type': 'postgresql', 'config': {'schema': target_schema}}
    sink = PostgreSQLSink(target, connection_factory=lambda _target: psycopg.connect(url))
    with psycopg.connect(url, autocommit=True) as conn:
        try:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(target_schema)))
            # 历史非标准结构：没有 object_id 列
            conn.execute(sql.SQL('CREATE TABLE {} (id bigint PRIMARY KEY, customer_id bigint)').format(
                sql.Identifier(target_schema, 'legacy_objects')))
            conn.execute(sql.SQL('CREATE TABLE {} (id bigint PRIMARY KEY)').format(
                sql.Identifier(target_schema, 'other_system_table')))
            conn.execute(sql.SQL(
                'CREATE TABLE {} (metadata_key text PRIMARY KEY, metadata_value text NOT NULL)'
            ).format(sql.Identifier(target_schema, '_datagov_ontology_classes')))
            conn.execute(sql.SQL("INSERT INTO {} VALUES ('legacy_objects', '{{}}')").format(
                sql.Identifier(target_schema, '_datagov_ontology_classes')))

            async def run():
                async with IndexDDL('postgresql', sink) as ddl:
                    registered = await load_platform_tables(ddl, target_schema)
                    catalog = await load_catalog(ddl, target_schema)
                    return registered, catalog

            registered, catalog = asyncio.run(run())
            assert registered == {'legacy_objects'}
            assert set(catalog) == {'legacy_objects'}  # 同库别的系统的表不碰
            assert catalog['legacy_objects']['primary_key'] == ['id']
        finally:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(target_schema)))


def test_checkup_reports_missing_primary_key():
    """平台表缺主键时体检必须报出来：身份唯一性比索引性能更要紧。"""
    from app.target_index_planning import recommend_target_indexes

    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式指定隔离 PostgreSQL 测试库')
    scope = f'idx_pk_{uuid4().hex[:10]}'
    target_schema = f'{scope}_target'
    target = {'id': 12, 'target_type': 'postgresql', 'config': {'schema': target_schema}}
    sink = PostgreSQLSink(target, connection_factory=lambda _target: psycopg.connect(url))
    with psycopg.connect(url, autocommit=True) as conn:
        try:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(target_schema)))
            # 结构被外部改过：object_id 列还在，但主键被删了
            conn.execute(sql.SQL('CREATE TABLE {} (object_id text, customer_id text)').format(
                sql.Identifier(target_schema, 'orders')))
            report = asyncio.run(recommend_target_indexes(sink))
            assert report['tables'] == 1
            assert report['missing_primary_key'] == [{'table': 'orders', 'reason': 'primary_key_missing'}]
        finally:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(target_schema)))
