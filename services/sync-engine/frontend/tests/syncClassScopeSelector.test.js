import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(
  new URL('../src/components/sync/SyncClassScopeSelector.vue', import.meta.url),
  'utf8',
)

test('batch row-limit preset is gated by Set.size, not Set.length', () => {
  // userSelectedNames 是 computed 返回的 Set；Set 没有 `.length`（只有 `.size`）。
  // 若误用 `!userSelectedNames.length`，`undefined` 取反恒为 true，会导致
  // 「批量设置行数」下拉永远被禁用（用户点不动）。
  assert.match(source, /userSelectedNames\.size/)
  assert.doesNotMatch(source, /userSelectedNames\.length/)
  assert.match(source, /return new Set\(/)
  assert.match(source, /placeholder="批量设置行数"/)
  assert.match(source, /:disabled="disabled \|\| !userSelectedNames\.size"/)
})
