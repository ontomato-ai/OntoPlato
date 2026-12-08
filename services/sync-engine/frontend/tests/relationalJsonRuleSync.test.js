import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const pageSource = readFileSync(new URL('../src/views/application/RelationalJsonRuleSync.vue', import.meta.url), 'utf8')
const homeSource = readFileSync(new URL('../src/views/PluginSyncHome.vue', import.meta.url), 'utf8')

test('RelationalJsonRuleSync provides preview, download and one-click smartqa push', () => {
  assert.match(pageSource, /生成预览/)
  assert.match(pageSource, /下载 ontomap/)
  assert.match(pageSource, /relational-jsonrule\/preview/)
  assert.match(pageSource, /URL\.createObjectURL\(blob\)/)
  assert.match(pageSource, /ontomap-relational\.json/)
  // 用户拍板：直连 ontomap 允许手动推送问数系统（不再只下载）。
  assert.match(pageSource, /relational-jsonrule\/run/)
  assert.match(pageSource, /推送问数系统/)
  assert.match(pageSource, /手动推送/)
})

test('RelationalJsonRuleSync shows physical table description', () => {
  assert.match(pageSource, /物理表名/)
  assert.match(pageSource, /物理字段/)
  assert.match(pageSource, /数据库直连/)
})

test('PluginSyncHome includes relational_jsonrule capability for database targets', () => {
  assert.match(homeSource, /relational_jsonrule/)
  assert.match(homeSource, /RelationalJsonRuleSync/)
  assert.match(homeSource, /直连 ontomap/)
  assert.match(homeSource, /物理表名/)
})