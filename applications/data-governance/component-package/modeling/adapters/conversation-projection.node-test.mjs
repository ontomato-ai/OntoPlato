import test from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {assistantOutput,conversationTurns,interruptOf,decisionAnswer,interruptedModeling} from './conversation-projection.mjs'
import {ontologyWriteArgs,checkOntologyReceipt,currentOntologyEvidence,canvasEvidence,turnCanvasEvidence,currentModelReadArgs,modelGraph} from './source-context.mjs'

function stoppedWrite(){
  const change={action:'batch_write',payload:{objects:Array(8).fill({class_name:'not-for-display'})}}
  const tool={kind:'tool',runId:'r',toolName:'page_action',status:'completed',
    input:JSON.stringify({operation:'modeling.gewu_writeOntology',input:{args:[change]}},null,2),
    output:JSON.stringify({status:'not_executed',reason:'view_unavailable',current:{known:false}})}
  return {id:'r',status:'stopped',stopReason:'error',errorMessage:'请回到页面再试',process:[
    ...Array(17).fill({...tool,input:'{}',output:'{"status":"executed"}'}),
    {...tool,status:'failed',output:'Invalid arguments for tool page_action'},tool]}
}

test('only the final public receipt, not completed, a previous tool or assistant text, describes the interruption',()=>{
  const run=stoppedWrite(), state=interruptedModeling(run)
  assert.match(state.notice,/本批 8 个对象的写入未执行/)
  assert.doesNotMatch(JSON.stringify(state),/not-for-display|batch_write/)
  const chat=[{role:'user',id:'u',content:'建模'},{role:'assistant',id:'a',content:'正在提交'}]
  const suggestions=q=>conversationTurns(chat,q,state).at(-1).sections[1].items[0].suggested_next_questions
  assert.deepEqual(suggestions(null),[state.suggestion])
  assert.deepEqual(suggestions({interrupt_id:'q'}),[])
  for(const patch of [{status:'running'},{stopReason:'cancelled'},{errorMessage:'other'}])
    assert.equal(interruptedModeling({...run,...patch}),null)
  for(const patch of [{runId:'old'},{kind:'toolPreparing'},{output:'{}'},{status:'unknown'},
    {output:'{"status":"executed"}'},{output:'not JSON'},{input:'{'},{toolName:'read'},
    {input:'{"operation":"modeling.gewu_sourceOverview"}'}]){
    const result=interruptedModeling({...run,process:[...run.process,{...run.process.at(-1),...patch}]})
    assert.equal(result.suggestion,undefined)
    assert.doesNotMatch(result.notice,/8 个对象/)
  }
  assert.match(interruptedModeling({...run,process:undefined}).notice,/未能确认/)
})

