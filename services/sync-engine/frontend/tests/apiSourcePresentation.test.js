import test from 'node:test'
import assert from 'node:assert/strict'
import { formatAppDateTime } from '../src/utils/time.js'
import { DEFAULT_API_SOURCE_ROW_LIMIT, apiSourceRunBody, parseApiSourceRowLimit } from '../src/utils/apiSourceRun.js'
import { apiSourceTime, apiDispatchTime, apiBindingPresentation, apiSourceError, apiSourceFailedReleaseCandidateId, apiSourceRetryable, policySourceBindings, sortApiSourcePolicies, sortApiSourceDispatches, matchesApiSourcePolicy, frozenSourceRows } from '../src/utils/apiSourcePresentation.js'

test('API 限量派发只接受 1–10000 的整数，普通派发不带请求体', () => {
  assert.equal(apiSourceRunBody(), undefined)
  assert.deepEqual(apiSourceRunBody(DEFAULT_API_SOURCE_ROW_LIMIT), { row_limit: 500 })
  assert.deepEqual(apiSourceRunBody('1'), { row_limit: 1 })
  assert.deepEqual(apiSourceRunBody(10000), { row_limit: 10000 })
  for (const invalid of ['', '  ', '1e3', '1.5', true, [], 0, -1, 10001, 1.5, NaN, Infinity]) {
    assert.equal(parseApiSourceRowLimit(invalid), null)
    assert.throws(() => apiSourceRunBody(invalid), RangeError)
  }
})

test('失败版本优先使用API投影字段并兼容旧payload', () => {
  assert.equal(apiSourceFailedReleaseCandidateId({ release_candidate_id: 150 }), '150')
  assert.equal(apiSourceFailedReleaseCandidateId({ release_payload: { scope_config: { release_candidate_id: 138 } } }), '138')
})

test('错误显示提取 message/code，旧 Python dict 保留技术详情，pending 错误可重试', () => {
  const oldDict = "{'detail': {'message': '源接口超时', 'code': 'api_timeout'}, 'trace': 'socket closed'}"
  assert.deepEqual(apiSourceError(oldDict), { message: '源接口超时', code: 'api_timeout', details: oldDict })
  assert.deepEqual(apiSourceError('{"message":"权限失效","code":"auth_expired"}'), {
    message: '权限失效', code: 'auth_expired', details: '{"message":"权限失效","code":"auth_expired"}',
  })
  assert.deepEqual(apiSourceError('源接口拒绝请求'), { message: '源接口拒绝请求', code: '', details: '' })
  assert.equal(apiSourceRetryable({ status: 'pending', error_message: '暂不可用' }), true)
  assert.equal(apiSourceRetryable({ status: 'pending' }), false)
  assert.equal(apiSourceRetryable({ status: 'failed', error_message: '失败' }), false)
  assert.equal(apiSourceFailedReleaseCandidateId({ release_payload: { scope_config: { release_candidate_id: 721 } } }), '721')
  assert.equal(apiSourceFailedReleaseCandidateId({ release_payload: { scope_config: { mapping_release_candidate_id: 999 } } }), null)
})

test('最近派发优先，从未派发按创建时间倒序且不修改输入', () => {
  const policies = [
    { id: 99, created_at: '2026-11-13T00:00:00Z' },
    { id: 2, created_at: '2026-11-14T00:00:00Z' },
    { id: 3, latest_dispatch: { scheduled_for: '2026-11-12T12:00:00Z' } },
    { id: 1, latest_dispatch: { scheduled_for: '2026-11-12T21:00:00+08:00' } },
  ]
  assert.deepEqual(sortApiSourcePolicies(policies).map(p => p.id), [1, 3, 2, 99])
  assert.deepEqual(policies.map(p => p.id), [99, 2, 3, 1])
  assert.deepEqual(sortApiSourcePolicies([{ id: 1 }, { id: 2 }]).map(p => p.id), [2, 1])
})

test('派发排序使用时间而非接口顺序；坏时间按编号稳定排序', () => {
  assert.deepEqual(sortApiSourceDispatches([
    { id: 1, scheduled_for: '2026-11-12T00:00:00' },
    { id: 2, created_at: '2026-11-13T00:00:00Z' },
    { id: 3, scheduled_for: 'bad' },
  ]).map(d => d.id), [2, 1, 3])
})

test('API UTC 无时区与显式 UTC/偏移时间显示同一北京时间', () => {
  const expected = formatAppDateTime('2026-11-13T07:30:00Z')
  assert.equal(formatAppDateTime(apiDispatchTime({ scheduled_for: '2026-11-13T07:30:00' })), expected)
  assert.equal(formatAppDateTime(apiSourceTime('2026-11-13T15:30:00+08:00')), expected)
  assert.equal(apiSourceTime('2026-11-13T07:30:00Z'), '2026-11-13T07:30:00Z')
  assert.equal(apiSourceTime(null), null)
})

