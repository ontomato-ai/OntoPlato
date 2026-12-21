// Keep source data and conversation text separate. Only the schema summary
// crosses the chat boundary. The graph is always rebuilt from authorized data.
const norm=v=>String(v||'').trim().toLowerCase()
const unwrap=r=>r?.data??r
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
    if(!s?.tables?.length)throw Error('数据源 '+id+' 未读取到结构，不能生成候选。')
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

export function sessionDraftArgs(session,ctx,tables,args){
  if(!ctx.loaded||!ctx.canEdit||!ctx.projectId||!ctx.ontologyId||!/^[a-zA-Z0-9_-]{1,128}$/.test(session||''))
    throw Error('当前会话或工作稿没有建模权限')
  const [payload,revision]=args
  if(args.length!==2||!Number.isSafeInteger(revision)||revision<0||!Array.isArray(payload?.objects)||!payload.objects.length||
    Object.keys(payload).some(k=>!['objects','domains','include_relationships','scope_hash'].includes(k)))
    throw Error('请使用原建模草稿对象和当前修订号，不支持直接应用、重映射或修改工作稿')
  const names=new Set()
  for(const obj of payload.objects){
    if(!obj.class_name||names.has(obj.class_name)||!Array.isArray(obj.attributes)||!obj.attributes.length)
      throw Error('草稿对象缺少标识、属性或重名')
    names.add(obj.class_name)
    const fields=new Set()
    for(const a of obj.attributes){
      const key=a.existing_attr_key||a.name_en
      const refs=Array.isArray(a.source_field_refs)?a.source_field_refs:[a.source_field_refs]
      if(!key||fields.has(key)||!refs.length)throw Error('请核对属性名与来源')
      fields.add(key)
      for(const ref of refs){
        const matches=tables.filter(t=>Number(t.datasourceId)===Number(ref?.datasource_id)&&t.tableName===ref?.table_name)
        if(matches.length!==1||!matches[0].fields.some(f=>f.name===ref.field_name))
          throw Error('请核对当前建模范围内的来源表和字段')
      }
    }
  }
  return [ctx.ontologyId,{project_id:ctx.projectId,ontology_id:ctx.ontologyId,
    draft_key:'gewu-session-'+session,title:'格物会话建模草稿',merge:true,replace:false,expected_revision:revision,payload}]
}
// Only a verified, session-bound backend draft may drive this view. Never parse chat output.
export function sessionDraftView(receipt,projectId,ontologyId){
  const d=receipt?.draft
  if(!receipt?.success||d?.project_id!==projectId||d?.ontology_id!==ontologyId)throw Error('会话草稿与项目不匹配')
  if(receipt.draft_exists===false||['discarded','applied'].includes(d.status))return null
  if(receipt.draft_exists!==true||!['draft','previewed'].includes(d.status)||!Number.isSafeInteger(d.revision)||d.revision<1||!Array.isArray(d.payload?.objects))throw Error('会话草稿无有效修订')
  const definitions=[],names=new Set()
  const classes=d.payload.objects.map(obj=>{
    const name=obj.class_name||obj.existing_class_name
    if(!name||names.has(name)||!Array.isArray(obj.attributes))throw Error('会话草稿缺少可唯一定位的对象')
    names.add(name)
    const keys=new Set()
    const attributes=obj.attributes.map(attr=>{
      const key=attr.existing_attr_key||attr.name_en
      if(!key||keys.has(key))throw Error('会话草稿属性不唯一')
      keys.add(key)
      const raw=attr.source_field_refs, refs=Array.isArray(raw)?raw:raw?[raw]:[]
      if(refs.length)definitions.push({id:'session-'+definitions.length,source:refs[0],source_fields:refs,
        target:{class_name:name,attribute_name:key},semantic_mapping:{mapping_type:refs[0].mapping_type||'direct'}})
      return {...attr,attr_key:key,attribute_name:key,alias:attr.name_zh||key,
        type:attr.governance_type,is_primary_key:!!attr.is_identity,source_field_refs:refs}
    })
    return {...obj,class_name:name,class_alias:obj.name_zh||name,attributes}
  })
  return {revision:d.revision,definitions,graph:modelGraph({classes,domains:d.payload.domains||[],relationships:[]})}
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
