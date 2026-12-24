// Keep source data and conversation text separate. Only the schema summary
// crosses the chat boundary. The graph is always rebuilt from authorized data.
const norm=v=>String(v||'').trim().toLowerCase()
const unwrap=r=>r?.data??r
// Shared by the tree, streaming refresh and turn evidence. Missing permission,
// malformed data and a different project must never become an empty graph.
export function checkedOntology(payload, {projectId,ontologyId}){
  const row=unwrap(payload)
  if(!Number.isSafeInteger(projectId)||projectId<1||!Number.isSafeInteger(ontologyId)||ontologyId<1||
     Number(row?.project_id)!==projectId||Number(row?.id)!==ontologyId)
    throw Error('当前项目或本体已变化，请刷新工作台后再试。')
  let graph=row.model_json??row
  if(typeof graph==='string')graph=JSON.parse(graph)
  if(!Array.isArray(graph?.classes)||!Array.isArray(graph.domains??[])||!Array.isArray(graph.relationships??[])||
     graph.classes.some(c=>!c?.class_name||!Array.isArray(c.attributes??[])))
    throw Error('未读到完整的本体结构，请刷新工作台后再试。')
  return {...row,id:ontologyId,graph}
}

// Only model identifiers, labels and counts enter the prompt. Never forward a
// connection, sample, field definition, mapping expression or session record.
export async function currentOntologyEvidence(ops,ctx,onRead){
  const {projectId,ontologyId}=ctx
  if(!Number.isSafeInteger(projectId)||projectId<1)throw Error('当前项目尚未就绪。')
  if(ctx.emptyProject===true&&!ontologyId)return {projectId,ontologyId:null,state:'no_ontology'}
  if(!ctx.loaded||!ontologyId)throw Error('未能核对右侧本体，不能将读取失败当作空模型。')
  const model=checkedOntology(await ops.readOntologyModel(ontologyId),ctx)
  onRead?.(model)
  const {graph}=model
  const {classes}=graph
  const domains=graph.domains??[],relationships=graph.relationships??[]
  const domainKey=c=>String(c.domain_key??c.domain??'')
  // Count the entire graph, not just the bounded list of object labels.
  const totals=new Map()
  for(const c of classes){
    const key=domainKey(c)
    if(!key)continue
    const counts=totals.get(key)??{objectCount:0,attributeCount:0}
    counts.objectCount++
    counts.attributeCount+=c.attributes?.length??0
    totals.set(key,counts)
  }
  const groups=domains.slice(0,40).map(d=>{
    const key=String(d.domain_key??d.id??d.name??'')
    return {key:key.slice(0,128),label:String(d.name||d.name_zh||key).slice(0,128),
      ...(totals.get(key)??{objectCount:0,attributeCount:0})}
  })
  const objects=classes.slice(0,40).map(c=>({
    key:String(c.class_name).slice(0,128),label:String(c.class_alias||c.name_zh||c.class_name).slice(0,128),
    domainKey:domainKey(c).slice(0,128),
    attributeCount:c.attributes?.length??0,
  }))
  return {projectId,ontologyId,state:'current',domainCount:domains.length,objectCount:classes.length,
    attributeCount:classes.reduce((n,c)=>n+(c.attributes?.length??0),0),relationshipCount:relationships.length,
    domains:groups,domainsTruncated:domains.length>groups.length,objects,objectsTruncated:classes.length>objects.length}
}

// A preview is a view of a source, never a replacement for current_ontology.
// Record only the visible projection, not the source rows or session/view IDs.
export function canvasEvidence(ready,visible,preview){
  const connection=ready?'ready':'unavailable'
  if(!visible)return {connection,display:'not_visible'}
  if(!preview)return {connection,display:'current_ontology'}
  const {classes,relationships}=preview.graph
  return {connection,display:'direct_mapping_preview',sourceId:preview.sourceId,
    objectCount:classes.length,attributeCount:classes.reduce((n,c)=>n+(c.attributes?.length??0),0),
    relationshipCount:relationships.length}
}

