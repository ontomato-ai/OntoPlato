// Public conversation projection only: no tool execution or model changes inferred from text.
export function assistantOutput(message){
  // Mirror zhiShu KernelNextStepMixin: last marker wins, malformed markers
  // are removed rather than leaking an internal protocol line into the chat.
  let values=message.suggested_next_questions
  const content=message.content.replace(/^[ \t]*NEXT_QUESTIONS:[ \t]*(.*)$/gim,(_,json)=>{
    try{values=JSON.parse(json)}catch{values=[]}
    return ''
  }).replace(/\n{3,}/g,'\n\n').trim()
  const suggestions=[]
  for(const item of Array.isArray(values)?values:[]){
    const value=typeof item==='string'?item:item?.question||item?.prompt||item?.label||item?.title
    const text=typeof value==='string'?value.replace(/\s+/g,' ').trim():''
    if(text&&!suggestions.includes(text))suggestions.push(text)
    if(suggestions.length===4)break
  }
  return {...message,content,summary:content,suggested_next_questions:suggestions}
}

// AgentSession has no question-kind discriminator. Match the host's safety
// copy only for display; never derive an approval or a mode from its text.
function panelChoice(q){
  const [no,yes]=q.options||[]
  return q.options?.length===2&&no?.isDefault===true&&!yes?.isDefault&&(
    (no.label==='不执行'&&yes?.label==='执行这项操作'&&q.defaultAssumption==='除非你选择执行，否则不会运行这项操作。')||
    (no.label==='不執行'&&yes?.label==='執行此操作'&&q.defaultAssumption==='只有你選擇執行時，才會執行此操作。')||
    (no.label==='Do not execute'&&yes?.label==='Execute this operation'&&q.defaultAssumption==='This operation will not run unless you choose to execute it.'))
}

// Adapt only this application's known modeling confirmation for display.
// Keep the persisted question, request ID, choices and answer contract intact.
function modelingConfirmationMessage(q,approval){
  if(!approval||typeof q.message!=='string')return q.message
  const lineEnd=q.message.indexOf('\n')
  if(lineEnd<0)return q.message
  const header=q.message.slice(0,lineEnd),summary=q.message.slice(lineEnd+1)
  if(!/^写入(?:对象簇|对象|属性|关系|业务域)：[^\r\n]+（共 \d+ 项）。/.test(summary))return q.message
  const zh=/^是否以“[^\r\n]*”的身份，对“(新建本体|本体 [1-9]\d*)”执行“更新格物工作台”？$/.exec(header)
  const tw=/^要以「[^\r\n]*」的身分對「(新建本体|本体 [1-9]\d*)」執行「更新格物工作台」嗎？$/.exec(header)
  const en=/^Run “Update GeWu workbench” on “(新建本体|本体 [1-9]\d*)” as [^\r\n]+\?$/.exec(header)
  const match=zh||tw||en
  if(!match)return q.message
  const create=match[1]==='新建本体'
  const title=en
    ? create?'Create an ontology and apply the following modeling changes?':'Apply the following modeling changes to ontology '+match[1].slice(3)+'?'
    : tw
      ? create?'確認建立本體並寫入以下建模內容？':'確認將以下建模內容寫入本體 '+match[1].slice(3)+'？'
      : create?'确认创建本体并写入以下建模内容？':'确认将以下建模内容写入'+match[1]+'？'
  return title+'\n'+summary
}

export function interruptOf(q){
  if(!q?.requestId)return null
  const approval=panelChoice(q)
  const detail=approval?q.defaultAssumption+' 选择「'+q.options[0].label+'」会取消本次操作；仅输入文字或跳过也不会执行。':q.defaultAssumption
  return {interrupt_id:q.requestId,ask_request_id:q.requestId,ask_status:'pending',param_name:'decision',
    questions:[{id:'decision',question:modelingConfirmationMessage(q,approval),detail:detail||'',input_kind:q.options?.length?'select':'text',
      required:true,options:(q.options||[]).map(o=>({value:o.label,label:o.label,description:o.description,recommended:!approval&&!!o.isDefault}))}]}
}

