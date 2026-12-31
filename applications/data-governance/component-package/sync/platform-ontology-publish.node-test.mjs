import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { embedSyncView } from './sync-layout.mjs'
import { publishPlatformOntologyThroughBridge, runOntologyPublishAction } from '../shared/platform-ontology-publish.mjs'
import { createSyncPlatformOntologyBridge } from './src/platform-ontology-bridge.mjs'

const here = new URL('.', import.meta.url)
const startSync = readFileSync(new URL('../../../../services/sync-engine/frontend/src/views/v2/StartSyncV2.vue', here), 'utf8')
const hashA = 'a'.repeat(64)
const hashB = 'b'.repeat(64)
const previewWritable = (ontologyId = 42) => ({
  projectId: 7,
  ontologyId,
  source: { version: 'v3.2', status: 'draft', updatedAt: '2026-12-24T10:00:00Z', namespace: 'document_ontology', digest: hashA },
  sourceVersion: 'v3.2',
  namespace: 'document_ontology',
  draftDigest: hashA,
  platform: { digest: hashA, complete: true, versionAvailable: false, counts: { objects: 0, attributes: 0, relationships: 0, interfaceTypes: 0 } },
  platformDigest: hashA,
  platformVersionAvailable: false,
  attribution: { status: 'unavailable', source: 'positive-publish-confirmation', recordCount: 0, definitionKeyCount: 0, conflictingKeys: [], unverifiedMatched: [], unsettled: null, digest: hashA },
  diff: {
    objects: { added: [{ className: 'DocConcept' }], modified: [], removed: [], unattributed: [] },
    attributes: { added: [{ className: 'DocConcept', name: 'doc_id' }], modified: [], removed: [], unattributed: [] },
    relationships: { added: [], modified: [], removed: [], unattributed: [] },
  },
  constraints: { status: 'unknown', platformComparable: false, draftCount: 0, message: '约束未比对。' },
  counts: { added: 2, modified: 0, removed: 0, unattributed: 0, constraintsUnknown: 0 },
  destructive: false,
  plan: { kind: 'create_object', operation: 'createObjectType', path: '/ontology/model/object-type/create', body: { className: 'DocConcept' }, addedKeys: ['object:DocConcept', 'attribute:DocConcept.doc_id'], summary: '将创建对象。', basis: { version: 1, projectId: 7, ontologyId, sourceVersion: 'v3.2', sourceDigest: hashA, platformDigest: hashA, attributionDigest: hashA, changeSetDigest: hashA, expectedPostPlatformDigest: hashB, definitionKeys: ['object:DocConcept', 'attribute:DocConcept.doc_id'], basisDigest: hashB } },
  capability: { available: true, code: null, required: null },
  blocker: null,
  blockers: [],
  summary: '新增对象与主键。',
  limitations: [],
  unmanaged: { interfaceTypes: 0, workDraftMetadata: [] },
  basis: {
    version: 1, projectId: 7, ontologyId,
    sourceVersion: 'v3.2', sourceDigest: hashA, platformDigest: hashA,
    attributionDigest: hashA, changeSetDigest: hashA, expectedPostPlatformDigest: hashB,
    definitionKeys: ['object:DocConcept', 'attribute:DocConcept.doc_id'], basisDigest: hashB,
  },
  zeroWrites: true,
})
const verifiedResult = (ontologyId = 42, keys = ['object:DocConcept', 'attribute:DocConcept.doc_id']) => ({
  status: 'executed', applied: true, operation: 'createObjectType',
  projectId: 7, ontologyId, sourceVersion: 'v3.2',
  verification: { complete: true, platformReadback: true, sourceReadback: true, constraintsVerified: false, platformVersionVerified: false },
  message: '对象、属性或关系的本次确认变更已写入并从平台同源回读一致；约束和平台版本令牌不在可核对范围。',
  constraints: { status: 'unknown', platformComparable: false, message: '约束未比对。' },
  limitations: [],
  attribution: { attributable: true, definitionKeys: keys, basisDigest: hashB },
})
test('GEWU-R6.1 fused sync overview keeps the original page, exposes explicit ontology selection, and sends ontology_id', () => {
  const transformed = embedSyncView('StartSyncV2.vue', startSync)
  assert.match(transformed, /<h2>发布与同步<\/h2>/)
  const ontology = transformed.indexOf('<h3>发布本体到 OntoPlato</h3>')
  const data = transformed.indexOf('v2-task-card v2-task-card--data')
  const semantics = transformed.indexOf('<h3>发布问数语义到 OntoPlato</h3>')
  assert.ok(ontology >= 0 && data > ontology && semantics > data, 'the ontology, data and semantic cards must keep their order')
  assert.equal((transformed.match(/<article class="v2-task-card/g) || []).length, 3)
  assert.match(transformed, /ontologyChoice/)
  assert.match(transformed, /placeholder="请选择本次发布的本体"/)
  assert.match(transformed, /data: \{ project_id: project, ontology_id: ontologyId, action: 'start' \}/)
  assert.match(transformed, /request\(\{ url: '\/v1\/ontology\/', method: 'GET', projectId: project \}\)/)
  assert.match(transformed, /@click="publishPlatformOntologyDefinition\(\)"/)
  assert.match(transformed, /@click="publishNativeSemantics"/)
  assert.match(transformed, /let ontologyPublishContextEpoch/)
  assert.match(transformed, /epoch === ontologyPublishContextEpoch/)
  assert.match(transformed, /context: stillCurrent/)
  const card = transformed.slice(ontology, transformed.indexOf('</article>', ontology))
  assert.doesNotMatch(card, /继续分步发布|停止分步发布|核对|计划哈希|技术限制|limitations/)
  assert.equal((card.match(/type="primary"/g) || []).length, 1)
  assert.equal((card.match(/<a-button\b/g) || []).length, 1)
  assert.doesNotMatch(card, /停止本次发布|查看发布状态|canStop/)
  assert.match(transformed, /'发布中…' : '一键发布'/)
  assert.doesNotMatch(transformed, /刷新发布状态/)
  assert.match(card, /ontologyButtonLabel[\s\S]*decimal \/ numeric）按 double 发布，可能损失精度。工作稿不变。/)
  assert.match(transformed, /publish: previous\?\.review \? null :/)
  assert.match(transformed, /void loadOntologyModels\(projectId.value\)/)
  assert.doesNotMatch(transformed, /<h3>问数语义发布<\/h3>/)
})

test('GEWU-R6.1 shared gate forwards the selected ontology, never writes on blockers or noop, and rejects an empty receipt', async () => {
  const calls = []
  const blocked = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish(ontologyId) {
      calls.push(['preview', ontologyId])
      const base = previewWritable(ontologyId); return { ...base, blockers: [{ code: 'PLATFORM_ONTOLOGY_CONFLICT', message: '已变化，请重新核对。' }], plan: { ...base.plan, kind: 'blocked' }, capability: { ...base.capability, available: false } }
    },
    async publishPlatformOntology() { calls.push(['publish']); return verifiedResult(ontologyId) },
  }, { ontologyId: 42 })
  assert.equal(blocked.status, 'blocked')
  assert.deepEqual(calls, [['preview', 42]])

  calls.length = 0
  const noop = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish(ontologyId) {
      calls.push(['preview', ontologyId])
      const base = previewWritable(ontologyId)
      const noopBasis = { ...base.basis, definitionKeys: [] }
      return { ...base, plan: { ...base.plan, kind: 'noop', addedKeys: [], summary: '无需写入。', basis: noopBasis }, basis: noopBasis }
    },
    async publishPlatformOntology() { calls.push(['publish']); return verifiedResult(ontologyId) },
  }, { ontologyId: 43 })
  assert.equal(noop.status, 'noop')
  assert.deepEqual(calls, [['preview', 43]])

  await assert.rejects(
    publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish(ontologyId) { calls.push(['preview', ontologyId]); return previewWritable(ontologyId) },
      async publishPlatformOntology() { calls.push(['publish-empty']); return null },
    }, { ontologyId: 44 }),
    error => error.code === 'PLATFORM_ONTOLOGY_PUBLISH_EMPTY_RECEIPT',
  )
  assert.deepEqual(calls.at(-2), ['preview', 44])
  assert.deepEqual(calls.at(-1), ['publish-empty'])

  const executed = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish(ontologyId) { calls.push(['preview', ontologyId]); return previewWritable(ontologyId) },
    async publishPlatformOntology(ontologyId) { calls.push(['publish', ontologyId]); return verifiedResult(ontologyId) },
  }, { ontologyId: 45 })
  assert.equal(executed.status, 'executed')
  assert.deepEqual(calls.slice(-2), [['preview', 45], ['publish', 45]])
})