test('reconnect only reconciles history and model; explicit continuation needs scope and edit access, not a page action',async()=>{
  const source=await readFile(new URL('../build.mjs',import.meta.url),'utf8')
  const page={kind:'page',pageKey:'datagov-workbench-main',entryInstances:{}}
  const ref=value=>({value})
  const run=stoppedWrite(),state=interruptedModeling(run)
  const log=[],ctx={id:ref('s'),recovery:ref(state),busy:ref(false),loading:ref(false),switching:ref(false),submittingTurn:ref(false),
    backgroundRunning:ref(false),listLoading:ref(false),reloadList:()=>log.push('directory'),
    question:ref(null),modelingSession:ref(true),savingMode:ref(false),modeError:ref(false),readSessionMode:async()=>{},
    input:ref(''),notice:ref(''),nativeModelContext:ref({projectId:7,ontologyId:0,emptyProject:true}),
    manualOpen:ref(false),directMappingOpen:ref(false),directPreview:ref(null),document:{visibilityState:'visible'},
    canvasEvidence,scheduleModelRead:()=>log.push('scheduleRead'),editableModel:()=>ctx.liveCanvas.ready(),nextTick:async()=>{},refreshHistory:async()=>{log.push('history');return run.id},liveCanvas:{ready:()=>true},
    scopeId:ref(7),activeWorkbenchPageContext:ref({projectId:7}),buildPageExecutionContextEvidence:()=>({}),
    refs:ref([]),current:ref(null),normalizeContextRef:x=>x,currentOntologyEvidence,turnCanvasEvidence,visibleModel:()=>true,
    member:{data:{read:async name=>{log.push(name);return {status:'ready',value:{projectId:7,ontologyId:null,sources:[]}}}}},
    requireBridge:()=>({currentPage:()=>page}),presentation:async()=>{throw Error('unexpected browser dependency')},
    send:async bind=>{const obj=await bind(ctx.id.value);log.push('sent');return obj},log}
  const slice=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)))
  const {reconcileVisibleTurn,submitChat}=Function(...Object.keys(ctx),
    'let checkingResume=false,contextEpoch=0;async function loadNativeModelContext(){contextEpoch++;log.push("model")}'+
    slice('async function reconcileVisibleTurn','onMounted(')+slice('async function submitChat','function handleAdviceActionSelected')+
    ';return {reconcileVisibleTurn,submitChat}')(...Object.values(ctx))
  await reconcileVisibleTurn()
  assert.deepEqual(log,['history','scheduleRead'])
  const {variables}=await submitChat(state.suggestion)
  assert.deepEqual(log.splice(0),['history','scheduleRead','history','model','sourceOverview','sent'])
  assert.equal(variables.current_ontology.state,'no_ontology')
  assert.equal(variables.execution_context.last_write,'not_executed')
  assert.doesNotMatch(JSON.stringify(variables),/batch_write|not-for-display/)
  ctx.document.visibilityState='hidden'
  await reconcileVisibleTurn()
  await submitChat(state.suggestion)
  assert.deepEqual(log,[])
  ctx.document.visibilityState='visible'
  run.id='changed'
  await submitChat(state.suggestion)
  assert.deepEqual(log.splice(0),['history'])
  run.id='r'
  ctx.liveCanvas.ready=()=>false
  await submitChat(state.suggestion)
  assert.deepEqual(log.splice(0),['history','model'])
  ctx.liveCanvas.ready=()=>true
  const continued=await submitChat(state.suggestion.slice(0,-1))
  assert.equal(continued.presentationBinding,undefined)
  assert.deepEqual(continued.variables.live_canvas.page_action,[])
  assert.deepEqual(log,['history','model','sourceOverview','sent'])
  log.length=0
  ctx.id.value=null
  ctx.backgroundRunning.value=true
  ctx.document.visibilityState='hidden'
  await reconcileVisibleTurn()
  assert.deepEqual(log,[])
  ctx.document.visibilityState='visible'
  await reconcileVisibleTurn()
  assert.deepEqual(log,['directory'])
})

test('a UI command still needs an attached presentation',()=>{
  const page={kind:'page',pageKey:'datagov-workbench-main'}
  const context={pageKey:page.pageKey}
  const turn=initialPage=>turnCanvasEvidence({viewId:'view',initialPage},context,true,null)
  assert.throws(()=>turnCanvasEvidence(null,context,true,null),/未连接/)
  for(const p of [null,{...page,pageKey:'another'},page,{...page,entryInstances:{'modeling.gewu_writeOntology':''}}])
    assert.throws(()=>turn(p),/未发送/)
})

test('page actions come from this snapshot, not history, arbitrary entries or instance handles',()=>{
  const page={kind:'page',pageKey:'datagov-workbench-main',entryInstances:{
    'modeling.gewu_directMappingProposal':'private','modeling.gewu_tableSchema':'hidden','modeling.gewu_writeOntology':'hidden','modeling.gewu_drop':'private','sync.gewu_start':'private'}}
  const read=()=>turnCanvasEvidence({viewId:'private',initialPage:page},page,true,null)
  const before=read()
  assert.deepEqual(before,{connection:'ready',display:'current_ontology',page_action:['modeling.gewu_directMappingProposal']})
  page.entryInstances={'modeling.gewu_reviewOntologyRemoval':'another'}
  assert.deepEqual(read().page_action,['modeling.gewu_reviewOntologyRemoval'])
  assert.deepEqual(before.page_action,['modeling.gewu_directMappingProposal'])
})

