import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const root = new URL('../../../../../', import.meta.url)
const read = path => readFileSync(new URL(path, root), 'utf8')
const dir = 'packages/builtin-panels/governance/datagov-workbench/'
const { manifest } = JSON.parse(read(dir+'panel.json'))
const declarations = JSON.parse(read(dir+'projections.json'))
const projections = new Map(declarations.map(row => [row.id, row.input]))
const panel = read(dir+'panel.mjs')
const html = read(dir+'panel.html')
const owners = new Map()

for (const [slot, member] of Object.entries(manifest.members)) {
  if (!member.target.projectionId) continue
  const projection = projections.get(member.target.projectionId)
  for (const [key, binding] of Object.entries(projection.operations)) {
    assert(!owners.has(key), 'ambiguous operation: '+key)
    owners.set(key, { slot, id: binding.operation.id })
  }
}

test('each native member has one placement and a reachable SDK component in the built catalog', () => {
  const { items } = JSON.parse(read('packages/data-engine-core/src/main/resources/productstorage/builtin-product-catalog.generated.json'))
  const records = new Map(items.map(item => [item.id, item]))
  const workbench = records.get('builtin-product-datagov-workbench')
  const entries = read('packages/apps-sdk/src/entries/gewu-modeling.ts')
  const mounted = Object.values(manifest.members).map(row => row.target.projectionId).filter(Boolean)
  assert.deepEqual(new Set(mounted), new Set(projections.keys()))
  assert.equal(new Set(mounted).size, mounted.length)
  assert.equal(Object.keys(manifest.members).length, projections.size + 1)
  for (const [slot, member] of Object.entries(manifest.members)) {
    const id = member.target.projectionId || member.target.panelId
    assert.equal(html.split('slot="'+slot+'"').length, 2, slot)
    assert.equal(workbench.references.filter(edge => edge.targetId === id).length, 1, slot)
    if (!member.target.projectionId) continue
    const projection = projections.get(id)
    assert(Object.keys(projection.data).length || Object.keys(projection.operations).length, id)
    assert.equal(projection.visibility, 'platform')
    assert(records.has(projection.componentId), projection.componentId)
    assert(records.get(id).references.some(edge => edge.targetId === projection.componentId))
    assert(entries.includes('default as '+projection.componentId.split(':')[1]+' }'))
    for (const port of ['inputs','outputs']) {
      assert.deepEqual(Object.keys(projection[port]).sort(), Object.keys(member[port] || {}).sort())
      for (const [name, {state}] of Object.entries(member[port] || {})) {
        assert.deepEqual(projection[port][name], manifest.state[state].type, slot+'.'+name)
      }
    }
  }
})

test('modeling cannot discover platform schema records or use manual drafts as project facts',()=>{
  const model=projections.get(manifest.members.modeling.target.projectionId)
  assert.deepEqual(Object.keys(model.data).sort(),['candidates','history','sourceOverview'])
  assert.doesNotMatch(JSON.stringify(declarations),/platform:(ObjectType|Relationship|Attribute)\b/)
  assert.doesNotMatch(JSON.stringify(model.operations),/ModelingDraft|objectTypes\.delete|relationships\.delete/)
  for(const operation of ['read','preview','save'])assert.equal(owners.get('gewu_'+operation+'ModelingDraft').slot,'canvas')
  assert.equal(owners.get('gewu_writeOntology').slot,'modeling')
  for(const key of ['selectedNode','selectedEdge'])assert.deepEqual(manifest.state[key].type,{kind:'scalar',type:'string'})
})