const stagedFixture = (action = 'start') => {
  const definitionKeys = ['object:DocConcept', 'attribute:DocConcept.doc_id']
  const step = {
    id: 'step-001-create_object-fixture', index: 0, kind: 'create_object', operation: 'createObjectType',
    path: '/ontology/model/object-type/create', body: { className: 'DocConcept', primaryKeyName: 'doc_id' },
    definitionKeys, expectedDefinitions: definitionKeys.map(key => ({ key, state: 'present', value: { key } })),
    dependsOn: [], destructive: false, requestKey: hashB,
    beforeDigest: hashA, afterDigest: hashB, summary: '创建对象及默认主键。',
  }
  const plan = {
    version: 1, mode: 'staged', hash: hashB, projectId: 7, ontologyId: 42,
    ownerId: 'user-fixture', domainId: 'domain-fixture', sourceVersion: 'v3.2', sourceDigest: hashA,
    platformDigest: hashA, attributionDigest: hashA, definitionKeys, destructive: false,
    destructiveDefinitionKeys: [], steps: [step], blockers: [], constraints: { status: 'none_declared', declared: 0, platformComparable: false, message: '约束未知。' },
    platformVersion: { available: false, digest: hashA }, summary: '分步发布 1 步。',
  }
  const basis = {
    version: 1, projectId: 7, ontologyId: 42, sourceVersion: 'v3.2', sourceDigest: hashA,
    platformDigest: hashA, attributionDigest: hashA, changeSetDigest: hashB,
    expectedPostPlatformDigest: hashB, definitionKeys, planHash: hashB, publishPlan: plan,
    action, attempt: action === 'start' ? 0 : 1, basisDigest: hashB,
  }
  const base = previewWritable(42)
  return {
    ...base,
    constraints: { status: 'unknown', platformComparable: false, draftCount: 0, message: '约束未知。' },
    destructive: false,
    publishPlan: plan,
    activePublish: action === 'start' ? null : {
      planHash: hashB, planOwnerIntentId: 'intent-start', ownerId: 'user-fixture', domainId: 'domain-fixture',
      projectId: 7, ontologyId: 42, status: 'failed', attempts: 1,
      latestIntentId: 'intent-start', completedStepIds: [], completedDefinitionKeys: [],
      pendingStepIds: [step.id], pendingDefinitionKeys: definitionKeys, unknownStepIds: [], failedStepId: step.id,
      remainingDestructiveKeys: [], canResume: action === 'resume', canStop: true, resumeBlocker: null,
      lastError: null, platformVersion: { available: false, digest: hashA }, completedCount: 0,
      totalCount: 1, summary: '待核对。',
    },
    plan: {
      kind: 'create_object', operation: 'createObjectType', path: step.path, body: step.body,
      addedKeys: definitionKeys, summary: step.summary, basis,
    },
    basis,
  }
}
const stagedResult = (status = 'executed') => ({
  status, applied: status === 'executed', operation: 'createObjectType', projectId: 7, ontologyId: 42,
  sourceVersion: 'v3.2',
  verification: { complete: status === 'executed', platformReadback: status === 'executed', sourceReadback: status === 'executed', constraintsVerified: false, platformVersionVerified: false },
  message: status === 'executed' ? '分步发布完成；约束和平台版本令牌不在可核对范围。' : '分步发布已停止，已完成部分可能生效。',
  constraints: { status: 'unknown', platformComparable: false, message: '约束未知。' },
  limitations: [], attribution: status === 'executed'
    ? { attributable: true, definitionKeys: ['object:DocConcept', 'attribute:DocConcept.doc_id'], basisDigest: hashB }
    : { attributable: false, definitionKeys: [], basisDigest: hashB },
  planHash: hashB,
  planState: {
    planHash: hashB, planOwnerIntentId: 'intent-start', ownerId: 'user-fixture', domainId: 'domain-fixture',
    projectId: 7, ontologyId: 42, status: status === 'executed' ? 'completed' : 'stopped', attempts: 1,
    latestIntentId: 'intent-resume', completedStepIds: status === 'executed' ? ['step-001-create_object-fixture'] : [],
    completedDefinitionKeys: status === 'executed' ? ['object:DocConcept', 'attribute:DocConcept.doc_id'] : [],
    pendingStepIds: status === 'executed' ? [] : ['step-001-create_object-fixture'],
    pendingDefinitionKeys: status === 'executed' ? [] : ['object:DocConcept', 'attribute:DocConcept.doc_id'],
    unknownStepIds: [], failedStepId: null, remainingDestructiveKeys: [], canResume: false, canStop: false,
    resumeBlocker: null, lastError: null, platformVersion: { available: false, digest: status === 'executed' ? hashB : hashA },
    completedCount: status === 'executed' ? 1 : 0, totalCount: 1,
    summary: status === 'executed' ? '分步发布已完成：1/1 步。' : '分步发布已停止。',
  },
})

