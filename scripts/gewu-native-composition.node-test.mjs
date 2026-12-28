import test from 'node:test'
import assert from 'node:assert/strict'
import { execute } from '../skills/zh/ontoplato-gewu-modeling/scripts/modeling.mjs'

const env = {
  ONTOMATO_SESSION_ID: 'fixture', ONTOMATO_RUN_ID: 'fixture-run',
  ONTOMATO_WORKBENCH_URL: 'http://fixture.invalid/sessions/fixture/business/workbench',
  ONTOMATO_EXECUTION_CALLBACK: 'synthetic-only',
}
const fingerprint = 'b'.repeat(64)
const digest = 'c'.repeat(64)
const plan = {
  version: 2, kind: 'union', target: 'channel_store',
  sources: ['12::meituan_store', '13::mp_store'], key_fields: ['channel_store_key'],
  columns: [{ name: 'channel_store_key', inputs: ['store_id', 'shop_id'], target: 'store_key' }],
}
const logical = {
  ontologyId: 9, composition_target: 'channel_store', composition_plan: plan,
  key_fields: ['channel_store_key'], replace_existing_mappings: false,
}
const snapshot = { kind: 'union', name: 'channel_stores_merged', key_fields: ['store_id'],
  sources: [{ datasource_id: 12, table_name: 'meituan_store' }, { datasource_id: 13, table_name: 'mp_store' }],
  columns: [{ name: 'store_id', inputs: [{ field: 'store_id' }, { field: 'shop_id' }] }] }

function callback({ pending = false, logicalOutcome = 'applied' } = {}) {
  const calls = []
  let submittedOperation
  const request = async (url, options) => {
    assert.equal(new URL(url).hostname, 'fixture.invalid')
    const body = JSON.parse(options.body)
    calls.push({ url, body })
    if (url.endsWith('/read')) {
      if (body.operationId === 'modeling.gewu_sourceOverview') return Response.json({
        kind: 'json', value: { projectId: 7, ontologyId: 9, sources: [] },
      })
      if (body.operationId === 'canvas.gewu_previewCanvasCompositionDataset') {
        assert.deepEqual(body.call.input.args, [snapshot])
        return Response.json({ kind: 'json', value: { result_fingerprint: fingerprint, row_count: 18 } })
      }
      assert.deepEqual([body.operationId, body.call.input.args], [
        'modeling.gewu_previewObjectComposition',
        [{ ontology_id: 9, composition_target: logical.composition_target, composition_plan: plan,
          key_fields: logical.key_fields, replace_existing_mappings: false }],
      ])
      return Response.json({ kind: 'json', value: {
        success: true, outcome: 'preview_only',
        feedback: { plan_digest: digest, preview_plan_digest: fingerprint, key_fields: ['channel_store_key'] },
      } })
    }
    if (url.endsWith('/intents')) {
      submittedOperation = body.operationId
      return Response.json({
        operationId: body.operationId, intentId: 'fixture-intent', autoMode: !pending,
        ...(pending ? { questionId: 'fixture-question' } : {}),
      })
    }
    assert.ok(url.endsWith('/intents/fixture-intent/dispatch'))
    const logicalResult = logicalOutcome === 'needs_confirmation' ? {
      success: true, outcome: 'needs_confirmation', target: 'channel_store', plan_digest: digest,
      stale_mapping_keys: ['map_store_old'], requires_existing_mapping_replacement: true,
      effects: { logical_plan: 'saved', existing_mappings: 'active', replacement: 'awaiting_confirmation' },
      message: '逻辑合并已保存；替换已有直接映射需要用户确认。',
    } : {
      success: true, op: 'materialize_object_composition', outcome: 'applied', target: 'channel_store',
      plan_digest: digest, identity_rule: { strategy: 'multi_table_merge' }, mapping_count: 4,
      rule_version_count: 4, next_step: 'ready',
    }
    const result = submittedOperation === 'canvas.gewu_createCanvasCompositionDataset' ? {
      dataset_name: 'channel_stores_merged', datasource_id: 31, table_name: 'channel_stores_merged',
      row_count: 18, kind: 'union',
    } : logicalResult
    return Response.json({ intentId: 'fixture-intent', kind: 'dispatched',
      outcome: { kind: 'success', data: { result } } })
  }
  return { calls, request }
}

