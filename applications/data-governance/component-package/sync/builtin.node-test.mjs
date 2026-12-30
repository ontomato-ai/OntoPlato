import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { embedSyncView } from './sync-layout.mjs'
import { clearSyncPlatformBridge, getSyncPlatformBridge, setSyncPlatformBridge } from './src/bridge.js'

const read = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'))
const view = name => readFileSync(new URL('../../../../services/sync-engine/frontend/src/views/v2/' + name, import.meta.url), 'utf8')
const products = read('../../../../packages/data-engine-core/src/main/resources/productstorage/builtin-product-catalog.generated.json').items
const product = id => {
  const rows = products.filter(item => item.id === id)
  assert.equal(rows.length, 1, id)
  return rows[0]
}

test('native workbench points to the sync panel, projection and SDK component exactly once', () => {
  const panel = product('builtin-product-datagov-workbench')
  const sync = product('builtin-product-gewu-data-sync')
  const projection = product('builtin-product-gewu-data-sync-state')
  const component = product('@ontomato/sdk:GewuDataSync')
  for (const [from, to] of [[panel, sync], [sync, projection], [projection, component]]) {
    assert.match(from.name, /格物/)
    assert.equal(from.references.filter(edge => edge.targetId === to.id).length, 1)
  }
  assert.equal(projection.definition.visibility, 'platform')
})

test('a refreshed sync panel can remount before its previous bridge cleanup runs', () => {
  const previous = { request() {} }
  const current = { request() {} }
  try {
    setSyncPlatformBridge(previous)
    // The replacement's onMounted may finish before the old instance's onBeforeUnmount.
    setSyncPlatformBridge(current)
    assert.equal(getSyncPlatformBridge(), current)
    clearSyncPlatformBridge(previous)
    assert.equal(getSyncPlatformBridge(), current)
    clearSyncPlatformBridge(current)
    assert.equal(getSyncPlatformBridge(), null)
  } finally {
    clearSyncPlatformBridge(previous)
    clearSyncPlatformBridge(current)
  }
})

test('sync reads and operation targets match the merged B module', () => {
  const original = read('../../projections/datagov-data-sync-state.json')
  const current = product('builtin-product-gewu-data-sync-state').definition
  // The built-in semantic publisher is targetless, unlike the standalone SmartQA status read.
  assert.equal(original.data.syncSmartqaStatus.read, 'smartqaDomainStatus')
  assert.equal(current.operations.publishNativeSemantics.operation.id, 'sync.tools.publishSemantics')
  assert.equal(current.operations.publishNativeSemantics.target, undefined)
  assert.equal(current.data.syncSmartqaStatus, undefined)
  assert.doesNotMatch(embedSyncView('StartSyncV2.vue', view('StartSyncV2.vue')), /getSmartqaDomainStatus/)
  delete original.data.syncSmartqaStatus
  for (const key of ['inputs', 'outputs', 'data', 'operations']) {
    for (const [id, value] of Object.entries(original[key])) assert.deepEqual(current[key][id], value)
  }
  assert.equal(current.operations.cancelBatch.operation.id, 'sync.batches.cancelBatch')
  assert.equal(current.operations.resumeBatch.operation.id, 'sync.batches.resumeBatch')
  assert.notEqual(current.operations.cancelBatch.operation.id, current.operations.cancelRecord.operation.id)
  assert.ok(current.data.apiDispatches && current.data.flowOverview && current.data.syncContext)
  const sync = product('builtin-product-gewu-data-sync')
  for (const [key, name] of [['api', 'ApiSources'], ['flows', 'Flows'], ['tools', 'Tools']]) {
    const projection = product('builtin-product-gewu-sync-' + key)
    assert.equal(projection.definition.componentId, product('@ontomato/sdk:GewuSync' + name).id)
    assert.equal(sync.references.filter(r => r.targetId === projection.id).length, 1)
    assert.ok(Object.keys(projection.definition.data).length)
    for (const { operation, target } of Object.values(projection.definition.operations)) {
      assert.equal(operation.kind, 'PlatformOperation')
      if (target) assert.ok(projection.definition.inputs[target.input])
    }
  }
})