test('a connected layout is not evidence of a persisted change or an unseen preview',()=>{
  const preview={sourceId:7,stamp:'private',graph:{
    classes:[{attributes:[{example:'private'}]},{attributes:[]}],relationships:[{}]}}
  assert.deepEqual(canvasEvidence(true,true,preview),{connection:'ready',display:'direct_mapping_preview',
    sourceId:7,objectCount:2,attributeCount:1,relationshipCount:1})
  assert.deepEqual(canvasEvidence(true,false,preview),{connection:'ready',display:'not_visible'})
  assert.deepEqual(canvasEvidence(false,true,null),{connection:'unavailable',display:'current_ontology'})
})

test('a fresh chat and the tree see the same active DataGov model without a session draft',async()=>{
  const ctx={projectId:7,ontologyId:12,loaded:true}
  const classes=Array.from({length:11},(_,i)=>({
    class_name:'Object'+i,domain:i<3?'public':'r104',
    attributes:Array.from({length:i===0?10:9},(_,j)=>({attr_key:'k'+j,sample:'not-for-chat'}))
  }))
  const graph={domains:[{name:'public'},{name:'r104'}],classes,relationships:[]}
  const calls=[]
  const ops={async readOntologyModel(id){
    calls.push(id)
    return {data:{id,project_id:7,model_json:JSON.stringify(graph),extra:'not-for-chat'}}
  }}
  let tree
  const facts=await currentOntologyEvidence(ops,ctx,m=>{tree=modelGraph(m.graph)})
  assert.deepEqual(calls,[12])
  assert.deepEqual([facts.domainCount,facts.objectCount,facts.attributeCount],[2,11,100])
  assert.deepEqual(facts.domains.map(d=>[d.label,d.objectCount,d.attributeCount]),[['public',3,28],['r104',8,72]])
  assert.equal(tree.classes.length,facts.objectCount)
  assert.equal(tree.classes.flatMap(c=>c.attributes).length,facts.attributeCount)
  assert.equal(facts.objectsTruncated,false)
  assert.doesNotMatch(JSON.stringify(facts),/not-for-chat|revision|draft|platform:/)
  graph.classes.push(...Array.from({length:30},(_,i)=>({class_name:'New'+i,attributes:[]})))
  const changed=await currentOntologyEvidence(ops,ctx)
  assert.deepEqual([changed.objectCount,changed.objects.length,changed.objectsTruncated],[41,40,true])
  assert.deepEqual(calls,[12,12])
  graph.classes[40].domain_key='r104'
  graph.relationships=null
  const grouped=await currentOntologyEvidence(ops,ctx)
  assert.equal(grouped.domains[1].objectCount,9)
  assert.equal(grouped.relationshipCount,0)
})

test('only an explicitly empty project means no ontology; a failure or stale scope never counts as zero',async()=>{
  const ctx={projectId:7,ontologyId:12,loaded:true}
  const empty=await currentOntologyEvidence({},{projectId:7,ontologyId:0,emptyProject:true})
  assert.deepEqual(empty,{state:'no_ontology',projectId:7,ontologyId:null})
  for(const response of [null,{id:12,project_id:8,classes:[]},{id:2,project_id:7,classes:[]},
    {id:12,project_id:7,model_json:{revision:0}}, {id:12,project_id:7,model_json:'invalid'}]){
    await assert.rejects(currentOntologyEvidence({readOntologyModel:async()=>response},ctx))
  }
  for(const name of ['readOntologyModel','readMappings']){
    assert.deepEqual(currentModelReadArgs(name,ctx,[]),[12])
    assert.deepEqual(currentModelReadArgs(name,ctx,['12']),[12])
    for(const args of [[1],[12,7],null])assert.throws(()=>currentModelReadArgs(name,ctx,args))
  }
  assert.throws(()=>currentModelReadArgs('readModelingDraft',ctx,[12]))
})

const q={requestId:'ask-1',message:'是否合并？',defaultAssumption:'不合并',options:[{label:'独立',isDefault:true},{label:'合并'}]}
const writeSummary='写入对象簇：客户、销售订单（共 2 项）。可能同时更新关联的属性、来源映射、业务域及关系，不发布版本。'
function modelingQuestion(target='新建本体'){
  return {requestId:'modeling-ask',message:'是否以“admin”的身份，对“'+target+'”执行“更新格物工作台”？\n'+writeSummary,
    defaultAssumption:'除非你选择执行，否则不会运行这项操作。',
    options:[{label:'不执行',isDefault:true},{label:'执行这项操作'}]}
}

