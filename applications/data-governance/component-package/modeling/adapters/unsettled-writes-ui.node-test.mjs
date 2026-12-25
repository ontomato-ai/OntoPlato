import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const build = await readFile(new globalThis.URL('../build.mjs', import.meta.url), 'utf8')
const wrapper = await readFile(new globalThis.URL('../../../../../packages/apps-sdk/src/entries/GewuModelingWorkbench.vue', import.meta.url), 'utf8')

test('native workbench reuses the existing alert, popconfirm and button controls without adding CSS or direct API access', () => {
  assert.match(build, /inject\('gewu\.unsettledWrites',null\)/)
  assert.match(build, /createUnsettledWriteController/)
  assert.match(build, /<a-alert v-if="unsettledRows\.length\|\|unsettledView\.error"/)
  assert.match(build, /<a-popconfirm/)
  assert.match(build, /@confirm="reconcileUnsettledWrite\(row\.intentId\)"/)
  assert.match(build, /@click="refreshUnsettledWrites"/)
  assert.doesNotMatch(build, /<a-space v-if="unsettledRows\.length\|\|unsettledView\.error" wrap>\s*<\/a-space>/)
  assert.match(build, /由我核对并结清/)
  assert.match(build, /有尚未结算的本体写入/)
  assert.doesNotMatch(build, /\.gewu-unsettled|gewu-unsettled/)
  const start = build.indexOf("const unsettledPort=inject('gewu.unsettledWrites'")
  const end = build.indexOf('const composerConfig=ref(null)', start)
  assert.ok(start >= 0 && end > start)
  const feature = build.slice(start, end)
  assert.doesNotMatch(feature, /\/api\/|fetch\s*\(|XMLHttpRequest|requestWorkbench|requestBackend/)
  assert.match(feature, /unsettledWrites\.reconcile\(intentId\)/)
})

test('SDK wrapper exposes the native host operations and never calls governance directly', () => {
  assert.match(wrapper, /provide\("gewu\.unsettledWrites"/)
  assert.match(wrapper, /settings\?\.readUnsettledWrites/)
  assert.match(wrapper, /settings\.reconcileUnsettledWrite/)
  const providerStart = wrapper.indexOf('// Reuse the platform\'s authenticated host operations')
  const providerEnd = wrapper.indexOf('watch(display', providerStart)
  assert.ok(providerStart >= 0 && providerEnd > providerStart)
  const provider = wrapper.slice(providerStart, providerEnd)
  assert.doesNotMatch(provider, /\/api\/panel-operations|nodeApiFetch|XMLHttpRequest|fetch\s*\(|requestWorkbench/)
})

test('reopen, session switch, answer and run completion refresh the trusted list; reconciliation stays explicit', () => {
  assert.match(build, /onMounted\(\(\)=>\{void refreshUnsettledWrites\(\)\}\)/)
  assert.match(build, /watch\(id,\(\)=>\{void refreshUnsettledWrites\(\)\}\)/)
  assert.match(build, /watch\(busy,\(now,before\)=>\{if\(before&&!now\)void refreshUnsettledWrites\(\)\}\)/)
  assert.match(build, /watch\(question,\(now,before\)=>\{if\(before&&!now\)void refreshUnsettledWrites\(\)\}\)/)
  assert.match(build, /void refreshUnsettledWrites\(\)/)
  const start = build.indexOf("const unsettledPort=inject('gewu.unsettledWrites'")
  const end = build.indexOf('const composerConfig=ref(null)', start)
  const feature = build.slice(start, end)
  const calls = [...feature.matchAll(/unsettledWrites\.reconcile\(/g)]
  assert.equal(calls.length, 1, 'only the explicit user action may invoke reconciliation')
})