test('bridge resolves reads, writes and uploads to the declaring member, with no transport', async () => {
  // Local contract stub only. No connection, no server and no real side effects.
  // Skills invoke the server-owned operations directly, not the mounted human form bridge.
  const skills = ['zh', 'en'].map(lang => new Set(
    read('skills/'+lang+'/ontoplato-gewu-modeling/scripts/modeling.mjs').match(/[a-zA-Z]+[.]gewu_[a-zA-Z]+/g) || []
  ))
  for (const calls of skills) for (const binding of calls) {
    const [slot, key] = binding.split('.')
    assert.equal(owners.get(key)?.slot, slot, binding)
  }
  const registered = new Set()
  const bindings = new Map()
  let bridge
  const instance = {
    operationIdOf(slot, key) {
      assert.equal(owners.get(key)?.slot, slot, key)
      return slot+'.'+key
    },
    readOperation(id) { return { kind: 'json', value: id } },
    writeOperation(id) { return { response: { outcome: { kind: 'success', data: { result: id } } } } },
    uploadFile() { return { uploadId: 'fixture' } },
  }
  const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor
  await new AsyncFunction('mountPanel','usePanelContext','usePanelOperation','provide','shallowRef',
    panel.replace(/^import .*$/gm, '')
  )(view => view.setup(), () => ({instance}),
    (slot,key,options) => {
      const id = instance.operationIdOf(slot,key)
      registered.add(id)
      bindings.set(id,options)
    },
    (name,value) => { if (name==='gewu.modeling.ops.v1') bridge=value },
    value => ({value}))
  for (const [key, {slot,id}] of owners) {
    if (!key.startsWith('gewu_')) continue
    const name = key.slice(5)
    assert.equal(id, 'gewu.'+name)
    const call = bridge[name] || bridge.sourceChanges[name]
    if (!call) {
      assert(registered.has(slot+'.'+key) || skills.every(calls => calls.has(slot+'.'+key)), name)
      continue
    }
    assert.equal(await call({}), slot+'.'+key)
  }
  assert.equal(await bridge.ensureWorkspace(), 'modeling.gewu_ensureWorkspace')
  for (const name of ['directMappingProposal','modelingPrescan','writeOntology','reviewOntologyRemoval','sourceOverview','tableSchema','readOntologyModel','readMappings']) {
    assert(registered.has('modeling.gewu_'+name),name)
  }
  const removal = 'sources.gewu_deleteDatasources'
  const prepare = bindings.get(removal)?.prepareInput
  assert.equal(typeof prepare, 'function')
  assert.throws(() => prepare({args:[{op:'delete',user_confirmed:true}]}))
  assert.throws(() => prepare({args:[{op:'replace',user_confirmed:false}]}))
  const request = {args:[{op:'delete',user_confirmed:false}]}
  assert.deepEqual(prepare(request), request)
  assert(![...registered].some(name => name !== removal && /publish|rollback|unlock|delete|ModelingDraft/i.test(name)))
  assert(!/fetch\s*\(|XMLHttpRequest|datagov-session/.test(panel))
})

import { wizardBatches, scoreBySource } from '../adapters/wizard-sources.mjs'

test('direct mapping uses each source for joins and schema materialization', async () => {
  const proposals = [1,2].map(id => ({datasource_id:id, scope_hash:'same',
    entities:[{table_name:'t'+id}]}))
  const body = {scope_hash:'same', datasource_id:1, entities:proposals.flatMap(p => p.entities),
    domains:[{name:'shared'}], relationships:[{source_table:'t2',target_table:'t2'}]}
  const batches = wizardBatches(body, proposals)
  assert.deepEqual(batches.map(b => [b.datasource_id,b.entities[0].table_name,b.relationships.length,b.domains.length]),
    [[1,'t1',0,1],[2,'t2',1,0]])
  const result = await scoreBySource(body.relationships, proposals, {
    readExpectedMatch: async (id,rows) => ({relationships:rows.map(() => id)})
  })
  assert.deepEqual(result.relationships,[2])
  assert.throws(() => wizardBatches({...body,scope_hash:'changed'},proposals), /范围/)
  assert.throws(() => wizardBatches(body,[proposals[0],proposals[0]]), /不唯一/)
  assert.throws(() => wizardBatches({...body,relationships:[{source_table:'t1',target_table:'t2'}]},proposals), /跨源/)
})
