import test from 'node:test'
import assert from 'node:assert/strict'
import { runCounts, runWriteNotice, runSchemaOperationErrors } from '../src/utils/syncRunAccounting.js'

test('real 9653 failed terminal flat payload retains 12000 committed objects', () => {
  const run = { status: 'failed', steps: [{ status: 'failed', summary: { message: 'ValueError: string data too large' },
    result_payload: { batch_id: 9653, status: 'failed', written: 12000, object_written: 12000, relation_written: 0, failed: 0, failed_records: 0 } }] }
  assert.deepEqual(runCounts(run), { objects: 12000, relations: 0, published: 0, failures: 0 })
  assert.match(runWriteNotice(run), /已确认写入 12000 个对象、0 个关系，已提交的数据保留/)
})

test('explicit acknowledgement zero is authoritative and attempted failures are not writes', () => {
  const run = { status: 'failed', steps: [{ result_payload: { record_counts: { objects_written: 0, relations_written: 0, failure_count: 4 },
    class_progresses: [{ class_type: 'object', processed_rows: 4, failed_rows: 4 }] } }] }
  assert.deepEqual(runCounts(run), { objects: 0, relations: 0, published: 0, failures: 4 })
  assert.equal(runWriteNotice(run), '')
})

test('missing receipts contribute zero without hiding other acknowledged writes', () => {
  assert.equal(runCounts({ steps: [{ result_payload: { class_progresses: [{ class_type: 'object', processed_rows: 10, failed_rows: 3 }] } }] }).objects, 0)
  const run = { status: 'failed', error_message: '连接目标超时', class_progresses: [
    { class_type: 'object', synced_rows: null }, { class_type: 'object', synced_rows: 7 },
  ] }
  assert.equal(runCounts(run).objects, 7)
  assert.match(runWriteNotice(run), /已确认写入 7 个对象.*连接目标超时/)
})

test('unknown commit exposes only acknowledged lower bound and multiple target counters sum once', () => {
  const run = { status: 'failed', steps: [{ result_payload: { tasks: [
    { runtime_summary: { record_counts: { objects_written: 10, relations_written: 2 }, write_outcome: 'commit_unknown', counts_scope: 'acknowledged_lower_bound' } },
    { runtime_summary: { record_counts: { objects_written: 4, relations_written: 1 }, partial_commit: true } },
  ], results: [{ summary: { record_counts: { objects_written: 10, relations_written: 2 } } }] } }] }
  assert.deepEqual(runCounts(run), { objects: 14, relations: 3, published: 0, failures: 0 })
  assert.match(runWriteNotice(run), /至少写入 14 个对象、3 个关系；部分提交结果尚未确认/)
})

test('actual 335 complete DDL diagnostics prove zero failed data rows without changing diagnostic total', () => {
  const payload = { tasks: [{ runtime_summary: { record_counts: { objects_written: 75555, relations_written: 218166, failure_count: 28 } } }],
    data_quality_bypass: { failure_count: 28, records: Array.from({ length: 28 }, () => ({ code: 'target_schema_error', row_index: 0, message: 'Invalid constraint name' })) } }
  const run = { status: 'completed', steps: [{ result_payload: payload }] }
  assert.equal(runCounts(run).failures, 0)
  assert.equal(runSchemaOperationErrors(run).count, 28)
  assert.equal(runSchemaOperationErrors(run).records.length, 28)
  assert.equal(payload.tasks[0].runtime_summary.record_counts.failure_count, 28)
  payload.data_quality_bypass.records = payload.data_quality_bypass.records.slice(0, 2)
  assert.equal(runCounts(run).failures, 28) // Incomplete legacy evidence cannot imply zero.
})