test('sync panel uses the source shell without the standalone authentication path', () => {
  const shell = embedSyncView('SyncV2Layout.vue', view('SyncV2Layout.vue'))
  assert.match(shell, /<main class="sync-v2-main">/)
  assert.match(shell, /router\.getRoutes\(\)/)
  assert.deepEqual([...shell.matchAll(/path: '([^']+)', label: '([^']+)'/g)].map(m => m[2]),
    ['概览', 'API 源', '同步任务', '同步编排', '数据工具'])
  assert.match(shell, /:disabled="item.disabled"/)
  assert.doesNotMatch(shell, /justify-content: stretch/)
  assert.match(shell, /@container gewu-sync \(max-width: 454px\)/)
  assert.doesNotMatch(shell, /allNavItems\.filter/)
  assert.match(shell, /repeat\(5, minmax\(0, 1fr\)\)/)
  assert.match(shell, /@container gewu-sync \(max-width: 900px\)/)
  assert.doesNotMatch(shell, /datagov-session|localStorage|window\.location|100vh/)
  assert.throws(() => embedSyncView('SyncV2Layout.vue', '<template/>'), /bootstrap/)
})

test('independent page owners survive sibling navigation and use only declared operations', () => {
  const html = readFileSync(new URL('component.html', import.meta.url), 'utf8')
  const owners = readFileSync(new URL('src/feature-members.js', import.meta.url), 'utf8')
  for (const name of ['api', 'flows', 'tools']) assert.ok(html.includes('<slot name="' + name + '"'))
  assert.match(owners, /bindFeature\(key, useMember\(\)\)/)
  assert.doesNotMatch(owners, /fetch\(|XMLHttpRequest|datagov-session|localStorage/)
  const runs = embedSyncView('SyncRunsV2.vue', view('SyncRunsV2.vue'))
  assert.ok(product('builtin-product-gewu-data-sync-state').definition.data.taskCounts)
  assert.match(runs, /taskCounts\?\.failed/)
  assert.doesNotMatch(runs, /Number\(syncSummary\.value\./)
  const exportPage = embedSyncView('ManualExport.vue', view('../application/ManualExport.vue'))
  assert.doesNotMatch(exportPage, /一键生成并下载|完成后将自动下载|@click="downloadArchive/)
})

test('one API confirmation for a frozen selection, quiet cancellation and distinct capability results', async () => {
  const modal = embedSyncView('ApiSourceSyncModal.vue', view('../../components/sync/ApiSourceSyncModal.vue'))
  const actions = ['certifyBinding', 'certifySelectedBindings'].map(name =>
    modal.slice(modal.indexOf('async function ' + name + '(')).match(/^[\s\S]*?\n}/)[0])
  const calls = [], messages = [], errors = { 1: 'previous' }
  let result = { cancelled: true }, refreshes = 0
  const wizard = runInNewContext(actions.join('\n') + '\n;({ certifyBinding, certifySelectedBindings })', {
    form: { resource_binding_ids: [1, 2, 3] }, props: { projectId: 7 },
    certifying: { value: false }, certifyingId: { value: null }, certifyErrors: errors,
    friendlyApiError: error => error.message, refresh: async () => { refreshes++ },
    message: { warning: text => messages.push(text), error: assert.fail, success: assert.fail },
    api: { application: { certifyApiSourceBinding: async (id, body) => {
      calls.push([id, body.binding_ids?.join(',')])
      return result
    } } },
  })
  await wizard.certifyBinding({ id: 3 })
  await Promise.all([wizard.certifySelectedBindings(), wizard.certifySelectedBindings()])
  assert.deepEqual(calls, [[3, undefined], [1, '1,2,3']])
  assert.deepEqual(errors, { 1: 'previous' })
  assert.deepEqual(messages, [])
  assert.equal(refreshes, 0)
  result = { results: [{ id: 1, certified: true }, { id: 2, certified: false }, { id: 3, error: '请求超时' }] }
  await wizard.certifySelectedBindings()
  assert.equal(calls.length, 3)
  assert.equal(refreshes, 1)
  assert.deepEqual(errors, { 3: '请求超时' })
  assert.match(messages[0], /1 张通过，1 张未通过，1 张请求失败/)
})

test('overview remains the landing page except for task deep links', () => {
  const entry = readFileSync(new URL('src/entry.js', import.meta.url), 'utf8')
  const api = readFileSync(new URL('../../../../services/sync-engine/frontend/src/api/index.js', import.meta.url), 'utf8')
  assert.match(entry, /query\.batch_id \|\| query\.run \? '\/runs' : '\/start'/)
  const start = embedSyncView('StartSyncV2.vue', view('StartSyncV2.vue'))
  assert.match(start, /@click="publishNativeSemantics"/)
  assert.match(start, /发布到 OntoPlato/)
  assert.doesNotMatch(start, /getNativeSemanticStatus/)
  assert.match(api, /publishNativeSemantics: projectId => request/)
  assert.match(entry, /member\.instance\.writeOperation\(operationId, \{\s*call: \{ target: null, input: \{ project_id:/)
  assert.match(entry, /operationIdOf\(member\.key, 'publishNativeSemantics'\)/)
  assert.doesNotMatch(entry, /useMemberOperation\('publishNativeSemantics'\)/)
  assert.match(start, /disabled title="[^"]+">添加目标<\/a-button>/)
  assert.match(start, /@click="startData"/)
  assert.match(start, /startFlow\('data', receipt.id\)/)
  assert.doesNotMatch(embedSyncView('TargetsV2.vue', view('TargetsV2.vue')), /ensurePlatformTarget/)
  const state = product('builtin-product-gewu-data-sync-state').definition
  assert.equal(state.data.platformTargets.source.type.id, 'platform:SyncTarget')
  assert.equal(state.operations.usePlatformTarget.operation.id, 'sync.targets.usePlatformTarget')
  assert.equal(state.operations.usePlatformTarget.target.input, 'platformTarget')
  assert.equal(state.operations.publishNativeSemantics.operation.id, 'sync.tools.publishSemantics')
  assert.equal('target' in state.operations.publishNativeSemantics, false)
  assert.match(start, /@container gewu-sync \(max-width: 980px\)/)
})

test('target toolbar keeps the original icons without exposing unbound actions', () => {
  const actions = embedSyncView('TargetActions.vue', view('TargetActions.vue'))
  const controls = [...actions.matchAll(/<a-button\b([^>]*)>/g)].map(match => match[1])
  assert.deepEqual(controls.map(attrs => attrs.match(/aria-label="([^"]+)"/)[1]),
    ['发起数据同步', '发起语义同步', '索引维护', '测试连接', '编辑目标', '删除目标'])
  assert.deepEqual(controls.map(attrs => /\bdisabled\b/.test(attrs)), [false, false, true, true, true, true])
  assert.doesNotMatch(actions, /emit\('(indexes|test|edit|delete)'\)/)
  const targets = embedSyncView('TargetsV2.vue', view('TargetsV2.vue'))
  assert.doesNotMatch(targets, /@click="openMigrations/)
  assert.match(targets, /\.target-compact-head,\s*\.target-compact-row\s*{\s*grid-template-columns: minmax\(0, 1fr\) 94px 76px 64px 148px;/)
  const runs = embedSyncView('SyncRunsV2.vue', view('SyncRunsV2.vue'))
  assert.match(runs, /@click="goFlows">自定义流程<\/a-button>/)
  assert.match(runs, /loadFlow\(\), loadApiDispatches\(\)/)
  assert.doesNotMatch(runs, /deleteReleaseBatch\(projectId.value, record.release_batch_id\)/)
})

test('narrow panels expose the original task cards and keep batch confirmation', () => {
  const runs = embedSyncView('SyncRunsV2.vue', view('SyncRunsV2.vue'))
  assert.match(runs, /@container gewu-sync \(max-width: 960px\)\s*{\s*\.sync-run-cards\s*{\s*display: grid;/)
  assert.match(runs, /@confirm="deleteBatchRecord\(card\.batch\)"/)
  assert.match(runs, /@confirm="deleteBatchRecord\(record\)"/)
  for (const name of ['StartSyncV2.vue', 'SyncWizardV2.vue', 'TargetsV2.vue']) {
    assert.doesNotMatch(embedSyncView(name, view(name)), /@media\s*\(max-width/)
  }
  const drawer = view('BatchDetailDrawer.vue')
  assert.equal(embedSyncView('BatchDetailDrawer.vue', drawer), drawer)
})
