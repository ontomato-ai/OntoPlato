import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const modalSource = readFileSync(new URL('../src/components/sync/OnnOneClickSyncModal.vue', import.meta.url), 'utf8')
const historySource = readFileSync(new URL('../src/components/sync/OnnSyncHistoryModal.vue', import.meta.url), 'utf8')
const homeSource = readFileSync(new URL('../src/views/PluginSyncHome.vue', import.meta.url), 'utf8')
const apiSource = readFileSync(new URL('../src/api/index.js', import.meta.url), 'utf8')
const storeSource = readFileSync(new URL('../src/stores/application.js', import.meta.url), 'utf8')

test('OnnOneClickSyncModal offers a cancel action while the run is active', () => {
  assert.match(modalSource, /取消同步/)
  assert.match(modalSource, /cancelSync/)
  assert.match(modalSource, /emit\('cancel'\)/)
  assert.match(modalSource, /'cancel',/)
  assert.match(modalSource, /cancelling/)
})

test('PluginSyncHome handles the cancel event and calls the store', () => {
  assert.match(homeSource, /@cancel="handleOnnOneClickCancel"/)
  assert.match(homeSource, /handleOnnOneClickCancel/)
  assert.match(homeSource, /cancelOnnSyncRun/)
})

test('api and store expose cancelOnnSyncRun', () => {
  assert.match(apiSource, /onn-sync-runs\/\$\{runId\}\/cancel/)
  assert.match(storeSource, /async function cancelOnnSyncRun/)
  assert.match(storeSource, /cancelOnnSyncRun,/)
})

test('OnnSyncHistoryModal offers cancel and view-progress for active runs', () => {
  assert.match(historySource, /查看进度/)
  assert.match(historySource, /isActiveRun/)
  assert.match(historySource, /emit\('cancel', record\)/)
  assert.match(historySource, /emit\('view-progress', record\)/)
  assert.match(historySource, /'cancel'/)
  assert.match(historySource, /'view-progress'/)
})

test('PluginSyncHome handles history cancel and view-progress actions', () => {
  assert.match(homeSource, /@cancel="handleOnnSyncHistoryCancel"/)
  assert.match(homeSource, /@view-progress="handleOnnSyncHistoryViewProgress"/)
  assert.match(homeSource, /handleOnnSyncHistoryCancel/)
  assert.match(homeSource, /handleOnnSyncHistoryViewProgress/)
  assert.match(homeSource, /startOnnSyncPolling\(runId\)/)
})