import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const root = new URL('..', import.meta.url)
const pluginHomeSource = readFileSync(new URL('./src/views/PluginSyncHome.vue', root), 'utf8')
const apiSource = readFileSync(new URL('./src/api/index.js', root), 'utf8')
const storeSource = readFileSync(new URL('./src/stores/application.js', root), 'utf8')
const systemPanelSource = readFileSync(new URL('../../frontend/src/components/system-settings/SystemPluginPanel.vue', root), 'utf8')
const pluginBaseSource = readFileSync(new URL('../../backend/plugins/base.py', root), 'utf8')

test('relational target definitions expose MySQL and PostgreSQL connection fields', () => {
  assert.match(pluginHomeSource, /key:\s*'mysql'/)
  assert.match(pluginHomeSource, /key:\s*'postgresql'/)
  assert.match(pluginHomeSource, /sslmode/)
  assert.match(pluginHomeSource, /syncTargetInstallForm\.ssl/)
  assert.match(pluginHomeSource, /syncTargetInstallForm\.sslmode/)
})

test('target plugin state is loaded and managed through the application API', () => {
  assert.match(apiSource, /getTargetPlugins:/)
  assert.match(apiSource, /enableTargetPlugin:/)
  assert.match(apiSource, /disableTargetPlugin:/)
  assert.match(storeSource, /const targetPlugins = ref\(\[\]\)/)
  assert.match(storeSource, /async function fetchTargetPlugins/)
  assert.match(storeSource, /async function enableTargetPlugin/)
  assert.match(storeSource, /async function disableTargetPlugin/)
  assert.match(pluginHomeSource, /fetchTargetPlugins\(\)/)
})

test('host plugin management preserves remote target plugin metadata and exposes actions', () => {
  assert.match(pluginBaseSource, /target_plugins/)
  assert.match(systemPanelSource, /target_plugins/)
  assert.match(systemPanelSource, /getTargetPlugins/)
  assert.match(systemPanelSource, /enableTargetPlugin|disableTargetPlugin/)
})
