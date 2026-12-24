import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { execute } from '../skills/zh/ontoplato-gewu-modeling/scripts/modeling.mjs'
import { modelingMethods } from '../packages/workbench-server/src/services/gewu/methods.mjs'

const env = {
  ONTOMATO_SESSION_ID: 'fixture', ONTOMATO_RUN_ID: 'fixture-run',
  ONTOMATO_WORKBENCH_URL: 'http://fixture.invalid/sessions/fixture/business/workbench',
  ONTOMATO_EXECUTION_CALLBACK: 'synthetic-only',
}
const revision = 'a'.repeat(64)
const definition = {
  id: 'fixture_mapping',
  source: { datasource_id: 12, table_name: 'orders', field_name: 'status' },
  target: { class_name: 'Order', attribute_name: 'status' },
  semantic_mapping: { mapping_type: 'enum_map', enum_mappings: { A: 'active' } },
  evidence_refs: ['fixture-evidence'],
}
const change = {
  ontologyId: 9, action: 'field_mappings',
  payload: { expected_revision: revision, scope_hash: 'fixture-scope', field_mappings: [definition] },
}

function callback({ pending = false, failed = false, verified = true } = {}) {
  const calls = []
  const request = async (url, options) => {
    assert.equal(new URL(url).hostname, 'fixture.invalid')
    assert.equal(options.redirect, 'error')
    const body = JSON.parse(options.body)
    calls.push({ url, body })
    if (url.endsWith('/read')) {
      if (body.operationId === 'modeling.gewu_sourceOverview') return Response.json({
        kind: 'json', value: { projectId: 7, ontologyId: 9,
          sources: [{ sourceId: 12, tables: [{ name: 'orders' }] }] },
      })
      assert.equal(body.operationId, 'modeling.gewu_readMappings')
      return Response.json({ kind: 'json', value: {
        project_id: 7, ontology_id: 9, expected_revision: revision, metadata_only: true,
        items: [{ object_key: 'Order', attribute_key: 'status', reason: 'explicit_conversion_required' }],
        totals: { attributes: 134, definition_present: 34 }, next_offset: 100,
      } })
    }
    if (url.endsWith('/intents')) return Response.json({
      operationId: 'modeling.gewu_writeOntology', intentId: 'fixture-intent', autoMode: !pending,
      ...(pending ? { questionId: 'fixture-question' } : {}),
    })
    assert.ok(url.endsWith('/intents/fixture-intent/dispatch'))
    return Response.json({
      intentId: 'fixture-intent', kind: 'dispatched',
      outcome: { kind: failed ? 'failure' : 'success', data: { result: {
        success: !failed, action: 'field_mappings', project_id: 7, ontology_id: 9,
        saved_mapping_count: 1, outcome: 'applied',
        verification: { verified, verified_mapping_keys: [definition.id] },
        deterministic_completion: { compile: { rejected_count: 1,
          rejected_items: [{ mapping_definition_id: definition.id, reason: 'fixture compile rejection' }] } },
        mapping_diagnostic: { totals: { definition_present: 35, rule_executable: 0 } },
        sync_readiness: 'not_evaluated',
      } } },
    })
  }
  return { calls, request }
}

test('bilingual native scripts remain identical', async () => {
  const [zh, en] = await Promise.all(['zh', 'en'].map(language =>
    readFile(new URL('../skills/' + language + '/ontoplato-gewu-modeling/scripts/modeling.mjs', import.meta.url), 'utf8')))
  assert.equal(zh, en)
})

