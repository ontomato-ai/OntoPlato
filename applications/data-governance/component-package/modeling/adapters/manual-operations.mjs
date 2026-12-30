import {assertWritable} from './source-context.mjs'
// Native modal components inject the bridge independently of manualOperations.
// Give a preview subtree only read methods, including when dialogs teleport.
export function canvasChildBridge(bridge,session){
  if(!session.directPreview)return bridge
  const readable=new Set(['readLayout','previewModelRelation','readModelRelationValidation',
    'previewCompoundMapping','fetchAttributeTypeOptions','mappingTransformAdvice',
    'listInstanceExtractionVersions','previewInstanceDataset','previewCanvasCompositionDataset',
    'previewData','previewSource','extractionDependencies','jointInspect','jointStatus'])
  const stop=async()=>{throw Error('当前为直映预览，不能更改工作稿、共享草稿或数据来源。请先返回工作稿。')}
  return Object.freeze(Object.fromEntries(Object.keys(bridge).map(k=>[k,readable.has(k)?bridge[k]:stop])))
}
// Per-mount snapshot: an open canvas cannot accidentally pick up another
// workspace's tables, permissions or layout keys.
export function manualOperations(bridge,initial) {
  const project=Number(initial.projectId), ontology=Number(initial.ontologyId)
  let snapshot=initial, consumed=false
  const check=(pid,oid=ontology)=>{
    if(Number(pid)!==project || Number(oid)!==ontology)throw Error('项目或本体已变化，请重新进入画布')
  }
  const bound=fn=>(pid,oid,...args)=>{check(pid,oid);return fn(oid,...args)}
  const unavailable=name=>async()=>{throw Error('当前画布未开放'+name+'，未提交更改')}
  const draft=(oid,options)=>({draft_key:options.draftKey||options.draft_key||'manual_canvas',project_id:project,ontology_id:oid})
  let preview=null
  // The original confirmation dialog supplies the exact preview digest. Never
  // downgrade to an unreviewed commit or to another project's active ontology.
  async function apply(data,shared){
    if(initial.directPreview)throw Error('直映预览尚未写入工作稿，不能提交正式变更')
    const ticket=preview
    preview=null
    if(!ticket?.effect||data.expectedEffect!==ticket.effect||
       (shared?data.draftKey!=='remapping'||!ticket.saved:ticket.changes!==JSON.stringify(data.remapping)))
      throw Error('变更与预览不一致，请重新预览并确认。')
    await assertWritable(bridge,project,ontology)
    const decision={expected_effect:ticket.effect,identity_decision:data.identityDecision,identity_decision_ref:data.identityDecisionRef}
    const result=shared
      ?await bridge.applyModelingDraft(ontology,{...decision,draft_key:data.draftKey,allow_skips:false})
      :await bridge.manualCanvasCommit({...decision,project_id:project,ontology_id:ontology,remapping:data.remapping})
    const receipt=result?.data??result
    if(receipt?.outcome!=='applied'||receipt.effect!==ticket.effect||shared&&receipt.applied!==true)
      throw Error('未收到与预览一致的应用回执，请刷新工作稿核对后再继续。')
    return receipt
  }
  return {
    projects:{get:pid=>{check(pid);return bridge.readCanvasProject()}},
    dataAccess:{
      async listSources(){
        if(consumed){
          const data=await bridge.readDataSources()
          check(data.projectId,data.ontologyId)
          snapshot=data
        }
        consumed=true
        return {sources:snapshot.sources.map(({id,name,type,datasource_type,capabilities,tables})=>({id,name,type:type||datasource_type,capabilities,tables}))}
      },
      async fetchSchemas(id,pid){
        check(pid)
        const source=snapshot.sources.find(s=>String(s.id)===String(id))
        if(!source)throw Error('当前项目没有这个数据来源')
        return {tables:source.tables}
      },
      previewData:(id,p)=>bridge.previewSource({sourceId:id,tableName:p.table_name,schemaName:p.schema_name,tableRef:p.table_ref,limit:p.limit||8}),
      getModelingScope:pid=>{check(pid);return bridge.readModelingScope()},
      previewModelingScopeImpact:(payload,pid)=>{check(pid);return bridge.previewModelingScopeImpact(payload)},
      updateModelingScope:(payload,pid)=>{
        check(pid)
        if(initial.directPreview)throw Error('直映预览不能修改正式建模范围')
        return bridge.updateModelingScope(payload)
      },
      recognizeConnectionStructure:unavailable('连接结构识别')
    },
    ontology:{
      async listModels(pid){check(pid);return ontology?[{id:ontology}]:[]},
      ensureWorkspace:unavailable('自动新建正式本体'),
      getModel:bound(async oid=>initial.directPreview?{id:oid,project_id:project,model_json:initial.directPreview.graph}:bridge.readOntologyModel(oid)),
      getMappingDefinitions:bound(async oid=>{
        if(initial.directPreview)return {mapping_definitions:initial.directPreview.definitions}
        const response=await bridge.readMappings(oid)
        const data=response.data??response
        const rows=Array.isArray(data)?data:data.mapping_definitions??data.definitions
        if(!Array.isArray(rows))throw Error('无法识别字段映射数据')
        return {mapping_definitions:rows}
      }),
      getCompositionDrafts:bound(oid=>initial.directPreview?{drafts:[]}:bridge.readCompositionDrafts(oid)),
      getLayout:bound((oid,params)=>initial.directPreview?{nodes:{}}:bridge.readLayout(oid,params.view_key)),
      saveLayout:bound((oid,data,key)=>{
        if(initial.directPreview)throw Error('直映预览不覆盖工作稿布局')
        if(!key?.startsWith('manual-union-v1-'))throw Error('无法确认合并草稿的对象范围')
        return bridge.saveLayout(oid,data,key)
      }),
      readModelingDraft:bound((oid,opts)=>{
        if(initial.directPreview)throw Error('直映预览不加载共享重映射草稿')
        return bridge.readModelingDraft(oid,draft(oid,opts))
      }),
      saveModelingDraft:bound(async(oid,opts)=>{
        if(initial.directPreview)throw Error('不能将直映预览写入共享重映射草稿')
        const revision=Number(opts.expectedRevision)
        if(opts.draftKey!=='remapping'||!(revision>0)||!preview?.effect||preview.changes!==JSON.stringify(opts.payload?.remapping))
          throw Error('缺少已读取的草稿修订或本次预览。')
        await assertWritable(bridge,project,ontology)
        const result=await bridge.saveModelingDraft(oid,{...draft(oid,opts),title:opts.title,payload:opts.payload,replace:true,expected_revision:revision})
        preview.saved=true
        return result
      }),
      previewManualCanvas:async(pid,data)=>{
        check(pid,data.ontologyId)
        preview=null
        const changes=JSON.stringify(data.remapping)
        const result=await bridge.manualCanvasPreview({ontology_id:ontology,objects:data.objects||[],domains:data.domains||[],
          relationships:data.relationships||[],include_relationships:data.include_relationships!==false,
          scope_hash:data.scopeHash||'',human_confirmed:data.humanConfirmed!==false,remapping:data.remapping})
        const impact=result?.data??result
        if(data.remapping&&impact?.outcome==='previewed'&&impact.effect)preview={effect:impact.effect,changes}
        if(!preview)throw Error(impact?.message||'未取得映射变更预览，未提交。')
        return result
      },
      validateProjectIdentityRule:(pid,data)=>{check(pid);return bridge.validateCanvasIdentity(data)},
      readMappingTrial:bound(bridge.readMappingTrial),
      compareMappingTrial:bound(bridge.compareMappingTrial),
      validateMappingRuleCanvas:bound(bridge.validateMappingRuleCanvas),
      applyModelingDraft:bound((oid,opts)=>apply(opts,true)),
      commitManualCanvas:(pid,data)=>{check(pid,data.ontologyId);return apply(data,false)},
      createClass:unavailable('新增正式对象'),updateClass:unavailable('更新正式对象'),deleteClass:unavailable('删除正式对象'),
      deleteAttribute:unavailable('删除正式属性'),createDomain:unavailable('新建正式业务域'),
      updateDomain:unavailable('编辑正式业务域'),deleteDomain:unavailable('删除正式业务域'),
      createRelation:unavailable('新增正式关系'),deleteRelation:unavailable('删除正式关系')
    },
    aiQuickTasks:{generateFieldModelingAdvice:unavailable('生成字段建模建议'),getFieldModelingAdvice:unavailable('查询字段建模建议')}
  }
}
