from app.pipeline.mapping_ir import MappingIRExecutor
from app.publication.quality import resolve_publication_plan_quality
from tests.test_mapping_source_identity import _plan


def test_mixed_plan_skips_unusable_classes_and_dependent_relation():
    plan = _plan()
    plan['ontology']['classes'].append({'class_name': 'C'})
    plan['ontology']['relationships'].append({'relationship_key': 'a_b', 'from_class': 'A', 'to_class': 'B'})
    plan['quality_policy'] = {'data_sync_skips': [{'code': 'invalid_platform_identity', 'class_name': 'A', 'message': 'A lacks a usable physical identity'}]}
    plan['mapping']['rules'][0]['status'] = 'draft'
    resolution = resolve_publication_plan_quality(plan)
    assert resolution['ready']
    assert resolution['skip_scope']['classes'] == ['A', 'C']
    assert resolution['skip_scope']['relationships'] == ['a_b']
    assert resolve_publication_plan_quality(plan, materializes_data=False)['execution_skips'] == []
    assert MappingIRExecutor(plan).materializing_class_names() == ['B']


def test_preflight_projects_unique_scoped_skips_without_changing_execution_scope():
    from copy import deepcopy
    from app.publication.quality import publication_preflight_warnings

    plan = _plan()
    plan['ontology']['classes'].append({'class_name': 'C', 'class_alias': '退货单'})
    plan['ontology']['relationships'] = [
        {'relationship_key': 'a_b', 'edge_alias': '关联明细', 'from_class': 'A', 'to_class': 'B'},
        {'relationship_key': 'a_c', 'edge_alias': '发生退货', 'from_class': 'A', 'to_class': 'C',
         'relationship_definition': {'realization': 'deferred'}},
        {'relationship_key': 'c_c', 'edge_alias': '退货记录', 'from_class': 'C', 'to_class': 'C'},
    ]
    source = {'code': 'source_data_revision_missing', 'datasource_id': 7, 'table_name': 'orders',
              'message': '来源 7.orders 缺少修订号。'}
    other_source = {**source, 'datasource_id': 8, 'message': '来源 8.orders 缺少修订号。'}
    plan['quality_policy'] = {
        'unavailable_source_tables': [source, other_source],
        'data_sync_skips': [
            {**source, 'level': 'attribute', 'class_name': 'A', 'field_name': 'amount'},
            {**source, 'level': 'relationship', 'relationship_key': 'a_b'},
            {**other_source, 'level': 'attribute', 'class_name': 'A', 'field_name': 'price'},
        ],
    }
    resolution = resolve_publication_plan_quality(plan)
    frozen_resolution = deepcopy(resolution)
    warnings = publication_preflight_warnings(plan, resolution, data_scope={'selected_classes': ['A']})
    source_warnings = [warning for warning in warnings if warning['code'] == source['code']]
    assert [(warning['datasource_id'], warning['table_name']) for warning in source_warnings] == [(7, 'orders'), (8, 'orders')]
    assert source_warnings[0]['affected_relationships'] == [{'relationship_key': 'a_b', 'relationship_title': '关联明细'}]
    assert source_warnings[0]['affected_attributes'] == [{'class_name': 'A', 'field_name': 'amount'}]
    assert source_warnings[1]['affected_attributes'] == [{'class_name': 'A', 'field_name': 'price'}]
    assert '来源 7.orders 缺少修订号。' in source_warnings[0]['message']
    assert [(warning['relationship_key'], warning['relationship_title'], warning['code'])
            for warning in warnings if warning.get('relationship_key')] == [
        ('a_c', '发生退货', 'relationship_instances_skipped'),
    ]
    assert resolution == frozen_resolution
    # 暂缓物化关系不是执行缺口，即使它的端点对象被跳过也不产生关系级 skip。
    assert resolution['skip_scope']['relationships'] == ['a_b', 'c_c']


