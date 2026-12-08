import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'
import assert from 'node:assert/strict'

const source = readFileSync(
  resolve('src/views/application/NamespaceManagement.vue'),
  'utf8',
)

test('namespace cloud status treats successful sync config as synced', () => {
  assert.match(source, /function\s+isNamespaceSyncedToM3/)
  assert.match(source, /ns\??\.exists_on_m3/)
  assert.match(source, /ns\?\.config\?\.m3_synced/)
  assert.doesNotMatch(source, /v-if="ns\.exists_on_m3"/)
})

test('namespace cards hide M3 sync action after cloud exists', () => {
  assert.match(source, /v-if="!isNamespaceSyncedToM3\(ns\)"[\s\S]*?同步到M3/)
})

test('namespace management renders namespaces as responsive operation cards', () => {
  assert.match(source, /class="ns-card-grid"/)
  assert.match(source, /class="ns-card-head"/)
  assert.match(source, /class="ns-status-row"/)
  assert.match(source, /class="ns-action-row"/)
  assert.match(source, /grid-template-columns:\s*repeat\(auto-fill,\s*minmax\(320px,\s*420px\)\)/)
  assert.match(source, /justify-content:\s*start/)
  assert.match(source, /max-width:\s*420px/)
  assert.doesNotMatch(source, /grid-template-columns:\s*repeat\(auto-fit,\s*minmax\(320px,\s*1fr\)\)/)
  assert.doesNotMatch(source, /class="ns-list"/)
})

test('namespace creation shows M3 write progress and blocks duplicate submission', () => {
  const createFunction = source.match(
    /async function doCreate\(\)[\s\S]*?\n}\n\n\/\*\* 编辑命名空间/,
  )?.[0] || ''

  assert.match(source, /const createSubmitting = ref\(false\)/)
  assert.match(createFunction, /if \(createSubmitting\.value\) return/)
  assert.match(createFunction, /createSubmitting\.value = true[\s\S]*await request/)
  assert.match(createFunction, /finally \{[\s\S]*createSubmitting\.value = false/)
  assert.match(source, /:confirm-loading="createSubmitting"/)
  assert.match(source, /:cancel-button-props="\{ disabled: createSubmitting \}"/)
  assert.match(source, /:closable="!createSubmitting"/)
  assert.match(source, /class="namespace-create-progress"/)
  assert.match(source, /正在创建并写入 M3，请稍候/)
})
