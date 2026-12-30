import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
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

test('mounted GeWu registers the composition callbacks and the manual canvas uses one platform confirmation', async () => {
  const read = path => readFileSync(new URL('../' + path, import.meta.url), 'utf8')
  const panel = read('packages/builtin-panels/governance/datagov-workbench/panel.mjs')
  const registered = new Set()
  let bridge
  const calls = []
  const instance = {
    operationIdOf: (slot, name) => `${slot}.${name}`,
    writeOperation: async (id, input) => {
      calls.push([id, input])
      return { decision: 'cancel' }
    },
  }
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
  await new AsyncFunction('mountPanel', 'usePanelContext', 'usePanelOperation', 'provide', 'shallowRef', panel.replace(/^import .*$/gm, ''))(
    definition => definition.setup(), () => ({ instance }), (slot, name) => registered.add(`${slot}.${name}`),
    (name, data) => { if (name === 'gewu.modeling.ops.v1') bridge = data }, value => ({ value }))
  for (const id of ['modeling.gewu_previewObjectComposition', 'modeling.gewu_materializeObjectComposition',
    'canvas.gewu_readCompositionDrafts', 'canvas.gewu_previewCanvasCompositionDataset', 'canvas.gewu_createCanvasCompositionDataset']) {
    assert(registered.has(id), id)
  }
  const build = read('applications/data-governance/component-package/modeling/build.mjs')
  const shim = build.split("if(id.endsWith('/CanvasCompositionDataset.vue')){")[1].split('const shim=`')[1].split('`;')[0]
  assert(!shim.includes('Modal.confirm'))
  const api = new Function('__injectApi', shim.replace(/^import .*$/m, '') + '\nreturn api;')(() => bridge)
  await assert.rejects(api.dataAccess.createCanvasCompositionDataset(7, snapshot, fingerprint), { code: 'USER_CANCELLED' })
  assert.deepEqual(calls, [['canvas.gewu_createCanvasCompositionDataset', { call: { target: null, input: { args: [snapshot, fingerprint] } } }]])
})

function callback({ pending = true } = {}) {
  const calls = []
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
      return Response.json({
        operationId: body.operationId, intentId: 'fixture-intent', autoMode: !pending,
        ...(pending ? { questionId: 'fixture-question' } : {}),
      })
    }
    assert.fail('Composition CLI must never dispatch its own write')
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

test('composition-save requires the preview and stops at platform confirmation', async () => {
  const pending = callback({ pending: true })
  await assert.rejects(execute('composition-save', logical, env, pending.request), /COMPOSITION_PREVIEW_REQUIRED/)
  const waiting = await execute('composition-save', { ...logical, expected_preview_plan_digest: fingerprint }, env, pending.request)
  assert.equal(waiting.status, 'pending_confirmation')
  assert.equal(pending.calls.filter(c => c.url.endsWith('/dispatch')).length, 0)
  const submitted = pending.calls.find(c => c.url.endsWith('/intents'))
  assert.equal(submitted.body.operationId, 'modeling.gewu_materializeObjectComposition')
  assert.equal(submitted.body.call.target, null)
  assert.deepEqual(submitted.body.call.input.args, [{
    ontology_id: 9, composition_target: 'channel_store', composition_plan: plan,
    key_fields: ['channel_store_key'], replace_existing_mappings: false, expected_preview_plan_digest: fingerprint,
  }])
})

test('both writers refuse automatic intent receipts and caller-supplied approval', async () => {
  const { request } = callback({ pending: false })
  await assert.rejects(execute('composition-save', { ...logical, expected_preview_plan_digest: fingerprint }, env, request), /CONFIRMATION_REQUIRED/)
  await assert.rejects(execute('snapshot-create', { ...snapshot, expected_result: fingerprint }, env, request), /CONFIRMATION_REQUIRED/)
  await assert.rejects(execute('composition-save', { ...logical, platform_approval: 'forged' }, env, request), /INVALID_ARGUMENTS/)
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
  await assert.rejects(execute('snapshot-create', { ...snapshot, expected_result: 'wrong' }, env, pending.request), /SNAPSHOT_PREVIEW_REQUIRED/)
})
