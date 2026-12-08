import assert from 'node:assert/strict'
import test from 'node:test'
import { syncProgressView, syncOverviewPercent, rowProgressPercent } from '../src/utils/syncProgress.js'

const active = (stage, status = 'running') => ({ status, steps: [{ result_payload: { progress_stage: stage } }] })

test('active list and projected step show the same extraction facts without guessing the denominator', () => {
  const summary = { processed_rows: 12, total_rows: 12, total_rows_known: false,
    llm_call_count: 7, cache_hits: 5, status: 'running' }
  const detail = syncProgressView(active({ key: 'source_write', extraction_progress: summary })).extraction
  assert.equal(detail, syncProgressView({ status: 'running', extraction_progress: summary }).extraction)
  assert.match(detail, /12 行.*模型调用 7 次.*复用 5 次/)
  assert.doesNotMatch(detail, /12 \/ 12/)
})

test('source estimate, staged output and target receipts count different units', () => {
  const view = syncProgressView(active({
    key: 'source_write', label: '读取并写入目标', source_rows_read: 32000,
    source_progress: { source_table: 'purchase_order', source_table_index: 1, source_table_total: 1,
      source_processed_rows: 32000, source_total_rows: 50000, source_total_estimated: true },
    record_progress: { objects: [{ processed: 28000, released: 500, synced: 12000 }], relations: [{ processed: 300, released: 0, synced: 0 }] },
  }))
  assert.equal(view.sourceRead, 32000)
  assert.deepEqual(view.sourceTable, { name: 'purchase_order', index: 1, count: 1, read: 32000, total: 50000, estimated: true })
  assert.deepEqual(view.staged, { objects: 28000, relations: 300 })
  assert.deepEqual(view.released, { objects: 500, relations: 0 })
  assert.deepEqual(view.written, { objects: 12000, relations: 0 })
})

test('latest worker substage and activity can be selected even before there are receipts', () => {
  const view = syncProgressView({ status: 'running', steps: [
    { summary: { progress_stage: { key: 'source_prepare', updated_at: '2026-12-03T16:00:00Z', record_progress: {} } } },
    { summary: { progress_stage: { key: 'relation_prepare', activity_at: '2026-12-03T16:02:00Z',
      relation_substage_label: '解析关系端点', source_rows_read: 50000, source_table: 'purchase_order' } }, result_payload: {} },
  ] })
  assert.equal(view.label, '解析关系端点')
  assert.equal(view.activityAt, '2026-12-03T16:02:00Z')
  assert.equal(view.sourceRead, 50000)
  assert.equal(view.sourceTable, null)
  assert.deepEqual(view.written, { objects: null, relations: null })
})

test('target totals exclude unknown receipts and source table estimates stay local', () => {
  const view = syncProgressView(active({
    key: 'source_prepare', source_progress: { source_table: 'old_source', source_processed_rows: 180, source_total_rows: 100 },
    record_progress: { objects: [{ processed: 120, synced: 80 }, { processed: 10, synced: null }] },
  }))
  assert.equal(view.sourceRead, null)
  assert.equal(view.sourceTable.read, 180)
  assert.equal(view.sourceTable.total, 100)
  assert.equal(view.staged.objects, 130)
  assert.equal(view.written.objects, null)
})

test('overall estimate uses the batch across targets and only success reaches 100', () => {
  assert.equal(syncOverviewPercent({ status: 'running', progress_percent: 75, batch_progress_percent: 73 }), 73)
  assert.equal(syncOverviewPercent({ status: 'running', progress_percent: 100 }), 99)
  assert.equal(syncOverviewPercent({ status: 'queued', progress_percent: 0 }), 0)
  assert.equal(syncOverviewPercent({ status: 'running' }), null)
  assert.equal(syncOverviewPercent({ status: 'completed', progress_percent: 100 }), 100)
  assert.equal(syncOverviewPercent({ status: 'failed', progress_percent: 15 }), null)
  assert.equal(syncOverviewPercent({ status: 'cancelled', progress_percent: 100 }), null)
})

test('fully staged records can have zero target receipts and an unknown fanout has no percentage', () => {
  assert.equal(rowProgressPercent(1974801, 1974801), 100)
  assert.equal(rowProgressPercent(1974800, 1974801), 99)
  assert.equal(rowProgressPercent(0, 1974801), 0)
  assert.equal(rowProgressPercent(null, 1974801), null)
  assert.equal(rowProgressPercent(1974801, null), null)
})
test('list and detail share the upstream page receipt, independent of staged rows', () => {
  const list = syncProgressView({ status: 'running', api_page: 2, api_rows_received: 200, api_source_total: 300 })
  const detail = syncProgressView(active({ key: 'source_prepare', source_rows_read: 100,
    source_progress: { api_page: 2, api_rows_received: 200, api_source_total: 300 } }))
  assert.equal(list.apiProgress, detail.apiProgress)
  assert.equal(list.apiProgress, 'API 第 2 页 · 上游已返回 200 / 300 行')
  assert.equal(detail.sourceRead, 100)
})