test('readMappings uses a fixed, scoped metadata endpoint and preserves the old read', async () => {
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async path => { calls.push(path); return {} })
  await methods.readMappings(9)
  assert.equal(calls.pop(), '/v1/ontology/9/mapping-definitions?project_id=7')
  await methods.readMappings(9, { object_key: 'Order & Store', offset: 100, limit: 34, expected_revision: revision })
  const url = new URL(calls.pop(), 'http://fixture.invalid')
  assert.equal(url.pathname, '/v1/ontology/9/mapping-diagnostic')
  assert.equal(url.searchParams.get('project_id'), '7')
  assert.equal(url.searchParams.get('object_key'), 'Order & Store')
  assert.equal(url.searchParams.get('offset'), '100')
  for (const input of [{ project_id: 8 }, { url: '/other' }, { limit: 201 }, { offset: -1 }, { attribute_key: 'x' }])
    await assert.rejects(methods.readMappings(9, input))
})

test('CLI diagnosis preserves pagination, stable keys and metadata-only evidence', async () => {
  const { calls, request } = callback()
  const result = await execute('mapping-diagnose', { object_key: 'Order', offset: 100, limit: 34, expected_revision: revision }, env, request)
  assert.equal(result.diagnostic.next_offset, 100)
  assert.equal(result.diagnostic.totals.attributes, 134)
  assert.deepEqual(calls.at(-1).body.call.input.args, [9, { object_key: 'Order', offset: 100, limit: 34, expected_revision: revision }])
  await assert.rejects(execute('mapping-diagnose', { project_id: 8 }, env, request), /INVALID_ARGUMENTS/)
})

test('explicit writes submit the exact incremental batch and stop at trusted platform confirmation', async () => {
  const { calls, request } = callback({ pending: true })
  const result = await execute('write', change, env, request)
  assert.equal(result.status, 'pending_confirmation')
  assert.deepEqual(calls.find(c => c.url.endsWith('/intents')).body.call.input.args,
    [9, 'fixture', { action: change.action, payload: change.payload }])
  assert.equal(calls.filter(c => c.url.endsWith('/dispatch')).length, 0)
})

test('pending platform confirmation stops before dispatch', async () => {
  const { calls, request } = callback({ pending: true })
  assert.equal((await execute('write', change, env, request)).status, 'pending_confirmation')
  assert.equal(calls.some(c => c.url.endsWith('/dispatch')), false)
})

test('automatic confirmation refuses mapping writes without dispatch, regardless of a mock receipt', async () => {
  for (const options of [{ failed: true }, { verified: false }]) {
    const { calls, request: autoRequest } = callback(options)
    await assert.rejects(execute('write', change, env, autoRequest), /MAPPING_CONFIRMATION_REQUIRED/)
    assert.equal(calls.filter(c => c.url.endsWith('/dispatch')).length, 0)
  }
})

test('arbitrary actions, replacement, forged confirmations and duplicate IDs are rejected', async () => {
  const invalid = [
    { ...change, action: 'apply_operations' },
    { ...change, action: 'publish' },
    { ...change, payload: { ...change.payload, remove_mapping_keys: ['x'] } },
    { ...change, payload: { ...change.payload, user_confirmed: true } },
    { ...change, payload: { ...change.payload, expected_revision: '' } },
    { ...change, payload: { ...change.payload, field_mappings: [definition, definition] } },
    { ...change, ontologyId: 10 },
  ]
  for (const value of invalid) {
    const { calls, request } = callback()
    await assert.rejects(execute('write', value, env, request))
    assert.equal(calls.some(c => c.url.endsWith('/intents')), false)
  }
})

test('the original five actions continue to reach the named writer', async () => {
  for (const [action, payload] of [
    ['batch_write', { objects: [{ class_name: 'Order' }] }],
    ['entities', { entities: [{ class_name: 'Order' }] }],
    ['attributes', { attributes: [{ attr_key: 'status' }], entity_key: 'Order' }],
    ['relationships', { relationships: [{ boundary_decision: 'keep_as_relationship' }] }],
    ['domains', { domains: [{ domain_key: 'sales' }] }],
  ]) {
    const { calls, request } = callback({ pending: true })
    assert.equal((await execute('write', { ontologyId: 9, action, payload }, env, request)).status, 'pending_confirmation')
    assert.equal(calls.at(-1).body.operationId, 'modeling.gewu_writeOntology')
  }
})
