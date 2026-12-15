"""Relation reconciliation with real PostgreSQL staging and target tables."""
from copy import deepcopy
from decimal import Decimal
import os
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from app.database import PostgresRuntime
from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.staging import PipelineStageRepository
from app.sync_io_metrics import collect_sync_io, io_snapshot
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.model import relation_rid_column
from test_pipeline_orchestrator import _order_station_plan, _refresh_plan_checksum


def test_recover_mixed_pending_edges_by_scope_in_one_transaction():
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("需要显式隔离 PostgreSQL 测试库")
    with psycopg.connect(url) as conn:
        assert conn.execute("SELECT current_database()").fetchone()[0].startswith("datagov_sync_fix_test_")
    control = PostgresRuntime(url, schema=f"pending_io_{uuid4().hex[:12]}")
    try:
        control.initialize()
        repo = PipelineStageRepository(control.connection)
        scopes = [(127, "pg-a", "ns"), (127, "pg-b", "ns"), (128, "pg-a", "ns"), (127, "pg-a", "other")]
        with control.connection() as conn:
            for scope in scopes:
                conn.execute("""
                    insert into pipeline_relation_target_baselines
                    (project_id,target_key,namespace,relationship_key,identity_hash,edge_name,from_class,to_class,
                     from_id,to_id,datasource_id,table_name,row_index,pending)
                    select ?,?,?,'rel',i::text,'rel','A','B','a'||i,'b'||i,1,'tab',i,i<>5
                    from generate_series(1,600) i""", scope)
        edges = [{"relationship_key": "rel", "identity_hash": str(i)} for i in range(1, 601)]
        with collect_sync_io():
            repo.resolve_pending_target_relation_edges(project_id=127, target_key="pg-a", namespace="ns",
                                                       edges=edges, presence=[i % 2 == 0 for i in range(1, 601)])
            assert io_snapshot()["control_ledger"]["calls"] == 1
        with control.connection() as conn:
            for scope in scopes:
                row = conn.execute("""
                    select count(*) as total,count(*) filter(where pending) as pending
                    from pipeline_relation_target_baselines where project_id=? and target_key=? and namespace=?
                    """, scope).fetchone()
                assert (row["total"], row["pending"]) == ((301, 0) if scope == scopes[0] else (600, 599))
    finally:
        control.drop_schema()
        control.close()


@pytest.mark.asyncio
async def test_partial_publication_writes_unverified_rules_to_postgres():
    from app.main import build_onn_data_scope
    from app.publication.contracts import validate_publication_plan
    from app.publication.quality import resolve_publication_plan_quality
    from test_publication_plan_contract import published_candidate_plan

    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式隔离 PostgreSQL 测试库')
    with psycopg.connect(url) as conn:
        assert conn.execute('SELECT current_database()').fetchone()[0].startswith('datagov_sync_fix_test_')
    suffix = uuid4().hex[:12]
    control_schema, target_schema = f'partial_control_{suffix}', f'partial_target_{suffix}'
    control = PostgresRuntime(url, schema=control_schema)
    plan = _order_station_plan()
    plan['ontology']['classes'][0]['attributes'] = [{'field_name': 'label', 'data_type': 'decimal'}]
    plan['ontology']['classes'][1]['attributes'] = [{'field_name': 'name', 'data_type': 'string'}]
    plan['ontology']['classes'].append({
        'class_name': 'Unscanned', 'identity_rule': {'primary_source_table': 'unscanned',
        'id_expression': '{namespace}_Unscanned:{unscanned.id}'},
    })
    plan['ontology']['sql_relation_projection_contract'] = 'relationship-rid/v2'
    relation = plan['ontology']['relationships'][0]
    relation.update(cardinality='many_to_one', materialization_status='pending', evidence_refs=[])
    rule = plan['mapping']['rules'][0]
    rule['validation_summary'] = {'status': 'not_run'}
    rule['mapping_ir']['execution_plan'] = [{'type': 'type_cast', 'params': {'target_type': 'decimal'}}]
    rule['mapping_ir']['validation_policy'] = {'required_before_publish': True}
    plan['quality_policy']['blocking_issues'] = [{'code': 'mapping_rule_dry_run_required'},
                                                 {'code': 'relationship_materialization_not_validated'}]
    published = published_candidate_plan()
    plan['ontology'].update({key: value for key, value in published['ontology'].items()
                             if key in published['version_binding']})
    binding = {**published['version_binding'], **{
        key: plan['ontology'][key]
        for key in ('semantic_revision_hash', 'mapping_bundle_hash') if key in plan['ontology']
    }}
    plan.update(binding, version_binding=binding)
    _refresh_plan_checksum(plan)
    validate_publication_plan(plan, require_published_candidate=True)
    quality = resolve_publication_plan_quality(plan)
    assert quality['ready'] and len(quality['warnings']) >= 2
    scope = build_onn_data_scope(plan, ['Order', 'DeliveryStation', 'Unscanned'], None)
    assert scope['effective_selected_classes'] == ['Order', 'DeliveryStation']
    assert scope['source_scan_missing_classes'] == ['Unscanned']
    assert build_onn_data_scope(plan, ['Unscanned'], None)['effective_selected_classes'] == []

    class Source:
        def iter_rows(self, **kwargs):
            yield {'row_index': 0, 'data': {'order_id': 'O1', 'station_id': 'S1',
                                            'order_label': '12.50', 'station_name': 'S1'}}

    sink = PostgreSQLSink({'id': 1, 'config': {'schema': target_schema, 'ddl_mode': 'auto'}},
                          connection_factory=lambda _: psycopg.connect(url))
    try:
        control.initialize()
        result = await PipelineOrchestrator(repository=PipelineStageRepository(control.connection),
                                            source_reader_factory=lambda _: Source()).execute(
            plan=plan, run_id='partial-publication', release_batch_id=None, sink=sink,
            sync_scope={'selected_classes': scope['effective_selected_classes']},
        )
        assert result['objects_written'] == 2 and result['relations_written'] == 1
        with psycopg.connect(url) as conn:
            assert conn.execute(sql.SQL('SELECT label, {} FROM {}."order"').format(
                sql.Identifier(relation_rid_column(relation['relationship_key'])), sql.Identifier(target_schema),
            )).fetchall() == [(Decimal('12.50'), 'sales_DeliveryStation:S1')]
            assert conn.execute(sql.SQL('SELECT count(*) FROM {}.unscanned').format(
                sql.Identifier(target_schema),
            )).fetchone() == (0,)
    finally:
        await sink.abort(RuntimeError('测试结束'))
        with psycopg.connect(url) as conn:
            for schema in (target_schema, control_schema):
                conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))


