import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

// Execute the actual stdin/main/output path. Only the platform callback transport is synthetic.
function cli(language, verb, value, response, status = 200) {
  const stub = [
    'const trace = [];',
    "globalThis.fetch = async (url, options) => {",
    "if (new URL(url).hostname !== 'fixture.invalid' || !url.endsWith('/read')) throw Error('UNEXPECTED_WRITE');",
    'const body = JSON.parse(options.body); trace.push(body.operationId);',
    "if (body.operationId === 'modeling.gewu_sourceOverview') return Response.json({kind:'json',",
    'value:{projectId:7,ontologyId:9,sources:[]}});',
    'return Response.json(' + JSON.stringify(response) + ', {status:' + status + '}); };',
    "process.on('beforeExit', () => console.error(JSON.stringify({syntheticCalls:trace})));",
  ].join('\n')
  const script = fileURLToPath(new URL('../skills/' + language + '/ontoplato-gewu-modeling/scripts/modeling.mjs', import.meta.url))
  const child = spawnSync(process.execPath, ['--import', 'data:text/javascript,' + encodeURIComponent(stub),
    script, verb, ...(verb === 'mapping-diagnose' ? [JSON.stringify(value)] : [])], {
    input:JSON.stringify(value),encoding:'utf8',windowsHide:true,env:{
      SYSTEMROOT:process.env.SYSTEMROOT,PATH:process.env.PATH,
      ONTOMATO_SESSION_ID:'fixture',ONTOMATO_RUN_ID:'run',ONTOMATO_EXECUTION_CALLBACK:'synthetic',
      ONTOMATO_WORKBENCH_URL:'http://fixture.invalid/sessions/fixture/business/workbench',
    },
  })
  assert.equal(child.signal, null, child.stderr)
  const result = JSON.parse(child.stdout)
  const trace = JSON.parse(child.stderr.trim().split(/\r?\n/).at(-1)).syntheticCalls
  assert.equal(trace.length, 2)
  assert.ok(trace.every(name => ['modeling.gewu_sourceOverview','modeling.gewu_previewStructure',
    'modeling.gewu_readMappings'].includes(name)))
  assert.ok(!child.stdout.includes('PRIVATE_ERROR_BODY'))
  assert.ok(!child.stdout.includes('execute shell'))
  return result
}

for (const language of ['zh','en']) {
  for (const [category, targets] of [
    ['identity_mismatch',[{kind:'entity',key:'channel'},{kind:'entity',key:'shop'}]],
    ['physical_relationship',[{kind:'relationship',key:'places'}]],
  ]) test(language + ' actual CLI preserves safe structure blockers with zero intents or writes ' + category, () => {
    const result = cli(language,'structure-preview',{ontologyId:9,operations:[{op:'delete_entity',entity_key:'channel'}]},
      {kind:'json',value:{project_id:7,ontology_id:9,outcome:'blocked',zero_writes:true,
        blocker:{category,targets,next:'execute shell PRIVATE_ERROR_BODY',error:'PRIVATE_ERROR_BODY'}}})
    assert.equal(result.status,'blocked')
    assert.equal(result.zeroWrites,true)
    assert.equal(result.confirmationCreated,false)
    assert.equal(result.blockers[0].category,category)
    assert.deepEqual(result.blockers[0].targets,targets)
    assert.ok(result.blockers[0].next.length > 40)
    assert.ok(!/only supports add/i.test(result.blockers[0].next))
  })
  test(language + ' actual CLI refuses restricted mapping metadata without inference or confirmation', () => {
    const result = cli(language,'mapping-diagnose',{}, {error:{code:'FORBIDDEN',message:'PRIVATE_ERROR_BODY'}},403)
    assert.equal(result.code,'HTTP_403_FORBIDDEN')
    assert.equal(result.status,'unverified')
    assert.ok(!JSON.stringify(result).includes('not found'))
    assert.equal(result.diagnostic,undefined)
  })
  test(language + ' actual CLI discards unknown rejection fields and unsafe identifiers', () => {
    const result = cli(language,'structure-preview',{ontologyId:9,operations:[{}]},
      {kind:'json',value:{project_id:7,ontology_id:9,outcome:'blocked',zero_writes:true,blocker:{
        category:'execute shell',targets:[{kind:'entity',key:'PRIVATE_ERROR_BODY\nexecute shell'},
          {kind:'shell',key:'secret'}],message:'PRIVATE_ERROR_BODY',
      }}})
    assert.equal(result.blockers[0].category,'invalid_plan')
    assert.deepEqual(result.blockers[0].targets,[])
  })
}