test('GeWu confirmation describes modeling, preserving one real choice and the exact write scope',()=>{
  for(const target of ['新建本体','本体 12']){
    const ask=modelingQuestion(target),before=structuredClone(ask)
    Object.freeze(ask)
    const projected=interruptOf(ask),view=projected.questions[0]
    assert.equal(view.question,(target==='新建本体'?'确认创建本体并写入以下建模内容？':'确认将以下建模内容写入本体 12？')+'\n'+writeSummary)
    assert.doesNotMatch(view.question,/admin|的身份|更新格物工作台/)
    assert.equal(projected.ask_request_id,ask.requestId)
    assert.equal(projected.questions.length,1)
    assert.equal(view.required,true)
    assert.deepEqual(view.options.map(o=>[o.label,o.value,o.recommended]),[['不执行','不执行',false],['执行这项操作','执行这项操作',false]])
    assert.deepEqual(ask,before)
    for(const [index,option] of ask.options.entries()){
      assert.deepEqual(decisionAnswer(ask,{ask_request_id:ask.requestId,answer:{answers:[{selected:[option.label]}]}}),
        {message:option.label,selectedOption:index})
    }
    assert.equal(decisionAnswer(ask,{ask_request_id:ask.requestId,user_input:'执行这项操作'}).selectedOption,undefined)
    assert.equal(decisionAnswer(ask,{ask_request_id:ask.requestId,answer:{answers:[{skipped:true}]}}).selectedOption,undefined)
    assert.throws(()=>decisionAnswer(ask,{ask_request_id:ask.requestId,answer:{answers:[{selected:['执行这项操作'],custom:'改成其他对象'}]}}))
  }
})

test('old pending modeling cards use the same safe wording in all supported host confirmation languages',()=>{
  for(const target of ['新建本体','本体 12']){
    for(const [header,no,yes,detail,want] of [
      ['要以「admin」的身分對「'+target+'」執行「更新格物工作台」嗎？','不執行','執行此操作','只有你選擇執行時，才會執行此操作。',target==='新建本体'?'確認建立本體並寫入以下建模內容？':'確認將以下建模內容寫入本體 12？'],
      ['Run “Update GeWu workbench” on “'+target+'” as admin?','Do not execute','Execute this operation','This operation will not run unless you choose to execute it.',target==='新建本体'?'Create an ontology and apply the following modeling changes?':'Apply the following modeling changes to ontology 12?'],
    ]){
      const ask={...modelingQuestion(target),message:header+'\n'+writeSummary,defaultAssumption:detail,options:[{label:no,isDefault:true},{label:yes}]}
      assert.equal(interruptOf(ask).questions[0].question,want+'\n'+writeSummary)
      assert.equal(decisionAnswer(ask,{ask_request_id:ask.requestId,answer:{answers:[{selected:[yes]}]}}).selectedOption,1)
    }
  }
})

test('unrecognized, missing or unrelated confirmation content is preserved verbatim',()=>{
  const original=modelingQuestion()
  for(const patch of [
    {message:original.message.split('\n')[0]},
    {message:original.message.replace('更新格物工作台','删除整个本体')},
    {message:original.message.replace('新建本体','其他目标')},
    {message:original.message.replace(writeSummary,'发布不可撤销的新版本')},
    {defaultAssumption:'自定义默认处理'},
    {options:[{label:'不执行',isDefault:true},{label:'执行这项操作',isDefault:true}]},
    {message:q.message,options:q.options},
  ]){
    const ask={...original,...patch}
    assert.equal(interruptOf(ask).questions[0].question,ask.message)
  }
  // A username appearing in actual business content must remain visible.
  const ask={...original,message:original.message.replace('客户、销售订单','admin 用户对象')}
  assert.match(interruptOf(ask).questions[0].question,/admin 用户对象/)
})
const output={role:'assistant',content:'已检查。\nNEXT_QUESTIONS: ["继续", "查看", "继续"]'}
test('native chat uses process for decisions and footer suggestions only after resume',()=>{
  const items=[{id:'u',role:'user',content:output.content},output]
  const [user,answer,process]=conversationTurns(items,interruptOf(q))[0].sections
  assert.equal(user.items[0].content,output.content)
  assert.equal(answer.items[0].content,'已检查。')
  assert.deepEqual(answer.items[0].suggested_next_questions,[])
  assert.equal(process.items[0].raw.questions[0].options[0].recommended,true)
  assert.deepEqual(conversationTurns(items)[0].sections[1].items[0].suggested_next_questions,['继续','查看'])
  assert.equal(assistantOutput({content:'正文\nNEXT_QUESTIONS: [invalid]'}).content,'正文')
  assert.deepEqual(assistantOutput({content:'NEXT_QUESTIONS: ["旧"]\n正文\nNEXT_QUESTIONS: ["新"]\n'}).suggested_next_questions,['新'])
})