@pytest.mark.asyncio
@pytest.mark.parametrize('first_write', ['success', 'interrupted', 'skipped', 'control_commit_gap', 'abandoned_batch'])
async def test_completed_bootstrap_baseline_survives_staging_cleanup_and_drives_incremental_delete(first_write, monkeypatch):
    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式隔离 PostgreSQL 测试库')
    with psycopg.connect(url) as conn:
        assert conn.execute('SELECT current_database()').fetchone()[0].startswith('datagov_sync_fix_test_')
    suffix = uuid4().hex[:12]
    control = PostgresRuntime(url, schema=f'relation_baseline_{suffix}')
    schema = f'relation_target_{suffix}'
    target = {'id': 1, 'config': {'schema': schema, 'ddl_mode': 'auto'}}
    control.initialize()
    repo = PipelineStageRepository(control.connection)
    plan = _order_station_plan()
    for entity in plan['ontology']['classes']:
        field = 'label' if entity['class_name'] == 'Order' else 'name'
        entity['attributes'] = [{'field_name': field, 'data_type': 'string'}]
    relation = plan['ontology']['relationships'][0]
    relation['cardinality'] = 'many_to_one'
    plan['ontology']['sql_relation_projection_contract'] = 'relationship-rid/v2'
    plan['sources'].append({'scan_id': 'unrelated', 'datasource_id': 8,
                            'table_name': 'unrelated', 'storage': 'postgresql_view'})
    _refresh_plan_checksum(plan)

    class Source:
        def __init__(self, station, deleted):
            self.station = station
            self.deleted = deleted

        def iter_rows(self, **kwargs):
            stations = self.station if isinstance(self.station, tuple) else (self.station, 'S1')
            for index, (order, station) in enumerate(zip(('O1', 'O2')[:len(stations)], stations, strict=True)):
                yield {'row_index': index, 'row_key': order, 'row_state': 'deleted' if self.deleted else 'active',
                       'data': {'order_id': order, 'station_id': station,
                                                    'order_label': order, 'station_name': station}}

    async def run(run_id, execution, station, *, fail_after_commit=False, skip_second=False, deleted=False, **kwargs):
        sink = PostgreSQLSink(target, connection_factory=lambda _: psycopg.connect(url))
        if fail_after_commit or skip_second:
            original = sink.write_relations
            writes = 0

            async def interrupt(records):
                nonlocal writes
                writes += 1
                if writes == 2:
                    if skip_second:
                        raise psycopg.errors.CheckViolation('relation row rejected')
                    raise RuntimeError('relation transport interrupted')
                await original(records)

            sink.write_relations = interrupt
        try:
            return await PipelineOrchestrator(repository=repo, source_reader_factory=lambda _: Source(station, deleted),
                reconcile_target_relations=True, sink_batch_size=1).execute(plan=execution, run_id=run_id,
                    release_batch_id=kwargs.pop('release_batch_id', None), sink=sink, **kwargs)
        finally:
            await sink.abort(RuntimeError('测试结束'))

    def readback():
        with psycopg.connect(url) as conn:
            return conn.execute(sql.SQL('SELECT object_id, {} FROM {}."order" ORDER BY 1').format(
                sql.Identifier(relation_rid_column(relation['relationship_key'])), sql.Identifier(schema),
            )).fetchall()

    try:
        if first_write != 'success':
            if first_write == 'interrupted':
                with pytest.raises(RuntimeError, match='relation transport interrupted'):
                    await run('partial', plan, ('S2', 'S3'), fail_after_commit=True)
            elif first_write in {'control_commit_gap', 'abandoned_batch'}:
                original_record = repo.record_committed_relation_edges

                def fail_record(**kwargs):
                    if kwargs.get('pending'):
                        return original_record(**kwargs)
                    raise psycopg.errors.CheckViolation('control ledger rejected write')

                with monkeypatch.context() as patch:
                    patch.setattr(repo, 'record_committed_relation_edges', fail_record)
                    with pytest.raises(RuntimeError, match='控制库记账失败') as failure:
                        await run('partial', plan, ('S2', 'S3'))
                    assert failure.value.target_write_progress['uncheckpointed_relations_written'] == 1
                    io = failure.value.pipeline_result['performance_metrics']['io']
                    assert all(io[key]['calls'] > 0 for key in
                               ('target_write', 'target_readback', 'target_commit', 'control_ledger'))
                assert sum(peer is not None for _, peer in readback()) == 1
                with control.connection() as connection:
                    pending = connection.execute('select pending from pipeline_relation_target_baselines').fetchall()
                    assert [row['pending'] for row in pending] == [True]
                if first_write == 'control_commit_gap':
                    recovered = await run('partial', plan, ('S2', 'S3'))
                    assert recovered['relations_written'] == 2
                    assert recovered['relations_deleted'] == 0
            else:
                partial = await run('partial', plan, ('S2', 'S3'), skip_second=True)
                assert partial['write_outcome'] == 'completed_with_skips'
            with control.connection() as connection:
                recorded = connection.execute(
                    'select from_id,to_id from pipeline_relation_target_baselines where pending=? order by from_id',
                    (first_write == 'abandoned_batch',),
                ).fetchall()
            assert len(recorded) == (2 if first_write == 'control_commit_gap' else 1)
            assert [(item['from_id'], item['to_id']) for item in recorded] == [pair for pair in readback() if pair[1]]
        bootstrap = await run('baseline', plan, 'S1')
        io = bootstrap['performance_metrics']['io']
        assert all(io[key]['calls'] > 0 and io[key]['seconds'] >= 0 for key in
                   ('target_write', 'target_readback', 'target_commit', 'control_ledger'))
        assert bootstrap['relations_deleted'] == {'success': 0, 'control_commit_gap': 2}.get(first_write, 1)
        assert not list(repo.iter_relations(run_id='baseline'))
        assert readback() == [('sales_Order:O1', 'sales_DeliveryStation:S1'),
                              ('sales_Order:O2', 'sales_DeliveryStation:S1')]
        if first_write == 'success':
            grouped = deepcopy(plan)
            grouped['sources'][0]['materialization_scope'] = {'absence_is_delete_evidence': False}
            _refresh_plan_checksum(grouped)
            selected = await run('selected-group', grouped, ('S1',), release_batch_id=987)
            assert selected['relations_written'] == 1
            assert selected['relations_deleted'] == 0
            assert readback() == [('sales_Order:O1', 'sales_DeliveryStation:S1'),
                                  ('sales_Order:O2', 'sales_DeliveryStation:S1')]
            assert await run('selected-group', grouped, ('S1',), release_batch_id=987) == selected
        refresh = deepcopy(plan)
        refresh['release_scope'] = {'scope_type': 'incremental', 'change_set_id': 'fixture-refresh',
            'source_tables': ['customers'], 'full_refresh_datasource_ids': [7],
            'lineage_source_baseline': deepcopy(plan['sources'])}
        refresh['sources'] = [scan for scan in refresh['sources'] if scan['datasource_id'] == 7]
        refresh = _refresh_plan_checksum(refresh)
        limited = await run('limited', refresh, 'S1', sync_scope={'class_row_limits': {'Order': 1}})
        assert limited['relations_deleted'] == 0
        assert readback() == [('sales_Order:O1', 'sales_DeliveryStation:S1'),
                              ('sales_Order:O2', 'sales_DeliveryStation:S1')]
        result = await run('refresh', refresh, 'S2')
        assert result['relations_deleted'] == 1
        assert readback() == [('sales_Order:O1', 'sales_DeliveryStation:S2'),
                              ('sales_Order:O2', 'sales_DeliveryStation:S1')]
        assert not list(repo.iter_relations(run_id='refresh'))
        result = await run('second-refresh', refresh, 'S1')
        assert result['relations_deleted'] == 1
        assert readback() == [('sales_Order:O1', 'sales_DeliveryStation:S1'),
                              ('sales_Order:O2', 'sales_DeliveryStation:S1')]
        if first_write == 'success':
            target['config']['sync_execution_policy'] = {'delete_mode': 'tombstone'}
            delta = deepcopy(refresh)
            delta['sources'][0].update(materialization_scope={'absence_is_delete_evidence':False},
                target_delete_evidence={'deleted_row_count':1, 'include_keys':['O1']})
            _refresh_plan_checksum(delta)
            explicit = await run('selected-explicit-delete', delta, ('S1',), deleted=True)
            assert explicit['relations_deleted'] == 1
            assert readback() == [('sales_Order:O1', None), ('sales_Order:O2', 'sales_DeliveryStation:S1')]
    finally:
        control.drop_schema()
        control.close()
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