test('GEWU-R7 shared gate forwards resume plan identity and accepts only complete staged readback', async () => {
  const calls = []
  const preview = stagedFixture('resume')
  const result = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish(ontologyId, options) {
      calls.push(['preview', ontologyId, options])
      return preview
    },
    async publishPlatformOntology(ontologyId, options) {
      calls.push(['publish', ontologyId, options])
      return stagedResult('executed')
    },
  }, { ontologyId: 42, action: 'resume', planId: hashB })
  assert.equal(result.status, 'executed')
  assert.deepEqual(calls, [
    ['preview', 42, { action: 'resume', planId: hashB }],
    ['publish', 42, { action: 'resume', planId: hashB, expectedBasisDigest: hashB }],
  ])
})

test('GEWU-R7 shared gate treats a staged noop preview without basis as idempotent no-write', async () => {
  const preview = stagedFixture('start')
  preview.publishPlan = {
    ...preview.publishPlan, mode: 'noop', steps: [], definitionKeys: [], destructive: false,
    destructiveDefinitionKeys: [], summary: '平台正式定义已匹配，本次无写入。',
  }
  preview.plan = { kind: 'noop', operation: null, path: null, body: null, addedKeys: [], summary: '平台正式定义已匹配，本次无写入。', basis: null }
  preview.capability = { available: false, code: null, required: null }
  preview.basis = null
  let writes = 0
  const outcome = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish() { return preview },
    async publishPlatformOntology() { writes += 1; return stagedResult('executed') },
  }, { ontologyId: 42 })
  assert.equal(outcome.status, 'noop')
  assert.equal(writes, 0)
})