// A live transport is not a tool declaration. Describe only the callbacks
// actually mounted in this turn's page snapshot, never their instance IDs.
// These are routing hints, not authority to execute or evidence of a result.
const modelingEntries=['modeling.gewu_reviewOntologyRemoval','modeling.gewu_directMappingProposal']
export function turnCanvasEvidence(binding,context,visible,preview){
  if(!binding?.viewId)throw Error('实时画布尚未连接，未发送。请保持当前会话在前台，连接恢复后重试。')
  const page=binding.initialPage
  if(page?.kind!=='page'||!page.pageKey||page.pageKey!==context?.pageKey)
    throw Error('当前格物页面尚未就绪或已切换，未发送。请回到原会话再试。')
  const entries=page.entryInstances
  const mounted=modelingEntries.filter(key=>Object.hasOwn(entries??{},key)&&
    typeof entries[key]==='string'&&entries[key].trim())
  if(!mounted.length)throw Error('未连接到当前格物建模操作，未发送。请重新打开工作台。')
  return {...canvasEvidence(true,visible,preview),page_action:mounted}
}

export function currentModelReadArgs(name,ctx,input){
  const {ontologyId}=ctx
  if(!['readOntologyModel','readMappings'].includes(name)||!ctx.loaded||!Number.isSafeInteger(ontologyId)||ontologyId<1||
     !Array.isArray(input)||input.length>1||(input.length===1&&String(input[0])!==String(ontologyId)))
    throw Error('请只读取当前工作台的本体。')
  return [ontologyId]
}
export function scopeOf(scope){
  if(!Number(scope?.projectId)||!Number(scope?.ontologyId))throw Error('当前项目未能确定唯一的工作稿，请核对本体选择。')
  if(!scope.modelingScope?.loaded)throw Error('未读取到建模范围，请刷新后重试。')
  return scope
}
export async function proposalsFor(ops,scope,ids,table=''){
  const {projectId,ontologyId,sources}=scopeOf(scope)
  const rows=[]
  for(const id of new Set(ids.map(Number))){
    const s=sources.find(x=>Number(x.id)===id)
    if(!s?.tables?.length)throw Error('数据来源 '+id+' 未读取到结构，不能生成候选。')
    const raw=unwrap(await ops.directMappingProposal({datasource_id:id,ontology_id:ontologyId,include_expected_match:false}))
    if(raw?.success!==true||Number(raw.project_id)!==projectId||Number(raw.ontology_id)!==ontologyId||Number(raw.datasource_id)!==id||!Array.isArray(raw.entities))throw Error('无法确认提案的项目、本体和来源。')
    const entities=raw.entities.filter(e=>!table||norm(e.table_name)===norm(table))
    if(!entities.length)throw Error('当前建模范围未返回 '+(table||s.name)+' 的候选。')
    const names=new Set(),classes=new Set()
    for(const e of entities){
      const matches=s.tables.filter(t=>norm(t.table_name||t.tableName||t.name)===norm(e.table_name))
      if(matches.length!==1||!e.class_name||classes.has(e.class_name)||names.has(e.table_name)||!Array.isArray(e.attributes)||e.source_refs?.some(r=>Number(r.datasource_id)!==id))throw Error('来源表或对象不唯一，无法安全预览：'+e.table_name)
      names.add(e.table_name);classes.add(e.class_name)
    }
    const relationships=(raw.relationships||[]).filter(r=>names.has(r.source_table)&&names.has(r.target_table))
    const domains=(raw.domains||[]).map(d=>({...d,tables:(d.tables||[]).filter(t=>names.has(t))})).filter(d=>d.tables.length)
    rows.push({project_id:projectId,ontology_id:ontologyId,datasource_id:id,datasource_name:s.name,datasource_type:raw.datasource_type,scope_hash:raw.scope_hash,structure_review:table?undefined:raw.structure_review,table,entities,relationships,domains})
  }
  return rows
}
export function proposalGraph(p){
  const names=new Map(p.entities.map(e=>[e.table_name,e.class_name]))
  const classes=p.entities.map(e=>({...e,class_alias:String(e.name_zh||e.class_name).split(/：/)[0]||e.class_name,
    attributes:e.attributes.map(a=>({...a,attr_key:a.existing_attr_key||a.name_en,alias:a.name_zh||a.name_en,
      type:a.governance_type||a.raw_type,is_primary_key:a.is_identity,source_field_refs:[{datasource_id:p.datasource_id,table_name:e.table_name,field_name:a.name_en}]}))}))
  return modelGraph({classes,domains:p.domains.map(d=>({...d,id:d.name})),relationships:p.relationships.map(r=>({...r,
    relationship_key:r.candidate_key,from_class:names.get(r.source_table),to_class:names.get(r.target_table),
    relation_name:r.predicate_zh||r.predicate||r.candidate_key}))})
}
// A page_action read is not a saved revision. Render its real source projection
// separately from the working model, including in the read-only manual canvas.
export function sourcePreview(receipt,scope,tables){
  const p=unwrap(receipt)
  if(p?.success!==true||p.project_id!==scope.projectId||p.ontology_id!==scope.ontologyId||
    p.datasource_id!==scope.sourceId||!Array.isArray(p.entities)||!p.entities.length)
    throw Error('没有匹配当前项目、本体和来源的直映提案')
  const seen=new Set(),classes=new Set()
  for(const e of p.entities){
    const matches=tables.filter(t=>Number(t.datasourceId)===p.datasource_id&&t.tableName===e.table_name)
    if(matches.length!==1||!e.class_name||classes.has(e.class_name)||seen.has(e.table_name)||
      !Array.isArray(e.attributes)||e.source_refs?.some(r=>Number(r.datasource_id)!==p.datasource_id||r.table_name!==e.table_name))
      throw Error('提案引用的来源已变化或不唯一，请刷新工作台')
    const fields=new Set(matches[0].fields.map(f=>f.name))
    if(e.attributes.some(a=>!fields.has(a.name_en)))throw Error('提案字段不在当前表结构中，请刷新工作台')
    seen.add(e.table_name)
    classes.add(e.class_name)
  }
  const relationships=(p.relationships||[]).filter(r=>seen.has(r.source_table)&&seen.has(r.target_table))
  const graph=proposalGraph({...p,relationships,domains:p.domains||[]})
  const definitions=graph.classes.flatMap(c=>c.attributes.map(a=>({
    id:'preview:'+c.class_name+':'+a.attr_key,source:a.source_field_refs[0],source_fields:a.source_field_refs,
    target:{class_name:c.class_name,attribute_name:a.attr_key},semantic_mapping:{mapping_type:'direct'}
  })))
  return {preview:true,sourceId:p.datasource_id,sourceName:p.datasource_name||String(p.datasource_id),definitions,graph}
}