// AgentSession.history exposes the public process projection, not the
// runtime's private toolExecutions. A "completed" tool can be not_executed.
// Only the terminal receipt is evidence. Never retain or replay tool inputs.
export function interruptedModeling(run){
  if(!run?.id||run.status!=='stopped'||run.stopReason!=='error'||
    !['请回到页面再试','Please return to the page and try again.'].includes(run.errorMessage))return null
  const unknown={runId:run.id,notice:'页面连接中断，未能确认上次操作的结果。请先核对当前本体，不要重复提交。'}
  const tool=Array.isArray(run.process)?run.process.findLast(item=>item?.kind==='tool'||item?.kind==='toolPreparing'):null
  if(tool?.kind!=='tool'||tool.runId!==run.id||tool.toolName!=='page_action'||tool.status!=='completed')return unknown
  try{
    const result=JSON.parse(tool.output)
    if(result?.status!=='not_executed'||!['view_unavailable','not_viewing_session'].includes(result.reason))return unknown
    const {operation,input}=JSON.parse(tool.input)
    if(operation!=='modeling.gewu_writeOntology')return {...unknown,notice:'页面或会话连接中断，最后一次页面操作未执行。请回到原会话核对进度。'}
    const change=input?.args?.[0]
    if(!change?.action||!change.payload||typeof change.payload!=='object')return unknown
    const count=change?.action==='batch_write'&&Array.isArray(change.payload?.objects)?change.payload.objects.length:0
    return {runId:run.id,notice:'页面连接中断，'+(count?'本批 '+count+' 个对象的写入':'最后一笔建模写入')+'未执行。继续时先回读当前本体，只补未完成的部分。',
      suggestion:'继续上次建模，先核对当前本体，只补未完成的部分。'}
  }catch{return unknown}
}

function parsedToolObject(text){
  try{const value=JSON.parse(String(text||''));return value&&typeof value==='object'&&!Array.isArray(value)?value:{}}catch{return{}}
}

// AgentSession.history exposes the public process projection separately from messages.
// ChatView needs tool entries in its `process` section; otherwise earlier assistant
// notes collapse into an apparently empty "过程" and their paragraph spacing looks like blank gaps.
function toolTurnItem(entry,run,sequence){
  const labels={edit:'编辑文件',run:'运行命令',skill:'调用技能',schema:'查看结构',values:'查询取值',query:'查询',knowledge:'检索知识',dataset:'查看数据集',compute:'计算'}
  const preparing=entry.kind==='toolPreparing'
  const toolName=preparing?'':String(entry.toolName||'')
  const title=preparing?'准备调用工具':(labels[entry.activity]||[toolName,entry.text].filter(Boolean).join(' · ')||'工具调用')
  const presentationKind=entry.activity==='edit'?'file_write':entry.activity==='run'?'code_execution':'external'
  const input=String(entry.input||'')
  const output=String(entry.output||'')
  const args=parsedToolObject(input)
  let result=null
  if(output){
    try{const parsed=JSON.parse(output);result=parsed&&typeof parsed==='object'?parsed:{data:{value:output}}}catch{result={data:{value:output}}}
  }
  const status=preparing?(run.status==='stopped'?'unknown':'running'):entry.status
  const timestamp=run.createdAt||entry.timestamp||''
  const display={title,summary:String(entry.text||''),tool_key:toolName,display_tool_key:toolName,presentation_kind:presentationKind,...(preparing?{compact:true}:{})}
  const trace={tool_key:toolName,args,...(result?{result_payload:result}:{}),...(output?{stdout:output}:{})}
  return {
    id:run.id+':'+entry.key,blockKind:'tool',presentationKind,title,summary:String(entry.text||''),
    status,timestamp,sequence,input,output,display,trace,
    raw:{...entry,event_type:'display_tool_step',display_tool_key:toolName,tool_key:toolName,tool_name:toolName,display,trace},
    files:[],artifacts:[],action_links:[],
  }
}

function reasoningTurnItem(entry,run,sequence){
  const timestamp=run.createdAt||entry.timestamp||''
  return {id:run.id+':'+entry.key,blockKind:'reasoning',status:entry.status==='streaming'?'running':'completed',content:String(entry.text||''),timestamp,sequence,raw:entry}
}