test('GEWU-R7 shared gate keeps stopped and partial outcomes distinct from complete success', async () => {
  const stoppedPreview = stagedFixture('stop')
  const stopped = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish() { return stoppedPreview },
    async publishPlatformOntology() { return stagedResult('stopped') },
  }, { ontologyId: 42, action: 'stop', planId: hashB })
  assert.equal(stopped.status, 'stopped')
  assert.equal(stopped.result.planState.status, 'stopped')

  const partialPreview = stagedFixture('resume')
  const partial = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish() { return partialPreview },
    async publishPlatformOntology() {
      const result = stagedResult('executed')
      return { ...result, verification: { ...result.verification, complete: false }, planState: { ...result.planState, status: 'running', completedCount: 0, completedStepIds: [], completedDefinitionKeys: [], pendingStepIds: ['step-001-create_object-fixture'], pendingDefinitionKeys: ['object:DocConcept', 'attribute:DocConcept.doc_id'] } }
    },
  }, { ontologyId: 42, action: 'resume', planId: hashB })
  assert.equal(partial.status, 'partial')
  assert.notEqual(partial.status, 'executed')
  assert.equal(partial.activePublish.completedCount, 0)
})

test('GEWU-R7 shared gate returns a blocked resume when plan drift or unknown prevents safe continuation', async () => {
  const preview = stagedFixture('resume')
  preview.activePublish = { ...preview.activePublish, canResume: false, status: 'drift',
    resumeBlocker: { code: 'PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT', message: '平台定义已偏离计划。', nextStep: '请重新预检。' } }
  preview.capability = { available: false, code: 'PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT', required: '请重新预检。' }
  preview.blockers = [{ code: 'PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT', message: '平台定义已偏离计划。', nextStep: '请重新预检。' }]
  let writes = 0
  const outcome = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish() { return preview },
    async publishPlatformOntology() { writes += 1; return stagedResult('executed') },
  }, { ontologyId: 42, action: 'resume', planId: hashB })
  assert.equal(outcome.status, 'blocked')
  assert.equal(outcome.activePublish.status, 'drift')
  assert.equal(writes, 0)

  const activeStart = stagedFixture('start')
  activeStart.activePublish = { ...preview.activePublish, canResume: false }
  activeStart.capability = { available: false, code: 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN', required: '请继续、核对或停止。' }
  activeStart.blockers = [{ code: 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN', message: '已有未完成计划，不会自动重放。', nextStep: '请核对。' }]
  activeStart.basis = null
  activeStart.plan = { ...activeStart.plan, basis: null }
  const activeBlocked = await publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish() { return activeStart },
    async publishPlatformOntology() { writes += 1; return stagedResult('executed') },
  }, { ontologyId: 42 })
  assert.equal(activeBlocked.status, 'blocked')
  assert.equal(activeBlocked.activePublish.planHash, hashB)
  assert.equal(writes, 0)
})

