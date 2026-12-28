import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { modelingMethods, writes } from '../../../../../packages/workbench-server/src/services/gewu/methods.mjs'

const file = path => readFile(new URL(path, import.meta.url), 'utf8')

test('visible manual-canvas structure entrypoints delegate to the native host editors', async () => {
  const build = await file('../build.mjs')
  assert.match(build, /provide\('gewu\.manual\.native\.v1', Object\.freeze\(\{/)
  for (const call of [
    "openEditor('node')",
    "handleNativeEditObject({ class_name: className })",
    "handleNativeCreateRelation({ fromclass: fromClass })",
    "void openEditor('edge', {}, row)",
    'openManualDomainEditor(null)',
    'openManualDomainEditor(String(domainKey))',
    'objectForm.class_name = name',
    'objectForm.class_alias = String(table.alias || name)',
  ]) {
    assert.ok(build.includes(call), 'native host mapping missing: ' + call)
  }
  for (const marker of [
    "const nativeHost=injectCanvasOps('gewu.manual.native.v1',null)",
    'nativeHost?.createObject',
    'nativeHost?.editObject',
    'nativeHost?.createRelation',
    'nativeHost?.editRelation',
    'nativeHost?.createDomain',
    'nativeHost?.editDomain',
    'nativeHost?.createFromTable',
    'window.addEventListener(\'gewu:manual-native-write\',__reloadNativeCanvas)',
  ]) {
    assert.ok(build.includes(marker), 'visible manual canvas is not delegated: ' + marker)
  }
})

test('manual canvas initializes an empty project through the declared native workspace operation', async () => {
  const build = await file('../build.mjs')
  assert.ok(build.includes("if(!Number(payload?.ontologyId||0)&&payload?.emptyProject&&typeof bridge.ensureWorkspace==='function')"))
  assert.ok(build.includes('await bridge.ensureWorkspace();await syncWorking();payload=await bridge.readDataSources()'))
  assert.ok(writes.includes('ensureWorkspace'))
  const panel = await file('../../../../../packages/builtin-panels/governance/datagov-workbench/panel.mjs')
  assert.ok(panel.includes("ensureWorkspace:write('ensureWorkspace','modeling')"))
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async (path, options = {}) => {
    calls.push({ path, method: options.method || 'GET', body: options.body })
    return { success: true, data: { id: 1, project_id: 7, status: 'draft', created: true } }
  })
  assert.deepEqual(await methods.ensureWorkspace(), {
    success: true, data: { id: 1, project_id: 7, status: 'draft', created: true },
  })
  assert.deepEqual(calls, [{ path: '/v1/ontology/ensure-workspace?project_id=7', method: 'POST', body: '{}' }])
})