// A tool log can request a refresh, never supply graph data or cause a write.
export function serviceReadbackKey(run,projectId,ontologyId){
  if(!run?.id||!projectId||!Array.isArray(run.process))return null
  for(let i=run.process.length-1;i>=0;i--){
    const t=run.process[i]
    if(t?.kind!=='tool'||t.runId!==run.id||t.toolName!=='bash'||t.status!=='completed'||typeof t.output!=='string')continue
    try{
      const e=JSON.parse(t.output)
      if(e?.kind!=='gewu.modeling.receipt'||e.status!=='applied'||
         !Number.isSafeInteger(e.ontologyId)||e.ontologyId<=0||(ontologyId&&ontologyId!==e.ontologyId))continue
      // The current skill returns verified counts, not internal routing IDs.
      // Legacy receipts must still match the active scope explicitly.
      if(e.projectId!==undefined){
        if(e.projectId!==projectId)continue
      }else if(typeof e.action!=='string'||!e.action||!['objects','attributes','relationships','domains'].every(k=>
        Number.isSafeInteger(e.readback?.[k])&&e.readback[k]>=0))continue
      return run.id+':'+(t.toolCallId||i)
    }catch{/* ordinary shell output */}
  }
  return null
}

// A completed GeWu datasource command is also a refresh hint for the native source browser.
export function sourceReadbackKey(run){
 if(!run?.id||!Array.isArray(run.process))return null
 for(let i=run.process.length-1;i>=0;i--){
  const t=run.process[i]
  if(t?.kind!=='tool'||t.runId!==run.id||t.toolName!=='bash'||t.status!=='completed'||typeof t.output!=='string')continue
  try{
   const e=JSON.parse(t.output)
   if(e?.kind!=='gewu.datasource.receipt'||e.status!=='applied'||!Number.isSafeInteger(e.sourceId)||e.sourceId<=0||typeof e.name!=='string'||!e.name.trim())continue
   return run.id+':'+(t.toolCallId||i)
  }catch{/* ordinary shell output */}
 }
 return null
}