def test_preflight_relationship_warning_explains_actual_realization():
    from app.publication.quality import publication_preflight_warnings

    plan = _plan()
    plan['ontology']['relationships'] = [
        {'relationship_key': 'a_b', 'edge_alias': '包含明细', 'from_class': 'A', 'to_class': 'B',
         'relationship_definition': {'realization': 'materialize'}, 'relationship_compilation': {
             'dependencies': [{'code': 'mapping_required', 'message': '连接属性尚缺字段映射。'}],
         }},
        {'relationship_key': 'b_a', 'edge_alias': '参考订单', 'from_class': 'B', 'to_class': 'A',
         'relationship_definition': {'realization': 'semantic_only'}},
    ]
    resolution = resolve_publication_plan_quality(plan)
    warnings = publication_preflight_warnings(plan, resolution, data_scope={'selected_classes': ['A']})
    assert [(warning['relationship_title'], warning['reason_code']) for warning in warnings] == [
        ('包含明细', 'relationship_binding_not_ready'), ('参考订单', 'relationship_semantic_only'),
    ]
    assert '连接属性尚缺字段映射。' in warnings[0]['message']
    assert '仅用于语义建模' in warnings[1]['message']
    assert publication_preflight_warnings(plan, resolution, data_scope=None) == []
    assert publication_preflight_warnings(plan, resolution, data_scope={'selected_classes': ['A']},
                                          include_related_classes=False) == []


def test_mapping_skip_only_omits_bad_attribute():
    plan = _plan()
    plan['quality_policy'] = {'data_sync_skips': [
        {'level': 'attribute', 'code': 'mapping_conflict', 'class_name': 'A', 'field_name': 'amount'},
    ]}
    plan['mapping']['rules'][0]['status'] = 'draft'
    executor = MappingIRExecutor(plan)
    assert executor.materializing_class_names() == ['A', 'B']
    result = executor.transform_row(scan_id='a', row_index=0, row={'id': '1', 'amount': 3})
    assert result.objects[0].object_id == 'ns_A:1'
    assert 'amount' not in result.objects[0].values


def test_preflight_excludes_unusable_instances_and_their_relations():
    from app.main import build_onn_data_scope

    plan = _plan()
    plan['ontology']['classes'][0]['identity_rule']['id_expression'] = ''
    assert build_onn_data_scope(plan, ['A'], {})['effective_selected_classes'] == []
    assert build_onn_data_scope(plan, [], {})['effective_selected_classes'] == ['B']


async def _run_empty_scope():
    from unittest.mock import Mock
    from app.pipeline.orchestrator import PipelineOrchestrator
    from tests.test_pipeline_orchestrator import _plan as pipeline_plan, _refresh_plan_checksum

    plan = pipeline_plan()
    plan['ontology']['classes'][0]['identity_rule']['id_expression'] = ''
    sink = Mock(capabilities={}, side_effect=AssertionError('目标不得打开'))
    reader = Mock(side_effect=AssertionError('来源不得读取'))
    result = await PipelineOrchestrator(repository=Mock(), source_reader_factory=reader).execute(
        plan=_refresh_plan_checksum(plan), run_id='empty-with-receipt', release_batch_id=None, sink=sink,
    )
    assert result['code'] == 'no_executable_data_scope'
    assert result['execution_skips'][0]['code'] == 'missing_identity_rule'
    sink.open.assert_not_called()
    sink.finish.assert_not_called()
    reader.assert_not_called()


def test_all_classes_skipped_never_open_destructive_sink():
    import asyncio

    asyncio.run(_run_empty_scope())


def test_partial_plan_writes_healthy_objects_and_disables_destructive_reconciliation():
    import asyncio
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    from tests.test_pipeline_orchestrator import FakeSourceReader, RecordingSink, _plan as pipeline_plan, _refresh_plan_checksum, _runtime

    class Sink(RecordingSink):
        async def open(self, context):
            assert context.suppress_destructive_ddl is True

    plan = pipeline_plan()
    plan['ontology']['classes'].append({'class_name': 'Ghost'})
    sink = Sink()
    runtime = _runtime()
    try:
        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection), source_reader_factory=lambda _: FakeSourceReader(),
        ).execute(plan=_refresh_plan_checksum(plan), run_id='partial-write', release_batch_id=100, sink=sink))
        assert result['write_outcome'] == 'completed_with_skips'
        assert result['objects_written'] == 2
        assert [item['class_name'] for item in result['execution_skips']] == ['Ghost']
        assert {row['class_name'] for batch in sink.object_batches for row in batch} == {'Customer'}
    finally:
        runtime.drop_schema()
        runtime.close()
