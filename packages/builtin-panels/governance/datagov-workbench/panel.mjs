import {mountPanel,usePanelContext} from '@ontomato/sdk/panel';
import {provide} from 'vue';
await mountPanel({ setup(){
 const ctx=usePanelContext();
 let placement
 async function readPlacement(){
    const e=ctx.currentEntry?.value
    const path=location.hash.slice(1).split('?')[0]
    if(!path.startsWith('/applications/'))return null
    if(placement?.page.path===path)return placement
    const r=await fetch('/api/product-panels/application-entry?'+new URLSearchParams({path}),{headers:dgPlatformHeaders()})
    if(!r.ok)return null
    const {pageSkillContext:page,use,applicationId}=await r.json()
    if(!page||!use||page.path!==path||page.applicationId!==applicationId||page.useId!==use.id||page.panelId!==use.panelId||page.panelId!=='builtin-product-datagov-workbench')return null
    if(e?.applicationId&&e.applicationId!==applicationId)return null
    if(ctx.instance.pageSkill?.useId&&ctx.instance.pageSkill.useId!==page.useId)return null
    placement={page:ctx.instance.pageSkill||page,defaultAgent:use.defaultAgent}
    return placement
 }
 const targets={...{"newObjectType":"draft","editObjectType":"platform:ObjectType","newRelationship":"draft","editRelationship":"platform:Relationship","newAttribute":"draft","editAttribute":"platform:Attribute","deleteObjectType":"platform:ObjectType","deleteAttribute":"platform:Attribute","deleteRelationship":"platform:Relationship"},createSession:'platform:AgentDefinition',send:'platform:AgentSession',answer:'platform:AgentSession',cancel:'platform:AgentSession',rename:'platform:AgentSession',stageFile:'platform:AgentSession',archiveTitle:'platform:AgentSession'};
 const dg={token:'',projectId:0,expiresAt:0,pending:null};
 function dgPlatformHeaders(){const headers={'Content-Type':'application/json'};try{const tk=localStorage.getItem('data_agent_token');if(tk)headers.tk=tk;const key=localStorage.getItem('data_agent_apikey');if(key)headers['x-api-key']=key}catch{}return headers}
 async function ensureDg(force=false){const fresh=dg.token&&dg.expiresAt&&Date.now()<dg.expiresAt-5000;if(!force&&fresh)return dg;if(!force&&dg.pending)return dg.pending;dg.pending=(async()=>{const r=await fetch('/api/datagov-session',{method:'POST',headers:dgPlatformHeaders(),body:'{}',credentials:'same-origin'});if(!r.ok)throw Error('数据治理会话不可用（HTTP '+r.status+'）');const b=await r.json();if(!b?.accessToken)throw Error('平台未返回数据治理访问凭据');dg.token=b.accessToken;dg.projectId=Number(b.projectId||0);dg.expiresAt=Number(b.expiresAt||0)*1000||Date.now()+240000;if(!dg.projectId){const r2=await fetch('/apps/app-datagov-workbench/api/v1/projects',{headers:{Authorization:'Bearer '+dg.token,Accept:'application/json'}});const p=await r2.json().catch(()=>null);const list=Array.isArray(p)?p:(p?.data?.projects||p?.data||p?.projects||[]);if(list?.length>1)throw Error('存在多个可用项目，需先指定当前格物项目');dg.projectId=Number(list?.[0]?.id||0)}if(!dg.projectId)throw Error('当前账号没有可访问的数据治理项目');return dg})();try{return await dg.pending}finally{dg.pending=null}}
 const asArray=value=>{try{if(Array.isArray(value))return value;if(typeof value==='string'){const parsed=JSON.parse(value);return Array.isArray(parsed)?parsed:[]}if(value&&typeof value==='object')return Object.values(value).flatMap(item=>Array.isArray(item)?item:[item]).filter(Boolean)}catch{}return []}
 const relationTableName=value=>String(value?.table_name||value?.tableName||value?.source_table||value?.sourceTable||value?.from_table||value?.fromTable||value?.table||'').trim()
 async function dgGet(path,retry=true){await ensureDg();const r=await fetch('/apps/app-datagov-workbench/api'+path,{headers:{Authorization:'Bearer '+dg.token,Accept:'application/json'}});if(r.status===401&&retry){await ensureDg(true);return dgGet(path,false)}const text=await r.text();let p=null;try{p=text?JSON.parse(text):null}catch{p=text}if(!r.ok||Number(p?.code)>=400||p?.success===false)throw Error(p?.message||p?.detail||('数据治理请求失败（HTTP '+r.status+'）'));return p?.data??p}
 async function dgRequest(path,options={},retry=true){await ensureDg();const r=await fetch('/apps/app-datagov-workbench/api'+path,{...options,headers:{Authorization:'Bearer '+dg.token,Accept:'application/json',...(options.body?{'Content-Type':'application/json'}:{}),...(options.headers||{})}});if(r.status===401&&retry){await ensureDg(true);return dgRequest(path,options,false)}const text=await r.text();let p=null;try{p=text?JSON.parse(text):null}catch{p=text}if(!r.ok||Number(p?.code)>=400||p?.success===false)throw Error(p?.message||p?.detail||('数据治理请求失败（HTTP '+r.status+'）'));return p?.data??p}
 async function readDataSources(){await ensureDg();const pid=dg.projectId;const ontologyPayload=await dgGet('/v1/ontology/?project_id='+pid).catch(()=>[]);const ontologyRows=Array.isArray(ontologyPayload)?ontologyPayload:(ontologyPayload?.ontologies||ontologyPayload?.items||[]);let active=ontologyRows.length===1?ontologyRows[0]:null;if(ontologyRows.length>1){const project=await dgGet('/v1/projects/'+pid);active=ontologyRows.find(x=>Number(x.id)===Number(project?.config?.active_ontology_id));if(!active)throw Error('多个本体未指定活动工作稿，请先选择当前模型')}const ontologyId=Number(active?.id||0)||null;const payload=await dgGet('/v1/data-access/sources?project_id='+pid);const list=payload?.sources||payload?.data?.sources||[];const modelingScope=await dgGet('/v1/data-access/modeling-scope?project_id='+pid).then(payload=>({...payload,loaded:true})).catch(()=>({revision:0,items:[],can_edit:false,inline_preview:false,loaded:false}));const sources=await Promise.all(list.map(async source=>{const schemaPayload=await dgGet('/v1/data-access/sources/'+source.id+'/tables?project_id='+pid).catch(()=>({tables:[]}));const tables=schemaPayload?.tables||schemaPayload?.data?.tables||[];const topLevelForeignKeys=asArray(schemaPayload?.foreign_keys??schemaPayload?.data?.foreign_keys??schemaPayload?.foreignKeys??schemaPayload?.data?.foreignKeys);const normalizedTables=tables.map(table=>{const tableName=String(table?.table_name||table?.tableName||table?.name||'').trim();const tableForeignKeys=asArray(table?.relations??table?.foreign_keys??table?.foreignKeys??table?.references);const inheritedForeignKeys=topLevelForeignKeys.filter(fk=>{const sourceTable=relationTableName(fk);return !sourceTable||sourceTable===tableName});return {...table,foreign_keys:tableForeignKeys.length?tableForeignKeys:inheritedForeignKeys}});return {...source,relationshipFacts:schemaPayload?.source_relationship_facts||schemaPayload?.data?.source_relationship_facts||[],tables:normalizedTables}}));return {sources,modelingScope,projectId:pid,ontologyId}}
 async function readMappings(ontologyId){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取字段映射');return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/mapping-definitions?project_id='+dg.projectId)}
 async function manualCanvasPreview(payload){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId};return dgRequest('/v1/ontology/manual-canvas-preview?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function listModelingDrafts(ontologyId){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts?'+q.toString())}
 async function saveModelingDraft(ontologyId,payload){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法保存建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function readModelingDraft(ontologyId,payload){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/read?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function previewModelingDraft(ontologyId,payload){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法预览建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/preview?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function applyModelingDraft(ontologyId,payload){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法应用建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/apply?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function discardModelingDraft(ontologyId,payload){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法放弃建模草稿');const q=new URLSearchParams({project_id:String(dg.projectId)});const body={...(payload||{}),project_id:Number(dg.projectId)||dg.projectId,ontology_id:Number(ontologyId)||0};return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/modeling-drafts/discard?'+q.toString(),{method:'POST',body:JSON.stringify(body)})}
 async function readLayout(ontologyId,viewKey='default'){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取布局');const q=new URLSearchParams({project_id:String(dg.projectId),view_key:String(viewKey||'default')});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/layout?'+q.toString())}
 async function saveLayout(ontologyId,layout,viewKey='default'){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法保存布局');const raw=layout||{};const nodes=Array.isArray(raw.nodes)?Object.fromEntries(raw.nodes.filter(item=>item&&item.id).map(item=>[String(item.id),{x:Number(item.x)||0,y:Number(item.y)||0}])):(raw.nodes&&typeof raw.nodes==='object'?raw.nodes:{});const q=new URLSearchParams({project_id:String(dg.projectId),view_key:String(viewKey||'default')});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/layout?'+q.toString(),{method:'PUT',body:JSON.stringify({...raw,nodes})})}
 async function readLocks(ontologyId){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取锁定清单');return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/locks?project_id='+dg.projectId)}
 async function lockTargets(ontologyId,payload){await ensureDg();return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/locks?project_id='+dg.projectId,{method:'POST',body:JSON.stringify(payload||{})})}
 async function unlockTargets(ontologyId,payload){await ensureDg();return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/locks/unlock?project_id='+dg.projectId,{method:'POST',body:JSON.stringify(payload||{})})}
 async function validateRelation(ontologyId,relationshipKey,checkScope='sample'){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId),check_scope:String(checkScope||'sample')});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/relations/'+encodeURIComponent(relationshipKey)+'/validate?'+q.toString(),{method:'POST',body:'{}'})}
 async function readOntologyModel(ontologyId){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识，无法读取本体模型');return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'?project_id='+dg.projectId)}
 async function readGovernanceTodos(ontologyId,details=true){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId),details:details?'true':'false'});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/governance-todos?'+q.toString())}
 async function readWorkbenchCoverage(ontologyId){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId)});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-coverage?'+q.toString())}
 async function readWorkbenchChecks(ontologyId,details=true){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId),details:details?'true':'false'});return dgGet('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-checks?'+q.toString())}
 async function startWorkbenchCheck(ontologyId,acknowledgeActiveAi=false){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId),details:'true',acknowledge_active_ai:acknowledgeActiveAi?'true':'false'});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-checks?'+q.toString(),{method:'POST',body:'{}'})}
 async function setWorkbenchIssueDisposition(ontologyId,payload){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId)});return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/workbench-issue-dispositions?'+q.toString(),{method:'POST',body:JSON.stringify(payload||{})})}
 async function updateQualityFindingStatus(findingId,status){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId)});return dgRequest('/v1/quality/findings/'+encodeURIComponent(findingId)+'/status?'+q.toString(),{method:'PATCH',body:JSON.stringify({status:String(status||'acknowledged')})})}
 async function readSourceChanges(sourceId){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId),source_id:String(sourceId||'')});return dgGet('/v1/data-access/changes?'+q.toString())}
 async function readLatestQualityReport(sourceId){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId),datasource_id:String(sourceId||'')});return dgGet('/v1/quality/reports/latest?'+q.toString())}
 async function createSqlDataset(payload){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId)});return dgRequest('/v1/data-access/sql-datasets?'+q.toString(),{method:'POST',body:JSON.stringify(payload||{})})}
 async function apiRead(path,query={}){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId)});for(const [k,v] of Object.entries(query||{})){if(v!==undefined&&v!==null&&v!=='')q.set(k,String(v))}return dgGet(path+'?'+q.toString())}
 async function apiPost(path,payload={},query={}){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId)});for(const [k,v] of Object.entries(query||{})){if(v!==undefined&&v!==null&&v!=='')q.set(k,String(v))}return dgRequest(path+'?'+q.toString(),{method:'POST',body:JSON.stringify(payload||{})})}
 async function readLifecycleSummary(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/lifecycle-summary')}
 async function listReleaseCandidates(ontologyId){if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/release-candidates')}
 async function getReleaseCandidate(candidateId,ontologyId=0){await ensureDg();let oid=Number(ontologyId||0);if(!oid){const rows=await dgGet('/v1/ontology/?project_id='+String(dg.projectId)).catch(()=>[]);const list=Array.isArray(rows)?rows:(rows?.ontologies||rows?.items||[]);oid=Number(list[0]?.id||0)}if(!oid)throw Error('缺少本体模型标识');const payload=await listReleaseCandidates(oid);const list=Array.isArray(payload)?payload:(payload?.release_candidates||payload?.candidates||payload?.items||[]);return list.find(item=>Number(item.id)===Number(candidateId))||null}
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
 async function listInstanceExtractionVersions(datasourceId,tableName){await ensureDg();return apiRead('/v1/data-access/sql-datasets/extraction-versions',{datasource_id:datasourceId,table_name:tableName})}
 async function extractionDependencies(datasourceId,tableName,offset=0,limit=25){await ensureDg();return apiRead('/v1/data-access/sql-datasets/'+encodeURIComponent(datasourceId)+'/instance-versions/'+encodeURIComponent(tableName)+'/dependencies',{offset,limit})}
 async function previewCanvasCompositionDataset(payload={}){await ensureDg();return apiPost('/v1/data-access/canvas-composition-datasets/preview',{...payload,project_id:Number(dg.projectId)||dg.projectId})}
 async function createCanvasCompositionDataset(payload={},expectedResult=''){await ensureDg();return apiPost('/v1/data-access/canvas-composition-datasets',payload||{},{expected_result:expectedResult})}
 async function previewInstanceDataset(payload={}){await ensureDg();return apiPost('/v1/data-access/sql-datasets',{...payload,preview:true})}
 async function previewData(sourceId,params={}){await ensureDg();return apiRead('/v1/data-access/sources/'+encodeURIComponent(sourceId)+'/preview',params||{})}
 async function previewSource(table){await ensureDg();const q=new URLSearchParams({project_id:String(dg.projectId),table_name:table.tableName,schema_name:table.schemaName||'public',limit:'8'});if(table.tableRef)q.set('table_ref',table.tableRef);return dgGet('/v1/data-access/sources/'+table.sourceId+'/preview?'+q.toString())}
 async function relationshipRequest(path,method='POST',body){await ensureDg();return dgRequest(path+'?project_id='+String(dg.projectId),{method,body:body===undefined?undefined:JSON.stringify(body)})}
 async function updateRelationship(data){return relationshipRequest('/v1/data-access/relationships','PUT',data)}
 async function deleteRelationship(data){return relationshipRequest('/v1/data-access/relationships','DELETE',data)}
 async function confirmRelationships(candidates){return relationshipRequest('/v1/data-access/relationships/confirm','POST',{candidates})}
 async function previewModelingScopeImpact(data){return relationshipRequest('/v1/data-access/modeling-scope/impact','POST',data)}
 async function updateModelingScope(data){return relationshipRequest('/v1/data-access/modeling-scope','PATCH',data)}
 async function readConnectors(){await ensureDg();const payload=await dgGet('/v1/data-access/connectors?project_id='+String(dg.projectId));return payload?.connectors||payload?.data?.connectors||payload||[]}
 async function saveDatasource(values,sourceId=0){await ensureDg();const pid=String(dg.projectId);const path=sourceId?'/v1/data-access/sources/'+sourceId+'?project_id='+pid:'/v1/data-access/sources?project_id='+pid;return dgRequest(path,{method:sourceId?'PUT':'POST',body:JSON.stringify(values)})}
 async function testDatabaseConnection(payload){return dgRequest('/v1/data-access/sources/test-database-connection',{method:'POST',body:JSON.stringify(payload)})}
 async function testApiSource(payload){return dgRequest('/v1/data-access/api-sources/test-connection',{method:'POST',body:JSON.stringify(payload)})}
 async function discoverApiSourceResources(payload){return dgRequest('/v1/data-access/api-sources/discover',{method:'POST',body:JSON.stringify(payload)})}
 async function fetchApiSourceSchema(payload){return dgRequest('/v1/data-access/api-sources/schema',{method:'POST',body:JSON.stringify(payload)})}
 async function previewApiSource(payload){return dgRequest('/v1/data-access/api-sources/preview',{method:'POST',body:JSON.stringify(payload)})}
 async function uploadSourceFile(file){await ensureDg();const fd=new FormData();fd.append('file',file);const r=await fetch('/apps/app-datagov-workbench/api/v1/data-access/sources/upload-file?project_id='+String(dg.projectId),{method:'POST',headers:{Authorization:'Bearer '+dg.token,Accept:'application/json'},body:fd});const text=await r.text();let body=null;try{body=text?JSON.parse(text):null}catch{body=text}if(!r.ok)throw Error(body?.message||body?.detail||('文件上传失败（HTTP '+r.status+'）'));return body?.data??body}
 async function sourceAction(action,source={}){await ensureDg();const pid=String(dg.projectId);const id=source.id;switch(action){case'recognize_schema':return dgRequest('/v1/data-access/sources/'+id+'/recognize-structure?project_id='+pid,{method:'POST'});case'test_connection':return dgRequest('/v1/data-access/sources/'+id+'/test-connection?project_id='+pid,{method:'POST'});case'scan_source_changes':return dgRequest('/v1/data-access/schema-drift/scan?project_id='+pid+'&datasource_id='+id+'&force=true&trigger=manual',{method:'POST'});case'configure_source_change_policy':return dgGet('/v1/data-access/source-change-policy?project_id='+pid+'&source_id='+id);case'scan_source_identity':return dgGet('/v1/data-access/sources/'+id+'/identity-readiness?project_id='+pid+'&scan=true');case'scan_data_change':return dgRequest('/v1/data-access/sources/'+id+'/scan-data-change?project_id='+pid,{method:'POST'});case'start_source_cdc':return dgRequest('/v1/data-access/sources/'+id+'/cdc?project_id='+pid,{method:'POST',body:'{}'});case'pause_source_cdc':case'resume_source_cdc':case'stop_source_cdc':return dgRequest('/v1/data-access/sources/'+id+'/cdc/'+action.replace('_source_cdc','')+'?project_id='+pid,{method:'POST'});case'delete_datasource':return dgRequest('/v1/data-access/sources/'+id+'?project_id='+pid+'&purge_files=true',{method:'DELETE'});case'batch_delete_datasource':return dgRequest('/v1/data-access/sources/batch-delete?project_id='+pid,{method:'POST',body:JSON.stringify({datasource_ids:source.ids,purge_files:true})});default:throw Error('暂未接入该数据源操作') }}

 async function directMappingProposal(payload={}){await ensureDg();const body={...(payload||{}),project_id:Number(payload?.project_id||dg.projectId)||Number(dg.projectId)};return apiPost('/v1/ontology/direct-mapping-proposal',body)}
 async function directMappingCommit(payload={}){await ensureDg();const body={...payload,project_id:Number(dg.projectId)};return apiPost('/v1/ontology/direct-mapping-commit',body)}
 async function manualModelingDraft(payload={}){await ensureDg();return apiPost('/v1/ontology/manual-modeling-draft',{project_id:Number(payload?.project_id||dg.projectId)||Number(dg.projectId),ontology_id:Number(payload?.ontology_id||0),datasource_id:Number(payload?.datasource_id||0)})}
 async function manualCanvasCommit(payload={}){await ensureDg();return apiPost('/v1/ontology/manual-canvas-commit',{...(payload||{}),project_id:Number(payload?.project_id||dg.projectId)||Number(dg.projectId),ontology_id:Number(payload?.ontology_id||0)})}
 async function saveMapping(ontologyId,payload={}){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/mapping-definitions?project_id='+dg.projectId,{method:'PUT',body:JSON.stringify(payload||{})})}
 async function deleteMapping(ontologyId,mappingId,reason=''){await ensureDg();if(!Number(ontologyId)||!mappingId)throw Error('缺少映射标识');const q=new URLSearchParams({project_id:String(dg.projectId)});if(reason)q.set('reason',String(reason));return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/mapping-definitions/'+encodeURIComponent(mappingId)+'?'+q.toString(),{method:'DELETE'})}
 async function mappingTransformAdvice(ontologyId,payload={}){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/mapping-transform-advice',payload||{})}
 async function createAttribute(ontologyId,className,payload={}){await ensureDg();if(!Number(ontologyId)||!className)throw Error('缺少本体或对象标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes/'+encodeURIComponent(className)+'/attributes',payload||{})}
 async function updateAttribute(ontologyId,className,attrName,payload={}){await ensureDg();if(!Number(ontologyId)||!className||!attrName)throw Error('缺少本体、对象或属性标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes/'+encodeURIComponent(className)+'/attributes/'+encodeURIComponent(attrName)+'?project_id='+dg.projectId,{method:'PUT',body:JSON.stringify(payload||{})})}
 async function deleteAttribute(ontologyId,className,attrName){await ensureDg();if(!Number(ontologyId)||!className||!attrName)throw Error('缺少本体、对象或属性标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes/'+encodeURIComponent(className)+'/attributes/'+encodeURIComponent(attrName)+'?project_id='+dg.projectId,{method:'DELETE'})}
 async function fetchAttributeTypeOptions(ontologyId,attributeId){await ensureDg();if(!Number(ontologyId)||!attributeId)throw Error('缺少本体或属性标识');return apiRead('/v1/ontology/'+encodeURIComponent(ontologyId)+'/attributes/'+encodeURIComponent(attributeId)+'/type-options')}
 const modelPath=(oid,kind,key)=>{
  if(!Number.isSafeInteger(Number(oid))||Number(oid)<=0||!['classes','relations'].includes(kind))throw Error('无效的本体目标')
  const base='/v1/ontology/'+Number(oid)+'/'+kind
  if(key===undefined)return base
  if(!String(key||'').trim()||['.','..'].includes(String(key)))throw Error('缺少操作目标')
  return base+'/'+encodeURIComponent(key)
 }
 async function changeModelItem(method,oid,kind,key,data){
  if(key==null)throw Error('缺少操作目标')
  await ensureDg()
  return dgRequest(modelPath(oid,kind,key)+'?project_id='+encodeURIComponent(dg.projectId),{method,...(method==='PUT'?{body:JSON.stringify(data)}:{})})
 }
 async function createObjectType(ontologyId,payload={}){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/classes',payload||{})}
 async function createDomain(ontologyId,payload={}){await ensureDg();if(!Number(ontologyId))throw Error('缺少本体模型标识');return apiPost('/v1/ontology/'+encodeURIComponent(ontologyId)+'/domains',payload||{})}
 async function saveDomain(ontologyId,domainId,payload={}){await ensureDg();if(!Number(ontologyId)||!domainId)throw Error('缺少本体或业务域标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/domains/'+encodeURIComponent(domainId)+'?project_id='+dg.projectId,{method:'PUT',body:JSON.stringify(payload||{})})}
 async function deleteDomain(ontologyId,domainId){await ensureDg();if(!Number(ontologyId)||!domainId)throw Error('缺少本体或业务域标识');return dgRequest('/v1/ontology/'+encodeURIComponent(ontologyId)+'/domains/'+encodeURIComponent(domainId)+'?project_id='+dg.projectId,{method:'DELETE'})}
 async function jointInspect(payload={}){await ensureDg();return apiPost('/v1/data-access/sql-datasets/joint-preparations/inspect',payload||{})}
 async function jointStart(payload={}){await ensureDg();return apiPost('/v1/data-access/sql-datasets/joint-preparations',payload||{})}
 async function jointStatus(runId){await ensureDg();if(!runId)throw Error('缺少联合抽取作业标识');return apiRead('/v1/data-access/sql-datasets/joint-preparations/'+encodeURIComponent(runId))}
 async function jointRetry(runId,payload={}){await ensureDg();if(!runId)throw Error('缺少联合抽取作业标识');return apiPost('/v1/data-access/sql-datasets/joint-preparations/'+encodeURIComponent(runId)+'/retry',payload||{})}
 const mappingPath=(id,key)=>'/v1/ontology/'+encodeURIComponent(id)+'/mapping-definitions/'+encodeURIComponent(key)
 async function listProjectChanges(){
  await ensureDg()
  const projectId=dg.projectId,body=await apiRead('/v1/data-access/changes')
  const changes=body?.changes||body?.data?.changes||body
  if(!projectId||projectId!==dg.projectId||!Array.isArray(changes))throw Error('变更记录加载失败')
  return {projectId:Number(projectId),changes}
 }
 const sourceChanges=(()=>{
  async function request({url,method,params,data}){
   await ensureDg()
   if(!Number(params?.project_id)||Number(params.project_id)!==Number(dg.projectId)||!/^\/v1\/data-access\/changes\/(?!\.{1,2}(?:\/|$))[^/?#]+(?:\/[a-z-]+)?$/.test(url))throw Error('变更目标与当前项目不匹配')
   const {project_id,...query}=params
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
 provide('gewu.modeling.ops.v1',Object.freeze({
   listProjectChanges,sourceChanges,
   async composerOptions(agentId){
    // Read the platform's form descriptor only. Never persist the form or send it to chat.
    const request=async(path,body)=>{
     const r=await fetch('/api/assistant/'+path,{headers:dgPlatformHeaders(),...(body?{method:'POST',body:JSON.stringify(body)}:{})})
     if(!r.ok)throw Error('无法读取智能体配置（HTTP '+r.status+'）')
     return r.json()
    }
    const form=await request('agent-definitions/form',{target:{kind:'object',objectType:'platform:AgentDefinition',primaryKey:agentId},changedField:null})
    const selection=form.values?.modelSelection
    const options=form.fields?.find(f=>f.path==='/modelSelection')?.control?.options||[]
    const models=Array.from(new Set(options.filter(o=>!o.disabled&&o.value?.modelId).map(o=>o.value.modelId)))
    const domainDefault=options.find(o=>!o.disabled&&!o.value?.modelId&&!o.value?.reasoningLevel)?.label||''
    const catalog=await request('agent-skills?agentTarget='+encodeURIComponent(agentId)).catch(()=>null)
    const key=skill=>JSON.stringify([skill?.namespace,skill?.name])
    const enabled=new Set((form.values?.skills||[]).map(key))
    const skills=(catalog?.skills||[]).filter(x=>enabled.has(key(x.skill))).map(({skill,title,description})=>({
     type:'skill',key:'skill:'+key(skill),id:skill.name,label:title||skill.name,subtitle:description||'',metadata:{skill}
    }))
    return {skills,skillError:!catalog,models,domainDefault,selection:selection?.modelId||null,loaded:!!selection&&!!options.length}
   },
   currentPage:async()=> (await readPlacement())?.page||null,
   async conversationAgentId(){
    const entry=await readPlacement()
    if(!entry)return null
    const target=entry.defaultAgent
    if(target?.kind==='id')return target.id
    if(target?.kind!=='preset')return null
    const r=await fetch('/api/assistant/agents?'+new URLSearchParams({applicationId:entry.page.applicationId}),{headers:dgPlatformHeaders()})
    if(!r.ok)return null
    return (await r.json()).presetAgentIds?.[target.agentKind]||null
   },
   readCanvasProject:async()=>{await ensureDg();const r=await apiRead('/v1/projects/'+encodeURIComponent(dg.projectId));const p=r?.data||r;return {id:p.id,name:p.name||p.project_name}},
   readModelingScope:()=>apiRead('/v1/data-access/modeling-scope'),
   readCompositionDrafts:id=>apiRead('/v1/ontology/'+encodeURIComponent(id)+'/composition-drafts'),
   validateCanvasIdentity:data=>apiPost('/v1/ontology/identity-rule/validate',data),
   previewCompoundMapping:(pid,id,key,data)=>apiPost(mappingPath(id,key)+'/compound-preview',data),
   readMappingTrial:(id,key,run)=>apiRead(mappingPath(id,key)+'/rule-canvas/trial-results',{run_id:run}),
   compareMappingTrial:(id,key,run)=>apiPost(mappingPath(id,key)+'/rule-canvas/trial-comparison',{},{run_id:run}),
   validateMappingRuleCanvas:(id,key,data)=>apiPost(mappingPath(id,key)+'/rule-canvas/validate',data),
   refresh:()=>ctx.refreshObjects(),
   readDataSources,
   readPermissionSnapshot:()=>dgGet('/v1/auth/permission-snapshot'),
   readMappings,
   manualCanvasPreview,
   listWizardSources:()=>apiRead('/v1/data-access/sources'),
   async readWizardDraft(id,source){await ensureDg();return apiPost('/v1/ontology/manual-modeling-draft',{project_id:Number(dg.projectId),ontology_id:Number(id),datasource_id:Number(source||0)})},
   async readExpectedMatch(id,relationships){await ensureDg();return apiPost('/v1/ontology/direct-mapping-expected-match',{project_id:Number(dg.projectId),datasource_id:Number(id),relationships})},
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
   previewCanvasCompositionDataset,
   createCanvasCompositionDataset,
   previewInstanceDataset,
   previewData,
   readConnectors,
   previewSource,
   sourceAction,
   saveDatasource,
   testDatabaseConnection,
   testApiSource,
   discoverApiSourceResources,
   fetchApiSourceSchema,
   previewApiSource,
   uploadSourceFile,
   updateRelationship,
   deleteRelationship,
   confirmRelationships,
   previewModelingScopeImpact,
   updateModelingScope,
   testSource(draft,sourceId){const inst=ctx.instance;return inst.readOperation(inst.operationIdOf('modeling','testSource'),{input:{draft,parameters:{sourceId}}})},
   saveSource(values){return saveDatasource(values)},
   upload(key,file){
     const inst=ctx.instance;
     if(!key||!file?.size||file.size>52428800)throw new Error('附件或会话无效');
     return inst.uploadFile(inst.operationIdOf('modeling','stageFile'),file,{input:'/file',target:{kind:'object',objectType:'platform:AgentSession',primaryKey:key}});
   },
   run(name,call){
     if(!Object.hasOwn(targets,name)||(targets[name]==='draft'?call?.target?.kind!=='draft':call?.target?.kind!=='object'||call.target.objectType!==targets[name]||!call.target.primaryKey))throw new Error('无效的操作目标');
     const inst=ctx.instance,slot='modeling',path=inst.memberPathOf(slot);
     return inst.writeOperation(inst.operationIdOf(slot,name),{call},path.length>1||path[0]?.selection?{memberPath:path}:undefined);
   }
 }));return {};
}});