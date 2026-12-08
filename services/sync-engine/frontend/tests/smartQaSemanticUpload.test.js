import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const pageSource = readFileSync(new URL('../src/views/application/SmartQaSemanticSync.vue', import.meta.url), 'utf8')

test('semantic sync page supports direct term/knowledge upload without one-click sync', () => {
  assert.match(pageSource, /上传\{\{ pageTitle \}\}/)
  assert.match(pageSource, /openUploadModal/)
  assert.match(pageSource, /不依赖本体模型与数据/)
  assert.match(pageSource, /保存后立即发布到问数系统/)
  assert.match(pageSource, /批量导入/)
  assert.match(pageSource, /url: '\/v1\/analytics-semantics'/)
  assert.match(pageSource, /asset_type:\s*props\.assetType/)
  assert.match(pageSource, /publish-to-smartqa/)
  assert.match(pageSource, /asset_ids:\s*createdIds/)
  assert.match(pageSource, /FileReader|readAsText/)
  assert.match(pageSource, /metadata\.examples/)
  assert.match(pageSource, /metadata\.tags/)
})

test('semantic upload uses project-bound create payload with term/rule field split', () => {
  assert.match(pageSource, /project_id: currentProjectId\(\)/)
  assert.match(pageSource, /asset_type: props\.assetType/)
  assert.match(pageSource, /aliases: isTerm\.value \? entry\.aliases : \[\]/)
  assert.match(pageSource, /术语名称/)
  assert.match(pageSource, /知识标题/)
  assert.match(pageSource, /知识内容/)
  assert.match(pageSource, /normalizeBatchRow/)
})

test('semantic upload keeps the page free of left-border accent decorations', () => {
  assert.doesNotMatch(pageSource, /border-left/)
})