// Only structural tool arguments cross the AI boundary. Identity and scope
// are bound here and checked again by the platform and the DataGov writer.
export function ontologyWriteArgs(session,ctx,args){
  const change=args?.[0], action=change?.action
  const key=action==='batch_write'?'objects':action
  if(!session||!ctx.canEdit||!ctx.projectId||(!ctx.loaded&&!ctx.emptyProject))throw Error('当前项目不可编辑')
  if(action==='batch_write'&&change.payload?.relationships?.length&&!change.payload?.objects?.length)
    throw Error('未提交：batch_write 必须含 objects。仅补已有对象间的关系应使用 action="relationships"，payload 只传 relationships 数组及可选的 scope_hash，不要重写对象。')
  if(!Array.isArray(args)||args.length!==1||!['batch_write','entities','attributes','relationships','domains'].includes(action)||
    !Array.isArray(change.payload?.[key])||!change.payload[key].length||
    Object.keys(change).some(k=>!['action','payload'].includes(k))||
    ['project_id','ontology_id','current_user_id','human_confirmed','session_id','draft_key','skip_predicate_contract'].some(k=>k in change.payload))
    throw Error('请按原版 write_ontology 的结构化动作提交本批业务内容')
  if(!ctx.ontologyId&&!['batch_write','entities'].includes(action))throw Error('当前项目还没有本体，请先创建对象')
  // Reject malformed edges before a mixed batch can create objects but drop its relationships.
  if(change.payload.relationships!==undefined){
    if(!Array.isArray(change.payload.relationships))throw Error('relationships 必须是结构化数组')
    change.payload.relationships.forEach((row,i)=>{
      const fail=hint=>{throw Error('未提交：第 '+(i+1)+' 条关系'+hint)}
      if(!row||typeof row!=='object'||Array.isArray(row))fail('必须是对象')
      if(row.boundary_decision!=='keep_as_relationship')
        fail('缺少对象边界判断。只有业务依据支持普通关系时才声明 boundary_decision="keep_as_relationship"；有独立身份的关联记录应先判断是否为对象。')
      if('realization' in row||'from_class' in row||'to_class' in row)
        fail('请用 source_entity_key、target_entity_key、predicate_zh、predicate_en、cardinality；realization 放入 relationship_definition（version="object-relationship/v1"），不要传画布字段。')
    })
  }
  return [ctx.projectId,ctx.ontologyId||0,session,change]
}

export function checkOntologyReceipt(data,args){
  const [project,ontology,,change]=args
  if(data?.success!==true||data.project_id!==project||data.action!==change.action||
     !Number.isSafeInteger(data.ontology_id)||data.ontology_id<=0||(ontology&&data.ontology_id!==ontology))
    throw Error('本体写入回执与本次操作不一致，请回读核实，不要重复提交')
  return data.ontology_id
}

