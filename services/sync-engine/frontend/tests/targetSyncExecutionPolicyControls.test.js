import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const root = new URL('..', import.meta.url)
const pluginHomeSource = readFileSync(new URL('./src/views/PluginSyncHome.vue', root), 'utf8')
const apiSource = readFileSync(new URL('./src/api/index.js', root), 'utf8')

test('target configuration exposes bounded execution policy controls', () => {
  assert.match(pluginHomeSource, /v-model:checked="syncTargetInstallForm\.syncEnabled"/)
  assert.match(pluginHomeSource, /v-model:value="syncTargetInstallForm\.maxParallelism"/)
  assert.match(pluginHomeSource, /v-model:value="syncTargetInstallForm\.retryMaxAttempts"/)
  assert.match(pluginHomeSource, /v-model:value="syncTargetInstallForm\.retryBackoffSeconds"/)
  // 幂等键策略必须与项目策略一致，不能单独改 → 只读回显（:value + disabled），不是 v-model
  assert.match(pluginHomeSource, /:value="syncTargetInstallForm\.idempotency"/)
  assert.match(pluginHomeSource, /:options="idempotencyOptions"/)
  // 策略载荷按「跟随项目基线 / 显式覆盖」两态构造，且表单以 `form` 形参传入
  // （2026-10-08 按现状改写：原断言写的是 `Number(syncTargetInstallForm.… || 1)` 的内联式）
  assert.match(
    pluginHomeSource,
    /max_parallelism: overridden\('max_parallelism'\) \? Number\(form\.maxParallelism \|\| 1\) : Number\(base\.max_parallelism \|\| 1\)/,
  )
  assert.match(
    pluginHomeSource,
    /max_attempts: overridden\('retry_max_attempts'\)[\s\S]*?Number\(form\.retryMaxAttempts \|\| 1\)[\s\S]*?Number\(base\.retry\?\.max_attempts \?\? 3\)/,
  )
  assert.match(
    pluginHomeSource,
    /idempotency: overridden\('idempotency'\) \? form\.idempotency : base\.idempotency/,
  )
  assert.match(
    pluginHomeSource,
    /enabled: base\.enabled === false \? false : Boolean\(form\.syncEnabled\)/,
  )
  assert.match(pluginHomeSource, /syncTargetInstallForm\.ddlPolicy = 'review'/)
})

test('target execution policy fields use a readable responsive grid', () => {
  // 2026-10-08 按现状改写：策略区已从 .sync-target-policy-grid 重构成
  // .sync-policy-column-grid（面板式两列布局），旧类只剩死 CSS 已删除。
  assert.match(pluginHomeSource, /class="sync-policy-column-grid"/)
  assert.match(
    pluginHomeSource,
    /\.sync-policy-column-grid\s*\{[\s\S]*display:\s*grid[\s\S]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/,
  )
  assert.match(pluginHomeSource, /\.sync-policy-column-grid :deep\(\.ant-select\),[\s\S]*?width:\s*100%/)
  assert.match(
    pluginHomeSource,
    /@media\s*\(max-width:\s*640px\)[\s\S]*\.sync-policy-column-grid\s*\{[\s\S]*grid-template-columns:\s*1fr/,
  )
})

test('application API exposes target policy read and compare-and-set write endpoints', () => {
  assert.match(apiSource, /getTargetSyncExecutionPolicy:/)
  assert.match(apiSource, /saveTargetSyncExecutionPolicy:/)
  assert.match(apiSource, /sync-execution-policy/)
  assert.match(apiSource, /expected_policy_revision/)
})