const bindings = [
  { id: 11, datasource_id: 7, datasource_name: '明道', table_label: '会议', resource_name: 'worksheet', remote_resource_id: 'full-resource-aaa' },
  { id: 12, datasource_name: '明道', table_label: '会议', remote_resource_id: 'full-resource-bbb' },
]
test('多表、同名表保留完整来源和技术 ID，缺失绑定明确显示', () => {
  const rows = policySourceBindings({ resource_binding_ids: [11, '12', 13, 11] }, bindings)
  assert.equal(rows.length, 3)
  assert.equal(rows[0].label, '明道 · 会议')
  assert.ok(rows[0].technical.includes('full-resource-aaa'))
  assert.ok(rows[1].technical.includes('full-resource-bbb'))
  assert.equal(rows[2].label, '绑定 #13（来源信息不可用）')
  assert.equal(policySourceBindings({ resource_binding_id: '11' }, bindings)[0].id, '11')
  assert.equal(apiBindingPresentation({ id: 5 }).label, '未知数据来源 · 绑定 #5')
})

test('搜索覆盖策略编号、批次、业务表和完整技术 ID', () => {
  const policy = { id: 24, name: '定时同步', resource_binding_ids: [11, 12], latest_dispatch: { release_batch_id: 321 } }
  for (const query of ['24', '321', '会议', '明道', 'FULL-resource-bbb', 'worksheet', '']) {
    assert.equal(matchesApiSourcePolicy(policy, bindings, query), true, query)
  }
  assert.equal(matchesApiSourcePolicy(policy, bindings, '不存在'), false)
})

test('冻结来源优先使用发布计划 source_tables，保留跨源同名及不同扫描，完整身份去重', () => {
  const source = { datasource_id: 7, datasource_name: '历史源', table_name: 'orders', table_label: '订单', resource_binding_id: 11, scan_id: 'scan-a' }
  const record = {
    source_tables: [source, { ...source }, { ...source, datasource_id: 8 }, { ...source, scan_id: 'scan-b' }],
    scope_config: { api_source_sync: { resources: [{ binding_id: 99, resource_id: 'new' }] } },
    resources: [{ binding_id: 100, resource_id: 'current' }],
  }
  const before = structuredClone(record)
  const rows = frozenSourceRows(record)
  assert.equal(rows.length, 3)
  assert.deepEqual(rows[0], {
    datasourceName: '历史源', tableLabel: '订单', tableName: 'orders', bindingId: '11', resourceId: '', datasourceId: '7', key: rows[0].key,
  })
  assert.equal(new Set(rows.map(row => row.key)).size, 3)
  assert.deepEqual(record, before)
})

test('冻结 scope resources 保留多源与明确配对，补齐资源及绑定数组但不猜对应关系', () => {
  const rows = frozenSourceRows({
    source_tables: [],
    scope_config: { api_source_sync: {
      resources: [
        { datasource_id: 7, binding_id: 11, resource_id: 'r1', table_label: '订单' },
        { datasource_id: 8, binding_id: 12, resource_id: 'r1', table_label: '订单' },
        { datasource_id: '7', binding_id: '11', resource_id: 'r1', table_label: '订单' },
      ],
      resource_ids: ['r1', 'r2', 'r2'], binding_ids: [11, 12, 13],
    } },
    resources: [{ resource_id: 'ignored' }],
  })
  assert.equal(rows.length, 4)
  assert.deepEqual(rows.map(row => row.datasourceName), ['数据来源 #7', '数据来源 #8', '未知数据来源', '未知数据来源'])
  assert.deepEqual(rows.map(row => [row.bindingId, row.resourceId]), [['11', 'r1'], ['12', 'r1'], ['', 'r2'], ['13', '']])
  assert.equal(rows[2].tableLabel, '')
  assert.equal(rows[2].tableName, '资源 r2')
})

test('API dispatch 自身冻结 resources 和资源 ID 回退，技术 ID 不冒充业务 label', () => {
  const rows = frozenSourceRows({
    scope_config: { api_source_sync: {} }, datasource_id: 9,
    resources: [{ binding_id: 21, remote_resource_id: 'full-resource-id', table_name: 'orders' }],
    resource_ids: ['full-resource-id', 'other'], resource_binding_ids: [21, 22],
    bindings: [{ id: 22, table_label: '当前名称不得填入历史' }],
  })
  assert.equal(rows.length, 3)
  assert.deepEqual(rows.map(row => row.tableLabel), ['', '', ''])
  assert.deepEqual(rows.map(row => row.tableName), ['orders', '资源 other', '绑定 #22'])
  assert.ok(rows.every(row => row.datasourceName === '数据来源 #9'))
  assert.equal(rows[0].resourceId, 'full-resource-id')
})

test('冻结来源支持旧单资源字段、仅 ID 历史及空/损坏输入', () => {
  assert.deepEqual(frozenSourceRows({ resource_id: 'r1', resource_binding_id: 11 }).map(row => [row.resourceId, row.bindingId]), [['r1', '11']])
  assert.deepEqual(frozenSourceRows({ resource_ids: ['r1', 'r2'] }).map(row => row.resourceId), ['r1', 'r2'])
  for (const record of [undefined, null, {}, { source_tables: [null, {}, 'bad'], resources: 'bad', resource_ids: 'bad' }]) {
    assert.deepEqual(frozenSourceRows(record), [])
  }
})