test('one click never replays an unknown, in-flight, foreign, drifted or inconsistent active publish', async () => {
  for (const [status, patch] of [['unknown', {}], ['in-flight', {}], ['drift', {}],
    ['failed', { unknownStepIds: ['unverified'] }], ['failed', { ownerId: 'other' }],
    ['failed', { canResume: false }], ['failed', { failedStepId: 'other' }]]) {
    const preview = stagedFixture('resume')
    Object.assign(preview.activePublish, { status }, patch)
    preview.basis = preview.plan.basis = null
    preview.capability.available = false
    preview.publishPlan.blockers = preview.blockers = [{ code: 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN', message: '计划哈希' }]
    let reads = 0
    const result = await publishPlatformOntologyThroughBridge({
      previewPlatformOntologyPublish() { reads++; return preview },
      publishPlatformOntology() { assert.fail('unexpected write') },
    }, { projectId: 7, ontologyId: 42 })
    assert.equal(result.status, 'blocked')
    assert.equal(reads, 1)
  }
  const unsafe = stagedFixture('resume')
  unsafe.activePublish.status = 'unknown'
  await assert.rejects(publishPlatformOntologyThroughBridge({
    previewPlatformOntologyPublish: () => unsafe,
    publishPlatformOntology: () => assert.fail('unsafe resume'),
  }, { ontologyId: 42, action: 'resume', planId: hashB }), { code: 'PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW' })
})

test('an exact current rule match is read-only information, never a historical success', async () => {
  const preview = stagedFixture('resume')
  preview.activePublish.status = 'unknown'
  preview.activePublish.canResume = false
  preview.basis = preview.plan.basis = null
  preview.capability.available = false
  preview.publishPlan.blockers = preview.blockers = [{ code: 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN' }]
  const check = () => runOntologyPublishAction({ projectId: 7, ontologyId: 42, isCurrent: () => true,
    publish: () => ({ blocked: true, preview }) })
  assert.equal((await check()).review, true)
  preview.currentRuleMatches = true
  const notice = await check()
  assert.equal(notice.message, '当前本体已是最新。')
  assert.equal(notice.type, 'info')
  assert.equal(notice.progress.status, 'unknown')
  preview.blockers.push({ code: 'PLATFORM_ONTOLOGY_PUBLISH_HISTORY_INCOMPLETE' })
  assert.equal((await check()).review, true)
})

test('one click rejects inconsistent receipts even when the platform reports completion', async () => {
  for (const patch of [{ projectId: 8 }, { ontologyId: 43 }, { applied: false },
    { verification: { complete: true, platformReadback: true, sourceReadback: false } }]) {
    await assert.rejects(publishPlatformOntologyThroughBridge({
      previewPlatformOntologyPublish: () => stagedFixture('start'),
      publishPlatformOntology: () => ({ ...stagedResult(), ...patch }),
    }, { ontologyId: 42, projectId: 7 }), { code: 'PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED' })
  }
})

test('one click cannot mark incomplete or unrelated step receipts as published', async () => {
  for (const change of [{ unknownStepIds: undefined }, { unknownStepIds: 'unknown' }, { pendingStepIds: ['unconfirmed'] },
    { failedStepId: undefined }, { ownerId: 'someone-else' }, { domainId: 'different' }, { projectId: 9 }, { ontologyId: 99 }]) {
    const result = stagedResult()
    Object.assign(result.planState, change)
    await assert.rejects(publishPlatformOntologyThroughBridge({
      previewPlatformOntologyPublish: () => stagedFixture(),
      publishPlatformOntology: () => result,
    }, { ontologyId: 42, projectId: 7 }), { code: 'PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED' })
  }
})

test('stop and publish receipts cannot be interchanged or attached to another model', async () => {
  for (const [action, status, change] of [
    ['start', 'stopped', {}], ['stop', 'executed', {}], ['stop', 'stopped', { ontologyId: 41 }],
    ['stop', 'stopped', { projectId: 8 }], ['stop', 'stopped', { attribution: null }],
    ['start', 'already_synchronized', { ontologyId: 43, applied: false }],
  ]) {
    await assert.rejects(publishPlatformOntologyThroughBridge({
      previewPlatformOntologyPublish: () => stagedFixture(action),
      publishPlatformOntology: () => ({ ...stagedResult(status === 'already_synchronized' ? 'executed' : status), status, ...change }),
    }, { ontologyId: 42, projectId: 7, action, ...(action === 'stop' ? { planId: hashB } : {}) }),
    { code: 'PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED' })
  }
})

test('one click shows concise outcomes; unknown results are read-only and cancellation does not submit again', async () => {
  const context = { projectId: 7, ontologyId: 42, isCurrent: () => true }
  let reads = 0, writes = 0
  const read = () => { reads++; throw Error('offline') }
  const action = error => runOntologyPublishAction({ ...context, read, publish: () => { writes++; throw error } })
  assert.match((await action({ code: 'USER_CANCELLED' })).message, /已取消/)
  assert.match((await action({ status: 403 })).message, /权限/)
  assert.equal(reads, 0)
  const unknown = await action({ outcomeKind: 'unknown', message: '计划哈希' })
  assert.equal(unknown.review, true)
  assert.match(unknown.message, /尚未确认/)
  assert.equal(reads, 1)
  assert.equal((await runOntologyPublishAction({ ...context, read, previous: unknown })).review, true)
  assert.equal(reads, 2)
  assert.equal(writes, 3)
  for (const status of ['noop', 'already_synchronized']) {
    const notice = await runOntologyPublishAction({ ...context, read, publish: () => ({ status, message: '手动核对' }) })
    assert.equal(notice.message, '当前本体已是最新。')
  }
  const incomplete = await runOntologyPublishAction({ ...context, read, publish: () => ({ status: 'executed', result: { verification: { complete: false } } }) })
  assert.equal(incomplete.review, true)
  assert.notEqual(incomplete.type, 'success')
})

test('partial results only read back; stale results never replace the current selection', async () => {
  let current = true, writes = 0, reads = 0
  const context = { projectId: 7, ontologyId: 42, isCurrent: () => current,
    publish() { writes++; return { status: 'partial' } } }
  const preview = stagedFixture('start')
  const read = () => { reads++; return preview }
  const partial = await runOntologyPublishAction({ ...context, read })
  assert.equal(partial.review, true)
  assert.notEqual(partial.type, 'success')
  assert.deepEqual([writes, reads], [1, 1])
  const stale = await runOntologyPublishAction({ ...context, read() { current = false; return read() } })
  assert.equal(stale, null)
  assert.deepEqual([writes, reads], [2, 2])
  current = true
  const blocked = async code => runOntologyPublishAction({ ...context, read,
    publish: () => ({ blocked: true, preview: { ...preview, blockers: [{ code }] } }) })
  assert.match((await blocked('PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_REQUIRED')).message, /同名/)
  assert.match((await blocked('PLATFORM_ONTOLOGY_OBJECT_GOVERNANCE_UNVERIFIED')).message, /治理字段/)
  assert.deepEqual([writes, reads], [2, 2])
})

test('GEWU-R7 staged A-B-A context switch discards an old preview before confirmation or write', async () => {
  let generation = 1
  let writes = 0
  let resolvePreview
  const pendingPreview = new Promise(resolve => { resolvePreview = resolve })
  const call = publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish() { return pendingPreview },
    async publishPlatformOntology() { writes += 1; return stagedResult('executed') },
  }, { ontologyId: 42, isCurrent: () => generation === 1 })
  generation = 2
  generation = 3
  resolvePreview(stagedFixture('start'))
  const error = await call.catch(reason => reason)
  assert.equal(error.code, 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED')
  assert.equal(writes, 0)
})

test('GEWU-R6.2 stale A-B-A preview never calls confirmation or write', async () => {
  let generation = 1
  let resolvePreview
  let publishCalls = 0
  const pendingPreview = new Promise(resolve => { resolvePreview = resolve })
  const call = publishPlatformOntologyThroughBridge({
    async previewPlatformOntologyPublish() { return pendingPreview },
    async publishPlatformOntology() { publishCalls += 1; return verifiedResult(42) },
  }, { ontologyId: 42, isCurrent: () => generation === 1 })
  generation = 2
  generation = 3
  resolvePreview(previewWritable(42))
  await assert.rejects(call, error => error.code === 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED')
  assert.equal(publishCalls, 0)
})

test('GEWU-R6.1 sync production bridge calls the named operations with the selected ontology id', async () => {
  const calls = []
  const member = {
    key: 'sync',
    instance: {
      operationIdOf(key, name) {
        calls.push(['operationIdOf', key, name])
        return `sync.${name}`
      },
      async readOperation(operationId, payload) {
        calls.push(['readOperation', operationId, payload.input.args])
        return { kind: 'json', value: previewWritable(77) }
      },
      async writeOperation(operationId, payload) {
        calls.push(['writeOperation', operationId, payload.call.input.args])
        return {
          decision: 'confirm',
          response: { kind: 'dispatched', outcome: { kind: 'success', data: { result: verifiedResult(77) } } },
        }
      },
    },
  }
  const writeResultData = result => {
    assert.equal(result.response.outcome.kind, 'success')
    return { result: result.response.outcome.data.result }
  }
  const outcome = await publishPlatformOntologyThroughBridge(
    createSyncPlatformOntologyBridge(member, writeResultData),
    { ontologyId: 77 },
  )
  assert.equal(outcome.status, 'executed')
  assert.deepEqual(calls, [
    ['operationIdOf', 'sync', 'previewPlatformOntologyPublish'],
    ['readOperation', 'sync.previewPlatformOntologyPublish', [77]],
    ['operationIdOf', 'sync', 'publishPlatformOntology'],
    ['writeOperation', 'sync.publishPlatformOntology', [77]],
  ])
})

test('GEWU-R7 sync production bridge forwards resume action and plan identity to the shared named operation', async () => {
  const calls = []
  const planId = hashB
  const options = { action: 'resume', planId }
  const member = {
    key: 'sync',
    instance: {
      operationIdOf(_key, name) { calls.push(['operationIdOf', name]); return `sync.${name}` },
      async readOperation(operationId, payload) {
        calls.push(['readOperation', operationId, payload.input.args])
        return { kind: 'json', value: stagedFixture('resume') }
      },
      async writeOperation(operationId, payload) {
        calls.push(['writeOperation', operationId, payload.call.input.args])
        return { decision: 'confirm', response: { kind: 'dispatched', outcome: { kind: 'success', data: { result: stagedResult('executed') } } } }
      },
    },
  }
  const outcome = await publishPlatformOntologyThroughBridge(
    createSyncPlatformOntologyBridge(member, response => ({ result: response.response.outcome.data.result })),
    { ontologyId: 42, ...options },
  )
  assert.equal(outcome.status, 'executed')
  assert.deepEqual(calls, [
    ['operationIdOf', 'previewPlatformOntologyPublish'],
    ['readOperation', 'sync.previewPlatformOntologyPublish', [42, options]],
    ['operationIdOf', 'publishPlatformOntology'],
    ['writeOperation', 'sync.publishPlatformOntology', [42, { ...options, expectedBasisDigest: hashB }]],
  ])
})

test('GEWU-R6.3 sync entry reports a context switch after dispatch without claiming no write and retains the result', async () => {
  const calls = []
  let generation = 1
  let resolveWrite
  let startedResolve
  const started = new Promise(resolve => { startedResolve = resolve })
  const pending = new Promise(resolve => { resolveWrite = resolve })
  const result = verifiedResult(77)
  const member = {
    key: 'sync',
    instance: {
      operationIdOf(_key, name) { return `sync.${name}` },
      async readOperation(operationId, payload) {
        calls.push(['readOperation', operationId, payload.input.args])
        return { kind: 'json', value: previewWritable(77) }
      },
      async writeOperation(operationId, payload) {
        calls.push(['writeOperation', operationId, payload.call.input.args])
        startedResolve()
        return pending
      },
    },
  }
  const writeResultData = response => {
    assert.equal(response.response.outcome.kind, 'success')
    return { result: response.response.outcome.data.result }
  }
  const call = publishPlatformOntologyThroughBridge(
    createSyncPlatformOntologyBridge(member, writeResultData),
    { ontologyId: 77, isCurrent: () => generation === 1 },
  )
  await started
  generation = 2
  generation = 3
  resolveWrite({
    decision: 'confirm',
    response: { kind: 'dispatched', outcome: { kind: 'success', data: { result } } },
  })
  const failure = await call.catch(error => error)
  assert.equal(failure.code, 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH')
  assert.equal(failure.message.includes('未写入'), false)
  assert.equal(failure.details.dispatched, true)
  assert.equal(failure.details.ontologyId, 77)
  assert.equal(failure.details.result, result)
  assert.deepEqual(calls, [
    ['readOperation', 'sync.previewPlatformOntologyPublish', [77]],
    ['writeOperation', 'sync.publishPlatformOntology', [77]],
  ])
})
test('GEWU-R6.1 sync entry and modeling fusion both pass the selected ontology through the shared gate', () => {
  const entry = readFileSync(new URL('./src/entry.js', here), 'utf8')
  const build = readFileSync(new URL('../modeling/build.mjs', here), 'utf8')
  assert.match(entry, /createSyncPlatformOntologyBridge\(member, writeResultData\)/)
  assert.match(entry, /publishPlatformOntologyThroughBridge\(ontologyBridge, \{/)
  assert.match(entry, /typeof isCurrent !== 'function'/)
  assert.match(build, /context===contextEpoch/)
  assert.match(build, /publishPlatformOntologyThroughBridge\(requireBridge\(\),\{ontologyId:oid,action,/)
})

test('GEWU-R6.1 ontology submission stays separate from data/semantics publish and protects the release path', () => {
  const entry = readFileSync(new URL('./src/entry.js', here), 'utf8')
  const branch = entry.slice(entry.indexOf("path === '/v1/ontology/publish-platform'"), entry.indexOf("path === '/v1/analytics-semantics/publish-native'"))
  assert.doesNotMatch(branch, /publishNativeSemantics|publish-current|createOnnSyncRun|admin\/setSchema/)
  const build = readFileSync(new URL('../modeling/build.mjs', here), 'utf8')
  assert.match(build, /发布本体到 OntoPlato/)
  assert.match(build, /发布未完成。请核对当前差异/)
  assert.match(build, /未收到完整、可归因且逐步骤同源回读一致的发布回执/)
})