test('composition-preview sends one scoped logical payload and preserves the preview receipt', async () => {
  const { calls, request } = callback()
  const result = await execute('composition-preview', logical, env, request)
  assert.equal(result.status, 'previewed')
  assert.equal(result.preview.feedback.preview_plan_digest, fingerprint)
  assert.equal(calls.filter(c => c.url.endsWith('/intents')).length, 0)
  await assert.rejects(execute('composition-preview', { ...logical, ontologyId: 10 }, env, request), /INVALID_COMPOSITION/)
  await assert.rejects(execute('composition-preview', { ...logical, project_id: 7 }, env, request), /INVALID_ARGUMENTS/)
})

test('composition-save stops at platform confirmation and otherwise dispatches the targetless logical writer', async () => {
  const pending = callback({ pending: true })
  const waiting = await execute('composition-save', logical, env, pending.request)
  assert.equal(waiting.status, 'pending_confirmation')
  assert.equal(pending.calls.filter(c => c.url.endsWith('/dispatch')).length, 0)
  const submitted = pending.calls.find(c => c.url.endsWith('/intents'))
  assert.equal(submitted.body.operationId, 'modeling.gewu_materializeObjectComposition')
  assert.equal(submitted.body.call.target, null)
  assert.deepEqual(submitted.body.call.input.args, [{
    ontology_id: 9, composition_target: 'channel_store', composition_plan: plan,
    key_fields: ['channel_store_key'], replace_existing_mappings: false,
  }])
  const { request } = callback()
  const applied = await execute('composition-save', logical, env, request)
  assert.equal(applied.status, 'applied')
  assert.equal(applied.identity_rule.strategy, 'multi_table_merge')
  assert.equal(applied.mapping_count, 4)
})

test('logical replacement waiting for a second human confirmation is reported without disguising it as applied', async () => {
  const { request } = callback({ logicalOutcome: 'needs_confirmation' })
  const result = await execute('composition-save', logical, env, request)
  assert.equal(result.status, 'needs_confirmation')
  assert.deepEqual(result.stale_mapping_keys, ['map_store_old'])
  assert.equal(result.requires_existing_mapping_replacement, true)
  await assert.rejects(execute('composition-save', { ...logical, replace_existing_mappings: 'yes' }, env, request),
    /INVALID_COMPOSITION|CONFIRMATION/)
})

test('snapshot-preview and snapshot-create use existing canvas operations and require the exact fingerprint', async () => {
  const pending = callback({ pending: true })
  const preview = await execute('snapshot-preview', snapshot, env, pending.request)
  assert.equal(preview.status, 'previewed')
  assert.equal(preview.snapshot.result_fingerprint, fingerprint)
  assert.equal(pending.calls.at(-1).body.operationId, 'canvas.gewu_previewCanvasCompositionDataset')
  await assert.rejects(execute('snapshot-create', snapshot, env, pending.request), /SNAPSHOT_PREVIEW_REQUIRED/)
  assert.equal(pending.calls.filter(c => c.url.endsWith('/intents')).length, 0)
  const waiting = await execute('snapshot-create', { ...snapshot, expected_result: fingerprint }, env, pending.request)
  assert.equal(waiting.status, 'pending_confirmation')
  const submitted = pending.calls.find(c => c.url.endsWith('/intents'))
  assert.equal(submitted.body.operationId, 'canvas.gewu_createCanvasCompositionDataset')
  assert.equal(submitted.body.call.target, null)
  assert.deepEqual(submitted.body.call.input.args, [snapshot, fingerprint])
  assert.equal(pending.calls.filter(c => c.url.endsWith('/dispatch')).length, 0)
  const applied = await execute('snapshot-create', { ...snapshot, expected_result: fingerprint }, env, callback().request)
  assert.equal(applied.status, 'applied')
  assert.equal(applied.snapshot.datasource_id, 31)
  assert.equal(applied.snapshot.row_count, 18)
  await assert.rejects(execute('snapshot-create', { ...snapshot, expected_result: 'wrong' }, env, pending.request), /SNAPSHOT_PREVIEW_REQUIRED/)
})