test('native chat projects AgentSession tool calls and reasoning into the process flow in order',()=>{
  const items=[
    {id:'u1',runId:'run-1',role:'user',content:'建模'},
    {id:'a1',runId:'run-1',role:'assistant',content:'先读取本体'},
    {id:'a2',runId:'run-1',role:'assistant',content:'已读取并写入'},
  ]
  const run={id:'run-1',status:'completed',createdAt:'2026-12-22T10:00:00.000Z',answerMessageId:'a2',process:[
    {kind:'input',key:'input:u1',runId:'run-1',order:0,messageId:'u1',text:'建模'},
    {kind:'note',key:'note:a1',runId:'run-1',order:1,messageId:'a1',text:'先读取本体',final:false},
    {kind:'thinking',key:'thinking:1',runId:'run-1',order:2,messageId:'a1',text:'检查对象和关系',status:'done'},
    {kind:'tool',key:'tool:t1',runId:'run-1',order:3,toolCallId:'t1',toolName:'page_action',activity:'other',text:'modeling.gewu_readOntologyModel',skill:null,status:'completed',input:'{"operation":"modeling.gewu_readOntologyModel"}',output:'{"success":true}'},
    {kind:'note',key:'note:a2',runId:'run-1',order:4,messageId:'a2',text:'已读取并写入',final:true},
  ]}
  const [turn]=conversationTurns(items,null,null,[run])
  const [user,answer,process,reasoning]=turn.sections
  assert.equal(user.items.length,1)
  assert.deepEqual(answer.items.map(item=>[item.id,item.sequence,item.content]),[
    ['a1',1,'先读取本体'],['a2',4,'已读取并写入'],
  ])
  assert.equal(reasoning.items.length,1)
  assert.deepEqual([reasoning.items[0].content,reasoning.items[0].sequence,reasoning.items[0].status],['检查对象和关系',2,'completed'])
  assert.equal(process.items.length,1)
  const tool=process.items[0]
  assert.deepEqual([tool.blockKind,tool.sequence,tool.status,tool.raw.event_type],['tool',3,'completed','display_tool_step'])
  assert.equal(tool.raw.tool_key,'page_action')
  assert.match(tool.title,/modeling\.gewu_readOntologyModel/)
  assert.deepEqual(tool.trace.args,{operation:'modeling.gewu_readOntologyModel'})
  assert.deepEqual(tool.trace.result_payload,{success:true})
})
test('only an explicit current-session choice changes host settings, never replies or leaks to another session',async()=>{
  const source=await readFile(new URL('../build.mjs',import.meta.url),'utf8')
  const setting=source.slice(source.indexOf('const panelSettings='),source.indexOf('const sourceViews=',source.indexOf('const panelSettings=')))
  const ref=value=>({value}),writes=[],pending=Promise.withResolvers(),held=Promise.withResolvers()
  const port={read:key=>key==='first'?pending.promise:key==='forbidden'?null:true,
    write:async(key,value)=>{writes.push([key,value]);return held.promise}}
  const id=ref('first'),busy=ref(false),sessionRun=ref({id:'r'}),session=ref(true)
  let change,dispose
  const ctx={inject:()=>port,ref,computed:fn=>({get value(){return fn()}}),watch:(_,fn)=>{change=fn;fn()},
    onBeforeUnmount:fn=>{dispose=fn},id,modelingSession:session,sessionRun,busy,switching:ref(false),askSubmittingId:ref('')}
  const mode=Function(...Object.keys(ctx),setting+';return {confirmBeforeExecute,changeSessionMode}')(...Object.values(ctx))
  const switchTo=async key=>{id.value=key;change();await Promise.resolve()}
  await switchTo('second');pending.resolve(false);await pending.promise
  assert.equal(mode.confirmBeforeExecute.value,true)
  busy.value=true;await mode.changeSessionMode();busy.value=false
  assert.deepEqual(writes,[])
  const request=mode.changeSessionMode();await mode.changeSessionMode()
  await switchTo('third');held.resolve(false);await request
  assert.equal(mode.confirmBeforeExecute.value,true)
  await switchTo('forbidden');await mode.changeSessionMode()
  sessionRun.value=null;await switchTo('new');await mode.changeSessionMode()
  assert.equal(mode.confirmBeforeExecute.value,null)
  assert.deepEqual(writes,[['second',false]])
  dispose()
})
test('host defaults are not business recommendations; preserve native option identity',()=>{
  for(const [no,yes,detail] of [
    ['不执行','执行这项操作','除非你选择执行，否则不会运行这项操作。'],
    ['Do not execute','Execute this operation','This operation will not run unless you choose to execute it.'],
  ]){
    const ask={...q,defaultAssumption:detail,options:[{label:no,isDefault:true},{label:yes}]}
    const view=interruptOf(ask).questions[0]
    assert.equal(view.options.some(o=>o.recommended),false)
    assert.match(view.detail,/取消本次操作/)
    for(const [index,value] of [no,yes].entries()){
      const a={selected:[value]}
      const payload={ask_request_id:q.requestId,answer:{answers:[a]}}
      assert.deepEqual(decisionAnswer(ask,payload),{message:value,selectedOption:index})
      a.custom='先修改'
      if(index===1)assert.throws(()=>decisionAnswer(ask,payload),/不能同时修改/)
      else assert.equal(decisionAnswer(ask,payload).selectedOption,undefined)
    }
    assert.equal(decisionAnswer(ask,{ask_request_id:q.requestId,user_input:yes}).selectedOption,undefined)
  }
})
test('only explicit option picks have indices; text and skipped answers never approve',()=>{
  const payload={ask_request_id:'ask-1',answer:{answers:[{selected:['合并']}]}}
  assert.deepEqual(decisionAnswer(q,payload),{message:'合并',selectedOption:1})
  assert.deepEqual(decisionAnswer(q,{ask_request_id:'ask-1',user_input:'合并'}),{message:'合并'})
  assert.equal(decisionAnswer(q,{...payload,answer:{answers:[{skipped:true}]}}).selectedOption,undefined)
  assert.throws(()=>decisionAnswer({...q,requestId:'new'},payload))
  assert.throws(()=>decisionAnswer(q,{...payload,files:[{}]}))
})
const ctx={projectId:7,ontologyId:9,canEdit:true,loaded:true}
const change={action:'batch_write',payload:{objects:[{class_name:'Order',attributes:[{name_en:'id'}]}]}}
test('native ontology changes are direct, scoped and never a draft or release',()=>{
  const args=ontologyWriteArgs('session',ctx,[change])
  assert.deepEqual(args,[7,9,'session',change])
  for(const action of ['modeling_draft','commit_revision','apply_operations','field_mappings','publish'])
    assert.throws(()=>ontologyWriteArgs('session',ctx,[{action,payload:{[action]:[{}]}}]))
  for(const key of ['current_user_id','project_id','ontology_id','human_confirmed','skip_predicate_contract'])
    assert.throws(()=>ontologyWriteArgs('session',ctx,[{...change,payload:{...change.payload,[key]:1}}]))
  assert.throws(()=>ontologyWriteArgs('session',{...ctx,canEdit:false},[change]))
  const receipt={success:true,project_id:7,ontology_id:9,action:'batch_write'}
  assert.equal(checkOntologyReceipt(receipt,args),9)
  for(const bad of [{success:false},{action:'domains'},{project_id:8},{ontology_id:1}]){
    assert.throws(()=>checkOntologyReceipt({...receipt,...bad},args))
  }
  const empty={...ctx,loaded:false,ontologyId:0,emptyProject:true}
  assert.equal(checkOntologyReceipt(receipt,ontologyWriteArgs('session',empty,[change])),9)
  assert.throws(()=>ontologyWriteArgs('session',empty,[{action:'attributes',payload:{attributes:[{}]}}]))
})