export function conversationTurns(items,interrupt,recovery,runs=[]){
  const result=[]
  const start=id=>result.push({id,sections:[{kind:'user',items:[]},{kind:'output',items:[]},{kind:'process',items:[]},{kind:'reasoning',items:[]}]})
  const runList=(Array.isArray(runs)?runs:[]).filter(run=>run&&run.id)
  const runStates=new Map()
  let cursor=0
  for(const run of runList){
    const entries=Array.isArray(run.process)?run.process:[]
    const noteOrder=new Map()
    entries.forEach((entry,index)=>{if(entry?.kind==='note'&&entry.messageId){const order=Number.isFinite(Number(entry.order))?Number(entry.order):index;noteOrder.set(entry.messageId,cursor+order)}})
    runStates.set(run.id,{run,entries,noteOrder,base:cursor})
    cursor+=entries.length+1
  }
  const turnByRunId=new Map()
  for(const m of items){
    const user=m.role==='user'
    if(user||!result.length)start(m.id)
    const turn=result.at(-1)
    const state=m.runId?runStates.get(m.runId):null
    if(state&&!turnByRunId.has(state.run.id))turnByRunId.set(state.run.id,turn)
    if(user){
      const item={...m,summary:m.content}
      turn.sections[0].items.push({...item,sequence:turn.sections[0].items.length,blockKind:'user_message',status:'completed'})
      continue
    }
    const item=assistantOutput(m)
    if(!item.content)continue
    if(interrupt)item.suggested_next_questions=[]
    if(!String(item.content).trim())continue
    const fallbackIndex=turn.sections[1].items.length
    const sequence=state?(state.noteOrder.has(m.id)?state.noteOrder.get(m.id):state.base+state.entries.length+fallbackIndex):fallbackIndex
    turn.sections[1].items.push({...item,sequence,blockKind:'assistant_message',status:'completed'})
  }
  // Some live runs have only process entries until their first text arrives; keep them visible in the active turn.
  for(const state of runStates.values()){
    const turn=turnByRunId.get(state.run.id)||(state.run.status==='running'?result.at(-1):null)
    if(!turn)continue
    state.entries.forEach((entry,index)=>{
      const order=Number.isFinite(Number(entry.order))?Number(entry.order):index
      const sequence=state.base+order
      if(entry.kind==='tool'||entry.kind==='toolPreparing')turn.sections[2].items.push(toolTurnItem(entry,state.run,sequence))
      else if(entry.kind==='thinking')turn.sections[3].items.push(reasoningTurnItem(entry,state.run,sequence))
    })
  }
  // Use ChatView's own suggestion -> draft path, never an automatic send.
  if(!interrupt&&recovery?.suggestion){
    const last=result.at(-1)?.sections[1].items.at(-1)
    if(last)last.suggested_next_questions=[recovery.suggestion]
  }
  if(interrupt){
    if(!result.length)start(interrupt.interrupt_id)
    result.at(-1).sections[2].items.push({sequence:Number.MAX_SAFE_INTEGER,id:'question:'+interrupt.interrupt_id,blockKind:'interaction',status:'pending',raw:interrupt})
  }
  return result
}

export function decisionAnswer(q,payload){
  if(!q?.requestId||q.requestId!==payload?.ask_request_id||payload.files?.length)throw Error('问题已变化或含附件，请核对当前会话')
  const a=payload.answer?.answers?.[0]
  if(a?.skipped)return {message:'跳过此问题，不授权任何写操作。'}
  const custom=(a?.custom||payload.user_input||'').trim()
  if(a?.selected?.length){
    const index=q.options?.findIndex(o=>o.label===a.selected[0])??-1
    if(index<0||a.selected.length!==1)throw Error('选项已变化，请重新选择')
    if(custom&&index===1&&panelChoice(q))throw Error('执行时不能同时修改内容。请清空补充说明后再确认，或选择不执行并说明修改要求。')
    if(custom)return {message:a.selected[0]+'：'+custom}
    return {message:a.selected[0],selectedOption:index}
  }
  if(!custom)throw Error('请先回答当前问题')
  return {message:custom}
}
