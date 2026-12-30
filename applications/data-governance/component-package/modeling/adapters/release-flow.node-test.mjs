import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {ontologyWriteArgs} from './source-context.mjs'

const script=readFileSync(new URL('../build.mjs',import.meta.url),'utf8')
const part=(from,to)=>{const i=script.indexOf(from),j=script.indexOf(to,i+1);assert(i>=0&&j>i);return script.slice(i,j)}
const ref=value=>({value})
const computed=fn=>({get value(){return fn()}})
function harness(status='current'){
  const ctx={loaded:true,ontologyId:2,projectId:1,canPublish:true,canConfirm:true,canEdit:true}
  const state={status,current_fingerprint:'A'}
  const writes=[],checks=[]
  const env={
    ref,computed,reactive:value=>value,provide:()=>{},antMessage:{info:assert.fail,warning:assert.fail},
    createUuid:()=> 'fixture',nativeOntologyModel:ref({updated_at:'t0'}),nativeModelContext:ref(ctx),
    directPreview:ref(false),governanceCheckState:ref(state),governanceCheckPending:ref(false),
    governanceTodoState:ref({loaded:true,blockingCount:0,items:[]}),notice:ref(''),
    releaseProjectId:computed(()=>ctx.projectId),releaseOntologyId:computed(()=>ctx.ontologyId),
    releasePendingCandidate:ref(null),releaseLatestPublishedVersion:ref(''),releaseNextVersion:ref('v1.0'),
    releaseLifecycleSummary:ref({primary_state:'working_copy',working_copy:{semantic_hash:'x'}}),
    syncWorking:async()=>{},loadReleaseChainState:async()=>{},
    requireBridge:()=>({
      readGovernanceTodos(){throw Error('should read the matching check result')},
      async startWorkbenchCheck(id,ack){
        checks.push([id,ack]);state.status='current'
        return {check_state:state,governance:{items:[],blocking_count:0}}
      },
      async publishCurrent(id,data){
        writes.push([id,data]);env.releaseLatestPublishedVersion.value=data.version;return {success:true}
      }
    })
  }
  for(const name of ['Open','Version','Submitting','Preparing','Error','BlockedHint','BlockedKind','PublishedVersion'])env['releaseFirstPublish'+name]=ref('')
  env.releasePublishedDelivery=ref(null)
  const api=Function(...Object.keys(env),
    part('function applyGovernancePayload','function runGovernanceCheck')+
    part('function publishPermissionError','const releaseCanPublish')+
    part('let firstPublishRequest=','async function submitReleaseWaiver')+
    'return {open:openReleasePublishModal,send:confirmFirstPublish,retry:releaseCheckRetry}')(...Object.values(env))
  return {env,ctx,state,writes,checks,...api}
}

const input={description:'首发验证'}
test('expired or missing checks are refreshed explicitly; retry does not publish or lose the chosen version',async()=>{
  for(const status of ['not_run','stale','failed']){
    const h=harness(status)
    await h.open(); await h.send(input)
    assert.equal(h.writes.length,0);assert.equal(h.checks.length,0)
    assert.match(h.env.releaseFirstPublishError.value,/运行发布检查/)
    assert.deepEqual(h.retry.value,{pid:1,oid:2})
    await h.open('run-check')
    assert.deepEqual(h.checks,[[2,false]]);assert.equal(h.writes.length,0)
    assert.equal(h.env.releaseFirstPublishError.value,'')
    await Promise.all([h.send(input),h.send(input)])
    assert.deepEqual(h.writes,[[2,{...input,version:'v1.0',request_id:'fixture'}]])
    assert.equal(h.env.releaseFirstPublishPublishedVersion.value,'v1.0')
  }
})
test('fresh preflight stops on revoked permissions, blockers, active AI or a changed work copy',async()=>{
  for (const [change,reason] of [
    [h=>h.ctx.canPublish=false,/发布权限/],[h=>h.ctx.canConfirm=false,/版本确认/],
    [h=>h.ctx.canEdit=false,/模型编辑/],[h=>h.ctx.ontologyId=9,/切换/],
    [h=>h.state.active_ai=true,/AI/],[h=>h.state.status='refreshing',/正在运行/],
    [h=>h.env.governanceTodoState.value.blockingCount=1,/1 项阻断/],
    [h=>h.env.nativeOntologyModel.value.updated_at='t1',/工作稿/]
  ]){
    const h=harness();await h.open();change(h);await h.send(input)
    assert.match(h.env.releaseFirstPublishError.value||h.env.releaseFirstPublishBlockedHint.value,reason)
    assert.equal(h.writes.length,0)
  }
})
test('old retry cannot check another ontology',async()=>{
  const h=harness('stale');await h.open();await h.send(input);h.ctx.ontologyId=3
  await h.open('run-check');assert.deepEqual(h.checks,[]);assert.deepEqual(h.writes,[])
})
test('relationships-only repair uses native relationships, not object rewrites or flat realization',()=>{
  const ctx={canEdit:true,loaded:true,ontologyId:2,projectId:1}
  const row={source_entity_key:'customer',target_entity_key:'order',predicate_zh:'下达',predicate_en:'places',
    relationship_key:'customer_places_order',cardinality:'one_to_many',boundary_decision:'keep_as_relationship',
    decision_reason:'fixture',relationship_definition:{version:'object-relationship/v1',realization:'deferred'}}
  const send=(action,r)=>ontologyWriteArgs('session',ctx,[{action,payload:{relationships:[r]}}])
  assert.throws(()=>send('batch_write',row),/action="relationships"/)
  assert.throws(()=>send('relationships',{...row,boundary_decision:null}),/对象边界/)
  assert.throws(()=>send('relationships',{...row,realization:'deferred'}),/relationship_definition/)
  assert.deepEqual(send('relationships',row),[1,2,'session',{action:'relationships',payload:{relationships:[row]}}])
})
