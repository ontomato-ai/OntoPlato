// Build the native Vue modeling component from the original DataGov SFCs.
// Run from OntoPlato: node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs applications/data-governance/component-package/modeling/build.mjs
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import assert from 'node:assert/strict';
import { build } from '../../ui/node_modules/vite/dist/node/index.js';
import vue from '../../ui/node_modules/@vitejs/plugin-vue/dist/index.mjs';
import {registerProductProjectionRequestSchema} from '../../../../packages/contracts/src/product-panels.ts';
import {checkProjectionComponentCompatibility} from '../../../../packages/workbench-server/src/services/product-panels/component-wiring.ts';
import {graphSnapshot,graphSubset} from '../modeling-candidate/graph-data.mjs';
const file = p => fileURLToPath(new URL(p,import.meta.url)).replaceAll('\\','/');
const read = p => readFileSync(file(p),'utf8');
const ui = createRequire(file('../../ui/package.json'));
const {parse} = ui('@vue/compiler-sfc');
const src=file('../../ui/src/');
const root=file('../modeling-candidate/');
const originals={};
function source(name, path) {
  const raw=read('../../ui/src/'+path+'.vue').replaceAll('\r','');
  const {descriptor,errors}=parse(raw);assert.deepEqual(errors,[]);
  originals[name]={raw,descriptor,path};
  const lines=raw.split('\n');
  return (a,b,guard)=>{const section=lines.slice(a-1,b).join('\n');assert(section.includes(guard),`${name}:${a} changed, confirm ${guard}`);return section};
}
const shell=source('shell','layouts/ProjectLayout');
const head=source('head','views/project-workbench/WorkbenchRightPanel');
const modeToolbar=source('modeToolbar','views/ontology-modeling/components/OntologyModelingToolbar');
const graphTabsStyle=originals.modeToolbar.descriptor.styles.map(x=>x.content).join('\n').match(/\.tb-view-tabs\s*\{[\s\S]*?\.tb-view-tab\.active\s*\{[^}]*\}/)?.[0]||'';
assert(graphTabsStyle.includes('tb-view-tab')&&graphTabsStyle.includes('background: #fff'),'Original ontology mode tabs styles were not found');
const view=source('view','components/ai/ChatView');
const canvas=source('canvas','views/project-workbench/WorkbenchOntologyGraph');
const detail=source('detail','views/project-workbench/WorkbenchResourceDetailPanel');
const inspector=source('inspector','views/project-workbench/WorkbenchInspectorPanel');
const styles = name => originals[name].descriptor.styles.map(x=>`<style${x.scoped?' scoped':''}>${x.content}</style>`).join('\n');
const moduleId=root+'Modeling155.vue';
const manual=source('manual','views/project-workbench/manual-canvas/ManualCanvasPage');
const layout=`<script setup>
import ProjectionCanvas from '@/views/project-workbench/manual-canvas/ProjectionCanvas.vue'
import MultiMappingCanvas from '@/views/project-workbench/manual-canvas/MultiMappingCanvas.vue'
import AModal from 'ant-design-vue/es/modal'
import AInput from 'ant-design-vue/es/input'
import ASelect from 'ant-design-vue/es/select'
import AButton from 'ant-design-vue/es/button'
import {createModelEditor, modelSnapshot, resourceList, mentions, manualProjection} from './model-editor.mjs'
import {rulesFromDefinitions} from '@/views/project-workbench/manual-canvas/canvasRules.js'
import {computed,ref,reactive,watch,nextTick,onBeforeUnmount} from 'vue'
import {inject} from 'vue'
import {useMember,useMemberParam,useMemberOutput} from '@ontomato/sdk/panel'
import {t as $t} from '@/i18n'
import {CopyOutlined,CloseOutlined,FullscreenOutlined,FullscreenExitOutlined} from '@ant-design/icons-vue'
import ATooltip from 'ant-design-vue/es/tooltip'
import PanelToggleIcon from '@/components/app-shell/PanelToggleIcon.vue'
import WorkbenchWindowHost from '@/components/workbench/WorkbenchWindowHost.vue'
import ChatComposer from '@/components/ai/ChatComposer.vue'
import ChatMessage from '@/components/ai/ChatMessage.vue'
import WorkbenchRelationGraph from '@/views/project-workbench/WorkbenchRelationGraph.vue'
import WorkbenchProcessGraph from '@/views/project-workbench/WorkbenchProcessGraph.vue'
import OntologyModelTree from '@/views/project-workbench/components/OntologyModelTree.vue'
import WorkbenchModelingReportModal from '@/views/project-workbench/WorkbenchModelingReportModal.vue'
import {buildWorkbenchModelingReportPanelData} from '@/views/project-workbench/workbenchModelingReportBuilder.js'
import {zeroSampleRelationshipKeys,relationshipSampleMatchedCount,relationshipValidationKeys} from '@/views/project-workbench/workbenchRelationshipDiagnostics.js'
import {graphSubset,ontologyTree} from './graph-data.mjs'
import WorkbenchDomainRail from '@/views/project-workbench/components/WorkbenchDomainRail.vue'
import OntologyModelingToolbar from '@/views/ontology-modeling/components/OntologyModelingToolbar.vue'
import WorkbenchSourceDataPreviewDrawer from '@/views/project-workbench/WorkbenchSourceDataPreviewDrawer.vue'
import {graphSnapshot} from './graph-data.mjs'
import {conversation, visibleRefs, sessionRow} from './modeling-session.mjs'
import {provide} from 'vue'
const member=useMember()
const archiveTarget=useMemberParam('archiveTarget')
const bridge=inject('gewu.modeling.ops.v1',null)
function requireBridge(){if(!bridge)throw new Error('请从格物本体建模面板打开会话');return bridge}
const host={refreshObjects:()=>requireBridge().refresh(),instance:{
  memberPathOf:key=>key===member.key?[{slot:key}]:[],
  operationIdOf:(key,name)=>{if(key!==member.key||!Object.hasOwn(member.projection.operations||{},name))throw new Error('操作未声明');return name},
  writeOperation:(name,{call})=>requireBridge().run(name,call)
}}
const agent=useMemberParam('agentTarget'), session=useMemberParam('sessionTarget')
const nodes=member.data.use('nodes'), edges=member.data.use('edges'), candidates=member.data.use('candidates')
const attributes=member.data.use('attributes')
const graph=computed(()=>modelSnapshot(nodes.value,edges.value,attributes.value))
const selected=ref(null), resources=computed(()=>resourceList(graph.value))
const graphRef=ref(null),manualOpen=ref(false),mentionKey=ref(''),graphSavedPositions=ref({})
const manualTables=ref([]),manualRules=ref([]),manualLoadError=ref(''),manualMappingError=ref(''),manualMode=ref('proj'),manualSourceSearch=ref(''),manualSelectedTableKey=ref(''),manualFocusClass=ref(''),manualExpandedKey=ref(''),manualProjectId=ref(0),manualOntologyId=ref(0),manualSamplesOpen=ref(false),manualSampleTable=ref(null),manualCollapsedSources=ref(new Set()),manualExpandedSourceTables=ref(new Set()),manualCollapsedDomains=ref(new Set()),manualExpandedObjects=ref(new Set())
const projectionModel=computed(()=>manualProjection(graph.value,manualTables.value,manualRules.value))
const manualSelectedTable=computed(()=>manualTables.value.find(table=>table.key===manualSelectedTableKey.value)||null)
const manualProjectionFields=computed(()=>manualSelectedTable.value?.fields.map(field=>({...field,status:'un',target:''}))||[])
const manualVisibleTables=computed(()=>manualTables.value.filter(table=>!manualSourceSearch.value||[table.tableName,table.tableAlias,table.datasourceName,...table.fields.map(field=>field.name),...table.fields.map(field=>field.alias)].some(value=>String(value||'').toLowerCase().includes(manualSourceSearch.value.toLowerCase()))))
const manualSourceGroups=computed(()=>{const groups=new Map();for(const table of manualVisibleTables.value){const key=table.datasourceId;if(!groups.has(key))groups.set(key,{key,name:table.datasourceName||'数据源',tables:[],fieldCount:0});const group=groups.get(key);group.tables.push(table);group.fieldCount+=table.fields.length}return [...groups.values()]})
const manualDomainGroups=computed(()=>{const groups=new Map();for(const c of graph.value.classes){const key=c.domain||'__unassigned__';if(!groups.has(key))groups.set(key,{key,name:graph.value.domains.find(d=>d.id===key)?.name|| (key==='__unassigned__'?'未分组':key),color:graph.value.domains.find(d=>d.id===key)?.color||'#64748b',objects:[]});groups.get(key).objects.push(c)}return [...groups.values()]})
const manualLineageClasses=computed(()=>graph.value.classes.map(c=>({className:c.class_name,alias:c.class_alias,domain:c.domain,color:domainColor(c.domain),attributes:(c.attributes||[]).map(a=>({...a,key:a.key,name:a.name,alias:a.alias,type:a.type,isPrimaryKey:a.isKey}))})))
function normalizeManualTables(payload){const sources=payload?.sources||payload?.data?.sources||[];return sources.flatMap(source=>(source.tables||[]).map(table=>{const tableName=String(table.table_name||table.tableName||table.name||'').trim();if(!tableName)return null;const datasourceId=String(source.id);const fields=(table.columns||table.fields||[]).map((field,index)=>{const name=String(field.name||field.field_name||field.column_name||'').trim();if(!name)return null;return {key:datasourceId+"::"+tableName+"::"+name,name,alias:String(field.display_name||field.semantic_name||field.comment||field.alias||name),type:String(field.type||field.data_type||field.column_type||''),isPrimaryKey:Boolean(field.primary_key||field.is_primary_key),index}}).filter(Boolean);return {key:datasourceId+"::"+tableName,tableName,tableAlias:String(table.table_comment||table.comment||''),datasourceId,datasourceName:String(source.name||''),schemaName:String(table.schema_name||source.config?.schema||'public'),fields}}).filter(Boolean))}
async function openManualCanvas(){
 manualOpen.value=true;manualMode.value='proj';manualLoadError.value='';manualMappingError.value='';manualRules.value=[]
 let payload
 try{payload=await requireBridge().readDataSources();manualProjectId.value=Number(payload?.projectId||0);manualOntologyId.value=Number(payload?.ontologyId||0);manualTables.value=normalizeManualTables(payload);if(!manualSelectedTableKey.value||!manualTables.value.some(t=>t.key===manualSelectedTableKey.value))manualSelectedTableKey.value=manualTables.value[0]?.key||''}
 catch(error){manualLoadError.value=error?.message||'数据源读取失败';manualTables.value=[];return}
 try{if(!payload?.ontologyId)throw Error('当前项目未找到本体模型');const result=await requireBridge().readMappings(payload.ontologyId);manualRules.value=rulesFromDefinitions(result?.mapping_definitions||result?.data?.mapping_definitions||[])}
 catch(error){manualMappingError.value=error?.message||'本体映射读取失败';manualRules.value=[]}
}
function selectManualTable(key){manualSelectedTableKey.value=String(key||'');if(manualMode.value==='lineage')manualFocusClass.value=''}
function toggleManualSource(key){const next=new Set(manualCollapsedSources.value);next.has(key)?next.delete(key):next.add(key);manualCollapsedSources.value=next}
function toggleManualSourceTable(key){selectManualTable(key);const next=new Set(manualExpandedSourceTables.value);next.has(key)?next.delete(key):next.add(key);manualExpandedSourceTables.value=next}
function toggleManualDomain(key){const next=new Set(manualCollapsedDomains.value);next.has(key)?next.delete(key):next.add(key);manualCollapsedDomains.value=next}
function toggleManualObject(key){selectManualObject(key);const next=new Set(manualExpandedObjects.value);next.has(key)?next.delete(key):next.add(key);manualExpandedObjects.value=next}
function selectManualObject(className){manualFocusClass.value=String(className||'');choose('node',className)}
function manualReadOnlyNotice(){notice.value='当前没有可验证的字段映射记录；本次拖放仅定位表和对象，不会伪造连线或提交映射。'}
function manualExpandTable(payload){manualExpandedKey.value=String(payload?.tableKey||'');if(manualExpandedKey.value)selectManualTable(manualExpandedKey.value)}
function manualDrill(payload){if(payload?.type==='table'){selectManualTable(payload.key);manualMode.value='lineage';return}if(payload?.type==='object'){manualFocusClass.value=String(payload.key||'');choose('node',payload.key);manualMode.value='lineage'}}
function manualMap(payload){selectManualTable(payload?.tableKey);selectManualObject(payload?.className);manualReadOnlyNotice()}
function manualCreateFromTable(payload){const table=manualTables.value.find(row=>row.key===payload?.tableKey);if(!table)return;selectManualTable(table.key);void openEditor('node',{className:table.tableName})}
function manualMapField(payload){selectManualTable(payload?.tableKey);selectManualObject(payload?.className);manualReadOnlyNotice()}
function openManualSamples(key){const table=manualTables.value.find(row=>row.key===key);if(!table)return;selectManualTable(key);manualSampleTable.value=table;manualSamplesOpen.value=true}
const targets={node:useMemberParam('nodeTarget'),attr:useMemberParam('attrTarget'),edge:useMemberParam('edgeTarget')}
const current=computed(()=>resources.value.find(x=>x.key===selected.value))
watch(graph,g=>{if(g.blocked&&g.message?.includes('权限')||!g.blocked&&!current.value)selected.value=null})
async function locate(item){
 if(!item||!resources.value.some(x=>x.key===item.key))return
 graphViewMode.value='semantic';detailKey.value='';objectMenu.value=null
 if(item.focus?!visibleGraph.value.classes.some(c=>c.class_name===item.focus):!visibleGraph.value.relationships.some(e=>e.relationship_key===item.id))relationDomainFilter.value=''
 shellLayout.rightVisible=true;selected.value=item.key;await nextTick()
 if(item.focus)graphRef.value?.navigateToNode(item.focus);else graphRef.value?.navigateToRelation(item.id)
}
function addMention(item){mentionKey.value=item.key;void locate(item)}
function removeMention(key){if(current.value&&mentionKey.value===current.value.key&&current.value.type+':'+current.value.id===key){selected.value=null;mentionKey.value=''}}
for(const [name,kind] of [['selectedNode','platform:ObjectType'],['selectedEdge','platform:Relationship']]){
  useMemberOutput(name,()=>current.value?.ref.className===kind ? current.value.ref : null)
}
function choose(kind,key){selected.value=key?kind+':'+key:null}
function domainName(id){return graph.value.domains.find(d=>d.id===id)?.name||id}
function domainColor(id){return graph.value.domains.find(d=>d.id===id)?.color||WorkbenchRelationGraph.props.getDomainColor.default(id)}
host.upload=(key,file)=>requireBridge().upload(key,file)
const {input,items,notice,loading,busy,send,stop,title,id,question,clear,refreshHistory,uploads,addFiles,removeUpload,archive,download}=conversation({member,host,agent,session,candidates,resources,current})
provide('gewu.files.download',download)
const scrollRef=ref(null),surface='side-panel',primaryConversation=true,compactAi=false,aiPanelPosition='right',aiCollapsed=false
const activeConversationTitle=title,editingTitle=false,hasPersistedConversationId=computed(()=>!!id.value)
const copyConversationIdTooltip=computed(()=>id.value?'复制会话 ID':'发送后可复制会话 ID')
async function copyConversationId(){if(!id.value)return;try{await navigator.clipboard.writeText(id.value);notice.value='会话 ID 已复制'}catch{notice.value='当前环境无法写入剪贴板'}}
watch([items,notice],async()=>{await nextTick();const el=scrollRef.value;if(el)el.scrollTop=el.scrollHeight})
// Retain the original navigation order, row markup, icon map and scoped styles.
import {ApartmentOutlined,DatabaseOutlined,ReadOutlined,BarChartOutlined,ToolOutlined,CloudSyncOutlined,ClockCircleOutlined,FolderOutlined,AppstoreOutlined,PlusOutlined} from '@ant-design/icons-vue'
import {buildProjectModuleNavItems} from '@/utils/projectWorkspaceNavigation'
const t=$t
${shell(730,740,'WORKBENCH_MODULE_MENU')}
${shell(883,896,'SHELL_MENU_ICONS')}
const navItems=computed(()=>buildProjectModuleNavItems())
${shell(904,917,'shellMenuItems')}
${shell(935,939,'formatShellMenuCount')}
const shellRollback=null
const shellMenuAnchor=item=>item.key
const railShortLabel=item=>Array.from(item.label).slice(0,2).join('')
const isConnected=item=>['ontology.model','ontology.data'].includes(item.panelKey)
const shellMenuCount=item=>isConnected(item)?'':t('待接入')
const rightMaximized=ref(false),shellLayout=reactive({leftWidth:210,leftVisible:true,rightVisible:true,openPanels:['ontology.model'],rightWidth:650,centerWidth:940})
const selectedKey=computed(()=>shellLayout.rightVisible?(rightActivePanel.value==='ontology.data'?'workbench-data':'workbench-ontology'):null)
const showFullRail=computed(()=>shellLayout.leftVisible)
const SHELL_LEFT_COLLAPSED=60
${shell(382,387,'shellLeftStyle').replaceAll('shellLayout.value','shellLayout')}
const rightActivePanel=ref('ontology.model'),fusionSinglePanel=false,SHELL_RIGHT_MIN=320
const resolveShellCenterStyle=s=>({flex:'1 1 auto','--shell-chat-content-width':s.centerWidth+'px'})
const layoutStore={toggleLeft(){shellLayout.leftVisible=!shellLayout.leftVisible},toggleRight(){rightMaximized.value=false;shellLayout.rightVisible=!shellLayout.rightVisible},toggleRightMaximized(){rightMaximized.value=!rightMaximized.value}}
function handleNavClick(item){
 if(!isConnected(item))return
 rightMaximized.value=false
 shellLayout.rightVisible=true
}
function handleClosePanel(){if(shellLayout.rightVisible)layoutStore.toggleRight()}
async function handleRefreshPanel(){try{await host.refreshObjects();await refreshHistory()}catch(e){notice.value=e.message}}
const handleCloseAllPanels=handleClosePanel
const stage=ref(null),availableWidth=ref(0),stageHeight=ref(null)
const railWidth=computed(()=>showFullRail.value?shellLayout.leftWidth:SHELL_LEFT_COLLAPSED)
const workWidth=computed(()=>Math.max(0,availableWidth.value-railWidth.value-12))
const effectiveRight=computed(()=>Math.min(shellLayout.rightWidth, Math.max(workWidth.value/2,workWidth.value-340)))
import {onMounted} from 'vue'
let observer,release=()=>{}
function measure(){
 const el=stage.value
 if(!el)return
 availableWidth.value=el.clientWidth
 const top=el.getBoundingClientRect().top
 const parent=el.parentElement
 // Full-page hosts may have auto height; embedded previews retain their own bounds.
 const viewport=Math.max(0,window.innerHeight-Math.max(0,top)-10)
 stageHeight.value=top<80?viewport:Math.min(viewport,Math.max(420,parent?.clientHeight||0))
}
onMounted(()=>{
 measure()
 if(typeof ResizeObserver!=='undefined'){
  observer=new ResizeObserver(measure);observer.observe(stage.value)
 }
 window.addEventListener('resize',measure)
})
function startShellResize(kind,event){
 if(event.button!==0)return
 release();event.preventDefault()
 const {clientX}=event,{leftWidth,centerWidth}=shellLayout
 const rightWidth=effectiveRight.value
 const move=e=>{
  const dx=e.clientX-clientX
  if(kind==='left'){
   if(showFullRail.value)shellLayout.leftWidth=Math.max(160,Math.min(360,availableWidth.value*.32,leftWidth+dx))
   return
  }
  const available=workWidth.value
  shellLayout.centerWidth=Math.max(260,Math.min(available,centerWidth+dx))
  if(shellLayout.rightVisible)shellLayout.rightWidth=Math.min(Math.max(available/2,available-340),Math.max(Math.min(SHELL_RIGHT_MIN,available/2),rightWidth-dx))
 }
 release=()=>{window.removeEventListener('mousemove',move);window.removeEventListener('mouseup',release);window.removeEventListener('blur',release)}
 window.addEventListener('mousemove',move);window.addEventListener('mouseup',release);window.addEventListener('blur',release)
}
onBeforeUnmount(()=>{release();observer?.disconnect();window.removeEventListener('resize',measure)})
${shell(388,401,'shellRightStyle').replaceAll('shellLayout.value','shellLayout').replace('shellLayout.rightWidth','effectiveRight.value')}
const activeGraphView='relation',graphViewMode=ref('semantic'),relationDomainFilter=ref('')
const refs=computed(()=>mentions(input.value,resources.value))
const {form,saving,opening,error:formError,open:openEditor,save:saveEditor,attrs,options,change,label}=createModelEditor({graph,member,host,targets,focus:locate,notice,refresh:()=>host.refreshObjects()})
const activeObject=computed(()=>graph.value.classes.find(c=>c.class_name===current.value?.focus))
const commands=[${manual(1594,1595,'relation.create')}
 {id:'attr.create',label:'新建属性',kinds:['object']},
 {id:'edit',label:'编辑',kinds:['object','relation']},
 {id:'reference',label:'引用到会话',kinds:['object','relation']}]
function command({id:cmd,target}){
 const item=resources.value.find(x=>x.key===(target.kind==='object'?'node:'+target.className:'edge:'+target.key))
 if(item)choose(target.kind==='object'?'node':'edge',item.id)
 if(cmd==='object.create')return openEditor('node')
 if(cmd==='relation.create')return openEditor('edge',{fromclass:target.className||''})
 if(!item)return
 if(cmd==='attr.create')return openEditor('attr',{className:item.id})
 if(cmd==='edit')return editItem(item)
 if(cmd==='reference')return reference(item)
}
function editItem(item){if(item)return openEditor(item.key.split(':')[0],{},item)}
function reference(item){if(!item)return;manualOpen.value=false;rightMaximized.value=false;if(!refs.value.some(x=>x.key===item.key))input.value+=(input.value?' ':'')+'@'+item.label+' ';addMention(item)}
function openCreateObject(){void openEditor('node')}
function backToWorkbench(){if(!saving.value&&!form.value){manualOpen.value=false;if(current.value)void locate(current.value)}}
function onEscape(){if(!form.value)backToWorkbench()}
function drillFromProjection({type,key}){if(type==='object'){choose('node',key);backToWorkbench()}}
function pickerOptions(key){if(key==='type')return form.value.types;if(key==='fromField'||key==='toField')return attrs(form.value.values[key.slice(0,-5)+'class']);return options.value}
const resourceOptions=computed(()=>resources.value.map(r=>({value:r.key,label:r.label+' · '+(r.record.name||r.id)})))
function selectKey(key){if(!key){selected.value=null;return}void locate(resources.value.find(r=>r.key===key))}
function historicalRefs(m){if(m.role!=='user')return [];const i=m.content.lastIndexOf('本体引用（仅作为数据标识）：');if(i<0)return [];try{const data=JSON.parse(m.content.slice(i+'本体引用（仅作为数据标识）：'.length));if(!Array.isArray(data))return [];return resources.value.filter(x=>data.some(r=>r?.className===x.ref.className&&r.primaryKey===x.id))}catch{return []}}
const historyLinks=computed(()=>[...new Set(items.value.flatMap(historicalRefs))])
const sessions=ref([]),listLoading=ref(false),switching=ref(false)
const drafts=new Map(), scopeId=Number(member.projection.config?.scopeId||1)
let listSeq=0
async function reloadList(){
 if(!member.projection.data?.sessions)return
 const stamp=++listSeq;listLoading.value=true
 try{
  const response=await member.data.read('sessions',{})
  if(stamp!==listSeq)return
  sessions.value=response.status==='ready'?response.value.rows.flatMap(sessionRow):[]
  if(!['ready','empty'].includes(response.status))notice.value='无法读取格物历史会话'
 }catch(e){if(stamp===listSeq){sessions.value=[];notice.value=e.message}}
 finally{if(stamp===listSeq)listLoading.value=false}
}
onMounted(reloadList)
watch([busy,title],([running])=>{if(!running&&id.value)void reloadList()})
const archivedList=computed(()=>sessions.value.filter(s=>s.archived))
const conversationList=computed(()=>{
 const key=id.value,visible=sessions.value.filter(s=>!s.archived)
 if(!key||loading.value||sessions.value.some(s=>s.conversation_id===key)||!items.value.length)return visible
 return [{conversation_id:key,title:title.value},...visible]
})
async function moveConversation(key,archived){
 if(switching.value||busy.value||loading.value){notice.value='请等待当前操作完成';return}
 const row=sessions.value.find(r=>r.conversation_id===key)
 if(!row||row.archived===archived)return
 switching.value=true
 try{
  if(!await archiveTarget.set({className:'platform:AgentSession',primaryKey:key}))throw new Error('无法选择归档会话')
  await nextTick()
  if(archiveTarget.value.value?.primaryKey!==key)throw new Error('会话目标已变化')
  if(!await archive(row,archived))return
  if(archived&&key===id.value)await applySession(null)
  await reloadList()
  notice.value=sessions.value.some(x=>x.conversation_id===key&&x.archived===archived)?(archived?'已归档，可从左下角恢复':'会话已恢复'):'未确认归档状态，请刷新列表'
 }catch(e){notice.value=e.message;await reloadList()}
 finally{switching.value=false}
}
async function changeSession(key){
 if(switching.value||busy.value||loading.value){notice.value='请等待当前会话完成或停止后切换';return}
 if(key&&!conversationList.value.some(row=>row.conversation_id===key))return
 switching.value=true
 try{await applySession(key)}catch(e){notice.value=e.message}finally{switching.value=false}
}
async function applySession(key){
 const prev=id.value
 if(key===prev){if(!key){input.value='';notice.value='';selected.value=null;uploads.value=[]}return}
 drafts.set(prev,{text:input.value,selected:selected.value,files:uploads.value})
 if(!await session.set(key?{className:'platform:AgentSession',primaryKey:key}:null))throw new Error('无法切换会话')
 await nextTick();if(id.value!==key)return
 const draft=drafts.get(key);input.value=draft?.text||'';uploads.value=draft?.files||[];selected.value=draft?.selected||null;drafts.delete(key);notice.value=''
}
const turns=computed(()=>{
 const result=[]
 for(const m of items.value){
  if(m.role==='user'||!result.length)result.push({id:m.id,sections:[{kind:'user',items:[]},{kind:'output',items:[]}]})
  const user=m.role==='user'
  result.at(-1).sections[user?0:1].items.push({...m,blockKind:user?'user_message':'assistant_message',status:'completed',summary:m.content})
 }
 return result
})
async function handleGraphRelayout(){
 const view=graphRef.value
 try{const ok=await view?.relayout?.();if(view===graphRef.value)notice.value=ok?'关系图已重新计算布局，尚未保存。':'当前图谱未就绪，无法重新布局。'}catch{notice.value='重新布局失败，请重试。'}
}
function toggleRelationDomain(key){relationDomainFilter.value=String(relationDomainFilter.value)===String(key)?'':String(key)}
const domainFrames=ref(true)
// Browser tab preference only: never persist model names, graph payloads or credentials.
const layoutScope=computed(()=>{
 const g=visibleGraph.value
 if(!g?.classes.length||g.blocked)return ''
 const shape=JSON.stringify([relationDomainFilter.value,domainFrames.value,g.classes.map(c=>[c.class_name,c.domain]).sort(),g.relationships.map(r=>[r.relationship_key,r.from_class,r.to_class]).sort()])
 let stamp=2166136261
 for(let i=0;i<shape.length;i++)stamp=Math.imul(stamp^shape.charCodeAt(i),16777619)
 return 'gewu:relation-layout:v2:'+stamp.toString(36)
})
function layoutIds(){return visibleGraph.value.classes.map(c=>c.class_name).sort()}
function toLayoutMap(coords){
 const ids=layoutIds();if(!Array.isArray(coords)||coords.length!==ids.length||!ids.length||!coords.every(p=>Number.isFinite(p?.x)&&Number.isFinite(p?.y)))return null
 return Object.fromEntries(ids.map((id,i)=>[id,{x:coords[i].x,y:coords[i].y}]))
}
function loadGraphLayout(key){
 graphSavedPositions.value={};if(!key)return
 try{graphSavedPositions.value=toLayoutMap(JSON.parse(sessionStorage.getItem(key)||'null'))||{}}catch{}
}
function handleGraphSaveLayout(payload){
 const key=layoutScope.value,byId=new Map((payload?.nodes||[]).map(n=>[n.id,n]))
 const coords=layoutIds().map(id=>({x:byId.get(id)?.x,y:byId.get(id)?.y})),positions=toLayoutMap(coords)
 if(!key||!positions||payload.domain_frames!==domainFrames.value){notice.value='节点或分域模式已变化，未保存布局。';return}
 try{const data=JSON.stringify(coords);sessionStorage.setItem(key,data);if(sessionStorage.getItem(key)!==data)throw Error('readback');graphSavedPositions.value=positions;notice.value='已保存当前标签页的节点位置，刷新可恢复；未修改共享模型。'}catch{notice.value='当前标签页无法保存布局，请检查存储设置。'}
}
function openGraphDataPreview(){const cls=graph.value.classes.find(item=>item.class_name===current.value?.focus);const sourceRef=String(cls?.sourceTable??cls?.source_table??cls?.tableName??'').trim();const matches=sourceRef?manualTables.value.filter(table=>table.tableName===sourceRef||table.key===sourceRef):[];if(matches.length!==1){notice.value='当前所选对象没有唯一、已确认的来源表映射；为避免展示无关数据，未打开预览。';return}manualSampleTable.value=matches[0];manualSamplesOpen.value=true}
const visibleGraph=computed(()=>graphSubset(graph.value,relationDomainFilter.value))
watch(layoutScope,loadGraphLayout,{immediate:true})
const objectMenu=ref(null),objectMenuRef=ref(null),detailKey=ref(''),inspectorScrollBodyRef=ref(null)
${canvas(1080,1099,'runRelationObjectAction')}
${inspector(938,956,'toggleInfoChips')}
const detailObject=computed(()=>visibleGraph.value.classes.find(c=>c.class_name===detailKey.value))
const safeSections=computed(()=>{
 const c=detailObject.value;if(!c)return []
 const info=(title,items)=>({title,type:'info',items})
 const related=graph.value.relationships.filter(r=>r.from_class===c.class_name||r.to_class===c.class_name)
 return [info('基本信息',[{label:'对象标识',value:c.class_name},{label:'业务域',value:domainName(c.domain)||'未分组'},{label:'说明',value:c.classDesc||'—',wide:true}]),
 info('属性',!graph.value.fieldsReady?[{label:'属性信息',value:'暂不可读'}]:c.attributes.length?c.attributes.map(a=>({label:a.name,value:[a.alias!==a.name?a.alias:'',a.type,a.isKey?'主键':''].filter(Boolean).join(' · ')||'—'})):[{label:'当前可见属性',value:'无'}]),
 info('关系',related.length?related.map(r=>({label:r.relationship_key,value:r.from_class+' → '+r.edge_alias+' → '+r.to_class,wide:true})):[{label:'当前可见关系',value:'无'}])]
})
function openRelationObjectDetail(node){const key=node?.class_name||node?.className;if(!key||!visibleGraph.value.classes.some(c=>c.class_name===key))return;objectMenu.value=null;choose('node',key);detailKey.value=key}
function openEditObject(node){const row=resources.value.find(r=>r.key==='node:'+node.class_name);if(row&&graph.value.fieldsReady)void openEditor('node',{},row)}
function toggleGraphItem(kind,key){objectMenu.value=null;detailKey.value='';choose(kind,selected.value===kind+':'+key?null:key)}
function dismissGraphMenu(e){if(e.type==='keydown'){if(e.key!=='Escape')return;if(!objectMenu.value)detailKey.value=''}else if(objectMenuRef.value?.contains(e.target))return;objectMenu.value=null}
onMounted(()=>{document.addEventListener('pointerdown',dismissGraphMenu,true);document.addEventListener('keydown',dismissGraphMenu)})
onBeforeUnmount(()=>{document.removeEventListener('pointerdown',dismissGraphMenu,true);document.removeEventListener('keydown',dismissGraphMenu)})
watch([visibleGraph,graphViewMode,rightActivePanel,()=>shellLayout.rightVisible],()=>{objectMenu.value=null;detailKey.value=''})
watch(detailKey,()=>{expandedInfoChips.value=new Set()})
const graphQuery=ref(''),treeExpanded=ref([]),reportOpen=ref(false),highlightZero=ref(false)
const graphTree=computed(()=>ontologyTree(manualDomainGroups.value,graphQuery.value))
watch([graphTree,graphQuery],([tree,q])=>{
 const keys=tree.flatMap(d=>[d.key,...d.children.map(c=>c.key)])
 treeExpanded.value=q.trim()?keys:tree.map(d=>d.key)
},{immediate:true})
watch(manualDomainGroups,groups=>{if(!groups.some(d=>d.key===relationDomainFilter.value))relationDomainFilter.value=''})
function expandTree({domain,keys}){
 const scoped=new Set([domain.key,...domain.children.map(c=>c.key)])
 treeExpanded.value=[...treeExpanded.value.filter(k=>!scoped.has(k)),...keys.filter(k=>scoped.has(k))]
}
function selectTree([key]){
 if(!key){selected.value=null;return}
 if(key.startsWith('domain:')){relationDomainFilter.value=key.slice(7);return}
 void locate(resources.value.find(r=>r.key===key))
}
const zeroIds=computed(()=>[...zeroSampleRelationshipKeys(visibleGraph.value.relationships)])
watch(zeroIds,ids=>{if(!ids.length)highlightZero.value=false})
function handleGraphDiagnostics(){
 const rows=visibleGraph.value.relationships, eligible=new Set(relationshipValidationKeys(rows))
 const measured=rows.filter(r=>eligible.has(r.relationship_key)&&relationshipSampleMatchedCount(r)!=null).length
 highlightZero.value=zeroIds.value.length>0&&!highlightZero.value
 notice.value=!measured?'当前可见关系没有可用的样本试连证据，无法判断是否为 0。':
  '有试连证据 '+measured+' 条，匹配为 0 的关系 '+zeroIds.value.length+' 条，未评估 '+(eligible.size-measured)+' 条。'+(zeroIds.value.length?(highlightZero.value?'已高亮。':'已关闭高亮。'):'')
}
const reportData=computed(()=>{
 const g=graph.value
 if(g.blocked||!g.fieldsReady||!g.classes.length)return null
 const attributes=g.classes.flatMap(c=>c.attributes)
 const report=buildWorkbenchModelingReportPanelData({ontologyClasses:g.classes,ontologyAttributes:attributes,ontologyRelationships:g.relationships})
 report.summary='当前授权范围：'+g.classes.length+' 个对象、'+attributes.length+' 个属性、'+g.relationships.length+' 条关系。仅为实时结构概览；未读取来源覆盖、正式评分和发布检查。'
 // Builder fallbacks are suggestions, not verified governance tasks or question counts.
 report.overviewActions=[];report.nextActions=[]
 for(const dimension of report.healthDimensions){if(dimension.key==='question_support')dimension.detail='尚未读取业务问题验证结果'}
 report.metrics[1].hint='来源映射未读取'
 report.metrics[5]={...report.metrics[5],value:'—',hint:'未读取'}
 return report
})
watch(reportData,data=>{if(!data)reportOpen.value=false})
function openModelReport(){if(!reportData.value){notice.value=graph.value.message||'属性信息不可用，暂不能生成概览。';return}reportOpen.value=true}
function handleModelReportAction(){notice.value='当前面板仅展示实时本体结构概览；正式本体建模报告尚未接入。本次操作没有生成报告或评分。'}
function manualAction(action){
 rightMaximized.value=false;shellLayout.rightVisible=true
 if(action==='manual-modeling-canvas'){void openManualCanvas();return}notice.value='按数据源铺本体尚未接入。'
}
async function changeGraphView(mode){if(mode!=='process'){graphViewMode.value=mode;return}if(manualProjectId.value&&manualOntologyId.value){graphViewMode.value=mode;return}try{const scope=await requireBridge().readDataSources();const projectId=Number(scope?.projectId||scope?.data?.projectId||0),ontologyId=Number(scope?.ontologyId||scope?.data?.ontologyId||0);if(!projectId||!ontologyId)throw Error('当前项目未返回有效的项目/本体标识');manualProjectId.value=projectId;manualOntologyId.value=ontologyId;graphViewMode.value=mode}catch(error){notice.value='无法读取当前项目和本体范围，未打开业务流程视图：'+(error?.message||'读取失败')}}
function submitChat(text){if(busy.value||loading.value||switching.value){notice.value='请稍后再发送，草稿已保留';return}input.value=text;void send()}
</script>
<template>
${shell(2191,2191,'project-layout').replace('class=', 'ref="stage" :style="{height:stageHeight==null?\'100%\':stageHeight+\'px\',minHeight:0}" class=')}
${shell(2194,2206,'fusion-rail-title').replace('<h1 ', '<h1 v-show="showFullRail" ')}
${shell(2477,2531,'shell-menu-item-icon').replace("'is-disabled': projectless","'is-disabled': !isConnected(item)").replace(':title="showFullRail ? \'\' : item.label"',':title="!isConnected(item) ? item.label + \' · 待接入\' : showFullRail ? \'\' : item.label"').replace('class="shell-menu-item"','class="shell-menu-item" :disabled="!isConnected(item)" :aria-current="selectedKey === item.key ? \'page\' : undefined"')}
</div></nav>
<ProjectConversationRail :collapsed="!showFullRail" :conversations="conversationList" :archived-conversations="archivedList" :active-id="id" :loading="listLoading" @archive="moveConversation($event,true)" @restore="moveConversation($event,false)" @create="changeSession(null)" @select="changeSession" />
${shell(2968,2975,'shell-resizer')}
${shell(2979,2983,'shell-center')}
${head(2,12,'ai-shell')}
${head(32,42,'ai-title-primary')}
${head(56,56,'activeConversationTitle').replace(' v-else','')}
${head(72,89,'copyConversationId')}
${head(90,90,'ai-head-actions')}
<button v-if="id" type="button" class="panel-icon-btn" aria-label="新会话" title="新会话" :disabled="busy||loading" @click="changeSession(null)"><PlusOutlined /></button>
${shell(3007,3020,'PanelToggleIcon')}
${head(94,97,'</header>')}
${head(187,189,'ai-chat-body')}
<ChatView :key="id||'draft'" v-model:draft="input" :turns="turns" :sending="busy" :history-loading="loading" :conversation-id="id||''" :project-id="scopeId" :visible-count="graph.classes?.length||0" :context-refs="refs" :mention-resource-suggestions="resources" empty-variant="modeling" surface="side-panel" :surface-active="!rightMaximized" :execution-chain-enabled="false" @modeling-action="manualAction" @auto-send="input=$event.prompt||''" @send="submitChat" @stop="stop" @queue="notice='当前回复尚未结束，输入已保留'" :upload-items="uploads" @upload-files="!switching && addFiles($event)" @remove-upload="removeUpload" @clear-uploads="removeUpload(null)">
 <template #context>
  <div v-if="question" role="status" class="chat-turn">{{question.message}}</div>
  <div v-if="notice" role="status" class="empty-hint">{{notice}}</div>
  <div v-if="current" class="composer-suggestions"><button class="next-question-chip" type="button" title="取消引用" @click="selected=null">{{current.label}} ×</button></div>
 </template>
</ChatView>
</div></div></aside></section>
${shell(3030,3035,'shell-resizer')}
${shell(3038,3052,'WorkbenchWindowHost')}
${shell(3056,3072,'toggleRightMaximized')}
${shell(3075,3079,'shell-right-route').replace(/:key="[^"]+"/,'').replace('rightShowsRoutePanel','true')}
<div class="workbench-ontology-graph" style="display:flex;flex-direction:column;min-height:0">
<OntologyModelingToolbar :model="manualOntologyId?{id:manualOntologyId}:null" :can-create-object="graph.fieldsReady" :can-edit-structure="graph.fieldsReady" :can-trigger-modeling="false" :visible="true" :view-mode="graphViewMode" workbench-mode @update:view-mode="changeGraphView" @open-modeling-report="openModelReport" @preview-data="openGraphDataPreview" />
<WorkbenchModelingReportModal v-if="reportOpen&&reportData" v-model:open="reportOpen" :report="reportData" @report-action="handleModelReportAction" />
<div class="mcv-ontology-view" style="position:relative;container-type:inline-size">
 <aside class="mcv-tree mcv-graph-resource-tree">
  <div class="mcv-tree-head"><div class="mcv-pane-title">本体模型</div><span v-if="!graph.blocked" class="mcv-tree-meta">{{visibleGraph.domains.length}} 域 · {{visibleGraph.classes.length}} 对象</span></div>
  <div class="mcv-search"><AInput v-model:value="graphQuery" allow-clear placeholder="搜索对象 / 属性" /></div>
  <div class="mcv-tree-body">
   <OntologyModelTree :domains="graphTree" :expanded-keys="treeExpanded" :selected-keys="selected?[selected]:[]" @expand="expandTree" @select="selectTree" />
   <div v-if="!graphTree.length&&!graph.message" class="empty-hint" role="status">没有匹配的对象或属性</div>
  </div>
 </aside>
 <div class="mcv-graph-content">
  <div class="mcv-graph-stage">
   <WorkbenchRelationGraph v-if="graphViewMode==='semantic'&&!graph.message" ref="graphRef" :graph-data="visibleGraph" :domains="visibleGraph.domains" :get-domain-name="domainName" :get-domain-color="domainColor" :zero-sample-relation-ids="highlightZero?zeroIds:[]" :zero-sample-relation-count="zeroIds.length" :zero-sample-relations-highlighted="highlightZero" :saved-positions="graphSavedPositions" relation-layout-mode="semantic" :initial-domain-frames="domainFrames" @domain-frames-change="domainFrames=$event" :can-edit="false" :auto-save="false" :show-commands="true" :highlighted-node-id="current?.focus||''" :highlighted-relation-id="current?.ref.className==='platform:Relationship'?current.ref.primaryKey:''" object-context-actions @node-click="toggleGraphItem('node',$event.class_name)" @node-double-click="openRelationObjectDetail" @node-contextmenu="openRelationObjectMenu" @relation-click="toggleGraphItem('edge',$event.relationship_key)" @canvas-empty-click="toggleGraphItem('node',null)" @relayout-request="handleGraphRelayout" @save-layout-request="handleGraphSaveLayout" @toggle-zero-sample-relations="handleGraphDiagnostics" />
   <WorkbenchProcessGraph v-else-if="graphViewMode==='process'&&!graph.message" :graph-data="visibleGraph" :project-id="manualProjectId" :ontology-id="manualOntologyId" :get-domain-color="domainColor" :get-domain-name="domainName" :selected-class-name="current?.focus||''" @select-node="payload=>choose('node',payload?.className||payload?.class_name||'')" @open-detail="openRelationObjectDetail" />
   <div v-else class="mcv-fatal" role="status">{{graph.message}}</div>
  </div>
  ${canvas(2205,2219,'relation-object-menu').replace("relationViewMode === 'semantic'", "graphViewMode === 'semantic'").replaceAll('v-if="canEditOntologyStructure"','v-if="graph.fieldsReady"').replace('@click="runRelationObjectAction(deleteObjectFromTree)"','disabled title="未绑定平台删除操作"')}
  <WorkbenchDomainRail v-if="graphViewMode==='semantic'&&manualDomainGroups.length" :title="'业务域'" :all-label="'全部'" :all-count="graph.classes.length" :all-active="!relationDomainFilter" :items="manualDomainGroups.map(d=>({key:d.key,label:d.name,count:d.objects.length}))" :active-key="relationDomainFilter" side="right" @select-all="relationDomainFilter=''" @select="toggleRelationDomain" />
 </div>
</div>
<template v-if="detailObject">
${detail(2,37,'resource-detail-panel').replace('resourceTypeKey',"'ontology-object'").replace('{ \'is-compact\': compact }',"{ 'is-compact': true }").replaceAll('resourceTypeLabel',"'本体对象'").replace('selectedDrawerTypeLabel',"'对象详情'").replaceAll('selectedNode.title','detailObject.class_alias').replace(" && selectedNodeType !== 'business-question'",'').replace("emit('close')","detailKey=''")}
${inspector(2,2,'right-context-body')}
${inspector(27,38,'inspector-section-head')}
</div>
${inspector(139,175,'inspector-info-list').replace('v-else-if=', 'v-if=')}
${inspector(841,843,'</div>')}
${detail(53,53,'</div>')}
${detail(117,117,'</aside>')}
</template>
</div></div></WorkbenchWindowHost></section></div></div>
<Teleport v-if="manualOpen" to="body">
${manual(3,13,'手动建模画布').replace(/<em>.*<\/em>/,'<em>格物 · 本体模型</em>')}
 <div class="mcv-stats">{{manualTables.length}} 张表 · {{manualTables.reduce((n,t)=>n+t.fields.length,0)}} 字段 → {{graph.classes.length}} 对象 · {{graph.fieldsReady?graph.classes.reduce((n,c)=>n+c.attributes.length,0):'—'}} 属性</div></div>
 <div class="mcv-head-right"><button type="button" class="mcv-btn is-primary" @click="openEditor('node')">＋ 新建对象</button><button type="button" class="mcv-btn" :disabled="!manualFocusClass&&!activeObject?.class_name" @click="openEditor('attr',{className:manualFocusClass||activeObject?.class_name})">＋ 属性</button><button type="button" class="mcv-btn" @click="openEditor('edge')">＋ 新建关系</button><button type="button" class="mcv-btn" @click="openManualCanvas">刷新</button><button type="button" class="mcv-btn" @click="manualReadOnlyNotice">映射状态</button></div></header>
 <div class="mcv-body">
  <aside class="mcv-queue">
   <div class="mcv-queue-head"><div class="mcv-pane-title">数据源</div><span class="mcv-queue-progress">{{manualVisibleTables.length}} 张表</span></div>
   <div class="mcv-search"><AInput v-model:value="manualSourceSearch" allow-clear placeholder="搜索表名 / 中文名" /></div>
   <div v-if="manualLoadError" class="mcv-queue-empty" role="alert">{{manualLoadError}}</div>
   <div v-else-if="!manualTables.length" class="mcv-queue-empty">{{graph.blocked?'':'当前数据源没有可显示的表结构'}}</div>
   <div class="mcv-queue-list">
    <section v-for="group in manualSourceGroups" :key="group.key" class="mcv-qgroup">
     <div class="mcv-qgroup-head" role="button" tabindex="0" @click="toggleManualSource(group.key)" @keydown.enter="toggleManualSource(group.key)"><span class="mcv-chevron">{{manualCollapsedSources.has(group.key)?'▸':'▾'}}</span><span class="mcv-qgroup-dot"></span><span class="mcv-tree-node-text"><strong class="mcv-qgroup-name">{{group.name}}</strong><span class="mcv-tree-node-sub">{{group.tables.length}} 表 · {{group.fieldCount}} 字段</span></span></div>
     <template v-if="!manualCollapsedSources.has(group.key)">
      <div v-for="table in group.tables" :key="table.key" class="mcv-qtable">
       <div class="mcv-queue-row" :class="{'is-active':table.key===manualSelectedTableKey}" role="button" tabindex="0" @click="toggleManualSourceTable(table.key)" @keydown.enter="toggleManualSourceTable(table.key)"><span class="mcv-chevron">{{manualExpandedSourceTables.has(table.key)?'▾':'▸'}}</span><span class="mcv-tree-node-text"><strong class="mcv-queue-name">{{table.tableAlias||table.tableName}}</strong><span class="mcv-tree-node-sub">{{table.tableName}}</span></span><span class="mcv-object-count">{{table.fields.length}}</span></div>
       <div v-if="manualExpandedSourceTables.has(table.key)" class="mcv-qfields"><div v-for="field in table.fields" :key="field.key" class="mcv-qfield" role="button" tabindex="0" @click="selectManualTable(table.key)" @keydown.enter="selectManualTable(table.key)"><i class="mcv-qfield-dot" :class="{'is-pk':field.isPrimaryKey}"></i><span class="mcv-qfield-main"><strong>{{field.alias}}</strong><span class="mcv-qfield-alias">{{field.name}} · {{field.type||'未知类型'}}</span></span></div></div>
      </div>
     </template>
    </section>
   </div>
  </aside>
  <main class="mcv-main">
   <div class="mcv-modebar"><div class="mcv-modes" role="tablist" aria-label="本体建模视图">
    <button type="button" role="tab" class="mcv-mode" :class="{'is-on':manualMode==='proj'}" :aria-selected="manualMode==='proj'" @click="manualMode='proj'">投影</button>
    <button type="button" role="tab" class="mcv-mode" :class="{'is-on':manualMode==='lineage'}" :aria-selected="manualMode==='lineage'" @click="manualMode='lineage'">血缘</button>
   </div><span class="mcv-mode-hint">{{manualMode==='proj'?'全景查看来源数据与本体对象、关系':'逐表检查字段与本体属性的已登记映射'}}</span><button type="button" class="mcv-mode-back" @click="manualReadOnlyNotice">连线说明</button></div>
   <div v-if="graph.blocked" class="mcv-fatal" role="status">{{graph.message}}</div><div v-else-if="manualMappingError && manualMode==='lineage'" class="mcv-fatal" role="alert">{{manualMappingError}} · 血缘视图不会绘制未经核验的连线</div>
   <template v-else>
    <ProjectionCanvas v-if="manualMode==='proj'" :model="projectionModel" :active-table-key="manualSelectedTableKey" :active-class-name="manualFocusClass||activeObject?.class_name||''" :expanded-key="manualExpandedKey" :fields="manualProjectionFields" :commands="commands" @command="command" @drill="manualDrill" @expand="manualExpandTable" @map="manualMap" @map-new="manualCreateFromTable" @map-new-in-domain="manualReadOnlyNotice" @move-domain="manualReadOnlyNotice" @domain-new-with-object="manualReadOnlyNotice" @map-field="manualMapField" @selection="selectKey" />
    <MultiMappingCanvas v-else :tables="manualTables" :classes="manualLineageClasses" :rules="manualRules" focus-mode="table" :focus-key="manualSelectedTableKey" @focus-table="selectManualTable" @focus-object="selectManualObject" @edit-table="selectManualTable" @open-samples="openManualSamples" @select-field="payload=>{selectManualTable(payload.table?.key);manualReadOnlyNotice()}" @select-attribute="manualReadOnlyNotice" />
   </template>
   <div v-if="manualLoadError" class="mcv-fatal" role="alert">读取数据源失败：{{manualLoadError}}</div>
  </main>
  <aside class="mcv-tree">
   <div class="mcv-tree-head"><div class="mcv-pane-title">本体模型</div><span class="mcv-tree-meta">{{graph.domains.length}} 域 · {{graph.classes.length}} 对象 · {{graph.fieldsReady?graph.classes.reduce((n,c)=>n+c.attributes.length,0):'—'}} 属性</span></div>
   <div class="mcv-tree-actions"><button type="button" class="mcv-btn is-primary" @click="openEditor('node')">＋ 新建对象</button></div>
   <div class="mcv-search"><AInput v-model:value="manualSourceSearch" allow-clear placeholder="搜索对象 / 属性" /></div>
   <div class="mcv-tree-body">
    <section v-for="domain in manualDomainGroups" :key="domain.key" class="mcv-domain">
     <div class="mcv-domain-toolbar" role="button" tabindex="0" @click="toggleManualDomain(domain.key)" @keydown.enter="toggleManualDomain(domain.key)"><div class="mcv-domain-head"><span class="mcv-chevron">{{manualCollapsedDomains.has(domain.key)?'▸':'▾'}}</span><span class="mcv-domain-dot" :style="{background:domain.color}"></span><span class="mcv-tree-node-text"><strong class="mcv-domain-name">{{domain.name}}</strong><span class="mcv-tree-node-sub">{{domain.objects.length}} 对象</span></span></div></div>
     <template v-if="!manualCollapsedDomains.has(domain.key)">
      <div v-for="object in domain.objects.filter(c=>!manualSourceSearch||[c.class_name,c.class_alias,...c.attributes.map(a=>a.name),...c.attributes.map(a=>a.alias)].some(v=>String(v||'').toLowerCase().includes(manualSourceSearch.toLowerCase())))" :key="object.class_name" class="mcv-object">
       <button type="button" class="mcv-object-row" :class="{'is-current':object.class_name===manualFocusClass||object.class_name===current?.focus}" @click="toggleManualObject(object.class_name)"><span class="mcv-chevron">{{manualExpandedObjects.has(object.class_name)?'▾':'▸'}}</span><span class="mcv-tree-node-text"><span class="mcv-object-name">{{object.class_alias||object.class_name}}</span><span class="mcv-tree-node-sub">{{object.class_name}}</span></span><span class="mcv-object-count">{{object.attributes.length}} 属性</span></button>
       <template v-if="manualExpandedObjects.has(object.class_name)"><div v-for="attribute in object.attributes" :key="attribute.key" class="mcv-tattr" role="button" tabindex="0" @click="selectManualObject(object.class_name)" @keydown.enter="selectManualObject(object.class_name)"><i class="mcv-tattr-dot" :class="{'is-un':!attribute.isKey}"></i><span class="mcv-tattr-main"><span class="mcv-tattr-name">{{attribute.alias||attribute.name}} <em v-if="attribute.isKey" class="mcv-tattr-pk">PK</em></span><span class="mcv-tattr-sub">{{attribute.name}} · {{attribute.type||'未知类型'}}</span></span></div></template>
      </div>
     </template>
    </section>
    <div v-if="!graph.classes.length" class="mcv-object-empty"><strong>当前没有可见本体对象</strong><p>平台权限和本体读取状态会在本体图谱中显示。</p></div>
   </div>
  </aside>
 </div>
</div></Teleport>
<AModal v-if="form" :open="true" :title="form.title" :confirm-loading="saving" :mask-closable="false" :closable="!saving" :cancel-button-props="{disabled:saving}" ok-text="确认采纳到正式模型" cancel-text="取消" @cancel="!saving&&(form=null)" @ok="saveEditor">
 <p v-if="form.original">{{form.original.label}} · {{form.original.id}}</p>
 <p v-for="key in form.keys" :key="key"><label>{{label[key]}}
 <ASelect v-if="['fromclass','toclass','fromField','toField'].includes(key)||key==='className'&&form.kind==='attr'||key==='type'&&form.types.length" style="width:100%" :aria-label="label[key]" show-search option-filter-prop="label" :disabled="saving" :options="pickerOptions(key)" :value="form.values[key]||undefined" @change="change(key,$event)" />
 <AInput v-else v-model:value="form.values[key]" :aria-label="label[key]" :disabled="saving" /></label></p>
 <p>确认后更新平台正式模型，不执行数据同步。</p><p v-if="formError" role="alert">{{formError}}</p>
</AModal>
<WorkbenchSourceDataPreviewDrawer v-model:open="manualSamplesOpen" :project-id="manualProjectId" :table="manualSampleTable" :tables="manualTables" />
</template>
${['shell','head','view','canvas','manual','modeToolbar','detail','inspector'].map(styles).join('\n')}\n<style>${graphTabsStyle}</style>
<style scoped>
.mcv-graph-content {container-type:inline-size}
@container (max-width: 520px){
 .mcv-graph-content :deep(.wb-domain-rail.is-right){top:auto;bottom:54px;max-height:30%;transform:none;overflow:auto}
 .mcv-ontology-view>.mcv-graph-resource-tree{flex:0 0 37%;min-width:116px;max-width:180px}
}
@container (max-width: 385px){
 .mcv-ontology-view>.mcv-graph-resource-tree{flex:0 0 122px;min-width:0;overflow:auto}
 .mcv-ontology-view>.mcv-graph-resource-tree .mcv-tree-head{flex-wrap:wrap}
 .mcv-ontology-view>.mcv-graph-content{min-width:245px}
}
.mcv-ontology-view:has(>.mcv-graph-resource-tree){overflow-x:auto}
</style>\n<style>.mcv-graph-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:8px 12px;border-bottom:1px solid #e2e8f0;background:#fff}.mcv-graph-actions>.mcv-btn{min-height:32px;padding:0 12px;border:1px solid #d9e0ea;border-radius:6px;background:#fff;color:#334155;font:inherit;font-size:13px;line-height:1.4;white-space:nowrap;cursor:pointer;transition:background .15s,border-color .15s,color .15s}.mcv-graph-actions>.mcv-btn:hover:not(:disabled){border-color:#93b4ff;background:#f5f8ff;color:#2458c6}.mcv-graph-actions>.mcv-btn:disabled{opacity:.5;cursor:not-allowed}.mcv-graph-actions>.mcv-btn.is-primary{border-color:#1677ff;background:#1677ff;color:#fff}.mcv-graph-actions>.mcv-btn.is-primary:hover:not(:disabled){border-color:#4096ff;background:#4096ff;color:#fff}.mcv-graph-resource-tree .mcv-domain-toolbar{padding:8px 10px;border-bottom:1px solid #edf0f5}.mcv-graph-resource-tree .mcv-domain-head{display:flex;align-items:center;gap:8px}.mcv-graph-resource-tree .mcv-domain-dot{width:9px;height:9px;flex:none;border-radius:50%}.mcv-graph-resource-tree .mcv-domain-name{display:block;color:#334155;font-size:13px;font-weight:600}.mcv-graph-resource-tree .mcv-object-row{display:flex;width:100%;align-items:center;gap:8px;padding:7px 12px 7px 25px;border:0;border-bottom:1px solid #f1f3f6;background:#fff;color:#334155;text-align:left;font:inherit;cursor:pointer}.mcv-graph-resource-tree .mcv-object-row:hover{background:#f5f7fb}.mcv-graph-resource-tree .mcv-object-row.is-current{background:#eff4ff;color:#1d4ed8}.mcv-graph-resource-tree .mcv-object-row .mcv-tree-node-text{flex:1;min-width:0}.mcv-graph-resource-tree .mcv-object-name{display:block;overflow:hidden;color:inherit;font-size:13px;text-overflow:ellipsis;white-space:nowrap}.mcv-graph-resource-tree .mcv-tree-node-sub{display:block;overflow:hidden;color:#94a3b8;font-size:11px;text-overflow:ellipsis;white-space:nowrap}.mcv-graph-resource-tree .mcv-object-count{flex:none;color:#94a3b8;font-size:11px}.mcv-ontology-view{display:flex;flex:1 1 auto;min-width:0;min-height:0;overflow:hidden}.mcv-graph-resource-tree{flex:0 0 250px;width:250px;border-left:0;border-right:1px solid #e2e8f0}.mcv-graph-content{position:relative;display:flex;flex:1 1 auto;flex-direction:column;min-width:0;min-height:0;overflow:hidden}.mcv-graph-tabs{display:flex;align-items:center;gap:2px;flex:none;min-height:36px;padding:3px 10px;border-bottom:1px solid #e2e8f0;background:#fff}.mcv-graph-count{margin-left:auto;color:#94a3b8;font-size:11px}.mcv-graph-stage{position:relative;display:flex;flex:1 1 auto;min-width:0;min-height:0;overflow:hidden}.mcv-graph-stage>.workbench-relation-graph,.mcv-graph-stage>.process-flow{flex:1 1 auto;min-width:0;min-height:0}.mcv-graph-stage>.wb-domain-rail{position:absolute}</style>`;
const bind={name:'original-sfc-sections',enforce:'pre',resolveId(id){if(id.replaceAll('\\','/').endsWith('/Modeling155.vue'))return moduleId},load(id){if(id===moduleId)return layout.replace("import ChatComposer from '@/components/ai/ChatComposer.vue'", "import ChatView from '@/components/ai/ChatView.vue'").replace("import ChatMessage from '@/components/ai/ChatMessage.vue'", "import ProjectConversationRail from '@/components/app-shell/ProjectConversationRail.vue'")},transform(code,id){
if(id.includes('/ChatView.vue?')&&id.includes('type=script')){
  // Some plugin-vue versions load lang.ts as a separate module. Always compile the adapted SFC.
  const adapted=bind.transform(originals.view.raw,src+'components/ai/ChatView.vue').code;
  const {descriptor}=parse(adapted,{filename:src+'components/ai/ChatView.vue'});
  const scope=code.match(/data-v-([a-f0-9]{8})/)?.[1]||'gewu-chat-view';
  const result=ui('@vue/compiler-sfc').compileScript(descriptor,{id:scope,isProd:true,inlineTemplate:true,templateOptions:{scoped:descriptor.styles.some(x=>x.scoped)}});
  assert(result.content.includes('chat-panel')&&result.content.includes('chat-scroll')&&result.content.includes('ChatComposer'),'ChatView render template is missing');
  return {code:result.content,map:null};
}
if(id===moduleId){
 code=code.replace(/function manualAction\(action\)\{[\s\S]*?\n\}/,`function manualAction(action){
  rightMaximized.value=false;shellLayout.rightVisible=true
  if(action==='manual-modeling-canvas'){manualOpen.value=true;notice.value='';return}
  if(action==='direct-mapping-modeling'){handleSelectPanel('ontology.data');sourceVisited.value=true;notice.value='请选择数据源或表，再使用「按数据源铺本体」生成候选对象、属性和关系。';return}
  notice.value='当前模型尚未绑定数据源映射。'
 }`).replace(':mention-resource-suggestions="resources"',':mention-resource-suggestions="resources" @add-context-ref="addMention" @remove-context-ref="removeMention"')
 .replace('<div v-if="current" class="composer-suggestions">',`<div v-if="historyLinks.length" class="composer-suggestions"><button v-for="r in historyLinks" :key="r.key" class="next-question-chip" type="button" title="定位历史引用" @click="locate(r)">{{r.label}}</button></div>
 <div v-if="current&&!refs.includes(current)" class="composer-suggestions">`);
 assert(code.includes('manualOpen.value=true')&&code.includes('@add-context-ref="addMention"')&&code.includes('定位历史引用'));
 return {code,map:null};
}
if(id.endsWith('/modeling-session.mjs')){
 const next=code.replace(/const chosen=current\.value, selectedRefs=[^\n]+/,`const chosen=current.value, selectedRefs=[...new Set([...mentions(text,resources.value),...(chosen?[chosen]:[])])];`);
 assert.notEqual(next,code);return {code:`import {mentions} from './model-editor.mjs';\n`+next,map:null};
}
if(id.endsWith('/OntologyModelTree.vue')){
 code=code.replace('<script setup>',`<script setup>\nimport ATree from 'ant-design-vue/es/tree'`)
 // Tree already emits select; avoid double selection on the default row renderer.
 code=code.replace(", onClick: () => emit('select', [nodeKey(node)])",'')
}
if(id.endsWith('/WorkbenchModelingReportPanel.vue')){
 // Only the platform snapshot is available. Do not simulate a scored report, AI repair, or publication.
 code=code.replace('当前待办 {0} 项；待办数量不是失败维度数。','当前未读取治理待办。').replace("count: props.report.overviewActions?.length || 0",'count: null')
 code=code.replaceAll('重新生成建模报告','刷新实时概览').replace(/<a-button\b[^>]*?@click="\$emit\('(?:report-action|generate-report)',[^\"]*\)"/g,tag=>tag.includes('generate_modeling_report')?tag:tag.replace('<a-button','<a-button disabled title="当前仅提供模型概览，未绑定发布检查或 AI 修订操作"'))
 assert(code.includes('刷新实时概览')&&code.split('当前仅提供模型概览').length===5,'Confirm original report action contract')
}
if(id.endsWith('/WorkbenchProcessGraph.vue')){
 code=code.replace("import api from '@/api'","const api={ontology:{getLayout:async()=>({data:null}),saveLayout:async()=>{throw new Error('流程布局持久化未接入平台操作')},validateClassIdentityRule:async()=>({data:{issues:[]}})}}");
 assert(!code.includes("from '@/api'"),'process graph must not call the legacy API');
}
if(id.endsWith('/canvasRules.js')){
 code=code.replace("import { attributeKeyOf } from './manualCanvasData'","const attributeKeyOf=(className,attributeName)=>String(className||'').trim()+'::'+String(attributeName||'').trim()");
 assert(!code.includes('manualCanvasData'),'lineage rules must not import legacy data client');
}
if(!id.endsWith('.vue'))return;if(id.endsWith('/MultiMappingCanvas.vue')){
 code=code.replace("import { attributeTypeOf } from './manualCanvasData.js'","const attributeTypeOf = attribute => { const raw=String(attribute?.data_type||attribute?.type||attribute?.attribute_type||'').toLowerCase(); if(!raw)return '—'; if(/^(int|bigint|smallint|tinyint|integer|serial|bigserial)\\b/.test(raw))return '整数'; if(/^(decimal|double|float|numeric|number)\\b/.test(raw))return '小数'; if(/^(varchar|string|text|char|nvarchar|clob)\\b/.test(raw))return '文本'; if(/^(timestamp|datetime)\\b/.test(raw))return '时间'; if(raw==='date')return '日期'; if(/^(bool|boolean|bit)\\b/.test(raw))return '布尔'; if(/^(json|jsonb|object)\\b/.test(raw))return 'JSON'; return raw; }");
 assert(!code.includes('manualCanvasData.js'),'lineage renderer must not import legacy data client');
}
if(id.endsWith('/ProjectionCanvas.vue')){
 code=code.replace("defineEmits(['drill'","defineEmits(['selection','drill'")
 .replace("const sel = ref(null)",`const sel = ref(null)
 watch(sel,s=>emit('selection',s?.scope==='node'&&s.key.startsWith('o:')?'node:'+s.key.slice(2):s?.scope==='relation'?'edge:'+s.key:null))`)
 .replace('在血缘视图里查看该对象','在本体图谱中定位');
 assert(code.includes("emit('selection'"));
}
if(id.endsWith('/ProjectConversationRail.vue')){
 // Keep the entire left-rail template and styles. The host supplies scoped sessions instead of the legacy router/store.
 code=code.replace(/<script setup>[\s\S]*?<\/script>/,`<script setup>
 import ConversationList from '@/components/ai/ConversationList.vue'
 const props=defineProps({collapsed:Boolean,conversations:Array,archivedConversations:Array,activeId:String,loading:Boolean,showScheduledTasks:Boolean,scheduledTasksActive:Boolean})
 const emit=defineEmits(['create','select','openScheduledTasks','archive','restore'])
 const createConversation=()=>emit('create'),switchConversation=key=>emit('select',key)
 const archiveConversation=(key,e)=>{e?.stopPropagation();emit('archive',key)},restoreConversation=key=>emit('restore',key)
 const hasMore=false,loadingMore=false
 </script>`).replace(/@load-more="[^"]+"/g,'');
}
if(id.endsWith('/AiQuickActions.vue'))code=code.replace(/import \{ useRoute \} from 'vue-router'/,'').replace(/const route = useRoute\(\)[\s\S]*?const projectless = [^\n]+/,"const projectless = computed(() => false)");
if(id.endsWith('/AiWorkspaceEmptyState.vue')){
 code=code.replace(/import .* from '.*railCountsState'/,'').replace(/import .* from '.*ontologyRollbackState.js'/,'')
 .replace(/const ontologyState = computed\(\(\) => \{[\s\S]*?\n\}\)/,`const ontologyState = computed(() => ({objectCount:props.visibleCount,canPublish:false}))`)
 .replace('defineProps<{','defineProps<{\n visibleCount?: number;');
}
if(id.endsWith('/ChatView.vue')){
 // Keep the event vocabulary as static constants. Do not load the old runtime or transport.
 // Keep the SFC's welcome screen, turn renderer, scrolling, suggestions, composer and scoped styles.
 // Platform history contains public text only. Do not instantiate credential, file, or legacy API widgets.
 for(const name of ['GoalBar','QueueDock','ArtifactGroupCard','HarnessApiCredentialCard']){
  code=code.replace(new RegExp('import '+name+' from [^\\n]+'),'').replace(new RegExp('<'+name+'\\b[\\s\\S]*?/>','g'),name==='HarnessApiCredentialCard'?'<span v-else-if="false" />':'');
 }
 code=code.replace("import mermaid from 'mermaid'",'').replace(/mermaid\.initialize\(\{[\s\S]*?\n\}\)/,'').replace('await mermaid.parse(diagram, { suppressErrors: true })','false').replace(/await mermaid\.render\(`workbench-mermaid-.*?diagram\)/,"{ svg: '' }")
  .replace(/import \{ downloadProtectedFile \} from [^\n]+/,"import {inject as injectDownload} from 'vue'; const downloadProtectedFile=injectDownload('gewu.files.download')")
  .replace('turns: any[]','visibleCount?: number\n  turns: any[]').replace('<AiWorkspaceEmptyState','<AiWorkspaceEmptyState :visible-count="visibleCount"')
  .replace("const input = ref('')", "const input = defineModel<string>('draft', {default:''})").replace(/\n\s*input\.value = ''/g,'')
  .replace("(e: 'removeUpload', id: string): void", "(e: 'clearUploads'): void\n  (e: 'removeUpload', id: string): void")
  .replace('<ChatComposer',`<slot name="context" />\n<ChatComposer @clear-uploads="$emit('clearUploads')"`);
 assert(!code.includes('import ArtifactGroupCard')&&!code.includes('<ArtifactGroupCard')&&!code.includes('@/utils/protectedDownload'),'Legacy chat import found');
}
 if(id.endsWith('/ChatComposer.vue')){
   // The platform controls model selection. Only expose controls bound to existing operations.
   code=code.replace(/import ComposerModelChip from [^\n]+/,'').replace(/<ComposerModelChip [^>]*\/>/,'').replace(/<a-dropdown\b[\s\S]*?<\/a-dropdown>/,'').replace('`${item.progress || 0}%`',"i18nT('上传中')");
 }
 if(id.endsWith('/ChatMessage.vue')){
   // Platform history here is deliberately text only; remove the unbound protected-file dependency.
   code=code.replace(/import \{ downloadProtectedFile \} from [^\n]+/,"import {inject as injectDownload} from 'vue'; const downloadProtectedFile=injectDownload('gewu.files.download')");
 }
 const imports=[];
 if(code.includes('$t('))imports.push("import {t as $t} from '@/i18n'");
 for(const name of ['button','tooltip','dropdown','menu','input','select','pagination','modal','tag','popover','drawer','checkbox','table','alert','segmented'])if(code.includes('<a-'+name))imports.push(`import A${name[0].toUpperCase()+name.slice(1)} from 'ant-design-vue/es/${name}'`);
 if(code.includes('<a-menu-item'))imports.push("import {MenuItem as AMenuItem} from 'ant-design-vue/es/menu'");
 return {code:code.replace(/<script setup[^>]*>/,s=>s+'\n'+imports.join('\n')+'\n'),map:null};
}};
// For SFCs outside Vite's virtual root, the style loader can parse the original
// file again without the adapter's imports. Use the id on the compiled SFC request.
const scopeIds=new Map();
const vuePlugin=vue({features:{componentIdGenerator:filename=>createHash('sha256').update(filename.replaceAll('\\','/')).digest('hex').slice(0,8)}});
// The original .graph-stage--relation > .workbench-relation-graph-wrap is a flex item.
// Keep the direct child and wrap the toolbar when the right rail is narrow.
const loadOriginal=bind.load;
bind.load=function(id){
 const sfc=loadOriginal.call(this,id);if(id!==moduleId||!sfc)return sfc;
 const adapted=sfc.replaceAll('class="mcv-modebar"','class="mcv-modebar" style="flex-wrap:wrap;min-width:0"')
  .replace('<WorkbenchRelationGraph v-if="graphViewMode===\'semantic\'&&!graph.message"','<WorkbenchRelationGraph v-if="graphViewMode===\'semantic\'&&!graph.message" style="flex:1 1 0;min-height:220px;min-width:0;position:relative;inset:auto"');
 assert(adapted.includes('flex:1 1 0;min-height:220px')&&adapted.includes('graphViewMode'));return adapted;
};
// Bind the styling pass to the render pass even on plugin-vue 5.x without the generator option.
const transformVue=typeof vuePlugin.transform==='function'?vuePlugin.transform:vuePlugin.transform.handler;
async function transformSfc(code,id,...args){
 const result=await transformVue.call(this,code,id,...args);
 if(!result||typeof result.code!=='string')return result;
 const [filename,query='']=id.split('?');if(!filename.endsWith('.vue'))return result;
 const params=new URLSearchParams(query);
 if(!query){
  const scope=result.code.match(/["']__scopeId["'],\s*["']data-v-([a-f0-9]+)["']/)?.[1];
  if(scope)scopeIds.set(filename,scope);
 }else if(params.get('type')==='style'&&params.has('scoped')){
  const scope=params.get('scoped')||scopeIds.get(filename)||params.get('id');assert(/^[0-9a-f]{8}$/.test(scope||''),filename);
  result.code=result.code.replace(/data-v-[a-f0-9]{8}\b/g,'data-v-'+scope);
 }
 return result;
}
if(typeof vuePlugin.transform==='function')vuePlugin.transform=transformSfc;else vuePlugin.transform.handler=transformSfc;
// Reuse the project sidebar and database modal sections; platform forms own connection fields.
const sidebarSection=source('sourceTree','views/project-workbench/WorkbenchResourceSidebar');
const tree=(a,b,guard)=>{const offset=a>=175&&originals.sourceTree.raw.includes('<GovernanceResourceSearch')?-1:0;return sidebarSection(a===175?a:a+offset,b+offset,guard)};
const db=source('connection','views/project-workbench/WorkbenchDatasourceModal');
const sourceSfc=`<script setup>
import {computed,ref,watch,onBeforeUnmount,onMounted,nextTick} from 'vue'
import {message} from 'ant-design-vue'
import WorkbenchResourceSidebar from '@/views/project-workbench/WorkbenchResourceSidebar.vue'
import WorkbenchSourceStructureGraph from '@/views/project-workbench/WorkbenchSourceStructureGraph.vue'
import WorkbenchSourceDataPreviewDrawer from '@/views/project-workbench/WorkbenchSourceDataPreviewDrawer.vue'
import WorkbenchModelingScopeQuickEdit from '@/views/project-workbench/WorkbenchModelingScopeQuickEdit.vue'
import WorkbenchDatasourceModal from '@/views/project-workbench/WorkbenchDatasourceModal.vue'
import {buildDatasourceResourceActions,datasourceActionTooltip} from '@/views/project-workbench/datasourceActionRegistry'
import {buildSourceFieldKey} from '@/views/project-workbench/workbenchUtils.js'
import {t as $t} from '@/i18n'
import {RightOutlined,DatabaseOutlined,TableOutlined,FileTextOutlined} from '@ant-design/icons-vue'
import GovernanceResourceSearch from '@/views/project-workbench/components/GovernanceResourceSearch.vue'
import AButton from 'ant-design-vue/es/button'
import AModal from 'ant-design-vue/es/modal'
import {parsePg,pgConnection} from './postgres-form.mjs'
const props=defineProps(['member','bridge','resources','active'])
const emit=defineEmits(['model','locate','action'])
const activeRailTab='data'
const pending=ref(false),status=ref(''),sources=ref([]),selectedKey=ref(''),expandedKeys=ref([]),connectors=ref([]),fileUploadInput=ref(null)
const previewOpen=ref(false),previewTable=ref(null),modalOpen=ref(false),modalMode=ref('create')
const previewTableIndex=ref(-1),sourceChangeFocus=null
const datasourceProjectId=ref(0)
const sourceTableSelectionKeys=ref([])
const modelingScopePayload=ref({revision:0,scope_hash:'',items:[],can_edit:true,inline_preview:true,loaded:true})
const modelingScopeQuickOpen=ref(false),modelingScopeQuickNode=ref(null),modelingScopeQuickAnchor=ref({x:0,y:0})
const noop=()=>{}
const emptyObject=()=>({})
const zero=()=>0
const emptyArray=()=>[]
const emptyText=()=>''
const emptySummary=()=>({activeTotal:0,high:false})
const fieldTooltip=node=>String(node?.alias||node?.type||'')
function normalizeScope(scope={},payload={}){return {available:true,resourceKey:String(scope.resource_key||scope.resourceKey||''),parentKey:String(scope.parent_key||scope.parentKey||''),directState:String(scope.direct_state||scope.directState||'inherit'),effectiveState:String(scope.effective_state||scope.effectiveState||'include'),inheritedFrom:String(scope.inherited_from||scope.inheritedFrom||''),descendantState:String(scope.descendant_state||scope.descendantState||''),reason:String(scope.reason||''),fieldKey:String(scope.field_key||scope.fieldKey||''),revision:Number(payload.revision||0),scopeHash:String(payload.scope_hash||payload.scopeHash||'')}}
function scopeForNode(node,payload){
 const type=node?.nodeType||'';const id=Number(node?.datasourceId||0);const table=String(node?.tableName||'');const field=String(node?.fieldName||'');
 const items=Array.isArray(payload?.items)?payload.items:[];const item=items.find(x=>{
  const target=String(x.target_type||x.targetType||'');if(Number(x.datasource_id||x.datasourceId||0)!==id)return false;
  if(target==='datasource')return type==='datasource';
  if(target==='table')return type==='table'&&String(x.table_name||x.tableName||x.table_ref||x.tableRef||'')===table;
  return type==='field'&&String(x.table_name||x.tableName||x.table_ref||x.tableRef||'')===table&&String(x.field_name||x.fieldName||x.field_key||x.fieldKey||'')===field;
 });
 return normalizeScope(item||{},payload)
}
function applyModelingScope(nodes,payload){
 const visit=node=>({...node,modelingScope:scopeForNode(node,payload),children:Array.isArray(node.children)?node.children.map(visit):node.children});
 return (nodes||[]).map(visit)
}
function asArray(value){
 try{if(Array.isArray(value))return value;if(typeof value==='string'){const parsed=JSON.parse(value);return Array.isArray(parsed)?parsed:[]}if(value&&typeof value==='object')return Object.values(value).flatMap(item=>Array.isArray(item)?item:[item]).filter(Boolean)}catch{}return []
}
function relationTableName(value){return String(value?.table_name||value?.tableName||value?.source_table||value?.sourceTable||value?.from_table||value?.fromTable||value?.table||'').trim()}
function normalizeForeignKey(fk={}){return {target_table:fk?.ref_table||fk?.referenced_table||fk?.target_table||fk?.targetTable||fk?.to_table||fk?.toTable||'',source_column:Array.isArray(fk?.columns)?fk.columns[0]:fk?.column||fk?.source_column||fk?.sourceColumn||fk?.from_column||fk?.fromColumn||'',target_column:Array.isArray(fk?.ref_columns)?fk.ref_columns[0]:fk?.referenced_column||fk?.target_column||fk?.targetColumn||fk?.to_column||fk?.toColumn||'',relation_type:fk?.relation_type||fk?.type||'foreign_key',origin:'ddl',editable:false}}
function normalizeField(field,source,table,index){
 const name=String(field?.name||field?.field_name||field?.column_name||'').trim()
 if(!name)return null
 const type=String(field?.type||field?.data_type||field?.column_type||'').trim()
 const alias=String(field?.display_name||field?.semantic_name||field?.comment||field?.alias||name).trim()
 const key=buildSourceFieldKey(table.tableName,name,source.id)
 return {key,name,fieldName:name,title:name,alias,type,fieldType:type,primaryKey:Boolean(field?.primary_key||field?.is_primary_key),raw:field,nodeType:'field',tableName:table.tableName,tableSchemaId:Number(table.tableId||0),datasourceId:Number(source.id),datasourceName:source.name||'',modelingScope:{},mappingTargets:[],mappingSummary:'',structureChange:null}
}
function normalizeTable(table,source,index){
 const tableName=String(table?.table_name||table?.name||table?.tableName||'').trim()
 if(!tableName)return null
 const tableId=Number(table?.id||0)
 const fields=(table?.columns||table?.fields||[]).map((field,i)=>normalizeField(field,source,{tableName,tableId},i)).filter(Boolean)
 const ddlRelations=asArray(table?.relations??table?.foreign_keys??table?.foreignKeys??table?.references).map(normalizeForeignKey).filter(item=>item.target_table&&item.source_column)
 const factRelations=(source.relationshipFacts||[]).filter(fact=>String(fact?.source_table_name||fact?.source?.table_name||fact?.table_name||'')===tableName).map(fact=>({target_table:fact?.target_table_name||fact?.target?.table_name||fact?.target_table||'',source_column:fact?.source_field_name||fact?.source?.field_name||fact?.source_column||'',target_column:fact?.target_field_name||fact?.target?.field_name||fact?.target_column||'',relation_type:'source_fact',origin:fact?.origin||'fact',editable:true,relationship_key:fact?.relationship_key,semantic_reason:fact?.semantic_reason||fact?.reason||''})).filter(item=>item.target_table&&item.source_column)
 const relations=[...ddlRelations,...factRelations]
 const key=String(source.id)+'::'+tableName
 return {key,title:tableName,tableName,tableRef:table?.table_ref||table?.tableRef||'',tableAlias:table?.table_comment||table?.comment||'',tableComment:table?.table_comment||table?.comment||'',schemaName:table?.schema_name||table?.schemaName||source.config?.schema||'public',nodeType:'table',tableSchemaId:tableId,datasourceId:Number(source.id),datasourceName:source.name||'',datasourceType:source.type||source.datasourceType||'postgresql',rowCount:table?.row_count??null,rowCountLabel:table?.row_count==null?'':String(table.row_count)+' 行',fields,children:fields,raw:table,relations,modelingScope:{},mappingTargets:[],mappingSummary:'',structureChange:null,primaryKeyName:fields.find(field=>field.primaryKey)?.name||''}
}
function normalizeSource(source){
 const tables=(source?.tables||[]).map((table,index)=>normalizeTable(table,source,index)).filter(Boolean)
 const node={...source,id:String(source.id),key:'source:'+source.id,title:source.name||('数据源 '+source.id),type:source.type||source.datasourceType||'postgresql',subtitle:source.type||source.datasourceType||'postgresql',datasourceType:source.type||source.datasourceType||'postgresql',nodeType:'datasource',verified:true,children:tables,rawSource:source,modelingScope:{},structureChange:null}
 node.detail={...(source.detail||{}),actions:buildDatasourceResourceActions(node,{canManage:true})}
 return node
}
const activeTreeData=computed(()=>sources.value)
const sourceSchemaTables=computed(()=>sources.value.flatMap(source=>source.children||[]))
const selectedNode=computed(()=>{
 const key=String(selectedKey.value||'')
 for(const source of sources.value){if(source.key===key)return source;const table=(source.children||[]).find(item=>item.key===key);if(table)return table;for(const t of source.children||[]){const field=(t.children||[]).find(item=>item.key===key);if(field)return field}}
 return null
})
const selectedSourceTable=computed(()=>selectedNode.value?.tableName?selectedNode.value:null)
const selectedSourceTableKey=computed(()=>selectedSourceTable.value?.key||'')
const selectedSourceFieldKey=computed(()=>selectedNode.value?.fieldName?selectedNode.value.key:'')
const sourceTableSelection= computed(()=>sourceTableSelectionKeys.value)
function getTreeNodeKey(node){return node?.key||''}
function getTreeNodeTitle(node){return node?.title||node?.tableName||node?.fieldName||''}
function getTreeNodeType(node){if(node?.datasourceType&&node?.key?.startsWith('source:'))return 'datasource';if(node?.fieldName||node?.key?.startsWith('source-field:'))return 'source-field';if(node?.tableName||node?.key?.includes('::'))return 'source-table';return node?.type||''}
function getTreeNodeSubtitle(node){if(getTreeNodeType(node)==='source-field')return node?.type||node?.fieldType||'';if(getTreeNodeType(node)==='source-table')return node?.tableAlias||node?.schemaName||'';return node?.type||''}
function getTreeNodeMetaText(node){if(getTreeNodeType(node)==='datasource')return '数据源 · '+(node?.children?.length||0)+' 张表';if(getTreeNodeType(node)==='source-table')return (node?.children?.length||0)+' 个字段';return fieldTooltip(node)}
function compactTreeSubtitle(value){return String(value||'')}
function renderRailIconKey(){return 'database'}
function getRailTabBadge(){return ''}
function getTreeNodeDomainColor(){return ''}
function getTreeNodeIconKey(node){return getTreeNodeType(node)==='datasource'?'database':getTreeNodeType(node)==='source-table'?'table':'field'}
function getTreeMappingChipTooltip(){return ''}
function shouldShowTreeChangeBadge(){return false}
function getTreeChangeSummary(){return emptySummary()}
function getTreeChangeBadgeTitle(){return ''}
function getTreeChangeBadgeLabel(){return ''}
function getTreeTypeReviewCount(){return 0}
function getTreeTypeReviewBadgeLabel(){return ''}
function getTreeTypeReviewBadgeTooltip(){return ''}
function getTreeIdentityBadges(){return []}
function getTreeReadinessBadges(){return []}
function getTreeReadinessOverflowBadges(){return []}
function isOntologyActionNode(){return false}
function isTreeFieldMapped(){return false}
function isTreeFieldIgnored(){return false}
function isSelectedSourceNode(node){return String(node?.key||'')===String(selectedKey.value||'')}
function selectedTableFromAny(node){
 if(!node)return null
 if(node.tableName)return node
 const key=String(node.key||'')
 return sourceSchemaTables.value.find(table=>table.key===key)||null
}
function handleTreeTitleClick(node){
 const key=String(node?.key||'');if(!key)return
 selectedKey.value=key
 const next=new Set(expandedKeys.value)
 if(node?.children?.length)next.add(key)
 if(node?.tableName){next.add('source:'+node.datasourceId);next.add(key)}
 expandedKeys.value=[...next]
 if(node?.tableName){
  previewTable.value=node
 }
}
function handleTreeExpand(keys){expandedKeys.value=(keys||[]).map(String)}
function handleTreeMappingChipClick(node,event){
 event?.stopPropagation?.();if(!node?.key)return
 handleTreeTitleClick(node)
 const label=node.mappingSummary||'当前字段尚未建立本体映射'
 status.value=String(node.fieldName||node.title||'字段')+'：'+label
}
function openModelingScope(node,event){
 const target=node||selectedNode.value||sources.value[0]||null
 if(!target){status.value='暂无可设置建模范围的资源';return}
 modelingScopeQuickNode.value=target
 modelingScopeQuickAnchor.value={x:Number(event?.clientX||Math.max(24,window.innerWidth-380)),y:Number(event?.clientY||140)}
 modelingScopeQuickOpen.value=true
}
async function handleModelingScopePreview(payload,hooks={}){try{const result=await props.bridge.previewModelingScopeImpact(payload);hooks.onSuccess?.(result?.data||result||{})}catch(error){hooks.onError?.(error?.code||error?.response?.data?.detail?.code||error?.message||'scope_preview_failed')}}
async function handleModelingScopeSave(payload,hooks={}){try{const result=await props.bridge.updateModelingScope(payload);hooks.onSuccess?.(result?.data||result||{});await refresh(selectedKey.value)}catch(error){hooks.onError?.(error?.code||error?.response?.data?.detail?.code||error?.message||'scope_save_failed')}}
function handleModelingScopeRefresh(hooks={}){void refresh(selectedKey.value).then(()=>hooks.onSuccess?.()).catch(error=>hooks.onError?.(error?.message||String(error)))}
function handleDatasourceAction(action,node){
 if(!action||!node)return
 if(action==='edit_datasource'){openEdit(node);return}
 if(action==='delete_datasource'){
  AModal.confirm({title:'删除数据源',content:'确认删除数据源「'+node.title+'」？',okText:'确认删除',okType:'danger',cancelText:'取消',async onOk(){try{await props.bridge.sourceAction(action,node.rawSource||node);await refresh()}catch(error){message.error(error?.message||String(error))}}})
  return
 }
 if(action==='direct_mapping_quick_modeling'&&selectedSourceTable.value){emit('model',{table:selectedSourceTable.value.tableName,source:node.id,primaryKeyName:selectedSourceTable.value.primaryKeyName||'',fields:selectedSourceTable.value.fields.map(field=>field.name).filter(Boolean)});return}
 if(['semantic_recognition','extract_knowledge','assess_quality'].includes(action)){emit('action',{key:action,sourceNode:node,sourceId:node.id});return}
 void runSourceAction(action,node)
}
async function runSourceAction(action,node){pending.value=true;status.value='';try{await props.bridge.sourceAction(action,node.rawSource||node);status.value='操作完成，目录已刷新';await refresh(node.key)}catch(error){status.value=(error?.message||String(error));message.error(status.value)}finally{pending.value=false}}
function handleTableAction(action,node){if(action==='preview-data'){openPreview(node);return}if(action==='map-to-ontology'||action==='quick-map-source-table'){emit('model',{table:node.tableName,source:node.datasourceId,primaryKeyName:node.primaryKeyName||'',fields:(node.fields||node.children||[]).map(field=>field.name).filter(Boolean)});return}status.value='该表操作已转交数据源模块'}
function openPreview(node){const table=selectedTableFromAny(node);if(!table)return;selectedKey.value=table.key;previewTable.value=table;previewTableIndex.value=Math.max(0,sourceSchemaTables.value.findIndex(item=>item.key===table.key));previewOpen.value=true}
function closePreview(){previewOpen.value=false}
function handleGraphSelectTable(table){handleTreeTitleClick(table)}
function handleGraphSelectField(payload){const field=payload?.field||payload;const table=payload?.table||sourceSchemaTables.value.find(item=>(item.fields||[]).some(x=>x.name===field?.name));if(field&&table){const node=(table.fields||[]).find(item=>item.name===field.name)||field;handleTreeTitleClick(node)}}
function handleGraphEvent(event,node){if(event==='preview')openPreview(node);else if(event==='quick-map')handleTableAction('map-to-ontology',node);else if(event==='detail')handleTreeTitleClick(node);else if(event==='edit')status.value='编辑表信息暂沿用原数据源工作台入口';else if(event==='remove')handleTableAction('remove-table',node)}
function sourceTableKeysForGraph(){return sourceSchemaTables.value.map(table=>table.key)}
async function refresh(keepKey=''){
 if(pending.value)return
 pending.value=true;status.value=''
 try{
  const payload=await props.bridge.readDataSources();datasourceProjectId.value=Number(payload?.projectId||payload?.data?.projectId||0);connectors.value=await props.bridge.readConnectors().catch(()=>[]);const list=payload?.sources||payload?.data?.sources||[];modelingScopePayload.value={...(payload?.modelingScope||{}),loaded:true,can_edit:payload?.modelingScope?.can_edit!==false,inline_preview:payload?.modelingScope?.inline_preview!==false};sources.value=applyModelingScope(list.map(normalizeSource),modelingScopePayload.value)
  const wanted=keepKey||selectedKey.value||'';const next=sources.value.flatMap(source=>[source,...(source.children||[])])
  const found=next.find(node=>node.key===wanted)||sourceSchemaTables.value[0]||sources.value[0]||null
  selectedKey.value=found?.key||''
  const expand=new Set(expandedKeys.value);for(const source of sources.value){expand.add(source.key)};if(found?.tableName){expand.add('source:'+found.datasourceId);expand.add(found.key)};expandedKeys.value=[...expand]
  if(found?.tableName)previewTable.value=found
 }catch(error){status.value='无法读取数据源：'+(error?.message||String(error));message.error(status.value)}finally{pending.value=false}
}
function openCreate(){modalMode.value='create';selectedKey.value='';modalOpen.value=true}
function openEdit(node){selectedKey.value=node?.key||selectedKey.value;modalMode.value='edit';modalOpen.value=true}
async function handleModalCreate(payload){pending.value=true;try{await props.bridge.saveDatasource(payload?.datasourcePayload||payload);modalOpen.value=false;status.value='数据源已创建，正在读取结构';await refresh()}catch(error){message.error(error?.message||String(error))}finally{pending.value=false}}
async function handleModalUpdate(payload){pending.value=true;try{const node=selectedNode.value;const id=Number(node?.id||node?.rawSource?.id||0);if(!id)throw Error('未找到要更新的数据源');await props.bridge.saveDatasource(payload?.updatePayload||payload?.datasourcePayload||payload,id);modalOpen.value=false;status.value='数据源已更新，目录已刷新';await refresh(selectedKey.value)}catch(error){message.error(error?.message||String(error))}finally{pending.value=false}}
function handlePreviewFromSidebar(table){openPreview(table)}
function handleModuleAction(action){if(action==='create-datasource')openCreate();else if(action==='upload-file-datasource')fileUploadInput.value?.click();else if(action==='modeling-scope')openModelingScope(selectedNode.value);else if(action==='configure-project-change-policy'){status.value='变更策略：请在数据源菜单中选择具体数据源的「更多操作 → 变更策略」进行配置';message.info(status.value)}else if(action==='source-change-records'){status.value='变更记录：当前格物工作区已接入结构变更刷新，详细待办沿用数据源的「扫描结构变更」入口';message.info(status.value)}else if(action==='quality-assessment'){status.value='质量评估：当前格物工作区保留数据源治理入口，具体评估任务请从「更多操作 → 质量评估」打开';message.info(status.value)}}
async function handleFileUpload(event){const file=event?.target?.files?.[0];if(event?.target)event.target.value='';if(!file)return;pending.value=true;status.value='';try{await props.bridge.uploadSourceFile(file);status.value='文件已上传，正在读取数据源目录';await refresh()}catch(error){status.value='文件上传失败：'+(error?.message||String(error));message.error(status.value)}finally{pending.value=false}}
function relationCandidateKey(candidate){const s=candidate?.source||{},t=candidate?.target||{};return [s.datasource_id,s.table_name,s.field_name,t.datasource_id,t.table_name,t.field_name].join('|')}
function inferRelationshipCandidates(){
 const tables=sourceSchemaTables.value;const existing=new Set()
 for(const table of tables)for(const relation of table.relations||[])existing.add(relationCandidateKey({source:{datasource_id:table.datasourceId,table_name:table.tableName,field_name:relation.source_column||relation.source_field},target:{datasource_id:relation.target_datasource_id||table.datasourceId,table_name:relation.target_table,field_name:relation.target_column||relation.target_field}}))
 const candidates=[]
 for(const table of tables){for(const field of table.fields||[]){const name=String(field.name||'');if(!name.endsWith('_id'))continue;const stem=name.slice(0,-3);const target=tables.find(item=>item.datasourceId===table.datasourceId&&item.tableName===stem&&item.primaryKeyName);if(!target||target.key===table.key)continue;const candidate={source:{datasource_id:table.datasourceId,table_name:table.tableName,field_name:name},target:{datasource_id:target.datasourceId,table_name:target.tableName,field_name:target.primaryKeyName},reason:'字段名与目标表主键一致'};if(!existing.has(relationCandidateKey(candidate))&&!candidates.some(item=>relationCandidateKey(item)===relationCandidateKey(candidate)))candidates.push(candidate)}}
 return candidates
}
function handleRecognizeRelationships(){
 const candidates=inferRelationshipCandidates()
 if(!candidates.length){status.value=sourceSchemaTables.value.some(table=>(table.relations||[]).length)?'已加载数据源声明的表间关系':'未发现可确认的表间关系候选';return}
 const names=candidates.map(item=>item.source.table_name+'.'+item.source.field_name+' → '+item.target.table_name+'.'+item.target.field_name).join('、')
 AModal.confirm({title:'识别表间关系',content:'发现 '+candidates.length+' 条关系候选：'+names+'。确认后将写入来源关系事实并显示在结构图中。',okText:'确认采纳',cancelText:'取消',async onOk(){pending.value=true;try{await props.bridge.confirmRelationships(candidates);status.value='已采纳 '+candidates.length+' 条表间关系';await refresh(selectedKey.value)}catch(error){status.value=error?.message||String(error);message.error(status.value)}finally{pending.value=false}}})
}
function handleGraphRelationshipsChanged(){status.value='源表关系已更新';void refresh(selectedKey.value)}
function getInspectorTabBadge(){return ''}
function resolveDatasourceActionTooltip(action){return datasourceActionTooltip(action)||action?.label||''}
onMounted(()=>{void refresh()})
onBeforeUnmount(()=>{})
watch(()=>props.active,value=>{if(value)void refresh()})
defineExpose({refresh})
</script>
<template>
  <section class="gewu-source-workbench" aria-label="数据源工作台">
    <WorkbenchResourceSidebar
      :resource-tabs="[{key:'data',label:'数据源'}]"
      :resource-navigation-groups="[]"
      :active-rail-tab="activeRailTab"
      :resource-pane-visible="true"
      :resource-loading="pending"
      :refreshing="pending"
      :active-tree-data="activeTreeData"
      :source-change-nodes="null"
      :source-change-focus="sourceChangeFocus"
      :active-expanded-keys="expandedKeys"
      :selected-keys-for-tree="selectedKey ? [selectedKey] : []"
      :selected-source-table-keys="sourceTableSelection"
      :source-table-map-enabled="true"
      :get-rail-tab-badge="getRailTabBadge"
      :render-rail-icon-key="renderRailIconKey"
      :get-tree-node-type="getTreeNodeType"
      :get-tree-node-domain-color="getTreeNodeDomainColor"
      :get-tree-node-icon-key="getTreeNodeIconKey"
      :get-tree-node-title="getTreeNodeTitle"
      :get-tree-node-meta-text="getTreeNodeMetaText"
      :get-tree-node-subtitle="getTreeNodeSubtitle"
      :compact-tree-subtitle="compactTreeSubtitle"
      :get-tree-mapping-chip-tooltip="getTreeMappingChipTooltip"
      :is-tree-field-mapped="isTreeFieldMapped"
      :is-tree-field-ignored="isTreeFieldIgnored"
      :should-show-tree-change-badge="shouldShowTreeChangeBadge"
      :get-tree-change-summary="getTreeChangeSummary"
      :get-tree-change-badge-title="getTreeChangeBadgeTitle"
      :get-tree-change-badge-label="getTreeChangeBadgeLabel"
      :get-tree-type-review-count="getTreeTypeReviewCount"
      :get-tree-type-review-badge-label="getTreeTypeReviewBadgeLabel"
      :get-tree-type-review-badge-tooltip="getTreeTypeReviewBadgeTooltip"
      :get-tree-identity-badges="getTreeIdentityBadges"
      :get-tree-readiness-badges="getTreeReadinessBadges"
      :get-tree-readiness-overflow-badges="getTreeReadinessOverflowBadges"
      :is-ontology-action-node="isOntologyActionNode"
      :ontology-locks="[]"
      :modeling-scope-can-edit="modelingScopePayload.can_edit !== false"
      :can-edit-ontology="true"
      @refresh="refresh"
      @tree-expand="handleTreeExpand"
      @tree-title-click="handleTreeTitleClick"
      @datasource-row-action="handleDatasourceAction"
      @table-row-action="handleTableAction"
      @open-table-data-preview="handlePreviewFromSidebar"
      @quick-map-source-tables="node => handleTableAction('map-to-ontology', node)"
      @module-action="handleModuleAction"
      @modeling-scope-action="openModelingScope"
      @tree-mapping-chip-click="handleTreeMappingChipClick"
      @tree-select="keys => { selectedKey = keys?.[0] || selectedKey }"
    />
    <main class="gewu-source-canvas" aria-label="数据源结构图">
      <WorkbenchSourceStructureGraph
        :source-tables="sourceSchemaTables"
        :source-changes="[]"
        :mapping-definitions="[]"
        :selected-source-field-key="selectedSourceFieldKey"
        :selected-source-table-key="selectedSourceTableKey"
        :highlighted-source-table-keys="[]"
        :highlighted-source-field-keys="[]"
        :project-id="datasourceProjectId"
        @select-table="handleGraphSelectTable"
        @select-field="handleGraphSelectField"
        @preview-table-data="table => openPreview(table)"
        @quick-map-source-table="table => handleTableAction('map-to-ontology', table)"
        @table-detail="table => handleGraphEvent('detail', table)"
        @edit-table="table => handleGraphEvent('edit', table)"
        @remove-table="table => handleGraphEvent('remove', table)"
        @relationships-changed="handleGraphRelationshipsChanged"
        @recognize-relationships="handleRecognizeRelationships"
      />
      <p v-if="status" class="gewu-source-status" role="status">{{status}}</p>
    </main>
  </section>
  <WorkbenchSourceDataPreviewDrawer v-model:open="previewOpen" :project-id="datasourceProjectId" :can-manage="true" :table="previewTable" :tables="sourceSchemaTables" :initial-row-index="previewTableIndex" />
  <WorkbenchModelingScopeQuickEdit
    v-model:open="modelingScopeQuickOpen"
    :anchor="modelingScopeQuickAnchor"
    :node="modelingScopeQuickNode"
    :scope="modelingScopePayload"
    :previewing="false"
    :saving="false"
    @preview-impact="handleModelingScopePreview"
    @confirm-save="handleModelingScopeSave"
    @refresh-scope="handleModelingScopeRefresh"
  />
  <WorkbenchDatasourceModal
    v-model:open="modalOpen"
    :mode="modalMode"
    :datasource="selectedNode?.rawSource||null"
    :project-id="datasourceProjectId"
    :allowed-types="['postgresql']"
    :connectors="connectors"
    :show-file-upload-entry="true"
    @create="handleModalCreate"
    @update="handleModalUpdate"
    @open-file-upload="handleModuleAction('upload-file-datasource')"
  />
  <input ref="fileUploadInput" class="gewu-source-file-input" type="file" accept=".csv,.tsv,.xlsx,.xls,.json,.jsonl,.txt" @change="handleFileUpload" />
</template>
<style>
.gewu-source-panel-slot{display:flex;flex:1 1 auto;min-width:0;min-height:0;width:100%;height:100%;overflow:hidden}
.gewu-source-workbench{display:flex;flex:1 1 auto;min-width:0;min-height:0;width:100%;height:100%;overflow:hidden;background:#fff}
.gewu-source-workbench>.resource-shell{flex:0 0 286px;width:286px;min-width:240px;height:100%;border-right:1px solid #e2e8f0}
.gewu-source-canvas{position:relative;display:flex;flex:1 1 auto;min-width:0;min-height:0;height:100%;overflow:hidden;background:#fff}
.gewu-source-canvas>.source-structure-view{flex:1 1 auto;min-width:0;min-height:0;height:100%}
.gewu-source-file-input{display:none}.gewu-source-status{position:absolute;left:16px;bottom:12px;z-index:20;max-width:calc(100% - 32px);margin:0;padding:6px 10px;border:1px solid #e2e8f0;border-radius:6px;background:rgba(255,255,255,.94);box-shadow:0 4px 14px rgba(15,23,42,.08);color:#475569;font-size:12px}
</style>`;
const dsId=root+'Source155.vue';
const manualDataShim='gewu-manual-canvas-data-shim'
const sourcePlugin={name:'gewu-source-binding',enforce:'pre',resolveId(id){const normalized=id.replaceAll('\\','/');if(normalized.endsWith('/Source155.vue'))return dsId;if(normalized.endsWith('/manualCanvasData.js')||normalized.endsWith('/manualCanvasData'))return manualDataShim},load(id){if(id===dsId)return sourceSfc;if(id===manualDataShim)return `export const attributeKeyOf=(className,attributeName)=>String(className||'').trim()+'::'+String(attributeName||'').trim();export const attributeTypeOf=attribute=>{const raw=String(attribute?.data_type||attribute?.type||attribute?.attribute_type||'').toLowerCase();if(!raw)return '—';if(/^(int|bigint|smallint|tinyint|integer|serial|bigserial)\\b/.test(raw))return '整数';if(/^(decimal|double|float|numeric|number)\\b/.test(raw))return '小数';if(/^(varchar|string|text|char|nvarchar|clob)\\b/.test(raw))return '文本';if(/^(timestamp|datetime)\\b/.test(raw))return '时间';if(raw==='date')return '日期';if(/^(bool|boolean|bit)\\b/.test(raw))return '布尔';if(/^(json|jsonb|object)\\b/.test(raw))return 'JSON';return raw}`}};
const loadModel=bind.load;
bind.load=function(id){const code=loadModel.call(this,id);if(id!==moduleId)return code;
 return code.replace('<script setup>',`<script setup>
import Source155 from './Source155.vue'
const sourcePage=ref(null),sourceVisited=ref(false)
function handleSelectPanel(key){if(!['ontology.model','ontology.data'].includes(key))return;if(!shellLayout.openPanels.includes(key))shellLayout.openPanels.push(key);rightActivePanel.value=key;shellLayout.rightVisible=true;if(key==='ontology.data')sourceVisited.value=true}
function handleCloseOtherPanels(key){handleSelectPanel(key);shellLayout.openPanels=[key];if(key==='ontology.model')sourceVisited.value=false}
async function fromTable({table,source,primaryKeyName,fields=[]}){if(graph.value.blocked||opening.value||saving.value)return;handleSelectPanel('ontology.model');await nextTick();const name=table.split('.').pop();const match=resources.value.find(x=>x.key.startsWith('node:')&&x.id.toLowerCase()===name.toLowerCase());if(match){await locate(match);notice.value='发现同名对象，请核对字段。尚未保存来源映射。';return}const candidateText=primaryKeyName?'候选主键：'+primaryKeyName+'；字段：'+fields.join('、'):'字段：'+fields.join('、');await openEditor('node',{className:/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)?name:'',showName:name,primaryKeyName:primaryKeyName||'',classDesc:'候选来源：'+source+' / '+table+'；'+candidateText});notice.value=primaryKeyName?'已带入候选主键，请核实主键和对象标识，采纳只保存模型定义。':'未发现主键候选，请补充并核实对象标识，采纳只保存模型定义。'}
`).replace("item=>item.panelKey==='ontology.model'","item=>['ontology.model','ontology.data'].includes(item.panelKey)")
 .replace("shellLayout.rightVisible?'workbench-ontology':null","shellLayout.rightVisible?(rightActivePanel.value==='ontology.data'?'workbench-data':'workbench-ontology'):null")
 .replace("const rightActivePanel='ontology.model'","const rightActivePanel=ref('ontology.model')")
 .replace('if(!isConnected(item))return','if(!isConnected(item))return;handleSelectPanel(item.panelKey)')
 .replace('shellLayout.rightVisible=true;selected.value=item.key;',"handleSelectPanel('ontology.model');selected.value=item.key;")
 .replace('function handleClosePanel(){if(shellLayout.rightVisible)layoutStore.toggleRight()}',`function handleClosePanel(key){if(!shellLayout.openPanels.includes(key))return;if(shellLayout.openPanels.length===1){layoutStore.toggleRight();if(key==='ontology.data')sourceVisited.value=false;shellLayout.openPanels=['ontology.model'];rightActivePanel.value='ontology.model';return}shellLayout.openPanels=shellLayout.openPanels.filter(x=>x!==key);if(key==='ontology.data')sourceVisited.value=false;handleSelectPanel(shellLayout.openPanels[0])}`)
 .replace('const handleCloseAllPanels=handleClosePanel',"function handleCloseAllPanels(){sourceVisited.value=false;shellLayout.openPanels=['ontology.model'];rightActivePanel.value='ontology.model';shellLayout.rightVisible=false;rightMaximized.value=false}")
 .replace('async function handleRefreshPanel(){try{',"async function handleRefreshPanel(key){if((key||rightActivePanel.value)==='ontology.data')return sourcePage.value?.refresh();try{")
 .replace('<div class="workbench-ontology-graph" style="display:flex;flex-direction:column;min-height:0">',`<div class="gewu-source-panel-slot" :style="{display:rightActivePanel==='ontology.data'?'flex':'none'}"><Source155 v-if="sourceVisited" :active="rightActivePanel==='ontology.data'" ref="sourcePage" :member="member" :bridge="bridge" :resources="resources" @model="fromTable" @locate="locate"/></div><div class="workbench-ontology-graph" :style="{display:rightActivePanel==='ontology.model'?'flex':'none'}">`)
};
const sourceTransform=bind.transform;
bind.transform=function(code,id){if(id===dsId||id.endsWith('/GovernanceResourceSearch.vue'))return;const baseId=id.split('?')[0];if(baseId.endsWith('/WorkbenchRelationGraph.vue'))code=code.replace("$t('保存布局：立即把当前布局写入服务器')","$t('保存布局到当前标签页，刷新后可恢复')");if(baseId.endsWith('/WorkbenchSourceStructureGraph.vue'))code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={dataAccess:{updateRelationship:(projectId,data)=>bridge.updateRelationship(data),deleteRelationship:(projectId,payload)=>bridge.deleteRelationship(payload),confirmRelationships:(projectId,candidates)=>bridge.confirmRelationships(candidates)}}");if(baseId.endsWith('/WorkbenchDatasourceModal.vue'))code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={dataAccess:{testDatabaseConnection:payload=>bridge.testDatabaseConnection(payload),testApiSource:payload=>bridge.testApiSource(payload),discoverApiSourceResources:payload=>bridge.discoverApiSourceResources(payload),fetchApiSourceSchema:payload=>bridge.fetchApiSourceSchema(payload),previewApiSource:payload=>bridge.previewApiSource(payload)}}");if(baseId.endsWith('/WorkbenchApiProviderModal.vue'))code=code.replace("import api from '@/api'","const api={dataAccess:{createApiProviderDefinition:async()=>({}),updateApiProviderDefinition:async()=>({})}}");if(baseId.endsWith('/WorkbenchModelingScopeQuickEdit.vue')){code=code.replace(/<a-textarea/g,'<AInput.TextArea').replace(/<\/a-textarea>/g,'</AInput.TextArea>').replace('<script setup>','<script setup>\nimport {Input as AInput} from \'ant-design-vue\'')}if(baseId.endsWith('/WorkbenchSourceDataPreviewDrawer.vue'))code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={dataAccess:{previewData:async(datasourceId,params)=>bridge.previewSource({sourceId:datasourceId,tableName:params?.table_name,schemaName:params?.schema_name,tableRef:params?.table_ref})}}");if(baseId.endsWith('/WorkbenchSourceKeyLookup.vue'))code=code.replace("import api from '@/api'","const api={dataAccess:{lookupPreviewKeys:async()=>({data:{rows:[],columns:[]}})}}");if(baseId.endsWith('/WorkbenchManagedDataGrid.vue'))code=code.replace("import api from '@/api'","const api={dataAccess:{listManagedRows:async()=>({data:{rows:[],columns:[]}}),updateManagedRow:async()=>({}),createManagedRow:async()=>({}),deleteManagedRow:async()=>({}),previewManagedRowRevisionRepair:async()=>({}),applyManagedRowRevisionRepair:async()=>({})}}");const out=sourceTransform.call(this,code,id);if(id===moduleId){out.code=out.code.replace("notice.value='当前模型尚未绑定数据源映射。'","handleSelectPanel('ontology.data');notice.value='选择数据源并测试连接，再选择表生成对象草稿。'");assert(out.code.includes('Source155')&&out.code.includes('mcv-ontology-view'))}return out};
const {output}=await build({root,configFile:false,plugins:[sourcePlugin,bind,vuePlugin],resolve:{alias:{'@':src,'ant-design-vue':file('../../ui/node_modules/ant-design-vue'),'@ant-design/icons-vue':file('../../ui/node_modules/@ant-design/icons-vue')}},define:{'process.env.NODE_ENV':'"production"'},build:{write:false,cssCodeSplit:false,lib:{entry:moduleId,formats:['es']},rollupOptions:{external:['vue','@ontomato/sdk/panel'],output:{inlineDynamicImports:true}}}}).then(o=>Array.isArray(o)?o[0]:o);
const chunk=output.find(x=>x.type==='chunk'),css=output.find(x=>x.fileName.endsWith('.css')).source+'\n/* Keep the original domain rail clear of graph nodes at higher zoom levels. */\n.mcv-graph-stage{box-sizing:border-box;padding-right:88px}';
const mods=Object.keys(chunk.modules);
for(const scope of new Set(css.match(/data-v-[a-f0-9]{8}/g)||[])){if(scope==='data-v-c7912b3c')continue;const owner=mods.find(id=>id.includes('type=style')&&id.includes('scoped='+scope));const ownerPath=owner?.split('?')[0];const rendered=ownerPath&&mods.some(id=>id.startsWith(ownerPath+'?')&&!id.includes('type=style'));if(!rendered)continue;assert(chunk.code.includes(scope),'CSS scope missing from rendered SFC: '+scope)}
assert.deepEqual(chunk.imports.sort(),['@ontomato/sdk/panel','vue']);
const forbidden=mods.filter(x=>/\/src\/(api|stores)\//.test(x)&&!x.endsWith('/src/api/runtimeEventCatalog.js')&&!(/\/stores\/(ai-runtime-helpers\.ts|ai-workbench\/(runtimeLifecycle\.js|projection\.ts))$/.test(x)));
assert(!forbidden.length,forbidden.join(','));
for(const x of ['ChatView','AiWorkspaceEmptyState','AiQuickActions','ProjectConversationRail','ConversationList','WorkbenchWindowHost','WorkbenchRelationGraph','WorkbenchProcessGraph','WorkbenchDomainRail','OntologyModelTree','WorkbenchModelingReportModal','WorkbenchModelingReportPanel','MultiMappingCanvas','WorkbenchCanvasZoom','ChatComposer','ChatMessage','PanelToggleIcon'])assert(mods.some(m=>m.includes(x+'.vue')),x);
for(const x of ['.shell-center','.shell-right','.ai-chat-body','.chat-panel','.window-tab','.workbench-ontology-graph','.wb-domain-rail','.ontology-domain-card','.modeling-report-panel','.resource-detail-panel','.inspector-info-list','.process-flow-canvas','.mmc-mapping'])assert(css.includes(x),x);
const esbuild=ui('esbuild');
const packed=await esbuild.build({stdin:{contents:`import Original from 'gewu-sfc';export default {name:'GewuModeling',inheritAttrs:false,components:{Original},setup(){return {originalStyles:${JSON.stringify(css)}}}}`,resolveDir:root},plugins:[{name:'sfc',setup(ctx){ctx.onResolve({filter:/^gewu-sfc$/},()=>({path:'view',namespace:'sfc'}));ctx.onLoad({filter:/.*/,namespace:'sfc'},()=>({contents:chunk.code,resolveDir:root}))}}],write:false,bundle:true,format:'esm',minify:true,legalComments:'none',external:chunk.imports});
const module=packed.outputFiles[0].text;
// Reject environment-bound code and verify the original graph filter keeps both nodes and the relationship.
assert(!/fetch\s*\(|XMLHttpRequest|\/api\/|\/apps\/|data_agent_(?:token|apikey)|\bapp-[0-9a-f]{8}-[0-9a-f-]{27,}\b/.test(module), 'Modeling component must not contain environment-bound APIs or IDs');
assert(!/scopeId\s*=\s*\d{10,}/.test(module), 'Modeling scope must be injected by the host');
const sampleGraph = graphSnapshot(
  { status: 'ready', value: [
    { primaryKey: 'customer', label: 'Customer', fields: { domain: '__unassigned__' } },
    { primaryKey: 'order', label: 'Order', fields: { domain: '__unassigned__' } },
  ] },
  { status: 'ready', value: [
    { primaryKey: 'places', label: 'Places', fields: { fromclass: 'customer', toclass: 'order' } },
  ] },
);
const sampleSubset = graphSubset(sampleGraph, '__unassigned__');
assert.deepEqual([sampleSubset.classes.length, sampleSubset.relationships.length], [2, 1], 'Relation domain filter must keep two objects and one relationship');

const declaration = JSON.parse(read('declaration.json'));
const projection = registerProductProjectionRequestSchema.parse(JSON.parse(read('../../projections/gewu-modeling-session.json')));
assert.equal(projection.componentId, declaration.componentId, 'Projection componentId must match declaration');
assert.equal(checkProjectionComponentCompatibility(projection, declaration), null, 'Projection and component declaration must be compatible');
const component = {
  name: '格物 · 本体建模',
  declaration,
  source: { template: `<component :is="'style'" v-text="originalStyles" /><Original />`, module },
};
const out = process.env.MODELING_BUILD_OUT ? resolve(process.env.MODELING_BUILD_OUT) : file('../dist/modeling/component.json');
mkdirSync(dirname(out), { recursive: true });
writeFileSync(out, JSON.stringify(component, null, 2));
console.log({ out, componentId: declaration.componentId, bytes: Buffer.byteLength(module), styles: css.length, imports: chunk.imports });