export function modelGraph(model){
  if(!Array.isArray(model?.classes))return {blocked:true,classes:[],domains:[],relationships:[],message:'工作稿尚未就绪'}
  return {...model,fieldsReady:true,domains:(model.domains||[]).map(d=>({...d,id:d.id??d.domain_key??d.name,name:d.name||d.name_zh||d.domain_key})),
    classes:model.classes.map(c=>({...c,class_alias:c.class_alias||c.class_name,attributes:(c.attributes||[]).map(a=>{
      const key=a.attr_key||a.attribute_name||a.name
      return {...a,key:c.class_name+'::'+key,name:key,alias:a.alias||a.name_zh||key,isKey:!!a.is_primary_key}
    })})),relationships:(model.relationships||[]).map(r=>({...r,edge_alias:r.edge_alias||r.relation_name||r.relationship_key,edge_name:r.relationship_key}))}
}
export function historySources(content){
  const raw=content.split('【格物建模上下文】')[1]?.split('\n')[1]
  try{
    const data=JSON.parse(raw)
    const reports=data.sources||data
    if(Array.isArray(reports)&&reports.every(x=>Number.isSafeInteger(Number(x.id))&&Number(x.id)>0&&Array.isArray(x.tables)))return reports.map(x=>Number(x.id))
  }catch{}
  return []
}
export async function assertWritable(ops,project,ontology){
  const [s,permissions]=await Promise.all([ops.readDataSources(),ops.readPermissionSnapshot()])
  if(scopeOf(s).projectId!==project||s.ontologyId!==ontology)throw Error('项目或工作稿已切换，请重新预览。')
  const p=unwrap(permissions),v=p?.project_permissions?.[project]
  if(p?.current_user?.is_superuser!==true&&!(Array.isArray(v)?v:v?.permissions||[]).includes('ontology.model.edit'))throw Error('没有工作稿编辑权限。')
  return s
}
export async function adoptProposal(ops,p,selectedLabels=new Map()){
  const scope=await assertWritable(ops,p.project_id,p.ontology_id)
  const model=unwrap(await ops.readOntologyModel(p.ontology_id))
  if(model?.id!==p.ontology_id||model.project_id!==p.project_id||proposalConflicts(p,model.model_json).length)throw Error('已有来源或对象冲突，请先回工作稿核对。')
  const [fresh]=await proposalsFor(ops,scope,[p.datasource_id],p.table)
  if(!p.scope_hash||JSON.stringify(fresh)!==JSON.stringify(p))throw Error('提案或建模范围已变化，请重新生成后确认。')
  const {datasource_id,entities,relationships,domains,scope_hash}=fresh
  const reviewed=entities.map(e=>!e.existing&&selectedLabels.has(e.table_name)?{...e,name_zh:selectedLabels.get(e.table_name)}:e)
  const result=unwrap(await ops.directMappingCommit({datasource_id,entities:reviewed,relationships,domains,scope_hash}))
  if(result?.success!==true)throw Error(result?.message||result?.error||'尚未取得采纳回执，请先核对工作稿。')
  return result
}

// Accept labels only for an exact, new table in this turn. Never take a
// source ID, object ID, relationship or mapping definition from assistant text.
export function suggestedLabels(text,p){
  const labels=new Map()
  if(!p)return labels
  // Accept Markdown lists and four-column name rows only under a name
  // heading. Other narrative text must never be interpreted as an edit.
  let inNames=false
  for(const raw of String(text||'').split(/\r?\n/)){
    const line=raw.trim().replace(/^(?:[-*+]\s+|\d+[.)、]\s*)/u,'').replace(/[*\x60]/g,'').trim()
    if(/^(?:#{1,6}\s*)?(?:新对象|对象)?中文建议名(?:[（(：:\s]|$)/u.test(line)){inNames=true;continue}
    if(/^#/.test(line))inNames=false
    const hit=line.match(/^(建议名|[\u3400-\u9fff][\u3400-\u9fff0-9A-Za-z]{0,31})\s+(\d+)\s+(\S+)\s+([\u3400-\u9fff][\u3400-\u9fff0-9A-Za-z（）()_-]{0,31})$/u)
    if(!hit||(!inNames&&hit[1]!=='建议名')||Number(hit[2])!==p.datasource_id)continue
    const e=p.entities.find(x=>!x.existing&&x.table_name===hit[3])
    if(e&&e.name_zh!==hit[4])labels.set(e.table_name,hit[4])
  }
  return labels
}

// Source references outrank name similarity. Never infer a new binding from
// Order/SalesOrder or silently reuse an entity from another source.
export function proposalConflicts(p,model){
  if(!p)return []
  if(!Array.isArray(model?.classes))return ['工作稿不可读']
  const conflicts=[]
  for(const e of p.entities){
    for(const c of model.classes){
      const refs=[...(c.source_refs||[]),...(c.attributes||[]).flatMap(a=>a.source_field_refs?.fields||a.source_field_refs||[])]
      const sameTable=refs.some(r=>Number(r.datasource_id)===p.datasource_id&&norm(r.table_name)===norm(e.table_name))
      const sameKey=norm(c.class_name)===norm(e.class_name)
      if((sameTable||sameKey)&&!(e.existing&&c.class_name===e.class_name&&sameTable))conflicts.push(e.table_name+' → '+c.class_name)
    }
  }
  return conflicts
}
