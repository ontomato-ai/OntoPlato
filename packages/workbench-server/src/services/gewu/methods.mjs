/* global URLSearchParams, FormData, Blob, setTimeout */
// Only these named methods cross the panel boundary. Transport and project identity
// are supplied by the server, never by the panel or the agent.
import { createHash } from "node:crypto"
export const reads = ["previewStructure","previewObjectComposition","reviewOntologyRemoval","modelingPrescan","sourceOverview","tableSchema","listProjectChanges", "composerOptions", "searchContextResources", "conversationAgentId", "readCanvasProject", "readModelingScope", "readCompositionDrafts", "validateCanvasIdentity", "previewCompoundMapping", "readMappingTrial", "compareMappingTrial", "validateMappingRuleCanvas", "readDataSources", "readPermissionSnapshot", "readMappings", "manualCanvasPreview", "listWizardSources", "readWizardDraft", "readExpectedMatch", "directMappingProposal", "manualModelingDraft", "mappingTransformAdvice", "fetchAttributeTypeOptions", "validateClassIdentity", "previewModelRelation", "readModelRelationValidation", "jointInspect", "jointStatus", "listModelingDrafts", "readModelingDraft", "previewModelingDraft", "readLayout", "readLocks", "validateRelation", "readOntologyModel", "readGovernanceTodos", "readWorkbenchCoverage", "readWorkbenchChecks", "readSourceChanges", "readLatestQualityReport", "readLifecycleSummary", "listReleaseCandidates", "getReleaseCandidate", "getNextReleaseVersion", "listValidationSnapshots", "getValidationSnapshot", "listValidationFindings", "getDestinationStatus", "previewIdentityRebuild", "readVersions", "getVersionDetail", "readRollbackRecords", "diffOntology", "getReleasePackage", "getWaiverDetail", "listInstanceExtractionVersions", "extractionDependencies", "previewCanvasCompositionDataset", "previewInstanceDataset", "previewData", "readConnectors", "previewSource", "getDatasourceDeletionImpact", "testDatabaseConnection", "testApiSource", "discoverApiSourceResources", "fetchApiSourceSchema", "previewApiSource", "previewModelingScopeImpact", "getChange", "getChangeRows", "getSourceChangeRenameCandidates", "previewSourceChangeImpact","readKnowledge","fieldProfile","readBusinessQuestions","readQuestionValidations","searchQuestionSupportPaths","readAnalyticsSemantics","loadAnalyticsSemanticContext","validateQuestionSemantics","readQualityReport","readQualityFindings","investigateDataQuality","readKnowledgeDocuments","readKnowledgeDocumentChunks","readKnowledgeExtraction","suggestTemplateLayout","listApiSourceDrafts","readApiSourceDraft","previewPlatformOntologyPublish"];
export const writes = ["deleteOntologyModel","ensureWorkspace","writeOntology","materializeObjectComposition","directMappingCommit", "manualCanvasCommit", "saveMapping", "deleteMapping", "createAttribute", "updateAttribute", "deleteAttribute", "createObjectType", "updateObjectType", "deleteObjectType", "createModelRelation", "updateModelRelation", "deleteModelRelation", "createDomain", "saveDomain", "deleteDomain", "jointStart", "jointRetry", "saveModelingDraft", "applyModelingDraft", "discardModelingDraft", "saveLayout", "lockTargets", "unlockTargets", "startWorkbenchCheck", "setWorkbenchIssueDisposition", "updateQualityFindingStatus", "createSqlDataset", "createReleaseCandidate", "startCandidateValidation", "confirmReleaseCandidate", "publishReleaseCandidate", "confirmAndPublishReleaseCandidate", "cancelReleaseCandidate", "publishCurrent", "publishOntology", "createReleaseWaiver", "revokeReleaseWaiver", "initializeDestination", "acceptIdentityRebuild", "rollbackOntology", "createCanvasCompositionDataset", "sourceAction", "deleteDatasources", "saveDatasource", "uploadSourceFile", "updateRelationship", "deleteRelationship", "confirmRelationships", "updateModelingScope", "bindSourceChangeRename", "approveSourceChange", "applySourceChange", "createSourceChangeSync", "rejectSourceChange", "handleChange","saveKnowledgeAsset","saveBusinessQuestion","deleteBusinessQuestion","saveQuestionValidation","applyAnalyticsSemantics","publishAnalyticsSemantics","startQualityRun","configureQualityIdentity","applyKnowledgeExtraction","importLocalFile","applyApiSourceOnboarding","importPreparedTables","publishPlatformOntology"];
function stableJson(value){
 if(Array.isArray(value))return '['+value.map(stableJson).join(',')+']'
 if(value&&typeof value==='object')return '{'+Object.keys(value).sort().map(key=>JSON.stringify(key)+':'+stableJson(value[key])).join(',')+'}'
 return JSON.stringify(value)
}
function deletionImpactFingerprint(impact,projectId,datasourceIds,purgeFiles){
 return createHash('sha256').update(stableJson({projectId,datasourceIds,purgeFiles,impact})).digest('hex')
}
export function modelingMethods(dg, dgRequest, assistant = () => { throw Error("Assistant unavailable") }, platformOntology = null) {
 const dgGet = path => dgRequest(path)
 const sourceId = id => {
   if (!/^[1-9][0-9]*$/.test(String(id))) throw Error('无效的数据源标识')
   return String(id)
 }
  const asArray=value=>{try{if(Array.isArray(value))return value;if(typeof value==='string'){const parsed=JSON.parse(value);return Array.isArray(parsed)?parsed:[]}if(value&&typeof value==='object')return Object.values(value).flatMap(item=>Array.isArray(item)?item:[item]).filter(Boolean)}catch{/* ignore malformed JSON */}return []}
 const relationTableName=value=>String(value?.table_name||value?.tableName||value?.source_table||value?.sourceTable||value?.from_table||value?.fromTable||value?.table||'').trim()
 async function ontologyList(){
   const data=await dgGet('/v1/ontology/?project_id='+dg.projectId)
   const rows=Array.isArray(data)?data:data?.ontologies??data?.items
   if(!Array.isArray(rows))throw Error('未能核对项目本体列表')
   return rows
 }
 async function activeOntology(rows){
   if(rows.length<2)return rows[0]||null
   const project=await dgGet('/v1/projects/'+dg.projectId)
   const active=rows.find(x=>Number(x.id)===Number(project?.config?.active_ontology_id))
   if(!active)throw Error('多个本体未指定活动工作稿，请先选择当前模型')
   return active
 }
 // Only the native impact endpoint determines the scope, never an agent-supplied count.
 async function reviewOntologyRemoval(project,id){
   if(!Number.isSafeInteger(project)||project<1||project!==dg.projectId||
      !Number.isSafeInteger(id)||id<1)throw Error('请核对当前项目及本体')
   const active=await activeOntology(await ontologyList())
   if(active?.id!==id||active.project_id!==project)throw Error('活动本体已变化，请刷新核对')
   const impact=await dgGet('/v1/ontology/'+id+'/deletion-impact?project_id='+project)
   const counts=impact?.cascade_counts
   if(impact?.found!==true||impact.project_id!==project||impact.ontology_id!==id||
      impact.status!==active.status||!impact.explicit_counts||!impact.kept||
      !['entities','attributes','relationships','domains','field_mappings','ontology_versions'].every(k=>
        Number.isSafeInteger(counts?.[k])&&counts[k]>=0))throw Error('未能核对删除影响，未执行删除')
   const model=await readOntologyModel(id)
   if(model?.project_id!==project||model.id!==id||!Array.isArray(model.model_json?.classes)||
      model.status!==active.status||model.version!==active.version)throw Error('本体已变化，请刷新核对')
   // Bind the confirmation to structure as well as counts (including same-count replacements).
   const {classes,relationships,domains}=model.model_json
   const fingerprint=createHash('sha256').update(JSON.stringify([impact,active.version,active.updated_at,
     model.updated_at,classes,relationships,domains])).digest('hex')
   return {...impact,version:active.version,fingerprint}
 }
 async function deleteOntologyModel(project,id,fingerprint){
   const latest=await reviewOntologyRemoval(project,id)
   if(latest.fingerprint!==fingerprint)throw Error('本体或删除影响已变化，未删除，请重新核对')
   const result=await dgRequest('/v1/ontology/'+id+'?project_id='+project,{method:'DELETE'})
   if(result?.deleted!==1||!result.refresh_events?.includes('refresh_ontology'))
     throw Error('未核实删除回执，请刷新核对，不要重复提交')
   const rows=await ontologyList()
   if(rows.some(row=>row.project_id!==project||!Number.isSafeInteger(row.id)||row.id===id))
     throw Error('尚未核实原本体已移除，请刷新核对，不要重复提交')
   return {project_id:project,ontology_id:id,deleted:1,refresh_events:result.refresh_events}
 }
 async function readDataSources(strict=false){const pid=dg.projectId;const ontologyRows=await ontologyList();const active=await activeOntology(ontologyRows);const ontologyId=Number(active?.id||0)||null;const payload=await dgGet('/v1/data-access/sources?project_id='+pid);const list=payload?.sources||payload?.data?.sources||[];const modelingScope=await dgGet('/v1/data-access/modeling-scope?project_id='+pid).then(payload=>({...payload,loaded:true})).catch(()=>({revision:0,items:[],can_edit:false,inline_preview:false,loaded:false}));const sources=await Promise.all(list.map(async source=>{const schemaPayload=await dgGet('/v1/data-access/sources/'+source.id+'/tables?project_id='+pid).catch(error=>{if(strict)throw error;return {tables:[]}});const tables=schemaPayload?.tables||schemaPayload?.data?.tables||[];const topLevelForeignKeys=asArray(schemaPayload?.foreign_keys??schemaPayload?.data?.foreign_keys??schemaPayload?.foreignKeys??schemaPayload?.data?.foreignKeys);const normalizedTables=tables.map(table=>{const tableName=String(table?.table_name||table?.tableName||table?.name||'').trim();const tableForeignKeys=asArray(table?.relations??table?.foreign_keys??table?.foreignKeys??table?.references);const inheritedForeignKeys=topLevelForeignKeys.filter(fk=>{const sourceTable=relationTableName(fk);return !sourceTable||sourceTable===tableName});return {...table,foreign_keys:tableForeignKeys.length?tableForeignKeys:inheritedForeignKeys}});return {...source,relationshipFacts:schemaPayload?.source_relationship_facts||schemaPayload?.data?.source_relationship_facts||[],tables:normalizedTables}}));return {sources,modelingScope,projectId:pid,ontologyId,emptyProject:ontologyRows.length===0}}
 async function readMappings(ontologyId,diagnostic){
  if(typeof ontologyId==='string'&&/^[0-9]+$/.test(ontologyId))ontologyId=Number(ontologyId)
  if(!Number.isSafeInteger(ontologyId)||ontologyId<=0)throw Error('缺少本体模型标识，无法读取字段映射')
  if(diagnostic===undefined)return dgGet('/v1/ontology/'+ontologyId+'/mapping-definitions?project_id='+dg.projectId)
  if(!diagnostic||Array.isArray(diagnostic)||typeof diagnostic!=='object'||
    Object.keys(diagnostic).some(k=>!['object_key','attribute_key','offset','limit','expected_revision'].includes(k)))throw Error('无效的映射诊断范围')
  const {object_key,attribute_key,offset=0,limit=100,expected_revision}=diagnostic
  if(!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(limit)||limit<1||limit>200||
    [object_key,attribute_key].some(k=>k!==undefined&&(typeof k!=='string'||!k.trim()||k.length>200))||
    (attribute_key&&!object_key)||(offset>0&&!expected_revision)||
    (expected_revision!==undefined&&(typeof expected_revision!=='string'||!/^[a-f0-9]{64}$/.test(expected_revision))))throw Error('无效的映射诊断范围')
  const q=new URLSearchParams({project_id:String(dg.projectId),offset:String(offset),limit:String(limit)})
  if(object_key)q.set('object_key',object_key)
  if(attribute_key)q.set('attribute_key',attribute_key)
  if(expected_revision)q.set('expected_revision',expected_revision)
  return dgGet('/v1/ontology/'+ontologyId+'/mapping-diagnostic?'+q)
 }
 async function manualCanvasPreview(payload){const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId};return dgRequest('/v1/ontology/manual-canvas-preview?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function listModelingDrafts(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts?'+q.toString())}
 async function saveModelingDraft(ontologyId,payload){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法保存建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function readModelingDraft(ontologyId,payload){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/read?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function previewModelingDraft(ontologyId,payload){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法预览建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/preview?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function applyModelingDraft(ontologyId,payload){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法应用建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/apply?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function discardModelingDraft(ontologyId,payload){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法放弃建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/discard?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function readLayout(ontologyId,viewKey='default'){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取布局');const q=new URLSearchParams({project_id:String(dg.projectId),view_key:String(viewKey||'default')});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/layout?'+q.toString())}
 async function saveLayout(ontologyId,layout,viewKey='default'){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法保存布局');const raw=layout||{};const nodes=Array.isArray(raw.nodes)?Object.fromEntries(raw.nodes.filter(item=>item&&item.id).map(item=>[String(item.id),{x:Number(item.x)||0,y:Number(item.y)||0}])):(raw.nodes&&typeof raw.nodes==='object'?raw.nodes:{});const q=new URLSearchParams({project_id:String(dg.projectId),view_key:String(viewKey||'default')});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/layout?'+q.toString(),{method:'PUT',body:JSON.stringify({...raw,nodes})})}
 async function readLocks(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取锁定清单');return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/locks?project_id='+dg.projectId)}
 async function lockTargets(ontologyId,payload){return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/locks?project_id='+dg.projectId,{method:'POST',body:JSON.stringify(payload||{})})}
 async function unlockTargets(ontologyId,payload){return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/locks/unlock?project_id='+dg.projectId,{method:'POST',body:JSON.stringify(payload||{})})}
 async function validateRelation(ontologyId,relationshipKey,checkScope='sample'){const q=new URLSearchParams({project_id:String(dg.projectId),check_scope:String(checkScope||'sample')});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/relations/'+encodeURIComponent(relationshipKey)+'/validate?'+q.toString(),{method:'POST',body:'{}'})}
 async function readOntologyModel(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取本体模型');return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'?project_id='+dg.projectId)}
 async function readGovernanceTodos(ontologyId,details=true){const q=new URLSearchParams({project_id:String(dg.projectId),details:details?'true':'false'});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/governance-todos?'+q.toString())}
 async function readWorkbenchCoverage(ontologyId){const q=new URLSearchParams({project_id:String(dg.projectId)});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-coverage?'+q.toString())}
 async function readWorkbenchChecks(ontologyId,details=true){const q=new URLSearchParams({project_id:String(dg.projectId),details:details?'true':'false'});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-checks?'+q.toString())}
 async function startWorkbenchCheck(ontologyId,acknowledgeActiveAi=false){const q=new URLSearchParams({project_id:String(dg.projectId),details:'true',acknowledge_active_ai:acknowledgeActiveAi?'true':'false'});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-checks?'+q.toString(),{method:'POST',body:'{}'})}
 async function setWorkbenchIssueDisposition(ontologyId,payload){const q=new URLSearchParams({project_id:String(dg.projectId)});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-issue-dispositions?'+q.toString(),{method:'POST',body:JSON.stringify(payload||{})})}
 async function updateQualityFindingStatus(findingId,status,note){const q=new URLSearchParams({project_id:String(dg.projectId)});return dgRequest('/v1/quality/findings/'+encodeURIComponent(findingId)+'/status?'+q.toString(),{method:'PATCH',body:JSON.stringify({status:String(status||'acknowledged'),...(typeof note==='string'&&note.trim()?{note:note.trim()}:{})})})}
 async function readSourceChanges(sourceId){const q=new URLSearchParams({project_id:String(dg.projectId),source_id:String(sourceId||'')});return dgGet('/v1/data-access/changes?'+q.toString())}
 async function readLatestQualityReport(sourceId){const q=new URLSearchParams({project_id:String(dg.projectId),datasource_id:String(sourceId||'')});return dgGet('/v1/quality/reports/latest?'+q.toString())}
 async function createSqlDataset(payload){const q=new URLSearchParams({project_id:String(dg.projectId)});return dgRequest('/v1/data-access/sql-datasets?'+q.toString(),{method:'POST',body:JSON.stringify(payload||{})})}
 async function apiRead(path,query={}){const q=new URLSearchParams({project_id:String(dg.projectId)});for(const [k,v] of Object.entries(query||{})){if(v!==undefined&&v!==null&&v!=='')q.set(k,String(v))}return dgGet(path+'?'+q.toString())}
 async function apiPost(path,payload={},query={}){const q=new URLSearchParams({project_id:String(dg.projectId)});for(const [k,v] of Object.entries(query||{})){if(v!==undefined&&v!==null&&v!=='')q.set(k,String(v))}return dgRequest(path+'?'+q.toString(),{method:'POST',body:JSON.stringify(payload||{})})}
 async function readLifecycleSummary(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/lifecycle-summary')}
 async function listReleaseCandidates(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/release-candidates')}
 async function getReleaseCandidate(candidateId,ontologyId=0){let oid=Number(ontologyId||0);if(!oid){const rows=await dgGet('/v1/ontology/?project_id='+String(dg.projectId)).catch(()=>[]);const list=Array.isArray(rows)?rows:(rows?.ontologies||rows?.items||[]);oid=Number(list[0]?.id||0)}if(!oid)throw Error('缺少本体模型标识');const payload=await listReleaseCandidates(oid);const list=Array.isArray(payload)?payload:(payload?.release_candidates||payload?.candidates||payload?.items||[]);return list.find(item=>Number(item.id)===Number(candidateId))||null}
 async function getNextReleaseVersion(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/next-release-version')}
 async function listValidationSnapshots(candidateId){if(!Number(candidateId))throw Error('缺少发布候选标识');return apiRead('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/validation-snapshots')}
 async function getValidationSnapshot(snapshotId){if(!Number(snapshotId))throw Error('缺少校验快照标识');return apiRead('/v1/ontology/release-validation-snapshots/'+encodeURIComponent(snapshotId))}
 async function listValidationFindings(snapshotId,params={}){if(!Number(snapshotId))throw Error('缺少校验快照标识');return apiRead('/v1/ontology/release-validation-snapshots/'+encodeURIComponent(snapshotId)+'/findings',params)}
 async function getDestinationStatus(candidateId){if(!Number(candidateId))throw Error('缺少发布候选标识');return apiRead('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/destination-status')}
 async function readVersions(ontologyId,params={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/versions',params)}
 async function getVersionDetail(ontologyId,versionId,params={}){if(!Number(ontologyId)||!versionId)throw Error('缺少本体或版本标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/versions/'+encodeURIComponent(versionId),params)}
 async function readRollbackRecords(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/rollback-records')}
 async function diffOntology(ontologyId,params={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/diff',params)}
 async function getReleasePackage(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/release-package')}
 async function getWaiverDetail(waiverId){if(!Number(waiverId))throw Error('缺少豁免记录标识');return apiRead('/v1/ontology/release-waivers/'+encodeURIComponent(waiverId))}
 async function createReleaseCandidate(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/release-candidates',payload,{version:payload.version,description:payload.description})}
 async function startCandidateValidation(candidateId){if(!Number(candidateId))throw Error('缺少发布候选标识');return apiPost('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/validations',{})}
 async function confirmReleaseCandidate(candidateId,payload={}){if(!Number(candidateId))throw Error('缺少发布候选标识');const {comment='',...binding}=payload||{};return apiPost('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/confirm',binding,{comment})}
 async function publishReleaseCandidate(candidateId,payload={}){if(!Number(candidateId))throw Error('缺少发布候选标识');return apiPost('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/publish',payload||{})}
 async function confirmAndPublishReleaseCandidate(candidateId,payload={}){if(!Number(candidateId))throw Error('缺少发布候选标识');return apiPost('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/confirm-and-publish',payload||{})}
 async function cancelReleaseCandidate(candidateId){if(!Number(candidateId))throw Error('缺少发布候选标识');return apiPost('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/cancel',{})}
 async function publishCurrent(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/publish-current',payload||{})}
 async function publishOntology(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/publish',payload||{},{version:payload.version,description:payload.description})}
 async function createReleaseWaiver(candidateId,payload={}){if(!Number(candidateId))throw Error('缺少发布候选标识');return apiPost('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/waivers',payload||{})}
 async function revokeReleaseWaiver(waiverId,payload={}){if(!Number(waiverId))throw Error('缺少豁免记录标识');return apiPost('/v1/ontology/release-waivers/'+encodeURIComponent(waiverId)+'/revoke',payload||{})}
 async function initializeDestination(candidateId,targetId,payload={}){if(!Number(candidateId)||!targetId)throw Error('缺少发布候选或目标标识');return apiPost('/v1/ontology/release-candidates/'+encodeURIComponent(candidateId)+'/destinations/'+encodeURIComponent(targetId)+'/initialize',payload||{},{fingerprint:payload.fingerprint})}
 async function rollbackOntology(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/rollback',{}, {target_version:payload.target_version,target_version_id:payload.target_version_id})}
 async function listInstanceExtractionVersions(datasourceId,tableName){return apiRead('/v1/data-access/sql-datasets/extraction-versions',{datasource_id:datasourceId,table_name:tableName})}
 async function extractionDependencies(datasourceId,tableName,offset=0,limit=25){return apiRead('/v1/data-access/sql-datasets/'+encodeURIComponent(datasourceId)+'/instance-versions/'+encodeURIComponent(tableName)+'/dependencies',{offset,limit})}
 async function previewCanvasCompositionDataset(payload={}){return apiPost('/v1/data-access/canvas-composition-datasets/preview',payload)}
 async function previewObjectComposition(payload={}){return apiPost('/v1/ontology/object-composition/preview',{...payload,project_id:Number(dg.projectId)||dg.projectId})}
 async function materializeObjectComposition(payload={},platformApproval){return apiPost('/v1/ontology/object-composition/materialize',{...payload,project_id:Number(dg.projectId)||dg.projectId,platform_approval:platformApproval})}
 async function createCanvasCompositionDataset(payload={},expectedResult=''){return apiPost('/v1/data-access/canvas-composition-datasets',payload||{},{expected_result:expectedResult})}
 async function previewInstanceDataset(payload={}){return apiPost('/v1/data-access/sql-datasets',{...payload,preview:true})}
 async function previewData(sourceId,params={}){return apiRead('/v1/data-access/sources/'+encodeURIComponent(sourceId)+'/preview',params||{})}
 async function previewSource(table){const q=new URLSearchParams({project_id:String(dg.projectId),table_name:table.tableName,schema_name:table.schemaName||'public',limit:'8'});if(table.tableRef)q.set('table_ref',table.tableRef);return dgGet('/v1/data-access/sources/'+sourceId(table.sourceId)+'/preview?'+q.toString())}
  function normalizeDatasourceIds(values){
   if(!Array.isArray(values)||values.length<1)throw Error('请至少选择一个数据源')
   const ids=values.map(value=>Number(sourceId(value)))
   if(ids.some(id=>!Number.isSafeInteger(id)||id<=0)||new Set(ids).size!==ids.length)throw Error('数据源编号无效或重复')
   return ids
  }
  async function getDatasourceDeletionImpact(values,purgeFiles=true){
   const ids=normalizeDatasourceIds(values)
   if(typeof purgeFiles!=='boolean')throw Error('请明确是否清理上传原件')
   const query=new URLSearchParams({project_id:String(dg.projectId),datasource_ids:ids.join(',')})
   const impact=await dgGet('/v1/data-access/sources/deletion-impact?'+query.toString())
   if(!impact||typeof impact!=='object'||Array.isArray(impact))throw Error('删除影响面响应无法核实')
   return {...impact,impact_fingerprint:deletionImpactFingerprint(impact,dg.projectId,ids,null),deletion_fingerprint:deletionImpactFingerprint(impact,dg.projectId,ids,purgeFiles)}
  }
  async function deleteDatasources(payload={}){
   if(!payload||typeof payload!=='object'||Array.isArray(payload)||payload.op!=='delete'||payload.user_confirmed!==true||
      typeof payload.purge_files!=='boolean'||(payload.deletion_fingerprint!==undefined&&!/^[a-f0-9]{64}$/.test(String(payload.deletion_fingerprint))))throw Error('数据源删除必须经过确认并明确原件处置方式')
   const ids=normalizeDatasourceIds(payload.datasource_ids)
   const purgeFiles=payload.purge_files
   const pid=String(dg.projectId)
   const result=await dgRequest('/v1/data-access/sources/batch-delete?project_id='+pid,{method:'POST',body:JSON.stringify({datasource_ids:ids,purge_files:purgeFiles})})
   let catalog
   try{catalog=await dgGet('/v1/data-access/sources?project_id='+pid)}catch(error){throw Error('删除请求已提交，但目录回读失败；请先手动刷新核对，不要重复删除',{cause:error})}
   const rows=Array.isArray(catalog)?catalog:Array.isArray(catalog?.sources)?catalog.sources:Array.isArray(catalog?.data?.sources)?catalog.data.sources:null
   if(!rows)throw Error('删除请求已提交，但目录回读结果无法核实；请先手动刷新核对，不要重复删除')
   const remaining=ids.filter(id=>rows.some(row=>Number(row?.id??row?.datasource_id)===id))
   if(remaining.length)throw Error('删除请求已提交，但回读后仍有 '+remaining.length+' 个数据源；请先手动刷新核对，不要重复删除')
   const deleted=Number(result?.deleted)
   if(Number.isFinite(deleted)&&deleted!==ids.length)throw Error('删除请求已提交，但服务端回执数量与回读不一致；请先手动刷新核对，不要重复删除')
   return {...(result&&typeof result==='object'?result:{}),requested_datasource_ids:ids,verified_deleted_ids:ids,purge_files:purgeFiles}
  }
 async function relationshipRequest(path,method='POST',body){return dgRequest(path+'?project_id='+String(dg.projectId),{method,body:body===undefined?undefined:JSON.stringify(body)})}
 async function updateRelationship(data){return relationshipRequest('/v1/data-access/relationships','PUT',data)}
 async function deleteRelationship(data){return relationshipRequest('/v1/data-access/relationships','DELETE',data)}
 async function confirmRelationships(candidates){return relationshipRequest('/v1/data-access/relationships/confirm','POST',{candidates})}
 async function previewModelingScopeImpact(data){return relationshipRequest('/v1/data-access/modeling-scope/impact','POST',data)}
 async function updateModelingScope(data){return relationshipRequest('/v1/data-access/modeling-scope','PATCH',data)}
 async function readConnectors(){const payload=await dgGet('/v1/data-access/connectors?project_id='+String(dg.projectId));return payload?.connectors||payload?.data?.connectors||payload||[]}
 async function saveDatasource(values,sourceId=0){const pid=String(dg.projectId);const path=sourceId?'/v1/data-access/sources/'+encodeURIComponent(sourceId)+'?project_id='+pid:'/v1/data-access/sources?project_id='+pid;return dgRequest(path,{method:sourceId?'PUT':'POST',body:JSON.stringify(values)})}
 async function testDatabaseConnection(payload){return dgRequest('/v1/data-access/sources/test-database-connection',{method:'POST',body:JSON.stringify(payload)})}
 async function testApiSource(payload){return dgRequest('/v1/data-access/api-sources/test-connection',{method:'POST',body:JSON.stringify(payload)})}
 async function discoverApiSourceResources(payload){return dgRequest('/v1/data-access/api-sources/discover',{method:'POST',body:JSON.stringify(payload)})}
 async function fetchApiSourceSchema(payload){return dgRequest('/v1/data-access/api-sources/schema',{method:'POST',body:JSON.stringify(payload)})}
 async function previewApiSource(payload){return dgRequest('/v1/data-access/api-sources/preview',{method:'POST',body:JSON.stringify(payload)})}

  const knowledgeCollections={object:'objects',term:'terms',rule:'rules',relation:'relations',flow:'flows',interview_note:'interview-notes'}
  const knowledgeTextFields={object:'name',term:'name',rule:'name',relation:'predicate',flow:'name',interview_note:'title'}
  function compactValueProfile(profile){
   const raw=profile&&typeof profile==='object'&&!Array.isArray(profile)?profile:null
   if(!raw)return null
   const out={}
   for(const [from,to] of [['basis','basis'],['sampled_rows','sampledRows'],['sample_size','sampledRows'],['null_rate','nullRate'],['distinct_count','distinctCount'],['distinct_count_capped','distinctCountCapped'],['distinct_ratio','distinctRatio'],['min_length','minLength'],['max_length','maxLength'],['avg_length','avgLength']]){
    if(raw[from]!==undefined&&raw[from]!==null)out[to]=raw[from]
   }
   if(Array.isArray(raw.sample_values)&&raw.sample_values.length)out.sampleValues=raw.sample_values.slice(0,12)
   if(raw.enum&&typeof raw.enum==='object'){
    const values=Array.isArray(raw.enum.values)?raw.enum.values.slice(0,24):[]
    if(values.length)out.enumValues=values
    if(raw.enum.suspected)out.enumSuspected=true
    if(raw.enum.values_truncated)out.enumValuesTruncated=true
   }
   if(Array.isArray(raw.top_values)&&raw.top_values.length)out.topValues=raw.top_values.slice(0,5).map(item=>({value:item?.value,count:item?.count,share:item?.share}))
   if(raw.range&&typeof raw.range==='object')out.range=raw.range
   return Object.keys(out).length?out:null
  }
  async function fieldProfile(sourceIdValue,tableName,schemaName,fields){
   const sid=sourceId(sourceIdValue)
   if(typeof tableName!=='string'||!tableName.trim())throw Error('INVALID_PROFILE_ARGUMENTS')
   if(fields!==undefined&&(!Array.isArray(fields)||fields.some(field=>typeof field!=='string'||!field.trim())))throw Error('INVALID_PROFILE_ARGUMENTS')
   const name=tableName.trim()
   const payload=await apiRead('/v1/data-access/sources/'+sid+'/tables',{table_name:name})
   const tables=(payload?.tables||[]).filter(t=>(t.table_name||t.tableName||t.name)===name&&(!schemaName||(t.schema_name||t.schemaName)===schemaName))
   if(tables.length!==1)throw Error(tables.length?'TABLE_NOT_UNIQUE':'TABLE_NOT_FOUND')
   const table=tables[0]
   const keys=typeof table.primary_key==='string'?[table.primary_key]:asArray(table.primary_key)
   const wanted=Array.isArray(fields)&&fields.length?new Set(fields.map(field=>field.trim()).filter(Boolean)):null
   const columns=[]
   for(const c of table.columns||[]){
    const columnName=c.name||c.field_name||c.column_name||null
    if(!columnName||(wanted&&!wanted.has(columnName)))continue
    const rawProfile=c.value_profile||c.type_evidence?.value_tags||null
    columns.push({name:columnName,type:c.type||c.data_type||c.column_type||null,label:c.display_name||c.semantic_name||c.comment||c.column_comment||c.alias||null,
     primaryKey:keys.includes(columnName),nullable:c.nullable??null,profile:compactValueProfile(rawProfile)})
   }
   return {sourceId:Number(sid),tableName:name,schema:table.schema_name||table.schemaName||null,label:table.table_comment||table.comment||table.table_alias||null,
    ...(wanted&&{requestedFields:[...wanted]}),columns}
  }
  function summarizeKnowledge(kind,item){
   const omitted=new Set(['risk_reasons','created_from_job_id','extraction_task_id'])
   const row=Object.fromEntries(Object.entries(item||{}).filter(([key])=>!omitted.has(key)))
   row.kind=kind
   if(kind==='interview_note')row.name=item.title||item.name||''
   return row
  }
  function knowledgeBucket(kind){return kind==='interview_note'?'interview_notes':kind+'s'}
  async function readKnowledge(filter={}){
   if(!filter||typeof filter!=='object'||Array.isArray(filter))throw Error('INVALID_KNOWLEDGE_FILTER')
   const requestedKind=typeof filter.kind==='string'?filter.kind.trim():''
   const kind=requestedKind&&requestedKind!=='all'?requestedKind:null
   if(kind&&!knowledgeCollections[kind])throw Error('UNKNOWN_KNOWLEDGE_KIND')
   let wantedId=0
   if(filter.id!==undefined){wantedId=Number(filter.id);if(!Number.isSafeInteger(wantedId)||wantedId<=0)throw Error('INVALID_KNOWLEDGE_ID')}
   const query=typeof filter.query==='string'?filter.query.trim().toLowerCase():''
   const kinds=kind?[kind]:Object.keys(knowledgeCollections)
   const result={projectId:Number(dg.projectId)}
   for(const current of kinds){
    const payload=await apiRead('/v1/knowledge/'+knowledgeCollections[current])
    let rows=Array.isArray(payload)?payload:(Array.isArray(payload?.items)?payload.items:[])
    if(wantedId)rows=rows.filter(row=>Number(row?.id)===wantedId)
    if(query)rows=rows.filter(row=>JSON.stringify(row).toLowerCase().includes(query))
    result[knowledgeBucket(current)]=rows.map(row=>summarizeKnowledge(current,row))
   }
   return result
  }
  function pickKnowledgeFields(values,keys){return Object.fromEntries(keys.filter(key=>values[key]!==undefined).map(key=>[key,values[key]]))}
  async function saveKnowledgeAsset(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_KNOWLEDGE_ASSET')
   const kind=typeof input.kind==='string'?input.kind.trim():''
   if(!knowledgeCollections[kind])throw Error('UNKNOWN_KNOWLEDGE_KIND')
   const givenId=input.id===undefined?0:Number(input.id)
   if(input.id!==undefined&&(!Number.isSafeInteger(givenId)||givenId<=0))throw Error('INVALID_KNOWLEDGE_ID')
   const fields=Object.fromEntries(Object.entries(input).filter(([key])=>key!=='kind'&&key!=='id'))
   const pid=String(dg.projectId)
   if(kind==='interview_note'){
    const allowed=['title','content','evidence_refs']
    if(Object.keys(fields).some(key=>!allowed.includes(key)))throw Error('INVALID_KNOWLEDGE_FIELDS')
    if(typeof fields.title!=='string'||!fields.title.trim()||typeof fields.content!=='string'||!fields.content.trim())throw Error('INVALID_KNOWLEDGE_ASSET')
    if(fields.evidence_refs!==undefined&&!Array.isArray(fields.evidence_refs))throw Error('INVALID_KNOWLEDGE_ASSET')
    const result=await apiPost('/v1/knowledge/interview-notes',pickKnowledgeFields(fields,allowed))
    const savedId=Number(result?.id)
    if(!Number.isSafeInteger(savedId)||savedId<=0)throw Error('KNOWLEDGE_SAVE_UNVERIFIED')
    const snapshot=await readKnowledge({kind,id:savedId})
    const asset=(snapshot.interview_notes||[]).find(row=>Number(row.id)===savedId)
    if(!asset||asset.title!==fields.title.trim())throw Error('KNOWLEDGE_READBACK_FAILED')
    return {id:savedId,kind,changed:result.created===false?'updated':'created',asset}
   }
   const updateAllowed={
    object:['name','definition','object_type','domain','status','attributes'],
    term:['name','definition','status'],
    rule:['name','description','status'],
    relation:['subject_object_id','predicate','object_object_id','relation_type','description','status'],
    flow:['name','flow_type','description','status','participants','nodes','edges','lane_positions'],
   }
   const createAllowed={
    object:['name','definition','object_type','domain','attributes'],
    term:['name','aliases','english_name','definition','domain','related_object_id','field_mapping_hint'],
    rule:['name','rule_kind','description','applicable_scope','applicable_object_id','condition_expression','business_formula','severity'],
    relation:['subject_object_id','predicate','object_object_id','relation_type','description'],
    flow:['name','flow_type','description','participants','nodes','edges','lane_positions'],
   }
   const updating=givenId>0
   const allowed=updating?updateAllowed[kind]:createAllowed[kind]
   if(Object.keys(fields).some(key=>!allowed.includes(key)))throw Error('INVALID_KNOWLEDGE_FIELDS')
   if(!updating){
    const required={object:['name'],term:['name'],rule:['name'],relation:['subject_object_id','predicate','object_object_id'],flow:['name']}[kind]
    if(required.some(key=>fields[key]===undefined||fields[key]===null||String(fields[key]).trim()===''))throw Error('INVALID_KNOWLEDGE_ASSET')
   }
   let payload=pickKnowledgeFields(fields,allowed)
   if(kind==='object'&&payload.attributes!==undefined){
    if(!Array.isArray(payload.attributes)||payload.attributes.some(attr=>!attr||typeof attr!=='object'||Array.isArray(attr)))throw Error('INVALID_KNOWLEDGE_ASSET')
    const attrKeys=updating?['id','name','display_name','data_type','definition','is_identifier','is_required']:['name','display_name','data_type','definition','is_identifier','is_required']
    payload={...payload,attributes:payload.attributes.map(attr=>pickKnowledgeFields(attr,attrKeys))}
   }
   const collection=knowledgeCollections[kind]
   let savedId=givenId
   let result
   if(updating){
    if(kind==='object'&&payload.attributes!==undefined){
     const {attributes:attrs,...top}=payload
     if(Object.keys(top).length)await dgRequest('/v1/knowledge/'+collection+'/'+savedId+'?project_id='+pid,{method:'PUT',body:JSON.stringify(top)})
     for(const attr of attrs){
      const aid=attr.id===undefined?0:Number(attr.id)
      const body=Object.fromEntries(Object.entries(attr).filter(([key])=>key!=='id'))
      if(attr.id!==undefined&&(!Number.isSafeInteger(aid)||aid<=0))throw Error('INVALID_KNOWLEDGE_ASSET')
      if(aid)await dgRequest('/v1/knowledge/objects/'+savedId+'/attributes/'+aid+'?project_id='+pid,{method:'PUT',body:JSON.stringify(body)})
      else await apiPost('/v1/knowledge/objects/'+savedId+'/attributes',body)
     }
    }else{
     await dgRequest('/v1/knowledge/'+collection+'/'+savedId+'?project_id='+pid,{method:'PUT',body:JSON.stringify(payload)})
    }
   }else{
    let createPayload=payload
    if(kind==='flow'){
     const extras=pickKnowledgeFields(payload,['nodes','edges','lane_positions'])
     createPayload=pickKnowledgeFields(payload,['name','flow_type','description','participants'])
     result=await apiPost('/v1/knowledge/flows',createPayload)
     savedId=Number(result?.id)
     if(!Number.isSafeInteger(savedId)||savedId<=0)throw Error('KNOWLEDGE_SAVE_UNVERIFIED')
     if(Object.keys(extras).length)await dgRequest('/v1/knowledge/flows/'+savedId+'?project_id='+pid,{method:'PUT',body:JSON.stringify(extras)})
    }else{
     result=await apiPost('/v1/knowledge/'+collection,createPayload)
     savedId=Number(result?.id)
     if(!Number.isSafeInteger(savedId)||savedId<=0)throw Error('KNOWLEDGE_SAVE_UNVERIFIED')
    }
   }
   const snapshot=await readKnowledge({kind,id:savedId})
   const bucket=snapshot[knowledgeBucket(kind)]||[]
   const asset=bucket.find(row=>Number(row.id)===savedId)
   const nameField=knowledgeTextFields[kind],expected=fields[nameField]
   if(!asset||(expected!==undefined&&String(asset[nameField]??'')!==String(expected).trim()))throw Error('KNOWLEDGE_READBACK_FAILED')
   return {id:savedId,kind,changed:updating?'updated':'created',asset}
  }
  const questionFilterFields=['question_set_id','question_set_ref','status','priority','scenario_type','complexity_level','offset','limit']
  const questionTextFields=['question_set_id','question_set_ref','question_set_name','title','question_text','question_type','complexity_level','scenario_type','priority','notes','expected_entities','expected_relations','expected_attributes','expected_datasources']
  const questionIdPattern=/^[A-Za-z0-9_-]{1,160}$/
  async function readBusinessQuestions(filter={}){
   if(!filter||typeof filter!=='object'||Array.isArray(filter))throw Error('INVALID_QUESTION_FILTER')
   if(Object.keys(filter).some(key=>![...questionFilterFields,'question_id'].includes(key)))throw Error('INVALID_QUESTION_FILTER')
   if(filter.question_id!==undefined){
    const qid=String(filter.question_id).trim()
    if(!questionIdPattern.test(qid))throw Error('INVALID_QUESTION_ID')
    const detail=await apiRead('/v1/knowledge/questions/'+encodeURIComponent(qid))
    if(!detail||typeof detail!=='object'||Array.isArray(detail)||!detail.question_id||Number(detail.project_id)!==Number(dg.projectId))throw Error('QUESTION_NOT_FOUND')
    return {items:[detail],total:1}
   }
   const limit=filter.limit===undefined?200:Number(filter.limit)
   const offset=filter.offset===undefined?0:Number(filter.offset)
   if(!Number.isSafeInteger(limit)||limit<=0||limit>200||!Number.isSafeInteger(offset)||offset<0)throw Error('INVALID_QUESTION_FILTER')
   const query=Object.fromEntries(questionFilterFields.filter(key=>key!=='offset'&&key!=='limit'&&filter[key]!==undefined).map(key=>[key,filter[key]]))
   const explicitPage=filter.limit!==undefined||filter.offset!==undefined
   if(explicitPage){
    const payload=await apiRead('/v1/knowledge/questions',{...query,offset,limit})
    const items=Array.isArray(payload?.items)?payload.items:[]
    const total=Number(payload?.total??items.length)
    const returned=Array.isArray(items)?items.length:0
    return {items,total,offset,limit,truncated:payload?.truncated??(offset+returned<total),
      next_offset:payload?.next_offset??(offset+returned<total?offset+returned:null)}
   }
   // The workbench list is not a preview: follow pages until the server's
   // authoritative total or an exhausted cursor, deduplicating repeated rows
   // while preserving first-seen order. Explicit offset/limit remains a single
   // page for callers that intentionally page themselves.
   const all=[],seen=new Set(); let startOffset=0,total=0,pages=0,exhausted=false
   while(pages++<1000){
    const payload=await apiRead('/v1/knowledge/questions',{...query,offset:startOffset,limit})
    const items=Array.isArray(payload?.items)?payload.items:[]
    let added=0
    for(const item of items){
      const key=String(item?.question_id??item?.questionId??item?.id??'').trim()
      if(key){if(seen.has(key))continue;seen.add(key)}
      all.push(item);added+=1
    }
    total=Math.max(total,Number(payload?.total??0))
    const returned=items.length
    const next=Number(payload?.next_offset)
    if(!returned){exhausted=true;break}
    if(total>0&&all.length>=total)break
    const nextOffset=Number.isFinite(next)&&next>startOffset?next:(returned<limit?null:startOffset+limit)
    if(nextOffset==null||nextOffset<=startOffset){exhausted=true;break}
    if(added===0&&returned>=limit&&nextOffset>=total){exhausted=true;break}
    startOffset=nextOffset
   }
   if(exhausted&&total>all.length)throw Error('QUESTION_LIST_INCOMPLETE')
   return {items:all,total:Math.max(total,all.length)}
  }
  async function readQuestionValidations(filter={}){
   if(!filter||typeof filter!=='object'||Array.isArray(filter))throw Error('INVALID_QUESTION_VALIDATION_FILTER')
   const allowed=['ontology_version_id','question_set_id']
   if(Object.keys(filter).some(key=>!allowed.includes(key)))throw Error('INVALID_QUESTION_VALIDATION_FILTER')
   const query={}
   for(const key of allowed){
    if(filter[key]===undefined)continue
    const value=Number(filter[key])
    if(!Number.isSafeInteger(value)||value<=0)throw Error('INVALID_QUESTION_VALIDATION_FILTER')
    query[key]=value
   }
   const payload=await apiRead('/v1/ontology/questions/validations',query)
   // A legitimate empty result is {items:[],total:0}. A missing or non-array
   // items field is an incomplete readback, never an empty validation baseline.
   if(!payload||typeof payload!=='object'||Array.isArray(payload)||!Array.isArray(payload.items))throw Error('QUESTION_VALIDATION_READBACK_INCOMPLETE')
   const total=Number(payload.total)
   return {items:payload.items,total:Number.isSafeInteger(total)&&total>=payload.items.length?total:payload.items.length,summary:payload.summary&&typeof payload.summary==='object'&&!Array.isArray(payload.summary)?payload.summary:{}}
  }
  async function deleteBusinessQuestion(questionIdValue){
    const qid=String(questionIdValue?.question_id??questionIdValue?.questionId??questionIdValue??'').trim()
    if(!questionIdPattern.test(qid))throw Error('INVALID_QUESTION_ID')
    const pid=Number(dg.projectId)
    const result=await dgRequest('/v1/knowledge/questions/'+encodeURIComponent(qid)+'?project_id='+pid,{method:'DELETE'})
    if(!result||String(result.question_id??'')!==qid)throw Error('QUESTION_DELETE_UNVERIFIED')
    const remaining=await readBusinessQuestions()
    if(remaining.items.some(row=>String(row.question_id??row.questionId??row.id??'')===qid))throw Error('QUESTION_DELETE_UNVERIFIED')
    return {question_id:qid,deleted:true}
  }
  async function saveBusinessQuestion(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_QUESTION')
   if(Object.keys(input).some(key=>!['question_id',...questionTextFields].includes(key)))throw Error('INVALID_QUESTION_FIELDS')
   const questionId=input.question_id===undefined?'':String(input.question_id).trim()
   const updating=!!questionId
   if(questionId&&!questionIdPattern.test(questionId))throw Error('INVALID_QUESTION_ID')
   if(!updating&&(typeof input.title!=='string'||!input.title.trim()||typeof input.question_text!=='string'||!input.question_text.trim()))throw Error('INVALID_QUESTION')
   const payload=pickKnowledgeFields(input,questionTextFields)
   const pid=Number(dg.projectId)
   let saved
   if(updating){
    saved=await dgRequest('/v1/knowledge/questions/'+encodeURIComponent(questionId)+'?project_id='+pid,{method:'PUT',body:JSON.stringify({...payload,project_id:pid})})
   }else{
    saved=await apiPost('/v1/knowledge/questions',{...payload,project_id:pid,origin:'user_created'})
   }
   const savedId=String(saved?.question_id||'').trim()
   if(!questionIdPattern.test(savedId)||(updating&&savedId!==questionId))throw Error('QUESTION_SAVE_UNVERIFIED')
   const readback=await apiRead('/v1/knowledge/questions/'+encodeURIComponent(savedId))
   if(!readback||readback.question_id!==savedId||Number(readback.project_id)!==pid)throw Error('QUESTION_READBACK_FAILED')
   if(input.title!==undefined&&String(readback.title||'')!==String(input.title).trim())throw Error('QUESTION_READBACK_FAILED')
   return {question_id:savedId,changed:updating?'updated':'created',question:readback}
  }
  async function searchQuestionSupportPaths(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_QUESTION_PATH_INPUT')
   if(Object.keys(input).some(key=>!['source_entity','target_entity','ontology_version_id','max_depth','max_paths'].includes(key)))throw Error('INVALID_QUESTION_PATH_INPUT')
   if(typeof input.source_entity!=='string'||!input.source_entity.trim()||typeof input.target_entity!=='string'||!input.target_entity.trim())throw Error('INVALID_QUESTION_PATH_INPUT')
   const query={source_entity:input.source_entity.trim(),target_entity:input.target_entity.trim()}
   if(input.ontology_version_id!==undefined){const oid=Number(input.ontology_version_id);if(!Number.isSafeInteger(oid)||oid<=0)throw Error('INVALID_QUESTION_PATH_INPUT');query.ontology_version_id=oid}
   for(const key of ['max_depth','max_paths']){
    if(input[key]!==undefined){const n=Number(input[key]);if(!Number.isSafeInteger(n)||n<=0)throw Error('INVALID_QUESTION_PATH_INPUT');query[key]=n}
   }
   return apiRead('/v1/ontology/questions/support-paths',query)
  }
  async function saveQuestionValidation(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_QUESTION_VALIDATION')
   const allowed=['ontology_version_id','question_set_id','question_set_ref','target_question_ids','validation_items','relevance_only','relevance_threshold','limit']
   if(Object.keys(input).some(key=>!allowed.includes(key)))throw Error('INVALID_QUESTION_VALIDATION')
   const ontologyVersionId=Number(input.ontology_version_id)
   if(!Number.isSafeInteger(ontologyVersionId)||ontologyVersionId<=0)throw Error('INVALID_QUESTION_VALIDATION')
   const payload=pickKnowledgeFields(input,allowed)
   payload.ontology_version_id=ontologyVersionId
   if(payload.target_question_ids!==undefined&&(!Array.isArray(payload.target_question_ids)||payload.target_question_ids.some(id=>typeof id!=='string'||!id.trim())))throw Error('INVALID_QUESTION_VALIDATION')
   if(payload.validation_items!==undefined&&(!Array.isArray(payload.validation_items)||payload.validation_items.some(item=>!item||typeof item!=='object'||Array.isArray(item))))throw Error('INVALID_QUESTION_VALIDATION')
   const result=await apiPost('/v1/ontology/questions/validate',{...payload,project_id:Number(dg.projectId)})
   if(result?.success===false)throw Error('QUESTION_VALIDATION_FAILED')
   if(!result||typeof result.summary!=='object'||!Array.isArray(result.items))throw Error('QUESTION_VALIDATION_UNVERIFIED')
   return result
  }
  const semanticAssetTypes=new Set(['term','rule'])
  async function readAnalyticsSemantics(filter={}){
   if(!filter||typeof filter!=='object'||Array.isArray(filter))throw Error('INVALID_SEMANTICS_FILTER')
   if(Object.keys(filter).some(key=>!['query','asset_type','limit'].includes(key)))throw Error('INVALID_SEMANTICS_FILTER')
   if(filter.query!==undefined&&typeof filter.query!=='string')throw Error('INVALID_SEMANTICS_FILTER')
   if(filter.asset_type!==undefined&&!semanticAssetTypes.has(filter.asset_type))throw Error('INVALID_SEMANTICS_FILTER')
   if(filter.limit!==undefined&&(!Number.isSafeInteger(filter.limit)||filter.limit<=0||filter.limit>500))throw Error('INVALID_SEMANTICS_FILTER')
   const payload=await apiRead('/v1/analytics-semantics',filter)
   return {items:Array.isArray(payload?.items)?payload.items:[],total:Number(payload?.total??0)}
  }
  async function loadAnalyticsSemanticContext(options={}){
   if(!options||typeof options!=='object'||Array.isArray(options))throw Error('INVALID_SEMANTICS_CONTEXT')
   const allowed=['limit','include_modeling_evidence','include_schema','include_questions']
   if(Object.keys(options).some(key=>!allowed.includes(key)))throw Error('INVALID_SEMANTICS_CONTEXT')
   if(options.limit!==undefined&&(!Number.isSafeInteger(options.limit)||options.limit<=0||options.limit>200))throw Error('INVALID_SEMANTICS_CONTEXT')
   for(const key of ['include_modeling_evidence','include_schema','include_questions'])if(options[key]!==undefined&&typeof options[key]!=='boolean')throw Error('INVALID_SEMANTICS_CONTEXT')
   const payload=await apiPost('/v1/analytics-semantics/context',options)
   if(!payload||typeof payload!=='object'||Array.isArray(payload))throw Error('SEMANTICS_CONTEXT_UNAVAILABLE')
   return payload
  }
  async function validateQuestionSemantics(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_SEMANTICS_VALIDATION')
   if(Object.keys(input).some(key=>!['question_id','question_text','question'].includes(key)))throw Error('INVALID_SEMANTICS_VALIDATION')
   if(input.question_id===undefined&&typeof input.question_text!=='string'&&typeof input.question!=='string')throw Error('INVALID_SEMANTICS_VALIDATION')
   if(input.question_text!==undefined&&typeof input.question_text!=='string')throw Error('INVALID_SEMANTICS_VALIDATION')
   if(input.question!==undefined&&typeof input.question!=='string')throw Error('INVALID_SEMANTICS_VALIDATION')
   const payload=await apiPost('/v1/analytics-semantics/validate',pickKnowledgeFields(input,['question_id','question_text','question']))
   if(!payload||typeof payload!=='object'||Array.isArray(payload))throw Error('SEMANTICS_VALIDATION_UNAVAILABLE')
   return payload
  }
  async function applyAnalyticsSemantics(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_SEMANTICS_OPERATION')
   if(Object.keys(input).some(key=>!['op','assets','asset_ids'].includes(key)))throw Error('INVALID_SEMANTICS_OPERATION')
   const op=input.op||'upsert_assets'
   if(op==='upsert_assets'){
    if(!Array.isArray(input.assets)||!input.assets.length||input.assets.length>50)throw Error('INVALID_SEMANTICS_OPERATION')
    for(const asset of input.assets){
     if(!asset||typeof asset!=='object'||Array.isArray(asset))throw Error('INVALID_SEMANTICS_OPERATION')
     if(Object.keys(asset).some(key=>!['id','asset_type','name','term','title','description','definition','aliases','expression','conditions','ontology_refs','field_refs','question_refs','evidence_refs','confidence','metadata','metadata_json'].includes(key)))throw Error('INVALID_SEMANTICS_OPERATION')
     if(!semanticAssetTypes.has(String(asset.asset_type||''))||typeof (asset.name??asset.term??asset.title)!=='string'||!String(asset.name??asset.term??asset.title).trim())throw Error('INVALID_SEMANTICS_OPERATION')
     if(asset.id!==undefined&&(!Number.isSafeInteger(Number(asset.id))||Number(asset.id)<=0))throw Error('INVALID_SEMANTICS_OPERATION')
     if(asset.asset_type==='metric'&&(typeof asset.expression!=='string'||!asset.expression.trim()))throw Error('INVALID_SEMANTICS_OPERATION')
    }
    const result=await apiPost('/v1/analytics-semantics/apply',{op,assets:input.assets})
    if(!result||typeof result!=='object'||Array.isArray(result)||!Array.isArray(result.assets)||typeof result.created_count!=='number'||typeof result.updated_count!=='number')throw Error('SEMANTICS_APPLY_UNVERIFIED')
    return result
   }
   if(op==='delete_assets'){
    if(!Array.isArray(input.asset_ids)||!input.asset_ids.length||input.asset_ids.some(id=>!Number.isSafeInteger(Number(id))||Number(id)<=0))throw Error('INVALID_SEMANTICS_OPERATION')
    const result=await apiPost('/v1/analytics-semantics/apply',{op,asset_ids:input.asset_ids})
    if(!result||typeof result!=='object'||Array.isArray(result)||typeof result.deleted_count!=='number')throw Error('SEMANTICS_APPLY_UNVERIFIED')
    return result
   }
   throw Error('INVALID_SEMANTICS_OPERATION')
  }
  async function publishAnalyticsSemantics(){
   const result=await apiPost('/v1/analytics-semantics/publish-native',{project_id:Number(dg.projectId)})
   if(!result||typeof result!=='object'||Array.isArray(result)||typeof result.published_count!=='number')throw Error('SEMANTICS_PUBLISH_UNVERIFIED')
   return result
  }
  const qualityReportFilters=['datasource_id','quality_run_id']
  const qualityFindingFilters=['datasource_id','status','severity','issue_kind','quality_run_id','table_name','field_name','limit']
  async function readQualityReport(filter={}){
   if(!filter||typeof filter!=='object'||Array.isArray(filter))throw Error('INVALID_QUALITY_FILTER')
   if(Object.keys(filter).some(key=>!qualityReportFilters.includes(key)))throw Error('INVALID_QUALITY_FILTER')
   if(filter.datasource_id!==undefined&&(!Number.isSafeInteger(Number(filter.datasource_id))||Number(filter.datasource_id)<=0))throw Error('INVALID_QUALITY_FILTER')
   if(filter.quality_run_id!==undefined&&(typeof filter.quality_run_id!=='string'||!filter.quality_run_id.trim()))throw Error('INVALID_QUALITY_FILTER')
   const payload=await apiRead('/v1/quality/reports/latest',pickKnowledgeFields(filter,qualityReportFilters))
   if(payload&&typeof payload==='object'&&payload.code===200&&payload.data===null)return null
   return payload
  }
  async function readQualityFindings(filter={}){
   if(!filter||typeof filter!=='object'||Array.isArray(filter))throw Error('INVALID_QUALITY_FILTER')
   if(Object.keys(filter).some(key=>!qualityFindingFilters.includes(key)))throw Error('INVALID_QUALITY_FILTER')
   if(filter.datasource_id!==undefined&&(!Number.isSafeInteger(Number(filter.datasource_id))||Number(filter.datasource_id)<=0))throw Error('INVALID_QUALITY_FILTER')
   if(filter.limit!==undefined&&(!Number.isSafeInteger(Number(filter.limit))||Number(filter.limit)<=0||Number(filter.limit)>500))throw Error('INVALID_QUALITY_FILTER')
   for(const key of ['status','severity','issue_kind','quality_run_id','table_name','field_name'])if(filter[key]!==undefined&&typeof filter[key]!=='string')throw Error('INVALID_QUALITY_FILTER')
   return apiRead('/v1/quality/findings',pickKnowledgeFields(filter,qualityFindingFilters))
  }
  async function investigateDataQuality(input={}){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_QUALITY_INVESTIGATION')
   const data=Object.fromEntries(Object.entries(input).filter(([key])=>key!=='project_id'))
   const investigations=Array.isArray(data.investigations)?data.investigations:[]
   if(data.investigations!==undefined&&(!Array.isArray(data.investigations)||data.investigations.some(item=>!item||typeof item!=='object'||Array.isArray(item))))throw Error('INVALID_QUALITY_INVESTIGATION')
   const hasOntology=Number.isSafeInteger(Number(data.ontology_id))&&Number(data.ontology_id)>0
   if(!investigations.length&&!hasOntology)throw Error('INVALID_QUALITY_INVESTIGATION')
   if(data.ontology_id!==undefined&&!hasOntology)throw Error('INVALID_QUALITY_INVESTIGATION')
   if(data.datasource_id!==undefined&&(!Number.isSafeInteger(Number(data.datasource_id))||Number(data.datasource_id)<=0))throw Error('INVALID_QUALITY_INVESTIGATION')
   const result=await apiPost('/v1/quality/investigate',data)
   if(!result||typeof result!=='object'||Array.isArray(result))throw Error('QUALITY_INVESTIGATION_UNAVAILABLE')
   if(result.success===false)throw Error('QUALITY_INVESTIGATION_FAILED')
   return result
  }
  async function startQualityRun(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_QUALITY_RUN')
   const allowed=['datasource_id','scan_scope','check_keys','enable_ai_summary']
   if(Object.keys(input).some(key=>!allowed.includes(key)))throw Error('INVALID_QUALITY_RUN')
   const datasourceId=Number(input.datasource_id)
   if(!Number.isSafeInteger(datasourceId)||datasourceId<=0)throw Error('INVALID_QUALITY_RUN')
   const scanScope=input.scan_scope===undefined?'full':String(input.scan_scope)
   if(!['full','sample'].includes(scanScope))throw Error('INVALID_QUALITY_RUN')
   if(input.check_keys!==undefined&&(!Array.isArray(input.check_keys)||input.check_keys.some(item=>typeof item!=='string'||!item.trim())))throw Error('INVALID_QUALITY_RUN')
   if(input.enable_ai_summary!==undefined&&typeof input.enable_ai_summary!=='boolean')throw Error('INVALID_QUALITY_RUN')
   const result=await apiPost('/v1/quality/runs/start',{project_id:Number(dg.projectId),datasource_id:datasourceId,scan_scope:scanScope,
    check_keys:input.check_keys||[],enable_ai_summary:input.enable_ai_summary!==false})
   if(!result||typeof result!=='object'||Array.isArray(result)||typeof result.run_id!=='string'||!result.run_id)throw Error('QUALITY_RUN_UNAVAILABLE')
   return result
  }
  async function configureQualityIdentity(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_QUALITY_IDENTITY')
   const allowed=['datasource_id','table_name','field_names','note']
   if(Object.keys(input).some(key=>!allowed.includes(key)))throw Error('INVALID_QUALITY_IDENTITY')
   const datasourceId=Number(input.datasource_id)
   if(!Number.isSafeInteger(datasourceId)||datasourceId<=0||typeof input.table_name!=='string'||!input.table_name.trim())throw Error('INVALID_QUALITY_IDENTITY')
   if(!Array.isArray(input.field_names)||!input.field_names.length||input.field_names.some(item=>typeof item!=='string'||!item.trim()))throw Error('INVALID_QUALITY_IDENTITY')
   if(input.note!==undefined&&typeof input.note!=='string')throw Error('INVALID_QUALITY_IDENTITY')
   const pid=String(dg.projectId)
   return dgRequest('/v1/quality/identity-keys?project_id='+pid,{method:'PUT',body:JSON.stringify({project_id:Number(dg.projectId),datasource_id:datasourceId,
    table_name:input.table_name.trim(),field_names:input.field_names,note:input.note})})
  }
   const extractionReadKinds=new Set(['input','structure','candidates','ledger','facts'])
  const extractionWriteKinds=new Set(['ledger','candidates','finalize'])
  function extractionPayload(payload){
   if(!payload||typeof payload!=='object'||Array.isArray(payload))throw Error('INVALID_EXTRACTION_INPUT')
   if(Object.hasOwn(payload,'project_id'))throw Error('INVALID_EXTRACTION_INPUT')
   return payload
  }
  async function readKnowledgeDocuments(filter={}){
   if(!filter||typeof filter!=='object'||Array.isArray(filter))throw Error('INVALID_DOCUMENT_FILTER')
   if(Object.keys(filter).some(key=>!['limit','offset'].includes(key)))throw Error('INVALID_DOCUMENT_FILTER')
   const limit=filter.limit===undefined?500:Number(filter.limit)
   const offset=filter.offset===undefined?0:Number(filter.offset)
   if(!Number.isSafeInteger(limit)||limit<=0||limit>500||!Number.isSafeInteger(offset)||offset<0)throw Error('INVALID_DOCUMENT_FILTER')
   const explicitPage=filter.limit!==undefined||filter.offset!==undefined
   if(explicitPage){
    const payload=await apiRead('/v1/knowledge/documents',{limit,offset})
    const documents=Array.isArray(payload?.documents)?payload.documents:(Array.isArray(payload?.items)?payload.items:[])
    const total=Number(payload?.total??documents.length)
    const returned=documents.length
    return {...payload,documents,total,offset,limit,truncated:payload?.truncated??(offset+returned<total),
      next_offset:payload?.next_offset??(offset+returned<total?offset+returned:null)}
   }
   const documents=[],seen=new Set();let startOffset=0,total=0,pages=0,exhausted=false
   while(pages++<1000){
    const payload=await apiRead('/v1/knowledge/documents',{limit,offset:startOffset})
    const rows=Array.isArray(payload?.documents)?payload.documents:(Array.isArray(payload?.items)?payload.items:[])
    for(const row of rows){
      const key=String(row?.source_id??row?.id??'').trim()
      if(key){if(seen.has(key))continue;seen.add(key)}
      documents.push(row)
    }
    total=Math.max(total,Number(payload?.total??0))
    if(!rows.length){exhausted=true;break}
    if(total>0&&documents.length>=total)break
    const next=Number(payload?.next_offset)
    const nextOffset=Number.isFinite(next)&&next>startOffset?next:(rows.length<limit?null:startOffset+limit)
    if(nextOffset==null||nextOffset<=startOffset){exhausted=true;break}
    startOffset=nextOffset
   }
   if(exhausted&&total>documents.length)throw Error('KNOWLEDGE_DOCUMENT_LIST_INCOMPLETE')
   return {documents,total:Math.max(total,documents.length),offset:0,limit,truncated:false,next_offset:null}
  }
  async function readKnowledgeDocumentChunks(sourceIdValue,options={}){
   const sid=sourceId(sourceIdValue)
   if(!options||typeof options!=='object'||Array.isArray(options))throw Error('INVALID_DOCUMENT_FILTER')
   if(Object.keys(options).some(key=>!['chunk_offset','chunk_limit'].includes(key)))throw Error('INVALID_DOCUMENT_FILTER')
   if(options.chunk_offset!==undefined&&(!Number.isSafeInteger(Number(options.chunk_offset))||Number(options.chunk_offset)<0))throw Error('INVALID_DOCUMENT_FILTER')
   if(options.chunk_limit!==undefined&&(!Number.isSafeInteger(Number(options.chunk_limit))||Number(options.chunk_limit)<=0||Number(options.chunk_limit)>200))throw Error('INVALID_DOCUMENT_FILTER')
   const payload=await apiRead('/v1/knowledge/documents/'+sid+'/chunks',pickKnowledgeFields(options,['chunk_offset','chunk_limit']))
   if(!payload||typeof payload!=='object'||Array.isArray(payload))throw Error('KNOWLEDGE_DOCUMENT_CHUNKS_UNVERIFIED')
   if(payload.found===false)throw Error('KNOWLEDGE_DOCUMENT_NOT_FOUND')
   if(Array.isArray(payload.chunks)&&payload.chunks.some(chunk=>chunk?.content_truncated===true))throw Error('KNOWLEDGE_CHUNK_TRUNCATED')
   return payload
  }  async function readKnowledgeExtraction(kind,payload={}){
   if(typeof kind!=='string'||!extractionReadKinds.has(kind))throw Error('UNKNOWN_EXTRACTION_READ')
   const body=extractionPayload(payload)
   const result=await apiPost('/v1/knowledge/extraction/read/'+kind,body)
   if(!result||typeof result!=='object'||Array.isArray(result))throw Error('KNOWLEDGE_EXTRACTION_UNAVAILABLE')
   if(result.success===false)throw Error('KNOWLEDGE_EXTRACTION_FAILED')
   return result
  }
  async function applyKnowledgeExtraction(kind,payload={}){
   if(typeof kind!=='string'||!extractionWriteKinds.has(kind))throw Error('UNKNOWN_EXTRACTION_WRITE')
   let body=extractionPayload(payload)
   if(kind==='ledger'){
    if(body.action!==undefined&&body.action!=='update')throw Error('INVALID_EXTRACTION_INPUT')
    body={...body,action:'update'}
   }
   const result=await apiPost('/v1/knowledge/extraction/write/'+kind,body)
   if(!result||typeof result!=='object'||Array.isArray(result))throw Error('KNOWLEDGE_EXTRACTION_UNAVAILABLE')
   if(result.success===false)throw Error('KNOWLEDGE_EXTRACTION_FAILED')
   return result
  }
   const MAX_NATIVE_IMPORT_BYTES=20*1024*1024
  function decodeNativeImport(payload,excelOnly=false){
   if(!payload||typeof payload!=='object'||Array.isArray(payload))throw Error('INVALID_IMPORT_FILE')
   const name=typeof payload.name==='string'?payload.name.trim():''
   const base64=typeof payload.base64==='string'?payload.base64:''
   if(!name||name.length>255||/[\\/]/.test(name)||name==='.'||name==='..'||!base64)throw Error('INVALID_IMPORT_FILE')
   const lower=name.toLowerCase()
   const supported=excelOnly?/\.(xlsx|xls)$/.test(lower):/\.(xlsx|xls|csv|tsv|sql)$/.test(lower)
   if(!supported)throw Error(excelOnly?'IMPORT_LAYOUT_FORMAT_UNSUPPORTED':'IMPORT_FORMAT_UNSUPPORTED')
   if(base64.length>Math.ceil(MAX_NATIVE_IMPORT_BYTES*4/3)+8||!/^[A-Za-z0-9+/]+={0,2}$/.test(base64))throw Error('INVALID_IMPORT_FILE')
   const bytes=globalThis.Buffer.from(base64,'base64')
   if(!bytes.length||bytes.length>MAX_NATIVE_IMPORT_BYTES)throw Error('INVALID_IMPORT_FILE')
   return {name,lower,bytes,base64}
  }
  async function suggestTemplateLayout(payload){
   const {name,lower,bytes}=decodeNativeImport(payload,true)
   const body=new FormData()
   body.append('file',new Blob([bytes],{type:lower.endsWith('.xls')?'application/vnd.ms-excel':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}),name)
   return dgRequest('/v1/file-onboarding/template-layout-suggestion?project_id='+String(dg.projectId),{method:'POST',body})
  }
  async function importLocalFile(payload){
   const {name,lower,bytes}=decodeNativeImport(payload)
   if(payload.template_layout!==undefined&&(!payload.template_layout||typeof payload.template_layout!=='object'||Array.isArray(payload.template_layout)))throw Error('INVALID_IMPORT_LAYOUT')
   const mime=lower.endsWith('.csv')||lower.endsWith('.tsv')?'text/csv':lower.endsWith('.sql')?'application/sql':'application/octet-stream'
   const imported=await uploadSourceFile({name,blob:new Blob([bytes],{type:mime})},{templateLayout:payload.template_layout})
   const datasource=imported?.datasource
   if(!datasource?.id)throw Error('IMPORT_SOURCE_UNVERIFIED')
   return {name,detectedType:imported.detected_type||null,fileId:imported.file_id||null,datasource:{id:Number(datasource.id),name:datasource.name||name.replace(/\.[^.]+$/,''),type:datasource.type||imported.detected_type||null},
    onboarding:imported.onboarding?{jobId:imported.onboarding.job_id||null,status:imported.onboarding.status||null,error:imported.onboarding.error||null}:null}
  }
  const apiDraftIdPattern=/^[A-Za-z0-9_-]{1,160}$/
  function apiDraftId(value){const id=typeof value==='string'?value.trim():'';if(!apiDraftIdPattern.test(id))throw Error('INVALID_API_DRAFT');return id}
  async function listApiSourceDrafts(){const payload=await apiRead('/v1/data-access/api-source-onboarding/drafts');return {items:Array.isArray(payload?.items)?payload.items:[],total:Array.isArray(payload?.items)?payload.items.length:0}}
  async function readApiSourceDraft(draftId){return apiRead('/v1/data-access/api-source-onboarding/drafts/'+encodeURIComponent(apiDraftId(draftId)))}
  async function applyApiSourceOnboarding(input){
   if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_API_ONBOARDING')
   const allowed=['op','draft_id','label','conversation_id','candidate_spec','source_materials','evidence','probe_summary','status','resource_id','resource_ids','select_all','datasource_name','allow_separate_source','probe_revision']
   if(Object.keys(input).some(key=>!allowed.includes(key)))throw Error('INVALID_API_ONBOARDING')
   const op=String(input.op||'').trim();if(!['create','update','probe','commit'].includes(op))throw Error('INVALID_API_ONBOARDING')
   const pid=Number(dg.projectId);const base='/v1/data-access/api-source-onboarding/drafts'
   if(op==='create'){
    if(typeof input.label!=='string'||!input.label.trim())throw Error('INVALID_API_ONBOARDING')
    return apiPost(base,pickKnowledgeFields(input,['label','conversation_id','candidate_spec','source_materials','evidence']),{})
   }
   const draftId=apiDraftId(input.draft_id)
   if(op==='update'){
    const payload=pickKnowledgeFields(input,['label','candidate_spec','source_materials','evidence','probe_summary','status'])
    if(!Object.keys(payload).length)throw Error('INVALID_API_ONBOARDING')
    return dgRequest(base+'/'+encodeURIComponent(draftId)+'?project_id='+pid,{method:'PATCH',body:JSON.stringify({project_id:pid,...payload})})
   }
   if(op==='probe'){
    if(input.select_all!==undefined&&typeof input.select_all!=='boolean')throw Error('INVALID_API_ONBOARDING')
    if(input.resource_ids!==undefined&&(!Array.isArray(input.resource_ids)||input.resource_ids.some(v=>typeof v!=='string'||!v.trim())))throw Error('INVALID_API_ONBOARDING')
    if(input.resource_id!==undefined&&(typeof input.resource_id!=='string'||!input.resource_id.trim()))throw Error('INVALID_API_ONBOARDING')
    return apiPost(base+'/'+encodeURIComponent(draftId)+'/probe',{project_id:pid,...pickKnowledgeFields(input,['resource_id','resource_ids','select_all'])})
   }
   if(typeof input.datasource_name!=='string'||!input.datasource_name.trim())throw Error('INVALID_API_ONBOARDING')
   return apiPost(base+'/'+encodeURIComponent(draftId)+'/commit',{project_id:pid,confirmed:true,...pickKnowledgeFields(input,['datasource_name','resource_ids','select_all','allow_separate_source','probe_revision'])})
  }
  async function importPreparedTables(payload){
   if(!payload||typeof payload!=='object'||Array.isArray(payload)||Object.keys(payload).some(key=>key!=='tables'))throw Error('INVALID_PREPARED_IMPORT')
   const tables=payload.tables
   if(!Array.isArray(tables)||!tables.length||tables.length>200)throw Error('INVALID_PREPARED_IMPORT')
   const allowed=['table_name','fileName','base64','datasource_name','datasource_id','source_group','expected_rows','column_metadata','table_comment','sheet_name','source_paths']
   const uploadedTables=[]
   for(const raw of tables){
    if(!raw||typeof raw!=='object'||Array.isArray(raw)||Object.keys(raw).some(key=>!allowed.includes(key)))throw Error('INVALID_PREPARED_IMPORT')
    if(typeof raw.table_name!=='string'||!raw.table_name.trim())throw Error('INVALID_PREPARED_IMPORT')
    const fileName=typeof raw.fileName==='string'?raw.fileName.trim():''
    const base64=typeof raw.base64==='string'?raw.base64:''
    if(!fileName||fileName.length>255||/[\\/]/.test(fileName)||!/\.(parquet|csv|tsv|xlsx)$/i.test(fileName)||!base64||base64.length>Math.ceil(20*1024*1024*4/3)+8||!/^[A-Za-z0-9+/]+={0,2}$/.test(base64))throw Error('INVALID_PREPARED_IMPORT')
    const bytes=globalThis.Buffer.from(base64,'base64')
    if(!bytes.length||bytes.length>20*1024*1024)throw Error('INVALID_PREPARED_IMPORT')
    if(raw.datasource_id!==undefined&&(!Number.isSafeInteger(raw.datasource_id)||raw.datasource_id<=0))throw Error('INVALID_PREPARED_IMPORT')
    if(raw.expected_rows!==undefined&&(!Number.isSafeInteger(raw.expected_rows)||raw.expected_rows<0))throw Error('INVALID_PREPARED_IMPORT')
    if(raw.column_metadata!==undefined&&(!raw.column_metadata||typeof raw.column_metadata!=='object'||Array.isArray(raw.column_metadata)))throw Error('INVALID_PREPARED_IMPORT')
    if(raw.source_paths!==undefined&&(!Array.isArray(raw.source_paths)||raw.source_paths.some(value=>typeof value!=='string'||!value.trim())))throw Error('INVALID_PREPARED_IMPORT')
    const body=new FormData();body.append('file',new Blob([bytes],{type:'application/octet-stream'}),fileName)
    const uploaded=await dgRequest('/v1/data-access/sources/upload-file',{method:'POST',body})
    const storagePath=String(uploaded?.file_path||uploaded?.object_key||'')
    if(!storagePath)throw Error('PREPARED_FILE_UPLOAD_FAILED')
    const table={storage_path:storagePath}
    for(const key of ['table_name','datasource_name','datasource_id','source_group','expected_rows','column_metadata','table_comment','sheet_name','source_paths'])if(raw[key]!==undefined)table[key]=raw[key]
    uploadedTables.push(table)
   }
   const result=await apiPost('/v1/data-access/prepared-tables/import',{tables:uploadedTables})
   if(!result||typeof result!=='object'||Array.isArray(result))throw Error('PREPARED_TABLES_IMPORT_UNVERIFIED')
   if(result.success!==true){
    const receipts=Array.isArray(result.receipts)?result.receipts:[]
    const failed=receipts.filter(item=>!item?.success).map(item=>String(item?.table_name||'unknown')+'：'+String(item?.error||'导入失败').slice(0,500))
    const saved=receipts.filter(item=>item?.success).length
    throw Error((saved?'部分表已导入，但仍有表失败：':'数据表导入失败：')+(failed.join('；')||'平台未返回成功回执'))
   }
   return result
  }
 async function uploadSourceFile(file, options={}) {
   const body = new FormData()
   body.append('file', file.blob, file.name)
   const uploaded = await dgRequest('/v1/data-access/sources/upload-file',{method:'POST',body})
   const detected = String(uploaded?.detected_type || '').toLowerCase()
   // Structured chat/page uploads must become real project data sources so the
   // modeling CLI can read their tables and bind source fields. Documents stay
   // on the existing conversation-attachment path.
    if (!['excel', 'csv', 'tsv', 'json', 'parquet', 'sql'].includes(detected)) return uploaded
   const filePath = String(uploaded?.file_path || uploaded?.object_key || '')
   if (!filePath) throw new Error('文件上传后缺少文件路径，未创建数据源')
   const fileName = String(file.name || uploaded?.filename || '上传文件')
   const created = await dgRequest('/v1/data-access/sources?project_id='+String(dg.projectId), {
     method: 'POST',
     body: JSON.stringify({
       name: fileName.replace(/\.[^.]+$/, '') || fileName,
       type: detected,
       description: '由格物会话或数据源页面上传并确定性接入',
       tags: [],
       config: {
         file_path: filePath, object_key: filePath, file_id: uploaded?.file_id || null,
         file_name: fileName, original_filename: fileName,
         file_type: file.blob?.type || '',
         upload_source: 'gewu.native.upload',
         ingestion_status: 'template_pending', parse_mode: 'template',
          template_layout: options.templateLayout ?? null, file_parse_status: 'pending', file_parse_error: null,
         manual_parse: true, sheet_names: [],
       },
     }),
   })
   const datasource = created?.datasource || created?.source || (created?.id ? created : null)
   if (!datasource?.id) throw new Error('文件已上传，但未收到数据源编号')
   const started = await dgRequest('/v1/file-onboarding/template-ingest', {
     method: 'POST',
      body: JSON.stringify({ project_id: Number(dg.projectId), datasource_id: Number(datasource.id),
        ...(options.templateLayout !== undefined ? { template_layout: options.templateLayout } : {}) }),
   })
   let job = started?.job || started
   const jobId = String(job?.job_id || '')
   // The caller needs tables, not merely a queued row. Wait for the existing
   // deterministic onboarding worker; keep the receipt if it is still running.
   for (let i = 0; jobId && i < 60 && !['completed','succeeded','failed','cancelled'].includes(String(job?.status || '').toLowerCase()); i++) {
     await new Promise(resolve => setTimeout(resolve, 1000))
     job = (await dgRequest('/v1/file-onboarding/jobs/' + encodeURIComponent(jobId)))?.job || job
   }
   const status = String(job?.status || '').toLowerCase()
   if (['failed','cancelled'].includes(status)) throw new Error('数据源已创建，但解析失败：' + (job?.error || '请到数据源页面重试'))
   return { ...uploaded, datasource, onboarding: job }
 }
 async function sourceAction(action,source={}){
  const pid=String(dg.projectId)
  const id=action==='batch_delete_datasource'?null:sourceId(source.id)
  switch(action){
   case'recognize_schema':return dgRequest('/v1/data-access/sources/'+id+'/recognize-structure?project_id='+pid,{method:'POST'})
   case'test_connection':return dgRequest('/v1/data-access/sources/'+id+'/test-connection?project_id='+pid,{method:'POST'})
   case'scan_source_changes':return dgRequest('/v1/data-access/schema-drift/scan?project_id='+pid+'&datasource_id='+id+'&force=true&trigger=manual',{method:'POST'})
   case'configure_source_change_policy':return dgGet('/v1/data-access/source-change-policy?project_id='+pid+'&source_id='+id)
   case'scan_source_identity':return dgGet('/v1/data-access/sources/'+id+'/identity-readiness?project_id='+pid+'&scan=true')
   case'scan_data_change':return dgRequest('/v1/data-access/sources/'+id+'/scan-data-change?project_id='+pid,{method:'POST'})
   case'start_source_cdc':return dgRequest('/v1/data-access/sources/'+id+'/cdc?project_id='+pid,{method:'POST',body:'{}'})
   case'pause_source_cdc':case'resume_source_cdc':case'stop_source_cdc':return dgRequest('/v1/data-access/sources/'+id+'/cdc/'+action.replace('_source_cdc','')+'?project_id='+pid,{method:'POST'})
   case'delete_datasource':{
    const query=new URLSearchParams({project_id:pid,purge_files:source.purge_files===false?'false':'true'})
    return dgRequest('/v1/data-access/sources/'+id+'?'+query.toString(),{method:'DELETE'})
   }
   case'batch_delete_datasource':{
    const ids=normalizeDatasourceIds(source.ids??source.datasource_ids)
    return dgRequest('/v1/data-access/sources/batch-delete?project_id='+pid,{method:'POST',body:JSON.stringify({datasource_ids:ids,purge_files:source.purge_files!==false})})
   }
   default:throw Error('暂未接入该数据源操作')
  }
 }

 async function directMappingProposal(payload={}){const body={...(payload||{}),project_id:Number(payload?.project_id||dg.projectId)||Number(dg.projectId)};return apiPost('/v1/ontology/direct-mapping-proposal',body)}
 async function directMappingCommit(payload={}){const body={...payload,project_id:Number(dg.projectId)};return apiPost('/v1/ontology/direct-mapping-commit',body)}
 async function manualModelingDraft(payload={}){return apiPost('/v1/ontology/manual-modeling-draft',{project_id:Number(payload?.project_id||dg.projectId)||Number(dg.projectId),ontology_id:Number(payload?.ontology_id||0),datasource_id:Number(payload?.datasource_id||0)})}
 async function manualCanvasCommit(payload={}){return apiPost('/v1/ontology/manual-canvas-commit',{...(payload||{}),project_id:Number(payload?.project_id||dg.projectId)||Number(dg.projectId),ontology_id:Number(payload?.ontology_id||0)})}
 async function saveMapping(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/mapping-definitions?project_id='+dg.projectId,{method:'PUT',body:JSON.stringify(payload||{})})}
 async function deleteMapping(ontologyId,mappingId,reason=''){if(!Number(ontologyId)||!mappingId)throw Error('缺少映射标识');const q=new URLSearchParams({project_id:String(dg.projectId)});if(reason)q.set('reason',String(reason));return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/mapping-definitions/'+encodeURIComponent(mappingId)+'?'+q.toString(),{method:'DELETE'})}
 async function mappingTransformAdvice(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/mapping-transform-advice',payload||{})}
 async function createAttribute(ontologyId,className,payload={}){if(!Number(ontologyId)||!className)throw Error('缺少本体或对象标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes/'+encodeURIComponent(className)+'/attributes',payload||{})}
 async function updateAttribute(ontologyId,className,attrName,payload={}){if(!Number(ontologyId)||!className||!attrName)throw Error('缺少本体、对象或属性标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes/'+encodeURIComponent(className)+'/attributes/'+encodeURIComponent(attrName)+'?project_id='+dg.projectId,{method:'PUT',body:JSON.stringify(payload||{})})}
 async function deleteAttribute(ontologyId,className,attrName){if(!Number(ontologyId)||!className||!attrName)throw Error('缺少本体、对象或属性标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes/'+encodeURIComponent(className)+'/attributes/'+encodeURIComponent(attrName)+'?project_id='+dg.projectId,{method:'DELETE'})}
 async function fetchAttributeTypeOptions(ontologyId,attributeId){if(!Number(ontologyId)||!attributeId)throw Error('缺少本体或属性标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/attributes/'+encodeURIComponent(attributeId)+'/type-options')}
 const modelPath=(oid,kind,key)=>{
  if(!Number.isSafeInteger(Number(oid))||Number(oid)<=0||!['classes','relations'].includes(kind))throw Error('无效的本体目标')
  const base='/v1/ontology/'+Number(oid)+'/'+kind
  if(key===undefined)return base
  if(!String(key||'').trim()||['.','..'].includes(String(key)))throw Error('缺少操作目标')
  return base+'/'+encodeURIComponent(key)
 }
 async function changeModelItem(method,oid,kind,key,data){
  if(key==null)throw Error('缺少操作目标')

  return dgRequest(modelPath(oid,kind,key)+'?project_id='+encodeURIComponent(dg.projectId),{method,...(method==='PUT'?{body:JSON.stringify(data)}:{})})
 }
  async function ensureWorkspace(){return apiPost('/v1/ontology/ensure-workspace',{})}
  async function createObjectType(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes',payload||{})}
 async function createDomain(ontologyId,payload={}){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/domains',payload||{})}
 async function saveDomain(ontologyId,domainId,payload={}){if(!Number(ontologyId)||!domainId)throw Error('缺少本体或业务域标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/domains/'+encodeURIComponent(domainId)+'?project_id='+dg.projectId,{method:'PUT',body:JSON.stringify(payload||{})})}
 async function deleteDomain(ontologyId,domainId){if(!Number(ontologyId)||!domainId)throw Error('缺少本体或业务域标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/domains/'+encodeURIComponent(domainId)+'?project_id='+dg.projectId,{method:'DELETE'})}
 async function jointInspect(payload={}){return apiPost('/v1/data-access/sql-datasets/joint-preparations/inspect',payload||{})}
 async function jointStart(payload={}){return apiPost('/v1/data-access/sql-datasets/joint-preparations',payload||{})}
 async function jointStatus(runId){if(!runId)throw Error('缺少联合抽取作业标识');return apiRead('/v1/data-access/sql-datasets/joint-preparations/'+encodeURIComponent(runId))}
 async function jointRetry(runId,payload={}){if(!runId)throw Error('缺少联合抽取作业标识');return apiPost('/v1/data-access/sql-datasets/joint-preparations/'+encodeURIComponent(runId)+'/retry',payload||{})}
 const mappingPath=(id,key)=>'/v1/ontology/'+encodeURIComponent(id)+'/mapping-definitions/'+encodeURIComponent(key)
 async function listProjectChanges(){

  const projectId=dg.projectId,body=await apiRead('/v1/data-access/changes')
  const changes=body?.changes||body?.data?.changes||body
  if(!projectId||projectId!==dg.projectId||!Array.isArray(changes))throw Error('变更记录加载失败')
  return {projectId:Number(projectId),changes}
 }
 const sourceChanges=(()=>{
  async function request({url,method,params,data}){

   if(!Number(params?.project_id)||Number(params.project_id)!==Number(dg.projectId)||!/^\/v1\/data-access\/changes\/(?!\.{1,2}(?:\/|$))[^/?#]+(?:\/[a-z-]+)?$/.test(url))throw Error('变更目标与当前项目不匹配')
   const query={...params}
   delete query.project_id
   if(method==='GET')return apiRead(url,query)
   if(method!=='POST')throw Error('不支持的变更操作')
   const q=new URLSearchParams({project_id:String(dg.projectId)})
   for(const [k,v] of Object.entries(query))if(v!=null)q.set(k,String(v))
   return dgRequest(url+'?'+q,{method,body:JSON.stringify(data)},false)
  }
  return Object.freeze({
  getChange: (changeId, projectId) => request({ url: `/v1/data-access/changes/${encodeURIComponent(changeId)}`, method: 'GET', params: projectId ? { project_id: projectId } : {} }),
  getChangeRows: (changeId, projectId, params = {}) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/rows`,
    method: 'GET',
    params: projectId ? { project_id: projectId, ...params } : params,
    silentError: true,
  }),
  getSourceChangeRenameCandidates: (changeId, projectId) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/rename-candidates`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),
  bindSourceChangeRename: (changeId, projectId, counterpartChangeId, confirmationReason = '') => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/rename-binding`,
    method: 'POST',
    params: { project_id: projectId },
    silentError: true,
    data: {
      counterpart_change_id: counterpartChangeId,
      confirmation_reason: confirmationReason,
    },
  }),
  previewSourceChangeImpact: (changeId, projectId) => request({ url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/impact-preview`, method: 'POST', params: { project_id: projectId } }),
  approveSourceChange: (changeId, projectId, expectedSnapshotId, confirmationReason) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/approve`,
    method: 'POST',
    params: {
      project_id: projectId,
      ...(expectedSnapshotId ? { expected_snapshot_id: expectedSnapshotId } : {}),
    },
    data: { confirmation_reason: confirmationReason },
  }),
  applySourceChange: (changeId, projectId, expectedSnapshotId) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/apply`,
    method: 'POST',
    params: { project_id: projectId, expected_snapshot_id: expectedSnapshotId },
  }),
  createSourceChangeSync: (changeId, projectId) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/sync`,
    method: 'POST',
    params: { project_id: projectId },
  }),
  rejectSourceChange: (changeId, projectId, reason = '') => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/reject`,
    method: 'POST',
    params: { project_id: projectId },
    data: reason ? { reason } : undefined,
  }),
  handleChange: (changeId, projectId, action) => request({ url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/handle`, method: 'POST', params: { project_id: projectId, action } }),
  })
 })()
 async function previewPlatformOntologyPublish(ontologyId,options){if(!platformOntology||typeof platformOntology.preview!=="function")throw Error("当前面板未接入平台本体发布核对");return platformOntology.preview(ontologyId,options)}
 async function publishPlatformOntology(ontologyId,options){if(!platformOntology||typeof platformOntology.execute!=="function")throw Error("当前面板未接入平台本体发布");return platformOntology.execute(ontologyId,options)}
 const CONTEXT_RESOURCE_TYPES=Object.freeze(['datasource','ontology_object','knowledge_object','knowledge_term','knowledge_rule','knowledge_relation','knowledge_flow','source_material','file','artifact'])
 const CONTEXT_RESOURCE_PAGE_SIZE=100
 async function searchContextResources(input={}){
  if(!input||typeof input!=='object'||Array.isArray(input))throw Error('INVALID_CONTEXT_RESOURCE_QUERY')
  if(Object.keys(input).some(key=>!['query','resource_types'].includes(key)))throw Error('INVALID_CONTEXT_RESOURCE_QUERY')
  const query=typeof input.query==='string'?input.query.trim():''
  if(query.length>120)throw Error('INVALID_CONTEXT_RESOURCE_QUERY')
  if(input.resource_types!==undefined&&(!Array.isArray(input.resource_types)||input.resource_types.some(type=>typeof type!=='string')))throw Error('INVALID_CONTEXT_RESOURCE_QUERY')
  const requested=[...new Set((input.resource_types||[]).map(type=>type.trim()).filter(Boolean))]
  if(requested.some(type=>!CONTEXT_RESOURCE_TYPES.includes(type)))throw Error('INVALID_CONTEXT_RESOURCE_QUERY')
  const resourceTypes=requested.length?requested:[...CONTEXT_RESOURCE_TYPES]
  const projectId=Number(dg.projectId)
  if(!Number.isSafeInteger(projectId)||projectId<=0)throw Error('INVALID_CONTEXT_RESOURCE_QUERY')
  const resources=[],seen=new Set()
  let total=0
  for(let page=1;page<=5;page++){
   const payload=await apiPost('/v1/ai/conversations/context-resources/search',{
    project_id:projectId,
    query,
    resource_types:resourceTypes,
    module:'ontology_modeling',
    current_context:{},
    limit_per_type:20,
    page,
    page_size:CONTEXT_RESOURCE_PAGE_SIZE,
   })
   const rows=Array.isArray(payload?.resources)?payload.resources:[]
   total=Math.max(total,Number(payload?.total)||0)
   for(const row of rows){
    if(!row||typeof row!=='object'||typeof row.type!=='string'||typeof row.id!=='string')continue
    const key=row.resource_key||row.type+':'+row.id
    if(seen.has(key))continue
    seen.add(key)
    resources.push({...row,key,resource_key:key,title:row.title||row.label||row.id})
   }
   if(!rows.length||resources.length>=total||payload?.has_more===false)break
  }
  return {project_id:projectId,query,resources,total:Math.max(total,resources.length),has_more:resources.length<total}
 }
 return {
   previewPlatformOntologyPublish,
   publishPlatformOntology,
   listProjectChanges, ...sourceChanges,
   async previewStructure(ontology,session,operations){
     if(!Number.isSafeInteger(ontology)||ontology<=0)throw Error('需要当前工作稿')
     return apiPost('/v1/ontology/'+ontology+'/structure-impact',{session_id:session,operations})
   },
   async writeOntology(ontology,session,change,approval){
     if(!Number.isSafeInteger(ontology)||ontology<0)throw Error('无效的本体模型标识')
     return apiPost('/v1/ontology/'+ontology+'/write-ontology',{action:change.action,payload:change.payload,session_id:session,...(approval && {approval})})
   },
   async modelingPrescan(ids){
     if(!Array.isArray(ids)||!ids.length||ids.some(id=>!Number.isSafeInteger(id)||id<=0))throw Error('请指定当前建模范围内的数据源')
     return apiPost('/v1/ontology/modeling-prescan',{project_id:Number(dg.projectId),datasource_ids:[...new Set(ids)]})
   },
   async sourceOverview(){
     const {sources,projectId,ontologyId}=await readDataSources(true)
     return {projectId,ontologyId,sources:sources.map(s=>({
       sourceId:s.id,name:s.name||s.datasource_name||null,tableCount:s.tables.length,
       ...(s.type && {sourceType:s.type}),
       tables:s.tables.map(t=>({name:t.table_name||t.tableName||t.name,schema:t.schema_name||t.schemaName||null,
         ...(t.table_comment && {label:t.table_comment})}))
     }))}
   },
   async tableSchema(id,tableName,schemaName){
     if(typeof tableName!=='string'||!tableName.trim())throw Error('请指定表名')
     const payload=await apiRead('/v1/data-access/sources/'+sourceId(id)+'/tables',{table_name:tableName,modeling_evidence:true})
     const tables=(payload.tables||[]).filter(t=>(t.table_name||t.tableName||t.name)===tableName
       && (!schemaName||(t.schema_name||t.schemaName)===schemaName))
     if(tables.length!==1)throw Error('表不存在或需要明确指定 schema')
     const table=tables[0]
     const keys=typeof table.primary_key==='string'?[table.primary_key]:asArray(table.primary_key)
     const facts=table.api_evidence
     const nameOf=c=>c.name||c.field_name||c.column_name||null
     return {sourceId:id,tableName,schema:table.schema_name||table.schemaName||null,
       label:table.table_comment||table.comment||table.table_alias||null,
       ...(facts && {apiEvidence:{
         scope:facts.scope,sampleRows:facts.sampleRows,reportedTotal:facts.reportedTotal,
         hasMore:facts.hasMore,capturedAt:facts.capturedAt,identitySource:facts.identitySource,
         identityExcluded:facts.identityExcluded,identityFields:keys,
         observedFields:asArray(facts.observedFields).map(entry=>Object.fromEntries(
           ['field','present','populated','nulls','distinct','emptyArrays','keyPath','rowsWithKeys',
            'maxKeysPerRow','arrayRows','maxItems'].filter(k=>entry[k]!=null).map(k=>[k,entry[k]]))),
         declaredLinks:asArray(facts.declaredLinks).map(({field,targetResource})=>({field,targetResource}))
       }}),
       columns:(table.columns||table.fields||[]).map(c=>({
       name:nameOf(c),type:c.type||c.data_type||c.column_type||null,
       ...(facts && c.source_type && {sourceType:c.source_type}),
       label:c.display_name||c.semantic_name||c.comment||c.column_comment||c.alias||null,
       primaryKey:facts?keys.includes(nameOf(c)):(c.primary_key??c.is_primary_key??c.is_pk??(keys.includes(nameOf(c))||null)),
       nullable:c.nullable??null
     }))}
   },
   async conversationAgentId(kind='gewu-modeling'){
     const agents = await assistant('agents?applicationId=app-datagov-workbench&entryKey=datagov-workbench-main&pageKey=datagov-workbench-main')
     return agents.presetAgentIds?.[kind] || null
   },
   async composerOptions(agentId,part='all'){
    const mode=part||'all'
    if(!['all','models','skills'].includes(mode))throw Error('未知的模型配置读取类型')
    const request = assistant
    const form=await request('agent-definitions/form',{target:{kind:'object',objectType:'platform:AgentDefinition',primaryKey:agentId},changedField:null})
    const selection=form.values?.modelSelection
    const options=form.fields?.find(f=>f.path==='/modelSelection')?.control?.options||[]
    const models=Array.from(new Set(options.filter(o=>!o.disabled&&o.value?.modelId).map(o=>o.value.modelId)))
    const domainDefault=options.find(o=>!o.disabled&&!o.value?.modelId&&!o.value?.reasoningLevel)?.label||''
    const modelPart={models,domainDefault,selection:selection?.modelId||null,loaded:!!selection&&!!options.length}
    if(mode==='models')return modelPart
    const catalog=await request('agent-skills?agentTarget='+encodeURIComponent(agentId)).catch(()=>null)
    const key=skill=>JSON.stringify([skill?.namespace,skill?.name])
    const enabled=new Set((form.values?.skills||[]).map(key))
    const skills=(catalog?.skills||[]).filter(x=>enabled.has(key(x.skill))).map(({skill,title,description})=>({
     type:'skill',key:'skill:'+key(skill),id:skill.name,label:title||skill.name,subtitle:description||'',metadata:{skill}
    }))
    const skillPart={skills,skillError:!catalog}
    return mode==='skills'?skillPart:{...modelPart,...skillPart}
   },
   readCanvasProject:async()=>{const r=await apiRead('/v1/projects/'+encodeURIComponent(dg.projectId));const p=r?.data||r;return {id:p.id,name:p.name||p.project_name}},
   readModelingScope:()=>apiRead('/v1/data-access/modeling-scope'),
   readCompositionDrafts:id=>apiRead('/v1/ontology/'+encodeURIComponent(id)+'/composition-drafts'),
   validateCanvasIdentity:data=>apiPost('/v1/ontology/identity-rule/validate',data),
   previewCompoundMapping:(pid,id,key,data)=>apiPost(mappingPath(id,key)+'/compound-preview',data),
   readMappingTrial:(id,key,run)=>apiRead(mappingPath(id,key)+'/rule-canvas/trial-results',{run_id:run}),
   compareMappingTrial:(id,key,run)=>apiPost(mappingPath(id,key)+'/rule-canvas/trial-comparison',{},{run_id:run}),
   validateMappingRuleCanvas:(id,key,data)=>apiPost(mappingPath(id,key)+'/rule-canvas/validate',data),
   searchContextResources,
   readDataSources,
   readPermissionSnapshot:()=>dgGet('/v1/auth/permission-snapshot'),
   readMappings,
   manualCanvasPreview,
   listWizardSources:()=>apiRead('/v1/data-access/sources'),
   async readWizardDraft(id,source){return apiPost('/v1/ontology/manual-modeling-draft',{project_id:Number(dg.projectId),ontology_id:Number(id),datasource_id:Number(source||0)})},
   async readExpectedMatch(id,relationships){return apiPost('/v1/ontology/direct-mapping-expected-match',{project_id:Number(dg.projectId),datasource_id:Number(id),relationships})},
   directMappingProposal,
   directMappingCommit,
   manualModelingDraft,
   manualCanvasCommit,
   saveMapping,
   deleteMapping,
   mappingTransformAdvice,
   createAttribute,
   updateAttribute,
   deleteAttribute,
   fetchAttributeTypeOptions,
   ensureWorkspace,
   createObjectType,
   updateObjectType:(id,key,data)=>changeModelItem('PUT',id,'classes',key,data),
   deleteObjectType:(id,key)=>changeModelItem('DELETE',id,'classes',key),
   validateClassIdentity:(id,key,data)=>apiPost(modelPath(id,'classes',key)+'/identity-rule/validate',data),
   createModelRelation:(id,data)=>apiPost(modelPath(id,'relations'),{...data,ontology_id:Number(id)}),
   updateModelRelation:(id,key,data)=>changeModelItem('PUT',id,'relations',key,data),
   deleteModelRelation:(id,key)=>changeModelItem('DELETE',id,'relations',key),
   previewModelRelation:(id,data)=>apiPost('/v1/ontology/'+Number(id)+'/relationship-edit-preview',data),
   readModelRelationValidation:(id,key,scope)=>apiRead(modelPath(id,'relations',key)+'/validate',{check_scope:scope||'sample'}),
   createDomain,
   saveDomain,
   deleteDomain,
   jointInspect,
   jointStart,
   jointStatus,
   jointRetry,
   listModelingDrafts,
   saveModelingDraft,
   readModelingDraft,
   previewModelingDraft,
   applyModelingDraft,
   discardModelingDraft,
   readLayout,
   saveLayout,
   readLocks,
   lockTargets,
   unlockTargets,
   validateRelation,
   readOntologyModel,
   reviewOntologyRemoval,deleteOntologyModel,
   readGovernanceTodos,
   readWorkbenchCoverage,
   readWorkbenchChecks,
   startWorkbenchCheck,
   setWorkbenchIssueDisposition,
   updateQualityFindingStatus,
   readSourceChanges,
   readLatestQualityReport,
   createSqlDataset,
   readLifecycleSummary,
   listReleaseCandidates,
   getReleaseCandidate,
   getNextReleaseVersion,
   listValidationSnapshots,
   getValidationSnapshot,
   listValidationFindings,
   getDestinationStatus,
   previewIdentityRebuild(oid,candidateId){
    return apiRead('/v1/ontology/'+sourceId(oid)+'/identity-rebuild',{candidate_id:sourceId(candidateId)})
   },
   async acceptIdentityRebuild(oid,consent){
    if(consent?.confirmed!==true||!Number.isSafeInteger(consent.baseline_id)||consent.baseline_id<=0||
       !/^[0-9a-f]{64}$/.test(consent.revision_hash))throw Error('请先确认身份重建范围')
    const permission=await dgGet('/v1/auth/permission-snapshot')
    const entry=permission?.project_permissions?.[dg.projectId]
    if(permission?.current_user?.is_superuser!==true&&!(Array.isArray(entry)?entry:entry?.permissions)?.includes('ontology.publish'))throw Error('没有发布权限')
    const candidate=await getReleaseCandidate(sourceId(consent.candidate_id),sourceId(oid))
    if(candidate?.status!=='published')throw Error('所选版本已经变更，请重新确认')
    return apiPost('/v1/ontology/'+sourceId(oid)+'/identity-rebuild',{
      candidate_id:consent.candidate_id,baseline_id:consent.baseline_id,revision_hash:consent.revision_hash,confirmed:true
    })
   },
   readVersions,
   getVersionDetail,
   readRollbackRecords,
   diffOntology,
   getReleasePackage,
   getWaiverDetail,
   createReleaseCandidate,
   startCandidateValidation,
   confirmReleaseCandidate,
   publishReleaseCandidate,
   confirmAndPublishReleaseCandidate,
   cancelReleaseCandidate,
   publishCurrent,
   publishOntology,
   createReleaseWaiver,
   revokeReleaseWaiver,
   initializeDestination,
   rollbackOntology,
   listInstanceExtractionVersions,
   extractionDependencies,
   previewObjectComposition,
   materializeObjectComposition,
   previewCanvasCompositionDataset,
   createCanvasCompositionDataset,
   previewInstanceDataset,
   previewData,
   readConnectors,
   previewSource,
   getDatasourceDeletionImpact,
   deleteDatasources,
   sourceAction,
   saveDatasource,
   testDatabaseConnection,
   testApiSource,
   discoverApiSourceResources,
   fetchApiSourceSchema,
   previewApiSource,
   uploadSourceFile,
   readKnowledge,
   fieldProfile,
   saveKnowledgeAsset,
   readBusinessQuestions,
   readQuestionValidations,
   deleteBusinessQuestion,
   saveBusinessQuestion,
   searchQuestionSupportPaths,
   saveQuestionValidation,
   readAnalyticsSemantics,
   loadAnalyticsSemanticContext,
   validateQuestionSemantics,
   applyAnalyticsSemantics,
   publishAnalyticsSemantics,
   readQualityReport,
   readQualityFindings,
   investigateDataQuality,
   startQualityRun,
   configureQualityIdentity,
   readKnowledgeDocuments,
   readKnowledgeDocumentChunks,
   readKnowledgeExtraction,
   applyKnowledgeExtraction,
   suggestTemplateLayout,
   importLocalFile,
   listApiSourceDrafts,
   readApiSourceDraft,
   applyApiSourceOnboarding,
   importPreparedTables,
   updateRelationship,
   deleteRelationship,
   confirmRelationships,
   previewModelingScopeImpact,
   updateModelingScope,
 }
}
