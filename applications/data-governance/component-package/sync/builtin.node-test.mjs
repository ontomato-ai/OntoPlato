import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = path => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'))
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

test('sync reads and operation targets match the merged B module', () => {
  const original = read('../../projections/datagov-data-sync-state.json')
  const current = product('builtin-product-gewu-data-sync-state').definition
  for (const key of ['inputs', 'outputs', 'data', 'operations']) assert.deepEqual(current[key], original[key])
  assert.deepEqual(Object.keys(current.operations).sort(), ['cancelRecord', 'createRecord', 'deleteRecord', 'prepareRebuildTarget'])
  assert.equal(Object.keys(current.data).length, 10)
})
