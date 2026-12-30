import test from 'node:test'
import assert from 'node:assert/strict'
import {
  createUnsettledWriteController,
  unsettledWriteFailureNotice,
  unsettledWriteSummary,
  trustedUnsettledWriteTarget,
} from './unsettled-writes.mjs'

const digest = 'a'.repeat(64)
const sessionId = '00000000-0000-4000-8000-000000000001'
const row = (patch = {}) => ({
  intentId: '00000000-0000-4000-8000-000000000010',
  operationId: 'modeling.gewu_writeOntology', label: '更新格物工作台', state: 'unknown', action: 'batch_write',
  ontologyId: 9, expectedRevision: '-', scopeHash: '-', sessionId, rootSessionId: null, sourceKind: 'agent-page',
  counts: { objects: 4, attributes: 45, relationships: 7, domains: 0 }, scopeValid: true,
  effectDigest: digest, canReconcile: true, nextStep: 'explicit-owner-reconcile', ...patch,
})
const response = (items, extra = {}) => ({ items, complete: true, ...extra })

test('trusted reconciliation target comes only from the current server list and eligible unknown batch', () => {
  const eligible = row()
  assert.equal(trustedUnsettledWriteTarget([eligible], eligible.intentId), eligible)
  for (const patch of [
    { state: 'in-flight' }, { canReconcile: false }, { scopeValid: false }, { action: 'field_mappings' },
    { effectDigest: null }, { effectDigest: 'not-a-digest' },
  ]) {
    assert.equal(trustedUnsettledWriteTarget([row(patch)], eligible.intentId), null, JSON.stringify(patch))
  }
  assert.equal(trustedUnsettledWriteTarget([eligible], '00000000-0000-4000-8000-000000000099'), null)
})

test('summary and failure notices use parsed structure, never free text or raw codes', () => {
  const summary = unsettledWriteSummary(row())
  assert.match(summary, /本体 9/)
  assert.match(summary, /4 个对象、45 个属性、7 条关系/)
  assert.match(summary, /未核实/)
  assert.doesNotMatch(summary, /batch_write|GEWU_|00000000/)
  assert.match(unsettledWriteSummary(row({ state: 'in-flight' })), /等待原请求结束并刷新/)
  assert.match(unsettledWriteFailureNotice({ code: 'GEWU_WRITE_RECONCILIATION_UNCERTAIN', details: { evidence: { matchedKeyCount: 13 } } }), /仍包含本批目标/)
  assert.match(unsettledWriteFailureNotice({ code: 'FORBIDDEN' }), /无权/)
  assert.match(unsettledWriteFailureNotice({ code: 'GEWU_WRITE_RECONCILIATION_TARGET_CHANGED' }), /目标本体或归属已变化/)
  assert.match(unsettledWriteFailureNotice({ code: 'GEWU_WRITE_IN_FLIGHT' }), /仍在执行/)
  const unknown = unsettledWriteFailureNotice(new Error('SECRET_RAW_CODE GEWU_ 任意意图ID'))
  assert.doesNotMatch(unknown, /SECRET_RAW_CODE|GEWU_|任意意图ID/)
  assert.match(unknown, /仍未解除阻止/)
})

test('history reopen loads the server list; polling keeps old records through transient and out-of-order failures', async () => {
  let latest
  let readQueue = [Promise.resolve(response([row({ state: 'in-flight' })])), Promise.reject(new Error('temporary outage')),
    Promise.resolve(response([row({ state: 'unknown' }), row({ intentId: '00000000-0000-4000-8000-000000000011' })]))]
  let scheduled = []
  let cancel = []
  const controller = createUnsettledWriteController({
    read: () => readQueue.shift(),
    reconcile: async () => { throw new Error('unused') },
    onChange: state => { latest = state },
    schedule: (fn, ms) => { const handle = { fn, ms }; scheduled.push(handle); return handle },
    cancel: handle => { cancel.push(handle) },
    pollMs: 5000,
  })
  assert.equal(await controller.refresh(), true)
  assert.equal(latest.items.length, 1)
  assert.equal(latest.items[0].state, 'in-flight')
  assert.equal(scheduled.length, 1)
  assert.equal(scheduled[0].ms, 5000)
  scheduled[0].fn()
  await new Promise(resolve => globalThis.setImmediate(resolve))
  assert.equal(latest.items.length, 1, 'transient poll failure must keep the trusted record on screen')
  assert.match(latest.error, /刷新失败/)
  assert.equal(latest.items[0].intentId, row().intentId)

  const slow = Promise.withResolvers()
  readQueue = [slow.promise, Promise.resolve(response([row({ state: 'unknown' }), row({ intentId: '00000000-0000-4000-8000-000000000011', state: 'unknown' })]))]
  const older = controller.refresh()
  await controller.refresh()
  slow.resolve(response([row({ state: 'unknown' })]))
  await older
  assert.deepEqual(controller.state().items.map(item => item.intentId), [row().intentId, '00000000-0000-4000-8000-000000000011'])
  assert.equal(controller.state().error, '')
})

test('double click reconciles once, rejects arbitrary IDs, and never clears a record before trusted success', async () => {
  const calls = []
  const pending = Promise.withResolvers()
  let latest = {}
  const controller = createUnsettledWriteController({
    read: async () => response([row()]),
    reconcile: async intentId => { calls.push(intentId); return pending.promise },
    onChange: state => { latest = state },
    schedule: () => ({}), cancel: () => {},
  })
  await controller.refresh()
  assert.equal(await controller.reconcile('00000000-0000-4000-8000-000000000099').then(result => result.reason), 'not-trusted')
  const first = controller.reconcile(row().intentId)
  const second = controller.reconcile(row().intentId)
  assert.equal(await second.then(result => result.reason), 'in-progress')
  assert.deepEqual(calls, [row().intentId])
  assert.deepEqual(latest.reconciling, [row().intentId])
  assert.deepEqual(latest.items.map(item => item.intentId), [row().intentId])
  pending.resolve({ intentId: row().intentId, alreadyRecorded: false, resolution: {
    code: 'GEWU_WRITE_NOT_APPLIED_VERIFIED', method: 'trusted-ontology-readback', verifiedAt: '2026-01-01T00:00:00.000Z',
    verifiedBy: 'reader', effectDigest: digest, target: { projectId: 7, ontologyId: 9, action: 'batch_write' },
    evidence: { status: 'published', version: 'v1.0', objectCount: 12, attributeCount: 139, relationshipCount: 15,
      expectedKeyCount: 56, matchedKeyCount: 0 },
  } })
  assert.equal((await first).ok, true)
  assert.deepEqual(latest.reconciling, [])
})

test('a failed reconciliation stays protected with a next step and does not remove or resend anything', async () => {
  let reconcileCalls = 0
  let latest = {}
  const controller = createUnsettledWriteController({
    read: async () => response([row()]),
    reconcile: async () => { reconcileCalls += 1; throw { code: 'GEWU_WRITE_RECONCILIATION_UNCERTAIN', details: { evidence: { matchedKeyCount: 13 } } } },
    onChange: state => { latest = state },
    schedule: () => ({}), cancel: () => {},
  })
  await controller.refresh()
  const result = await controller.reconcile(row().intentId)
  assert.equal(result.ok, false)
  assert.equal(reconcileCalls, 1)
  assert.deepEqual(latest.items.map(item => item.intentId), [row().intentId])
  assert.match(latest.error, /仍包含本批目标/)
  assert.equal(latest.reconciling.length, 0)
})