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
import {adaptWorkbenchPanelRegistrySource} from './adapters/fusion-panels.mjs';
const file = p => fileURLToPath(new URL(p,import.meta.url)).replaceAll('\\','/');
const read = p => readFileSync(file(p),'utf8');
const ui = createRequire(file('../../ui/package.json'));
const {parse} = ui('@vue/compiler-sfc');
const src=file('../../ui/src/');
const root=file('../modeling-candidate/');
const ontologyGraphAdapterScript=readFileSync(file('adapters/ontology-graph-adapter.mjs'),'utf8');
const ontologyGraphPath=(src+'views/project-workbench/WorkbenchOntologyGraph.vue').replaceAll('\\','/');
const panelRegistryPath=(src+'components/workbench/panelRegistry.js').replaceAll('\\','/');
const firstPublishModalPath=(src+'views/project-workbench/WorkbenchFirstPublishModal.vue').replaceAll('\\','/');
const nativeWorkbenchPath=file('adapters/NativeWorkbench.vue');
function platformPublishModal(code){
 let source=code.replaceAll('\r\n','\n')
 const replace=(from,to)=>{if(!source.includes(from))throw new Error('Review fused platform publish modal: '+from);source=source.replace(from,to)}
 replace('    <div class="first-publish-footer">', `    <div v-if="platformPublish && !publishedVersion && !blockedHint && !preparing && !prepareError" class="first-publish-tips" role="status">
      <p><strong>发布本体到 OntoPlato（受控分步发布）</strong></p>
      <p v-if="platformPublish.error">{{ platformPublish.error }}</p>
      <template v-if="platformPublish.preview">
        <p>{{ platformPublish.preview.summary }}</p>
        <p>新增 {{ platformPublish.preview.counts?.added ?? 0 }} · 修改 {{ platformPublish.preview.counts?.modified ?? 0 }} · 删除 {{ platformPublish.preview.counts?.removed ?? 0 }} · 未归属 {{ platformPublish.preview.counts?.unattributed ?? 0 }} · 约束未知 {{ platformPublish.preview.counts?.constraintsUnknown ?? 0 }}</p>
        <p v-if="platformPublish.preview.publishPlan?.mode === 'staged' || platformPublish.planState || platformPublish.preview.activePublish">分步发布可能部分生效：已完成 {{ (platformPublish.planState || platformPublish.preview.activePublish)?.completedCount ?? 0 }}/{{ (platformPublish.planState || platformPublish.preview.activePublish)?.totalCount ?? platformPublish.preview.publishPlan?.steps?.length ?? 0 }} 步；平台没有原子回滚。未知步骤不会自动重放。</p>
        <p v-if="platformPublish.preview.publishPlan?.hash">计划哈希 {{ platformPublish.preview.publishPlan.hash.slice(0, 12) }} · 平台定义摘要 {{ platformPublish.preview.platform?.digest?.slice(0, 12) }}（非平台版本令牌）</p>
        <p v-if="(platformPublish.planState || platformPublish.preview.activePublish)?.pendingStepIds?.length">未完成步骤 {{ (platformPublish.planState || platformPublish.preview.activePublish).pendingStepIds.length }} 项 · 未知步骤 {{ (platformPublish.planState || platformPublish.preview.activePublish).unknownStepIds?.length ?? 0 }} 项 · 失败步骤 {{ (platformPublish.planState || platformPublish.preview.activePublish).failedStepId || '无' }}</p>
        <p v-if="platformPublish.planState?.resumeBlocker?.message">{{ platformPublish.planState.resumeBlocker.message }}</p>
        <p v-if="platformPublish.planState?.lastError">{{ platformPublish.planState.lastError.message }}</p>
        <p v-for="item in (platformPublish.preview.limitations || [])" :key="item">{{ item }}</p>
        <p v-for="item in (platformPublish.preview.blockers || [])" :key="item.code + item.message"><strong>{{ item.message }}</strong></p>
        <p v-if="platformPublish.result?.message">{{ platformPublish.result.message }}</p>
      </template>
      <p v-else-if="!platformPublish.error">只发布当前明确选中的本体工作稿中的对象、属性、关系；不创建同步任务、不建表、不写业务数据，也不发布问数语义。</p>
    </div>

    <div class="first-publish-footer">`)
 replace('        <a-button :disabled="submitting" @click="submit(true)">{{ $t(\'保存为待提交版本\') }}</a-button>', '        <a-button v-if="platformPublish" :loading="platformPublish.loading" :disabled="submitting || preparing || !(platformPublish.planState || platformPublish.preview?.activePublish)?.canResume" @click="$emit(\'publish-platform\', \'resume\', (platformPublish.planState || platformPublish.preview?.activePublish)?.planHash)">继续分步发布</a-button>\n        <a-button v-if="platformPublish" :disabled="submitting || preparing || platformPublish.loading" @click="$emit(\'check-platform-publish\')">核对</a-button>\n        <a-button v-if="platformPublish" danger :loading="platformPublish.loading" :disabled="submitting || preparing || !(platformPublish.planState || platformPublish.preview?.activePublish)?.canStop" @click="$emit(\'publish-platform\', \'stop\', (platformPublish.planState || platformPublish.preview?.activePublish)?.planHash)">停止分步发布</a-button>\n        <a-button v-if="platformPublish" :loading="platformPublish.loading" :disabled="submitting || preparing || !platformPublish.ontologyId" @click="$emit(\'publish-platform\')">发布本体到 OntoPlato</a-button>\n        <a-button :disabled="submitting" @click="submit(true)">{{ $t(\'保存为待提交版本\') }}</a-button>')
 replace('  delivery: { type: Object, default: null },\n})', '  delivery: { type: Object, default: null },\n  platformPublish: { type: Object, default: null },\n})')
 replace("const emit = defineEmits(['update:open', 'confirm', 'retry', 'go-to-sync', 'go-to-governance', 'initialize-target'])", "const emit = defineEmits(['update:open', 'confirm', 'retry', 'go-to-sync', 'go-to-governance', 'initialize-target', 'publish-platform', 'check-platform-publish'])")
 return source
}const originalProjectPath=(src+'views/project-workbench/ProjectWorkbench.vue').replaceAll('\\','/');
const originalProjectStyles=parse(readFileSync(originalProjectPath,'utf8'),{filename:originalProjectPath}).descriptor.styles.filter(style=>style.scoped).map(style=>`<style scoped>${style.content}</style>`).join('\n');
const nativeAdaptersPlugin={name:'gewu-native-adapters',enforce:'pre',transform(code,id){
 const normalized=id.replaceAll('\\','/').split('?')[0];
 if(normalized===panelRegistryPath&&!id.includes('?')){
   return {code:adaptWorkbenchPanelRegistrySource(code,file('adapters/fusion-panels.mjs')),map:null};
 }
 if(normalized===firstPublishModalPath&&!id.includes('?'))return {code:platformPublishModal(code),map:null};
 if(normalized===ontologyGraphPath&&!id.includes('?')){
  const {descriptor}=parse(code,{filename:ontologyGraphPath});
  const classNames=node=>String(node?.props?.find(prop=>prop.type===6&&prop.name==='class')?.value?.content||'').split(/\s+/);
  const rootEl=descriptor.template.ast.children.find(node=>node.type===1&&node.tag==='div'&&classNames(node).includes('workbench-ontology-graph'));
  if(!rootEl)throw new Error('Original WorkbenchOntologyGraph root was not found');
  const stage=rootEl.children.find(node=>node.type===1&&node.tag==='div'&&classNames(node).includes('graph-stage'));
  if(!stage)throw new Error('Original WorkbenchOntologyGraph graph-stage branch was not found');
  const open=code.slice(rootEl.loc.start.offset,stage.loc.start.offset);
  // The graph member owns relation/process only. Sources have their own
  // projection. Do not ask Vue to resolve other, never mounted workspaces.
  const siblings=new Set(['WorkbenchEmptyGuide','WorkbenchSourceStructureGraph','WorkbenchKnowledgeWorkspace','WorkbenchAnalyticsSemanticList'])
  let stageSource=code.slice(stage.loc.start.offset,stage.loc.end.offset)
  for(const child of stage.children.filter(child=>siblings.has(child.tag))){
    stageSource=stageSource.replace(child.loc.source,'')
  }
  stageSource=stageSource.replace(`<template v-else-if="activeGraphView === 'relation'">`,`<template v-if="activeGraphView === 'relation'">`)
  assert(stageSource.includes('<WorkbenchRelationGraph')&&stageSource.includes('<WorkbenchProcessGraph'))
  const close=code.slice(rootEl.loc.end.offset-6,rootEl.loc.end.offset);
  const template='<template>\n'+open+stageSource+close+'\n</template>';
  const styles=descriptor.styles.map(style=>`<style${style.scoped?' scoped':''}>${style.content}</style>`).join('\n');
  return {code:template+'\n<script setup>\n'+ontologyGraphAdapterScript+'\n</script>\n'+styles,map:null};
 }
 if(normalized===nativeWorkbenchPath&&!id.includes('?'))return {code:code+'\n'+originalProjectStyles,map:null};
 return null;
}};
const originals={};
function source(name, path) {
  const raw=read('../../ui/src/'+path+'.vue').replaceAll('\r','');
  const {descriptor,errors}=parse(raw);assert.deepEqual(errors,[]);
  originals[name]={raw,descriptor,path};
  const lines=raw.split('\n');
  return (a,b,guard)=>{const section=lines.slice(a-1,b).join('\n');assert(section.includes(guard),`${name}:${a} changed, confirm ${guard}`);return section};
}
const shell=source('shell','layouts/ProjectLayout');
const project=source('project','views/project-workbench/ProjectWorkbench');
const head=source('head','views/project-workbench/WorkbenchRightPanel');
const modeToolbar=source('modeToolbar','views/ontology-modeling/components/OntologyModelingToolbar');
const graphTabsStyle=originals.modeToolbar.descriptor.styles.map(x=>x.content).join('\n').match(/\.tb-view-tabs\s*\{[\s\S]*?\.tb-view-tab\.active\s*\{[^}]*\}/)?.[0]||'';
assert(graphTabsStyle.includes('tb-view-tab')&&graphTabsStyle.includes('background: #fff'),'Original ontology mode tabs styles were not found');
const view=source('view','components/ai/ChatView');
const canvas=source('canvas','views/project-workbench/WorkbenchOntologyGraph');
const detail=source('detail','views/project-workbench/WorkbenchResourceDetailPanel');
const inspector=source('inspector','views/project-workbench/WorkbenchInspectorPanel');
const styles = name => originals[name].descriptor.styles.map(x=>`<style${x.scoped?' scoped':''}>${x.content}</style>`).join('\n');
const moduleId=root+'ModelingWorkspace.vue';
const sdkComponentOut=process.env.MODELING_SDK_COMPONENT_OUT
const viewNames=[
  'GewuSessionList',
  'GewuBusinessQuestions',
  'GewuSourceBrowser',
  'GewuOntologyGraph',
  'GewuModelingReport',
  'GewuSourceChanges',
  'GewuGovernanceChecks',
  'GewuReleaseVersions',
  'GewuReleasePublish',
  'GewuReleaseWaiver',
  'GewuVersionDiff',
  'GewuOntologyLocks',
  'GewuManualCanvas',
  'GewuMappingWizard'
]
const viewImports=viewNames.map(name=>"import "+name+" from '"+file('builtin/views/'+name+'.vue')+"'").join('\n')
const builtinEntry=root+'GewuMembers.js'
const memberPlugin={
 name:'gewu-projection-members',enforce:'pre',
 resolveId(id){if(id.replaceAll('\\','/').endsWith('/GewuMembers.js'))return builtinEntry},
 load(id){if(id===builtinEntry)return viewImports+"\nexport {default} from './ModelingWorkspace.vue'\nexport {"+viewNames.join(',')+"}"}
}

import {manualSections} from './adapters/manual-sections.mjs'
const sections=manualSections({src,ui})
const manualOpsPath=file('adapters/manual-operations.mjs')
const chatContextPath=file('adapters/source-context.mjs')
// Reuse the native graph's payload builders without importing its stores or HTTP client.
const graphLogic=originals.canvas.descriptor.scriptSetup.content
const objectFields=graphLogic.match(/const objectPayload = \{[\s\S]*?\n  \}/)?.[0]
const relationPayload=graphLogic.match(/function buildRelationSavePayload\(\) \{[\s\S]*?\n\}/)?.[0]
assert(objectFields&&relationPayload,'Native graph payload builders changed')
// Use original context builders with OntoPlato session operations.
const runtimeSource=read('../../ui/src/stores/ai-runtime.ts').replaceAll('\r','').split('\n')
function runtimePart(first,last,guard){
 const body=runtimeSource.slice(first-1,last).join('\n')
 assert(body.includes(guard),'Native AI binding changed: '+guard)
 return body
}
const runtimeHelpers=ui('esbuild').transformSync(`
function nativeRuntimeHelpers(currentPageContext){
 ${runtimePart(1124,1133,'function normalizeContextRef')}
 ${runtimePart(2273,2292,'function buildPageExecutionContextEvidence')}
 ${runtimePart(2722,2727,'function extractRouteEvidence')}
 ${runtimePart(2661,2708,'function buildPageActionMessage')}
 return {buildPageActionMessage,buildPageExecutionContextEvidence,normalizeContextRef}
}
`,{loader:'ts'}).code
const layout=`<script setup>
${sdkComponentOut?'':viewImports}
import {selectWorkbenchPanel,closeWorkbenchPanel,closeOtherWorkbenchPanels,closeAllWorkbenchPanels,workbenchSelectedMenuKey,fusionWorkbenchPanelMenu} from '${file('adapters/workbench-panel-tabs.mjs')}'
import {publishPlatformOntologyThroughBridge} from '${file('../shared/platform-ontology-publish.mjs')}'
import ManualWorkspace from 'gewu-manual-workspace'
import WorkbenchManualModelingWorkbench from '@/views/project-workbench/WorkbenchManualModelingWorkbench.vue'
import ObjectModal from '@/views/ontology-modeling/components/ObjectModal.vue'
import RelationModal from '@/views/ontology-modeling/components/RelationModal.vue'
import CanvasAttributeEditor from '@/views/project-workbench/manual-canvas/CanvasAttributeEditor.vue'
import {useOntologyModals} from '@/views/ontology-modeling/composables/useOntologyModals.js'
import {relationshipDefinitionPayload,isObjectRelationship} from '@/views/ontology-modeling/objectRelationshipDefinition.js'
import {createUuid} from '@/utils/uuid.js'
import {createWorkbenchRefreshOrchestrator,dispatchBusinessRefreshOnce} from '@/utils/businessRefresh.js'
import {buildDatasourceHarnessPayload} from '@/utils/dataAccessWorkbench.js'
import {buildProjectWideAiExecutionContext} from '@/views/project-workbench/workbenchMappingActions.js'
import {wizardBatches,scoreBySource} from '${file('adapters/wizard-sources.mjs')}'
import {conversationTurns,interruptOf,decisionAnswer} from '${file('adapters/conversation-projection.mjs')}'
import {createUnsettledWriteController,unsettledWriteSummary} from '${file('adapters/unsettled-writes.mjs')}'
import {modelGraph,checkedOntology,currentOntologyEvidence,canvasEvidence,turnCanvasEvidence,serviceReadbackKey,sourceReadbackKey,sourcePreview,proposalsFor,proposalConflicts,assertWritable} from '${chatContextPath}'
import { TableOutlined } from '@ant-design/icons-vue'
import AModal from 'ant-design-vue/es/modal'
import AInput from 'ant-design-vue/es/input'
import ASelect from 'ant-design-vue/es/select'
import AButton from 'ant-design-vue/es/button'
import { message as antMessage } from 'ant-design-vue'
import {resourceList, mentions, manualProjection} from './model-editor.mjs'
import {rulesFromDefinitions,buildRuleIndex,fieldStatus,attributeStatus,tableStats,objectStats,ruleIssues,preferredInspectorRule,nextLocalRuleId,typeCompatibility,detectTextStructure} from '@/views/project-workbench/manual-canvas/canvasRules.js'
const sourceFieldLabel=(source,fieldIndex)=>{const k=source?.key||'';const f=fieldIndex?.get?.(k)?.field;return String(f?.alias||f?.comment||f?.name||source?.fieldName||'').trim()}
import {computed,ref,reactive,watch,nextTick,onBeforeUnmount,onMounted} from 'vue'
import {inject,getCurrentInstance} from 'vue'
import {connectView} from '../modeling/builtin/view-state.mjs'
import {useMember,useMemberParam} from '@ontomato/sdk/panel'
import {t as $t} from '@/i18n'
import {CopyOutlined,CloseOutlined,FullscreenOutlined,FullscreenExitOutlined,EditOutlined,DeleteOutlined} from '@ant-design/icons-vue'
import ATooltip from 'ant-design-vue/es/tooltip'
import ASpace from 'ant-design-vue/es/space'
import APopover from 'ant-design-vue/es/popover'
import ADropdown from 'ant-design-vue/es/dropdown'
import AMenu from 'ant-design-vue/es/menu'
import {MenuItem as AMenuItem} from 'ant-design-vue/es/menu'
import PanelToggleIcon from '@/components/app-shell/PanelToggleIcon.vue'
import WorkbenchWindowHost from '@/components/workbench/WorkbenchWindowHost.vue'
import ChatComposer from '@/components/ai/ChatComposer.vue'
import ChatMessage from '@/components/ai/ChatMessage.vue'
import WorkbenchProcessGraph from '@/views/project-workbench/WorkbenchProcessGraph.vue'
import OntologyModelTree from '@/views/project-workbench/components/OntologyModelTree.vue'
import WorkbenchModelingReportModal from '@/views/project-workbench/WorkbenchModelingReportModal.vue'
import WorkbenchGovernanceTodoCenter from '@/views/project-workbench/WorkbenchGovernanceTodoCenter.vue'
import WorkbenchChangeTodoCenter from '@/views/project-workbench/WorkbenchChangeTodoCenter.vue'
import WorkbenchSourceChangeDetailDrawer from '@/views/project-workbench/WorkbenchSourceChangeDetailDrawer.vue'
import {isActiveWorkbenchChange} from '@/views/project-workbench/workbenchChangeState.js'
import {changeTypeLabel} from '@/views/project-workbench/workbenchChangeLabels.js'
import {normalizeChangeStatus} from '@/views/project-workbench/changePresentation.js'
import WorkbenchGovernanceModal from '@/views/project-workbench/WorkbenchGovernanceModal.vue'
import WorkbenchFirstPublishModal from '@/views/project-workbench/WorkbenchFirstPublishModal.vue'
import WorkbenchReleaseWaiverModal from '@/views/project-workbench/WorkbenchReleaseWaiverModal.vue'
import WorkbenchVersionDiffCanvas from '@/views/project-workbench/WorkbenchVersionDiffCanvas.vue'
import {governanceModalTabs} from '@/views/project-workbench/workbenchConfig.js'
import CanvasAttributeRows from '@/views/project-workbench/manual-canvas/CanvasAttributeRows.vue'
import CanvasInstanceDataset from '@/views/project-workbench/manual-canvas/CanvasInstanceDataset.vue'
import CanvasCompositionDataset from '@/views/project-workbench/manual-canvas/CanvasCompositionDataset.vue'
import RowUnionEditor from '@/views/project-workbench/manual-canvas/RowUnionEditor.vue'
import JoinEditor from '@/views/project-workbench/manual-canvas/JoinEditor.vue'
import CanvasJointExtraction from '@/views/project-workbench/manual-canvas/CanvasJointExtraction.vue'
import {buildWorkbenchModelingReportPanelData} from '@/views/project-workbench/workbenchModelingReportBuilder.js'
import {zeroSampleRelationshipKeys,relationshipSampleMatchedCount,relationshipValidationKeys,relationshipDiagnosticOutcome} from '@/views/project-workbench/workbenchRelationshipDiagnostics.js'
import {graphSubset} from './graph-data.mjs'
import {artifactLinkTarget,artifactPreviewFailure} from '${file('adapters/artifact-links.mjs')}'
import {buildOntologyObjectTree,buildOntologyAttributeNodes} from '@/views/project-workbench/workbenchTreeBuilders.js'
import WorkbenchDomainRail from '@/views/project-workbench/components/WorkbenchDomainRail.vue'
import OntologyModelingToolbar from '@/views/ontology-modeling/components/OntologyModelingToolbar.vue'
import WorkbenchSourceDataPreviewDrawer from '@/views/project-workbench/WorkbenchSourceDataPreviewDrawer.vue'
import WorkbenchOntologyLockModal from '@/views/project-workbench/WorkbenchOntologyLockModal.vue'
import {buildOntologyLockRows,collectOntologyLockTargetsByKeys,resolveOntologyLockTarget} from '@/views/project-workbench/workbenchOntologyLocks.js'
import {graphSnapshot} from './graph-data.mjs'
import NativeWorkbench from '../modeling/adapters/NativeWorkbench.vue'
import {conversation, sessionRow} from './modeling-session.mjs'
import {provide} from 'vue'
const member=useMember()
const archiveTarget=useMemberParam('archiveTarget')
const bridge=inject('gewu.modeling.ops.v1',null)
const presentation=inject('gewu.presentation',()=>({}))
const canvasSession=ref(null)
function requireBridge(){if(!bridge)throw new Error('请从格物本体建模面板打开会话');return bridge}
const host={instance:{
  memberPathOf:key=>key===member.key?[{slot:key}]:[],
  operationIdOf:(key,name)=>{if(key!==member.key||!Object.hasOwn(member.projection.operations||{},name))throw new Error('操作未声明');return name},
  writeOperation:(name,{call})=>requireBridge().run(name,call)
}}
const agent=useMemberParam('agentTarget'), session=useMemberParam('sessionTarget')
const candidates=member.data.use('candidates')
// The model and the chat refer to the same DataGov project, never to the platform schema.
const workingGraph=computed(()=>modelGraph(nativeOntologyModel.value?.graph))
const directPreview=ref(null)
const graph=computed(()=>directPreview.value?.graph||workingGraph.value)
const selected=ref(null),resources=computed(()=>resourceList(graph.value).map(r=>({...r,ref:{className:'working',primaryKey:r.id}})))
const graphKey=computed(()=>'working:'+(nativeOntologyModel.value?.updated_at||'')+':'+(directPreview.value?.stamp||0))
const directMappingOpen=ref(false),wizardSource=ref(0),wizardTable=ref('')
let wizardEpoch=0
const wizardProposals=new Map()
watch(directMappingOpen,()=>{
 wizardEpoch++
 wizardProposals.clear()
 if(!directMappingOpen.value){wizardSource.value=0;wizardTable.value=''}
},{flush:'sync'})
function clearProposals(){directMappingOpen.value=false}
function openDirectMappingModal(source=0,table=''){
 const {projectId,ontologyId,error}=nativeModelContext.value
 if(!projectId||!ontologyId)return antMessage.warning(error||'请先打开本体工作稿。')
 wizardSource.value=Number(source);wizardTable.value=table
 directMappingOpen.value=true
}
async function openWizardCanvas(){clearProposals();await openManualCanvas()}
async function openWizardScope(payload={}){
 handleSelectPanel('ontology.data');await nextTick()
 const id=Number(payload.datasource_id||payload.relationship_mapping?.datasource_id||wizardSource.value)
 const page=sourcePage.value
 if(!page)return antMessage.warning('未能加载数据来源面板')
 await page.refresh()
 const node=page.sources.find(row=>Number(row.datasourceId||row.id)===id)
 if(!node)return antMessage.warning('请在数据来源中选择要调整建模范围的来源')
 page.openModelingScope(node)
}
async function syncWorking(){
 releaseLifecycleSummary.value=null
 await loadNativeModelContext()
 if(!nativeOntologyModel.value)throw Error(nativeModelContext.value.error||'工作稿回读失败，请刷新核实。')
 await loadReleaseChainState()
}
provide('gewu.wizard', {
 source:wizardSource,
 batches:body=>wizardBatches(body,[...wizardProposals.values()].map(v=>JSON.parse(v))),
 score:rows=>scoreBySource(rows,[...wizardProposals.values()].map(v=>JSON.parse(v)),requireBridge()),
 async proposal(project,datasource,data){
  const epoch=wizardEpoch,ops=requireBridge(),scope=await ops.readDataSources()
  if(Number(scope.projectId)!==project||Number(scope.ontologyId)!==data.ontologyId)throw Error('当前工作稿已变化，请重新打开向导')
  const table=Number(datasource)===wizardSource.value?wizardTable.value:''
  const [proposal]=await proposalsFor(ops,scope,[datasource],table)
  if(wizardEpoch!==epoch||!directMappingOpen.value)throw Error('本次向导已关闭')
  const occupied=new Set([...wizardProposals].filter(([id])=>id!==Number(datasource)).flatMap(([,p])=>JSON.parse(p).entities.map(e=>e.table_name.toLowerCase())))
  if(proposal.entities.some(e=>occupied.has(e.table_name.toLowerCase())))throw Error('所选数据来源存在同名表，请逐源建模，避免字段错配')
  wizardProposals.set(Number(datasource),JSON.stringify(proposal))
  return proposal
 },
 async verify(project,ontology,scope){
  const epoch=wizardEpoch,ops=requireBridge(),model=await ops.readOntologyModel(ontology)
  const row=model?.data??model
  if(Number(row?.id)!==ontology||Number(row?.project_id)!==project)throw Error('项目或本体已变更，请重新确认')
  const graph=typeof row.model_json==='string'?JSON.parse(row.model_json):row.model_json
  for(const [id,original] of wizardProposals){
   const [fresh]=await proposalsFor(ops,scope,[id],JSON.parse(original).table)
   if(!fresh.scope_hash||JSON.stringify(fresh)!==original)throw Error('来源或范围已变更，请重新打开向导')
   const conflicts=proposalConflicts(fresh,graph)
   if(conflicts.length)throw Error('请先核对已占用的来源或对象标识：'+conflicts.join('、'))
  }
  if(epoch!==wizardEpoch||!directMappingOpen.value)throw Error('本次向导已关闭')
 },
 async authorize(project,ontology){
  if(!directMappingOpen.value||!nativeModelContext.value.canEdit||nativeModelContext.value.projectId!==project||nativeModelContext.value.ontologyId!==ontology)throw Error('工作稿已切换或无编辑权限')
  return assertWritable(requireBridge(),project,ontology)
  }
})
// The compatibility manual canvas keeps its own legacy toolbar. Route every
// structural entry visibly shown there through the native editors below so
// writes keep their full form payload and explicit host confirmation.
provide('gewu.manual.native.v1', Object.freeze({
  createObject(domainKey = '') {
    openEditor('node')
    if (domainKey && showObjectModal.value) objectForm.domain = String(domainKey)
  },
  editObject(className) {
    handleNativeEditObject({ class_name: className })
  },
  createRelation(fromClass = '') {
    handleNativeCreateRelation({ fromclass: fromClass })
  },
  editRelation(target = {}) {
    const raw = String(target?.key || target?.relationship_key || target?.id || '')
    const key = raw.startsWith('edge:') ? raw.slice(5) : raw
    const row = resources.value.find(item => item.key === 'edge:' + key)
    if (!row) { notice.value = '未找到可编辑的本体关系'; return }
    void openEditor('edge', {}, row)
  },
  createDomain() {
    openManualDomainEditor(null)
  },
  editDomain(domainKey) {
    if (domainKey) openManualDomainEditor(String(domainKey))
  },
  createFromTable(table = {}) {
    const name = String(table?.tableName || table?.name || '').trim()
    if (!name) return
    if (table.key) manualSelectedTableKey.value = String(table.key)
    manualNotice.value = '请在原生对象编辑器核对身份与来源后确认创建；本次暂不自动生成字段映射。'
    openEditor('node')
    if (showObjectModal.value) {
      objectForm.class_name = name
      objectForm.class_alias = String(table.alias || name)
    }
  }
}))
function openWorkingChecks(){
 handleSelectPanel('ontology.model')
 governanceCenterTab.value='check';governanceTodoCenterOpen.value=true
 void syncWorking().catch(e=>{notice.value=e.message})
}
const graphRef=ref(null),manualOpen=ref(false),mentionKey=ref(''),graphSavedPositions=ref({})
const manualMountKey=ref(0)
const manualTables=ref([]),manualRules=ref([]),manualBaseRules=ref([]),manualLoadError=ref(''),manualMappingError=ref(''),manualMode=ref('proj'),manualSourceSearch=ref(''),manualTreeSearch=ref(''),manualSelectedTableKey=ref(''),manualFocusClass=ref(''),manualFocusMode=ref('table'),manualExpandedKey=ref(''),manualProjectId=ref(0),manualOntologyId=ref(0),manualSamplesOpen=ref(false),manualSampleTable=ref(null),manualCollapsedSources=ref(new Set()),manualExpandedSourceTables=ref(new Set()),manualCollapsedDomains=ref(new Set()),manualExpandedObjects=ref(new Set()),manualDomainOverrides=ref({}),manualBaseDomainOverrides=ref({}),manualSavedDraftRevision=ref(0),manualSavedDraftKey=ref(''),manualNotice=ref('')
const manualFocusFieldKey=ref(''),manualFocusAttributeKey=ref(''),manualFocusRuleId=ref(''),manualAddTargetRuleId=ref('')
const manualInspector=reactive({open:false,kind:'field',fieldKey:'',attributeKey:'',ruleId:'',anchor:{x:24,y:120},maxHeight:720})
const manualHostBounds=reactive({left:0})
const manualCanvasViewportWidth=ref(640)
function manualMeasureCanvasViewport(){const el=document.querySelector('.mcv-main');const w=el?el.clientWidth:0;if(w>0)manualCanvasViewportWidth.value=w}
const manualHostRootStyle=ref({})
let manualObserver
function attachCanvasHost(){
 const center=document.querySelector('.shell-center')
 const rails=[...document.querySelectorAll('.platform-rail-slot,.platform-rail')]
 const host=center?.closest('.platform-app-body')||center?.closest('.project-layout')
 const measure=()=>{
   const box=host?.getBoundingClientRect()
   const framed=rails.length && box?.width>0 && box?.height>0
   const left=Math.max(framed?box.left:0,...rails.map(el=>el.getBoundingClientRect().right))
   manualHostBounds.left=left
   manualHostRootStyle.value={left:left+'px',top:(framed?box.top:0)+'px',right:(framed?Math.max(0,innerWidth-box.right):0)+'px',bottom:(framed?Math.max(0,innerHeight-box.bottom):0)+'px'}
 }
 manualObserver=new ResizeObserver(measure)
 for(const el of [...rails,host].filter(Boolean))manualObserver.observe(el)
 measure()
}
watch(manualOpen,open=>{manualObserver?.disconnect();if(open)attachCanvasHost()},{flush:'sync'})
onBeforeUnmount(()=>manualObserver?.disconnect())
const manualPreviewCache=new Map()
let manualSampleRequestSeq=0
const manualPinnedTables=ref([]),manualPinnedObjects=ref([]),manualCardImport=ref(null)
const manualRowOrders=ref({}),manualRowOrderEpoch=ref(0),manualDoneTables=ref([]),manualCardPositions=ref({})
const manualEditableCanvasRef=ref(null),manualCanvasWorldRef=ref(null),manualWire=ref(null),manualWireGhostPath=ref(''),manualDropAttrKey=ref(''),manualDropFieldKey=ref(''),manualWires=ref([])
const manualSamplePanelOpen=ref(false),manualSamplePanelTableKey=ref(''),manualCanvasSampleLoading=ref(false),manualCanvasSampleColumns=ref([]),manualCanvasSampleRows=ref([]),manualCanvasSampleError=ref('')
const manualAttributeEditorRef=ref(null),manualSaving=ref(false)
const nativeLocks=ref([]),nativeModelData=ref(null),nativeOntologyModel=ref(null)
const governanceTodoState=ref({loaded:false,loading:false,error:'',items:[],count:0,blockingCount:0,ignoredCount:0,publishSteps:[],counts:{},qualityFindingItems:[],stats:null})
const governanceTodoCenterOpen=ref(false),governanceCenterTab=ref('check'),governanceCheckState=ref(null),governanceCheckPending=ref(false),workbenchCoverageSummary=ref({})
const governanceVersionTab=ref('working')
const releaseLifecycleSummary=ref(null),releaseCandidates=ref([]),releaseVersions=ref([]),releaseRollbacks=ref([]),releaseNextVersion=ref(''),releaseLoading=ref(false),releaseError=ref('')
const releaseSelectedCandidate=ref(null),releaseActiveSnapshot=ref(null),releaseFindings=ref([]),releaseWaiverOpen=ref(false),releaseWaiverSubmitting=ref(false)
const releaseFirstPublishOpen=ref(false),releaseFirstPublishSubmitting=ref(false),releaseFirstPublishPreparing=ref(false),releaseFirstPublishError=ref(''),releaseFirstPublishBlockedHint=ref(''),releaseFirstPublishBlockedKind=ref('waiver'),releaseFirstPublishVersion=ref(''),releaseFirstPublishPublishedVersion=ref(''),releasePublishedDelivery=ref(null)
const releaseDiffOpen=ref(false),releaseDiffLoading=ref(false),releaseDiffData=ref({diff:null,draftGraph:{},targetGraph:{},targetLabel:''})
const manualZoom=ref(1),panState=reactive({active:false,x:0,y:0,startX:0,startY:0,originX:0,originY:0})
const manualSelectionMode=ref(false),manualSelectedFields=ref([]),manualSelectedAttributes=ref([]),manualPickMode=ref(''),manualPickRuleId=ref('')
const manualOnlyUnresolved=ref(false),manualShowTip=ref(false)
const manualInstanceDatasetOpen=ref(false),manualCompositionOpen=ref(false),manualCompositionEditorOpen=ref(false),manualCompositionTables=ref([]),manualCompositionSelection=ref([]),manualCompositionPlan=ref(null),manualJointTableKey=ref('')
const manualPreviewEpoch=ref(0),manualFieldStatusFilter=ref(''),manualAttributeStatusFilter=ref('')
const ontologyLockModal=reactive({open:false,mode:'lock',targets:[]}),ontologyLockSaving=ref(false)
const nativeModelContext=ref({loaded:false,error:'',projectId:0,ontologyId:0,canEditStructure:false,canCreateObject:false,canPublish:false,canConfirm:false,canEdit:false,modelingScopeCanEdit:false,relationEditingSupported:false,mappingDefinitions:[]})
function normalizeStoredLayoutNodes(raw){if(Array.isArray(raw)){return Object.fromEntries(raw.filter(item=>item&&item.id&&Number.isFinite(Number(item.x))&&Number.isFinite(Number(item.y))).map(item=>[String(item.id),{x:Number(item.x),y:Number(item.y)}]))}if(raw&&typeof raw==='object'){return Object.fromEntries(Object.entries(raw).filter(([,point])=>point&&Number.isFinite(Number(point.x))&&Number.isFinite(Number(point.y))).map(([id,point])=>[String(id),{x:Number(point.x),y:Number(point.y)}]))}return {}}
let contextEpoch=0
async function loadNativeModelContext(valid=()=>true){
 const epoch=++contextEpoch
 try{
  const activeBridge=requireBridge()
  if(typeof activeBridge.readPermissionSnapshot!=='function')throw Error('当前格物面板不支持读取权限快照')
  const [scope,permissionPayload]=await Promise.all([activeBridge.readDataSources(),activeBridge.readPermissionSnapshot()])
  if(epoch!==contextEpoch||!valid())return
  sourceCount.value=scope.sources?.length||0
  const projectId=Number(scope?.projectId||0),ontologyId=Number(scope?.ontologyId||0)
  const snapshot=permissionPayload?.data||permissionPayload||{}
  if(!projectId||(!ontologyId&&!scope.emptyProject))throw Error('当前项目未返回有效的项目或本体上下文')
  const projectPermissions=snapshot.project_permissions?.[String(projectId)]
  const permissionCodes=Array.isArray(projectPermissions)?projectPermissions:(Array.isArray(projectPermissions?.permissions)?projectPermissions.permissions:[])
  const isSuperuser=snapshot.current_user?.is_superuser===true
  if(!ontologyId){
   clearProposals();manualTables.value=normalizeManualTables(scope)
   nativeModelData.value=null;nativeOntologyModel.value=null;nativeLocks.value=[];graphSavedPositions.value={}
   governanceTodoState.value={loaded:false,items:[],count:0,blockingCount:0};governanceCheckState.value=null;workbenchCoverageSummary.value={}
   nativeModelContext.value={projectId,ontologyId:0,loaded:false,emptyProject:true,canEdit:isSuperuser||permissionCodes.includes('ontology.model.edit'),mappingDefinitions:[]}
   return
  }
  const relationEditingSupported=['createObjectType','updateObjectType','deleteObjectType','createModelRelation','updateModelRelation','deleteModelRelation'].every(key=>typeof activeBridge[key]==='function')
  let mappingDefinitions=[]
  try{const mappingPayload=await activeBridge.readMappings(ontologyId);mappingDefinitions=Array.isArray(mappingPayload)?mappingPayload:(Array.isArray(mappingPayload?.mapping_definitions)?mappingPayload.mapping_definitions:(Array.isArray(mappingPayload?.data?.mapping_definitions)?mappingPayload.data.mapping_definitions:(Array.isArray(mappingPayload?.data)?mappingPayload.data:[])))}catch{}
  const tables=normalizeManualTables(scope)
  const safeRead=(fn,...args)=>typeof fn==='function'?Promise.resolve().then(()=>fn.apply(activeBridge,args)).catch(()=>null):Promise.resolve(null)
  const [layoutPayload,lockPayload,modelPayload,governancePayload,coveragePayload,checkPayload]=await Promise.all([
   safeRead(activeBridge.readLayout,ontologyId,'gewu-working'),
   safeRead(activeBridge.readLocks,ontologyId),
   safeRead(activeBridge.readOntologyModel,ontologyId),
   safeRead(activeBridge.readGovernanceTodos,ontologyId,true),
   safeRead(activeBridge.readWorkbenchCoverage,ontologyId),
   safeRead(activeBridge.readWorkbenchChecks,ontologyId,true),
  ])
  if(epoch!==contextEpoch||!valid())return
  manualTables.value=tables
  if(nativeModelContext.value.loaded&&(nativeModelContext.value.ontologyId!==ontologyId||nativeModelContext.value.projectId!==projectId))clearProposals()
  const layoutRoot=layoutPayload?.data??layoutPayload??null
  graphSavedPositions.value=normalizeStoredLayoutNodes(layoutRoot?.nodes)
  const locksRoot=lockPayload?.data??lockPayload??{}
  nativeLocks.value=Array.isArray(locksRoot?.locks)?locksRoot.locks:[]
  const model=checkedOntology(modelPayload,{projectId,ontologyId})
  nativeModelData.value=model.graph
  nativeOntologyModel.value=model
  const checks=checkPayload?.data??checkPayload
  const governanceRoot=checks?.check_state?.status==='current'&&Array.isArray(checks.governance?.items)?checks.governance:governancePayload?.data??governancePayload??null
  governanceTodoState.value=Array.isArray(governanceRoot?.items)?{loaded:true,loading:false,error:'',items:governanceRoot.items,count:Number(governanceRoot.count||governanceRoot.items.length||0),blockingCount:Number(governanceRoot.blocking_count||0),ignoredCount:Number(governanceRoot.ignored_count||0),publishSteps:Array.isArray(governanceRoot.publish_steps)?governanceRoot.publish_steps:[],counts:governanceRoot.counts||{},qualityFindingItems:Array.isArray(governanceRoot.quality_finding_items)?governanceRoot.quality_finding_items:[],stats:governanceRoot.stats||null}:{loaded:false,loading:false,error:'治理待办读取失败',items:[],count:0,blockingCount:0,ignoredCount:0,publishSteps:[],counts:{},qualityFindingItems:[],stats:null}
  const coverageRoot=coveragePayload?.data??coveragePayload??null
  workbenchCoverageSummary.value=coverageRoot&&typeof coverageRoot==='object'?coverageRoot:{}
  const checkRoot=checkPayload?.data??checkPayload??null
  governanceCheckState.value=checkRoot?.check_state||null
  nativeModelContext.value={loaded:true,error:'',projectId,ontologyId,canEditStructure:isSuperuser||permissionCodes.includes('ontology.edit'),canCreateObject:isSuperuser||permissionCodes.includes('ontology.model.edit'),canPublish:isSuperuser||permissionCodes.includes('ontology.publish'),canConfirm:isSuperuser||permissionCodes.includes('ontology.version.confirm'),canEdit:isSuperuser||permissionCodes.includes('ontology.model.edit'),modelingScopeCanEdit:scope?.modelingScope?.loaded===true&&scope.modelingScope.can_edit===true,relationEditingSupported,mappingDefinitions}
 }catch(error){if(epoch!==contextEpoch||!valid())return;clearProposals();nativeModelContext.value={loaded:false,error:error?.message||'无法读取当前模型上下文和权限',projectId:0,ontologyId:0,canEditStructure:false,canCreateObject:false,canPublish:false,canConfirm:false,canEdit:false,modelingScopeCanEdit:false,relationEditingSupported:false,mappingDefinitions:[]};nativeLocks.value=[];nativeModelData.value=null;nativeOntologyModel.value=null;governanceTodoState.value={loaded:false,loading:false,error:'',items:[],count:0,blockingCount:0,ignoredCount:0,publishSteps:[],counts:{},qualityFindingItems:[],stats:null};workbenchCoverageSummary.value={};governanceCheckState.value=null}
}
function manualAttributeKey(className,attributeName){return String(className||'').trim()+'::'+String(attributeName||'').trim()}
function cloneManualRules(rows){return (rows||[]).map(rule=>({...rule,sources:(rule.sources||[]).map(source=>({...source})),targets:(rule.targets||[]).map(target=>({...target})),params:JSON.parse(JSON.stringify(rule.params||{}))}))}
function manualRuleIsDraft(rule){return Boolean(rule&&rule.dirty)}
function manualRemappingSource(source){const datasourceId=Number(source?.datasourceId);if(!datasourceId||!source?.tableName||!source?.fieldName)return null;return {datasource_id:datasourceId,table_name:String(source.tableName),field_name:String(source.fieldName),...(source.fieldType?{field_type:String(source.fieldType)}:{})}}
function manualRemappingDraftPayload(){const field_mappings=[],remove_mapping_keys=[];for(const rule of manualRules.value||[]){if(!(rule.dirty||rule.origin==='local'||rule.removed))continue;if(rule.removed){const key=String(rule.mappingId||'').trim();if(key&&!key.startsWith('local_'))remove_mapping_keys.push(key);continue}if(String(rule.mode||'').includes('ignore'))continue;const sources=(rule.sources||[]).map(manualRemappingSource).filter(Boolean);const targets=(rule.targets||[]).filter(target=>target&&target.className&&target.attributeName);if(!sources.length||!targets.length)continue;const baseId=String(rule.mappingId||rule.id||('local_'+String(field_mappings.length+1))).trim();targets.forEach((target,targetIndex)=>{const id=targets.length>1?baseId+'::'+String(target.attributeName||targetIndex):baseId;field_mappings.push({id,source:sources[0],source_fields:sources,target:{entity_key:String(target.className),class_name:String(target.className),...(target.classAlias?{class_alias:String(target.classAlias)}:{}),attribute_name:String(target.attributeName),...(target.attributeAlias?{attribute_alias:String(target.attributeAlias)}:{})},semantic_mapping:{mapping_type:String(rule.mode||'direct'),confidence:1,is_manual:true,...(rule.note?{reasoning_summary:String(rule.note)}:{})}})})}return {field_mappings,remove_mapping_keys:[...new Set(remove_mapping_keys)]}}
function normalizeManualDomainKey(value){const raw=String(value||'').trim();return raw.startsWith('domain:')?raw.slice(7):raw}
const manualGraph=computed(()=>{
 const overrides=manualDomainOverrides.value
 return {...graph.value,classes:(graph.value.classes||[]).map(cls=>({...cls,domain:overrides[cls.class_name]!==undefined?overrides[cls.class_name]:(cls.domain||'__unassigned__')}))}
})
function manualDomainInfo(key){const raw=String(key||'');const found=(graph.value.domains||[]).find(item=>[item.id,item.key,item.domain_key,item.name,item.name_zh].some(value=>String(value||'')===raw)||String(item.id||'')==='domain:'+raw);return {name:found?.name||found?.name_zh||found?.domain_name||(raw==='__unassigned__'?'未分组':raw),color:found?.color||'#64748b'}}
const manualFieldIndex=computed(()=>{const map=new Map();for(const table of manualTables.value){for(const field of table.fields||[]){map.set(field.key,{field,table,datasource:{id:table.datasourceId,name:table.datasourceName||'',schemaName:table.schemaName||''}})}}return map})
function manualFieldDisplayName(table,field){if(!table||!field)return '';const label=sourceFieldLabel({key:field.key,datasourceId:table.datasourceId,tableName:table.tableName,fieldName:field.name},manualFieldIndex.value);return String(label||field.alias||field.comment||field.name||'').trim()}
function manualFieldAliasText(table,field){const display=manualFieldDisplayName(table,field);const raw=String(field?.name||'').trim();return raw&&raw!==display?raw:''}
const manualAttributeIndex=computed(()=>{const map=new Map();for(const cls of manualGraph.value.classes||[]){for(const attr of cls.attributes||[]){const name=String(attr.name||attr.attr_key||'').trim();if(!name)continue;const key=manualAttributeKey(cls.class_name,name);map.set(key,{...attr,key,className:cls.class_name,classAlias:cls.class_alias||cls.class_name,name,alias:attr.alias||attr.name_zh||name,type:attr.type||attr.data_type||'',data_type:attr.type||attr.data_type||'',is_primary_key:Boolean(attr.isKey||attr.isPrimaryKey||attr.is_primary_key||String(attr.primaryKey)==='true'),nullable:attr.nullable})}}return map})
const manualRuleIndex=computed(()=>buildRuleIndex(manualRules.value))
const manualCanvasContext=computed(()=>({fieldIndex:manualFieldIndex.value,attributeIndex:manualAttributeIndex.value,sampleIndex:new Map(),byAttribute:manualRuleIndex.value.byAttribute,composition:manualCompositionContext.value}))
const manualTableStats=computed(()=>{const out={};for(const table of manualTables.value)out[table.key]=tableStats(table,manualRuleIndex.value,manualCanvasContext.value);return out})
const manualObjectStats=computed(()=>{const out={};for(const cls of manualGraph.value.classes||[])out[cls.class_name]=objectStats(cls.class_name,cls.attributes||[],manualRuleIndex.value,manualCanvasContext.value);return out})
function manualFieldStatus(key){return fieldStatus(key,manualRuleIndex.value,manualCanvasContext.value)}
function manualAttributeStatus(key){return attributeStatus(key,manualRuleIndex.value,manualCanvasContext.value)}
function manualTargetText(fieldKey){const names=[];const rows=(manualRuleIndex.value.byField.get(fieldKey)||[]).filter(rule=>!rule.removed&&rule.mode!=='field_ignore');for(const rule of rows){for(const target of rule.targets||[]){const attr=manualAttributeIndex.value.get(target.attrKey);const text=target.attributeAlias||attr?.alias||target.attributeName||attr?.name||'';if(text&&!names.includes(text))names.push(text)}}return names.join('、')}
const manualSelectedTable=computed(()=>manualTables.value.find(table=>table.key===manualSelectedTableKey.value)||null)
const manualProjectionFields=computed(()=>manualSelectedTable.value?(manualSelectedTable.value.fields||[]).map(field=>({...field,status:manualFieldStatus(field.key),target:manualTargetText(field.key)})):[])
const manualVisibleTables=computed(()=>{const query=String(manualSourceSearch.value||'').trim().toLowerCase();return manualTables.value.filter(table=>!query||[table.tableName,table.tableAlias,table.datasourceName,...(table.fields||[]).flatMap(field=>[field.name,field.alias])].some(value=>String(value||'').toLowerCase().includes(query)))})
const manualSourceGroups=computed(()=>{const groups=new Map();for(const table of manualVisibleTables.value){const key=table.datasourceId;if(!groups.has(key))groups.set(key,{key,name:table.datasourceName||'数据来源',tables:[],fieldCount:0});const group=groups.get(key);group.tables.push(table);group.fieldCount+=table.fields.length}return [...groups.values()]})
const manualDomainGroups=computed(()=>{const query=String(manualTreeSearch.value||'').trim().toLowerCase();const groups=new Map();for(const cls of manualGraph.value.classes||[]){const haystack=[cls.class_name,cls.class_alias,...(cls.attributes||[]).flatMap(attr=>[attr.name,attr.alias])];if(query&&!haystack.some(value=>String(value||'').toLowerCase().includes(query)))continue;const key=cls.domain||'__unassigned__';if(!groups.has(key)){const info=manualDomainInfo(key);groups.set(key,{key,name:info.name,color:info.color,objects:[]})}groups.get(key).objects.push(cls)}return [...groups.values()]})
const manualLineageClasses=computed(()=>(manualGraph.value.classes||[]).map(cls=>{const domain=cls.domain||'__unassigned__';const info=manualDomainInfo(domain);return {className:cls.class_name,alias:cls.class_alias||cls.class_name,domain,color:info.color,attributes:(cls.attributes||[]).map(attr=>{const name=String(attr.name||attr.attr_key||'').trim();return {...attr,key:manualAttributeKey(cls.class_name,name),attr_key:name,name,alias:attr.alias||attr.name_zh||name,type:attr.type||attr.data_type||'',isPrimaryKey:Boolean(attr.isKey||attr.isPrimaryKey||attr.is_primary_key||String(attr.primaryKey)==='true'),isIdentity:Boolean(attr.isKey||attr.isPrimaryKey||attr.is_primary_key||String(attr.primaryKey)==='true')}})}}))
const manualObjectGroups=computed(()=>manualLineageClasses.value.map(cls=>({className:cls.className,classAlias:cls.alias,attributes:(cls.attributes||[]).map(attr=>({key:attr.key,name:attr.name,alias:attr.alias,type:attr.type}))})))
const manualProjectionModel=computed(()=>{
 const base=manualProjection(manualGraph.value,manualTables.value,manualRules.value)
 const tables=(base.tables||[]).map(item=>{const table=manualTables.value.find(row=>row.key===item.key);const stats=manualTableStats.value[item.key]||{ok:0,dr:0,un:0,cf:0,ig:0};return {...item,fields:table?.fields?.length||0,ok:stats.ok,dr:stats.dr||0,un:stats.un,cf:stats.cf,ig:stats.ig}})
 const objects=(base.objects||[]).map(item=>{const cls=(manualGraph.value.classes||[]).find(row=>row.class_name===item.className);const stats=manualObjectStats.value[item.className]||{ok:0,dr:0,un:0,cf:0};return {...item,attrs:cls?.attributes?.length||0,ok:stats.ok,dr:stats.dr||0,un:stats.un,cf:stats.cf}})
 const edges=(base.edges||[]).map(edge=>{const tableKey=String(edge.from||'').replace(/^t:/,'');const className=String(edge.to||'').replace(/^o:/,'');const table=manualTables.value.find(row=>row.key===tableKey);const related=manualRules.value.filter(rule=>!rule.removed&&(rule.targets||[]).some(target=>target.className===className)&&(rule.sources||[]).some(source=>table&&String(source.datasourceId)===String(table.datasourceId)&&String(source.tableName||'').toLowerCase()===String(table.tableName||'').toLowerCase()));const issues=related.flatMap(rule=>ruleIssues(rule,manualCanvasContext.value));return {...edge,kind:issues.some(issue=>issue.level==='error')?'cf':'ok',draft:related.some(manualRuleIsDraft)}})
 return {...base,tables,objects,edges}
})
const manualFocusCanvasKey=computed(()=>manualFocusMode.value==='object'?manualFocusClass.value:manualSelectedTableKey.value)
const manualActiveObjectName=computed(()=>{
 const classes=manualLineageClasses.value||[]
 const valid=name=>classes.some(cls=>cls.className===name)
 if(manualFocusMode.value==='object'&&manualFocusClass.value&&valid(manualFocusClass.value))return manualFocusClass.value
 if(manualFocusMode.value==='table'){
  const table=manualSelectedTable.value
  if(table){const rule=manualRules.value.find(row=>!row.removed&&(row.sources||[]).some(source=>String(source.datasourceId)===String(table.datasourceId)&&String(source.tableName||'').toLowerCase()===String(table.tableName||'').toLowerCase())&&(row.targets||[])[0]?.className&&valid(row.targets[0].className));if(rule)return rule.targets[0].className}
  return ''
 }
 return manualFocusClass.value&&valid(manualFocusClass.value)?manualFocusClass.value:''
})
const manualEditableTables=computed(()=>{
 const keys=new Set()
 if(manualFocusMode.value==='table'&&manualSelectedTableKey.value)keys.add(manualSelectedTableKey.value)
 if(manualFocusMode.value==='object'&&manualActiveObjectName.value){for(const rule of manualRules.value){if(rule.removed||!(rule.targets||[]).some(target=>target.className===manualActiveObjectName.value))continue;for(const source of rule.sources||[]){const table=manualTables.value.find(item=>String(item.datasourceId)===String(source.datasourceId)&&String(item.tableName||'').toLowerCase()===String(source.tableName||'').toLowerCase());if(table)keys.add(table.key)}}}
 for(const key of manualPinnedTables.value)keys.add(key)
 return manualTables.value.filter(table=>keys.has(table.key))
})
const manualEditableObjects=computed(()=>{const names=new Set();if(manualActiveObjectName.value)names.add(manualActiveObjectName.value);for(const name of manualPinnedObjects.value)names.add(name);return manualLineageClasses.value.filter(cls=>names.has(cls.className))})
const manualCanvasWorldWidth=960
const manualCanvasWorldHeight=computed(()=>{const base=Math.max(620,160+Math.max(manualEditableTables.value.length,manualEditableObjects.value.length)*310);const extra=Object.values(manualCardPositions.value||{}).reduce((m,p)=>Math.max(m,Number(p?.top||0)+420),0);return Math.max(base,extra)})
function manualCanvasDefaultCardPosition(kind,key){const vw=Math.max(360,Number(manualCanvasViewportWidth.value)||640);const tableW=276,gap=16,pad=8;const objW=Math.max(220,Math.min(300,vw-tableW-gap-pad*2));if(kind==='table'){const index=Math.max(0,manualEditableTables.value.findIndex(table=>table.key===key));return {left:pad,top:92+index*310,width:tableW}}const index=Math.max(0,manualEditableObjects.value.findIndex(cls=>cls.className===key));return {left:pad+tableW+gap,top:92+index*310,width:objW}}
const manualUnionNodeStyle=computed(()=>{const plan=manualCompositionPlan.value;if(!plan)return {};const srcKey=(plan.sources||[])[0];const src=manualTables.value.find(t=>t.key===srcKey);const pos=src?manualCanvasCardStyle('table',src.key):{left:'12px',top:'92px'};const fields=(src?.fields||[]).length;return {left:((parseFloat(pos.left)||12))+'px',top:((parseFloat(pos.top)||92)+108+fields*26+70)+'px',width:'230px'}})
function manualCanvasCardStyle(kind,key){const id=kind+':'+key;const base=manualCanvasDefaultCardPosition(kind,key);const saved=manualCardPositions.value[id];const left=Number.isFinite(Number(saved?.left))?Number(saved.left):base.left;const top=Number.isFinite(Number(saved?.top))?Number(saved.top):base.top;return {left:left+'px',top:top+'px',width:base.width+'px'}}
const manualDirtyRules=computed(()=>manualRules.value.filter(manualRuleIsDraft))
const manualDirtyDomainOverrideCount=computed(()=>{let count=0;const base=manualBaseDomainOverrides.value||{};for(const [key,value] of Object.entries(manualDomainOverrides.value||{})){if(String(value??'')!==String(base[key]??''))count+=1}return count})
const manualDraftDirtyCount=computed(()=>manualDirtyRules.value.length+manualDirtyDomainOverrideCount.value)
const manualInspectorRule=computed(()=>manualRules.value.find(rule=>rule.id===manualInspector.ruleId)||null)
const manualInspectorFieldKey=computed(()=>manualInspector.fieldKey||manualInspectorRule.value?.sources?.[0]?.key||manualFocusFieldKey.value||'')
const manualInspectorAttributeKey=computed(()=>manualInspector.attributeKey||manualInspectorRule.value?.targets?.[0]?.attrKey||manualFocusAttributeKey.value||'')
const manualInspectorField=computed(()=>manualFieldIndex.value.get(manualInspectorFieldKey.value)?.field||null)
const manualInspectorAttribute=computed(()=>manualAttributeIndex.value.get(manualInspectorAttributeKey.value)||null)
const manualInspectorIssues=computed(()=>manualInspectorRule.value?ruleIssues(manualInspectorRule.value,manualCanvasContext.value):[])
const manualInspectorRuleDirty=computed(()=>manualRuleIsDraft(manualInspectorRule.value))
const manualFocusFieldLabel=computed(()=>{const field=manualInspectorField.value,table=field?manualFieldIndex.value.get(field.key)?.table:null;return field&&table?sourceFieldLabel({key:field.key,datasourceId:table.datasourceId,tableName:table.tableName,fieldName:field.name},manualFieldIndex.value)||field.name:''})
const manualFocusMappingStatus=computed(()=>manualInspector.kind==='field'?manualFieldStatus(manualInspectorFieldKey.value):manualAttributeStatus(manualInspectorAttributeKey.value))
const manualFocusCompositionPaths=computed(()=>manualCompositionPaths.value.filter(path=>path.key===manualInspectorFieldKey.value))
const manualFocusStructureHint=computed(()=>manualStructureHintOf(manualInspectorFieldKey.value))
function normalizeManualTables(payload){
 const sources=payload?.sources||payload?.data?.sources||[]
 return sources.flatMap(source=>{
  const datasourceId=String(source?.id??'').trim()
  if(!datasourceId)return []
  return (source.tables||[]).map(table=>{
   const tableName=String(table.table_name||table.tableName||table.name||'').trim()
   if(!tableName)return null
   const tableKey=datasourceId+'::'+tableName.toLowerCase()
   const fields=(table.columns||table.fields||[]).map((field,index)=>{
    const name=String(field.name||field.field_name||field.column_name||'').trim()
    if(!name)return null
    return {key:tableKey+'::'+name.toLowerCase(),name,alias:String(field.display_name||field.semantic_name||field.comment||field.alias||name),type:String(field.type||field.data_type||field.column_type||''),isPrimaryKey:Boolean(field.primary_key||field.is_primary_key),index}
   }).filter(Boolean)
   const rawDatasourceType=String(source.type||source.datasource_type||source.connector_type||'').toLowerCase();return {key:tableKey,tableName,tableRef:String(table.table_ref||table.tableRef||''),tableAlias:String(table.table_comment||table.comment||table.table_alias||''),alias:String(table.table_comment||table.comment||table.table_alias||''),datasourceType:rawDatasourceType==='postgres'?'postgresql':rawDatasourceType,rowCount:Number(table.row_count??table.rowCount??0)||0,datasourceId,datasourceName:String(source.name||''),schemaName:String(table.schema_name||source.config?.schema||''),fields}
  }).filter(Boolean)
 })
}
function manualUpdateRule(ruleId,mutator){
 const rows=cloneManualRules(manualRules.value)
 const index=rows.findIndex(rule=>rule.id===ruleId)
 if(index<0)return null
 const next=mutator(rows[index])||rows[index]
 next.dirty=true
 rows[index]=next
 manualRules.value=rows
 return next
}
function manualSourceField(fieldKey){
 const hit=manualFieldIndex.value.get(String(fieldKey||''))
 if(!hit)return null
 return {table:hit.table,field:hit.field,source:{key:hit.field.key,datasourceId:Number(hit.table.datasourceId)||hit.table.datasourceId,tableName:hit.table.tableName,fieldName:hit.field.name,fieldType:hit.field.type||''}}
}
function manualEnsureRuleForField(fieldKey){
 const hit=manualSourceField(fieldKey)
 if(!hit)return null
 const found=manualRules.value.find(rule=>!rule.removed&&rule.origin==='local'&&(rule.sources||[]).length===1&&rule.sources[0].key===hit.field.key&&!(rule.targets||[]).length)
 if(found)return found
 const rule={id:nextLocalRuleId(),mappingId:'',mode:'direct',sources:[hit.source],targets:[],params:{},note:'',ruleSummary:'',hasExecutableRule:false,ruleCanvasStatus:'',origin:'local',dirty:true,removed:false}
 manualRules.value=[...manualRules.value,rule]
 return rule
}
function manualInspectorAnchorFromEvent(event,kind){const canvas=document.querySelector('.mcv-canvas');const r=canvas?.getBoundingClientRect();const hostLeft=Number(manualHostBounds.left)||0;const minX=Math.max(8,(r?r.left:hostLeft)-hostLeft+8),maxX=Math.max(minX,(r?r.right:window.innerWidth)-hostLeft-326),minY=(r?r.top:72)+8,maxY=Math.max(minY,window.innerHeight-240);const rawX=Number(event?.clientX||window.innerWidth-430),rawY=Number(event?.clientY||170);const wanted=(kind==='attribute'?rawX-334:rawX+14)-hostLeft;return {x:Math.max(minX,Math.min(maxX,wanted)),y:Math.max(minY,Math.min(maxY,rawY+10))}}
function manualNormalizePreviewPayload(response){
 const root=response?.data??response??{}
 const payload=root?.data??root??{}
 const rawRows=Array.isArray(payload)?payload:(Array.isArray(payload?.rows)?payload.rows:(Array.isArray(root?.rows)?root.rows:[]))
 const columns=Array.isArray(payload?.columns)?payload.columns:(Array.isArray(root?.columns)?root.columns:[])
 return {rows:rawRows,columns}
}
function manualSamplesForField(entry,table,field){
 const target=String(field?.name||'').trim().toLowerCase()
 const columns=entry?.columns||[]
 const columnNames=columns.length?columns.map(col=>typeof col==='string'?col:String(col?.name||col?.field_name||col?.column_name||col?.key||'')):(table?.fields||[]).map(item=>String(item.name||''))
 const columnIndex=columnNames.findIndex(name=>String(name||'').trim().toLowerCase()===target)
 const rows=(entry?.rows||[]).slice(0,8)
 const values=rows.map(row=>{
  if(Array.isArray(row))return columnIndex>=0?row[columnIndex]:undefined
  if(row&&typeof row==='object'){const key=Object.keys(row).find(name=>name.toLowerCase()===target);return key!==undefined?row[key]:undefined}
  return undefined
 })
 const blank=value=>value===null||value===undefined||(typeof value==='string'&&value.trim()==='')
 const nullCount=values.filter(blank).length
 const samples=values.map(value=>blank(value)?null:(typeof value==='object'?JSON.stringify(value):value))
 return {samples,nullRate:values.length?Math.round(nullCount/values.length*1000)/10:0}
}
async function manualLoadPreviewEntry(table){
 if(!table?.datasourceId||!table?.tableName)return {rows:[],columns:[]}
 if(manualPreviewCache.has(table.key))return manualPreviewCache.get(table.key)
 const response=await requireBridge().previewSource({sourceId:table.datasourceId,tableName:table.tableName,schemaName:table.schemaName||'public',tableRef:table.tableRef||undefined})
 const entry=manualNormalizePreviewPayload(response)
 manualPreviewCache.set(table.key,entry);manualPreviewEpoch.value+=1
 return entry
}
async function loadManualInspectorSamples(fieldKey){
 const request=++manualSampleRequestSeq
 manualInspectorSamples.value=[];manualInspectorNullRate.value=0
 const hit=manualFieldIndex.value.get(String(fieldKey||''))
 if(!hit||!hit.table?.datasourceId||!hit.table?.tableName)return
 try{
  const entry=await manualLoadPreviewEntry(hit.table)
  if(request!==manualSampleRequestSeq||!manualInspector.open)return
  const result=manualSamplesForField(entry,hit.table,hit.field)
  manualInspectorSamples.value=result.samples
  manualInspectorNullRate.value=result.nullRate
 }catch(error){
  if(request!==manualSampleRequestSeq||!manualInspector.open)return
  manualInspectorSamples.value=[];manualInspectorNullRate.value=0
  manualNotice.value='字段样本读取失败，保持空样本：'+(error?.message||String(error))
 }
}
const manualSamplePanelTable=computed(()=>manualTables.value.find(table=>table.key===manualSamplePanelTableKey.value)||null)
const manualSampleFieldMeta=computed(()=>{const meta={};const table=manualSamplePanelTable.value;if(!table)return meta;const labels={ok:'已映射',un:'未映射',cf:'冲突',ig:'已忽略'};const colors={ok:'#10b981',un:'#b45309',cf:'#f43f5e',ig:'#cbd5e1'};for(const field of table.fields||[]){const status=manualFieldStatus(field.key);meta[field.name]={label:labels[status]||status,color:colors[status]||'#64748b'}}return meta})
async function manualLoadCanvasSamples(tableKey){
 const key=String(tableKey||manualSelectedTableKey.value||'');const table=manualTables.value.find(row=>row.key===key);if(!table){manualCanvasSampleError.value='未找到要查看样本的数据表';return}
 manualSamplePanelTableKey.value=key;manualSamplePanelOpen.value=true;manualCanvasSampleLoading.value=true;manualCanvasSampleError.value='';manualCanvasSampleColumns.value=[];manualCanvasSampleRows.value=[]
 try{const entry=await manualLoadPreviewEntry(table);if(manualSamplePanelTableKey.value!==key)return;let columns=(entry.columns||[]).map(col=>typeof col==='string'?col:String(col?.name||col?.field_name||col?.column_name||col?.key||'')).filter(Boolean);if(!columns.length)columns=(table.fields||[]).map(field=>field.name);manualCanvasSampleColumns.value=columns;manualCanvasSampleRows.value=(entry.rows||[]).slice(0,8).map(row=>{if(Array.isArray(row)){const item={};columns.forEach((column,index)=>item[column]=row[index]);return item}return row&&typeof row==='object'?{...row}:{}})}
 catch(error){if(manualSamplePanelTableKey.value===key){manualCanvasSampleColumns.value=[];manualCanvasSampleRows.value=[];manualCanvasSampleError.value='样本读取失败：'+(error?.message||String(error));manualNotice.value=manualCanvasSampleError.value}}
 finally{if(manualSamplePanelTableKey.value===key)manualCanvasSampleLoading.value=false}
}
function toggleManualCanvasSamples(tableKey){const key=String(tableKey||manualSelectedTableKey.value||'');if(!key)return;if(manualSamplePanelOpen.value&&manualSamplePanelTableKey.value===key){manualSamplePanelOpen.value=false;return}void manualLoadCanvasSamples(key)}
function manualFocusSampleField(fieldName){const table=manualSamplePanelTable.value;const field=table?.fields?.find(item=>item.name===fieldName);if(table&&field)manualSelectField({tableKey:table.key,fieldKey:field.key});}
let manualWireRefreshFrame=0
function manualScheduleWireRefresh(){if(typeof window==='undefined')return;if(manualWireRefreshFrame)window.cancelAnimationFrame(manualWireRefreshFrame);manualWireRefreshFrame=window.requestAnimationFrame(()=>{manualWireRefreshFrame=0;refreshManualWires()})}
function manualFindElementByAttr(root,attr,value){if(!root)return null;return [...root.querySelectorAll('['+attr+']')].find(el=>el.getAttribute(attr)===value)||null}
function manualCurvePath(x1,y1,x2,y2){const bend=Math.max(30,Math.min(140,Math.abs(x2-x1)*0.45));return 'M '+x1+' '+y1+' C '+(x1+bend)+' '+y1+', '+(x2-bend)+' '+y2+', '+x2+' '+y2}
function refreshManualWires(){
 if(manualMode.value!=='lineage'){manualWires.value=[];return}
 const world=manualCanvasWorldRef.value;if(!world){manualWires.value=[];return}
 const worldRect=world.getBoundingClientRect();const scale=Number(manualZoom.value)||1;const tableKeys=new Set(manualEditableTables.value.map(table=>table.key));const objectNames=new Set(manualEditableObjects.value.map(cls=>cls.className));const wires=[]
 for(const rule of manualRules.value){if(rule.removed||!(rule.sources||[]).length||!(rule.targets||[]).length)continue
  let issues=null
  for(const source of rule.sources||[]){const table=manualTables.value.find(item=>String(item.datasourceId)===String(source.datasourceId)&&String(item.tableName||'').toLowerCase()===String(source.tableName||'').toLowerCase());if(!table||!tableKeys.has(table.key))continue;const port=manualFindElementByAttr(world,'data-port','field:'+source.key);if(!port)continue;const sourceRect=port.getBoundingClientRect();const x1=(sourceRect.left+sourceRect.width/2-worldRect.left)/scale;const y1=(sourceRect.top+sourceRect.height/2-worldRect.top)/scale
   for(const target of rule.targets||[]){if(!objectNames.has(target.className))continue;const row=manualFindElementByAttr(world,'data-attr-key',target.attrKey);if(!row)continue;const targetRect=row.getBoundingClientRect();const x2=(targetRect.left-worldRect.left)/scale;const y2=(targetRect.top+targetRect.height/2-worldRect.top)/scale;if(!issues)issues=ruleIssues(rule,manualCanvasContext.value);const conflict=issues.some(issue=>issue.level==='error');const ignored=rule.mode==='field_ignore';const selected=rule.id===manualFocusRuleId.value;wires.push({id:rule.id+':'+source.key+':'+target.attrKey,ruleId:rule.id,rule,d:manualCurvePath(x1,y1,x2,y2),color:ignored?'#cbd5e1':conflict?'#f43f5e':manualRuleIsDraft(rule)?'#6366f1':'#a5b4fc',width:selected?2.8:1.6,dash:ignored?'4 4':'',opacity:selected?1:0.85})}
  }
 }
 manualWires.value=wires
}
function startWire(field,event){if(event.button!==0)return;event.preventDefault?.();closeManualInspector();const world=manualCanvasWorldRef.value;if(!world)return;const portRect=event.currentTarget.getBoundingClientRect();const worldRect=world.getBoundingClientRect();manualWire.value={fieldKey:field.key,field,startX:event.clientX,startY:event.clientY,x:(portRect.left+portRect.width/2-worldRect.left)/(Number(manualZoom.value)||1),y:(portRect.top+portRect.height/2-worldRect.top)/(Number(manualZoom.value)||1),moved:false};manualWireGhostPath.value='';window.addEventListener('mousemove',onWireMove);window.addEventListener('mouseup',onWireEnd)}
function startWireFromAttribute(attribute,event){if(event?.button!==0)return;event.preventDefault?.();event.stopPropagation?.();closeManualInspector();const world=manualCanvasWorldRef.value;if(!world||!attribute?.key)return;const portRect=event.currentTarget.getBoundingClientRect();const worldRect=world.getBoundingClientRect();const scale=Number(manualZoom.value)||1;manualWire.value={direction:'attr',attrKey:String(attribute.key),attribute,fieldKey:'',startX:event.clientX,startY:event.clientY,x:(portRect.left+portRect.width/2-worldRect.left)/scale,y:(portRect.top+portRect.height/2-worldRect.top)/scale,moved:false};manualWireGhostPath.value='';window.addEventListener('mousemove',onWireMove);window.addEventListener('mouseup',onWireEnd)}
function onWireMove(event){const current=manualWire.value;if(!current)return;if(Math.abs(event.clientX-current.startX)+Math.abs(event.clientY-current.startY)>4)current.moved=true;if(!current.moved)return;const world=manualCanvasWorldRef.value;if(!world)return;const worldRect=world.getBoundingClientRect();manualWireGhostPath.value=manualCurvePath(current.x,current.y,(event.clientX-worldRect.left)/(Number(manualZoom.value)||1),(event.clientY-worldRect.top)/(Number(manualZoom.value)||1));if(current.direction==='attr'){const frow=document.elementFromPoint(event.clientX,event.clientY)?.closest('[data-field-key]');manualDropFieldKey.value=frow?.getAttribute('data-field-key')||'';manualDropAttrKey.value='';return}const target=document.elementFromPoint(event.clientX,event.clientY)?.closest('[data-attr-key],[data-attr-new]');if(target?.hasAttribute('data-attr-new'))manualDropAttrKey.value='new:'+target.getAttribute('data-attr-new');else manualDropAttrKey.value=target?.getAttribute('data-attr-key')||''}
function onWireEnd(event){const current=manualWire.value;window.removeEventListener('mousemove',onWireMove);window.removeEventListener('mouseup',onWireEnd);manualWire.value=null;manualWireGhostPath.value='';if(current&&current.direction==='attr'){const frow=document.elementFromPoint(event.clientX,event.clientY)?.closest('[data-field-key]');const fkey=frow?.getAttribute('data-field-key')||'';manualDropFieldKey.value='';if(current.moved&&fkey)manualConnectFieldToAttribute(fkey,current.attrKey);return}const target=document.elementFromPoint(event.clientX,event.clientY)?.closest('[data-attr-key],[data-attr-new]');const attrKey=target?.getAttribute('data-attr-key')||'';const isNew=Boolean(target?.hasAttribute('data-attr-new'));const newClass=target?.getAttribute('data-attr-new')||'';manualDropAttrKey.value='';if(!current?.moved)return;if(isNew&&newClass){manualCreateAttributeFromWire(current.field,newClass);return}if(attrKey)manualConnectFieldToAttribute(current.fieldKey,attrKey)}
function manualConnectFieldToAttribute(fieldKey,attrKey){const entry=manualFieldIndex.value.get(String(fieldKey||'')),attr=manualAttributeIndex.value.get(String(attrKey||''));if(!entry||!attr){manualNotice.value='拖线目标不在当前映射范围，未创建草稿。';return}const verdict=typeCompatibility(entry.field.type||'',attr.type||'',[]);const mode=verdict==='ok'?'direct':'type_cast';const rows=cloneManualRules(manualRules.value);let rule=rows.find(row=>!row.removed&&row.mode!=='field_ignore'&&row.mode!=='identity'&&(row.sources||[]).length===1&&row.sources[0].key===entry.field.key&&(row.targets||[]).length===1&&row.targets[0].className===attr.className)||null;const target=manualTargetFromAttribute(attr.className,attr);if(rule){rule.targets=[target];rule.dirty=true;if(verdict!=='ok'&&rule.mode==='direct')rule.mode='type_cast'}else{rule={id:nextLocalRuleId(),mappingId:'',mode,sources:[{key:entry.field.key,datasourceId:Number(entry.table.datasourceId)||entry.table.datasourceId,tableName:entry.table.tableName,fieldName:entry.field.name,fieldType:entry.field.type||''}],targets:[target],params:{},note:'',ruleSummary:'',hasExecutableRule:false,ruleCanvasStatus:'',origin:'local',dirty:true,removed:false};rows.push(rule)}for(const row of rows){if(row.mode==='field_ignore'&&!row.removed&&(row.sources||[]).some(source=>source.key===entry.field.key)){row.removed=true;row.dirty=true}}manualRules.value=rows;manualFocusFieldKey.value=entry.field.key;manualFocusAttributeKey.value=attrKey;manualFocusRuleId.value=rule.id;manualFocusClass.value=attr.className;manualFocusMode.value='table';openManualInspector({kind:'field',fieldKey:entry.field.key,attributeKey:attrKey,ruleId:rule.id,event:{clientX:window.innerWidth-450,clientY:180}});manualNotice.value='已通过拖线建立本地映射草稿（未写入正式表）。';manualScheduleWireRefresh()}
function manualCreateAttributeFromWire(field,className){const cls=manualLineageClasses.value.find(item=>item.className===className);if(!cls){manualNotice.value='没有可新建属性的目标对象';return}manualFocusMode.value='object';manualFocusClass.value=className;openManualAttributeEditor(cls,null);manualNotice.value='已打开原版 CanvasAttributeEditor 新建属性入口；正式属性保存需显式确认，本次未自动写入。'}
function startCanvasCardImport(kind,key,event){manualCardImport.value={kind:String(kind),key:String(key)};if(event?.dataTransfer){try{event.dataTransfer.effectAllowed='copy';event.dataTransfer.setData('text/plain',String(kind)+':'+String(key))}catch{}}}
function dropCanvasCard(event){const item=manualCardImport.value;if(!item)return;event?.preventDefault?.();if(item.kind==='table'){if(!manualPinnedTables.value.includes(item.key))manualPinnedTables.value=[...manualPinnedTables.value,item.key];if(!manualSelectedTableKey.value){manualSelectedTableKey.value=item.key;manualFocusMode.value='table'}}else{if(!manualPinnedObjects.value.includes(item.key))manualPinnedObjects.value=[...manualPinnedObjects.value,item.key];if(!manualFocusMode.value)manualFocusMode.value='object'}manualCardImport.value=null;manualNotice.value='已把'+(item.kind==='table'?'表':'对象')+'卡片加入血缘画布（本地视图）。';manualScheduleWireRefresh()}
function toggleManualCanvasCard(kind,key){if(kind==='table'){manualPinnedTables.value=manualPinnedTables.value.includes(key)?manualPinnedTables.value.filter(item=>item!==key):[...manualPinnedTables.value,key]}else{manualPinnedObjects.value=manualPinnedObjects.value.includes(key)?manualPinnedObjects.value.filter(item=>item!==key):[...manualPinnedObjects.value,key]}manualScheduleWireRefresh()}
function setManualFocusMode(mode){manualFocusMode.value=mode==='object'?'object':'table';closeManualInspector();manualNotice.value='';if(manualFocusMode.value==='object'&&!manualFocusClass.value)manualFocusClass.value=manualLineageClasses.value[0]?.className||'';manualScheduleWireRefresh()}
function openManualAttributeEditor(object,attribute=null){const target=typeof object==='string'?manualLineageClasses.value.find(item=>item.className===object):object;if(!target){manualNotice.value='未找到要编辑的本体对象。';return}if(!manualAttributeEditorRef.value){manualNotice.value='原版 CanvasAttributeEditor 尚未就绪';return}const className=String(target.className||target.class_name||'');const alias=String(target.alias||target.class_alias||className);if(!className){manualNotice.value='缺少对象标识，无法打开属性编辑器。';return}manualAttributeEditorRef.value.open({className,alias},attribute||null,{});manualNotice.value='已打开原版 CanvasAttributeEditor；正式属性保存需显式确认，本次未自动写入。'}
function handleManualAttributeEditorChanged(){manualPreviewCache.clear();manualNotice.value='属性编辑器已触发变更回调；请刷新画布核实，当前未写入正式映射。'}
function manualOpenObjectEditor(className){const row=findNativeNodeResource(className);if(row){void openEditor('node',{},row)}else manualNotice.value='未找到要打开的本体对象。'}
function openManualInspector(payload={}){
 manualInspector.open=true;manualInspector.kind=payload.kind==='attribute'?'attribute':'field';manualInspector.fieldKey=String(payload.fieldKey||'');manualInspector.attributeKey=String(payload.attributeKey||'');manualInspector.ruleId=String(payload.ruleId||'');manualInspector.anchor=manualInspectorAnchorFromEvent(payload.event,payload.kind==='attribute'?'attribute':'field');manualInspector.maxHeight=Math.max(320,Math.min(720,window.innerHeight-120))
 const rule=manualRules.value.find(item=>item.id===String(payload.ruleId||''))
 void loadManualInspectorSamples(String(payload.fieldKey||rule?.sources?.[0]?.key||''))
}
function closeManualInspector(){manualSampleRequestSeq+=1;manualInspectorSamples.value=[];manualInspectorNullRate.value=0;manualInspector.open=false;manualAddTargetRuleId.value=''}
function clearManualDraftState(){manualRules.value=cloneManualRules(manualBaseRules.value);manualDomainOverrides.value={...manualBaseDomainOverrides.value};manualFocusFieldKey.value='';manualFocusAttributeKey.value='';manualFocusRuleId.value='';manualAddTargetRuleId.value='';closeManualInspector()}
function discardManualDrafts(silent=false){const count=manualDraftDirtyCount.value;clearManualDraftState();if(!silent&&count)manualNotice.value=manualSavedDraftRevision.value?'已放弃 '+count+' 项未保存本地改动；已保存的隔离草稿 revision '+manualSavedDraftRevision.value+' 仍保留在服务器，未写正式表。':'已放弃 '+count+' 项本地草稿，恢复到服务器读取状态。';return count}
function confirmManualLeave(actionLabel='离开画布'){
 if(!manualDraftDirtyCount.value)return Promise.resolve(true)
 const count=manualDraftDirtyCount.value
 const savedHint=manualSavedDraftRevision.value?'已保存的隔离草稿 revision '+manualSavedDraftRevision.value+' 会保留在服务器；':''
 return new Promise(resolve=>{AModal.confirm({title:'还有未保存的本地草稿',content:count+' 项未保存本地改动，'+actionLabel+'会放弃这些未保存改动；'+savedHint+'本阶段不会写入正式映射或正式业务域。',okText:'放弃并离开',okType:'danger',cancelText:'继续编辑',onOk(){discardManualDrafts(true);resolve(true)},onCancel(){resolve(false)}})})}
function handleManualBeforeUnload(event){if(manualOpen.value&&manualDraftDirtyCount.value>0){event.preventDefault();event.returnValue='';return ''}return undefined}
onMounted(()=>window.addEventListener('beforeunload',handleManualBeforeUnload))
onBeforeUnmount(()=>window.removeEventListener('beforeunload',handleManualBeforeUnload))
async function openManualCanvas(options={}){
 let payload=null
 const bridge=requireBridge()
 try{payload=await bridge.readDataSources()}catch(error){notice.value='读取数据来源上下文失败：'+(error?.message||String(error));return}
 if(!Number(payload?.ontologyId||0)&&payload?.emptyProject&&typeof bridge.ensureWorkspace==='function'){
  try{await bridge.ensureWorkspace();await syncWorking();payload=await bridge.readDataSources()}catch(error){notice.value='初始化本体工作稿失败：'+(error?.message||String(error));return}
 }
 const projectId=Number(payload?.projectId||0),ontologyId=Number(payload?.ontologyId||0)
 if(!ontologyId||projectId!==nativeModelContext.value.projectId||ontologyId!==nativeModelContext.value.ontologyId){notice.value='工作稿已变化，请刷新模型。';return}
 if(options?.tableName&&!options.sourceId&&manualTables.value.filter(t=>t.tableName===options.tableName).length!==1){notice.value='同名来源表不唯一，请从数据来源重新定位。';return}
 const chosen=current.value
 const refs=chosen?.record?.source_field_refs||chosen?.record?.attributes?.flatMap(a=>a.source_field_refs||[])||[]
 const links=new Map((Array.isArray(refs)?refs:[]).filter(r=>r.datasource_id&&r.table_name).map(r=>[r.datasource_id+':'+r.table_name,r]))
 const target=links.size===1?[...links.values()][0]:null
 canvasSession.value={...payload,directPreview:directPreview.value,query:{source:options?.sourceId||target?.datasource_id,table:options?.tableName||target?.table_name||'',field:options?.fieldName||(chosen?.type==='ontology_attribute'?target?.field_name:'')}}
 manualMountKey.value+=1;manualOpen.value=true
}
function setManualMode(mode){manualMode.value=mode==='lineage'?'lineage':'proj';closeManualInspector();manualNotice.value='';if(manualMode.value==='lineage'){if(!manualFocusClass.value)manualFocusMode.value='table';if(!manualSamplePanelTableKey.value)manualSamplePanelTableKey.value=manualSelectedTableKey.value;nextTick(()=>manualApplyCanvasTransform());manualScheduleWireRefresh();if(manualSamplePanelOpen.value&&manualSelectedTableKey.value)void manualLoadCanvasSamples(manualSelectedTableKey.value)}}
function selectManualTable(key){manualSelectedTableKey.value=String(key||'');manualFocusMode.value='table';manualFocusClass.value='';manualFocusFieldKey.value='';manualFocusAttributeKey.value='';manualFocusRuleId.value='';manualAddTargetRuleId.value='';manualInspector.open=false;if(manualMode.value==='lineage'){manualSamplePanelTableKey.value=manualSelectedTableKey.value;manualScheduleWireRefresh();if(manualSamplePanelOpen.value)void manualLoadCanvasSamples(manualSelectedTableKey.value)}}
function toggleManualSource(key){const next=new Set(manualCollapsedSources.value);next.has(key)?next.delete(key):next.add(key);manualCollapsedSources.value=next}
function toggleManualSourceTable(key){selectManualTable(key);const next=new Set(manualExpandedSourceTables.value);next.has(key)?next.delete(key):next.add(key);manualExpandedSourceTables.value=next}
function toggleManualDomain(key){const next=new Set(manualCollapsedDomains.value);next.has(key)?next.delete(key):next.add(key);manualCollapsedDomains.value=next}
function toggleManualObject(key){selectManualObject(key);const next=new Set(manualExpandedObjects.value);next.has(key)?next.delete(key):next.add(key);manualExpandedObjects.value=next}
function selectManualObject(className){const name=String(className||'');manualFocusClass.value=name;manualFocusMode.value='object';manualFocusFieldKey.value='';manualFocusAttributeKey.value='';manualFocusRuleId.value='';manualInspector.open=false;if(name)choose('node',name);manualScheduleWireRefresh()}
function manualReadOnlyNotice(){manualNotice.value='正式字段映射草稿隔离列尚未提供：当前连线、规则与域移动只保留在本地草稿，不写入正式 ontology_id='+String(manualOntologyId.value||0)+'。';notice.value=manualNotice.value}
function manualMappingStatusNotice(){const totals=Object.values(manualTableStats.value).reduce((sum,row)=>({ok:sum.ok+(row.ok||0),dr:sum.dr+(row.dr||0),un:sum.un+(row.un||0),cf:sum.cf+(row.cf||0),ig:sum.ig+(row.ig||0)}),{ok:0,dr:0,un:0,cf:0,ig:0});manualNotice.value='映射状态：已映射 '+totals.ok+'，中间表草稿 '+totals.dr+'，未映射 '+totals.un+'，冲突 '+totals.cf+'，已忽略 '+totals.ig+'；本地草稿 '+manualDraftDirtyCount.value+' 项。正式保存阻塞：ontology_field_mappings 缺草稿隔离列，未写入正式表。';notice.value=manualNotice.value}
function manualOpenInstanceDatasetBlocked(){manualNotice.value='生成实例数据集依赖正式数据集写入能力；当前阶段未执行，也未写入正式表。';notice.value=manualNotice.value}
const manualDomainEditorOpen=ref(false),manualDomainEditorSaving=ref(false),manualDomainEditorMode=ref('create'),manualDomainEditorTarget=ref(''),manualDomainEditorForm=reactive({name:'',domain_key:'',description:''})
function manualCreateDomainDraftBlocked(){openManualDomainEditor(null)}
function openManualDomainEditor(target=null){const info=target&&typeof target==='object'?target:(target?{domain_key:String(target),name:manualDomainInfo(String(target)).name}:null);if(!nativeModelContext.value.canEditStructure){manualNotice.value='当前角色没有编辑业务域的权限。';return}if(!manualOntologyId.value){manualNotice.value='当前没有可写入业务域的本体上下文。';return}manualDomainEditorMode.value=info&&(info.domain_key||info.key)?'edit':'create';manualDomainEditorTarget.value=info?(info.domain_key||info.key||''):'';manualDomainEditorForm.name=(info&&(info.name||info.domain_name))||'';manualDomainEditorForm.domain_key=(info&&(info.domain_key||info.key))||'';manualDomainEditorForm.description=(info&&info.description)||'';manualDomainEditorOpen.value=true}
async function saveManualDomainFromEditor(){if(manualDomainEditorSaving.value)return;const name=String(manualDomainEditorForm.name||'').trim();if(!name){manualNotice.value='请填写业务域名称。';return}manualDomainEditorSaving.value=true;try{const bridge=requireBridge(),oid=Number(manualOntologyId.value||nativeModelContext.value.ontologyId||0);let response;if(manualDomainEditorMode.value==='edit'&&manualDomainEditorTarget.value){response=await bridge.saveDomain(oid,manualDomainEditorTarget.value,{name,description:manualDomainEditorForm.description||undefined})}else{response=await bridge.createDomain(oid,{name,domain_key:String(manualDomainEditorForm.domain_key||'').trim()||undefined,description:manualDomainEditorForm.description||undefined})}manualDomainEditorOpen.value=false;notifyManualNativeWrite();manualNotice.value='业务域「'+name+'」已保存到正式本体（project/ontology '+oid+'）。';notice.value=manualNotice.value;void loadReleaseChainState?.();if(typeof bridge.refresh==='function')void bridge.refresh?.()}catch(error){manualNotice.value='保存业务域失败：'+(error?.message||String(error));notice.value=manualNotice.value}finally{manualDomainEditorSaving.value=false}}
async function deleteManualDomain(target){const id=String(target?.domain_key||target?.key||target||'');if(!id){manualNotice.value='未找到要删除的业务域标识。';return}const oid=Number(manualOntologyId.value||nativeModelContext.value.ontologyId||0);const ok=await new Promise(resolve=>AModal.confirm({title:'确认删除业务域',content:'将从当前本体删除业务域「'+id+'」，此操作写入正式模型。',okText:'确认删除',okType:'danger',cancelText:'取消',onOk(){resolve(true)},onCancel(){resolve(false)}}));if(!ok)return;try{await requireBridge().deleteDomain(oid,id);manualNotice.value='业务域「'+id+'」已从当前本体删除。';notice.value=manualNotice.value}catch(error){manualNotice.value='删除业务域失败：'+(error?.message||String(error));notice.value=manualNotice.value}}
async function manualReloadCanvas(){if(manualSaving.value)return;if(manualOpen.value&&manualDraftDirtyCount.value>0){if(!await confirmManualLeave('刷新画布'))return;await openManualCanvas({discard:true});return}const hadSaved=Number(manualSavedDraftRevision.value||0)>0;await openManualCanvas({discard:true});if(hadSaved)await manualLoadRemappingDraft()}
async function manualSaveDraft(){
 if(manualSaving.value||!manualDraftDirtyCount.value)return
 if(!manualOntologyId.value){manualNotice.value='当前没有可保存草稿的本体上下文';return}
 manualSaving.value=true
 try{
  const bridge=requireBridge();if(typeof bridge.saveModelingDraft!=='function')throw Error('当前格物面板未接入建模草稿保存接口')
  const remapping=manualRemappingDraftPayload()
  const savedRules=cloneManualRules(manualRules.value).map(rule=>({...rule,dirty:false}))
  const savedDomains={...manualDomainOverrides.value}
  const payload={project_id:manualProjectId.value,ontology_id:manualOntologyId.value,draft_key:'manual_canvas',title:'格物手动建模画布草稿',payload:{manual_canvas:{rules:savedRules,domain_overrides:savedDomains,row_orders:JSON.parse(JSON.stringify(manualRowOrders.value||{})),done_tables:[...manualDoneTables.value],composition:manualCompositionPlan.value?JSON.parse(JSON.stringify({plan:manualCompositionPlan.value,tableKeys:manualCompositionTables.value.map(t=>t.key)})):null},remapping},merge:false,replace:true}
  const result=await bridge.saveModelingDraft(manualOntologyId.value,payload)
  const draft=result?.draft||result?.data?.draft||result||{}
  manualBaseRules.value=cloneManualRules(savedRules);manualRules.value=cloneManualRules(savedRules)
  manualBaseDomainOverrides.value={...savedDomains};manualDomainOverrides.value={...savedDomains}
  manualSavedDraftRevision.value=Number(draft.revision||0);manualSavedDraftKey.value='manual_canvas'
  manualNotice.value='已将本地草稿保存到隔离建模草稿（manual_canvas · revision '+String(draft.revision||'?')+'）；本地脏计数已清零，尚未写入正式映射或正式业务域。';notice.value=manualNotice.value
 }catch(error){manualNotice.value='保存建模草稿失败：'+(error?.message||String(error));notice.value=manualNotice.value}finally{manualSaving.value=false}}
async function manualLoadRemappingDraft(){
 if(manualDraftDirtyCount.value){manualNotice.value='当前存在未保存的本地改动，请先放弃或保存后再读取服务器隔离草稿。';return}
 if(!manualOntologyId.value){manualNotice.value='当前没有本体上下文，无法读取隔离草稿';return}
 try{
  const bridge=requireBridge();if(typeof bridge.readModelingDraft!=='function')throw Error('当前格物面板未接入建模草稿读取接口')
  const readKey=async key=>{try{const result=await bridge.readModelingDraft(manualOntologyId.value,{project_id:manualProjectId.value,ontology_id:manualOntologyId.value,draft_key:key});const draft=result?.draft||result?.data?.draft||result||null;return draft&&Number(draft.revision||0)>0?draft:null}catch{return null}}
  let key='manual_canvas',draft=await readKey(key)
  if(!draft){key='remapping';draft=await readKey(key)}
  if(!draft){manualNotice.value='未找到可读取的隔离草稿（已尝试 manual_canvas 与 remapping）';return}
  const payload=draft.payload?.manual_canvas||draft.payload?.remapping||{}
  const rawRows=Array.isArray(payload.rules)?payload.rules:(Array.isArray(payload)?payload:(Array.isArray(payload.field_mappings)?rulesFromDefinitions(payload.field_mappings):null))
  if(!rawRows){manualNotice.value='已读取 '+key+' revision '+String(draft.revision||'?')+'，但载荷不包含可编辑的映射规则，未应用。';return}
  const loadedRules=cloneManualRules(rawRows).map(rule=>({...rule,dirty:false}))
  const loadedDomains=payload.domain_overrides&&typeof payload.domain_overrides==='object'?{...payload.domain_overrides}:{}
  manualBaseRules.value=cloneManualRules(loadedRules);manualRules.value=cloneManualRules(loadedRules)
  manualBaseDomainOverrides.value={...loadedDomains};manualDomainOverrides.value={...loadedDomains}
  const mc=draft.payload?.manual_canvas||{}
  if(mc.row_orders&&typeof mc.row_orders==='object'){manualRowOrders.value=JSON.parse(JSON.stringify(mc.row_orders));try{for(const [k,v] of Object.entries(mc.row_orders))localStorage.setItem(k,JSON.stringify(v))}catch{}manualRowOrderEpoch.value+=1}
  manualDoneTables.value=Array.isArray(mc.done_tables)?[...mc.done_tables]:[]
  const comp=payload.composition||null;if(comp&&comp.plan){manualCompositionPlan.value=JSON.parse(JSON.stringify(comp.plan));manualCompositionTables.value=(comp.tableKeys||[]).map(key=>manualTables.value.find(t=>t.key===key)).filter(Boolean)}else{manualCompositionPlan.value=null;manualCompositionTables.value=[]}
  manualSavedDraftRevision.value=Number(draft.revision||0);manualSavedDraftKey.value=key
  manualNotice.value='已读取隔离草稿 '+(key+' · revision '+String(draft.revision||'?'))+'，已同步为本地已保存基线，当前无未保存改动；未写正式映射。';notice.value=manualNotice.value
 }catch(error){manualNotice.value='读取隔离草稿失败：'+(error?.message||String(error))}}
function manualIgnoreTableDraft(tableKey){const table=manualTables.value.find(item=>item.key===String(tableKey||''));if(!table)return;AModal.confirm({title:'整表字段标成本地忽略草稿',content:'将为「'+table.tableName+'」的 '+table.fields.length+' 个字段生成本地忽略草稿，不会写入正式 ontology_field_mappings。',okText:'生成本地草稿',cancelText:'取消',onOk(){const rows=cloneManualRules(manualRules.value);let count=0;for(const field of table.fields||[]){const existing=rows.filter(row=>!row.removed&&(row.sources||[]).some(source=>source.key===field.key));if(existing.length){for(const row of existing){row.mode='field_ignore';row.dirty=true}count+=1}else{rows.push({id:nextLocalRuleId(),mappingId:'',mode:'field_ignore',sources:[{key:field.key,datasourceId:Number(table.datasourceId)||table.datasourceId,tableName:table.tableName,fieldName:field.name,fieldType:field.type||''}],targets:[],params:{},note:'整表忽略草稿',origin:'local',dirty:true,removed:false});count+=1}}manualRules.value=rows;manualNotice.value='已为「'+table.tableName+'」生成 '+count+' 项本地忽略草稿（未写入正式表）。';manualScheduleWireRefresh()}})}
function manualExpandTable(payload){manualExpandedKey.value=String(payload?.tableKey||'');if(manualExpandedKey.value)selectManualTable(manualExpandedKey.value)}
function manualDrill(payload={}){if(payload?.type==='table'){selectManualTable(payload.key);manualMode.value='lineage';manualFocusMode.value='table';return}if(payload?.type==='object'){selectManualObject(payload.key);manualMode.value='lineage';manualFocusMode.value='object'}}
function manualFieldSelection(payload={}){const key=String(payload.fieldKey||payload.field?.key||'');const table=payload.table||manualTables.value.find(row=>row.key===String(payload.tableKey||payload.table?.key||''))||manualFieldIndex.value.get(key)?.table||null;const field=payload.field||manualFieldIndex.value.get(key)?.field||(table?.fields||[]).find(row=>String(row.name||'').toLowerCase()===String(payload.fieldName||'').toLowerCase())||null;return {table,field}}
function manualTargetFromAttribute(className,attribute){const name=String(attribute?.name||attribute?.attr_key||'').trim();const key=manualAttributeKey(className,name);return {attrKey:key,className:String(className||''),attributeName:name,attributeAlias:attribute?.alias||attribute?.name_zh||name}}
function manualMapField(payload={}){
 const {table,field}=manualFieldSelection(payload)
 if(!table||!field){manualNotice.value='无法定位要映射的来源字段，未创建草稿。';return}
 const className=String(payload.className||manualFocusClass.value||'')
 const cls=(manualGraph.value.classes||[]).find(item=>item.class_name===className)
 selectManualTable(table.key);manualFocusFieldKey.value=field.key;manualFocusAttributeKey.value=''
 const source={key:field.key,datasourceId:Number(table.datasourceId)||table.datasourceId,tableName:table.tableName,fieldName:field.name,fieldType:field.type||''}
 let target=null
 if(cls){const attr=(cls.attributes||[]).find(item=>String(item.name||'').toLowerCase()===String(field.name||'').toLowerCase())||(cls.attributes||[]).find(item=>String(item.alias||'').toLowerCase()===String(field.alias||'').toLowerCase());if(attr)target=manualTargetFromAttribute(cls.class_name,attr)}
 let rule=manualRules.value.find(item=>!item.removed&&(item.sources||[]).length===1&&item.sources[0].key===source.key&&target&&(item.targets||[]).length===1&&item.targets[0].attrKey===target.attrKey)||null
 if(!rule){rule={id:nextLocalRuleId(),mappingId:'',mode:'direct',sources:[source],targets:target?[target]:[],params:{},note:'',ruleSummary:'',hasExecutableRule:false,ruleCanvasStatus:'',origin:'local',dirty:true,removed:false};manualRules.value=[...manualRules.value,rule]}
 manualFocusRuleId.value=rule.id;manualFocusAttributeKey.value=target?.attrKey||'';manualInspector.open=true;manualInspector.kind='field';manualInspector.fieldKey=field.key;manualInspector.attributeKey=manualFocusAttributeKey.value;manualInspector.ruleId=rule.id;manualInspector.anchor=manualInspectorAnchorFromEvent(payload.event);manualInspector.maxHeight=Math.max(320,Math.min(720,window.innerHeight-120));void loadManualInspectorSamples(field.key)
 manualNotice.value=target?'已定位或创建本地映射草稿（未写入正式表）':'已选择来源字段，请在检查器选择目标属性（仅本地草稿）'
}
function manualMap(payload={}){const table=manualTables.value.find(row=>row.key===String(payload.tableKey||''));const cls=(manualGraph.value.classes||[]).find(item=>item.class_name===String(payload.className||''));if(!table){manualNotice.value='未找到可映射的来源表';return}const fields=table.fields||[];const field=fields.find(item=>cls&&(cls.attributes||[]).some(attr=>String(attr.name||'').toLowerCase()===String(item.name||'').toLowerCase()))||fields.find(item=>item.isPrimaryKey)||fields[0];if(!field){manualNotice.value='来源表没有可映射字段';return}manualMapField({tableKey:table.key,fieldKey:field.key,className:cls?.class_name||'',event:payload.event})}
function manualCreateFromTable(payload={}){const table=manualTables.value.find(row=>row.key===payload?.tableKey);if(!table)return;manualSelectedTableKey.value=table.key;manualNotice.value='新建对象属于正式模型写操作，请在确认框核实后再提交；本次不创建映射。';void openEditor('node',{className:table.tableName})}
function manualMoveDomain(payload={}){const cls=(manualGraph.value.classes||[]).find(item=>item.class_name===String(payload.className||''));const domainKey=normalizeManualDomainKey(payload.domainKey);if(!cls||!domainKey){manualNotice.value='无法识别要移动的对象或目标业务域';return}const before=manualDomainOverrides.value[cls.class_name]!==undefined?manualDomainOverrides.value[cls.class_name]:(cls.domain||'__unassigned__');const info=manualDomainInfo(domainKey);if(String(before)===String(domainKey)){manualNotice.value='对象「'+(payload.label||cls.class_alias||cls.class_name)+'」已经在业务域「'+info.name+'」中，无需修改。';return}manualDomainOverrides.value={...manualDomainOverrides.value,[cls.class_name]:domainKey};manualFocusClass.value=cls.class_name;manualNotice.value='已将「'+(payload.label||cls.class_alias||cls.class_name)+'」移动到业务域「'+info.name+'」记入本地域草稿（未写入正式业务域）'}
function manualCreateInDomainBlocked(payload={}){const info=manualDomainInfo(payload.domainKey);manualNotice.value='已打开对象编辑器；保存会写入工作稿，非发布版本'+(info.name?'（目标域：'+info.name+'）':'')+'。';openEditor('node')}
function manualDomainNewWithObjectBlocked(payload={}){openManualDomainEditor(null)}
function manualSelectField(payload={}){const {table,field}=manualFieldSelection(payload);if(!table||!field){manualNotice.value='无法定位所选字段';return}if(manualSelectionMode.value){manualToggleFieldSelection(field.key);manualSelectedTableKey.value=table.key;manualFocusFieldKey.value=field.key;return}manualSelectedTableKey.value=table.key;manualFocusMode.value='table';manualFocusAttributeKey.value='';manualFocusFieldKey.value=field.key;const rules=manualRuleIndex.value.byField.get(field.key)||[];const rule=preferredInspectorRule(rules,manualCanvasContext.value);manualFocusRuleId.value=rule?.id||'';manualInspector.ruleId=rule?.id||'';openManualInspector({kind:'field',fieldKey:field.key,attributeKey:rule?.targets?.[0]?.attrKey||'',ruleId:rule?.id||'',event:payload.event});manualNotice.value=''}
function manualSelectAttribute(className,attribute,event){const name=String(attribute?.name||attribute?.attr_key||'');const key=manualAttributeKey(className,name);if(manualSelectionMode.value&&!manualAddTargetRuleId.value){manualToggleAttributeSelection(key);return}if(manualAddTargetRuleId.value){const ruleId=manualAddTargetRuleId.value;manualAddTargetRuleId.value='';const target=manualTargetFromAttribute(className,attribute);const updated=manualUpdateRule(ruleId,rule=>{if(!(rule.targets||[]).some(item=>item.attrKey===target.attrKey))rule.targets=[...(rule.targets||[]),target];rule.dirty=true;return rule});if(updated){manualFocusAttributeKey.value=key;manualFocusRuleId.value=ruleId;manualInspector.kind='field';manualInspector.attributeKey=key;manualInspector.ruleId=ruleId;manualNotice.value='已追加目标属性到本地映射草稿（未写入正式表）'}else manualNotice.value='未找到要追加目标的本地规则';return}manualFocusClass.value=String(className||'');manualFocusMode.value='object';manualFocusAttributeKey.value=key;manualFocusFieldKey.value='';if(className)choose('node',className);const rules=manualRuleIndex.value.byAttribute.get(key)||[];const rule=preferredInspectorRule(rules,manualCanvasContext.value);manualFocusRuleId.value=rule?.id||'';openManualInspector({kind:'attribute',fieldKey:rule?.sources?.[0]?.key||'',attributeKey:key,ruleId:rule?.id||'',event});manualNotice.value=''}
function manualSelectRule(rule){if(!rule)return;if(manualPickMode.value){manualPickRuleId.value=rule.id;manualNotice.value='已选择'+(manualPickMode.value==='split'?'拆分':'合并')+'主规则 '+rule.id+'，请点击提示条上的确定或取消。';return}const source=rule.sources?.[0]?.key||'';const target=rule.targets?.[0]?.attrKey||'';if(source)manualFocusFieldKey.value=source;if(target)manualFocusAttributeKey.value=target;manualFocusRuleId.value=rule.id;openManualInspector({kind:'field',fieldKey:source,attributeKey:target,ruleId:rule.id,event:{clientX:window.innerWidth-450,clientY:170}});manualNotice.value=''}
function manualProcessField(payload={}){manualSelectField(payload);manualNotice.value='已打开字段规则检查器；映射方式与参数修改仅记录在本地草稿。'}
function manualEditTable(key){selectManualTable(key);const table=manualSelectedTable.value;const field=table?.fields?.[0];if(field)manualSelectField({tableKey:key,fieldKey:field.key})}
function manualEditObject(className){selectManualObject(className);const cls=(manualLineageClasses.value||[]).find(item=>item.className===className);const attr=cls?.attributes?.[0];if(attr)manualSelectAttribute(className,attr)}
function openManualSamples(key){const table=manualTables.value.find(row=>row.key===String(key||''));if(!table)return;manualSelectedTableKey.value=table.key;manualSampleTable.value=table;manualSamplesOpen.value=true}
function handleManualInspectorAction(action={}){
 const type=String(action?.type||''),rule=manualInspectorRule.value,ruleId=String(manualInspector.ruleId||'')
 if(type==='close'){closeManualInspector();return}
 if(type==='save'){const msg='保存正式映射阻塞：ontology_field_mappings 没有草稿隔离列，本次未写入正式 ontology_id='+String(manualOntologyId.value||0)+'；当前 '+manualDraftDirtyCount.value+' 项仅保留在本地草稿中。';manualNotice.value=msg;notice.value=msg;return}
 if(['run-rule-check','read-rule-check','compare-rule-check'].includes(type)){manualNotice.value='规则试跑需要已保存映射和正式规则服务；本地草稿未执行试跑，也未写入正式表。';return}
 if(['advice-generate','advice-apply','edit-identity'].includes(type)){manualNotice.value='该动作需要正式模型或平台具名能力，本地草稿阶段未执行。';return}
 if(type==='revert-rule'){const base=manualBaseRules.value.find(row=>row.id===ruleId)||(rule?.mappingId?manualBaseRules.value.find(row=>row.mappingId===rule.mappingId):null);if(base){const rows=cloneManualRules(manualRules.value);const index=rows.findIndex(row=>row.id===ruleId);if(index>=0)rows[index]=cloneManualRules([base])[0];manualRules.value=rows;manualNotice.value='已撤销该条本地修改。'}else{manualRules.value=manualRules.value.filter(row=>row.id!==ruleId);manualNotice.value='已移除本地新建规则。'}closeManualInspector();return}
 if(type==='open-samples'){const hit=manualFieldIndex.value.get(manualInspectorFieldKey.value);if(hit)openManualSamples(hit.table.key);else manualNotice.value='当前属性没有可打开的来源表样本。';return}
 if(type==='focus-target'){manualInspector.kind='attribute';manualInspector.attributeKey=String(action.attrKey||'');manualFocusAttributeKey.value=String(action.attrKey||'');return}
 if(type==='focus-field'){manualInspector.kind='field';manualInspector.fieldKey=String(action.fieldKey||'');manualInspector.attributeKey='';manualFocusFieldKey.value=String(action.fieldKey||'');return}
 if(type==='add-target'){if(!rule){manualNotice.value='请先选择或创建一个本地草稿规则。';return}manualAddTargetRuleId.value=ruleId;manualNotice.value='请在右侧本体树点击要追加的属性；该操作只修改本地草稿。';return}
 if(type==='map'||type==='ignore'){
  if(!rule){const created=manualEnsureRuleForField(manualInspectorFieldKey.value);if(!created){manualNotice.value='请先选择来源字段。';return}manualInspector.ruleId=created.id;manualFocusRuleId.value=created.id}
  const currentId=String(manualInspector.ruleId||ruleId)
  if(type==='ignore'){manualUpdateRule(currentId,row=>{row.mode='field_ignore';row.dirty=true;return row});manualNotice.value='已将该来源字段在本地草稿中标记为忽略（未写入正式表）。';return}
  const attrKey=String(action.attrKey||'');if(!attrKey){const current=manualRules.value.find(row=>row.id===currentId);if((current?.targets||[]).length>1&&manualInspectorAttributeKey.value){manualUpdateRule(currentId,row=>{row.targets=(row.targets||[]).filter(target=>target.attrKey!==manualInspectorAttributeKey.value);row.dirty=true;return row});manualNotice.value='已从本地草稿移除该目标属性。'}else{manualUpdateRule(currentId,row=>{row.removed=true;row.dirty=true;return row});manualNotice.value='已将该条映射记入本地删除草稿（未写入正式表）。'}closeManualInspector();return}
  if(attrKey==='__new'||attrKey==='__ignore'){manualNotice.value='本地草稿不创建正式属性；请先在模型内创建属性后重试。';return}
  const attr=manualAttributeIndex.value.get(attrKey);if(!attr){manualNotice.value='目标属性不在当前本体图谱中，未修改草稿。';return}
  const target=manualTargetFromAttribute(attr.className,attr);manualUpdateRule(currentId,row=>{row.mode=row.mode==='field_ignore'?'direct':row.mode;row.targets=[target];row.dirty=true;return row});manualFocusAttributeKey.value=attrKey;manualInspector.attributeKey=attrKey;manualFocusRuleId.value=currentId;manualNotice.value='已更新本地映射草稿目标（未写入正式表）。';return
 }
 if(type==='map-new'){manualNotice.value='新建属性属于正式模型写操作，本地草稿阶段未执行。';return}
 if(type==='unmap'){if(!rule){manualNotice.value='当前没有可断开的本地或服务器映射。';return}if((rule.targets||[]).length>1&&manualInspectorAttributeKey.value){manualUpdateRule(ruleId,row=>{row.targets=(row.targets||[]).filter(target=>target.attrKey!==manualInspectorAttributeKey.value);row.dirty=true;return row});manualNotice.value='已从本地草稿移除该目标属性。'}else{manualUpdateRule(ruleId,row=>{row.removed=true;row.dirty=true;return row});manualNotice.value='已将该条映射记入本地删除草稿（未写入正式表）。'}closeManualInspector();return}
 if(type==='mode'||type==='fix'){
  if(!rule){manualNotice.value='当前没有可修改的规则，请先选择目标属性。';return}
  const mode=String(type==='fix'?(action.issue?.fix==='type_cast'?'type_cast':''):(action.mode||''));if(!mode){manualNotice.value='该修复动作没有对应的本地草稿处理方式。';return}manualUpdateRule(ruleId,row=>{row.mode=mode;row.dirty=true;return row});manualNotice.value='已将映射方式改为「'+mode+'」并记入本地草稿（未写入正式表）。';return
 }
 if(type==='param'){if(!rule){manualNotice.value='当前没有可修改参数的规则。';return}const key=String(action.key||'');if(!key)return;manualUpdateRule(ruleId,row=>{row.params={...(row.params||{}),[key]:action.value};row.dirty=true;return row});manualNotice.value='已修改规则参数「'+key+'」，仅保存在本地草稿。';return}
 if(type==='compound-steps'){if(!rule){manualNotice.value='当前没有可配置多步处理的规则。';return}manualUpdateRule(ruleId,row=>{row.mode='compound';row.params={...(row.params||{}),steps:JSON.parse(JSON.stringify(action.steps||[])),compound_outputs:JSON.parse(JSON.stringify(action.outputs||[]))};row.dirty=true;return row});manualNotice.value='已更新多步处理步骤到本地草稿（未写入正式表）。';return}
 manualNotice.value='动作「'+type+'」在本地草稿模式未接入，未写入正式表。'
}
watch(()=>[manualMode.value,manualFocusMode.value,manualFocusClass.value,manualSelectedTableKey.value,manualPinnedTables.value.join(','),manualPinnedObjects.value.join(',')],()=>{if(manualMode.value==='lineage')manualScheduleWireRefresh()})
watch(manualRules,()=>{if(manualMode.value==='lineage')manualScheduleWireRefresh()},{deep:true})
onMounted(()=>window.addEventListener('resize',manualScheduleWireRefresh))
onBeforeUnmount(()=>window.removeEventListener('resize',manualScheduleWireRefresh))
const current=computed(()=>resources.value.find(x=>x.key===selected.value))
watch(graph,g=>{if(g.blocked&&g.message?.includes('权限')||!g.blocked&&!current.value)selected.value=null})
async function locate(item){
 if(!item||!resources.value.some(x=>x.key===item.key))return
 graphViewMode.value='semantic';detailKey.value='';objectMenu.value=null
 if(item.focus?!visibleGraph.value.classes.some(c=>c.class_name===item.focus):!visibleGraph.value.relationships.some(e=>e.relationship_key===item.id))relationDomainFilter.value=''
 shellLayout.rightVisible=true;selected.value=item.key;await nextTick()
 if(item.focus)graphRef.value?.navigateToNode(item.focus);else graphRef.value?.navigateToRelation(item.id)
}
function addMention(item){if(item.type==='skill')return;mentionKey.value=item.key;void locate(item)}
function removeMention(key){if(current.value&&mentionKey.value===current.value.key&&current.value.type+':'+current.value.id===key){selected.value=null;mentionKey.value=''}}
function choose(kind,key){selected.value=key?kind+':'+key:null}
function domainName(id){return graph.value.domains.find(d=>d.id===id)?.name||id}
host.upload=(key,file)=>requireBridge().upload(key,file)
const changeProjectId=ref(0),sourceCount=ref(0),entryAgent=ref(null),preferredAgentId=ref(null),entryAgents=ref({})
const NATIVE_AGENT_KINDS={modeling:'gewu-modeling',knowledge:'gewu-knowledge',regular:'regular'}
function nativeAgentKindForTask(task={}){
 const action=String(task?.requested_capability||task?.action||'').trim()
 const module=String(task?.module||'').trim()
 if(action==='business_requirements_interview'||action==='process_document'||action==='extract_knowledge'||action==='reextract_knowledge_file'||module==='business_interview'||module==='knowledge_extraction')return NATIVE_AGENT_KINDS.knowledge
 if(module==='general_ai'||module==='skill_creator'||module==='platform_navigation_assistant')return NATIVE_AGENT_KINDS.regular
 return NATIVE_AGENT_KINDS.modeling
}
async function resolveEntryAgent(kind='gewu-modeling'){
 if(entryAgents.value[kind]){if(kind==='gewu-modeling')entryAgent.value=entryAgents.value[kind];return entryAgents.value[kind]}
 try{
  const resolved=await requireBridge().conversationAgentId(kind)
  if(resolved)entryAgents.value={...entryAgents.value,[kind]:resolved}
  if(kind==='gewu-modeling')entryAgent.value=resolved||null
  return resolved||null
 }catch(error){
  if(kind==='gewu-modeling')notice.value='无法读取本页默认智能体，请刷新后再试'
  return null
 }
}
async function selectPreferredAgent(kind,{quiet=false}={}){
 const resolved=await resolveEntryAgent(kind)
 if(!resolved){if(!quiet)notice.value='当前任务对应的格物智能体尚未就绪，请刷新后再试';return null}
 preferredAgentId.value=resolved
 return resolved
}
onMounted(async()=>{
 const modeling=await resolveEntryAgent('gewu-modeling')
 if(modeling&&!preferredAgentId.value)preferredAgentId.value=modeling
 void resolveEntryAgent('gewu-knowledge')
 void resolveEntryAgent('regular')
})
const {input,items,runs,notice,loading,busy,dispatching,send,stop,title,id,sessionAgentId,sessionRun,question,answerDecision,clear,refreshHistory,uploads,addFiles,removeUpload,archive,download,recovery,runNotice,loadingEarlier,earlierHistoryError,hasEarlierHistory,loadEarlier}=conversation({
 member,host,agent,session,candidates,resources,current,onRunProgress,preferredId:preferredAgentId
})
const unsettledPort=inject('gewu.unsettledWrites',null)
const unsettledView=reactive({items:[],loading:false,error:'',reconciling:[]})
const unsettledWrites=unsettledPort?createUnsettledWriteController({
 read:()=>unsettledPort.read(),reconcile:(intentId)=>unsettledPort.reconcile(intentId),
 onChange:snapshot=>Object.assign(unsettledView,snapshot),
 schedule:(fn,ms)=>setTimeout(fn,ms),cancel:handle=>clearTimeout(handle),
}):null
const unsettledRows=computed(()=>unsettledView.items)
const unsettledIsBusy=computed(()=>unsettledView.loading||unsettledView.reconciling.length>0)
function unsettledIsReconciling(intentId){return unsettledView.reconciling.includes(intentId)}
async function refreshUnsettledWrites(){return unsettledWrites?await unsettledWrites.refresh():false}
async function reconcileUnsettledWrite(intentId){
 if(!unsettledWrites)return
 const result=await unsettledWrites.reconcile(intentId)
 if(!result?.ok){
  if(result?.reason==='in-progress')return
  notice.value=result?.notice||unsettledView.error||'核对未完成，仍未解除阻止。请人工只读核对当前本体。'
  return
 }
 notice.value='可信回读已确认本批未写入，已解除同类写入阻止。可另行发起所需写入；平台不会自动重试。'
 antMessage.success('已核对为未写入；请另行发起需要的写入。')
 void scheduleModelRead()
 void refreshHistory()
}
onMounted(()=>{void refreshUnsettledWrites()})
onBeforeUnmount(()=>{unsettledWrites?.dispose()})
watch(id,()=>{void refreshUnsettledWrites()})
watch(busy,(now,before)=>{if(before&&!now)void refreshUnsettledWrites()})
watch(question,(now,before)=>{if(before&&!now)void refreshUnsettledWrites()})
const composerConfig=ref(null)
const composerAgentId=computed(()=>{
 // A just-created session has no history page yet; keep its entry agent so the
 // model chip does not flash back while the composer configuration loads.
 if(id.value)return sessionAgentId.value||preferredAgentId.value||entryAgent.value||null
 const rows=candidates.value
 if(rows?.status!=='ready')return null
 const preferred=preferredAgentId.value||entryAgent.value
 return rows.value.find(r=>r.primaryKey===preferred)?.primaryKey||null
})
// Keep the last successful options per agent. A refresh must not blank the
// composer while the platform answers, and the chip keeps its previous model
// until a newer value arrives.
const composerCache=new Map()
let composerSequence=0
function applyComposerOptions(agentId,patch){
 const next={...(composerCache.get(agentId)||{}),...patch,agentId}
 composerCache.set(agentId,next)
 if(composerAgentId.value===agentId)composerConfig.value=next
}
async function loadComposerOptions(){
 const agentId=composerAgentId.value,stamp=++composerSequence
 if(!agentId)return
 const cached=composerCache.get(agentId)
 if(cached)composerConfig.value=cached
 // The model name/options and skill catalog load separately: the chip only
 // waits for the short agent-definition form, not for the skill catalog.
 try{
  const model=await requireBridge().composerOptions(agentId,'models')
  if(stamp!==composerSequence||composerAgentId.value!==agentId)return
  applyComposerOptions(agentId,{...model,error:undefined})
 }catch(error){
  if(stamp===composerSequence&&composerAgentId.value===agentId)
   applyComposerOptions(agentId,{error:error?.message||String(error)})
  return
 }
 try{
  const skills=await requireBridge().composerOptions(agentId,'skills')
  if(stamp!==composerSequence||composerAgentId.value!==agentId)return
  applyComposerOptions(agentId,skills)
 }catch(error){
  if(stamp===composerSequence&&composerAgentId.value===agentId)
   applyComposerOptions(agentId,{skillError:error?.message||String(error),skills:composerCache.get(agentId)?.skills||[]})
 }
}
watch(composerAgentId,()=>{
 const agentId=composerAgentId.value,cached=composerCache.get(agentId)
 if(cached)composerConfig.value=cached
 else if(agentId&&composerConfig.value&&composerConfig.value.agentId!==agentId)
  composerConfig.value={...composerConfig.value,agentId,skills:[],skillError:undefined}
 void loadComposerOptions()
},{immediate:true})
provide('gewu.composer',{config:composerConfig,refresh:loadComposerOptions})
const composerResources=computed(()=>[...resources.value,...(composerConfig.value?.skills||[])])
function searchComposerResources({trigger}={}){
 if(trigger==='skill')void (entryAgent.value?loadComposerOptions():resolveEntryAgent())
}
${runtimeHelpers}
let graphRead=0
async function readProgress(){
 const {projectId,ontologyId}=nativeModelContext.value
 if(!projectId||manualOpen.value)return
 if(!ontologyId)return loadNativeModelContext()
 const epoch=contextEpoch,ticket=++graphRead
 try{
  const payload=await requireBridge().readOntologyModel(ontologyId)
  if(ticket!==graphRead||epoch!==contextEpoch||manualOpen.value)return
  const model=checkedOntology(payload,{projectId,ontologyId})
  nativeModelData.value=model.graph
  nativeOntologyModel.value=model
  handleSelectPanel('ontology.model')
 }catch(e){notice.value=e.message}
}
const activeWorkbenchPageContext=computed(()=>{
  const data=rightActivePanel.value==='ontology.data',sync=rightActivePanel.value==='sync.plugin',tab=sync?'sync':data?'data':'objects'
  const node=sync?null:data?sourcePage.value?.selectedNode:current.value
  return {module:'project_workbench',projectId:Number(nativeModelContext.value.projectId||changeProjectId.value||0),
   routeName:'project-workbench',routePath:location.hash.slice(1).split('?')[0],
   entityType:node?.nodeType||node?.type||null,entityId:node?.id||null,
   selection:{active_rail_tab:tab,selected_tree_key:node?.key||'',selected_node_type:node?.nodeType||node?.type||'',selected_node_title:node?.title||node?.label||''},
   runtimeSummary:{ontology_id:nativeModelContext.value.ontologyId||null,active_rail_tab:tab}}
})
const {buildPageActionMessage,buildPageExecutionContextEvidence,normalizeContextRef}=nativeRuntimeHelpers(activeWorkbenchPageContext)
const prefill=ref(null)
watch(input,text=>{if(!text)prefill.value=null},{flush:'sync'})
// Refresh from structured tool receipts only. Never infer a model change from chat text.
const refreshTarget=new EventTarget(),seenRefreshes=new Set()
const graphRefresh=createWorkbenchRefreshOrchestrator({refreshOntology:readProgress,refreshResources:refreshChangeTodoCenter})
const unsubscribeProgress=graphRefresh.subscribe(refreshTarget)
onBeforeUnmount(unsubscribeProgress)
// Only an explicit direct-mapping preview can replace the live model on screen.
let canvasEpoch=0,viewSequence=0
const confirmedSession=ref(''),switching=ref(false)
const modelingSession=computed(()=>!!(id.value&&confirmedSession.value===id.value&&entryAgent.value&&sessionAgentId.value===entryAgent.value))
const nativeSession=computed(()=>!!(id.value&&confirmedSession.value===id.value&&sessionAgentId.value&&Object.values(entryAgents.value).includes(sessionAgentId.value)))
// A new session has no channel actor until its first send. Read the host
// preference only for a bound session; do not carry it over to a new chat.
const panelSettings=inject('gewu.panelSettings',null)
const settingSession=computed(()=>panelSettings&&nativeSession.value&&sessionRun.value?.id?id.value:null)
const confirmBeforeExecute=ref(null),savingMode=ref(false),modeOpen=ref(false),modeError=ref(false)
let modeVersion=0
async function readSessionMode(){
 const key=settingSession.value
 if(!key||savingMode.value)return
 const stamp=++modeVersion
 try{
  const value=await panelSettings.read(key)
  if(stamp!==modeVersion||key!==settingSession.value)return
  confirmBeforeExecute.value=typeof value==='boolean'?value:null
  modeError.value=false
 }catch{
  if(stamp!==modeVersion||key!==settingSession.value)return
  confirmBeforeExecute.value=null
  if(!modeError.value)modeError.value='read'
 }
}
watch(settingSession,()=>{
 ++modeVersion;confirmBeforeExecute.value=null;modeOpen.value=false;modeError.value=false;savingMode.value=false
 void readSessionMode()
},{immediate:true,flush:'sync'})
onBeforeUnmount(()=>{++modeVersion})
async function changeSessionMode(){
 const key=settingSession.value,previous=confirmBeforeExecute.value
 if(!key||typeof previous!=='boolean'||savingMode.value||switching.value||busy.value||askSubmittingId.value)return
 const stamp=++modeVersion
 savingMode.value=true
 try{
  const value=await panelSettings.write(key,!previous)
  if(stamp!==modeVersion||key!==settingSession.value)return
  if(value!==(!previous))throw Error('mode mismatch')
  confirmBeforeExecute.value=value;modeOpen.value=false
 }catch{
  if(stamp!==modeVersion||key!==settingSession.value)return
  confirmBeforeExecute.value=null;modeError.value='write'
  antMessage.error('未能核实执行设置，请重新读取后再继续。')
 }finally{if(stamp===modeVersion)savingMode.value=false}
}
const sourceViews=ref([])
const modelPane=ref(null)
function visibleModel(){
 const workbench=modelPane.value?.querySelector('.project-workbench')
 return !!(shellLayout.rightVisible&&rightActivePanel.value==='ontology.model'&&!manualOpen.value&&
  !directMappingOpen.value&&workbench?.isConnected&&workbench.getClientRects().length)
}
function displayView(view){
 selected.value=null;detailKey.value='';relationDomainFilter.value='';treeExpanded.value=[]
 graphViewMode.value='semantic'
 directPreview.value=view?{...view,stamp:'live-'+(++viewSequence)}:null
 if(view)handleSelectPanel('ontology.model')
}
function returnToWorking(){
 ++canvasEpoch
 sourceViews.value=[]
 displayView(null)
}
watch(id,()=>{confirmedSession.value=''}, {flush:'sync'})
watch([id,()=>nativeModelContext.value.projectId,()=>nativeModelContext.value.ontologyId],()=>{
 ++canvasEpoch
 directPreview.value=null;sourceViews.value=[]
},{flush:'sync'})
watch([manualOpen,directMappingOpen],()=>{++canvasEpoch},{flush:'sync'})
function editableModel(){
 const ctx=nativeModelContext.value
 return !!(modelingSession.value&&!switching.value&&ctx.projectId&&ctx.canEdit&&(ctx.loaded||ctx.emptyProject)&&
   !manualOpen.value&&!directMappingOpen.value&&!directPreview.value)
}
const liveCanvas={
 ready(name){
  if(!['reviewOntologyRemoval','directMappingProposal'].includes(name))return false
  const ctx=nativeModelContext.value
  return !!(modelingSession.value&&(ctx.loaded||ctx.emptyProject)&&ctx.projectId&&!switching.value&&
    !manualOpen.value&&!directMappingOpen.value&&
    (name!=='reviewOntologyRemoval'||(ctx.loaded&&ctx.ontologyId&&ctx.canEditStructure&&!directPreview.value))&&
    (name!=='directMappingProposal'||ctx.ontologyId))
 },
 prepare(name,input){
  const epoch=canvasEpoch,ctx=nativeModelContext.value,key=id.value
  const {projectId,ontologyId}=ctx
  const tables=manualTables.value
  const available=id=>tables.some(t=>Number(t.datasourceId)===id)
  let args,sourceId
  if(name==='reviewOntologyRemoval'){
   if(!liveCanvas.ready(name)||!Array.isArray(input)||input[0]!==ontologyId||
      !(input.length===1||(input.length===2&&input[1]==='open_dialog')))
     throw Error('请只核对当前本体的删除影响，不能传入确认或写入参数')
   // The optional UI request stays local. Only an impact read crosses the agent boundary.
   args=[projectId,ontologyId]
  }else if(name==='directMappingProposal'){
   sourceId=Number(input?.[0]?.datasource_id)
   if(!available(sourceId)||(input[0].ontology_id!=null&&Number(input[0].ontology_id)!==ontologyId)||
     (input[0].project_id!=null&&Number(input[0].project_id)!==projectId))throw Error('数据来源或模型与当前工作台不符')
   args=[{project_id:projectId,ontology_id:ontologyId,datasource_id:sourceId,include_expected_match:false}]
  }else throw Error('不支持的建模操作')
  const showRemoval=name==='reviewOntologyRemoval'&&input[1]==='open_dialog'
  return {args,async receive(data){
   if(epoch!==canvasEpoch||key!==id.value||!liveCanvas.ready(name))throw Error('会话或画布已切换，未展示旧回执')
   if(name==='reviewOntologyRemoval'){
    if(data?.found!==true||data.project_id!==projectId||data.ontology_id!==ontologyId||
       !data.cascade_counts||!data.fingerprint)
      throw Error('当前本体与删除影响回执不一致，请刷新后再核对')
    if(showRemoval)openModelRemoval(ctx,data,epoch,key)
    return
   }
   if(name==='directMappingProposal'){
    const view=sourcePreview(data,{projectId,ontologyId,sourceId},tables)
    sourceViews.value=[...sourceViews.value.filter(v=>v.sourceId!==sourceId),view]
    displayView(view)
    const stamp=directPreview.value.stamp
    await nextTick()
    if(epoch!==canvasEpoch||key!==id.value||!liveCanvas.ready(name)||directPreview.value?.stamp!==stamp||
      graph.value!==directPreview.value.graph||!visibleModel())
      throw Error('已读取直映提案，未确认预览在当前画布显示。未写入本体。')
    return
   }
  }}
 }
}
let detachCanvas
onMounted(()=>{
 detachCanvas=bridge?.attachCanvas?.(liveCanvas)
 if(!bridge?.reportCanvasDisplay)return
 // graphView is a layout choice. Publish the actual data being shown as a
 // separate, ephemeral panel fact, including on return and session changes.
 watch(()=>[directPreview.value,graph.value,shellLayout.rightVisible,rightActivePanel.value,
   manualOpen.value,directMappingOpen.value,modelPane.value],()=>{
    const shown=visibleModel(),view=directPreview.value
    const evidence=canvasEvidence(true,shown,view)
    const summary=!shown?'not_visible':view?
      'direct_mapping_preview · 直映预览 · sourceId='+view.sourceId+' · '+evidence.objectCount+' 个对象 · '+
      evidence.attributeCount+' 个属性 · '+evidence.relationshipCount+' 条候选关系 · 未写入本体':
      'current_ontology · 当前本体'
    bridge.reportCanvasDisplay(liveCanvas,summary)
 },{immediate:true,flush:'post'})
})
onBeforeUnmount(()=>{canvasEpoch++;confirmedSession.value='';detachCanvas?.()})
// A completed operation is a hint only. Re-open the authorized active model,
// including the transition from an empty project to its first ontology.
const backgroundSessions=new Set()
const artifactPreviewTarget=ref(null)
let lastObservedRun='',lastServiceRead='',lastSourceRead='',pendingRead=false,readTimer
function scheduleModelRead(){
 pendingRead=true
 clearTimeout(readTimer)
 readTimer=setTimeout(async()=>{
  const key=id.value,project=nativeModelContext.value.projectId,stamp=canvasEpoch
  const valid=()=>!!(key&&key===id.value&&project&&project===nativeModelContext.value.projectId&&stamp===canvasEpoch&&
   document.visibilityState==='visible'&&modelingSession.value&&!switching.value&&!checkingResume&&
   !directPreview.value&&!manualOpen.value&&!directMappingOpen.value)
  if(!valid())return
  pendingRead=false
  await loadNativeModelContext(valid)
  if(key===id.value&&modelingSession.value&&nativeModelContext.value.loaded&&project===nativeModelContext.value.projectId)
   void loadReleaseChainState()
 },200)
}
watch(id,()=>{artifactPreviewTarget.value=null;clearTimeout(readTimer);lastObservedRun='';lastServiceRead='';lastSourceRead='';pendingRead=false},{flush:'sync'})
watch([manualOpen,directMappingOpen,directPreview,switching],()=>{if(pendingRead)scheduleModelRead()})
onBeforeUnmount(()=>clearTimeout(readTimer))
function onRunProgress(snapshot){
 confirmedSession.value=id.value
 if(!modelingSession.value)return
 if(backgroundSessions.delete(id.value))scheduleModelRead()
 const {projectId,ontologyId}=nativeModelContext.value
 if(!projectId||!snapshot?.run?.id)return
 const run=snapshot.run,receipt=serviceReadbackKey(run,projectId,ontologyId)
 // Also reconcile after native confirmation or truncated tool output.
 if(receipt&&lastServiceRead!==receipt){lastServiceRead=receipt;scheduleModelRead()}
 const sourceReceipt=sourceReadbackKey(run)
 if(sourceReceipt&&lastSourceRead!==sourceReceipt){lastSourceRead=sourceReceipt;void sourcePage.value?.refresh()}
 if(run.status==='running')lastObservedRun=run.id
 else if(lastObservedRun===run.id){lastObservedRun='';scheduleModelRead()}
 if(directMappingOpen.value||manualOpen.value||directPreview.value)return
 for(const tool of snapshot.toolExecutions||[]){
  if(tool.status!=='completed')continue
  const event=tool.result?.details?.data
  if(!event||!['ontology_progress','business_progress','done'].includes(event.event_type))continue
  if(event.project_id!=null&&Number(event.project_id)!==projectId)continue
  if(event.ontology_id!=null&&Number(event.ontology_id)!==ontologyId)continue
  dispatchBusinessRefreshOnce({...event,event_id:[snapshot.run.id,tool.toolCallId].join(':')},{target:refreshTarget,seenKeys:seenRefreshes})
 }
}
provide('gewu.files.download',download)
const scrollRef=ref(null),surface='side-panel',primaryConversation=true,compactAi=false,aiPanelPosition='right',aiCollapsed=false
const activeConversationTitle=title,editingTitle=false,hasPersistedConversationId=computed(()=>!!id.value)
const copyConversationIdTooltip=computed(()=>id.value?'复制会话 ID':'发送后可复制会话 ID')
async function copyConversationId(){if(!id.value)return;try{await navigator.clipboard.writeText(id.value);notice.value='会话 ID 已复制'}catch{notice.value='当前环境无法写入剪贴板'}}
// ChatView owns auto-follow and earlier-history scroll anchoring; never force the viewport to the bottom on message updates.
// Retain the original navigation order, row markup, icon map and scoped styles.
import {ApartmentOutlined,DatabaseOutlined,ReadOutlined,BarChartOutlined,ToolOutlined,CloudSyncOutlined,SyncOutlined,ClockCircleOutlined,FolderOutlined,AppstoreOutlined,PlusOutlined} from '@ant-design/icons-vue'
import {buildProjectModuleNavItems} from '@/utils/projectWorkspaceNavigation'
const t=$t
${shell(730,740,'WORKBENCH_MODULE_MENU').replace("  { key: 'workbench-analytics'", "  fusionWorkbenchPanelMenu(t),\n  { key: 'workbench-analytics'")}
${shell(883,896,'SHELL_MENU_ICONS')}
const navItems=computed(()=>buildProjectModuleNavItems().map(item=>item.key==='project-remote-plugin'?{...item,label:t('发布与同步'),panelKey:'sync.plugin'}:item))
${shell(904,917,'shellMenuItems')}
${shell(935,939,'formatShellMenuCount')}
const shellRollback=null
const shellMenuAnchor=item=>item.key
const railShortLabel=item=>Array.from(item.label).slice(0,2).join('')
const slots=useSlots()
const isConnected=item=>['ontology.model','ontology.data','ontology.questions'].includes(item.panelKey)||(item.panelKey==='sync.plugin'&&!!slots.sync)
const shellMenuCount=()=>''
const rightMaximized=ref(false),shellLayout=reactive({leftWidth:210,leftVisible:true,rightVisible:true,openPanels:['ontology.model'],rightWidth:720,centerWidth:940})
const selectedKey=computed(()=>shellLayout.rightVisible?workbenchSelectedMenuKey(shellMenuItems.value,rightActivePanel.value):null)
const showFullRail=computed(()=>shellLayout.leftVisible)
const SHELL_LEFT_COLLAPSED=60
${shell(382,387,'shellLeftStyle').replaceAll('shellLayout.value','shellLayout')}
const rightActivePanel=ref('ontology.model'),fusionSinglePanel=false,SHELL_RIGHT_MIN=320
const artifactPreviewComponent=getCurrentInstance()?.appContext.components?.AgentArtifactPreview||null
function openArtifactLink({href,runId,title}={}){
 const resolved=artifactLinkTarget({href,sessionId:id.value,runId,title})
 if(!resolved)return false
 if(resolved.error){notice.value=resolved.error;return true}
 if(!artifactPreviewComponent){notice.value='当前访问方式不支持在本页预览或下载产物，请在平台会话中打开';return true}
 artifactPreviewTarget.value=resolved.target
 rightMaximized.value=false
 shellLayout.rightVisible=true
 if(!shellLayout.openPanels.includes('ontology.model'))shellLayout.openPanels.push('ontology.model')
 rightActivePanel.value='ontology.model'
 notice.value=''
 return true
}
function handleArtifactPreviewLoaded(load){
 if(load?.status==='error')notice.value=artifactPreviewFailure(load.error?.code)
}
function handleArtifactPreviewError(){notice.value='无法打开该产物，请返回会话核对后重试'}
provide('gewu.artifact.open',openArtifactLink)
const resolveShellCenterStyle=s=>({flex:'1 1 auto','--shell-chat-content-width':s.centerWidth+'px'})
const layoutStore={toggleLeft(){shellLayout.leftVisible=!shellLayout.leftVisible},toggleRight(){rightMaximized.value=false;shellLayout.rightVisible=!shellLayout.rightVisible},toggleRightMaximized(){rightMaximized.value=!rightMaximized.value}}
function handleNavClick(item){
 if(!isConnected(item))return
 rightMaximized.value=false
 shellLayout.rightVisible=true
}
function handleClosePanel(){if(shellLayout.rightVisible)layoutStore.toggleRight()}
async function handleRefreshPanel(key){
 const panel=key||rightActivePanel.value
 if(panel==='sync.plugin'){syncRefreshKey.value++;return}
 if(panel==='ontology.data')return sourcePage.value?.refresh()
 return syncWorking().catch(e=>notice.value=e.message)
}
const handleCloseAllPanels=handleClosePanel
const stage=ref(null),availableWidth=ref(0),stageHeight=ref(null)
const railWidth=computed(()=>showFullRail.value?shellLayout.leftWidth:SHELL_LEFT_COLLAPSED)
const workWidth=computed(()=>Math.max(0,availableWidth.value-railWidth.value-12))
const effectiveRight=computed(()=>Math.min(shellLayout.rightWidth, Math.max(workWidth.value/2,workWidth.value-340)))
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
 void loadNativeModelContext().then(loadReleaseChainState)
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
const refs=computed(()=>mentions(input.value,composerResources.value))
const activeObject=computed(()=>graph.value.classes.find(c=>c.class_name===current.value?.focus))
function manualProjectionNotice(message){manualNotice.value=message;notice.value=message}
const commands=[
 {id:'object.create',label:'新建对象',kinds:['blank']},
 {id:'relation.create',label:'新建关系',kinds:['blank','object']},
 {id:'domain.create',label:'新建业务域',kinds:['blank']},
 {id:'source.attach',label:'接入数据来源',kinds:['blank']},
 {id:'object.fromTable',label:'按这张表新建对象并接入',kinds:['table']},
 {id:'table.scope',label:'建模范围（接入 / 排除）',kinds:['table']},
 {id:'table.ignoreAll',label:'整表字段标成忽略',kinds:['table'],danger:true},
 {id:'object.edit',label:'对象设置（业务域 / 身份）',kinds:['object']},
 {id:'object.delete',label:'删除对象',kinds:['object'],danger:true},
 {id:'attr.create',label:'新建属性',kinds:['object']},
 {id:'relation.edit',label:'编辑关系',kinds:['relation']},
 {id:'relation.delete',label:'删除关系',kinds:['relation'],danger:true},
 {id:'reference',label:'引用到会话',kinds:['object','relation']},
 {id:'domain.newObject',label:'在这个域里新建对象',kinds:['domain']},
 {id:'domain.edit',label:'编辑业务域',kinds:['domain']},
 {id:'domain.delete',label:'删除业务域',kinds:['domain'],danger:true},
 {id:'source.scope',label:'数据来源建模范围',kinds:['source']},
 {id:'source.delete',label:'删除数据来源',kinds:['source'],danger:true}
]
function command({id:cmd,target}){
 const kind=String(target?.kind||'')
 const item=kind==='object'?resources.value.find(row=>row.key==='node:'+String(target?.className||target?.label||'')):kind==='relation'?resources.value.find(row=>row.key==='edge:'+String(target?.key||'')):null
 if(item)choose(kind==='object'?'node':'edge',item.id)
 if(cmd==='object.create')return openEditor('node')
 if(cmd==='relation.create')return openEditor('edge',{fromclass:target?.className||''})
 if(cmd==='domain.create')return openManualDomainEditor(null)
 if(cmd==='source.attach')return manualProjectionNotice('接入数据来源请从左侧数据来源菜单进入；本次未打开或写入数据来源。')
 if(cmd==='object.fromTable'){const table=manualTables.value.find(row=>row.key===String(target?.tableKey||target?.key||''));if(!table)return manualProjectionNotice('未找到要新建对象的来源表');return manualCreateFromTable({tableKey:table.key})}
 if(cmd==='table.scope')return manualProjectionNotice('建模范围（接入 / 排除）属于正式范围写操作，本次未修改；请在数据来源菜单的建模范围入口确认。')
 if(cmd==='table.ignoreAll')return manualIgnoreTableDraft(String(target?.tableKey||target?.key||''))
 if(cmd==='object.edit'||cmd==='edit'||cmd==='attr.create'){if(!item)return manualProjectionNotice('未找到当前本体对象');if(!nativeModelContext.value.canEditStructure)return manualProjectionNotice('当前角色没有编辑本体结构的权限');if(cmd==='attr.create')return openEditor('attr',{className:item.id});return openEditor('node',{},item)}
 if(cmd==='object.delete'){if(!item)return manualProjectionNotice('未找到当前本体对象');return handleNativeDeleteObject(item.record||{class_name:item.id,class_alias:item.label})}
 if(cmd==='relation.edit'){if(!item)return manualProjectionNotice('未找到当前本体关系');if(!nativeModelContext.value.canEditStructure)return manualProjectionNotice('当前角色没有编辑本体关系的权限');return openEditor('edge',{},item)}
 if(cmd==='relation.delete'){if(!item)return manualProjectionNotice('未找到当前本体关系');return deleteNativeTarget('edge',item.id,item.key,item.label)}
 if(cmd==='reference'){return reference(item)}
 if(cmd==='domain.newObject')return manualCreateInDomainBlocked({domainKey:target?.domainKey||target?.key||''})
 if(cmd==='domain.edit')return openManualDomainEditor(target);if(cmd==='domain.delete')return deleteManualDomain(target)
 if(cmd==='source.scope')return manualProjectionNotice('数据来源建模范围请从数据来源菜单处理；本次未修改正式范围。')
 if(cmd==='source.delete')return manualProjectionNotice('删除数据来源属于高风险正式数据操作，本次未执行。')
}
function editItem(item){if(item)return openEditor(item.key.split(':')[0],{},item)}
async function reference(item){if(!item)return;if(manualOpen.value&&manualDraftDirtyCount.value>0){if(!await confirmManualLeave('引用到会话'))return}manualOpen.value=false;rightMaximized.value=false;if(!refs.value.some(x=>x.key===item.key))input.value+=(input.value?' ':'')+'@'+item.label+' ';addMention(item)}
function openCreateObject(){void openEditor('node')}
async function backToWorkbench(){if(structureSaving.value)return;if(manualOpen.value&&manualDraftDirtyCount.value>0){if(!await confirmManualLeave('返回工作台'))return}manualOpen.value=false;if(current.value)void locate(current.value)}
function onEscape(){backToWorkbench()}
function drillFromProjection({type,key}){if(type==='object'){choose('node',key);backToWorkbench()}}
const resourceOptions=computed(()=>resources.value.map(r=>({value:r.key,label:r.label+' · '+(r.record.name||r.id)})))
function selectKey(key){if(!key){selected.value=null;return}void locate(resources.value.find(r=>r.key===key))}
function historicalRefs(m){if(m.role!=='user')return [];const i=m.content.lastIndexOf('本体引用（仅作为数据标识）：');if(i<0)return [];try{const data=JSON.parse(m.content.slice(i+'本体引用（仅作为数据标识）：'.length));if(!Array.isArray(data))return [];return resources.value.filter(x=>data.some(r=>r?.className===x.ref.className&&r.primaryKey===x.id))}catch{return []}}
const historyLinks=computed(()=>[...new Set(items.value.flatMap(historicalRefs))])
const sessions=ref([]),listLoading=ref(false)
const drafts=new Map(), scopeId=computed(()=>Number(nativeModelContext.value.projectId||changeProjectId.value||0))
let reloadHistory
function reloadList(){return reloadHistory?.()}
function attachHistory(refresh){
 reloadHistory=refresh
 return ()=>{if(reloadHistory===refresh)reloadHistory=null}
}
// A renamed first turn must be reachable from another chat before its run ends.
watch([busy,title,dispatching],([running,,writing],previous)=>{
 if(id.value&&!loading.value&&(!running||(!writing&&previous[2])))void reloadList()
})
// Refresh only the authorized directory for background indicators. History,
// questions and canvas events always belong to the selected session.
const backgroundRunning=computed(()=>sessions.value.some(row=>!row.archived&&row.conversation_id!==id.value&&row.status==='running'))
watch([backgroundRunning,listLoading],([running,reading],_,cleanup)=>{
 if(reading||!running)return
 const timer=setTimeout(()=>{if(document.visibilityState==='visible')void reloadList()},5000)
 cleanup(()=>clearTimeout(timer))
})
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
// Serialize selection only with target-bound writes, not the server-side run.
// A click during first-session creation/upload/dispatch follows the receipt.
const submittingTurn=ref(false),askSubmittingId=ref(''),askError=ref(null)
const navigationHeld=computed(()=>switching.value||submittingTurn.value||dispatching.value||!!askSubmittingId.value)
let queuedSelection
watch(navigationHeld,held=>{
 if(held||queuedSelection===undefined)return
 const key=queuedSelection
 queuedSelection=undefined
 void changeSession(key)
})
async function changeSession(key){
 if(key&&!conversationList.value.some(row=>row.conversation_id===key))return
 if(navigationHeld.value){queuedSelection=key;return}
 switching.value=true
 try{await applySession(key)}catch(e){notice.value=e.message}finally{switching.value=false}
}
async function applySession(key){
 const prev=id.value
 if(key===prev){if(!key){input.value='';notice.value='';selected.value=null;uploads.value=[]}return}
 drafts.set(prev,{text:input.value,selected:selected.value,files:uploads.value,context:prefill.value,mention:mentionKey.value})
 const wasRunning=prev&&busy.value
 if(!await session.set(key?{className:'platform:AgentSession',primaryKey:key}:null))throw new Error('无法切换会话')
 await nextTick();if(id.value!==key)return
 if(wasRunning)backgroundSessions.add(prev)
 const draft=drafts.get(key)
 input.value=draft?.text||'';prefill.value=draft?.context||null;uploads.value=draft?.files||[]
 selected.value=draft?.selected||null;mentionKey.value=draft?.mention||'';askError.value=null
 drafts.delete(key)
}
const interrupt=computed(()=>interruptOf(question.value))
const turns=computed(()=>conversationTurns(items.value,interrupt.value,
 !busy.value&&!input.value&&!uploads.value.length&&modelingSession.value?recovery.value:null,runs.value))
// Reconcile the authorized history and DataGov model on return. Never
// send a message or replay a write from a reconnect event.
async function reconcileVisibleTurn(){
 if(document.visibilityState!=='visible')return
 if(backgroundRunning.value&&!listLoading.value)void reloadList()
 if(!id.value||loading.value||switching.value||!nativeSession.value)return
 if(checkingResume)return
 void readSessionMode()
 const key=id.value
 await refreshHistory()
 if(typeof refreshUnsettledWrites==='function')void refreshUnsettledWrites()
 if(key===id.value&&modelingSession.value)scheduleModelRead()
}
onMounted(()=>document.addEventListener('visibilitychange',reconcileVisibleTurn))
onBeforeUnmount(()=>document.removeEventListener('visibilitychange',reconcileVisibleTurn))
let checkingResume=false
const bindAnswers=inject('gewu.answer',null)
const SETTLED_QUESTION_STATUSES=new Set(['executed','unknown','partial','refused','failed','cancelled','changed','expired'])
const TRUSTED_CONFIRMATION_REASONS=Object.freeze({
 ontology_not_editable:'当前可编辑本体已变化或已发布，本次写入未执行。',
 PRODUCT_FORBIDDEN:'当前用户没有执行该操作的权限。',
 GEWU_WRITE_UNVERIFIED:'写入后未能完成可信回读核验，结果尚未核实。',
})
function settledConfirmationNotice(_message,settlement){
 const status=settlement&&typeof settlement==='object'?settlement.status:undefined
 const code=settlement&&typeof settlement==='object'&&typeof settlement.code==='string'?settlement.code:''
 const trusted=code&&Object.prototype.hasOwnProperty.call(TRUSTED_CONFIRMATION_REASONS,code)?TRUSTED_CONFIRMATION_REASONS[code]:''
 if(code==='GEWU_WRITE_NOT_APPLIED_VERIFIED')return '已由本人可信回读确认本批未写入；原确认不会执行，可另行发起所需写入。'
 if(status==='executed')return '操作已完成，无需重复提交'
 if(status==='unknown')return '这项操作已经提交，但结果尚未核实。请先只读核对当前状态，不要重复提交。'
 if(status==='refused')return trusted?'操作被拒绝，未完成。原因：'+trusted:'操作被拒绝，未完成。请核对原因后再决定是否重新发起。'
 if(status==='failed')return trusted?'操作未完成。原因：'+trusted:'操作未完成。请核对失败原因后再决定是否重新发起。'
 if(status==='partial')return trusted?'操作仅部分完成，请核对已写入与未写入项，不要盲目重试。原因：'+trusted:'操作仅部分完成，请核对已写入与未写入项，不要盲目重试。'
 if(status==='cancelled')return '操作已取消。'
 if(status==='changed')return '确认状态已变化，请重新发起确认。'
 if(status==='expired')return '确认已过期，请重新发起。'
 return '确认状态未核实，请只读核对当前状态后再决定是否继续。'
}
function confirmationSettlementFromError(error){
 const candidates=[error,error?.details,error?.payload?.details,error?.response?.data?.details,error?.data?.details,
  error?.payload?.settlement,error?.response?.data?.settlement,error?.data?.settlement]
 for(const candidate of candidates){
  if(!candidate||typeof candidate!=='object')continue
  if(SETTLED_QUESTION_STATUSES.has(candidate.status))return {status:candidate.status,code:String(candidate.code||''),
   message:String(candidate.message||''),...(candidate.outcome!==undefined?{outcome:candidate.outcome}:{})}
 }
 return null
}
async function resumeDecision(payload){
 const q=question.value,key=id.value
 if(!q||!key||askSubmittingId.value)return
 if(savingMode.value){askError.value={requestId:q.requestId,message:'设置正在保存，请稍后提交当前问题。'};return}
 askSubmittingId.value=q.requestId;askError.value=null
 try{
   const answer=decisionAnswer(q,payload)
   if(!bindAnswers)throw Error('当前入口未连接平台问答，请从格物工作台继续')
   const deliver=async(requestId,message,selectedOption)=>{
     if(key!==id.value||requestId!==question.value?.requestId)throw Error('会话或问题已变化，请重新读取')
     // A native confirmation can create the first ontology before delivering
     // the native answer. Never pass the former empty project as its result.
     if(selectedOption===1&&!manualOpen.value&&!directPreview.value&&!directMappingOpen.value){
       const project=nativeModelContext.value.projectId
       await loadNativeModelContext(()=>key===id.value&&requestId===question.value?.requestId&&
         nativeModelContext.value.projectId===project&&!manualOpen.value&&!directMappingOpen.value&&!directPreview.value)
       if(project!==nativeModelContext.value.projectId)throw Error('当前项目已变化，请先核对本体和确认结果。')
     }
     const ctx=nativeModelContext.value
     const current_ontology=await currentOntologyEvidence(requireBridge(),ctx)
     // Native decisions resume the platform intent, not a browser operation.
     const pageSkillContext=await requireBridge().currentPage()
     if(!pageSkillContext||ctx!==nativeModelContext.value||key!==id.value||requestId!==question.value?.requestId)
      throw Error('建模页面或问题已变化，请核对后再回答。')
     const delivered=await answerDecision(key,requestId,{message,replyTo:requestId,
       variables:{current_ontology,page_context:activeWorkbenchPageContext.value,
         live_canvas:{...canvasEvidence(false,visibleModel(),directPreview.value),page_action:[]}},pageSkillContext,
       ...(selectedOption===undefined?{}:{selectedOption})})
     if(delivered&&key===id.value)scheduleModelRead()
     if(delivered&&key===id.value&&payload.user_input===input.value)input.value=''
     return delivered
   }
   const delivered=await bindAnswers(deliver,(message,settlement)=>{
     if(id.value===key){askError.value=null;notice.value=settledConfirmationNotice(message,settlement)}
    if(id.value===key&&typeof refreshUnsettledWrites==='function')void refreshUnsettledWrites()
   })(q.requestId,answer.message,answer.selectedOption)
   if(delivered&&id.value===key)await refreshHistory()
 }catch(error){
   const text=String(error?.message||error||'')
   const code=String(error?.code||error?.response?.data?.error?.code||error?.data?.error?.code||'')
   const settlement=confirmationSettlementFromError(error)
   if(code==='CONFIRMATION_ALREADY_SETTLED'||settlement||text.includes('这项操作已经执行过了')){
     if(id.value===key){askError.value=null;notice.value=settledConfirmationNotice(text,settlement);await refreshHistory().catch(()=>{})}
    if(id.value===key&&typeof refreshUnsettledWrites==='function')void refreshUnsettledWrites()
     return
   }
   if(id.value===key)askError.value={requestId:q.requestId,message:text||'操作未完成'}
 }
 finally{askSubmittingId.value=''}
}
async function handleGraphRelayout(){
 const view=graphRef.value
 try{const ok=await view?.relayout?.();if(view===graphRef.value)notice.value=ok?'关系图已重新计算布局，尚未保存。':'当前图谱未就绪，无法重新布局。'}catch{notice.value='重新布局失败，请重试。'}
}
function toggleRelationDomain(key){relationDomainFilter.value=String(relationDomainFilter.value)===String(key)?'':String(key)}
const domainFrames=ref(true)
// gewu-working stores one layout for the full model. A domain filter is only
// a view change: do not reapply the full-model positions after the native fit.
const layoutScope=computed(()=>{
 const g=graph.value
 if(!g?.classes.length||g.blocked)return ''
 const shape=JSON.stringify(['working',domainFrames.value,g.classes.map(c=>[c.class_name,c.domain]).sort(),g.relationships.map(r=>[r.relationship_key,r.from_class,r.to_class]).sort()])
 let stamp=2166136261
 for(let i=0;i<shape.length;i++)stamp=Math.imul(stamp^shape.charCodeAt(i),16777619)
 return 'gewu:relation-layout:v2:'+stamp.toString(36)
})
function layoutIds(){return visibleGraph.value.classes.map(c=>c.class_name).sort()}
function toLayoutMap(coords){
 const ids=layoutIds();if(!Array.isArray(coords)||coords.length!==ids.length||!ids.length||!coords.every(p=>Number.isFinite(p?.x)&&Number.isFinite(p?.y)))return null
 return Object.fromEntries(ids.map((id,i)=>[id,{x:coords[i].x,y:coords[i].y}]))
}
async function loadGraphLayoutFromBackend(){
 const view='gewu-working'
 const ontologyId=Number(nativeModelContext.value.ontologyId||0)
 if(!ontologyId){graphSavedPositions.value={};return}
 try{const bridge=requireBridge();if(typeof bridge.readLayout!=='function')throw Error('当前格物面板不支持布局读取');const payload=await bridge.readLayout(ontologyId,view);if(ontologyId!==Number(nativeModelContext.value.ontologyId||0))return;const root=payload?.data??payload??{};graphSavedPositions.value=normalizeStoredLayoutNodes(root?.nodes)}catch(error){graphSavedPositions.value={};notice.value='布局读取失败：'+(error?.message||String(error))}
}
async function handleGraphSaveLayout(payload){
 if(directPreview.value)return
 const ontologyId=Number(nativeModelContext.value.ontologyId||0)
 if(!ontologyId){notice.value='当前没有可保存布局的本体上下文';return}
 if(!payload||typeof payload!=='object'){notice.value='当前没有可保存的布局';return}
 const view='gewu-working'
 const sent=normalizeStoredLayoutNodes(payload.nodes),ids=Object.keys(sent)
 if(!ids.length){notice.value='当前没有可保存的节点布局';return}
 try{const bridge=requireBridge();if(typeof bridge.saveLayout!=='function'||typeof bridge.readLayout!=='function')throw Error('当前格物面板不支持布局持久化');await bridge.saveLayout(ontologyId,payload,view);const readback=await bridge.readLayout(ontologyId,view);const root=readback?.data??readback??{};const saved=normalizeStoredLayoutNodes(root.nodes);if(ids.some(id=>!saved[id]||Math.abs(saved[id].x-sent[id].x)>0.01||Math.abs(saved[id].y-sent[id].y)>0.01))throw Error('后台回读布局与写入不一致');graphSavedPositions.value=saved;notice.value='布局已保存到服务器并回读一致';antMessage.success('布局已保存到服务器并回读一致')}catch(error){notice.value='布局保存失败：'+(error?.message||String(error));antMessage.error(notice.value)}
}
const nativePreviewSources=computed(()=>{
 const index=new Map(),model=graph.value
 const addTable=(set,raw)=>{const value=typeof raw==='string'?raw:String(raw?.table_name||raw?.tableName||raw?.name||'').trim();if(value)set.add(value)}
 for(const cls of model.classes||[]){
  const className=String(cls.class_name||cls.name||'').trim();if(!className)continue
  const classTables=new Set(),attrs=new Map()
  for(const item of [...(Array.isArray(cls.source_tables)?cls.source_tables:[]),cls.source_table,cls.source_table_ref])addTable(classTables,item)
  for(const attr of cls.attributes||[]){
   const attrName=String(attr.attr_key||attr.attribute_name||attr.name||'').trim();if(!attrName)continue
   const tables=new Set()
   for(const ref of attr.source_field_refs||[])addTable(tables,ref)
   addTable(tables,attr.source_table)
   const sourceField=String(attr.source_field||'').trim()
   if(sourceField.includes('.'))tables.add(sourceField.split('.')[0])
   if(!tables.size)classTables.forEach(table=>tables.add(table))
   attrs.set(attrName,[...tables])
   tables.forEach(table=>classTables.add(table))
  }
  index.set(className,{tables:[...classTables],attrs})
 }
 return index
})
function openGraphDataPreview(){
 const item=current.value,cls=graph.value.classes.find(row=>row.class_name===item?.focus)
 if(!item||!cls){notice.value='请先选择本体对象或属性，再打开数据预览。';return}
 const binding=nativePreviewSources.value.get(cls.class_name)
 if(!binding){notice.value='当前对象未在真实本体模型中找到同名来源定义，未打开预览。';return}
 const tableNames=item.type==='ontology_attribute'?(binding.attrs.get(String(item.record?.name||''))||[]):binding.tables
 if(!tableNames.length){notice.value='当前所选内容没有来源表映射，未打开预览。';return}
 const matches=manualTables.value.filter(table=>tableNames.includes(table.tableName))
 if(matches.length!==1){notice.value=matches.length>1?'当前所选内容对应多张来源表，存在歧义，未打开预览。':'来源表不在当前授权数据来源范围内，未打开预览。';return}
 manualSampleTable.value=matches[0];manualSamplesOpen.value=true
}
const visibleGraph=computed(()=>{const filter=relationDomainFilter.value,key=filter==='未分组'||filter==='__ungrouped__'?'__unassigned__':filter;return graphSubset(graph.value,key)})
watch([layoutScope,()=>nativeModelContext.value.ontologyId],()=>{void loadGraphLayoutFromBackend()},{immediate:true})
const objectMenu=ref(null),objectMenuRef=ref(null),detailKey=ref(''),inspectorScrollBodyRef=ref(null)
${canvas(1080,1099,'runRelationObjectAction')}
${inspector(938,956,'toggleInfoChips')}
const detailObject=computed(()=>visibleGraph.value.classes.find(c=>c.class_name===detailKey.value))
const detailRelation=computed(()=>{const key=String(detailKey.value||'');return key?visibleGraph.value.relationships.find(r=>String(r.relationship_key||r.relation_key||r.id||'')===key)||null:null})
const safeSections=computed(()=>{
 const c=detailObject.value,rel=detailRelation.value
 const info=(title,items)=>({title,type:'info',items})
 const canEdit=Boolean(!directPreview.value&&nativeModelContext.value.loaded&&nativeModelContext.value.canEditStructure)
 if(rel){
  const from=String(rel.from_class||rel.fromClass||rel.fromclass||''),to=String(rel.to_class||rel.toClass||rel.toclass||''),label=String(rel.edge_alias||rel.relation_name||rel.showName||rel.desc||rel.relationship_key||''),key=String(rel.relationship_key||rel.relation_key||rel.id||'')
  return [info('基本信息',[{label:'关系标识',value:key},{label:'关系名称',value:label||'—'},{label:'方向',value:(from||'—')+' → '+(to||'—'),wide:true},{label:'说明',value:rel.desc||rel.description||'—',wide:true}]),info('连接与基数',[{label:'起点属性',value:rel.fromField||rel.from_field||'—'},{label:'终点属性',value:rel.toField||rel.to_field||'—'},{label:'基数',value:rel.cardinality||rel.relation_cardinality||'平台未返回'}]),{title:'关系操作',type:'actions',actions:[{key:'edit_ontology_relation',label:'编辑关系',type:'primary',disabled:!canEdit},{key:'delete_ontology_relation',label:'删除关系',danger:true,disabled:!canEdit}]}]
 }
 if(!c)return []
 const related=graph.value.relationships.filter(r=>(r.from_class||r.fromclass)===c.class_name||(r.to_class||r.toclass)===c.class_name)
 return [info('基本信息',[{label:'对象标识',value:c.class_name},{label:'业务域',value:domainName(c.domain)||'未分组'},{label:'说明',value:c.classDesc||'—',wide:true}]),
 info('属性',!graph.value.fieldsReady?[{label:'属性信息',value:'暂不可读'}]:c.attributes.length?c.attributes.map(a=>({label:a.name,value:[a.alias!==a.name?a.alias:'',a.type,a.isKey?'主键':''].filter(Boolean).join(' · ')||'—'})):[{label:'当前可见属性',value:'无'}]),
 info('关系',related.length?related.map(r=>({label:r.relationship_key,value:r.from_class+' → '+r.edge_alias+' → '+r.to_class,wide:true})):[{label:'当前可见关系',value:'无'}]),
 {title:'对象操作',type:'actions',actions:[{key:'edit_ontology_object',label:'编辑对象',type:'primary',disabled:!canEdit},{key:'delete_ontology_object',label:'删除对象',danger:true,disabled:!canEdit}]}]
})
const nativeDetailNode=computed(()=>{const c=detailObject.value;if(c)return{nodeType:'ontology-object',type:'ontology-object',title:c.class_alias||c.class_name,class_name:c.class_name,class_alias:c.class_alias,dataRef:c};const r=detailRelation.value;if(r)return{nodeType:'ontology-relation',type:'ontology-relation',title:r.edge_alias||r.relation_name||r.relationship_key,relationship_key:r.relationship_key,dataRef:r};return null})
function openRelationObjectDetail(node){const key=node?.class_name||node?.className;if(!key||!visibleGraph.value.classes.some(c=>c.class_name===key))return;objectMenu.value=null;choose('node',key);detailKey.value=key}
function nativeNodeData(payload={}){return payload?.node?.dataRef||payload?.node||payload||{}}
function nativeNodeClassName(payload={}){const data=nativeNodeData(payload),inner=data.payload||data;return String(data.className||data.class_name||inner.className||inner.class_name||inner.entity_key||String(data.key||'').replace(/^node:/,'')||'').trim()}
function nativeNodeAttributeName(payload={}){const data=nativeNodeData(payload),inner=data.payload||data;return String(data.attributeName||data.attr_key||inner.attr_key||inner.attribute_name||inner.name||'').trim()}
function findNativeNodeResource(className){return resources.value.find(row=>row.key==='node:'+className)||null}
function findNativeAttributeResource(className,attributeName){return resources.value.find(row=>row.type==='ontology_attribute'&&String(row.focus)===String(className)&&String(row.record?.name)===String(attributeName))||null}
function openEditObject(node){const row=findNativeNodeResource(node?.class_name||node?.className);if(row&&graph.value.fieldsReady)void openEditor('node',{},row)}
function handleNativeSelectNode(node){if(!node){selected.value=null;detailKey.value='';return}const className=node.class_name||node.className||node.payload?.class_name||node.id;selected.value=className?'node:'+className:null;if(detailKey.value)detailKey.value=String(className||'')}
function handleNativeSelectRelation(relation){if(!relation){selected.value=null;if(detailRelation.value)detailKey.value='';return}const key=relation.relationship_key||relation.relation_key||relation.id||relation.edge_name;selected.value=key?'edge:'+key:null;if(key)detailKey.value=String(key)}
function handleNativeOpenDetail(payload){const key=nativeNodeClassName(payload);if(!key)return;selected.value='node:'+key;detailKey.value=key}
const {
 showObjectModal,editingObject,objectForm,openCreateObjectModal,openEditObjectModal,closeObjectModal,
 showRelationModal,editingRelation,relationForm,openCreateRelationModal,openEditRelationModal,closeRelationModal
}=useOntologyModals()
const workingAttribute=ref(null),structureSaving=ref(false)
const editorScope=ref('')
const objectNav=computed(()=>graph.value.classes.map(c=>({key:c.class_name,label:c.class_alias||c.class_name,subtitle:c.class_name})))
const workTables=computed(()=>manualTables.value.map(t=>({...t,tableAlias:t.alias,fields:t.fields.map(f=>({...f,fieldName:f.name}))})))
const structureScope=()=>JSON.stringify([nativeModelContext.value.projectId,nativeModelContext.value.ontologyId,nativeOntologyModel.value?.updated_at])
function currentClass(key){return graph.value.classes.find(c=>c.class_name===key)}
function openEditor(kind,values={},row=null){
 const ctx=nativeModelContext.value
 if(!ctx.loaded||!ctx.canEditStructure||!nativeOntologyModel.value)return antMessage.warning('当前账号没有本体编辑权限')
 const data=row?.record
 editorScope.value=structureScope()
 if(kind==='node')return data?openEditObjectModal(JSON.parse(JSON.stringify(data))):openCreateObjectModal()
 if(kind==='edge')return data?openEditRelationModal(JSON.parse(JSON.stringify(data))):openCreateRelationModal({from_class:values.fromclass||'',to_class:values.toclass||''})
 const cls=currentClass(row?.focus||values.className)
 if(!cls||!workingAttribute.value)return antMessage.warning('当前对象不可用，请刷新模型')
 workingAttribute.value.open({className:cls.class_name,alias:cls.class_alias},data||null,data||{})
}
function editWorkingAttributes(){
 const key=editingObject.value?.class_name
 if(!key)return
 const attributes=(Array.isArray(editingObject.value?.attributes)?editingObject.value.attributes:[]).filter(item=>String(item?.name||item?.attr_key||item?.name_en||'').trim())
 const first=attributes[0]||null
 const row=first?findNativeAttributeResource(key,first.name||first.attr_key||first.name_en||'')||{focus:key,record:first}:null
 closeObjectModal();openEditor('attr',{className:key},row)
}
async function validateWorkingIdentity(payload){
 const key=String(objectForm.class_name||'').trim()
 if(!key)return antMessage.warning('请先填写对象名称后再验证身份规则')
 try{
  const res=await requireBridge().validateClassIdentity(nativeModelContext.value.ontologyId,key,payload)
  if(!showObjectModal.value||key!==objectForm.class_name||editorScope.value!==structureScope())return
  objectForm.identity_validation=res?.data||res
  if(objectForm.identity_validation?.identity_rule)objectForm.identity_rule=objectForm.identity_validation.identity_rule
 }catch(e){antMessage.error(e.message)}
}
function notifyManualNativeWrite(){if(manualOpen.value)window.dispatchEvent(new Event('gewu:manual-native-write'))}
async function writeStructure(title,stamp,run){
 if(structureSaving.value||!stamp||stamp!==structureScope()||!nativeModelContext.value.canEditStructure)return antMessage.warning('工作稿或权限已变化，请刷新后重试')
 const {projectId,ontologyId}=nativeModelContext.value
 const ops=requireBridge()
 structureSaving.value=true
 try{
  await confirmReleaseWrite(title,'仅修改当前本体工作稿，不发布版本。请确认操作对象与影响。',async()=>{
    await assertWritable(ops,projectId,ontologyId)
    const res=await ops.readOntologyModel(ontologyId),model=res?.data||res
    if(stamp!==structureScope()||!model?.updated_at||model.updated_at!==nativeOntologyModel.value?.updated_at||Number(model.id)!==ontologyId||Number(model.project_id)!==projectId)throw Error('工作稿已变化，请刷新后重试')
    const receipt=await run(ops,ontologyId)
    if(receipt?.success===false||receipt?.data?.success===false)throw Error(receipt.message||receipt.data?.message||'修改未成功')
    closeObjectModal();closeRelationModal();detailKey.value=''
    await syncWorking()
    notifyManualNativeWrite()
  })
 }catch(e){antMessage.error(e.message)}finally{structureSaving.value=false}
}
function saveWorkingObject(){
 ${objectFields}
 const key=editingObject.value?.class_name
 return writeStructure((key?'修改对象：':'新建对象：')+objectPayload.class_name,editorScope.value,(ops,oid)=>
  key?ops.updateObjectType(oid,key,objectPayload):ops.createObjectType(oid,{...objectPayload,ontology_id:oid}))
}
${relationPayload}
function saveWorkingRelation(){
 const data=buildRelationSavePayload(),rel=editingRelation.value
 const key=rel?.relationship_key||rel?.relation_key||rel?.id
 if(rel&&!key)return antMessage.warning('缺少关系标识')
 return writeStructure((rel?'修改关系：':'新建关系：')+data.edge_name,editorScope.value,(ops,oid)=>
  rel?ops.updateModelRelation(oid,key,data):ops.createModelRelation(oid,data))
}
function removeWorkingItem(kind,key,expected,label){
 const row=resources.value.find(item=>item.key===expected)
 if(!row||!key||row.id!==key)return antMessage.warning('删除目标已变化，请刷新后重试')
 return writeStructure('确认删除'+({node:'对象',attr:'属性',edge:'关系'})[kind]+'：'+(label||key)+'？',structureScope(),(ops,oid)=>{
  if(kind==='node')return ops.deleteObjectType(oid,key)
  if(kind==='edge')return ops.deleteModelRelation(oid,key)
  if(kind==='attr')return ops.deleteAttribute(oid,row.focus,row.record.name)
  throw Error('未知删除目标')
 })
}
function handleNativeCreateObject(){
if(!nativeModelContext.value.canEditStructure||!nativeModelContext.value.canCreateObject){notice.value='当前角色没有新建本体模型的权限';return}void openEditor('node')}
function handleNativeCreateRelation(payload={}){
if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有编辑本体关系的权限';return}void openEditor('edge',{fromclass:String(payload.fromclass||''),toclass:String(payload.toclass||'')})}
function handleNativeEditObject(node){
const row=findNativeNodeResource(node?.class_name||node?.className);if(!row){notice.value='未找到要编辑的对象';return}if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有编辑本体结构的权限';return}void openEditor('node',{},row)}
function handleNativeDeleteObject(node){
if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有删除本体结构的权限';return}const className=String(node?.class_name||node?.className||node?.class_name||'');if(!className)return;void deleteNativeTarget('node',className,'node:'+className,node?.class_alias||className)}
function handleNativeDetailAction(action={}){
const key=String(action?.key||'');if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有编辑或删除本体结构的权限';return}
 if(key==='edit_ontology_object'){const c=detailObject.value,row=c&&findNativeNodeResource(c.class_name);if(row)void openEditor('node',{},row);else notice.value='未找到可编辑的本体对象';return}
 if(key==='delete_ontology_object'){const c=detailObject.value;if(c)void deleteNativeTarget('node',c.class_name,'node:'+c.class_name,c.class_alias||c.class_name);return}
 if(key==='edit_ontology_relation'){const r=detailRelation.value,id=r&&String(r.relationship_key||r.relation_key||r.id||''),row=id&&resources.value.find(item=>item.key==='edge:'+id);if(row)void openEditor('edge',{},row);else notice.value='未找到可编辑的本体关系';return}
 if(key==='delete_ontology_relation'){const r=detailRelation.value,id=r&&String(r.relationship_key||r.relation_key||r.id||'');if(id)void deleteNativeTarget('edge',id,'edge:'+id,r.edge_alias||r.relation_name||id);return}
}
function handleNativeOntologyRowAction(payload={}){void runNativeRowAction(payload)}
function toggleGraphItem(kind,key){objectMenu.value=null;detailKey.value='';choose(kind,selected.value===kind+':'+key?null:key)}
function dismissGraphMenu(e){if(e.type==='keydown'){if(e.key!=='Escape')return;if(!objectMenu.value)detailKey.value=''}else if(objectMenuRef.value?.contains(e.target))return;objectMenu.value=null}
onMounted(()=>{document.addEventListener('pointerdown',dismissGraphMenu,true);document.addEventListener('keydown',dismissGraphMenu)})
onBeforeUnmount(()=>{document.removeEventListener('pointerdown',dismissGraphMenu,true);document.removeEventListener('keydown',dismissGraphMenu)})
watch([visibleGraph,graphViewMode,rightActivePanel,()=>shellLayout.rightVisible],()=>{objectMenu.value=null;detailKey.value=''})
watch(detailKey,()=>{expandedInfoChips.value=new Set()})
const graphQuery=ref(''),treeExpanded=ref([]),reportOpen=ref(false),highlightZero=ref(false)
const ONTOLOGY_TREE_LAZY_ATTRIBUTE_THRESHOLD=300
function nativeAttributeName(attr={},index=0){return String(attr.attr_key||attr.attribute_name||attr.attributeName||attr.name||('attr_'+(index+1))).trim()}
function nativeOntologyAttribute(attr={},index=0){
 const name=nativeAttributeName(attr,index)
 const primary=Boolean(attr.is_primary_key??attr.primary_key??attr.isKey??attr.outputs?.isPrimaryKey)
 return {...attr,key:name,attr_key:name,attribute_name:name,name,alias:attr.alias||attr.name_zh||attr.display_name||name,type:attr.type||attr.data_type||attr.value_type||'',data_type:attr.data_type||attr.type||attr.value_type||'',is_primary_key:primary,primary_key:primary}
}
const nativeOntologyClasses=computed(()=>(graph.value.classes||[]).map(cls=>{
 const className=String(cls.class_name||cls.className||'').trim()
 return {...cls,class_name:className,class_alias:cls.class_alias||cls.alias||cls.showName||className,entity_key:cls.entity_key||cls.entityKey||className,attributes:(cls.attributes||[]).map(nativeOntologyAttribute)}
}))
const nativeOntologyModelJson=computed(()=>({domains:graph.value.domains||[]}))
function hydrateNativeOntologyObjectAttributes(object,mappingDefinitions=[]){
 if(!object?.attributesLazy)return false
 const {nodes,objectSummary}=buildOntologyAttributeNodes(object.payload,mappingDefinitions,{domainKey:object.domainKey,domainColor:object.domainColor})
 object.children=nodes;object.attributesLazy=false;object.attributeCount=nodes.length
 object.summary=objectSummary?$t('{0} 个属性 · {1}',[nodes.length,objectSummary]):$t('{0} 个属性',[nodes.length])
 return true
}
const graphTree=computed(()=>{
 const classes=nativeOntologyClasses.value
 const definitions=directPreview.value?.definitions||nativeModelContext.value.mappingDefinitions||[]
 const total=classes.reduce((sum,cls)=>sum+(cls.attributes?.length||0),0)
 const lazy=total>ONTOLOGY_TREE_LAZY_ATTRIBUTE_THRESHOLD
 const tree=buildOntologyObjectTree(nativeOntologyModelJson.value,classes,definitions,{lazyAttributes:lazy})
 if(lazy){const expanded=new Set((treeExpanded.value||[]).map(String));for(const domain of tree){for(const object of domain.children||[]){if(object.attributesLazy&&expanded.has(String(object.key)))hydrateNativeOntologyObjectAttributes(object,definitions)}}}
 return tree
})
watch(graphTree,tree=>{
 const domains=tree.map(d=>d.key)
 const next=[...new Set([...domains,...(treeExpanded.value||[])])]
 if(next.length!==treeExpanded.value.length||next.some((key,index)=>String(key)!==String(treeExpanded.value[index])))treeExpanded.value=next
},{immediate:true})
watch(manualDomainGroups,groups=>{const current=relationDomainFilter.value;if(current&&!groups.some(d=>d.key===current||((current==='未分组'||current==='__ungrouped__')&&d.key==='__unassigned__')))relationDomainFilter.value=''})
function findNativeTreeNode(nodes=[],key=''){
 for(const node of nodes||[]){if(String(node?.key)===String(key))return node;const child=findNativeTreeNode(node?.children||[],key);if(child)return child}
 return null
}
const nativeTreeSelectedKeys=computed(()=>{
 const resource=resources.value.find(row=>row.key===selected.value)
 if(!resource||!['ontology_object','ontology_attribute'].includes(resource.type))return []
 let found=''
 const visit=nodes=>{for(const node of nodes||[]){if(found)return;if(resource.type==='ontology_object'&&node.nodeType==='ontology-object'&&String(node.className)===String(resource.focus)){found=node.key;return}if(resource.type==='ontology_attribute'&&node.nodeType==='ontology-attribute'&&String(node.className)===String(resource.focus)&&String(node.attributeName)===String(resource.record?.name)){found=node.key;return}visit(node.children)}}
 visit(graphTree.value)
 return found?[found]:[]
})
function expandTree({domain,keys}){
 const scoped=new Set([domain.key,...domain.children.map(c=>c.key)])
 treeExpanded.value=[...treeExpanded.value.filter(k=>!scoped.has(k)),...keys.filter(k=>scoped.has(k))]
}
function selectTree([key]){
 if(!key){selected.value=null;return}
 const node=findNativeTreeNode(graphTree.value,key)
 if(!node){
  if(String(key).startsWith('domain:')){const raw=String(key).slice(7);relationDomainFilter.value=raw==='__unassigned__'?'未分组':raw;return}
  void locate(resources.value.find(r=>r.key===key));return
 }
 if(node.nodeType==='ontology-domain'){
  const raw=String(node.domainKey||'')
  relationDomainFilter.value=raw==='ungrouped'?'未分组':raw
  return
 }
 if(node.nodeType==='ontology-object'){
  void locate(resources.value.find(r=>r.key==='node:'+node.className));return
 }
 if(node.nodeType==='ontology-attribute'){
  void locate(resources.value.find(r=>r.type==='ontology_attribute'&&String(r.focus)===String(node.className)&&String(r.record?.name)===String(node.attributeName)));return
 }
}

const nativeLockRows=computed(()=>buildOntologyLockRows(nativeLocks.value,graphTree.value||[]))
async function refreshNativeLocks(){
 const ontologyId=Number(nativeModelContext.value.ontologyId||0)
 if(!ontologyId)return[]
 try{const bridge=requireBridge();if(typeof bridge.readLocks!=='function')return nativeLocks.value;const payload=await bridge.readLocks(ontologyId);const root=payload?.data??payload??{};nativeLocks.value=Array.isArray(root?.locks)?root.locks:[];return nativeLocks.value}catch(error){notice.value='锁定清单刷新失败：'+(error?.message||String(error));return nativeLocks.value}
}
function openNativeLockModal(mode='lock',targetsList=[]){
 ontologyLockModal.mode=mode==='list'?'list':'lock'
 ontologyLockModal.targets=Array.isArray(targetsList)?targetsList:[]
 ontologyLockModal.open=true
}
function nativeLockTargetsFromSelection(items=[]){
 return (items||[]).map(raw=>resolveOntologyLockTarget({nodeType:'ontology-object',className:raw?.class_name||raw?.className||raw?.entity_key,payload:raw||{}})).filter(Boolean)
}
function handleNativeOntologyLockBatch(payload={}){

 if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有锁定或解锁本体内容的权限';return}
 const targetsList=Array.isArray(payload?.targets)?payload.targets:[]
 if(!targetsList.length){notice.value='请先勾选要锁定的本体内容';return}
 if(payload.action==='unlock'){void submitNativeUnlock(targetsList);return}
 openNativeLockModal('lock',targetsList)
}
function handleNativeOntologyLockManage(){

 if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有管理本体锁定的权限';return}
 void refreshNativeLocks();openNativeLockModal('list',[])
}
function handleNativeOntologyLockSelection(payload={}){

 if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有锁定或解锁本体内容的权限';return}
 const targetsList=nativeLockTargetsFromSelection(payload.items||[])
 if(!targetsList.length){notice.value='选中的节点里没有可锁定的本体对象';return}
 if(payload.action==='unlock'){void submitNativeUnlock(targetsList);return}
 openNativeLockModal('lock',targetsList)
}
async function submitNativeLock(payload={}){
 const ontologyId=Number(nativeModelContext.value.ontologyId||0),targetsList=payload.targets||[]
 if(!ontologyId||!targetsList.length){notice.value='请先选择要锁定的本体内容';return}
 if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有锁定本体内容的权限';return}
 ontologyLockSaving.value=true
 try{const bridge=requireBridge();if(typeof bridge.lockTargets!=='function')throw Error('当前格物面板不支持本体锁定');const response=await bridge.lockTargets(ontologyId,{targets:targetsList.map(item=>({target_type:String(item.target_type||''),target_key:String(item.target_key||'')})).filter(item=>item.target_type&&item.target_key),reason:String(payload.reason||'').trim()||null,cascade:payload.cascade!==false,allow_extend:Boolean(payload.allow_extend)});await refreshNativeLocks();ontologyLockModal.open=false;notice.value=response?.message||('已锁定 '+targetsList.length+' 项')}catch(error){notice.value='锁定失败：'+(error?.message||String(error))}finally{ontologyLockSaving.value=false}
}
async function submitNativeUnlock(targetsList=[]){
 if(!await new Promise(resolve=>AModal.confirm({title:'确认解锁所选本体内容？',okText:'确认解锁',cancelText:'取消',onOk(){resolve(true)},onCancel(){resolve(false)}})))return
 const ontologyId=Number(nativeModelContext.value.ontologyId||0),list=(targetsList||[]).map(item=>({target_type:String(item.target_type||''),target_key:String(item.target_key||'')})).filter(item=>item.target_type&&item.target_key)
 if(!ontologyId||!list.length){notice.value='请先选择要解锁的本体内容';return}
 if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有解锁本体内容的权限';return}
 ontologyLockSaving.value=true
 try{const bridge=requireBridge();if(typeof bridge.unlockTargets!=='function')throw Error('当前格物面板不支持本体解锁');const response=await bridge.unlockTargets(ontologyId,{targets:list});await refreshNativeLocks();const blocked=response?.blocked||response?.data?.blocked||[];notice.value=blocked.length?(response?.message||(blocked.length+' 项因上级仍处于锁定状态未解锁')):(response?.message||('已解锁 '+list.length+' 项'))}catch(error){notice.value='解锁失败：'+(error?.message||String(error))}finally{ontologyLockSaving.value=false}
}
async function validateNativeRelations(keys=null){
 if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有执行关系校验的权限';return}
 const ontologyId=Number(nativeModelContext.value.ontologyId||0),wanted=Array.isArray(keys)?new Set(keys.map(String)):null,rows=(graph.value.relationships||[]).filter(rel=>!wanted||!wanted.size||wanted.has(String(rel.relationship_key)))
 if(!ontologyId||!rows.length){notice.value='当前没有可校验的本体关系';return}
 const bridge=requireBridge();if(typeof bridge.validateRelation!=='function'){notice.value='当前格物面板未接入关系试连校验';return}
 const governanceRelations=new Map((nativeModelData.value?.relationships||[]).map(row=>[String(row.relationship_key||row.relation_key||''),row]))
 const results=[]
 for(const rel of rows){const key=String(rel.relationship_key||'');if(!governanceRelations.has(key)){results.push({key,unassessed:true});continue}try{const result=await bridge.validateRelation(ontologyId,key,'sample');results.push({key,outcome:relationshipDiagnosticOutcome(result?.data??result??{})})}catch(error){results.push({key,error:error?.message||String(error)})}}
 const missing=results.filter(row=>row.unassessed).length,measured=results.filter(row=>!row.unassessed)
 notice.value=(missing?'未评估 '+missing+' 条（治理工作稿中未找到对应关系，不能判定样本匹配为 0）。':'')+(measured.length?'关系试连校验完成：'+measured.map(row=>row.error?(row.key+' 失败（'+row.error+'）'):(row.key+' '+(({verified:'已验证',dataCondition:'数据条件未满足',failed:'失败',pending:'待确认'})[row.outcome]||row.outcome))).join('；'):'')
}
async function deleteNativeTarget(kind,primaryKey,expectedKey,label){
 return removeWorkingItem(kind,primaryKey,expectedKey,label)
}
// The impact-aware GeWu intent owns the only dialog and the frozen fingerprint.
let removalTicket=0
async function openModelRemoval(ctx,impact,epoch,key){
 if(removalTicket)return
 const {projectId,ontologyId}=ctx
 const current=()=>epoch===canvasEpoch&&key===id.value&&!switching.value&&
  !manualOpen.value&&!directMappingOpen.value&&!directPreview.value&&
  nativeModelContext.value.loaded&&nativeModelContext.value.canEditStructure&&
  nativeModelContext.value.projectId===projectId&&nativeModelContext.value.ontologyId===ontologyId
 if(!current()||!ontologyId||impact?.found!==true||impact.project_id!==projectId||
    impact.ontology_id!==ontologyId||!impact.cascade_counts||!impact.fingerprint)
   return antMessage.error('无法核对当前本体和影响范围，请刷新后重试')
 const ticket=++removalTicket
 try{
  const result=await requireBridge().deleteOntologyModel(projectId,ontologyId,impact.fingerprint)
  if(ticket!==removalTicket)return
  if(result?.deleted!==1||result.project_id!==projectId||result.ontology_id!==ontologyId)
    throw Error('未核实删除结果，请刷新，不要重复提交')
  if(!current()){antMessage.warning('本体已删除，工作台已切换，请刷新核对');return}
  returnToWorking()
  releaseLifecycleSummary.value=null
  await loadNativeModelContext()
  const next=nativeModelContext.value
  if(next.projectId!==projectId||(!next.loaded&&!next.emptyProject)||next.ontologyId===ontologyId)
    throw Error('服务已返回删除回执，但画布未核实，请刷新，不要重复提交')
  antMessage.success('本体模型已删除')
 }catch(error){
  if(ticket===removalTicket&&String(error?.message||'')!=='已取消操作')antMessage.error(error.message||'删除未核实，请刷新核对')
 }finally{removalTicket=0}
}
async function reviewCurrentRemoval(){
 const ctx=nativeModelContext.value,epoch=canvasEpoch,key=id.value
 try{
  if(!ctx.canEditStructure||!ctx.loaded||!ctx.ontologyId||directPreview.value||manualOpen.value||directMappingOpen.value)
   throw Error('请返回有编辑权限的当前本体后再操作')
  const impact=await requireBridge().reviewOntologyRemoval(ctx.projectId,ctx.ontologyId)
  openModelRemoval(ctx,impact,epoch,key)
 }catch(error){antMessage.error(error.message||'无法核对本体删除影响')}
}
async function runNativeRowAction(payload={}){
 const action=String(payload.action||''),node=nativeNodeData(payload),inner=node.payload||node
 const className=nativeNodeClassName(payload),attrName=nativeNodeAttributeName(payload),nodeType=String(node.nodeType||inner.nodeType||'')
 if(action==='create'){handleNativeCreateObject();return}
 if(action==='create-attribute'){if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有编辑本体结构的权限';return}void openEditor('attr',{className});return}
 if(action==='view'){handleNativeOpenDetail(node);return}
 if(action==='edit'){const row=findNativeNodeResource(className);if(!row){notice.value='未找到要编辑的对象';return}if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有编辑本体结构的权限';return}void openEditor('node',{},row);return}
 if(action==='edit-attribute'){const row=findNativeAttributeResource(className,attrName);if(!row){notice.value='未找到要编辑的属性';return}if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有编辑本体属性的权限';return}void openEditor('attr',{},row);return}
 if(action==='delete'){if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有删除本体结构的权限';return}void deleteNativeTarget('node',className,'node:'+className,node.title||node.class_alias||className);return}
 if(action==='delete-attribute'){const row=findNativeAttributeResource(className,attrName);if(!row){notice.value='未找到要删除的属性';return}if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有删除本体属性的权限';return}void deleteNativeTarget('attr',row.id,row.key,row.label);return}
 if(action==='lock'||action==='unlock'){
  if(!nativeModelContext.value.canEditStructure){notice.value='当前角色没有锁定或解锁本体内容的权限';return}
  const target=resolveOntologyLockTarget(node);if(!target){notice.value='该节点没有可锁定的标识';return}
  if(action==='unlock')void submitNativeUnlock([target]);else openNativeLockModal('lock',[target]);return
 }
 if(action==='batch-validate-relations'){void validateNativeRelations();return}
 if(action==='lock-batch'){handleNativeOntologyLockBatch(payload.payload||payload);return}
 if(action==='lock-manage'){handleNativeOntologyLockManage();return}
 if(action==='create-domain'){openManualDomainEditor(null);return}if(action==='edit-domain'){openManualDomainEditor(payload?.payload||payload?.target||payload);return}if(action==='delete-domain'){
  const key=String(inner.domain_key||node.domainKey||'')
  if(!key||nodeType!=='ontology-domain')return antMessage.warning('业务域标识不明确，请刷新工作稿')
  return writeStructure('确认删除业务域：'+(node.title||key)+'（'+key+'）？',structureScope(),(ops,oid)=>ops.deleteDomain(oid,key))
 }
 if(action==='delete-ontology-model')return reviewCurrentRemoval()
 if(action==='batch-delete-all'){notice.value='批量删除属于高风险操作，当前未执行。';return}
}
async function handleNativeDeleteGraphTarget(payload={}){

 const type=String(payload.type||''),target=payload.target||{}
 if(type==='node'){const className=String(target.class_name||target.className||target.entity_key||target.id||'');if(className)await deleteNativeTarget('node',className,'node:'+className,target.class_alias||target.label||className);return}
 if(type==='link'||type==='edge'){const key=String(target.relationship_key||target.relation_key||target.id||'');if(key)await deleteNativeTarget('edge',key,'edge:'+key,target.edge_alias||target.label||key);return}
 notice.value='未识别的删除目标'
}
function handleNativeReloadLayout(){void loadGraphLayoutFromBackend()}
${project(5523,5619,'const ontologyModelingStepDrafts')}
${project(5631,5643,'function openOntologyModelingStepDraft')}
function prefillAiWorkbenchForDatasourceTask(label,sourceId,options){
 const source=sourcePage.value?.sources.find(item=>Number(item.id)===Number(sourceId))?.rawSource
 if(!source)return antMessage.warning(t('请先选择一个数据来源'))
 const payload=buildDatasourceHarnessPayload(source,scopeId.value,options)
 openWorkbenchAiDraft({prompt:payload.instruction,executionContext:{...payload.executionContext,action:payload.action,action_label:payload.actionLabel,params:payload.params}})
 return payload
}
${project(6895,6910,'function startSemanticRecognitionForDatasource').replaceAll('message.','antMessage.')}
function openAiConversationPanel(){rightMaximized.value=false;shellLayout.rightVisible=true}
function openWorkbenchAiDraft(payload){
 if(busy.value||loading.value||switching.value||question.value)return antMessage.warning(t('请先完成当前对话或新建空白建模会话'))
 openAiConversationPanel()
 prefill.value=payload.executionContext
 input.value=payload.prompt;notice.value=payload.successMessage||''
}
function handleNativeTreeAction(action){
 if(action==='manual-modeling')return void openManualCanvas()
 if(action==='ai-direct-mapping-modeling')return openDirectMappingModal()
 ${project(8287,8300,"action === 'modeling-guidance'")}
 ${project(8707,8721,"action === 'ai-build-ontology'")}
 notice.value='未识别的建模入口：'+action
}
async function mergeSelectedChangesWithAi(changeIds){
 if(busy.value||loading.value||switching.value||question.value||uploads.value.length||input.value.trim()){
  antMessage.warning('请先完成当前对话或新建空白建模会话');return
 }
 const message=antMessage,projectId=releaseProjectId,currentOntologyId=releaseOntologyId,activeConversationId=id
 const currentRouteName=computed(()=>activeWorkbenchPageContext.value.routeName)
 const currentRoutePath=computed(()=>activeWorkbenchPageContext.value.routePath)
 const aiRuntimeStore={triggerExecution:async payload=>{
  const text=buildPageActionMessage(payload)
  await submitChat(text,{...payload.executionContext,params:payload.params})
  if(input.value===text)throw Error(notice.value||t('AI 融合启动失败'))
 }}
 const changes=workbenchChanges.value.filter(change=>changeIds.map(String).includes(String(change.id)))
 ${project(9418,9481,'merge_schema_changes')}
function handleNativeModuleAction(action){const key=String(action||'');if(key==='publish-version'){handleNativePublishVersion();return}if(key==='batch-delete-all'||key==='delete-ontology-model'){notice.value='批量删除和删除整个本体属于高风险操作，当前未执行。';return}notice.value='未识别的本体模块操作：'+key}
function handleNativePublishVersion(){void openReleasePublishModal()}
${project(3069,3173,'function normalizeWorkbenchChange(row')}
const changeTodoCenterOpen=ref(false),changeTodoInitialTab=ref('pending'),changeTodoScopeIds=ref([])
const workbenchChanges=ref([]),workbenchChangesLoading=ref(false)
const changeTodoCount=computed(()=>workbenchChanges.value.filter(isActiveWorkbenchChange).length)
const sourceChangeDetailOpen=ref(false),selectedSourceChange=ref(null)
const sourceTreeChangeProjection=computed(()=>sourcePage.value?.changeProjection||{paths:new Map()})
const governanceTodoSummary=governanceTodoState
${project(2688,2699,'ontologyPendingPublishTodo').replace("openGovernanceModal('candidates')","openGovernanceVersionTab('candidates')")}
let changeEpoch=0
async function refreshChangeTodoCenter(){
 const epoch=++changeEpoch
 workbenchChangesLoading.value=true
 try{
  const result=await requireBridge().listProjectChanges()
  if(epoch!==changeEpoch)return
  const rows=result.changes
  changeProjectId.value=result.projectId
  workbenchChanges.value=rows.map(normalizeWorkbenchChange)
 }catch(e){
  if(epoch!==changeEpoch)return
  changeProjectId.value=0;workbenchChanges.value=[]
  antMessage.error(e.message||t('变更记录加载失败'))
 }finally{if(epoch===changeEpoch)workbenchChangesLoading.value=false}
}
onMounted(refreshChangeTodoCenter)
function openChangeTodoCenter(ids=[],tab='pending'){
 sourceVisited.value=true
 changeTodoInitialTab.value=tab;changeTodoScopeIds.value=ids
 changeTodoCenterOpen.value=true
 void refreshChangeTodoCenter()
}
function openProjectChangeTodos(){openChangeTodoCenter()}
function openSourceChangeDetail(change){selectedSourceChange.value=change;sourceChangeDetailOpen.value=true}
${project(11349,11355,'function openTreeStructureChanges')}
function locateSourceStructureChange(change){
 const path=sourceTreeChangeProjection.value.paths.get(String(change.id))
 if(!path)return
 handleSelectPanel('ontology.data');changeTodoCenterOpen.value=false
 sourcePage.value?.focusChange(path)
}
async function handleSourceChangeDetailChanged(){
 await refreshChangeTodoCenter()
 await sourcePage.value?.refresh()
}
function handleChangeCenterAiMerge(ids){
 if(!ids.length||!changeProjectId.value||changeProjectId.value!==releaseProjectId.value)return antMessage.warning(t('请先进入项目工作台'))
 changeTodoCenterOpen.value=false
 void mergeSelectedChangesWithAi(ids)
}
function openProjectGovernanceTodos(){openWorkingChecks()}
watch(id,clearProposals,{flush:'sync'})
// Native write receipts and business refresh events drive the graph. Finishing a
// chat turn or answering a question does not imply that the model changed.
function openReportCoverage(label){if(!reportData.value){notice.value=graph.value.message||'属性信息不可用，暂不能生成报告。';return}rightMaximized.value=false;shellLayout.rightVisible=true;reportOpen.value=true;notice.value=label+'：已打开实时建模报告，请切换到对应页签查看真实数据。'}
function handleNativeStructureUpdated(){void syncWorking().catch(e=>notice.value=e.message)}
async function handleNativeExternalSync(){try{await loadNativeModelContext();if(nativeModelContext.value.error)throw Error(nativeModelContext.value.error);notice.value='已刷新当前项目本体'}catch(error){notice.value='刷新失败：'+(error?.message||String(error))}}
const zeroIds=computed(()=>[...zeroSampleRelationshipKeys(visibleGraph.value.relationships)])
watch(zeroIds,ids=>{if(!ids.length)highlightZero.value=false})
function handleGraphDiagnostics(){
 const rows=visibleGraph.value.relationships, eligible=new Set(relationshipValidationKeys(rows))
 const measured=rows.filter(r=>eligible.has(r.relationship_key)&&relationshipSampleMatchedCount(r)!=null).length
 highlightZero.value=zeroIds.value.length>0&&!highlightZero.value
 notice.value=!measured?'当前可见关系没有可用的样本试连证据，无法判断是否为 0。':
  '有试连证据 '+measured+' 条，匹配为 0 的关系 '+zeroIds.value.length+' 条，未评估 '+(eligible.size-measured)+' 条。'+(zeroIds.value.length?(highlightZero.value?'已高亮。':'已关闭高亮。'):'')
}
function nativeBusinessQuestionStats(metadata={}){const total=Number(metadata.business_question_count??metadata.total_business_questions??metadata.question_count??metadata.total_questions??0),verified=Number(metadata.verifiable_question_count??metadata.answerable_question_count??metadata.verified_question_count??metadata.validated_question_count??0);return{total:Number.isFinite(total)?total:0,verified:Number.isFinite(verified)?Math.min(verified,Number.isFinite(total)&&total>0?total:verified):0}}
const nativeReportSourceTables=computed(()=>manualTables.value.map(table=>({...table,fields:(table.fields||[]).map(field=>({...field,fieldName:field.name,fieldAlias:field.alias,fieldType:field.type,mappingCount:Number(field.mappingCount||0)}))})))
const governanceAttributeCoverage=computed(()=>workbenchCoverageSummary.value?.attribute_coverage||{})
const governanceRates=computed(()=>{const sc=workbenchCoverageSummary.value?.source_coverage||{},ac=governanceAttributeCoverage.value,total=Number(sc.total_field_count||0),mapped=Number(sc.modeled_field_count??sc.mapped_field_count??0),aTotal=Number(ac.total_attribute_count||0),aMapped=Number(ac.mapped_attribute_count||0);return{fieldCoverageRate:total>0?Math.round(mapped/total*1000)/10:null,attributeMappingRate:aTotal>0?Math.round(aMapped/aTotal*1000)/10:null,sourceDispositionRate:total>0?Math.round(Number(sc.handled_field_count??mapped)/total*1000)/10:null,unhandledCount:Number(sc.unhandled_field_count??Math.max(total-mapped,0))}})
const reportData=computed(()=>{
 const g=workingGraph.value
 if(g.blocked||!g.fieldsReady||!g.classes.length)return null
 const attributes=g.classes.flatMap(c=>c.attributes||[])
 const governance=governanceTodoState.value
 const backendReport=nativeModelData.value?.metadata?.modeling_report||null
 const report=buildWorkbenchModelingReportPanelData({
  currentModelingReport:backendReport,
  ontologyClasses:g.classes,ontologyAttributes:attributes,ontologyRelationships:g.relationships||[],
  sourceSchemaTables:nativeReportSourceTables.value,workbenchCoverageSummary:workbenchCoverageSummary.value,
  businessQuestionStats:nativeBusinessQuestionStats(nativeModelData.value?.metadata||{}),
  governanceTodoItems:governance.items||[],governanceTodoLoaded:Boolean(governance.loaded),
 })
 const stats=governance.stats||{}
 const mismatch=Boolean(governance.loaded&&stats.object_count!=null&&(Number(stats.object_count)!==g.classes.length||Number(stats.attribute_count||0)!==attributes.length||Number(stats.relationship_count||0)!==(g.relationships||[]).length))
 const scope=(directPreview.value?'当前直映预览：':'当前项目本体：')+g.classes.length+' 个对象、'+attributes.length+' 个属性、'+(g.relationships||[]).length+' 条关系。'
 const check=governance.loaded&&stats.object_count!=null?'DataGov 治理工作稿检查：'+Number(stats.object_count||0)+' 个对象、'+Number(stats.attribute_count||0)+' 个属性、'+Number(stats.relationship_count||0)+' 条关系。':''
 report.summary=backendReport?'已读取服务器保存的建模报告。':scope+(check?' '+check:'')+(mismatch?' 治理检查与当前图谱的统计不一致，请刷新检查后核对。':' 当前为实时概览，未执行正式报告评分。')
 if(!governance.loaded){report.overviewActions=[];report.nextActions=[]}
 if(!backendReport){
  report.evidence.items=[...(report.evidence.items||[]),{label:'治理待办',value:governance.loaded?governance.count+' 项':'未读取'}]
  const sc=workbenchCoverageSummary.value?.source_coverage||{}
  if(sc.total_field_count!=null)report.evidence.items.push({label:'源字段范围',value:(sc.modeled_field_count??sc.mapped_field_count??0)+'/'+sc.total_field_count+' 已建模'})
 }
 return report
})
watch(reportData,data=>{if(!data)reportOpen.value=false})
function openModelReport(){if(!reportData.value){notice.value=graph.value.message||'属性信息不可用，暂不能生成概览。';return}rightMaximized.value=false;shellLayout.rightVisible=true;reportOpen.value=true}
async function prefillAiSuggestion(prompt,label='AI 建议'){
 if(manualOpen.value&&manualDraftDirtyCount.value>0){if(!await confirmManualLeave(label))return}
 reportOpen.value=false;governanceTodoCenterOpen.value=false;manualOpen.value=false;rightMaximized.value=false;shellLayout.rightVisible=true
 if(busy.value||loading.value||switching.value){notice.value='当前会话正在处理，请完成后再获取'+label;return}
 input.value=String(prompt||'').trim();notice.value=label+'已填入输入框，请确认后发送'
 nextTick(()=>{const box=document.querySelector('.c-input-editor');box?.focus?.()})
}
function reportAiPrompt(action={}){
 if(action.key==='generate_modeling_report')return ['请基于当前项目的结构化本体事实源生成建模报告。','请读取当前对象、属性、关系、业务域、字段覆盖、质量发现、业务问题验证和变更历史。','不要只根据聊天摘要生成报告；请明确区分已验证结果、未验证项和仍需人工处理的风险。'].join('\\n')
 if(action.key==='quick_repair_modeling_all'){const rows=(action.items||[]).map((item,index)=>(index+1)+'. '+(item.title||'')+(item.detail?'：'+item.detail:'')).join('\\n');return '请逐项分析以下本体建模待办并给出具体的修复建议，写入前逐项确认：\\n'+(rows||'请先读取当前本体治理待办。')}
 const title=action.issue?.title||action.dimension?.title||action.label||'当前建模问题';const detail=action.issue?.detail||action.issue?.explanation||action.dimension?.summary||action.dimension?.detail||'';return '请优化建模报告中的「'+title+'」。'+(detail?'\\n依据：'+detail:'')+'\\n请先解释原因与影响，再给出具体的修改建议；未经确认不得写入正式模型。'
}
function governanceTodoAiPrompt(item={}){return ['请分析当前本体治理待办并给出具体的处理建议：'+(item.title||'待处理问题'),'问题类型：'+(item.issue_kind||item.kind||'未分类'),'详情：'+(item.detail||item.suggestion||'暂无更多详情'),'目标：'+(item.target_text||(item.targets||[]).join('、')||'未指定'),'请说明证据、影响范围和建议处理步骤；未经确认不要写入正式模型。'].join('\\n')}
function handleModelReportAction(action={}){const key=String(action?.key||'');if(key==='open-governance-todo-center'){reportOpen.value=false;governanceCenterTab.value='check';governanceTodoCenterOpen.value=true;return}if(key==='generate_modeling_report'){prefillAiSuggestion(reportAiPrompt(action),'建模报告 AI 指令');return}if(['quick_repair_modeling_all','quick_repair_modeling_dimension','quick_repair_modeling_principle'].includes(key)){prefillAiSuggestion(reportAiPrompt(action),'AI 优化建议');return}notice.value='未识别的报告动作，未执行写入。'}
function applyGovernancePayload(root){const gov=root?.governance||root;if(!gov||!Array.isArray(gov.items))return false;governanceTodoState.value={loaded:true,loading:false,error:'',items:gov.items,count:Number(gov.count||gov.items.length||0),blockingCount:Number(gov.blocking_count||gov.blockingCount||0),ignoredCount:Number(gov.ignored_count||gov.ignoredCount||0),publishSteps:Array.isArray(gov.publish_steps)?gov.publish_steps:[],counts:gov.counts||{},qualityFindingItems:Array.isArray(gov.quality_finding_items)?gov.quality_finding_items:[],stats:gov.stats||governanceTodoState.value.stats};return true}
async function refreshGovernanceState(usePost=false){const ontologyId=Number(nativeModelContext.value.ontologyId||0);if(!ontologyId)return false;const b=requireBridge();if(typeof b.readGovernanceTodos!=='function'){governanceTodoState.value={...governanceTodoState.value,loaded:false,error:'当前格物面板不支持读取治理待办'};return false}
 governanceCheckPending.value=true;governanceTodoState.value={...governanceTodoState.value,loading:true,error:''}
 try{
  if(usePost){if(typeof b.startWorkbenchCheck!=='function')throw Error('当前格物面板不支持运行发布检查');let response=await b.startWorkbenchCheck(ontologyId,false),root=response?.data??response??{},state=root.check_state||response?.check_state||null,tries=0
   while(state&&['queued','refreshing','running'].includes(String(state.status||''))&&tries<30){await new Promise(resolve=>setTimeout(resolve,2000));response=await b.readWorkbenchChecks(ontologyId,true);root=response?.data??response??{};state=root.check_state||null;tries+=1}
   governanceCheckState.value=state||governanceCheckState.value;if(applyGovernancePayload(root)){notice.value='发布检查已刷新，读取到 '+governanceTodoState.value.count+' 项待办';return true}
  }
  const [govPayload,covPayload,checkPayload]=await Promise.all([b.readGovernanceTodos(ontologyId,true),typeof b.readWorkbenchCoverage==='function'?b.readWorkbenchCoverage(ontologyId):null,typeof b.readWorkbenchChecks==='function'?b.readWorkbenchChecks(ontologyId,true):null])
  const govRoot=govPayload?.data??govPayload??{};applyGovernancePayload(govRoot);workbenchCoverageSummary.value=covPayload?.data??covPayload??workbenchCoverageSummary.value;governanceCheckState.value=(checkPayload?.data??checkPayload)?.check_state||governanceCheckState.value;return true
 }catch(error){governanceTodoState.value={...governanceTodoState.value,loading:false,loaded:false,error:error?.message||String(error)};notice.value='治理待办刷新失败：'+(error?.message||String(error));return false}finally{governanceCheckPending.value=false;if(governanceTodoState.value.loading)governanceTodoState.value={...governanceTodoState.value,loading:false}}
}
function runGovernanceCheck(){return refreshGovernanceState(true).then(result=>{void loadReleaseChainState();return result})}
function prefillGovernanceBatchAi(items=[]){const rows=(items||[]).slice(0,20).map((item,index)=>(index+1)+'. '+(item.title||'待处理问题')+(item.detail?'：'+item.detail:'')).join('\\n');prefillAiSuggestion('请逐项分析以下本体治理待办并给出具体的处理建议，写入前逐项确认：\\n'+(rows||'请先读取当前本体治理待办。'),'批量治理 AI 指令')}
function governanceTodoLocatorText(item={}){return [item.target_text,...(Array.isArray(item.targets)?item.targets:[]),item.title,item.detail].filter(Boolean).join(' ')}
function governanceTargetClass(item={},targetKey=''){const loc=item.locator||{},text=governanceTodoLocatorText(item);const raw=String(targetKey||loc.ontology_object_key||'').replace(/^object:/,'').trim();return graph.value.classes.find(row=>raw&&(String(row.class_name)===raw||String(row.entity_key||'')===raw||String(row.class_alias)===raw))||graph.value.classes.find(row=>text&&(text.includes(row.class_name)||text.includes(row.class_alias)))||null}
async function saveNativeTodoDisposition(locator={},status='ignored'){const ontologyId=Number(nativeModelContext.value.ontologyId||0),b=requireBridge();if(status==='acknowledged'){notice.value='质量发现标记需要在对应质量阶段处理，本次未修改。';return false}if(typeof b.setWorkbenchIssueDisposition!=='function'){notice.value='当前格物面板不支持治理待办处置写入，本次未修改。';return false}if(String(locator.type||'')!=='ontology_issue'||!locator.issue_key){notice.value='该待办没有可持久化的问题标识，本次未修改。';return false}try{await b.setWorkbenchIssueDisposition(ontologyId,{issue_key:String(locator.issue_key),status});await refreshGovernanceState(false);notice.value=status==='ignored'?'问题已忽略，可随时重新打开':'问题已重新打开';return true}catch(error){notice.value='待办处置失败：'+(error?.message||String(error));return false}}
async function handleGovernanceTodoAction(payload={}){
 const action=String(payload.action||''),item=payload.item||{},locator=item.locator||{},detailAction=String(payload.detailAction||'')
 if(action==='ai'){prefillAiSuggestion(governanceTodoAiPrompt(item),'治理待办 AI 建议');return}
 if(action==='batch-ai'){prefillGovernanceBatchAi(payload.items||[]);return}
 if(action==='preview'){const tables=manualTables.value.filter(row=>String(row.tableName)===String(locator.table_name||'')&&(!locator.datasource_id||String(row.datasourceId)===String(locator.datasource_id)));if(tables.length===1){const table=tables[0];manualSampleTable.value=table;manualSamplesOpen.value=true;return}notice.value='该待办没有可定位到当前授权范围的来源表';return}
 if(action==='ignore'||action==='reopen'||action==='mark'){void saveNativeTodoDisposition(locator,action==='ignore'?'ignored':action==='reopen'?'open':'acknowledged');return}
 if(action==='edit-object'){
  const className=String(payload.targetKey||locator.ontology_object_key||'').trim();const cls=governanceTargetClass(item,className)
  if(!cls){notice.value='治理工作稿对象'+(className?'「'+className+'」':'')+'不在当前工作稿中，未打开编辑。';return}
  governanceTodoCenterOpen.value=false;const row=findNativeNodeResource(cls.class_name);if(row){await locate(row);await openManualCanvas()}else notice.value=nativeModelContext.value.canEditStructure?'当前对象没有可用的编辑入口':'当前角色没有编辑本体结构的权限';return
 }
 if(action==='edit-attribute'){
  const className=String(payload.targetKey||locator.ontology_object_key||'').trim(),attrName=String(payload.attributeKey||locator.attribute_key||'').trim(),cls=governanceTargetClass(item,className)
  const attr=cls?.attributes?.find(row=>String(row.name)===attrName||String(row.attr_key||'')===attrName||String(row.alias)===attrName)
  if(!cls||!attr){notice.value='治理工作稿属性'+(attrName?'「'+attrName+'」':'')+'不在当前工作稿中，未打开编辑。';return}
  governanceTodoCenterOpen.value=false;const row=findNativeAttributeResource(cls.class_name,attr.name);if(row){await locate(row);await openManualCanvas()}else notice.value=nativeModelContext.value.canEditStructure?'当前属性没有可用的编辑入口':'当前角色没有编辑本体结构的权限';return
 }
 if(action==='detail'&&detailAction==='locate_object'){const cls=governanceTargetClass(item,payload.targetKey);if(cls){governanceTodoCenterOpen.value=false;void locate(findNativeNodeResource(cls.class_name));return}notice.value='未在当前本体图谱中找到该待办对应对象';return}
 if(action==='detail'&&detailAction==='locate_mapping'){governanceTodoCenterOpen.value=false;void openManualCanvas();notice.value='已打开手动建模画布查看映射';return}
 if(action==='detail'&&['edit_relationship','adjust_scope','remove_attribute','remove_relationship','recompile_rules'].includes(detailAction)){notice.value='该建模范围冲突处置尚未接入当前平台具名操作，本次未修改。';return}
 if(action==='handle'||action==='locate'||action==='open-source-tables'){
  const cls=governanceTargetClass(item,payload.targetKey);if(cls){governanceTodoCenterOpen.value=false;void locate(findNativeNodeResource(cls.class_name));return}
  if(locator.table_name){governanceTodoCenterOpen.value=false;handleSelectPanel('ontology.data');sourceVisited.value=true;notice.value='已切换到数据来源，请定位表 '+locator.table_name+(locator.field_name?' 字段 '+locator.field_name:'');return}
  notice.value='该待办目标不在当前本体图谱或授权数据来源范围，未定位。';return
 }
 if(action==='detail'||action==='open-source-identity'){notice.value='已选中检查项；详细证据见右侧检查内容。';return}
 notice.value='该检查项操作将在对应治理阶段处理，本次未写入。'
}
// The original TodoCenter uses canPublish for permissions, not snapshot freshness.
function publishPermissionError(ctx){
 if(!ctx.canPublish)return '当前账号缺少本体发布权限'
 if(!ctx.canConfirm)return '当前账号缺少版本确认权限'
 if(!ctx.canEdit)return '当前账号缺少模型编辑权限'
 return ''
}
const releaseCanPublish=computed(()=>Boolean(!directPreview.value&&nativeOntologyModel.value&&
 nativeModelContext.value.loaded&&nativeModelContext.value.ontologyId&&!publishPermissionError(nativeModelContext.value)))
${project(2656,2666,'function isActionableReleaseCandidate')}
const releasePendingCandidate=computed(()=>releaseCandidates.value.find(isActionableReleaseCandidate)||null)
const releasePendingCandidateVersion=computed(()=>String(releasePendingCandidate.value?.version||''))
const releasePendingCandidatePhase=computed(()=>{const s=String(releasePendingCandidate.value?.status||'').toLowerCase();return s==='approved'?'passed':s==='pending_review'?'pending_review':s==='rejected'?'blocked':s==='validating'?'running':s||''})
const releasePendingCandidateReady=computed(()=>{const c=releasePendingCandidate.value;return Boolean(c&&['pending_confirmation','approved'].includes(String(c.status||'').toLowerCase())&&String(c.validation_status||'')==='completed')})
const releaseLatestPublishedVersion=computed(()=>String(releaseLifecycleSummary.value?.latest_published_version?.version||releaseVersions.value[0]?.version||''))
provide('gewu.modeling.state.v1',computed(()=>({
 versionLabel:releaseLatestPublishedVersion.value,objectCount:graph.value.classes.length,
 blockingCount:governanceTodoState.value.blockingCount,canPublish:releaseCanPublish.value,
 datasourceCount:sourceCount.value
})))
const releaseOntologyVersionLabel=computed(()=>releaseLatestPublishedVersion.value||'未发布')
const releaseOntologyDraftStateLabel=computed(()=>{const s=String(releaseLifecycleSummary.value?.primary_state||'working_copy');const v=String(releaseLifecycleSummary.value?.primary_version||'');if(s==='pending_confirmation')return '待确认 '+v;if(s==='pending_review')return '已确认 '+v;if(s==='approved')return '可提交 '+v;return releaseLifecycleSummary.value?.working_copy?.changed_since_published?'草稿有未提交修改':(releaseLatestPublishedVersion.value?'草稿与 '+releaseLatestPublishedVersion.value+' 一致':'尚未提交的草稿')})
const releaseOntologyVersionHint=computed(()=>releaseLatestPublishedVersion.value?'当前画布是可编辑草稿；'+releaseLatestPublishedVersion.value+' 是最近一份已固化版本。':'当前画布是尚未提交的草稿。提交发布后会形成可回溯的已固化版本，后续修改仍从草稿开始。')
const releaseProjectId=computed(()=>Number(nativeModelContext.value.projectId||0))
const releaseOntologyId=computed(()=>Number(nativeModelContext.value.ontologyId||0))
const releaseModalTabs=computed(()=>governanceModalTabs)
const workbenchLifecycleSummary=releaseLifecycleSummary,workbenchReleaseCandidates=releaseCandidates,workbenchVersionHistory=releaseVersions
${project(4993,5010,'function getDrawerTabBadge').replace(/^  if .+decision-trace.+$/m,'')}
const releaseVersionTabBadge=key=>key==='working'&&!releaseLifecycleSummary.value?'':getDrawerTabBadge(key)

function releaseStatusLabel(status){return ({validating:'检查中',pending_confirmation:'待确认',pending_review:'待审核',approved:'可提交',published:'已固化',cancelled:'已取消',rejected:'需修复',superseded:'已被取代'})[String(status||'').toLowerCase()]||String(status||'未知')}
function releaseCandidateRow(item,index=0){
 const status=String(item.status||'').toLowerCase()
 const lifecycle=isActionableReleaseCandidate(item)?'active':(status==='cancelled'?'cancelled':'stale')
 const actions=[]
 if(lifecycle==='active'&&nativeModelContext.value.canConfirm&&['pending_confirmation','rejected'].includes(status))actions.push({key:'confirm-release-candidate',label:'确认通过',type:'primary'})
 if(lifecycle==='active'&&nativeModelContext.value.canPublish&&status==='approved')actions.push({key:'publish-release-candidate',label:'发布版本',type:'primary',danger:true})
 actions.push({key:'view-validation',label:'查看检查 / 豁免'})
 actions.push({key:'view-diff',label:'对比当前草稿'})
 return {key:'candidate-'+String(item.id||index),candidateId:item.id,rowType:'release-candidate',lifecycleGroup:lifecycle==='active'?'pending':'inactive',lifecycleStatus:lifecycle,version:String(item.version||'待提交版本'),status:releaseStatusLabel(status),statusShort:releaseStatusLabel(status),summary:String(item.description||'已从草稿保存的隔离候选版本'),description:String(item.description||'已从草稿保存的隔离候选版本'),createdAt:String(item.created_at||''),createdBy:String(item.created_by||''),facts:[{label:'检查',value:String(item.validation_status||'未检查')}],workingCopyChanged:item.working_copy_alignment?.matches_working_copy===false,validationStatus:String(item.validation_status||'not_evaluated'),validationDetailsReady:false,validationProblems:[],validationError:'',releaseQualityStatus:String(item.release_quality_status||''),releaseQualityLabel:releaseStatusLabel(status),actions}
}
function releasePublishedRow(item,index=0){const id=item.id||item.version_id||item.version||index+1;return {key:'published-'+String(id),versionId:id,candidateId:item.change_details?.release_candidate_id,rowType:'published-version',version:String(item.version||item.model_version||'v?'),status:'已固化',statusShort:'已固化',summary:String(item.description||item.summary||'已固化版本'),description:String(item.description||item.summary||'已固化版本'),createdAt:String(item.published_at||item.created_at||''),createdBy:String(item.created_by||''),facts:[{label:'发布',value:String(item.version||'')}],lifecycleStatus:'published',currentEligibility:'ready',actions:[{key:'compare-published-version',label:'对比当前草稿'},...(nativeModelContext.value.canPublish&&item.change_details?.identity_transition&&item.change_details?.release_candidate_id&&item.version===releaseLatestPublishedVersion.value?[{key:'accept-identity-rebuild',label:'接受全量重建'}]:[]),{key:'restore-published-version',label:'恢复为草稿',danger:true}]}}
const releaseCandidateRows=computed(()=>releaseCandidates.value.map(releaseCandidateRow))
const releasePublishedRows=computed(()=>releaseVersions.value.map(releasePublishedRow))
const releaseGovernanceSections=computed(()=>{
 const tab=String(governanceVersionTab.value||'working')
 if(tab==='working'){
  const lc=releaseLifecycleSummary.value||{},wc=lc.working_copy||{},diff={...(wc.diff_from_published||{})}
  const first=!releaseLatestPublishedVersion.value
  if(first){
    diff.added_class_count=workingGraph.value.classes.length
    diff.added_attribute_count=workingGraph.value.classes.reduce((n,c)=>n+c.attributes.length,0)
    diff.added_relationship_count=workingGraph.value.relationships.length
  }
  const changed=Boolean(wc.changed_since_published||first)
  return [
   {type:'info',title:'草稿状态',description:'来自后端 lifecycle-summary 的只读状态',actions:nativeModelContext.value.canEdit?[{key:'create-release-candidate',label:'创建待提交版本',type:'primary'}]:[],items:[{label:'当前阶段',value:releaseOntologyDraftStateLabel.value},{label:'最近已固化',value:releaseOntologyVersionLabel.value},{label:'与待提交版本相比',value:lc.latest_candidate?.working_copy_alignment?.matches_working_copy===false?'内容有变化':lc.latest_candidate?'内容一致':'暂无可比版本'},{label:'发布阻断',value:governanceCheckState.value?.status==='current'?String(governanceTodoState.value.blockingCount||0)+' 项':'请先运行发布检查',tone:governanceTodoState.value.blockingCount?'changed':'clean'},{label:'发布权限',value:nativeModelContext.value.canPublish?'有':'无',tone:nativeModelContext.value.canPublish?'clean':'changed'}]},
   {type:'change-summary',title:'变更内容',description:first?'首次发布 · 当前工作稿':'与最近已固化版本相比',hasChanges:changed,emptyText:'草稿与已固化版本一致，暂无变更',items:[{key:'classes',label:'对象',value:String(Number(diff.added_class_count||0)+Number(diff.removed_class_count||0)+Number(diff.modified_class_count||0)),tone:Number(diff.added_class_count||0)+Number(diff.removed_class_count||0)+Number(diff.modified_class_count||0)?'changed':'none'},{key:'attributes',label:'属性',value:String(Number(diff.added_attribute_count||0)+Number(diff.removed_attribute_count||0)+Number(diff.attribute_type_changed_count||0)),tone:Number(diff.added_attribute_count||0)+Number(diff.removed_attribute_count||0)+Number(diff.attribute_type_changed_count||0)?'changed':'none'},{key:'relationships',label:'关系',value:String(Number(diff.added_relationship_count||0)+Number(diff.removed_relationship_count||0)+Number(diff.modified_relationship_count||0)),tone:Number(diff.added_relationship_count||0)+Number(diff.removed_relationship_count||0)+Number(diff.modified_relationship_count||0)?'changed':'none'},{key:'mapping',label:'字段映射',value:first?nativeModelContext.value.mappingDefinitions.length+' 条':wc.mapping_changed_since_published?'有修改':'没有修改',tone:wc.mapping_changed_since_published?'changed':'none'}]}
  ]
 }
 const candidates=tab==='candidates'
 return [{type:'version-history',title:candidates?'待提交版本':'已固化版本',description:candidates?'已保存的候选版本，检查与确认后仍需显式发布。':'已固化版本不会被直接修改，可对比或恢复为草稿。',emptyText:candidates?'当前没有待提交版本。可创建隔离候选版本，正式写入前仍需二次确认。':'当前没有已固化版本。',activeCandidateCount:releaseCandidateRows.value.filter(r=>r.lifecycleGroup==='pending').length,inactiveCandidateCount:releaseCandidateRows.value.filter(r=>r.lifecycleGroup==='inactive').length,actions:[...(candidates&&nativeModelContext.value.canEdit?[{key:'create-release-candidate',label:'创建待提交版本',type:'primary'}]:[]),{key:'open-release-waiver',label:'风险豁免'},{key:'open-release-diff',label:'版本差异'}],rows:candidates?releaseCandidateRows.value:releasePublishedRows.value}]
})
let releaseReadEpoch=0
async function loadReleaseChainState(){
 const epoch=++releaseReadEpoch
 const bridge=requireBridge(),pid=Number(nativeModelContext.value.projectId||0),oid=Number(nativeModelContext.value.ontologyId||0)
 if(!pid||!oid){releaseLoading.value=false;return}
 releaseLoading.value=true;releaseError.value=''
 const safe=(fn,...args)=>typeof fn==='function'?Promise.resolve().then(()=>fn.apply(bridge,args)).catch(()=>null):Promise.resolve(null)
 try{
  const [lifecycle,candidatesPayload,versionsPayload,rollbacks,nextVersion]=await Promise.all([safe(bridge.readLifecycleSummary,oid),safe(bridge.listReleaseCandidates,oid),safe(bridge.readVersions,oid,{}),safe(bridge.readRollbackRecords,oid),safe(bridge.getNextReleaseVersion,oid)])
  if(epoch!==releaseReadEpoch||pid!==releaseProjectId.value||oid!==releaseOntologyId.value)return
  const lifecycleRoot=lifecycle?.data||lifecycle||null
  releaseLifecycleSummary.value=lifecycleRoot&&typeof lifecycleRoot==='object'?lifecycleRoot:null
  const candidateList=candidatesPayload?.data?.release_candidates||candidatesPayload?.data?.candidates||candidatesPayload?.release_candidates||candidatesPayload?.candidates||candidatesPayload?.items||(Array.isArray(candidatesPayload)?candidatesPayload:[])
  releaseCandidates.value=Array.isArray(candidateList)?candidateList:[]
  const versionList=versionsPayload?.data?.versions||versionsPayload?.versions||versionsPayload?.items||(Array.isArray(versionsPayload)?versionsPayload:[])
  releaseVersions.value=Array.isArray(versionList)?versionList:[]
  const rollbackList=rollbacks?.data?.items||rollbacks?.items||(Array.isArray(rollbacks)?rollbacks:[])
  releaseRollbacks.value=Array.isArray(rollbackList)?rollbackList:[]
  releaseNextVersion.value=String(nextVersion?.data?.version||nextVersion?.version||lifecycleRoot?.suggested_next_version||'')
 }catch(error){if(epoch===releaseReadEpoch)releaseError.value=error?.message||'版本与发布只读数据读取失败'}finally{if(epoch===releaseReadEpoch)releaseLoading.value=false}
}
function openGovernanceVersionTab(tab='working'){governanceTodoCenterOpen.value=true;governanceCenterTab.value='version';governanceVersionTab.value=tab;void loadReleaseChainState()}
function changeGovernanceTopTab(tab){governanceCenterTab.value=tab==='version'?'version':'check';if(governanceCenterTab.value==='version')void loadReleaseChainState()}
function goToSyncFromPublish(){
 if(!slots.sync)return antMessage.warning('当前工作台未装配数据同步面板')
 releaseFirstPublishOpen.value=false
 governanceTodoCenterOpen.value=false
 syncRefreshKey.value++
 handleSelectPanel('sync.plugin')
}
${project(11706,11726,'async function confirmIdentityRebuild')
 .replaceAll('projectId.value','releaseProjectId.value')
 .replaceAll('currentOntologyId.value','releaseOntologyId.value')
 .replace('api.ontology.previewIdentityRebuild(pid, oid, candidateId)','requireBridge().previewIdentityRebuild(oid,candidateId)')
 .replace('api.ontology.acceptIdentityRebuild(pid, oid,','requireBridge().acceptIdentityRebuild(oid,')
 .replaceAll('Modal.', 'AModal.').replaceAll('message.error(', 'antMessage.error(')
 .replace('await triggerPublishCheck()', 'await loadReleaseChainState()')}
function goToGovernanceFromFirstPublish(){
 releaseFirstPublishOpen.value=false
 if(releaseFirstPublishBlockedKind.value==='fix'){
  governanceCenterTab.value='check';governanceTodoCenterOpen.value=true;return
 }
 openGovernanceVersionTab('candidates')
}
let firstPublishRequest=null,releaseReviewTarget=null
const releaseReviewStamp=ref(null)
function workingStamp(){
 const wc=releaseLifecycleSummary.value?.working_copy
 if(!nativeOntologyModel.value?.updated_at||!wc?.semantic_hash)return null
 return JSON.stringify([nativeOntologyModel.value.updated_at,wc.semantic_hash,wc.mapping_rule_version_ids,governanceCheckState.value?.current_fingerprint])
}
let publishRequest=0
const releaseCheckRetry=ref(null)
provide('gewu.release.checkRetry',releaseCheckRetry)
function showPublishBlock(message,kind='fix'){
 releaseFirstPublishBlockedKind.value=kind
 releaseFirstPublishBlockedHint.value=message
}
function readyForDirectPublish(pid,oid){
 const state=governanceCheckState.value,gov=governanceTodoState.value
 if(state?.active_ai){releaseFirstPublishError.value='项目仍在进行 AI 建模，请等待写入结束后重试。';return false}
 if(governanceCheckPending.value||['queued','running','refreshing'].includes(state?.status)){
  releaseFirstPublishError.value='发布检查正在运行，请稍后重试。';return false
 }
 if(!state||!state.status){releaseFirstPublishError.value='未能读取发布检查状态，请重试。';return false}
 if(state.status!=='current'){
  const reason={not_run:'当前工作稿还没有运行发布检查',stale:'上次检查已过期或工作稿已变化',failed:'上次发布检查失败'}[state.status]
  if(!reason){releaseFirstPublishError.value='无法识别发布检查状态，请重新读取。';return false}
  releaseCheckRetry.value={pid,oid}
  releaseFirstPublishError.value=reason+'。请运行发布检查，检查完成后核对版本再发布。'
  return false
 }
 if(!gov.loaded){releaseFirstPublishError.value='未读到最新的发布检查明细，请重试。';return false}
 if(gov.blockingCount>0){
  showPublishBlock('发现 '+gov.blockingCount+' 项阻断发布的问题。'+(gov.items.find(i=>i.blocking&&!i.ignored)?.title||''))
  return false
 }
 const phase=releaseLifecycleSummary.value?.primary_state
 if(!phase){releaseFirstPublishError.value='未能读取本体版本状态，请重试。';return false}
 if(!['working_copy','pending_confirmation','pending_review','approved','validating'].includes(phase)){
  showPublishBlock('当前版本不支持直接发布，请核对版本治理记录。','inspect');return false
 }
 return true
}
const platformOntologyPublish=reactive({loading:false,ontologyId:0,preview:null,error:'',result:null,planState:null,action:'start'})
let platformPublishEpoch=0
function applyPlatformPublishPreview(preview){
 platformOntologyPublish.preview=preview||null
 platformOntologyPublish.planState=preview?.activePublish||platformOntologyPublish.planState||null
}
async function refreshPlatformPublishPreview(){
 if(platformOntologyPublish.loading||!releaseFirstPublishOpen.value)return
 const pid=Number(nativeModelContext.value.projectId||0),oid=Number(nativeModelContext.value.ontologyId||0)
 if(!oid||pid!==Number(releaseProjectId.value||0)||oid!==Number(releaseOntologyId.value||0)||oid!==Number(platformOntologyPublish.ontologyId||0)){
  platformOntologyPublish.error='当前本体已切换，请重新打开发布窗口后再核对；未写入任何内容。';return
 }
 const epoch=++platformPublishEpoch,context=contextEpoch
 const stillCurrent=()=>releaseFirstPublishOpen.value&&epoch===platformPublishEpoch&&context===contextEpoch&&
  Number(nativeModelContext.value.projectId||0)===pid&&Number(nativeModelContext.value.ontologyId||0)===oid
 platformOntologyPublish.loading=true;platformOntologyPublish.error=''
 try{
  const preview=await requireBridge().previewPlatformOntologyPublish(oid)
  if(!stillCurrent())return
  applyPlatformPublishPreview(preview)
  if(preview?.blocker)platformOntologyPublish.error=preview.blocker.message
 }catch{
  if(stillCurrent())platformOntologyPublish.error='核对失败，未写入任何内容；请稍后重试只读核对。'
 }finally{if(epoch===platformPublishEpoch)platformOntologyPublish.loading=false}
}
async function publishPlatformOntologyDefinition(action='start',planId=''){
 if(action&&typeof action==='object')action='start'
 if(platformOntologyPublish.loading||!releaseFirstPublishOpen.value)return
 const pid=Number(nativeModelContext.value.projectId||0),oid=Number(nativeModelContext.value.ontologyId||0)
 if(!oid||pid!==Number(releaseProjectId.value||0)||oid!==Number(releaseOntologyId.value||0)||oid!==Number(platformOntologyPublish.ontologyId||0)){
  platformOntologyPublish.error='当前本体已切换，请重新打开发布窗口后再发布；未写入任何内容。';return
 }
 const epoch=++platformPublishEpoch,context=contextEpoch
 const stillCurrent=()=>releaseFirstPublishOpen.value&&epoch===platformPublishEpoch&&context===contextEpoch&&
  Number(nativeModelContext.value.projectId||0)===pid&&Number(nativeModelContext.value.ontologyId||0)===oid
 platformOntologyPublish.loading=true;platformOntologyPublish.error='';platformOntologyPublish.action=action
 if(action==='start'){platformOntologyPublish.result=null;platformOntologyPublish.planState=null}
 try{
  const outcome=await publishPlatformOntologyThroughBridge(requireBridge(),{ontologyId:oid,action,
   ...(planId?{planId:String(planId)}:{}),isCurrent:stillCurrent})
  if(!stillCurrent())return
  applyPlatformPublishPreview(outcome.preview)
  if(outcome.activePublish||outcome.result?.planState)platformOntologyPublish.planState=outcome.activePublish||outcome.result.planState
  platformOntologyPublish.result=outcome.result||null
  if(outcome.status==='blocked'||outcome.blocked){
   platformOntologyPublish.error=outcome.blocker?.message||outcome.preview?.blocker?.message||'当前差异不能按已确认范围安全发布，未写入任何内容。';return
  }
  if(outcome.status==='noop'){
   platformOntologyPublish.result=null;antMessage.info(outcome.message||outcome.preview?.plan?.summary||'当前没有需要写入的差异，本次未写入。');return
  }
  if(outcome.status==='needs_review'||outcome.status==='partial'){
   platformOntologyPublish.error=outcome.warning?.message||'分步发布仅部分完成，平台可能已部分生效；请核对后再决定继续或停止。';antMessage.warning(platformOntologyPublish.error);return
  }
  if(outcome.status==='stopped'){
   platformOntologyPublish.error='';antMessage.info(outcome.message||'分步发布已停止，已完成部分可能已经生效；未完成部分不会自动继续。');return
  }
  if(outcome.status==='already_synchronized'){
   antMessage.info(outcome.message||'平台正式定义当前已匹配，本次未写入，也不建立归属；请只读核对。');return
  }
  if(outcome.status==='executed'&&outcome.result?.verification?.complete===true&&outcome.result?.planState?.status==='completed'&&outcome.result?.attribution?.attributable===true){
   antMessage.success(outcome.result?.message||'分步发布已完成；约束和平台版本令牌不在可核对范围。');return
  }
  platformOntologyPublish.error='未收到完整、可归因且逐步骤同源回读一致的发布回执；请核对已完成范围，不要重复提交。'
 }catch(error){
  if(!stillCurrent())return
  const unknown=error?.outcomeKind==='unknown'||String(error?.code||'').includes('OUTCOME_UNKNOWN')
  const afterDispatch=String(error?.code||'')==='PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH'
  // Only a read-only preview is refreshed here. Never start a new plan or replay in the catch path.
  try{
   const preview=await requireBridge().previewPlatformOntologyPublish(oid)
   if(stillCurrent())applyPlatformPublishPreview(preview)
  }catch{}
  if(!stillCurrent())return
  platformOntologyPublish.error=afterDispatch
   ?'写入调用已返回但当前本体或页面上下文已经切换；旧结果不会应用到新页面，也不能证明没有写入。请回到原上下文只读核对，不要重复提交。'
   :unknown
    ?'本步骤写入结果未知，平台可能仍在执行或延迟生效。请先只读核对完成范围；系统不会自动重试，未核实前不能继续。'
    :String(error?.code||'')==='PLATFORM_ONTOLOGY_CONTEXT_CHANGED'
     ?'当前本体或页面上下文已切换，旧预检没有发起确认或写入；请重新核对当前本体。'
     :'发布未完成。请核对当前差异、已完成步骤和平台正式本体；若结果未知，请先回读核对，不要重复提交。'
 }finally{if(epoch===platformPublishEpoch)platformOntologyPublish.loading=false}
}
async function openReleasePublishModal(retry){
 if(directPreview.value)return antMessage.warning('当前为直映预览，请返回本体后再发布。')
 const {projectId,ontologyId}=nativeModelContext.value
 if(!ontologyId||!nativeOntologyModel.value)return antMessage.warning('请先完成本体建模，再发布本体版本')
 if(releaseFirstPublishPreparing.value||releaseFirstPublishSubmitting.value)return
 const refresh=retry==='run-check'&&releaseFirstPublishOpen.value&&releaseCheckRetry.value
 releaseCheckRetry.value=null
 const stamp=++publishRequest
 releaseReviewTarget=null
 releaseFirstPublishVersion.value='';releaseFirstPublishPublishedVersion.value='';releaseFirstPublishBlockedHint.value=''
 releaseFirstPublishBlockedKind.value='waiver';releasePublishedDelivery.value=null;releaseFirstPublishError.value=''
 platformPublishEpoch++;platformOntologyPublish.loading=false;platformOntologyPublish.ontologyId=ontologyId;platformOntologyPublish.preview=null;platformOntologyPublish.error='';platformOntologyPublish.result=null;platformOntologyPublish.planState=null;platformOntologyPublish.action='start'
 releaseFirstPublishPreparing.value=true;releaseFirstPublishOpen.value=true
 try{
  if(refresh){
   if(refresh.pid!==projectId||refresh.oid!==ontologyId)throw Error('当前本体已切换，请重新打开发布窗口。')
   if(!await refreshGovernanceState(true))throw Error(governanceTodoState.value.error||'发布检查未完成。')
   if(stamp!==publishRequest||!releaseFirstPublishOpen.value)return
  }
  await syncWorking()
  if(stamp!==publishRequest||!releaseFirstPublishOpen.value)return
  if(projectId!==releaseProjectId.value||ontologyId!==releaseOntologyId.value||directPreview.value)throw Error('本体已变化，请重新打开。')
  const permission=publishPermissionError(nativeModelContext.value)
  if(permission)throw Error(permission)
  if(refresh&&!readyForDirectPublish(projectId,ontologyId))return
  const version=releasePendingCandidate.value?.version||releaseNextVersion.value
  if(!version)throw Error('版本信息加载失败，请重试')
  releaseFirstPublishVersion.value=String(version)
  releaseReviewStamp.value=workingStamp()
  if(!releaseReviewStamp.value)throw Error('未读到工作稿版本标识，请重新读取。')
  releaseReviewTarget={projectId,ontologyId}
 }catch(e){if(stamp===publishRequest)releaseFirstPublishError.value=e.message}
 finally{if(stamp===publishRequest)releaseFirstPublishPreparing.value=false}
}
async function confirmReleaseWrite(title,content,run){
 const ok=await new Promise(resolve=>{AModal.confirm({title,content,okText:'确认执行',okType:'danger',cancelText:'取消',onOk(){resolve(true)},onCancel(){resolve(false)}})})
 if(!ok)return false
 await run();return true
}
async function confirmFirstPublish(payload={}){if(releaseFirstPublishSubmitting.value||releaseFirstPublishPreparing.value)return;const pid=Number(nativeModelContext.value.projectId||0),oid=Number(nativeModelContext.value.ontologyId||0),version=releaseFirstPublishVersion.value,description=String(payload.description||'').trim();if(!pid||!oid||!version||!description)return
 if(!releaseFirstPublishOpen.value||releaseFirstPublishError.value||releaseFirstPublishBlockedHint.value||releaseFirstPublishPublishedVersion.value)return
 if(releaseReviewTarget?.projectId!==pid||releaseReviewTarget?.ontologyId!==oid){
  releaseFirstPublishError.value='当前本体已切换，请关闭后重新打开发布窗口。'
  return
 }
 const pending=payload.saveForLater===true
 // The panel operation is the single human confirmation. Re-read the scope before preparing it.
 releaseFirstPublishSubmitting.value=true
 try{
 const bridge=requireBridge()
 const revision=releaseReviewStamp.value
 await syncWorking()
 if(!releaseFirstPublishOpen.value||directPreview.value||releaseOntologyId.value!==oid||releaseProjectId.value!==pid)throw Error('当前本体已切换，请重新打开发布窗口。')
 const permission=publishPermissionError(nativeModelContext.value)
 if(permission)throw Error(permission)
 if(!pending&&!readyForDirectPublish(pid,oid))return
 if(version!==String(releasePendingCandidate.value?.version||releaseNextVersion.value||'')||!revision||workingStamp()!==revision)throw Error('工作稿或版本已变化，请重新核对。')
 if(pending){
   await bridge.createReleaseCandidate(oid,{version,description})
   await loadReleaseChainState()
   if(!releaseCandidates.value.some(c=>c.version===version))throw Error('尚未回读到待提交版本，请核对记录。')
   releaseFirstPublishOpen.value=false
   return
 }else {
 const key=JSON.stringify([pid,oid,revision,version,description])
 if(firstPublishRequest?.key!==key) firstPublishRequest={key,request_id:createUuid()}
 const receipt=await bridge.publishCurrent(oid,{version,description,request_id:firstPublishRequest.request_id})
 if(!receipt||receipt.success===false)throw Error('未取得发布回执，请核对版本。')
 await loadReleaseChainState()
 if(releaseProjectId.value!==pid||releaseOntologyId.value!==oid||releaseLatestPublishedVersion.value!==version)throw Error('未回读到目标版本，请先核对版本记录，不要重复提交。')
 firstPublishRequest=null
 }
 releaseFirstPublishPublishedVersion.value=version
 }catch(error){
  if(error?.message!=='已取消操作')releaseFirstPublishError.value=error?.message||'发布失败'
 }finally{releaseFirstPublishSubmitting.value=false}
}
async function submitReleaseWaiver(payload={}){const c=releaseSelectedCandidate.value;if(!c?.id)return;await confirmReleaseWrite('确认记录风险豁免','风险豁免会进入正式版本治理记录，请确认是否继续。',async()=>{releaseWaiverSubmitting.value=true;try{await requireBridge().createReleaseWaiver(c.id,payload);releaseWaiverOpen.value=false;await loadReleaseChainState()}catch(error){notice.value=error?.message||'风险豁免提交失败'}finally{releaseWaiverSubmitting.value=false}})}
async function loadCandidateValidation(candidateId){const cid=Number(candidateId||0);if(!cid)return;const bridge=requireBridge(),oid=releaseOntologyId.value;releaseSelectedCandidate.value=releaseCandidates.value.find(item=>Number(item.id)===cid)||{id:cid,candidate_id:cid};try{const snapshotsPayload=await bridge.listValidationSnapshots(cid);const snapshots=Array.isArray(snapshotsPayload)?snapshotsPayload:(snapshotsPayload?.snapshots||snapshotsPayload?.items||[]);const snapshot=snapshots[0]||null;releaseActiveSnapshot.value=snapshot;if(snapshot?.id){const findingsPayload=await bridge.listValidationFindings(snapshot.id,{});const findings=Array.isArray(findingsPayload)?findingsPayload:(findingsPayload?.findings||findingsPayload?.items||[]);releaseFindings.value=Array.isArray(findings)?findings:[]}else releaseFindings.value=[]}catch{releaseActiveSnapshot.value=null;releaseFindings.value=[]}
void oid
}
async function openReleaseValidatorForRow(row){if(row?.candidateId)await loadCandidateValidation(row.candidateId);releaseWaiverOpen.value=true}
async function openReleaseDiff(row=null){releaseDiffOpen.value=true;releaseDiffLoading.value=true;releaseDiffData.value={diff:null,draftGraph:workingGraph.value||{},targetGraph:{},sourceLabel:'当前草稿',targetLabel:String(row?.version||releaseLatestPublishedVersion.value||'最近已固化版本（暂无）')};const bridge=requireBridge(),oid=releaseOntologyId.value,versionId=row?.versionId||releaseVersions.value[0]?.id;const version=String(row?.version||releaseVersions.value[0]?.version||releaseLatestPublishedVersion.value||'');try{if(oid&&version){const [diff,snapshot]=await Promise.all([bridge.diffOntology(oid,{compare_version:version,...(versionId?{compare_version_id:versionId}:{})}),versionId?bridge.getVersionDetail(oid,versionId):Promise.resolve(null)]);const snap=snapshot?.snapshot||snapshot?.data?.snapshot||snapshot?.data||snapshot||{};releaseDiffData.value={diff:diff?.data||diff||null,draftGraph:workingGraph.value||{},targetGraph:snap||{},sourceLabel:'当前草稿',targetLabel:version||'已固化版本'}}}catch(error){releaseDiffData.value={diff:null,draftGraph:workingGraph.value||{},targetGraph:{},sourceLabel:'当前草稿',targetLabel:version||'最近已固化版本（暂无）'};notice.value='版本差异读取失败：'+(error?.message||String(error))}finally{releaseDiffLoading.value=false}}
async function confirmReleaseRollback(row){if(!row?.versionId)return;await confirmReleaseWrite('确认回滚到已固化版本','回滚会改写工作稿并重建映射规则版本，请确认是否继续。',async()=>{await requireBridge().rollbackOntology(releaseOntologyId.value,{target_version:row.version,target_version_id:row.versionId});await loadReleaseChainState()})}
async function handleReleaseSectionAction(action){const key=String(action?.key||'');if(key==='create-release-candidate')return openReleasePublishModal();if(key==='open-release-waiver'){if(!releaseSelectedCandidate.value&&releasePendingCandidate.value)releaseSelectedCandidate.value=releasePendingCandidate.value;return openReleaseValidatorForRow(releaseSelectedCandidate.value||releasePendingCandidate.value)}if(key==='open-release-diff')return openReleaseDiff()}
async function handleReleaseRowAction(section,action,row){const key=String(action?.key||'');if(key==='accept-identity-rebuild'&&row?.candidateId&&nativeModelContext.value.canPublish)return confirmIdentityRebuild(Number(row.candidateId));if(key==='compare-published-version'||key==='view-diff')return openReleaseDiff(row);if(key==='restore-published-version')return confirmReleaseRollback(row);if(key==='view-validation')return openReleaseValidatorForRow(row);if(key==='confirm-release-candidate'){const c=releaseCandidates.value.find(item=>Number(item.id)===Number(row?.candidateId));return confirmReleaseWrite('确认发布候选版本','确认后候选版本进入可发布状态，请确认是否继续。',async()=>{await requireBridge().confirmReleaseCandidate(c.id,{});await loadReleaseChainState()})}if(key==='publish-release-candidate'){const c=releaseCandidates.value.find(item=>Number(item.id)===Number(row?.candidateId));return confirmReleaseWrite('确认发布正式版本','发布后生成正式固化版本，请确认是否继续。',async()=>{await requireBridge().publishReleaseCandidate(c.id,{});await loadReleaseChainState()})}}
async function initializeReleaseTarget(item){if(!item?.target_id||!releasePublishedDelivery.value?.id)return;await confirmReleaseWrite('确认初始化发布目标','初始化会把发布版本投递到目标环境，请确认是否继续。',async()=>{await requireBridge().initializeDestination(releasePublishedDelivery.value.id,item.target_id,{fingerprint:item.fingerprint})})}
const manualOverallStats=computed(()=>Object.values(manualTableStats.value||{}).reduce((sum,row)=>{sum.ok+=Number(row.ok||0);sum.dr+=Number(row.dr||0);sum.un+=Number(row.un||0);sum.cf+=Number(row.cf||0);sum.ig+=Number(row.ig||0);return sum},{ok:0,dr:0,un:0,cf:0,ig:0}))
const manualUnresolvedFieldKeys=computed(()=>{const keys=[];for(const table of manualTables.value){for(const field of table.fields||[]){if(manualFieldStatus(field.key)==='un'&&!manualTargetText(field.key))keys.push(field.key)}}return keys})
function manualToggleFieldStatusFilter(status){manualFieldStatusFilter.value=manualFieldStatusFilter.value===status?'':status}
function manualToggleAttributeStatusFilter(status){manualAttributeStatusFilter.value=manualAttributeStatusFilter.value===status?'':status}
function manualVisibleFields(table){let fields=table?.fields||[];if(manualFieldStatusFilter.value)fields=fields.filter(field=>manualFieldStatus(field.key)===manualFieldStatusFilter.value);if(manualOnlyUnresolved.value){const set=new Set(manualUnresolvedFieldKeys.value);fields=fields.filter(field=>set.has(field.key))}return fields}
function manualVisibleAttributes(object){let attrs=object?.attributes||[];if(manualAttributeStatusFilter.value)attrs=attrs.filter(attr=>manualAttributeStatus(attr.key)===manualAttributeStatusFilter.value);return attrs}
const manualStructureHints=computed(()=>{manualPreviewEpoch.value;const map=new Map();for(const table of manualTables.value){const entry=manualPreviewCache.get(table.key);for(const field of table.fields||[]){let hint=null;if(entry){const samples=manualSamplesForField(entry,table,field).samples;hint=detectTextStructure(field,samples)}const name=String(field.name||'').toLowerCase(),type=String(field.type||'').toLowerCase(),textish=!type||/(char|text|string|clob|json)/.test(type);if(!hint&&textish){if(/amount|price/.test(name))hint={kind:'unit',mode:'type_cast',label:'数值文本',reason:'金额/价格以文本存储，映射到数值属性需显式类型转换'};else if(/(status|_code)$/.test(name))hint={kind:'split',mode:'enum_map',label:'枚举码',reason:'离散码值建议配置枚举映射'};else if(/(shipped_at|ship|date|time)/.test(name))hint={kind:'date',mode:'date_format',label:'日期文本',reason:'日期以文本存储，建议日期格式化'};else if(/json|payload|spec|tags|ext/.test(name)||/json/.test(type))hint={kind:'json',mode:'json_extract',label:'JSON',reason:'JSON/数组字段建议先抽取结构再映射'};else if(/profile|summary|desc/.test(name))hint={kind:'split',mode:'split',label:'可拆分',reason:'结构化文本可按分隔符拆分到多个属性'}}if(hint)map.set(field.key,hint)}}return map})
function manualStructureHintOf(fieldKey){return manualStructureHints.value.get(String(fieldKey||''))||null}
function manualShowStructureTag(fieldKey){const hint=manualStructureHintOf(fieldKey);if(!hint)return false;if(manualFieldStatus(fieldKey)!=='ok')return true;const rule=(manualRuleIndex.value.byField.get(fieldKey)||[]).find(item=>!item.removed&&item.mode!=='field_ignore');return !rule||rule.mode==='direct'||rule.mode==='type_cast'}
function manualParseQueueField(table,field){if(!table||!field)return;const hint=manualStructureHintOf(field.key);if(!hint){manualNotice.value='当前字段没有结构化解析建议。';return}selectManualTable(table.key);const rule=manualEnsureRuleForField(field.key);if(rule)manualUpdateRule(rule.id,row=>{row.mode=hint.mode;row.dirty=true;return row});manualFocusFieldKey.value=field.key;manualFocusRuleId.value=rule?.id||'';openManualInspector({kind:'field',fieldKey:field.key,attributeKey:rule?.targets?.[0]?.attrKey||'',ruleId:rule?.id||'',event:{clientX:window.innerWidth-450,clientY:170}});manualNotice.value='已按结构建议「'+hint.label+'」（'+hint.mode+'）打开处理节点（仅本地草稿）。';manualScheduleWireRefresh()}
function manualAutoMatchTable(table,mode='all'){if(!table)return;selectManualTable(table.key);const classes=manualGraph.value.classes||[],cls=manualContextObject.value||manualFocusClass.value&&classes.find(item=>item.class_name===manualFocusClass.value)||classes[0];if(!cls){manualNotice.value='当前没有可用于映射的本体对象。';return}manualFocusClass.value=cls.class_name;manualFocusMode.value='object';const rows=cloneManualRules(manualRules.value);let matched=0,pending=0;for(const field of table.fields||[]){const attr=(cls.attributes||[]).find(item=>String(item.name||item.attr_key||'').toLowerCase()===String(field.name||'').toLowerCase()||String(item.alias||'').toLowerCase()===String(field.alias||'').toLowerCase());if(!attr){if(mode==='all'){const exists=rows.some(row=>!row.removed&&row.origin==='local'&&(row.sources||[]).length===1&&row.sources[0].key===field.key&&!(row.targets||[]).length);if(!exists)rows.push({id:nextLocalRuleId(),mappingId:'',mode:'direct',sources:[{key:field.key,datasourceId:Number(table.datasourceId)||table.datasourceId,tableName:table.tableName,fieldName:field.name,fieldType:field.type||''}],targets:[],params:{},note:'整表映射待新建属性',origin:'local',dirty:true,removed:false});pending+=1}continue}const target=manualTargetFromAttribute(cls.class_name,attr);let rule=rows.find(row=>!row.removed&&(row.sources||[]).length===1&&row.sources[0].key===field.key&&(row.targets||[])[0]?.attrKey===target.attrKey);if(rule){rule.mode=(rule.mode==='field_ignore')?'direct':rule.mode;rule.dirty=true}else{rows.push({id:nextLocalRuleId(),mappingId:'',mode:'direct',sources:[{key:field.key,datasourceId:Number(table.datasourceId)||table.datasourceId,tableName:table.tableName,fieldName:field.name,fieldType:field.type||''}],targets:[target],params:{},note:'整表映射',origin:'local',dirty:true,removed:false})}matched+=1}manualRules.value=rows;manualNotice.value='已对「'+(table.tableAlias||table.tableName)+'」生成同名属性草稿 '+matched+' 条'+(pending?'；另有 '+pending+' 个字段需新建属性（正式新建阻塞）':'')+'，未写入正式表。';manualScheduleWireRefresh()}
function manualAutoMatchMenu(table,info){const key=typeof info==='string'?info:String(info?.key||'');manualAutoMatchTable(table,key==='existing'?'same':'all')}
function manualDeleteCanvasAttribute(object,attribute){if(!nativeModelContext.value.canEditStructure){manualNotice.value='当前角色没有删除本体属性的权限。';return}const row=findNativeAttributeResource(object?.class_name||object?.className,attribute?.name||attribute?.attr_key);if(!row){manualNotice.value='未在当前本体图谱中找到要删除的属性。';return}manualNotice.value='删除属性将通过平台具名操作和确认门禁执行。';void deleteNativeTarget('attr',row.id,row.key,row.label)}
const manualTablePosition=computed(()=>Math.max(0,manualTables.value.findIndex(table=>table.key===manualSelectedTableKey.value)))
const manualContextObject=computed(()=>{const graphClasses=manualGraph.value.classes||[];const focused=graphClasses.find(cls=>cls.class_name===manualFocusClass.value);if(focused)return focused;const tableKey=manualSelectedTableKey.value;const names=new Set();for(const rule of manualRules.value){if(rule.removed||!rule.sources?.some(source=>String(source.datasourceId)===String(manualSelectedTable?.value?.datasourceId)&&String(source.tableName||'').toLowerCase()===String(manualSelectedTable?.value?.tableName||'').toLowerCase()))continue;for(const target of rule.targets||[])if(target.className)names.add(target.className)}return names.size===1?graphClasses.find(cls=>cls.class_name===[...names][0])||null:null})
const manualCompositionPaths=computed(()=>{
 const plan=manualCompositionPlan.value
 if(!plan)return []
 const tables=(plan.sources||[]).map((key,index)=>manualCompositionTables.value[index]||manualTables.value.find(table=>table.key===key)).filter(Boolean)
 if(tables.length<2)return []
 const cls=manualContextObject.value||manualLineageClasses.value[0]||null
 const className=cls?.class_name||cls?.className||''
 const clsAttrs=cls?.attributes||[]
 const paths=[]
 for(const column of plan.columns||[]){
  const colName=String(column.name||column.target||'').trim();if(!colName)continue
  const attr=clsAttrs.find(item=>String(item.name||item.attr_key||'').toLowerCase()===colName.toLowerCase()||String(item.alias||'').toLowerCase()===String(column.alias||colName).toLowerCase())||null
  const attrName=String(attr?.name||attr?.attr_key||colName),attrKey=className&&attr?manualAttributeKey(className,attrName):''
  const targetLabel=(cls?.alias||cls?.class_alias||className||'未选对象')+'.'+(attr?.alias||column.alias||colName)
  ;(column.inputs||[]).forEach((fieldName,branch)=>{
   if(!fieldName)return
   const table=tables[branch];const field=(table?.fields||[]).find(item=>String(item.name||'').toLowerCase()===String(fieldName).toLowerCase())
   if(!table||!field)return
   paths.push({key:field.key,tableKey:table.key,datasourceId:table.datasourceId,tableName:table.tableName,fieldName:field.name,branch,className,attributeName:attrName,attrKey,columnName:colName,sourceLabel:field.alias||field.comment||field.name,targetLabel,editable:true})
  })
  if(column.projection?.field){const branch=(plan.sources||[]).indexOf(column.projection.table),table=tables[branch]||manualTables.value.find(item=>item.key===column.projection.table),field=(table?.fields||[]).find(item=>item.name===column.projection.field);if(table&&field)paths.push({key:field.key,tableKey:table.key,datasourceId:table.datasourceId,tableName:table.tableName,fieldName:field.name,branch,className,attributeName:attrName,attrKey,columnName:colName,sourceLabel:field.alias||field.comment||field.name,targetLabel,editable:true})}
 }
 return paths
})
const manualCompositionContext=computed(()=>{const byField=new Map(),byAttribute=new Map();for(const path of manualCompositionPaths.value){const fields=byField.get(path.key)||[];fields.push(path);byField.set(path.key,fields);if(path.attrKey){const attrs=byAttribute.get(path.attrKey)||[];attrs.push(path);byAttribute.set(path.attrKey,attrs)}}return {byField,byAttribute,paths:manualCompositionPaths.value}})
const manualContextStats=computed(()=>{const s=manualTableStats.value[manualSelectedTableKey.value]||{ok:0,dr:0,un:0,cf:0,ig:0,total:0};return {...s,total:s.total||(manualSelectedTable.value?.fields?.length||0)}})
const manualRelationAnchorMap=computed(()=>{const map=new Map();const rels=manualRelatedNodes.value;if(!rels.length)return map;const cls=manualContextObject.value;const attrs=cls?.attributes||[];const anchors=attrs.filter(attr=>attr.isKey||attr.isPrimaryKey||/^customer_id$/i.test(String(attr.name||attr.attr_key||'')));for(const attr of (anchors.length?anchors:attrs.slice(0,1)))map.set(manualAttributeKey(cls.class_name,attr.name||attr.attr_key),rels);return map})
const manualCanvasObjectAnchor=computed(()=>{const obj=manualEditableObjects.value[0];if(!obj)return {left:332,top:300};const pos=manualCanvasCardStyle('object',obj.className);const rows=(obj.attributes||[]).length;return {left:parseFloat(pos.left)||332,top:(parseFloat(pos.top)||92)+108+rows*26+70}})
const manualOperationNodes=computed(()=>{const base=manualCanvasObjectAnchor.value;return manualRules.value.filter(rule=>!rule.removed&&rule.mode&&!['direct','field_ignore','identity'].includes(String(rule.mode))).slice(0,6).map((rule,index)=>({id:rule.id,rule,index,left:base.left,top:base.top+index*72,name:({type_cast:'类型转换',compound:'多步处理',split:'拆分',merge:'合并',split_multi:'拆分',merge_multi:'合并'})[rule.mode]||String(rule.mode),note:(rule.sources||[]).map(source=>source.fieldName).join(' / ')+' → '+((rule.targets||[]).map(target=>target.className+'.'+target.attributeName).join(' / ')||'未选目标')+' · 本地草稿'}))})
const manualRelatedNodes=computed(()=>{const focus=manualFocusClass.value;if(!focus)return [];const classes=new Map((manualGraph.value.classes||[]).map(cls=>[cls.class_name,cls.class_alias||cls.class_name]));const relations=manualGraph.value.relationships||[];return relations.filter(rel=>{const from=String(rel.fromclass||rel.from_class||rel.source||'');const to=String(rel.toclass||rel.to_class||rel.target||'');return from===focus||to===focus}).slice(0,4).map((rel,index)=>{const from=String(rel.fromclass||rel.from_class||rel.source||'');const to=String(rel.toclass||rel.to_class||rel.target||'');const base=manualCanvasObjectAnchor.value,opCount=manualOperationNodes.value.length;return {id:rel.id||rel.relationship_key||index,index,left:base.left,top:base.top+opCount*72+index*64,type:'对象关系',name:(classes.get(from)||from)+' — '+(rel.label||rel.predicate_zh||rel.name||rel.predicate_en||'关联')+' → '+(classes.get(to)||to),hint:String(rel.relationship_key||rel.relation_key||'')}})})
const manualCanvasWorldStyle=computed(()=>({width:manualCanvasWorldWidth+'px',height:manualCanvasWorldHeight.value+'px',transform:'translate('+panState.x+'px,'+panState.y+'px) scale('+manualZoom.value+')'}))
function manualRowOrderScope(kind,key){return 'gewu-manual:'+manualProjectId.value+':'+manualOntologyId.value+':'+kind+':'+key}
function manualCaptureAttributeRowOrder(scope){try{const raw=localStorage.getItem(scope);if(raw){const parsed=JSON.parse(raw);if(Array.isArray(parsed))manualRowOrders.value={...manualRowOrders.value,[scope]:parsed}}}catch{}}
function manualApplyCanvasTransform(){const world=manualCanvasWorldRef.value;if(world)world.style.transform='translate('+panState.x+'px,'+panState.y+'px) scale('+manualZoom.value+')'}
function manualClampZoom(value){return Math.max(0.4,Math.min(2.5,Number(value)||1))}
function manualZoomBy(factor){manualZoom.value=manualClampZoom((Number(manualZoom.value)||1)*factor);manualApplyCanvasTransform();manualScheduleWireRefresh()}
function manualFitView(){manualZoom.value=1;panState.x=0;panState.y=0;const viewport=manualEditableCanvasRef.value;if(viewport){viewport.scrollLeft=0;viewport.scrollTop=0}manualApplyCanvasTransform();nextTick(()=>manualScheduleWireRefresh())}
function onCanvasWheel(event){if(event.target?.closest?.('.mcv-card-body'))return;event.preventDefault?.();manualZoomBy(event.deltaY<0?1.1:1/1.1)}
function onCanvasMouseDown(event){if(event.button!==0&&event.button!==1)return;if(event.target?.closest?.('.mcv-card,.mcv-tools,.mcv-legend,.mcv-zoom,.mcv-ctx,.mcv-pickbar,.mcv-selbar,.mcv-op,.mcv-related,.nav,.mcv-sidecar'))return;panState.active=true;panState.startX=event.clientX;panState.startY=event.clientY;panState.originX=panState.x;panState.originY=panState.y;if(event.button===1)event.preventDefault?.();window.addEventListener('mousemove',onCanvasMouseMove);window.addEventListener('mouseup',onCanvasMouseUp)}
function onCanvasMouseMove(event){if(!panState.active)return;panState.x=panState.originX+(event.clientX-panState.startX);panState.y=panState.originY+(event.clientY-panState.startY);manualApplyCanvasTransform()}
function onCanvasMouseUp(){if(!panState.active)return;panState.active=false;window.removeEventListener('mousemove',onCanvasMouseMove);window.removeEventListener('mouseup',onCanvasMouseUp)}
let manualCardDrag=null
function startCardDrag(cardKey,event){if(event?.button!==0)return;if(event?.target?.closest?.('button,input,textarea,select,a,.mcv-split,.mcv-icon-btn,.mcv-port,.mcv-split-main,.mcv-split-caret'))return;const id=String(cardKey||'');if(!id)return;const kind=id.startsWith('t:')?'table':'object';const base=manualCanvasCardStyle(kind,id.slice(2));manualCardDrag={id,startX:event.clientX,startY:event.clientY,originLeft:parseFloat(base.left)||0,originTop:parseFloat(base.top)||0};event.preventDefault?.();window.addEventListener('mousemove',onCardDragMove);window.addEventListener('mouseup',onCardDragEnd)}
function onCardDragMove(event){if(!manualCardDrag)return;const scale=Number(manualZoom.value)||1;const dx=(event.clientX-manualCardDrag.startX)/scale,dy=(event.clientY-manualCardDrag.startY)/scale;const left=Math.max(0,Math.round(manualCardDrag.originLeft+dx)),top=Math.max(0,Math.round(manualCardDrag.originTop+dy));manualCardPositions.value={...manualCardPositions.value,[manualCardDrag.id]:{left,top}};manualScheduleWireRefresh()}
function onCardDragEnd(){if(!manualCardDrag)return;window.removeEventListener('mousemove',onCardDragMove);window.removeEventListener('mouseup',onCardDragEnd);manualCardDrag=null}
function manualClearSelection(){manualSelectedFields.value=[];manualSelectedAttributes.value=[]}
function manualToggleSelectionMode(){manualSelectionMode.value=!manualSelectionMode.value;if(!manualSelectionMode.value)manualClearSelection()}
function manualToggleFieldSelection(key){const k=String(key||'');if(!k)return;const set=new Set(manualSelectedFields.value);set.has(k)?set.delete(k):set.add(k);manualSelectedFields.value=[...set]}
function manualToggleAttributeSelection(key){const k=String(key||'');if(!k)return;const set=new Set(manualSelectedAttributes.value);set.has(k)?set.delete(k):set.add(k);manualSelectedAttributes.value=[...set]}
function manualBulkIgnoreSelected(){const selected=new Set(manualSelectedFields.value);if(!selected.size){manualNotice.value='请先进入多选并选择字段。';return}const rows=cloneManualRules(manualRules.value);let count=0;for(const key of selected){const hit=manualFieldIndex.value.get(key);if(!hit)continue;const existing=rows.filter(row=>!row.removed&&(row.sources||[]).some(source=>source.key===key));if(existing.length){for(const row of existing){row.mode='field_ignore';row.dirty=true}count+=existing.length}else{rows.push({id:nextLocalRuleId(),mappingId:'',mode:'field_ignore',sources:[{key,datasourceId:Number(hit.table.datasourceId)||hit.table.datasourceId,tableName:hit.table.tableName,fieldName:hit.field.name,fieldType:hit.field.type||''}],targets:[],params:{},note:'多选忽略草稿',origin:'local',dirty:true,removed:false});count+=1}}manualRules.value=rows;manualNotice.value='已为 '+count+' 条映射写入本地忽略草稿（未写正式表）。';manualScheduleWireRefresh()}
function manualBulkDisconnectSelected(){const selected=new Set(manualSelectedFields.value);if(!selected.size){manualNotice.value='请先进入多选并选择字段。';return}const rows=cloneManualRules(manualRules.value);let count=0;for(const row of rows){if(row.removed||!row.sources?.some(source=>selected.has(source.key)))continue;row.removed=true;row.dirty=true;count+=1}manualRules.value=rows;manualNotice.value='已将 '+count+' 条字段映射记入本地断开草稿（未写正式表）。';manualScheduleWireRefresh()}
function manualBulkDisconnectAttributes(){const selected=new Set(manualSelectedAttributes.value);if(!selected.size){manualNotice.value='请先进入多选并选择属性。';return}const rows=cloneManualRules(manualRules.value);let count=0;for(const row of rows){if(row.removed||!row.targets?.some(target=>selected.has(target.attrKey)))continue;if((row.targets||[]).length>1){row.targets=row.targets.filter(target=>!selected.has(target.attrKey));row.dirty=true}else{row.removed=true;row.dirty=true}count+=1}manualRules.value=rows;manualNotice.value='已断开 '+count+' 个属性的本地来源草稿（未写正式表）。';manualScheduleWireRefresh()}
function manualBatchTypeCastDraft(){let keys=manualSelectedFields.value.slice();if(!keys.length){keys=manualTables.value.flatMap(table=>(table.fields||[]).filter(field=>manualFieldStatus(field.key)==='cf').map(field=>field.key))}if(!keys.length){manualNotice.value='请先进入多选选择字段，或先定位到存在冲突的表。';return}const wanted=new Set(keys);const rows=cloneManualRules(manualRules.value);let count=0;for(const row of rows){if(row.removed||!row.sources?.some(source=>wanted.has(source.key)))continue;if(!(row.targets||[]).length)continue;row.mode='type_cast';row.dirty=true;count+=1}manualRules.value=rows;manualNotice.value=count?'已将 '+count+' 条映射改为「类型转换」本地草稿（未写正式表）。':'所选字段没有可应用类型转换的目标映射，未修改。';manualScheduleWireRefresh()}
function manualToggleUnresolved(){if(!manualUnresolvedFieldKeys.value.length){manualNotice.value='当前没有待定字段。';return}manualOnlyUnresolved.value=!manualOnlyUnresolved.value;manualNotice.value=manualOnlyUnresolved.value?'已开启待定字段筛选（'+manualUnresolvedFieldKeys.value.length+' 项）。':'已退出待定字段筛选。'}
function manualToggleDoneTable(){const key=manualSelectedTableKey.value;if(!key)return;const set=new Set(manualDoneTables.value);set.has(key)?set.delete(key):set.add(key);manualDoneTables.value=[...set];manualNotice.value=set.has(key)?'已将当前表标记为完成（仅本地/草稿状态）。':'已取消当前表的完成标记。'}
function manualStartPickMode(kind='merge'){manualPickMode.value=kind==='split'?'split':'merge';manualPickRuleId.value='';manualShowTip.value=false;manualNotice.value='正在选择'+(manualPickMode.value==='merge'?'合并':'拆分')+'主规则：点击一条连线或规则后显示本地提示。'}
function manualConfirmPickMode(){if(!manualPickRuleId.value){manualNotice.value='尚未选择规则，无法确认合并/拆分主规则。';return}const label=manualPickMode.value==='split'?'拆分':'合并';const id=manualPickRuleId.value;manualPickMode.value='';manualNotice.value='已选择'+label+'主规则 '+id+'；合并/拆分选点仅在本地草稿呈现，正式映射未修改。'}
function manualCancelPickMode(){manualPickMode.value='';manualPickRuleId.value='';manualNotice.value='已取消合并/拆分选点。'}
function manualFocusFirstConflict(){const row=manualTables.value.find(table=>Number(manualTableStats.value[table.key]?.cf||0)>0);if(!row){manualNotice.value='当前没有冲突字段。';return}selectManualTable(row.key);manualMode.value='lineage';manualFocusMode.value='table';manualNotice.value='已定位到首个冲突表「'+(row.tableAlias||row.tableName)+'」；请逐字段处理本地草稿。';nextTick(()=>manualScheduleWireRefresh())}
function manualGoTable(delta){const list=manualTables.value;if(!list.length)return;const next=Math.max(0,Math.min(list.length-1,manualTablePosition.value+delta));selectManualTable(list[next].key);manualNotice.value='已切换到数据表「'+(list[next].tableAlias||list[next].tableName)+'」。'}
function manualResolveCompositionTables(tableKeys=[]){const byKey=key=>manualTables.value.find(table=>table.key===key);const list=(tableKeys||[]).map(byKey).filter(table=>table&&(table.fields||[]).length);if(list.length>=2)return list.slice(0,8);const add=table=>{if(table&&(table.fields||[]).length&&!list.some(item=>item.key===table.key))list.push(table)};if(tableKeys&&tableKeys.length){for(const key of tableKeys)add(byKey(key))}add(manualSelectedTable.value);for(const key of manualPinnedTables.value)add(byKey(key));for(const table of manualEditableTables.value)add(table);if(list.length<2){for(const table of manualTables.value){add(table);if(list.length>=2&&manualSelectedTable.value&&list.some(item=>item.key===manualSelectedTable.value.key))break}}return list.slice(0,8)}
function manualBuildCompositionPlan(kind='union',tableKeys=[]){const tables=manualResolveCompositionTables(tableKeys);if(tables.length<2){manualNotice.value='组合草稿至少需要两张有字段结构的数据表。';return null}manualCompositionTables.value=tables;const common=[];for(const field of tables[0].fields||[]){const other=(tables[1].fields||[]).find(item=>String(item.name||'').toLowerCase()===String(field.name||'').toLowerCase());if(other)common.push({name:field.name,leftName:field.name,rightName:other.name,alias:field.alias||other.alias||field.name,type:field.type||'string'})}if(kind==='union'){const columns=(common.length?common:(tables[0].fields||[]).slice(0,1).map(field=>({name:field.name,leftName:field.name,rightName:null,alias:field.alias||field.name,type:field.type||'string'}))).slice(0,12).map(column=>({name:column.name,alias:column.alias,type:column.type,target:column.name,inputs:[column.leftName,column.rightName],inputRules:tables.map(()=>null)}));return {kind:'union',sources:tables.map(table=>table.key),columns,constants:{}}}const leftFields=tables[0].fields||[],rightFields=tables[1].fields||[];let leftField=common.length?leftFields.find(field=>String(field.name||'').toLowerCase()===common[0].name.toLowerCase()):leftFields[0],rightField=common.length?rightFields.find(field=>String(field.name||'').toLowerCase()===common[0].name.toLowerCase()):rightFields[0];const leftName=String(tables[0].tableName||'').toLowerCase(),rightName=String(tables[1].tableName||'').toLowerCase();if((leftName.includes('sales_order')&&rightName.includes('channel_lookup'))||(rightName.includes('sales_order')&&leftName.includes('channel_lookup'))){leftField=leftFields.find(field=>/sales_channel_id|channel_id/i.test(field.name))||leftField;rightField=rightFields.find(field=>/channel_id|sales_channel_id/i.test(field.name))||rightField}const columns=[];tables.forEach((table,index)=>{for(const field of (table.fields||[]).slice(0,6)){columns.push({name:index===0?field.name:table.tableName+'_'+field.name,alias:field.alias||field.name,type:field.type||'string',target:field.name,projection:{table:table.key,field:field.name},inputs:tables.map((_,branch)=>branch===index?field.name:undefined),inputRules:tables.map(()=>null)})}});return {kind:'join',sources:tables.map(table=>table.key),joins:[{type:'left',leftTable:tables[0].key,leftField:leftField?.name||'',rightField:rightField?.name||'',conditions:[]}],columns}}
function manualOpenComposition(kind='union',tableKeys=[]){const plan=manualBuildCompositionPlan(kind,tableKeys);if(!plan)return;manualCompositionPlan.value=plan;manualCompositionSelection.value=manualCompositionTables.value.map(table=>table.key);manualCompositionEditorOpen.value=kind==='join';manualCompositionOpen.value=kind==='union';manualNotice.value='已生成 '+(kind==='union'?'按行合并 Union':'按字段连接 Join')+'本地草稿；预览只读，生成正式数据集需显式确认。'}
function manualRemoveComposition(){manualCompositionPlan.value=null;manualCompositionTables.value=[];manualCompositionEditorOpen.value=false;manualCompositionOpen.value=false;manualNotice.value='已移除本对象的合并草稿（未创建正式数据集）。'}
function manualSwitchCompositionKind(kind){manualOpenComposition(kind,manualCompositionTables.value.map(table=>table.key))}
const manualCompositionFieldGrid=computed(()=>{const tables=manualCompositionTables.value||[];if(!tables.length)return [];const base=tables[0]?.fields||[];return base.map(field=>({name:field.name,label:field.alias||field.name,type:field.type||'',cells:tables.map(table=>{const hit=(table.fields||[]).find(item=>String(item.name||'').toLowerCase()===String(field.name||'').toLowerCase());if(!hit)return '—';const label=hit.alias&&hit.alias!==hit.name?hit.alias+' ('+hit.name+')':hit.name;return label+' · '+(hit.type||'')})}))})
function manualCompositionApplySelection(){const keys=(manualCompositionSelection.value||[]).filter(Boolean);if(keys.length<2){manualNotice.value='请至少选择两张来源表再生成对齐网格。';return}manualOpenComposition(manualCompositionPlan.value?.kind||'union',keys)}
function manualSaveCompositionPlan(plan){manualCompositionPlan.value=JSON.parse(JSON.stringify(plan||{}));manualCompositionEditorOpen.value=false;manualCompositionOpen.value=false;manualNotice.value='组合中间表草稿已更新到本地状态（未创建正式数据集）。'}
function manualCompositionCreated(){manualNotice.value='已收到组合数据集创建回执，请核对数据来源。';manualCompositionEditorOpen.value=false;manualCompositionOpen.value=false}
function manualMergeDroppedTable(targetKey,kind='union'){const source=manualCardImport.value;if(!source||source.kind!=='table'||source.key===targetKey){manualNotice.value='请从左侧拖入另一张表到目标表卡的合并区域。';return}const pair=[String(targetKey),String(source.key)];manualPinnedTables.value=[...new Set([...manualPinnedTables.value,...pair])];manualCardImport.value=null;const plan=manualBuildCompositionPlan(kind==='join'?'join':'union',pair);if(!plan)return;manualCompositionPlan.value=plan;manualCompositionSelection.value=pair;if(kind==='join'){manualCompositionEditorOpen.value=true;manualCompositionOpen.value=false;manualNotice.value='已按原版拖入流程打开按关联字段连接编辑器（本地草稿，未创建正式数据集）。'}else{manualCompositionEditorOpen.value=false;manualCompositionOpen.value=true;manualNotice.value='已按原版拖入流程生成按行合并中间表草稿（本地画布，未创建正式数据集）。'}}
function manualJointCreated(){manualNotice.value='联合抽取组件已返回回执（仅隔离/夹具路径）。';manualJointTableKey.value=''}
function manualOpenInstanceDataset(){if(!manualTables.value.length){manualNotice.value='当前没有可用于实例数据集草稿的数据表。';return}manualInstanceDatasetOpen.value=true}

function manualAction(action){
  rightMaximized.value=false;shellLayout.rightVisible=true
  if(action==='one-click')return handleNativeTreeAction('ai-build-ontology')
  if(action==='modeling-guidance')return handleNativeTreeAction(action)
  if(action==='manual-modeling-canvas'){void openManualCanvas();return}
  if(action==='direct-mapping-modeling'){void openDirectMappingModal();return}
  notice.value='当前模型尚未绑定数据来源映射。'
 }
async function changeGraphView(mode){if(mode!=='process'){graphViewMode.value=mode;return}const projectId=Number(nativeModelContext.value.projectId||manualProjectId.value||0),ontologyId=Number(nativeModelContext.value.ontologyId||manualOntologyId.value||0);if(!projectId||!ontologyId){notice.value='当前项目或本体上下文尚未就绪，未打开业务流程视图。';return}manualProjectId.value=projectId;manualOntologyId.value=ontologyId;graphViewMode.value=mode}
async function submitChat(text,context){
 if(submittingTurn.value)return
 submittingTurn.value=true
 try{return await dispatchChat(text,context)}finally{submittingTurn.value=false}
}
async function dispatchChat(text,context){
 if(savingMode.value||modeError.value==='write'){notice.value='请先核实会话执行设置，消息尚未发送。';return}
 if(checkingResume||busy.value||loading.value||switching.value){notice.value='请稍后再发送，草稿已保留';return}
 input.value=text
 if(question.value)return resumeDecision({ask_request_id:question.value.requestId,user_input:text})
 if(id.value&&!nativeSession.value){
  notice.value='当前历史会话未连接内置格物智能体，请新建格物会话后继续。';return
 }
 // A stopped run is not a suspended ask. Re-bind a new user turn only
 // after checking both history and the active model (including id=0).
 const interrupted=recovery.value
 const resume=!!interrupted?.suggestion&&!context&&(text.trim().replace(/[。.!！]$/,'')===interrupted.suggestion.replace(/[。.!！]$/,'')||
  /^(继续|接着|重试|恢复建模|继续建模|继续上次建模|continue|resume)[。.!！]?$/i.test(text.trim()))
 if(resume){
  const key=id.value,project=nativeModelContext.value.projectId
  const currentTurn=()=>key===id.value&&project===nativeModelContext.value.projectId&&recovery.value?.suggestion&&
   interrupted.runId===recovery.value?.runId&&modelingSession.value&&input.value===text&&
   !question.value&&!busy.value&&!switching.value&&!manualOpen.value&&!directMappingOpen.value&&!directPreview.value&&document.visibilityState==='visible'
  checkingResume=true
  try{
   if(!currentTurn())throw Error('请回到原会话和本体工作稿后继续。')
   const checkedRun=await refreshHistory()
   if(checkedRun!==interrupted.runId||!currentTurn())throw Error('会话或任务已变化，未重复提交。请核对当前进度。')
   const expectedEpoch=contextEpoch+1
   await loadNativeModelContext()
   await nextTick()
   if(!currentTurn()||expectedEpoch!==contextEpoch||!editableModel())throw Error('无法确认当前可编辑本体或建模权限，未发送。')
  }catch(error){if(key===id.value)notice.value=error.message;return}
  finally{checkingResume=false}
 }
 const task=resume?{module:'ontology_modeling',source:'interrupted_modeling',last_write:'not_executed'}:context||prefill.value||{}
 if(!id.value&&!await selectPreferredAgent(nativeAgentKindForTask(task)))return
 const page=activeWorkbenchPageContext.value
 const executionContext={...buildPageExecutionContextEvidence(task.module||'ontology_modeling'),...task}
 const projectWide=task.entity_id===null&&task.entity_type===null
 const refsForTurn=projectWide?[]:[...new Set([...refs.value,...(current.value?[current.value]:[])])]
 executionContext.context_refs=(projectWide?refs.value.filter(r=>r.type==='skill'):refsForTurn).map(normalizeContextRef)
 const variables={page_context:page,execution_context:executionContext}
 const sessionKey=id.value,ctx=nativeModelContext.value,epoch=contextEpoch
 const stillCurrent=()=>ctx===nativeModelContext.value&&epoch===contextEpoch&&page.projectId===scopeId.value
 const view=directPreview.value
 // A new conversation does not start a new ontology. Always read the same
 // project/model as the tree, including for follow-ups without any keywords.
 try{
  variables.current_ontology=await currentOntologyEvidence(requireBridge(),ctx,model=>{
   if(!stillCurrent()||sessionKey!==id.value||view!==directPreview.value)throw Error('工作台已切换，请重新核对本体。')
   if(!manualOpen.value&&!view){
    nativeModelData.value=model.graph
    nativeOntologyModel.value=model
   }
  })
  if(view)variables.current_ontology.display='direct_mapping_preview'
 }catch(e){if(sessionKey===id.value)notice.value=e.message;return}
 // Send the actual per-turn projection, not the ambient platform ontology or
 // connection metadata. Refuse to carry an old project's data across navigation.
 if(resume||member.projection.data?.sourceOverview && (task.module==='ontology_modeling'||/数据来源|建模|表结构|字段映射|data source|modeling/i.test(text))){
  try{
   const state=await member.data.read('sourceOverview',{})
   if(state.status!=='ready')throw Error('未能核对本轮数据来源范围')
   const scope=state.value
   if(scope.projectId!==page.projectId||scope.projectId!==scopeId.value||scope.ontologyId!==variables.current_ontology.ontologyId)
    throw Error('数据来源和画布的项目或本体不一致，请刷新后再试。')
   variables.source_overview={projectId:scope.projectId,ontologyId:scope.ontologyId,
    sources:scope.sources.map(({sourceId,name,tableCount,tables})=>({sourceId,name,tableCount,tables:tables.slice(0,40)}))}
  }catch(error){notice.value=error.message||'未能读取本轮数据来源范围';return}
 }
 if(sessionKey!==id.value||input.value!==text||busy.value||switching.value||savingMode.value||modeError.value==='write')return
 // Bind the turn after createSession / session.set and attachment staging.
 return send(async key=>{
  if(!nativeSession.value)throw Error('未能核实当前格物会话，未发送。请刷新后再试。')
  if(typeof navigator!=='undefined'&&navigator.onLine===false)throw Error('网络已断开，请恢复连接后再发送。')
  // Only an explicit UI task needs a live browser. Keep pageSkillContext
  // for skill resolution but don't attach a view to service-only turns.
  const needsView=!resume&&/直映|铺表|清空|删.*本体|移除.*本体|删除影响|打开.*(弹窗|画布)|定位|展示画布|预览|1:1|direct[_ ]mapping|preview|clear|delete|remove/i.test(text+' '+(task.action||''))
  const binding=needsView?await presentation(key):{}
  const pageSkillContext=await requireBridge().currentPage()
  if(!pageSkillContext||!stillCurrent()||view!==directPreview.value||key!==id.value||switching.value)
   throw Error('建模页面或会话已变化，未发送。请核对当前工作台。')
  variables.live_canvas=needsView?turnCanvasEvidence(binding.presentationBinding,pageSkillContext,visibleModel(),view):
   {...canvasEvidence(false,visibleModel(),view),page_action:[]}
  if(resume&&(interrupted.runId!==recovery.value?.runId||document.visibilityState!=='visible'||input.value!==text||
    key!==sessionKey||question.value||!editableModel()))
   throw Error('建模会话或写入入口已变化，未发送。请核对工作台。')
  return {variables,pageSkillContext,...binding}
 })
}
function handleAdviceActionSelected(action){
 if(!action.prompt)return
 const task={source:'project_next_step_advice',module:action.module||'project_workbench',
  requested_capability:action.action_key||'',...(action.entry_action?{action:action.entry_action}:{}),params:action.params||{}}
 prefill.value=task
 if(!id.value)void selectPreferredAgent(nativeAgentKindForTask(task),{quiet:true})
}
function autoSend(action){
 if(!action?.prompt)return
 const key=String(action.action_key||'').trim()
 void submitChat(action.prompt,{source:'workspace_empty_action',module:action.module||'ontology_modeling',action:key,requested_capability:key,params:action.params||{}})
}
async function requestQuestionValidation(questionIds,rows=[]){
 const ids=[...new Set((Array.isArray(questionIds)?questionIds:[]).map(value=>String(value||'').trim()).filter(Boolean))]
 if(!ids.length)return false
 const oid=Number(nativeModelContext.value.ontologyId||0)
 if(!oid){notice.value='请先打开当前本体工作稿，再执行问题校验';return false}
 if(savingMode.value||modeError.value==='write'||submittingTurn.value||busy.value||loading.value||switching.value||question.value){
  notice.value='请先完成当前对话或回答待确认问题，再发起业务校验';return false
 }
 const byId=new Map((Array.isArray(rows)?rows:[]).map(row=>[String(row?.question_id||'').trim(),row]))
 const listed=ids.slice(0,50).map((id,index)=>{
  const title=String(byId.get(id)?.title||'').trim()
  return (index+1)+'. '+id+(title?'《'+title+'》':'')
 })
 const more=ids.length>listed.length?'\\n（其余 '+(ids.length-listed.length)+' 条请先用 questions 读取完整清单）':''
 const prompt='请按 ontoplato-gewu-questions 技能校验当前本体对以下已保存业务问题的可回答性：\\n'+listed.join('\\n')+more+'\\n请读取当前本体、对象属性、关系、字段映射与支撑路径，逐题形成 validation_items，并通过 question-validate 保存验证结果；不要修改本体结构。完成后汇总可回答、部分可回答、不可回答、口径不清及主要缺口。'
 // Return the actual send result. A truthy run id means the platform accepted
 // the turn; undefined/false means nothing was submitted and must not be
 // reported as success. Validation completion is observed only after the
 // saved validation results are read back.
 return await submitChat(prompt,{source:'business_question_validation',module:'ontology_modeling',action:'validate_business_questions',requested_capability:'ontoplato-gewu-questions',params:{question_ids:ids,ontology_id:oid}})
}
async function requestQuestionExtraction(){
 const oid=Number(nativeModelContext.value.ontologyId||0)
 if(!oid){notice.value='请先打开当前本体工作稿，再提取业务问题';return false}
 if(savingMode.value||modeError.value==='write'||submittingTurn.value||busy.value||loading.value||switching.value||question.value){
  notice.value='请先完成当前对话或回答待确认问题，再发起业务问题提取';return false
 }
 const prompt='请按 ontoplato-gewu-questions 技能从当前项目已授权的知识资料、数据来源和当前本体中提取可验证的业务问题，通过问题清单能力保存候选问题；不要修改本体结构，不要自动确认或发布。完成后汇总新增、跳过和仍需人工判断的条目。'
 return await submitChat(prompt,{source:'business_question_extraction',module:'ontology_modeling',action:'extract_business_questions',requested_capability:'ontoplato-gewu-questions',params:{ontology_id:oid}})
}// Each placement receives only the reactive bindings its original SFC needs.
// Do not serialize component refs, records or file inputs into panel state.
const viewPorts={
  history: { showFullRail, conversationList, archivedList, id, listLoading, moveConversation, changeSession, attachHistory, sessions, sessionRow, notice },
  sources: { workbenchChanges, openChangeTodoCenter, openTreeStructureChanges, refreshChangeTodoCenter, rightActivePanel, sourcePage, bridge, resources, fromTable, locate, handleSourceAiAction },
  graph: { graphKey, directPreview, graphRef, graph, graphTree, treeExpanded, nativeTreeSelectedKeys, graphViewMode, relationDomainFilter, graphSavedPositions, domainFrames, current, nativeLocks, nativeModelContext, nativeOntologyModel, nativeDetailNode, safeSections, selectTree, changeGraphView, handleNativeSelectNode, handleNativeSelectRelation, handleNativeOpenDetail, manualAction, openModelReport, openGraphDataPreview, openReportCoverage, handleNativeExternalSync, handleGraphSaveLayout, handleNativeOntologyRowAction, handleNativeTreeAction, handleNativeModuleAction, handleNativePublishVersion, handleNativeCreateObject, handleNativeCreateRelation, handleNativeDeleteGraphTarget, handleNativeReloadLayout, handleNativeOntologyLockSelection, handleNativeOntologyLockBatch, handleNativeOntologyLockManage, handleNativeStructureUpdated, handleNativeEditObject, handleNativeDeleteObject, handleNativeDetailAction, detailKey, selected },
  report: { reportOpen, reportData, handleModelReportAction },
  changes: { changeTodoCenterOpen, changeTodoInitialTab, workbenchChanges, changeProjectId, workbenchChangesLoading, changeTodoScopeIds, sourceTreeChangeProjection, locateSourceStructureChange, ontologyPendingPublishTodo, refreshChangeTodoCenter, handleSourceChangeDetailChanged, handleChangeCenterAiMerge, handleChangeCenterGotoPublish, sourceChangeDetailOpen, selectedSourceChange },
  checks: { governanceTodoCenterOpen, governanceCenterTab, governanceTodoState, governanceCheckPending, governanceCheckState, releaseCanPublish, releasePendingCandidateVersion, releasePendingCandidatePhase, releasePendingCandidateReady, releaseLatestPublishedVersion, governanceRates, governanceAttributeCoverage, changeGovernanceTopTab, runGovernanceCheck, handleGovernanceTodoAction, prefillGovernanceBatchAi, openReleasePublishModal, openGovernanceVersionTab },
  versions: { governanceCenterTab, releaseProjectId, releaseOntologyVersionLabel, releaseOntologyDraftStateLabel, releaseOntologyVersionHint, releaseModalTabs, governanceVersionTab, releaseGovernanceSections, releaseVersionTabBadge, releaseLoading, releaseError, releaseCanPublish, governanceTodoState, releasePendingCandidatePhase, releasePendingCandidateVersion, governanceTodoCenterOpen, openGovernanceVersionTab, loadReleaseChainState, handleReleaseSectionAction, handleReleaseRowAction, changeGovernanceTopTab, loadCandidateValidation },
  publish: { releaseFirstPublishOpen, releaseFirstPublishVersion, releaseFirstPublishSubmitting, releaseFirstPublishPreparing, releaseFirstPublishError, releaseLatestPublishedVersion, releaseFirstPublishPublishedVersion, releaseFirstPublishBlockedHint, releaseFirstPublishBlockedKind, releasePublishedDelivery, platformOntologyPublish, publishPlatformOntologyDefinition, refreshPlatformPublishPreview, confirmFirstPublish, openReleasePublishModal, goToSyncFromPublish, goToGovernanceFromFirstPublish, initializeReleaseTarget },
  waiver: { releaseWaiverOpen, releaseSelectedCandidate, releaseActiveSnapshot, releaseFindings, releaseWaiverSubmitting, submitReleaseWaiver },
  diff: { releaseDiffOpen, releaseDiffLoading, releaseDiffData },
  locks: { ontologyLockModal, nativeLockRows, ontologyLockSaving, nativeModelContext, submitNativeLock, submitNativeUnlock },
  canvas: { manualOpen, manualMountKey, canvasSession, manualHostRootStyle, syncWorking, notice, handleSelectPanel },
  wizard: { directMappingOpen, nativeModelContext, nativeReportSourceTables, workingGraph, syncWorking, openWizardCanvas, openWizardScope },
  questions: { nativeModelContext, nativeOntologyModel, notice, syncWorking, busy, requestQuestionValidation, requestQuestionExtraction },
}
connectView('workspace',rightActivePanel,handleSelectPanel,key=>shellMenuItems.value.some(item=>item.panelKey===key&&isConnected(item)))
</script>
<template>
${shell(2191,2191,'project-layout').replace('class=', 'ref="stage" :style="{height:stageHeight==null?\'100%\':stageHeight+\'px\',minHeight:0}" class=')}
${shell(2194,2206,'fusion-rail-title').replace('<h1 ', '<h1 v-show="showFullRail" ')}
${shell(2477,2531,'shell-menu-item-icon')
  .replace('item in shellMenuItems','item in shellMenuItems.filter(isConnected)')
  .replace(", 'is-disabled': projectless",'')
  .replace('class="shell-menu-item"','class="shell-menu-item" :aria-current="selectedKey === item.key ? \'page\' : undefined"')}
            <span v-if="(item.trailing || []).includes('governance') || ((item.trailing || []).includes('changes') && changeTodoCount > 0)" class="shell-menu-chips">
${shell(2550,2564,'openProjectChangeTodos')}
              <a-tooltip v-if="(item.trailing || []).includes('governance')" :title="governanceCheckPending ? $t('正在读取发布检查') : $t('本体发布检查')">
                <span>
                  <button class="shell-menu-chip shell-menu-chip--governance" type="button" @click.stop="openProjectGovernanceTodos">
                    {{ $t('发布检查') }}
                    <span v-if="governanceTodoState.loaded && governanceTodoState.blockingCount > 0" class="shell-menu-chip-badge is-danger">{{ governanceTodoState.blockingCount > 99 ? '99+' : governanceTodoState.blockingCount }}</span>
                  </button>
                </span>
              </a-tooltip>
            </span>
</div></nav>
${sdkComponentOut?'<slot name="history" :context="viewPorts.history" />':'<GewuSessionList :context="viewPorts.history" />'}
${shell(2968,2975,'shell-resizer')}
${shell(2979,2983,'shell-center')}
${head(2,12,'ai-shell')}
${head(32,42,'ai-title-primary')}
${head(56,56,'activeConversationTitle').replace(' v-else','')}
${head(72,89,'copyConversationId')}
${head(90,90,'ai-head-actions')}
<a-popover v-if="settingSession&&(confirmBeforeExecute!==null||modeError)" v-model:open="modeOpen" trigger="click" placement="bottomRight" title="当前会话 · 执行面板操作前确认">
 <template #content>
  <a-space direction="vertical" style="max-width:278px">
   <span v-if="modeError">无法核实当前会话的执行设置。</span>
   <span v-else>自动执行时，本会话后续的面板操作不再逐次询问，包括 AI 写入本体工作稿。不会自动发布、回滚或删除整个本体。</span>
   <span v-if="question">切换设置不会回答当前问题，已发起的确认仍需你选择。</span>
   <a-button v-if="modeError" size="small" @click="readSessionMode">重新读取</a-button>
   <a-button v-else size="small" :disabled="busy||switching||!!askSubmittingId" :loading="savingMode" @click="changeSessionMode">{{confirmBeforeExecute?'本会话改为自动执行':'恢复执行前确认'}}</a-button>
  </a-space>
 </template>
 <a-button size="small" :type="confirmBeforeExecute===false?'primary':'text'" :aria-expanded="modeOpen">{{modeError?'设置未核实':confirmBeforeExecute?'执行前确认':'自动执行'}}</a-button>
</a-popover>
<button v-if="id" type="button" class="panel-icon-btn" aria-label="新会话" title="新会话" @click="changeSession(null)"><PlusOutlined /></button>
${shell(3007,3020,'PanelToggleIcon')}
${head(94,97,'</header>')}
${head(187,189,'ai-chat-body')}
<ChatView :agent-state="interrupt?{interrupt,runtime_status:'waiting_user_input'}:undefined" :ask-submitting-id="askSubmittingId" :ask-error="askError" @resume="resumeDecision" @search-mention-resources="searchComposerResources" :key="id||'draft'" v-model:draft="input" :turns="turns" :sending="busy" :pending-label="runNotice||'执行中'" :history-loading="loading" :has-earlier-history="hasEarlierHistory" :loading-earlier="loadingEarlier" :earlier-history-error="earlierHistoryError" :auto-load-earlier="true" @load-earlier="loadEarlier" :conversation-id="id||''" :project-id="scopeId" :visible-count="graph.classes?.length||0" :context-refs="refs" :mention-resource-suggestions="resources" empty-variant="modeling" surface="side-panel" :surface-active="!rightMaximized" :execution-chain-enabled="false" :show-usage-stats="false" @modeling-action="manualAction" @advice-action-selected="handleAdviceActionSelected" @auto-send="autoSend" @send="submitChat" @stop="stop" @queue="notice='当前回复尚未结束，输入已保留'" :upload-items="uploads" @upload-files="!switching && addFiles($event)" @remove-upload="removeUpload" @clear-uploads="removeUpload(null)">
 <template #context>
  <div v-if="notice||(!busy&&runNotice)" role="status" class="empty-hint">{{notice||runNotice}}</div>
  <a-alert v-if="unsettledRows.length||unsettledView.error" type="warning" show-icon role="status"
    :message="unsettledRows.length?'有尚未结算的本体写入':'未结算写入清单刷新失败'">
   <template #description>
    <div v-if="unsettledView.error" role="alert">{{unsettledView.error}}</div>
    <a-space v-if="unsettledRows.length||unsettledView.error" wrap>
     <a-button size="small" :loading="unsettledView.loading" :disabled="unsettledIsBusy" @click="refreshUnsettledWrites">刷新</a-button>
    </a-space>
    <ul v-if="unsettledRows.length">
     <li v-for="row in unsettledRows" :key="row.intentId">
      <span>{{unsettledWriteSummary(row)}}</span>
      <a-space wrap>
       <a-popconfirm v-if="row.state==='unknown'&&row.canReconcile&&row.scopeValid"
        title="仅当服务端完整回读证明本批未写入时才由你本人结清；不会重放或修改本体。确认执行可信回读？"
        ok-text="由我核对并结清" cancel-text="取消" :disabled="unsettledIsReconciling(row.intentId)"
        @confirm="reconcileUnsettledWrite(row.intentId)">
        <a-button size="small" :loading="unsettledIsReconciling(row.intentId)" :disabled="unsettledIsBusy">由我核对并结清</a-button>
       </a-popconfirm>
      </a-space>
      <div v-if="row.state==='in-flight'">仍在执行；等待原请求结束并刷新，不要重复提交。</div>
      <div v-else-if="!row.scopeValid||!row.canReconcile">请人工只读核对当前本体，不要重复提交。</div>
      <div v-else>仅在你本人确认后才记录可信回读结论；不会自动重放，结清后需另行发起写入。</div>
     </li>
    </ul>
   </template>
  </a-alert>
  <div v-if="current" class="composer-suggestions"><button class="next-question-chip" type="button" title="取消引用" @click="selected=null">{{current.label}} ×</button></div>
 </template>
</ChatView>
</div></div></aside></section>
${shell(3030,3035,'shell-resizer')}
${shell(3038,3052,'WorkbenchWindowHost')}
${shell(3056,3072,'toggleRightMaximized')}
${shell(3075,3079,'shell-right-route').replace(/:key="[^"]+"/,'').replace('rightShowsRoutePanel','true')}
<div v-if="shellLayout.openPanels.includes('sync.plugin')" v-show="rightActivePanel==='sync.plugin'" class="gewu-source-panel-slot">
 <slot name="sync" :key="syncRefreshKey" />
</div>
<div class="gewu-source-panel-slot" v-if="sourceVisited" v-show="rightActivePanel==='ontology.data'">
${sdkComponentOut?'<slot name="sources" :context="viewPorts.sources" />':'<GewuSourceBrowser :context="viewPorts.sources" />'}
</div>
<div class="gewu-source-panel-slot" v-if="shellLayout.openPanels.includes('ontology.questions')" v-show="rightActivePanel==='ontology.questions'">
${sdkComponentOut?'<slot name="questions" :context="viewPorts.questions" />':'<GewuBusinessQuestions :context="viewPorts.questions" />'}
</div>
<div ref="modelPane" class="gewu-source-panel-slot" style="flex-direction:column" v-show="rightActivePanel==='ontology.model'">
 <component v-if="artifactPreviewTarget" :is="artifactPreviewComponent" :key="artifactPreviewTarget.sessionId+':'+artifactPreviewTarget.runId+':'+artifactPreviewTarget.path" :artifact="artifactPreviewTarget" :inline="true" :show-header="true" @update:artifact="artifactPreviewTarget=$event" @loaded="handleArtifactPreviewLoaded" @error="handleArtifactPreviewError" />
 <template v-else>
 <div v-if="nativeModelContext.error" role="alert">{{nativeModelContext.error}}</div>
 <a-space v-if="directPreview" wrap role="status">
  <span>直映预览 · {{directPreview.sourceName}} · 未写入本体</span>
  <a-button v-for="v in sourceViews.filter(v=>v.sourceId!==directPreview.sourceId)" :key="v.sourceId" type="link" size="small" @click="displayView(v)">{{v.sourceName}}</a-button>
  <a-button type="link" size="small" @click="returnToWorking">返回当前本体</a-button>
 </a-space>
${sdkComponentOut?'<slot name="graph" :context="viewPorts.graph" />':'<GewuOntologyGraph :context="viewPorts.graph" />'}
${sdkComponentOut?'<slot name="report" :context="viewPorts.report" />':'<GewuModelingReport :context="viewPorts.report" />'}
${sdkComponentOut?'<slot name="changes" :context="viewPorts.changes" />':'<GewuSourceChanges :context="viewPorts.changes" />'}
${sdkComponentOut?'<slot name="checks" :context="viewPorts.checks" :versions="viewPorts.versions" />':'<GewuGovernanceChecks :context="viewPorts.checks"><template #versions><GewuReleaseVersions :context="viewPorts.versions" /></template></GewuGovernanceChecks>'}
${sdkComponentOut?'<slot name="publish" :context="viewPorts.publish" />':'<GewuReleasePublish :context="viewPorts.publish" />'}
${sdkComponentOut?'<slot name="waiver" :context="viewPorts.waiver" />':'<GewuReleaseWaiver :context="viewPorts.waiver" />'}
${sdkComponentOut?'<slot name="diff" :context="viewPorts.diff" />':'<GewuVersionDiff :context="viewPorts.diff" />'}
${sdkComponentOut?'<slot name="locks" :context="viewPorts.locks" />':'<GewuOntologyLocks :context="viewPorts.locks" />'}
</template></div></div></WorkbenchWindowHost></section></div></div>
<ObjectModal v-if="showObjectModal" :open="showObjectModal" :is-editing="!!editingObject" :form-data="objectForm"
 :domains="graph.domains" :source-schema-tables="workTables" :loading="structureSaving" :can-edit="nativeModelContext.canEditStructure"
 :attribute-count="editingObject?editingObject.attributes?.length:-1" :nav-objects="objectNav" :nav-active-object-key="editingObject?.class_name||''"
 @cancel="closeObjectModal" @ok="saveWorkingObject" @validate-identity="validateWorkingIdentity" @edit-attributes="editWorkingAttributes"
 @select-object="key=>handleNativeEditObject({class_name:key?.key||key})" @create-object="handleNativeCreateObject" @add-domain="openManualDomainEditor()" />
<RelationModal v-if="showRelationModal" :open="showRelationModal" :is-editing="!!editingRelation" :persisted="!!editingRelation"
 :project-id="nativeModelContext.projectId" :ontology-id="nativeModelContext.ontologyId" :form-data="relationForm" :classes="graph.classes"
 :source-schema-tables="workTables" :mapping-definitions="nativeModelContext.mappingDefinitions" :loading="structureSaving"
 :relationship-key="editingRelation?.relationship_key||''" @cancel="closeRelationModal" @ok="saveWorkingRelation"
 @open-modeling-scope="closeRelationModal();handleSelectPanel('ontology.data')" />
<CanvasAttributeEditor ref="workingAttribute" :project-id="nativeModelContext.projectId" :ontology-id="nativeModelContext.ontologyId"
 :tables="manualTables" :definitions="nativeModelContext.mappingDefinitions||[]" @changed="syncWorking" @open-object-editor="target=>handleNativeEditObject({class_name:target.className})" />
${sdkComponentOut?'<slot name="canvas" :context="viewPorts.canvas" />':'<GewuManualCanvas :context="viewPorts.canvas" />'}
<WorkbenchSourceDataPreviewDrawer v-model:open="manualSamplesOpen" :project-id="manualProjectId" :table="manualSampleTable" :tables="manualTables" />
${sdkComponentOut?'<slot name="wizard" :context="viewPorts.wizard" />':'<GewuMappingWizard :context="viewPorts.wizard" />'}
<AModal :open="manualDomainEditorOpen" :title="manualDomainEditorMode==='edit'?'编辑业务域':'新建业务域'" :confirm-loading="manualDomainEditorSaving" ok-text="保存到本体" cancel-text="取消" @ok="saveManualDomainFromEditor" @cancel="manualDomainEditorOpen=false">
 <div class="gewu-domain-form"><label>业务域名称<AInput v-model:value="manualDomainEditorForm.name" placeholder="例如：销售域" /></label><label>业务域标识（可选）<AInput v-model:value="manualDomainEditorForm.domain_key" placeholder="例如：sales" :disabled="manualDomainEditorMode==='edit'" /></label><label>说明（可选）<AInput v-model:value="manualDomainEditorForm.description" placeholder="业务域用途说明" /></label></div>
</AModal>
</template>
${['shell','head','view','canvas','modeToolbar','detail','inspector'].map(styles).join('\n')}\n<style>${graphTabsStyle}</style><style>.gewu-domain-form{display:grid;gap:10px}.gewu-domain-form label{display:grid;gap:4px;font-size:12px;color:#475569}</style>
<style>${read('../../ui/src/styles/ai-markdown.css')}</style>
`;
const bind={name:'original-sfc-sections',enforce:'pre',resolveId(id){if(id.replaceAll('\\','/').endsWith('/ModelingWorkspace.vue'))return moduleId},load(id){if(id===moduleId)return layout.replace("import ChatComposer from '@/components/ai/ChatComposer.vue'", "import ChatView from '@/components/ai/ChatView.vue'").replace("import ChatMessage from '@/components/ai/ChatMessage.vue'", "import ProjectConversationRail from '@/components/app-shell/ProjectConversationRail.vue'")},transform(code,id){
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
 code=code.replace(':mention-resource-suggestions="resources"',':mention-resource-suggestions="composerResources" @add-context-ref="addMention" @remove-context-ref="removeMention"')
 .replace('<div v-if="current" class="composer-suggestions">',`<div v-if="historyLinks.length" class="composer-suggestions"><button v-for="r in historyLinks" :key="r.key" class="next-question-chip" type="button" title="定位历史引用" @click="locate(r)">{{r.label}}</button></div>
 <div v-if="current&&!refs.includes(current)" class="composer-suggestions">`);
 assert(code.includes('manualOpen.value=true')&&code.includes('@add-context-ref="addMention"')&&code.includes('定位历史引用'));
 return {code,map:null};
}
if(id.endsWith('/modeling-session.mjs')){
 const next=code
 .replace('}catch(e){if(version===reading', 'return run.value?.id;}catch(e){if(version===reading')
 .replace('resources,current})','resources,current,onRunProgress,preferredId})')
 .replace(/const preferredId='[^']+';/,'')
 .replace(/const row=list\.status==='ready'&&[^\n]+/,"const row=list.status==='ready'&&preferredId.value&&list.value.find(x=>x.primaryKey===preferredId.value);")
 .replace('return {input,items,notice,',`
 async function answerDecision(key,requestId,params){
  if(disposed||sending.value||id.value!==key||question.value?.requestId!==requestId)throw Error('当前问题已变化')
  const stamp=generation
  sending.value=true
  try{
   const result=await write('answer',session.value.value,params)
   if(disposed||stamp!==generation||key!==id.value)return false
   if(!result?.delivery)throw Error('平台未确认收到本次回答')
   const delivery=result.delivery
   if(delivery.status!=='completed'&&delivery.delivery!=='receipt')pending.value=delivery.runId||null
   attempt=0
   return true
  }finally{sending.value=false}
 }
 const recovery=computed(()=>interruptedModeling(run.value))
 return {recovery,dispatching:sending,sessionRun:run,sessionAgentId:computed(()=>page.value?.session?.agentId||null),answerDecision,input,items,notice,`)
 .replace('page.value=merged;', 'if(notice.value===recovery.value?.notice)notice.value="";page.value=merged;onRunProgress(response.value.latestRun);')
 // The synchronous id watcher starts the first history read. Reuse that read
 // before taking the page snapshot so the new session's actions are mounted.
 // Keep unobserved delivery IDs across A -> B -> A. Never transfer a stop
 // target, cancel a background run, or replay a message on navigation.
 .replace('watch(id,key=>{generation++;',`const unobservedRuns=new Map()
  watch(id,(key,previous)=>{
   if(previous&&pending.value)unobservedRuns.set(previous,pending.value)
   generation++;`)
 .replace('page.value=null;pending.value=null;attempt=0;', 'page.value=null;pending.value=unobservedRuns.get(key)||null;unobservedRuns.delete(key);attempt=0;')
 .replace('attempt=0;await refreshHistory();','attempt=0;void refreshHistory();')
 .replace('async function refreshHistory(){','let initialHistory;async function refreshHistory(){')
 .replace('if(key)void refreshHistory()', 'initialHistory=key?refreshHistory():undefined')
 .replace('stamp=generation;untitled=created.sessionId;',`stamp=generation;untitled=created.sessionId;
        await initialHistory;await nextTick()
        if(disposed||stamp!==generation||id.value!==created.sessionId)return
        if(!page.value||page.value.session.agentId!==row.primaryKey)throw Error('新会话未连接格物建模助手，未发送。请刷新后核对。')`)
 .replace('async function send(){','async function send(bindTurn){')
 .replace("const result=await write(reply?", "const binding=await bindTurn(key);if(disposed||stamp!==generation||key!==id.value)return;const result=await write(reply?")
 .replace('notice.value=runState.value.notice||', "notice.value=recovery.value?.notice||runState.value.notice||")
 .replace('if(sending.value||!active.value||!id.value)return;',
   "if(sending.value||!id.value)return;const runId=active.value||(question.value?.source?.session?.sessionId===id.value&&question.value.source.runId);if(!runId){notice.value='无法确认待取消的执行，请刷新会话。';return}")
 .replace("write('cancel',session.value.value,{runId:active.value})","write('cancel',session.value.value,{runId})")
 .replace('value,{message,...(reply?', 'value,{message,...binding,...(reply?')
 .replace('const at=content.lastIndexOf(marker);','const at=content.lastIndexOf(marker);const meta=content.lastIndexOf("\\n\\n【格物建模上下文】");if(meta>=0 && content.includes("当前应用已从 DataGov 读取授权范围内",meta))return {...splitFiles(at>meta?content.slice(0,meta)+content.slice(at):content.slice(0,meta)),sourceIds:historySources(content)};')
 .replace(/const chosen=current\.value, selectedRefs=[^\n]+/,`const chosen=current.value, selectedRefs=[...new Set([...mentions(text,resources.value),...(chosen?[chosen]:[])])].filter(r=>r.ref?.className?.startsWith('platform:'));`);
 assert(next.includes('unobservedRuns.set(previous,')&&next.includes('pending.value=unobservedRuns.get(key)')&&next.includes('attempt=0;void refreshHistory();')&&next.includes('runState.value.notice')&&next.includes('runNotice')&&next.includes('syncNotice.value'),'Session delivery binding changed')
 assert(!next.includes('const preferredId=')&&!next.includes('x.outputs?.kind')&&next.includes('sessionAgentId:computed'));assert(next.includes('await bindTurn(key)')&&next.includes('recovery.value?.notice')&&next.includes('return run.value?.id;')&&next.includes('answerDecision,input')&&next.includes('historySources(content)')&&next.includes('...binding,...(reply?')&&next.includes('onRunProgress(response.value.latestRun)'));return {code:`import {historySources} from '${chatContextPath}';import {interruptedModeling} from '${file('adapters/conversation-projection.mjs')}';import {mentions} from './model-editor.mjs';\n`+next,map:null};
}
if(id.endsWith('/WorkbenchRelationGraph.vue')){
 // Only the semantic workbench view needs the rail-aware fit. The manual
 // canvas keeps its own card positions, viewport and native smart layout.
 code=code.replace('<script setup>',`<script setup>
import { fitSemanticViewport, modelPosition } from '${file('adapters/semantic-viewport.mjs')}'`)
 // The panel may mount before its container has measurable dimensions.
 // Skip Cytoscape's empty grid; renderGraph owns positions and the first fit.
 .replace('cy = cytoscape({', "cy = cytoscape({\n    layout: { name: 'preset', fit: false },")
 // Cytoscape keeps the input point by reference. A filtered relayout must
 // not mutate the map used to restore All or the server readback snapshot.
 .replace('position: (props.savedPositions || {})[id] || semanticInitialPositions[id]',
   'position: props.savedPositions?.[id] ? { ...props.savedPositions[id] } : semanticInitialPositions[id]')
 .replace('watch(() => props.savedPositions, () => {',`watch(() => props.savedPositions, () => {
    if (props.relationLayoutMode === 'semantic' && props.relationDomainFilter) return`)
 .replace('let lastGraphWidth = 0','let lastGraphWidth = 0, lastGraphHeight = 0')
 .replace('lastGraphWidth = width || lastGraphWidth',`const heightChanged = props.relationLayoutMode === 'semantic' && Math.abs(bounds.height - lastGraphHeight) > 1
        lastGraphHeight = bounds.height
        lastGraphWidth = width || lastGraphWidth`)
 .replace('if (widthChanged || becameVisible)', 'if (widthChanged || heightChanged || becameVisible)')
 .replace('  animateEnteringElements(prevNodeIds, prevEdgeIds)',
   "  if (!relayout || props.relationLayoutMode !== 'semantic') animateEnteringElements(prevNodeIds, prevEdgeIds)")
 .replace('function applyLabelZoomCompensation(force = false) {',
   'function applyLabelZoomCompensation(force = false, fitZoom = 0) {')
 .replace('const zoom = Number(cy.zoom()) || 1\n  if (!force',
   'const zoom = fitZoom || Number(cy.zoom()) || 1\n  if (!force')
 .replace('  cy.fit(undefined, padding)',`  if (props.relationLayoutMode === 'semantic' &&
      withSuppressedLayoutChange(() => fitSemanticViewport(cy, applyLabelZoomCompensation, RELATION_FIT_MAX_ZOOM))) {
    relationZoom.value = cy.zoom()
    emit('zoom-change', cy.zoom())
    return cy.zoom()
  }
  cy.fit(undefined, padding)`)
 .replace('  // 展开/收起之后局部避让',`  if (props.relationLayoutMode === 'semantic' && !performedAutoLayout && hasSavedPositions && !props.relationDomainFilter) {
    fitRelationGraph(52)
  }
  // 展开/收起之后局部避让`)
 .replace('function exportRelationLayout() {','function exportRelationLayout(auto = false) {')
 .replace("emit('layout-change', exportRelationLayout())", "emit('layout-change', exportRelationLayout(true))")
 .replace("x: node.position('x'),\n      y: node.position('y'),",
   "...(auto && props.relationLayoutMode === 'semantic' ? modelPosition(node) : node.position()),")
 for(const marker of ["layout: { name: 'preset', fit: false }",'import { fitSemanticViewport','{ ...props.savedPositions[id] }','widthChanged || heightChanged','const zoom = fitZoom','fitSemanticViewport(cy,','!performedAutoLayout && hasSavedPositions','exportRelationLayout(auto = false)','exportRelationLayout(true)','? modelPosition(node)'])assert(code.includes(marker),marker)
 // bindGraphEvents runs after nextTick. Register the unmount hook in setup,
 // not in that asynchronous callback; each graph instance owns its listeners.
 code=code.replace('function bindGraphEvents() {',`
let removeModifierListeners
onBeforeUnmount(()=>removeModifierListeners?.())
function bindGraphEvents() {
  removeModifierListeners?.()`)
 .replace(/onBeforeUnmount\(\(\) => \{\s*hasPerformedInitialLayout = false\s*window.removeEventListener\('keydown', onModifierDown\)\s*window.removeEventListener\('keyup', onModifierUp\)\s*\}\)/,`removeModifierListeners = () => {
    window.removeEventListener('keydown', onModifierDown)
    window.removeEventListener('keyup', onModifierUp)
  }`)
 assert(code.includes('removeModifierListeners = () =>'))
}
if(id.endsWith('/WorkbenchResourceSidebar.vue')){
 code=code.replace('<script setup>',"<script setup>\nimport { CloudUploadOutlined } from '@ant-design/icons-vue'")
}
if(id.endsWith('/WorkbenchManualModelingWorkbench.vue')){
 code=code.replace("import api from '@/api'", "import ObjectRowPolicyField from '@/components/ontology/ObjectRowPolicyField.vue'\nimport api from '@/api'")
 code=code.replace("import api from '@/api'",`
import {inject as injectWizard} from 'vue'
const wizard=injectWizard('gewu.wizard'),ops=injectWizard('gewu.modeling.ops.v1')
const denyDeletion=async()=>{throw Error('请从本体模型树核对影响并确认删除，向导不会删除已有数据')}
const api={dataAccess:{listSources:()=>ops.listWizardSources()},ontology:{
 getManualModelingDraft:(project,data)=>ops.readWizardDraft(data.ontologyId,data.datasourceId),
 getMappingDefinitions:(project,id)=>ops.readMappings(id),
 getDirectMappingProposal:wizard.proposal,
 getDirectMappingExpectedMatch:(project,id,relationships)=>selectedDatasourceIds.value.length>1?wizard.score(relationships):ops.readExpectedMatch(id,relationships),
 validateProjectIdentityRule:(project,data)=>ops.validateCanvasIdentity(data),
 deleteClass:denyDeletion,deleteRelation:denyDeletion,deleteAttribute:denyDeletion,
 async commitDirectMapping(project,datasource,data){
  const id=props.ontologyId
  const body=JSON.parse(JSON.stringify({datasource_id:datasource,entities:data.entities,relationships:data.relationships,domains:data.domains,scope_hash:data.scopeHash}))
  const defs=JSON.stringify(stagedFieldMappings.value)
  const batches=wizard.batches(body)
  const split=batches.length>1?'按来源分 '+batches.length+' 批提交，每批单独确认，已写入的批次不会因后续取消而撤销。':''
  approvedMappings=null
  if(!body.scope_hash)throw Error('未取得范围凭据，请重新读取底稿')
  const yes=await new Promise(resolve=>Modal.confirm({title:'确认写入本体工作稿 #'+id+'？',
    content:split+'将提交 '+body.entities.length+' 个对象、'+body.relationships.length+' 条关系、'+body.domains.length+' 个业务域和 '+stagedFieldMappings.value.length+' 条字段映射。这不是隔离草稿，不会发布本体版本。',
    okText:'确认写入',cancelText:'取消',okType:'danger',onOk:()=>{resolve(true)},onCancel:()=>{resolve(false)}}))
  if(!yes)throw Error('已取消写入')
  const scope=await wizard.authorize(project,id)
  await wizard.verify(project,id,scope)
  if(defs!==JSON.stringify(stagedFieldMappings.value))throw Error('字段映射已变更，请重新确认')
  const saved=[]
  for(const batch of batches){
   try{
    if(saved.length)await wizard.authorize(project,id)
    const result=await ops.directMappingCommit(batch)
    if(result?.success!==true)throw Error(result?.message||'未收到成功回执，请重新核对工作稿')
    saved.push(result)
   }catch(error){
    if(saved.length)emit('committed')
    throw Error('来源 #'+batch.datasource_id+'：'+error.message+(saved.length?'；已提交 '+saved.length+' 批，请刷新复核后再继续。':''))
   }
  }
  approvedMappings={project,id,defs}
  return saved.at(-1)
 },
 async saveMappingDefinitions(project,id,data){
  const approval=approvedMappings
  approvedMappings=null
  if(!approval||approval.project!==project||approval.id!==id||approval.defs!==JSON.stringify(data.mapping_definitions))throw Error('映射变更尚未确认')
  await wizard.authorize(project,id)
  return ops.saveMapping(id,{mapping_definitions:JSON.parse(approval.defs)})
 }
}}
let approvedMappings=null
`).replace('selectedDatasourceIds.value = []',"selectedDatasourceIds.value = wizard.source.value ? [wizard.source.value] : []")
 code=code.replace('{{ fmCount }}','{{ stagedFieldMappings.length || fmCount }}')
  .replace('const table = fmTables.value.find(t => t.tableName === tableName)\n          if (!table) continue','const table = fmTables.value.find(t => Number(t.datasourceId) === Number(dsId) && t.tableName === tableName)\n          if (!table) throw Error("未找到来源表：" + tableName)')
  .replace('selectedDatasourceIds.value[0] || rel.datasource_id || 0','rel.datasource_id || selectedDatasourceIds.value[0] || 0')
 assert(code.includes('Number(t.datasourceId) === Number(dsId)')&&code.includes('stagedFieldMappings.length || fmCount'))
 assert(code.includes('getDirectMappingProposal:wizard.proposal')&&code.includes('wizard.source.value'))
}
if(id.endsWith('/OntologyModelTree.vue')){
 code=code.replace('<script setup>',`<script setup>\nimport ATree from 'ant-design-vue/es/tree'`)
 // Tree already emits select; avoid double selection on the default row renderer.
 code=code.replace(", onClick: () => emit('select', [nodeKey(node)])",'')
}
if(id.endsWith('/WorkbenchModelingReportPanel.vue')){
 // Keep the original report panel controls; report actions are bound to real governance reads and AI draft confirmation.
 assert(code.includes('重新生成建模报告')&&code.includes("emit('report-action', { key: 'open-governance-todo-center'"),'Confirm original report action contract')
}
if(id.endsWith('/WorkbenchFirstPublishModal.vue')){
 code=code.replace('<script setup>',"<script setup>\nimport { inject as injectRelease } from 'vue'\nconst checkRetry = injectRelease('gewu.release.checkRetry', null)")
  .replace("$emit('retry')", "$emit('retry', checkRetry ? 'run-check' : 'read')")
  .replace("{{ $t('重试') }}","{{ checkRetry ? $t('运行发布检查') : $t('重试') }}")
 assert(code.includes("const checkRetry =")&&code.includes("'run-check'")&&code.includes("checkRetry ? $t"),'First publish retry contract changed')
}
if(id.endsWith('/WorkbenchSourceChangeDetailDrawer.vue')){
 code=code.replace("import api from '@/api'","import {inject as injectChanges} from 'vue';const api={dataAccess:injectChanges('gewu.modeling.ops.v1').sourceChanges}")
 assert(!code.includes("from '@/api'"),'Source change drawer must use the scoped panel bridge')
}
if(id.endsWith('/WorkbenchGovernanceModal.vue')){
 code=code.replace('<script setup>',"<script setup>\nimport { Tabs as ATabs, TabPane as ATabPane, Badge as ABadge } from 'ant-design-vue'");
 assert(code.includes('ATabs')&&code.includes('ATabPane'),'Governance modal tabs must resolve locally');
}
if(id.endsWith('/WorkbenchProcessGraph.vue')){
 code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={ontology:{getLayout:(projectId,ontologyId,params={})=>bridge.readLayout(Number(ontologyId||0),String(params?.view_key||'process')),saveLayout:(projectId,ontologyId,data,viewKey='process')=>bridge.saveLayout(Number(ontologyId||0),data,String(viewKey||'process'))}}");
 assert(!code.includes("from '@/api'"),'process graph must not call the legacy API');
}
if(id.endsWith('/manualCanvasData.js')){
 code=code.replace("import api from '@/api'",'')
 for(const fn of ['reloadModel','loadCanvasDataset','fetchTableSamples'])code=code.replace('function '+fn+'(','function '+fn+'(api, ')
}
if(id.endsWith('/utils/browserDiagnostics.js')){code=code.replace("import { systemSettings as settings } from '@/api'","const settings={reportBrowserError:async()=>{}}");assert(!code.includes("@/api"),'browserDiagnostics api shim failed')}
if(!id.endsWith('.vue'))return {code,map:null};
if(id.endsWith('/RowUnionEditor.vue')){
 code=code.replace("import { fetchTableSamples }", "import {inject as injectSampleOps} from 'vue';const sampleOps=injectSampleOps('gewu.canvas.ops');import { fetchTableSamples }")
   .replace("await fetchTableSamples(table,", "await fetchTableSamples(sampleOps,table,")
 assert(code.includes("fetchTableSamples(sampleOps,table,"),'Union sample adapter failed')
}
if(id.endsWith('/CanvasInstanceDataset.vue')){
 const shim=`import {inject as __injectApi} from 'vue';
import __AModal from 'ant-design-vue/es/modal';
const __bridgeApi=__injectApi('gewu.modeling.ops.v1',null);
const __confirmDataset=()=>new Promise(resolve=>__AModal.confirm({title:'确认生成正式实例数据集',content:'该动作会调用正式 SQL 数据集创建接口，请确认是否继续。',okText:'确认创建',cancelText:'取消',okType:'danger',onOk(){resolve(true)},onCancel(){resolve(false)}}));
const api={dataAccess:{listInstanceExtractionVersions:(pid,ds,t)=>__bridgeApi.listInstanceExtractionVersions(ds,t),createSqlDataset:async(pid,body)=>{if(body?.preview){if(typeof __bridgeApi.previewInstanceDataset!=='function')throw Error('当前未接入实例数据集只读预览桥接');return __bridgeApi.previewInstanceDataset(body)}const ok=await __confirmDataset();if(!ok)throw Error('已取消创建实例数据集');return __bridgeApi.createSqlDataset({...body,project_id:pid})}}};`;
 code=code.replace("import api from '@/api'",shim);
 assert(!code.includes("from '@/api'"),'CanvasInstanceDataset must not call the legacy API');
}
 if(id.endsWith('/CanvasCompositionDataset.vue')){
  const shim=`import {inject as __injectApi} from 'vue';
 const __bridgeApi=__injectApi('gewu.modeling.ops.v1',null);
 const api={dataAccess:{previewCanvasCompositionDataset:(pid,body)=>__bridgeApi.previewCanvasCompositionDataset(body),createCanvasCompositionDataset:(pid,body,expected)=>__bridgeApi.createCanvasCompositionDataset(body,expected)}};`;
 code=code.replace("import api from '@/api'",shim);
 assert(!code.includes("from '@/api'"),'CanvasCompositionDataset must not call the legacy API');
}
if(id.endsWith('/CanvasJointExtraction.vue')){
 const shim=`import {inject as __injectApi} from 'vue';
import __AModal from 'ant-design-vue/es/modal';
const __bridgeApi=__injectApi('gewu.modeling.ops.v1',null);
const __confirmJointWrite=()=>new Promise(resolve=>__AModal.confirm({title:'确认启动联合抽取作业',content:'该动作会在数据来源侧启动联合抽取准备作业并保存数据集定义，请确认。',okText:'确认启动',cancelText:'取消',onOk(){resolve(true)},onCancel(){resolve(false)}}));
const api={ontology:{readModelingDraft:(pid,oid,opts={})=>__bridgeApi.readModelingDraft(Number(oid),{project_id:Number(pid),ontology_id:Number(oid),draft_key:opts.draftKey||opts.draft_key||'joint'}),saveModelingDraft:(pid,oid,opts={})=>__bridgeApi.saveModelingDraft(Number(oid),{project_id:Number(pid),ontology_id:Number(oid),draft_key:opts.draftKey||opts.draft_key||'joint',title:opts.title||'',payload:opts.payload||{},expected_revision:Number(opts.expectedRevision||0)})},dataAccess:{previewData:(sourceId,params)=>__bridgeApi.previewData(sourceId,params||{}),extractionDependencies:(pid,ds,table,offset,limit)=>__bridgeApi.extractionDependencies(ds,table,offset,limit),createSqlDataset:async(pid,body)=>{if(body?.preview){if(typeof __bridgeApi.previewInstanceDataset!=='function')throw Error('当前未接入联合抽取只读预览桥接');return __bridgeApi.previewInstanceDataset(body)}const ok=await __confirmJointWrite();if(!ok)throw Error('已取消联合抽取写入');return __bridgeApi.createSqlDataset({...body,project_id:pid})},inspectJointPreparation:(pid,body)=>__bridgeApi.jointInspect(body||{}),startJointPreparation:(pid,body)=>__bridgeApi.jointStart(body||{}),jointPreparationStatus:(pid,runId)=>__bridgeApi.jointStatus(runId),retryJointPreparation:(pid,runId)=>__bridgeApi.jointRetry(runId,{})}};`;
 code=code.replace("import api from '@/api'",shim);
 assert(!code.includes("from '@/api'"),'CanvasJointExtraction must not call the legacy API');
}
if(id.endsWith('/ontology-modeling/components/RelationModal.vue')){
 code=code.replace("import api from '@/api'","import {inject as injectRelation} from 'vue';const relationOps=injectRelation('gewu.modeling.ops.v1');const api={ontology:{previewRelationshipEdit:(pid,oid,data)=>relationOps.previewModelRelation(oid,data),getRelationValidation:(pid,oid,key,scope)=>relationOps.readModelRelationValidation(oid,key,scope)},aiQuickTasks:{suggestOntologyRelationshipName:async()=>{throw Error('当前未接入关系命名服务')}}}")
}
if(id.endsWith('/CanvasAttributeEditor.vue')||id.endsWith('/WorkbenchAttributeEditModal.vue')){
 if(id.endsWith('/CanvasAttributeEditor.vue')){
  code=code.replace("import api from '@/api'", "import api from '@/api'\nconst confirmAttribute=()=>new Promise(resolve=>Modal.confirm({title:'确认保存本体属性？',content:'此操作会修改本体工作稿。涉及字段映射时会一并保存。',okText:'确认保存',cancelText:'取消',onOk(){resolve(true)},onCancel(){resolve(false)}}))")
  const entry=code.match(/async function save\w*\([^)]*\) \{/)
  assert(entry,'Attribute editor save entry changed')
  code=code.replace(entry[0],entry[0]+'\n  if(!await confirmAttribute())return')
 }
 code=code.replace("import api from '@/api'","import {inject as __injectAttrApi} from 'vue';const __attrBridge=__injectAttrApi('gewu.modeling.ops.v1',null);const api={ontology:{createAttribute:(pid,oid,className,payload)=>__attrBridge.createAttribute(Number(oid),className,payload||{}),updateAttribute:(pid,oid,className,name,payload)=>__attrBridge.updateAttribute(Number(oid),className,name,payload||{}),saveMappingDefinitions:(pid,oid,payload)=>__attrBridge.saveMapping(Number(oid),payload||{}),fetchAttributeTypeOptions:(pid,oid,attributeId)=>__attrBridge.fetchAttributeTypeOptions(Number(oid),attributeId),mappingTransformAdvice:(pid,oid,payload)=>__attrBridge.mappingTransformAdvice(Number(oid),payload||{})}}")
 assert(!code.includes("from '@/api'"),'Attribute editor must not call the legacy API')
}
if(id.endsWith('/WorkbenchAttributeKeyedLookup.vue')){
 code=code.replace("import api from '@/api'","const api={ontology:{previewAttributeKeyedLookup:async()=>{throw new Error('按键查找试跑尚未接入当前格物草稿确认流程，未执行')},applyAttributeKeyedLookup:async()=>{throw new Error('按键查找写入尚未接入当前格物草稿确认流程，未执行')}}}")
 assert(!code.includes("from '@/api'"),'Keyed lookup must not call the legacy API')
}
if(id.endsWith('/CanvasInspector.vue')){
 code=code.replace("import api from '@/api'","import {inject as injectInspector} from 'vue';const api={ontology:{previewCompoundMapping:injectInspector('gewu.modeling.ops.v1').previewCompoundMapping}}")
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
 .replace(/const ontologyState = computed\(\(\) => \{[\s\S]*?\n\}\)/,`import {inject as injectModelState} from 'vue';const ontologyState=injectModelState('gewu.modeling.state.v1')`)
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
  .replace(/import \{ downloadProtectedFile \} from [^\n]+/,"import {inject as injectDownload,inject as injectArtifactOpen,getCurrentInstance as getMarkdownInstance} from 'vue'; const downloadProtectedFile=injectDownload('gewu.files.download'); const openArtifactLink=injectArtifactOpen('gewu.artifact.open',null); const MarkdownViewComponent=getMarkdownInstance()?.appContext.components?.MarkdownView||null")
  .replace('turns: any[]','visibleCount?: number\n  pendingLabel?: string\n  turns: any[]').replace('<AiWorkspaceEmptyState','<AiWorkspaceEmptyState :visible-count="visibleCount"')
  .replace("const input = ref('')", "const input = defineModel<string>('draft', {default:''})").replace(/\n\s*input\.value = ''/g,'')
  .replace("(e: 'removeUpload', id: string): void", "(e: 'clearUploads'): void\n  (e: 'removeUpload', id: string): void")
  .replace('<ChatComposer',`<slot name="context" />\n<ChatComposer @clear-uploads="$emit('clearUploads')"`)
  .replace(/const pendingLabel = computed\(\(\) => \(\s*props\.loading && !props\.turns\.length \? t\('正在加载会话\.\.\.'\) : t\('执行中'\)\s*\)\)/, "const pendingLabel = computed(() => (\n  props.loading && !props.turns.length ? t('正在加载会话...') : String(props.pendingLabel || '').trim() || t('执行中')\n))");
 assert(!code.includes('import ArtifactGroupCard')&&!code.includes('<ArtifactGroupCard')&&!code.includes('@/utils/protectedDownload'),'Legacy chat import found');
 assert(code.includes('props.pendingLabel'),'ChatView pending label transform changed');
 code=code.replace("function renderMarkdown(content: string) {\n  return renderWorkbenchMarkdown(content)\n}", "function renderMarkdown(content: string) {\n  return renderWorkbenchMarkdown(content)\n}\n\nfunction handleArtifactLinkClick(event: MouseEvent, item: any) {\n  const anchor = event?.target instanceof Element ? event.target.closest('a[href]') : null\n  if (!anchor || !openArtifactLink) return\n  const handled = openArtifactLink({\n    href: anchor.getAttribute('href') || '',\n    runId: item?.runId,\n    title: String(anchor.textContent || '').trim(),\n  })\n  if (handled) event.preventDefault()\n}");
 code=code.replace('                      v-html="renderMarkdown(item.content || \'\')"\n                    />', '                      @click="handleArtifactLinkClick($event, item)"\n                    >\n                      <component v-if="MarkdownViewComponent" :is="MarkdownViewComponent" :content="item.content || \'\'" :final="item.status !== \'running\'" />\n                      <div v-else v-html="renderMarkdown(item.content || \'\')" />\n                    </div>');
 code=code.replace('class="assistant-output markdown-body"', 'class="assistant-output markdown-body" @click="handleArtifactLinkClick($event, item)"').replace('<div v-html="renderMarkdown(item.content || item.summary || \'\')" />', '<component v-if="MarkdownViewComponent" :is="MarkdownViewComponent" :content="item.content || item.summary || \'\'" :final="item.status !== \'running\'" />\n                    <div v-else v-html="renderMarkdown(item.content || item.summary || \'\')" />');
 assert(code.includes('MarkdownViewComponent')&&code.includes('<component v-if="MarkdownViewComponent"')&&code.includes('handleArtifactLinkClick'),'ChatView MarkdownView transform changed');

}
 if(id.endsWith('/ChatComposer.vue')){
   code=code.replace('trigger="click"',":trigger=\"['click']\"")
     .replace('skillMenuOpen.value = true','')
     // Dropdown renders only the first overlay VNode, including comments in development builds.
     .replace(/(<template #overlay>)\s*<!-- 技能快选面板[^]*?-->\s*(?=<div class="skill-menu")/,'$1')
     .replace(/<div class="skill-menu-footer">[\s\S]*?<\/div>/,'')
     .replace('`${item.progress || 0}%`',"i18nT('上传中')")
     .replace("const skillMenuOpen = ref(false)","const {config:skillConfig}=injectComposer('gewu.composer');const skillMenuOpen = ref(false)")
     .replace("import ComposerModelChip", "import {inject as injectComposer} from 'vue'\nimport ComposerModelChip")
     .replace("$t('暂无可选技能')","(skillConfig?.error || (skillConfig?.skillError ? '无权读取技能目录' : $t('暂无可选技能')))")
 }
 if(id.endsWith('/ComposerModelChip.vue')){
   // A platform session follows its agent. The host has no per-turn model override.
   code=code.replace(/<a-button [^>]*@click="handleOpenConfig".*?<\/a-button>/,'')
     .replace('v-if="canSwitch"','v-if="candidates.length"')
     .replace('@click="handleCandidateClick(item)"',':disabled="true" :title="readonlyHint"')
     .replace(/<template v-if="!candidates.length">[\s\S]*?<button[^>]*@click="handleOpenConfig"[\s\S]*?<\/button>/,
       '</div><div class="composer-model-divider" /><div class="composer-model-readonly">{{ readonlyHint }}</div>')
     .replace(/<a-button [^>]*@click="openLlmConfig".*?<\/a-button>/,'')
     .replace(/<script setup lang="ts">[\s\S]*?<\/script>/,`<script setup lang="ts">
import {computed,ref,inject} from 'vue'
import {CheckOutlined} from '@ant-design/icons-vue'
import {filterLlmModelCandidates,shouldShowLlmCandidateSearch} from '@/utils/llmModelCandidates.js'
defineProps<{conversationId?:string}>()
const {config,refresh:loadIfNeeded}=inject<any>('gewu.composer')
const menuOpen=ref(false),candidateQuery=ref(''),canSwitch=false
// The agent form groups reasoning levels under one model. Only match a complete offered name.
const defaultName=computed(()=>{
 const {models=[],domainDefault='',defaultModel}=config.value||{}
 if(defaultModel&&models.includes(defaultModel))return defaultModel
 return [...models].sort((a,b)=>b.length-a.length).find(name=>domainDefault.includes(name))
})
const activeName=computed(()=>config.value?.selection||defaultName.value)
const candidates=computed(()=>(config.value?.models||[]).map(id=>({id,model_name:id,label:id,is_default:id===defaultName.value})))
const showCandidateSearch=computed(()=>shouldShowLlmCandidateSearch(candidates.value))
const visibleCandidates=computed(()=>filterLlmModelCandidates(candidates.value,candidateQuery.value))
const chipLabel=computed(()=>activeName.value||(!config.value?'读取模型配置…':config.value.error?'模型不可用':'未读取到默认模型'))
const chipTitle=computed(()=>config.value?.error||activeName.value||config.value?.domainDefault||chipLabel.value)
const readonlyHint=computed(()=>config.value?.loaded?chipTitle.value+' · 模型由智能体配置，本会话只读':chipTitle.value)
const isCurrent=item=>item.id===activeName.value
const profileAlias=()=>null
</script>`)
   assert(!code.includes('handleOpenConfig')&&!code.includes('@/api')&&!code.includes('handlePromote')&&!code.includes('openLlmConfig'))
 }
 if(id.endsWith('/ChatMessage.vue')){
   // Platform history here is deliberately text only; remove the unbound protected-file dependency.
   code=code.replace(/import \{ downloadProtectedFile \} from [^\n]+/,"import {inject as injectDownload} from 'vue'; const downloadProtectedFile=injectDownload('gewu.files.download')");
 }
 if(id.endsWith('/manual-canvas/ManualWorkspace.vue')){
  code=code.replace("import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'",`
import {inject as injectCanvasOps, provide as provideCanvasOps} from 'vue'
import {manualOperations,canvasChildBridge} from '${manualOpsPath}'
const hostCanvas=defineProps({session:{type:Object,required:true},bounds:Object})
const leaveCanvas=defineEmits(['leave','sources'])
const canvasBridge=injectCanvasOps('gewu.modeling.ops.v1')
const api=manualOperations(canvasBridge,hostCanvas.session)
provideCanvasOps('gewu.modeling.ops.v1',canvasChildBridge(canvasBridge,hostCanvas.session))
provideCanvasOps('gewu.canvas.ops',api)
const useRoute=()=>({params:{projectId:hostCanvas.session.projectId},query:hostCanvas.session.query})
const useRouter=()=>({push:target=>leaveCanvas(target.path?.endsWith('/data-access')?'sources':'leave')})
 `).replace("import api from '@/api'","const nativeHost=injectCanvasOps('gewu.manual.native.v1',null)\nconst __reloadNativeCanvas=()=>{void load({keepView:true})}\nonMounted(()=>window.addEventListener('gewu:manual-native-write',__reloadNativeCanvas))\nonBeforeUnmount(()=>window.removeEventListener('gewu:manual-native-write',__reloadNativeCanvas))")
    .replace("function openCreateObject(domainKey = '') {","function openCreateObject(domainKey = '') {\n  if (nativeHost?.createObject) return nativeHost.createObject(domainKey)")
    .replace('function openObjectSettingsOf(className) {','function openObjectSettingsOf(className) {\n  if (nativeHost?.editObject) return nativeHost.editObject(className)')
    .replace("function openCreateRelation(fromClass = '') {","function openCreateRelation(fromClass = '') {\n  if (nativeHost?.createRelation) return nativeHost.createRelation(fromClass)")
    .replace('function openEditRelation(target = {}) {','function openEditRelation(target = {}) {\n  if (nativeHost?.editRelation) return nativeHost.editRelation(target)')
    .replace("function openCreateDomain(objectToAssign = '') {","function openCreateDomain(objectToAssign = '') {\n  if (nativeHost?.createDomain) return nativeHost.createDomain(objectToAssign)")
    .replace('function openEditDomain(domainKey) {','function openEditDomain(domainKey) {\n  if (nativeHost?.editDomain) return nativeHost.editDomain(domainKey)')
    .replace('function openObjectSettings(cls = objectCard.value) {','function openObjectSettings(cls = objectCard.value) {\n  if (nativeHost?.editObject) return nativeHost.editObject(cls?.className || cls?.class_name || \'\')')
    .replace('  if (!objectCard.value) {\n    const alias = table.alias || table.tableName',"  if (!objectCard.value && nativeHost?.createFromTable) {\n    nativeHost.createFromTable({ tableName: table.tableName, tableKey: table.key, alias: table.alias })\n    return\n  }\n  if (!objectCard.value) {\n    const alias = table.alias || table.tableName")
    .replace("import { useDataAccessStore } from '@/stores/data-access'", "const useDataAccessStore=()=>({createDataSource:async()=>{throw Error('请在数据来源菜单接入数据来源')},deleteDataSource:async()=>{throw Error('请在数据来源菜单管理数据来源')}})")
    .replace(/onBeforeRouteLeave\(async \(\) => \{[\s\S]*?\n\}\)/,'')
    .replace('class="mcv" @keydown','class="mcv" :style="hostCanvas.bounds" @keydown')
    .replace('<strong>手动建模画布</strong>',"<strong>{{ hostCanvas.session.directPreview ? '只读建模预览' : '手动建模画布' }}</strong>")
    .replace("dataset?.projectName || (loadError", "hostCanvas.session.directPreview ? '未写入工作稿' : dataset?.projectName || (loadError")
    .replace('>已映射 {{ overallStats.ok }}',">{{ hostCanvas.session.directPreview ? '预览映射' : '已映射' }} {{ overallStats.ok }}")
    .replace('activeTableKey.value = data.tables[0]?.key', 'activeTableKey.value = data.tables.find(t=>String(t.datasourceId)===String(hostCanvas.session.directPreview?.sourceId))?.key || data.tables[0]?.key')
    .replace(':disabled="saving || loading || !!dirtyCount" @click="openSharedRemapping"', ':disabled="!!hostCanvas.session.directPreview || saving || loading || !!dirtyCount" @click="openSharedRemapping"')
    .replace(':disabled="!dirtyCount || saving"', ':disabled="!!hostCanvas.session.directPreview || !dirtyCount || saving"')
    .replace('function canChangeCanvasStructure() {', "function canChangeCanvasStructure() {\n  if(hostCanvas.session.directPreview){message.info('当前为直映预览，请返回工作稿后再修改结构');return false}")
    .replace('async function saveAll() {', "async function saveAll() {\n  if(hostCanvas.session.directPreview){message.info('当前为直映预览，未写入工作稿');return}")
    .replace('item => item.tableName.toLowerCase() === queryTable.toLowerCase()', 'item => (!route.query.source || String(item.datasourceId)===String(route.query.source)) && item.tableName.toLowerCase() === queryTable.toLowerCase()')
    .replace("title: '应用画布改动？'", "title: '确认将以下映射、属性和关系变更写入本体工作稿？'")
    .replace('await loadCanvasDataset(projectId.value','await loadCanvasDataset(api,projectId.value')
    .replace('await fetchTableSamples(table,','await fetchTableSamples(api,table,')
    .replace(/async function autoDeleteCompositionConflicts\(\)[\s\S]*?function onCompositionDatasetCreated/,'function onCompositionDatasetCreated')
    .replace('await api.ontology.saveLayout(project,ontology,{nodes:{union:reconciled.plan}},unionLayoutKey(name))','// Reconcile in memory until the user explicitly edits the plan.')
    .replace('return compositionObjectForTable(composition.value, activeTableKey.value)?.className || \'\'',"return compositionObjectForTable(composition.value, activeTableKey.value)?.className || objectCard.value?.className || ''")
    .replace('canvasPins(kind).has(key)',"isPinned(kind,key)")
    .replace('pinnedTables.has(item.table.key)',"isPinned('table',item.table.key)")
    .replace('pinnedObjects.has(object.className)',"isPinned('object',object.className)")
    .replace('function toggleCanvasCard(kind, key) {\n  if (canvasPins(kind).delete(key)) {',`
function isPinned(kind,key){return canvasPins(kind).has(key)||(kind==='table'?droppedTables:droppedObjects).has(key)}
function toggleCanvasCard(kind,key){
  if(isPinned(kind,key)){
    canvasPins(kind).delete(key)
    ;(kind==='table'?droppedTables:droppedObjects).delete(key)
    manualCardPositions.delete((kind==='table'?'t:':'o:')+key)
    if(kind==='table' && compositionPinnedTables.has(key))message.info('该表仍由合并草稿引用，取消固定不会移除草稿')
`)

    .replace('class="mcv-card-title">\n                  <strong>{{ table.tableName }}', 'class="mcv-card-title" :title="[table.tableName, table.alias].filter(Boolean).join(\' · \')">\n                  <strong>{{ table.tableName }}')
    .replace('function moveCard(event) {',`
function cancelCanvasGesture(){
  if(cardDrag?.moved)manualCardPositions.set(cardDrag.key,cardDrag.origin)
  canvasCardImport.value=null
  stopCard()
  window.removeEventListener('mousemove',onWireMove)
  window.removeEventListener('mouseup',onWireEnd)
  wire.value=null
  wireGhostPath.value=''
  dropFieldKey.value=''
  dropAttrKey.value=''
  measure()
}
function escapeGesture(event){
  if(event.key==='Escape' && (cardDrag || wire.value || canvasCardImport.value))cancelCanvasGesture()
}
onMounted(()=>{
  window.addEventListener('keydown',escapeGesture)
  window.addEventListener('blur',cancelCanvasGesture)
})
onBeforeUnmount(()=>{
  window.removeEventListener('keydown',escapeGesture)
  window.removeEventListener('blur',cancelCanvasGesture)
})
function moveCard(event) {`)
    .replace('cardDrag.moved = true',`cardDrag.moved = true
  if(key.startsWith('t:') && unionLoaded.value && !canvasCardImport.value){
    canvasCardImport.value={kind:'table',key:key.slice(2),moving:true}
  }`)
    .replace('function stopCard() {\n  cardDrag = null',`function stopCard(event) {
  const moving=canvasCardImport.value?.moving
  const zone=moving && event?.type==='mouseup' && document.elementsFromPoint(event.clientX,event.clientY).find(el=>el.matches('.mcv-merge-zones button'))
  if(zone && cardDrag){
    const target=zone.closest('[data-canvas-card]').dataset.canvasCard.slice(2)
    const table=editableTables.value.find(t=>t.key===target)
    manualCardPositions.set(cardDrag.key,cardDrag.origin)
    if(table && canDropUnion(table))dropUnion(table,zone.dataset.merge)
    measure()
  }
  if(moving)canvasCardImport.value=null
  cardDrag = null`)
    .replace('class="mcv-card is-table" :style="cardStyle(\'table\', table.key)"',`class="mcv-card is-table" :style="[cardStyle('table', table.key),canvasCardImport?.moving && canvasCardImport.key===table.key?{pointerEvents:'none',opacity:0.55}:null]"`)
    .replace('@drop.prevent.stop="dropUnion(table,\'union\')"','data-merge="union" @drop.prevent.stop="dropUnion(table,\'union\')"')
    .replace('@drop.prevent.stop="dropUnion(table,\'join\')"','data-merge="join" @drop.prevent.stop="dropUnion(table,\'join\')"')
    .replace('const point = canvasPointFromClient(event.clientX, event.clientY, world.getBoundingClientRect(), view.zoom)',`
  if(item.kind==='table' && event.target.closest('.mcv-card.is-table') && !unionLoaded.value){
    if(!objectCard.value && dataset.value.classes.length)objPickerOpen.value=true
    message.info(objectCard.value?'合并草稿尚未加载完毕，请稍后再试':'请先选择目标对象，再拖入表进行合并')
    return
  }
  const point = canvasPointFromClient(event.clientX, event.clientY, world.getBoundingClientRect(), view.zoom)`)
    .replace('can_edit: payload.can_edit !== false','can_edit: payload.can_edit === true')

  assert(code.includes('data-merge="join"')&&code.includes('zone.dataset.merge')&&code.includes('function isPinned(')&&!code.includes('autoDeleteCompositionConflicts()'),'native card/safety adaptation failed')
  {
   const attrPort='                      :data-port="`attr:${attribute.key}`"\n                      :data-attr-key="attribute.key"\n                    ></span>';
   assert(code.includes(attrPort),'reverse wire attr port anchor missing');
   code=code.replace(attrPort,'                      :data-port="`attr:${attribute.key}`"\n                      :data-attr-key="attribute.key"\n                      @mousedown.stop="startWireFromAttribute(attribute, $event)"\n                      @click.stop\n                    ></span>');
   const fieldCls="'is-focus': field.key === focusFieldKey,";
   assert(code.includes(fieldCls),'reverse wire field class anchor missing');
   code=code.replace(fieldCls,"'is-drop': dropFieldKey === field.key,\n                    'is-focus': field.key === focusFieldKey,");
   const wireRef='const wireGhostPath = ref(\'\')';
   assert(code.includes(wireRef),'reverse wire ref anchor missing');
   code=code.replace(wireRef,wireRef+"\nconst dropFieldKey = ref('')");
   const wireFnEnd='\n}\n\nfunction onWireMove(event) {';
   assert(code.includes(wireFnEnd),'reverse wire startWire anchor missing');
   code=code.replace(wireFnEnd,"\n}\n\nfunction startWireFromAttribute(attribute, event) {\n  if (event.button !== 0 || !attribute?.key) return\n  event.preventDefault()\n  event.stopPropagation()\n  closeInspector()\n  const port = event.currentTarget.getBoundingClientRect()\n  const world = worldRef.value.getBoundingClientRect()\n  const x = (port.left + port.width / 2 - world.left) / view.zoom\n  const y = (port.top + port.height / 2 - world.top) / view.zoom\n  wire.value = { x, y, attrKey: attribute.key, attribute, direction: 'attr', startX: event.clientX, startY: event.clientY, moved: false }\n  window.addEventListener('mousemove', onWireMove)\n  window.addEventListener('mouseup', onWireEnd)\n}\n\nfunction onWireMove(event) {");
   const moveAnchor='  wireGhostPath.value = curve(current.x, current.y, x2, y2)\n';
   assert(code.includes(moveAnchor),'reverse wire onWireMove anchor missing');
   code=code.replace(moveAnchor,moveAnchor+"  if (current.direction === 'attr') {\n    const frow = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-field-key]')\n    dropFieldKey.value = frow ? (frow.getAttribute('data-field-key') || '') : ''\n    dropAttrKey.value = ''\n    return\n  }\n");
   const endAnchor='  if (!current?.moved) return\n  if (unionSaving.value';
   assert(code.includes(endAnchor),'reverse wire onWireEnd anchor missing');
   code=code.replace(endAnchor,"  dropFieldKey.value = ''\n  if (!current?.moved) return\n  if (current.direction === 'attr') {\n    const frow = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-field-key]')\n    const fieldKey = frow ? (frow.getAttribute('data-field-key') || '') : ''\n    if (!unionSaving.value && fieldKey && current.attrKey) mapFieldToAttribute(fieldKey, current.attrKey)\n    return\n  }\n"+endAnchor.slice(endAnchor.indexOf("  if (unionSaving")));
  }
  assert(code.includes('nativeHost?.createObject')&&code.includes('nativeHost?.editRelation')&&code.includes('nativeHost.createFromTable'),'manual canvas native editor delegation failed');
  assert(!code.includes("from '@/api'")&&!code.includes("from 'vue-router'")&&!code.includes("@/stores/data-access"),'original ManualCanvasPage host shim failed');
 }
 if(id.endsWith('.vue')&&code.includes("import api from '@/api'")){
  code=code.replace("import api from '@/api'","const api=new Proxy({}, {get:(_,ns)=>new Proxy({}, {get:(_,fn)=>async()=>{throw new Error('当前未开放 '+String(ns)+'.'+String(fn)+' 接口，未写入正式数据')}})});");
 }
 const imports=[];
 if(code.includes('$t('))imports.push("import {t as $t} from '@/i18n'");
 const antMap={
  'a-button':['AButton',"import AButton from 'ant-design-vue/es/button'"],
  'a-button-group':['AButtonGroup',"import {ButtonGroup as AButtonGroup} from 'ant-design-vue/es/button'"],
  'a-tooltip':['ATooltip',"import ATooltip from 'ant-design-vue/es/tooltip'"],
  'a-dropdown':['ADropdown',"import ADropdown from 'ant-design-vue/es/dropdown'"],
  'a-menu':['AMenu',"import AMenu from 'ant-design-vue/es/menu'"],
  'a-menu-item':['AMenuItem',"import {MenuItem as AMenuItem} from 'ant-design-vue/es/menu'"],
  'a-menu-divider':['AMenuDivider',"import {MenuDivider as AMenuDivider} from 'ant-design-vue/es/menu'"],
  'a-menu-item-group':['AMenuItemGroup',"import {MenuItemGroup as AMenuItemGroup} from 'ant-design-vue/es/menu'"],
  'a-input':['AInput',"import AInput from 'ant-design-vue/es/input'"],
  'a-input-search':['AInputSearch',"import {InputSearch as AInputSearch} from 'ant-design-vue/es/input'"],
  'a-input-password':['AInputPassword',"import {InputPassword as AInputPassword} from 'ant-design-vue/es/input'"],
  'a-textarea':['ATextarea',"import {Textarea as ATextarea} from 'ant-design-vue/es/input'"],
  'a-input-number':['AInputNumber',"import AInputNumber from 'ant-design-vue/es/input-number'"],
  'a-select':['ASelect',"import ASelect from 'ant-design-vue/es/select'"],
  'a-select-option':['ASelectOption',"import {SelectOption as ASelectOption} from 'ant-design-vue/es/select'"],
  'a-pagination':['APagination',"import APagination from 'ant-design-vue/es/pagination'"],
  'a-modal':['AModal',"import AModal from 'ant-design-vue/es/modal'"],
  'a-tag':['ATag',"import ATag from 'ant-design-vue/es/tag'"],
  'a-popover':['APopover',"import APopover from 'ant-design-vue/es/popover'"],
  'a-popconfirm':['APopconfirm',"import APopconfirm from 'ant-design-vue/es/popconfirm'"],
  'a-drawer':['ADrawer',"import ADrawer from 'ant-design-vue/es/drawer'"],
  'a-checkbox':['ACheckbox',"import ACheckbox from 'ant-design-vue/es/checkbox'"],
  'a-checkbox-group':['ACheckboxGroup',"import {CheckboxGroup as ACheckboxGroup} from 'ant-design-vue/es/checkbox'"],
  'a-table':['ATable',"import ATable from 'ant-design-vue/es/table'"],
  'a-table-column':['ATableColumn',"import {TableColumn as ATableColumn} from 'ant-design-vue/es/table'"],
  'a-alert':['AAlert',"import AAlert from 'ant-design-vue/es/alert'"],
  'a-segmented':['ASegmented',"import ASegmented from 'ant-design-vue/es/segmented'"],
  'a-form':['AForm',"import AForm from 'ant-design-vue/es/form'"],
  'a-form-item':['AFormItem',"import {FormItem as AFormItem} from 'ant-design-vue/es/form'"],
  'a-radio':['ARadio',"import ARadio from 'ant-design-vue/es/radio'"],
  'a-radio-group':['ARadioGroup',"import {RadioGroup as ARadioGroup} from 'ant-design-vue/es/radio'"],
  'a-radio-button':['ARadioButton',"import {RadioButton as ARadioButton} from 'ant-design-vue/es/radio'"],
  'a-space':['ASpace',"import ASpace from 'ant-design-vue/es/space'"],
  'a-switch':['ASwitch',"import ASwitch from 'ant-design-vue/es/switch'"],
  'a-spin':['ASpin',"import ASpin from 'ant-design-vue/es/spin'"],
  'a-empty':['AEmpty',"import AEmpty from 'ant-design-vue/es/empty'"],
  'a-divider':['ADivider',"import ADivider from 'ant-design-vue/es/divider'"],
  'a-progress':['AProgress',"import AProgress from 'ant-design-vue/es/progress'"],
  'a-slider':['ASlider',"import ASlider from 'ant-design-vue/es/slider'"],
  'a-steps':['ASteps',"import ASteps from 'ant-design-vue/es/steps'"],
  'a-step':['AStep',"import {Step as AStep} from 'ant-design-vue/es/steps'"],
  'a-upload':['AUpload',"import AUpload from 'ant-design-vue/es/upload'"],
  'a-upload-dragger':['AUploadDragger',"import {UploadDragger as AUploadDragger} from 'ant-design-vue/es/upload'"],
  'a-row':['ARow',"import {Row as ARow} from 'ant-design-vue/es/grid'"],
  'a-col':['ACol',"import {Col as ACol} from 'ant-design-vue/es/grid'"],
  'a-collapse':['ACollapse',"import ACollapse from 'ant-design-vue/es/collapse'"],
  'a-collapse-panel':['ACollapsePanel',"import {CollapsePanel as ACollapsePanel} from 'ant-design-vue/es/collapse'"],
  'a-descriptions':['ADescriptions',"import ADescriptions from 'ant-design-vue/es/descriptions'"],
  'a-descriptions-item':['ADescriptionsItem',"import {DescriptionsItem as ADescriptionsItem} from 'ant-design-vue/es/descriptions'"],
  'a-tabs':['ATabs',"import ATabs from 'ant-design-vue/es/tabs'"],
  'a-tab-pane':['ATabPane',"import {TabPane as ATabPane} from 'ant-design-vue/es/tabs'"],
  'a-badge':['ABadge',"import ABadge from 'ant-design-vue/es/badge'"],
  'a-card':['ACard',"import ACard from 'ant-design-vue/es/card'"],
  'a-auto-complete':['AAutoComplete',"import AAutoComplete from 'ant-design-vue/es/auto-complete'"],
  'a-cascader':['ACascader',"import ACascader from 'ant-design-vue/es/cascader'"],
  'a-config-provider':['AConfigProvider',"import AConfigProvider from 'ant-design-vue/es/config-provider'"],
  'a-date-picker':['ADatePicker',"import ADatePicker from 'ant-design-vue/es/date-picker'"],
  'a-range-picker':['ARangePicker',"import {RangePicker as ARangePicker} from 'ant-design-vue/es/date-picker'"],
  'a-time-picker':['ATimePicker',"import ATimePicker from 'ant-design-vue/es/time-picker'"],
  'a-result':['AResult',"import AResult from 'ant-design-vue/es/result'"],
  'a-skeleton':['ASkeleton',"import ASkeleton from 'ant-design-vue/es/skeleton'"],
  'a-timeline':['ATimeline',"import ATimeline from 'ant-design-vue/es/timeline'"],
  'a-timeline-item':['ATimelineItem',"import {TimelineItem as ATimelineItem} from 'ant-design-vue/es/timeline'"],
  'a-tree':['ATree',"import ATree from 'ant-design-vue/es/tree'"],
  'a-tree-select':['ATreeSelect',"import ATreeSelect from 'ant-design-vue/es/tree-select'"]
 };
 const scriptEnd=code.indexOf('</script>');const scriptHead=scriptEnd>0?code.slice(0,scriptEnd):code;
 for(const [tag,pair] of Object.entries(antMap)){if(!new RegExp('<'+tag+'(?=[\\s>/])').test(code))continue;if(new RegExp('\\b'+pair[0]+'\\b').test(scriptHead))continue;imports.push(pair[1])}
 code=code.replace(/<script setup[^>]*>/,s=>s+'\n'+imports.join('\n')+'\n')
 if(id.endsWith('/manual-canvas/ManualWorkspace.vue'))code=sections.split(code)
 return {code,map:null};
}};
// For SFCs outside Vite's virtual root, the style loader can parse the original
// file again without the adapter's imports. Use the id on the compiled SFC request.
const scopeIds=new Map();
const vuePlugin=vue({features:{componentIdGenerator:filename=>createHash('sha256').update(filename.replaceAll('\\','/')).digest('hex').slice(0,8)}});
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
import WorkbenchSqlDatasetModal from '@/views/project-workbench/WorkbenchSqlDatasetModal.vue'
import {buildDatasourceResourceActions,datasourceActionTooltip} from '@/views/project-workbench/datasourceActionRegistry'
import {buildSourceFieldKey} from '@/views/project-workbench/workbenchUtils.js'
import {t as $t} from '@/i18n'
import {RightOutlined,DatabaseOutlined,TableOutlined,FileTextOutlined} from '@ant-design/icons-vue'
import GovernanceResourceSearch from '@/views/project-workbench/components/GovernanceResourceSearch.vue'
import AButton from 'ant-design-vue/es/button'
import { message as antMessage } from 'ant-design-vue'
import AModal from 'ant-design-vue/es/modal'
import {parsePg,pgConnection} from './postgres-form.mjs'
import {projectSourceTreeChanges} from '@/views/project-workbench/sourceTreeChanges.js'
import {buildDatasourceDeletionImpactLines,DATASOURCE_DELETE_IMPACTS,confirmDatasourceDelete,formatImpactBytes} from '@/utils/ontologyDeleteConfirm.js'
const props=defineProps(['member','bridge','resources','active','changes'])
const emit=defineEmits(['model','locate','action','records','structure','reload-changes'])
const activeRailTab='data'
const pending=ref(false),status=ref(''),sources=ref([]),selectedKey=ref(''),expandedKeys=ref([]),connectors=ref([]),fileUploadInput=ref(null)
const previewOpen=ref(false),previewTable=ref(null),modalOpen=ref(false),modalMode=ref('create'),sqlDatasetOpen=ref(false)
const previewTableIndex=ref(-1),sourceChangeFocus=ref(null)
const datasourceProjectId=ref(0)
const sourceTableSelectionKeys=ref([])
const datasourceDeletePending=ref(false)
const modelingScopePayload=ref({revision:0,scope_hash:'',items:[],can_edit:false,inline_preview:false,loaded:false})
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
 return {key,title:tableName,tableName,tableRef:table?.table_ref||table?.tableRef||'',tableAlias:table?.table_comment||table?.comment||'',tableComment:table?.table_comment||table?.comment||'',schemaName:table?.schema_name||table?.schemaName||source.config?.schema||'',nodeType:'table',tableSchemaId:tableId,datasourceId:Number(source.id),datasourceName:source.name||'',datasourceType:source.type||source.datasource_type||source.datasourceType||'未知类型',rowCount:table?.row_count??null,rowCountLabel:table?.row_count==null?'':String(table.row_count)+' 行',fields,children:fields,raw:table,relations,modelingScope:{},mappingTargets:[],mappingSummary:'',structureChange:null,primaryKeyName:fields.find(field=>field.primaryKey)?.name||''}
}
function normalizeSource(source){
 const tables=(source?.tables||[]).map((table,index)=>normalizeTable(table,source,index)).filter(Boolean)
 const node={...source,datasourceId:Number(source.id),id:String(source.id),key:'source:'+source.id,title:source.name||('数据来源 '+source.id),type:source.type||source.datasource_type||source.datasourceType||'未知类型',subtitle:source.type||source.datasource_type||source.datasourceType||'未知类型',datasourceType:source.type||source.datasource_type||source.datasourceType||'未知类型',nodeType:'datasource',verified:true,children:tables,rawSource:source,modelingScope:{},structureChange:null}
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
function getTreeNodeMetaText(node){if(getTreeNodeType(node)==='datasource')return '数据来源 · '+(node?.children?.length||0)+' 张表';if(getTreeNodeType(node)==='source-table')return (node?.children?.length||0)+' 个字段';return fieldTooltip(node)}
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
  const id=Number(node.rawSource?.id??node.datasourceId??node.id)
  const current=sources.value.find(source=>Number(source.rawSource?.id??source.id)===id)
  if(!Number.isSafeInteger(id)||id<=0||!current){antMessage.error('数据来源已不在当前目录中，请刷新后重试');return}
  void openDatasourceDeleteConfirm([current],false)
  return
 }
 if(action==='direct_mapping_quick_modeling'){emit('model',{source:node.datasourceId||node.id});return}
 if(action==='batch_delete_datasource'){status.value='批量删除需要先勾选数据来源并二次确认；当前未执行删除';message.info(status.value);return}
 if(['semantic_recognition','extract_knowledge'].includes(action)){emit('action',{key:action,sourceNode:node,sourceId:node.id});return}
 if(action==='assess_quality'){void showQualitySummary();return}
 void runSourceAction(action,node)
}
function handleSidebarBatchDelete({tab,keys}={}){
 if(tab!=='data'){antMessage.warning('当前只支持批量删除数据来源');return}
 const selectedKeys=[...new Set((Array.isArray(keys)?keys:[]).map(key=>String(key||'').trim()).filter(Boolean))]
 if(!selectedKeys.length){antMessage.warning('请先勾选要删除的数据来源');return}
 const byKey=new Map(sources.value.map(source=>[String(source.key),source]))
 const selected=selectedKeys.map(key=>byKey.get(key))
 if(selected.some(source=>!source)){antMessage.error('部分所选数据来源已不在当前目录中，请刷新后重试');return}
 void openDatasourceDeleteConfirm(selected,true)
}
async function openDatasourceDeleteConfirm(selected,batch=false){
 const items=Array.isArray(selected)?selected:[]
 const ids=items.map(source=>Number(source.rawSource?.id??source.id))
 if(!ids.length||ids.some(id=>!Number.isSafeInteger(id)||id<=0)||new Set(ids).size!==ids.length){antMessage.error('无法核实全部数据来源编号，未执行删除');return}
 if(datasourceDeletePending.value){antMessage.info('数据来源删除正在处理，请勿重复提交');return}
 const names=items.map(source=>String(source.name||source.title||('数据源 '+source.id)).trim())
 let impact=null
 try{const response=await props.bridge.getDatasourceDeletionImpact(ids);impact=response?.data||response||null}
 catch(error){console.warn('Failed to load datasource deletion impact:',error);antMessage.error('无法读取数据源删除影响面，未执行删除；请刷新后重试');return}
 const impactedIds=new Set((Array.isArray(impact?.datasources)?impact.datasources:[]).map(source=>Number(source?.id)).filter(id=>Number.isSafeInteger(id)&&id>0))
 const missingIds=Array.isArray(impact?.missing_datasource_ids)?impact.missing_datasource_ids.map(Number):[]
 if(missingIds.length||!Array.isArray(impact?.datasources)||ids.some(id=>!impactedIds.has(id))||impactedIds.size!==ids.length){
  antMessage.error('删除影响面未能核实全部所选数据源，未执行删除；请刷新目录后重试');return
 }
 if(!/^[a-f0-9]{64}$/.test(String(impact?.impact_fingerprint||''))){
  antMessage.error('删除影响指纹无法核实，未执行删除；请刷新目录后重试');return
 }
 const fileCount=Number(impact?.counts?.uploaded_files||0)
 const subject=batch?'选中的 '+ids.length+' 个数据源':'数据来源「'+(names[0]||('数据源 '+ids[0]))+'」'
 confirmDatasourceDelete({
  subject,
  impacts:[...buildDatasourceDeletionImpactLines(impact),...DATASOURCE_DELETE_IMPACTS],
  purgeFilesOption:fileCount?{count:fileCount,sizeText:formatImpactBytes(impact?.total_file_size),defaultChecked:true}:null,
  async onOk({purgeFiles}){
   if(datasourceDeletePending.value)return
   datasourceDeletePending.value=true
   let writeAttempted=false
   try{
    const latestResponse=await props.bridge.getDatasourceDeletionImpact(ids,purgeFiles)
    const latest=latestResponse?.data||latestResponse||null
    if(latest?.impact_fingerprint!==impact.impact_fingerprint||!/^[a-f0-9]{64}$/.test(String(latest?.deletion_fingerprint||'')))
     throw Error('数据源删除影响范围、项目或所选原件选项无法核实，请重新读取并确认；未执行删除')
    const deletionFingerprint=latest.deletion_fingerprint
    writeAttempted=true
    await props.bridge.deleteDatasources({op:'delete',datasource_ids:ids,purge_files:purgeFiles,user_confirmed:true,...(deletionFingerprint?{deletion_fingerprint:deletionFingerprint}:{})})
    await refresh()
    if(String(status.value||'').startsWith('无法读取数据来源：'))
     throw Error('删除请求已提交，但目录回读失败；请先手动刷新核对，不要重复删除')
    const remaining=ids.filter(id=>sources.value.some(source=>Number(source.rawSource?.id??source.id)===id))
    if(remaining.length)throw Error('删除请求已提交，但回读后仍有 '+remaining.length+' 个数据源；请先手动刷新核对，不要重复删除')
    status.value=purgeFiles===false
     ?'已核实删除 '+ids.length+' 个数据源（上传原件已保留在资料库）'
     :'已核实删除 '+ids.length+' 个数据源'
    antMessage.success(status.value)
   }catch(error){
    const text=String(error?.message||error||'数据源删除失败')
    if(text==='已取消操作')antMessage.info('已取消删除，未执行删除')
    else if(writeAttempted){
     antMessage.error(text.includes('不要重复删除')?text:text+'；请求已提交或状态不确定，请先手动刷新核对，不要重复删除')
     return
    }else if(text.includes('影响范围已变化')){antMessage.error(text);return}
    else antMessage.error(text)
    throw error
   }finally{datasourceDeletePending.value=false}
  }
 })
}
async function runSourceAction(action,node){pending.value=true;status.value='';try{await props.bridge.sourceAction(action,node.rawSource||node);status.value='操作完成，目录已刷新';await refresh(node.key)}catch(error){status.value=(error?.message||String(error));message.error(status.value)}finally{pending.value=false}}
function handleTableAction(action,node){if(action==='preview-data'){openPreview(node);return}if(action==='map-to-ontology'||action==='quick-map-source-table'){
 const table=node.tableName||node.table_name,source=node.datasourceId||node.datasource_id
 if(!table||!source){message.warning('请从数据来源目录选择具体的表。');return}
 emit('model',{table,source});return}status.value='该表操作已转交数据来源模块'}
function openPreview(node){const table=selectedTableFromAny(node);if(!table)return;selectedKey.value=table.key;previewTable.value=table;previewTableIndex.value=Math.max(0,sourceSchemaTables.value.findIndex(item=>item.key===table.key));previewOpen.value=true}
function closePreview(){previewOpen.value=false}
async function handleSqlDatasetSaved(){status.value='只读 SQL 数据集已保存，正在刷新目录';await refresh()}
function handleGraphSelectTable(table){handleTreeTitleClick(table)}
function handleGraphSelectField(payload){const field=payload?.field||payload;const table=payload?.table||sourceSchemaTables.value.find(item=>(item.fields||[]).some(x=>x.name===field?.name));if(field&&table){const node=(table.fields||[]).find(item=>item.name===field.name)||field;handleTreeTitleClick(node)}}
function handleGraphEvent(event,node){if(event==='preview')openPreview(node);else if(event==='quick-map')handleTableAction('map-to-ontology',node);else if(event==='detail')handleTreeTitleClick(node);else if(event==='edit')status.value='编辑表信息暂沿用原数据来源工作台入口';else if(event==='remove')handleTableAction('remove-table',node)}
function sourceTableKeysForGraph(){return sourceSchemaTables.value.map(table=>table.key)}
async function refresh(keepKey=''){
 pending.value=true;status.value=''
 try{
  const payload=await props.bridge.readDataSources();datasourceProjectId.value=Number(payload?.projectId||payload?.data?.projectId||0);connectors.value=await props.bridge.readConnectors().catch(()=>[]);const list=payload?.sources||payload?.data?.sources||[];modelingScopePayload.value=(()=>{const scope=payload?.modelingScope||{};return {...scope,loaded:scope.loaded===true,can_edit:scope.loaded===true&&scope.can_edit===true,inline_preview:scope.loaded===true&&scope.inline_preview===true}})();sources.value=applyModelingScope(list.map(normalizeSource),modelingScopePayload.value)
  const wanted=keepKey||selectedKey.value||'';const next=sources.value.flatMap(source=>[source,...(source.children||[])])
  const found=next.find(node=>node.key===wanted)||sourceSchemaTables.value[0]||sources.value[0]||null
  selectedKey.value=found?.key||''
  const expand=new Set(expandedKeys.value);for(const source of sources.value){expand.add(source.key)};if(found?.tableName){expand.add('source:'+found.datasourceId);expand.add(found.key)};expandedKeys.value=[...expand]
  if(found?.tableName)previewTable.value=found
  emit('reload-changes')
 }catch(error){status.value='无法读取数据来源：'+(error?.message||String(error));message.error(status.value)}finally{pending.value=false}
}
function openCreate(){modalMode.value='create';selectedKey.value='';modalOpen.value=true}
function handleTreeAction(action){if(action==='create')openCreate();else handleModuleAction(action)}
function openEdit(node){selectedKey.value=node?.key||selectedKey.value;modalMode.value='edit';modalOpen.value=true}
async function handleModalCreate(payload){pending.value=true;try{await props.bridge.saveDatasource(payload?.datasourcePayload||payload);modalOpen.value=false;status.value='数据来源已创建，正在读取结构';await refresh()}catch(error){message.error(error?.message||String(error))}finally{pending.value=false}}
async function handleModalUpdate(payload){pending.value=true;try{const node=selectedNode.value;const id=Number(node?.id||node?.rawSource?.id||0);if(!id)throw Error('未找到要更新的数据来源');await props.bridge.saveDatasource(payload?.updatePayload||payload?.datasourcePayload||payload,id);modalOpen.value=false;status.value='数据来源已更新，目录已刷新';await refresh(selectedKey.value)}catch(error){message.error(error?.message||String(error))}finally{pending.value=false}}
function handlePreviewFromSidebar(table){openPreview(table)}
function currentDatasourceNode(){const n=selectedNode.value||null;if(n?.rawSource)return n;const sid=Number(n?.datasourceId||n?.id||0);return (sid&&sources.value.find(x=>Number(x.id)===sid))||sources.value[0]||null}
async function showChangePolicySummary(){const node=currentDatasourceNode();if(!node){status.value='当前没有可读取的数据来源';return}pending.value=true;try{const raw=await props.bridge.sourceAction('configure_source_change_policy',node.rawSource||node);const policy=raw?.policy||raw?.source_change_policy||raw?.data?.policy||raw||{};const schema=policy.schema||{},data=policy.data||{};status.value='变更策略（只读摘要）：'+(policy.enabled===false?'已停用':'已启用')+'；结构监测 '+(schema.mode||schema.enabled||'未配置')+'；数据监测 '+(data.mode||data.enabled||'未配置');message.info(status.value)}catch(error){status.value='变更策略读取失败：'+(error?.message||String(error));message.error(status.value)}finally{pending.value=false}}
async function showQualitySummary(){const node=currentDatasourceNode();if(!node){status.value='当前没有可读取的数据来源';return}pending.value=true;try{const raw=await props.bridge.readLatestQualityReport(Number(node.id));const report=raw?.report||raw?.data?.report||raw||{};const id=report.id||report.run_id||report.quality_run_id||'';const statusText=report.status||report.run_status||'';const score=report.score??report.overall_score??report.quality_score;status.value=id||score!=null||statusText?'质量报告（只读摘要）：'+(id?('报告 '+id+'；'):'')+(statusText?('状态 '+statusText+'；'):'')+(score!=null?('得分 '+score):'无得分'):'尚未生成质量报告';message.info(status.value)}catch(error){status.value='尚未生成质量报告或当前不可读';message.info(status.value)}finally{pending.value=false}}
function handleModuleAction(action){if(action==='create-datasource')openCreate();else if(action==='upload-file-datasource')fileUploadInput.value?.click();else if(action==='create-sql-dataset'||action==='open-sql-dataset')sqlDatasetOpen.value=true;else if(action==='modeling-scope')openModelingScope(selectedNode.value);else if(action==='configure-project-change-policy'||action==='change-policy')void showChangePolicySummary();else if(action==='source-change-records')emit('records');else if(action==='quality-assessment')void showQualitySummary();else status.value='未识别的数据来源操作：'+String(action||'')}
async function handleFileUpload(event){const file=event?.target?.files?.[0];if(event?.target)event.target.value='';if(!file)return;pending.value=true;status.value='';try{await props.bridge.uploadSourceFile(file);status.value='文件已上传，正在读取数据来源目录';await refresh()}catch(error){status.value='文件上传失败：'+(error?.message||String(error));message.error(status.value)}finally{pending.value=false}}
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
 if(!candidates.length){status.value=sourceSchemaTables.value.some(table=>(table.relations||[]).length)?'已加载数据来源声明的表间关系':'未发现可确认的表间关系候选';return}
 const names=candidates.map(item=>item.source.table_name+'.'+item.source.field_name+' → '+item.target.table_name+'.'+item.target.field_name).join('、')
 AModal.confirm({title:'识别表间关系',content:'发现 '+candidates.length+' 条关系候选：'+names+'。确认后将写入来源关系事实并显示在结构图中。',okText:'确认采纳',cancelText:'取消',async onOk(){pending.value=true;try{await props.bridge.confirmRelationships(candidates);status.value='已采纳 '+candidates.length+' 条表间关系';await refresh(selectedKey.value)}catch(error){status.value=error?.message||String(error);message.error(status.value)}finally{pending.value=false}}})
}
function handleGraphRelationshipsChanged(){status.value='源表关系已更新';void refresh(selectedKey.value)}
function getInspectorTabBadge(){return ''}
function resolveDatasourceActionTooltip(action){return datasourceActionTooltip(action)||action?.label||''}
onMounted(()=>{void refresh()})
onBeforeUnmount(()=>{})
watch(()=>props.active,value=>{if(value)void refresh()})
const changeProjection=computed(()=>projectSourceTreeChanges(sources.value,props.changes||[]))
function focusChange(path){
 handleTreeExpand([...new Set([...expandedKeys.value,...path.slice(0,-1)])])
 selectedKey.value=path.at(-1)
 sourceChangeFocus.value={key:path.at(-1)}
}
defineExpose({refresh,changeProjection,focusChange,selectedNode,sources,openModelingScope})
</script>
<template>
  <section class="gewu-source-workbench" aria-label="数据来源工作台">
    <WorkbenchResourceSidebar
      :resource-tabs="[{key:'data',label:'数据来源'}]"
      :resource-navigation-groups="[]"
      :active-rail-tab="activeRailTab"
      :resource-pane-visible="true"
      :resource-loading="pending"
      :refreshing="pending"
      :active-tree-data="activeTreeData"
      :source-change-nodes="changeProjection.nodes"
      @open-structure-changes="emit('structure',$event)"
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
      :modeling-scope-can-edit="modelingScopePayload.loaded && modelingScopePayload.can_edit"
      :can-edit-ontology="false"
      @refresh="refresh"
      @tree-expand="handleTreeExpand"
      @tree-title-click="handleTreeTitleClick"
      @datasource-row-action="handleDatasourceAction"
      @batch-delete="handleSidebarBatchDelete"
      @table-row-action="handleTableAction"
      @open-table-data-preview="handlePreviewFromSidebar"
      @quick-map-source-tables="node => handleTableAction('map-to-ontology', node)"
      @module-action="handleModuleAction"
      @tree-action="handleTreeAction"
      @upload-file-datasource="handleModuleAction('upload-file-datasource')"
      @modeling-scope-action="openModelingScope"
      @tree-mapping-chip-click="handleTreeMappingChipClick"
      @tree-select="keys => { selectedKey = keys?.[0] || selectedKey }"
    />
    <main class="gewu-source-canvas" aria-label="数据来源结构图">
      <WorkbenchSourceStructureGraph
        :source-tables="sourceSchemaTables"
        :source-changes="props.changes"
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
    :allowed-types="[]"
    :connectors="connectors"
    :show-file-upload-entry="true"
    @create="handleModalCreate"
    @update="handleModalUpdate"
    @open-file-upload="handleModuleAction('upload-file-datasource')"
    @open-sql-dataset="modalOpen=false;sqlDatasetOpen=true"
  />
  <WorkbenchSqlDatasetModal v-model:open="sqlDatasetOpen" :project-id="datasourceProjectId" :datasources="sources" @saved="handleSqlDatasetSaved" />
<input ref="fileUploadInput" class="gewu-source-file-input" type="file" accept=".csv,.tsv,.xlsx,.xls,.json,.jsonl,.sql,.txt" @change="handleFileUpload" />
</template>
<style>
.gewu-source-panel-slot{display:flex;flex:1 1 auto;min-width:0;min-height:0;width:100%;height:100%;overflow:hidden}
.gewu-source-panel-slot>*{flex:1 1 auto;min-width:0}
.gewu-source-workbench{display:flex;flex:1 1 auto;min-width:0;min-height:0;width:100%;height:100%;overflow:hidden;background:#fff}
.gewu-source-workbench>.resource-shell{flex:0 0 286px;width:286px;min-width:240px;height:100%;border-right:1px solid #e2e8f0}
.gewu-source-canvas{position:relative;display:flex;flex:1 1 auto;min-width:0;min-height:0;height:100%;overflow:hidden;background:#fff}
.gewu-source-canvas>.source-structure-view{flex:1 1 auto;min-width:0;min-height:0;height:100%}
.gewu-source-file-input{display:none}.gewu-source-status{position:absolute;left:16px;bottom:12px;z-index:20;max-width:calc(100% - 32px);margin:0;padding:6px 10px;border:1px solid #e2e8f0;border-radius:6px;background:rgba(255,255,255,.94);box-shadow:0 4px 14px rgba(15,23,42,.08);color:#475569;font-size:12px}
</style>`;
const dsId=root+'ModelingSource.vue';
const manualDataShim='gewu-manual-canvas-data-shim'
const sourcePlugin={name:'gewu-source-binding',enforce:'pre',resolveId(id){const normalized=id.replaceAll('\\','/');if(normalized.endsWith('/ModelingSource.vue'))return dsId},load(id){if(id===dsId)return sourceSfc;if(id===manualDataShim)return `export const attributeKeyOf=(className,attributeName)=>String(className||'').trim()+'::'+String(attributeName||'').trim();export const attributeTypeOf=attribute=>{const raw=String(attribute?.data_type||attribute?.type||attribute?.attribute_type||'').toLowerCase();if(!raw)return '—';if(/^(int|bigint|smallint|tinyint|integer|serial|bigserial)\\b/.test(raw))return '整数';if(/^(decimal|double|float|numeric|number)\\b/.test(raw))return '小数';if(/^(varchar|string|text|char|nvarchar|clob)\\b/.test(raw))return '文本';if(/^(timestamp|datetime)\\b/.test(raw))return '时间';if(raw==='date')return '日期';if(/^(bool|boolean|bit)\\b/.test(raw))return '布尔';if(/^(json|jsonb|object)\\b/.test(raw))return 'JSON';return raw};export function sourceFieldLabel(source,fieldIndex){const sourceKey=source?.key||String(source?.datasourceId||'')+'::'+String(source?.tableName||'').trim().toLowerCase()+'::'+String(source?.fieldName||'').trim().toLowerCase();const field=fieldIndex?.get?.(sourceKey)?.field;return String(field?.alias||field?.comment||field?.name||source?.fieldName||'').trim()};export async function fetchTableSamples(table,projectId,limit=3){const b=globalThis.__gewuModelingBridge;if(!b||typeof b.previewSource!=='function')throw Error('当前无法读取样本：预览桥接尚未就绪');const response=await b.previewSource({sourceId:table.datasourceId,tableName:table.tableName,schemaName:table.schemaName||'public',tableRef:table.tableRef||undefined});const entry=response?.data||response||{};const columns=Array.isArray(entry.columns)?entry.columns.map(c=>typeof c==='string'?c:c?.name||c?.field_name||''):[];const rawRows=Array.isArray(entry.rows)?entry.rows:[];const rows=rawRows.slice(0,Number(limit)||3).map(row=>Array.isArray(row)?Object.fromEntries(columns.map((c,i)=>[c,row[i]])):row);return {rows,columns}}`}};
const loadModel=bind.load;
bind.load=function(id){const code=loadModel.call(this,id);if(id!==moduleId)return code;
 return code.replace('<script setup>',`<script setup>
import { useSlots } from 'vue'
import ModelingSource from './ModelingSource.vue'
const sourcePage=ref(null),sourceVisited=ref(false),syncRefreshKey=ref(0)
function panelLayoutView(){return {get openPanels(){return shellLayout.openPanels},set openPanels(value){shellLayout.openPanels=value},get activePanel(){return rightActivePanel.value},set activePanel(value){rightActivePanel.value=value},get rightVisible(){return shellLayout.rightVisible},set rightVisible(value){shellLayout.rightVisible=value},get rightMaximized(){return rightMaximized.value},set rightMaximized(value){rightMaximized.value=value}}}
const panelAvailable=key=>shellMenuItems.value.some(item=>item.panelKey===key&&isConnected(item))
function handleSelectPanel(key){if(!selectWorkbenchPanel(panelLayoutView(),key,panelAvailable))return;if(key==='ontology.data')sourceVisited.value=true}
function handleCloseOtherPanels(key){if(!closeOtherWorkbenchPanels(panelLayoutView(),key,panelAvailable))return;if(key==='ontology.model')sourceVisited.value=false;else if(key==='ontology.data')sourceVisited.value=true}
async function fromTable({table,source}){if(!Number(source)){notice.value='无法确定来源，请重新选择';return}openDirectMappingModal(source,table||'')}
function handleSourceAiAction(payload={}){const action=String(payload.key||''),name=String(payload.sourceNode?.title||payload.sourceNode?.name||'当前数据来源');if(action==='semantic_recognition')return startSemanticRecognitionForDatasource(payload.sourceId);if(action!=='extract_knowledge')return;const prompt='请只读提取数据来源「'+name+'」中的对象、关系、术语、规则和流程候选；区分已核验与推测内容，未经确认不要写入知识资产。';input.value=(payload.sourceId?'数据来源编号 '+payload.sourceId+'：':'')+prompt;rightMaximized.value=false;shellLayout.rightVisible=true;notice.value='知识提取'+' AI 指令已填入输入框，请确认后发送'}`).replace("item=>item.panelKey==='ontology.model'","item=>['ontology.model','ontology.data','ontology.questions'].includes(item.panelKey)")
 .replace("shellLayout.rightVisible?'workbench-ontology':null","shellLayout.rightVisible?(rightActivePanel.value==='ontology.data'?'workbench-data':'workbench-ontology'):null")
 .replace("const rightActivePanel='ontology.model'","const rightActivePanel=ref('ontology.model')")
 .replace('if(!isConnected(item))return','if(!isConnected(item))return;handleSelectPanel(item.panelKey)')
 .replace('shellLayout.rightVisible=true;selected.value=item.key;',"handleSelectPanel('ontology.model');selected.value=item.key;")
 .replace('function handleClosePanel(){if(shellLayout.rightVisible)layoutStore.toggleRight()}',`function handleClosePanel(key){if(!closeWorkbenchPanel(panelLayoutView(),key))return;if(key==='ontology.data')sourceVisited.value=false}`)
 .replace('const handleCloseAllPanels=handleClosePanel',"function handleCloseAllPanels(){closeAllWorkbenchPanels(panelLayoutView());sourceVisited.value=false;rightMaximized.value=false}")


};
const sourceTransform=bind.transform;
bind.transform=function(code,id){if(typeof code==='string')code=code.replace(/\r\n/g,'\n');if(id===dsId||id.endsWith('/GovernanceResourceSearch.vue'))return;const baseId=id.split('?')[0];if(baseId.endsWith('/WorkbenchSourceStructureGraph.vue'))code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={dataAccess:{updateRelationship:(projectId,data)=>bridge.updateRelationship(data),deleteRelationship:(projectId,payload)=>bridge.deleteRelationship(payload),confirmRelationships:(projectId,candidates)=>bridge.confirmRelationships(candidates)}}");if(baseId.endsWith('/WorkbenchDatasourceModal.vue'))code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={dataAccess:{testDatabaseConnection:payload=>bridge.testDatabaseConnection(payload),testApiSource:payload=>bridge.testApiSource(payload),discoverApiSourceResources:payload=>bridge.discoverApiSourceResources(payload),fetchApiSourceSchema:payload=>bridge.fetchApiSourceSchema(payload),previewApiSource:payload=>bridge.previewApiSource(payload)}}");if(baseId.endsWith('/WorkbenchApiProviderModal.vue'))code=code.replace("import api from '@/api'","const api={dataAccess:{createApiProviderDefinition:async()=>({}),updateApiProviderDefinition:async()=>({})}}");if(baseId.endsWith('/WorkbenchModelingScopeQuickEdit.vue')){code=code.replace(/<a-textarea/g,'<AInput.TextArea').replace(/<\/a-textarea>/g,'</AInput.TextArea>').replace('<script setup>','<script setup>\nimport {Input as AInput} from \'ant-design-vue\'')}if(baseId.endsWith('/WorkbenchSqlDatasetModal.vue')){code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={dataAccess:{createSqlDataset:(projectId,data)=>bridge.createSqlDataset(data)}}");assert(!code.includes("from '@/api'"))}if(baseId.endsWith('/WorkbenchSourceDataPreviewDrawer.vue'))code=code.replace("import api from '@/api'","import {inject as injectBridge} from 'vue';const bridge=injectBridge('gewu.modeling.ops.v1',null);const api={dataAccess:{previewData:(datasourceId,params)=>bridge.previewData(datasourceId,params)}}");if(baseId.endsWith('/WorkbenchSourceKeyLookup.vue'))code=code.replace("import api from '@/api'","const api={dataAccess:{lookupPreviewKeys:async()=>({data:{rows:[],columns:[]}})}}");if(baseId.endsWith('/WorkbenchManagedDataGrid.vue'))code=code.replace("import api from '@/api'","const api={dataAccess:{listManagedRows:async()=>({data:{rows:[],columns:[]}}),updateManagedRow:async()=>({}),createManagedRow:async()=>({}),deleteManagedRow:async()=>({}),previewManagedRowRevisionRepair:async()=>({}),applyManagedRowRevisionRepair:async()=>({})}}");if(baseId.endsWith('/ActionProductPages.vue')){code=code.replace("import api from '@/api'","const api={ontology:{}}").replace("import { useAuthzStore } from '@/stores/authz'","const useAuthzStore=()=>({hasProjectPermission:()=>false})");assert(!code.includes("from '@/api'")&&!code.includes("from '@/stores/authz'"))}if(baseId.endsWith('/OntologyCapabilityEditorModal.vue')||baseId.endsWith('/FunctionCodeVersions.vue')){code=code.replace("import api from '@/api'","const api={ontology:{}}");assert(!code.includes("from '@/api'"))}if(baseId.endsWith('/WorkbenchInspectorPanel.vue')){code=code.replace("import { useArtifactPreviewStore } from '@/stores/artifact-preview.js'","const useArtifactPreviewStore=()=>({openArtifact:()=>{}})").replace("import { downloadProtectedFile } from '@/utils/protectedDownload'","const downloadProtectedFile=()=>{}");for(const name of ['WorkbenchAttributeList','BusinessQuestionEvidenceChain','WorkbenchOntologyCapabilities','WorkbenchEvidenceCards','WorkbenchInspectorHistory','WorkbenchKnowledgeFlowDiagram','WorkbenchKnowledgeRelationDiagram','WorkbenchMappingFlow','WorkbenchSectionTable','WorkbenchSourceFieldList','WorkbenchFieldModelingAdvice','WorkbenchSourceQualitySummary','OntologyBuildReportCard']){code=code.replace(new RegExp("import "+name+" from '[^']+'"),"const "+name+"={name:'"+name+"',render(){return null}}")}assert(!code.includes('@/stores/artifact-preview.js')&&!code.includes("import WorkbenchOntologyCapabilities"))}if(baseId.endsWith('/WorkbenchOntologyCapabilities.vue')){code=code.replace("import api from '@/api'","const api={ontology:{listActions:async()=>[],listFunctions:async()=>[],deleteAction:async()=>{},deleteFunction:async()=>{}}}");assert(!code.includes("from '@/api'"))}const out=sourceTransform.call(this,code,id);if(id===moduleId){out.code=out.code.replace("notice.value='当前模型尚未绑定数据来源映射。'","handleSelectPanel('ontology.data');notice.value='选择数据来源并测试连接，再选择表生成对象草稿。'");assert(out.code.includes('ModelingSource')&&out.code.includes('NativeWorkbench'))}return out};
const {output}=await build({root,configFile:false,plugins:[memberPlugin,sections.plugin,sourcePlugin,nativeAdaptersPlugin,bind,vuePlugin],resolve:{alias:{'@':src,'ant-design-vue':file('../../ui/node_modules/ant-design-vue'),'@ant-design/icons-vue':file('../../ui/node_modules/@ant-design/icons-vue')}},define:{'process.env.NODE_ENV':'"production"'},build:{write:false,cssCodeSplit:false,lib:{entry:sdkComponentOut?builtinEntry:moduleId,formats:['es']},rollupOptions:{external:['vue','@ontomato/sdk/panel'],output:{inlineDynamicImports:true}}}}).then(o=>Array.isArray(o)?o[0]:o);
const chunk=output.find(x=>x.type==='chunk'),css=output.find(x=>x.fileName.endsWith('.css')).source;
const mods=Object.keys(chunk.modules);
assert(!mods.some(id=>id.endsWith('/ManualCanvasPage.vue')),'Do not mount the original page')
assert.equal(mods.filter(id=>id.startsWith('gewu-native-Manual')).length,5)
for(const scope of new Set(css.match(/data-v-[a-f0-9]{8}/g)||[])){if(scope==='data-v-c7912b3c')continue;const owner=mods.find(id=>id.includes('type=style')&&id.includes('scoped='+scope));const ownerPath=owner?.split('?')[0];const rendered=ownerPath&&mods.some(id=>id.startsWith(ownerPath+'?')&&!id.includes('type=style'));if(!rendered)continue;assert(chunk.code.includes(scope),'CSS scope missing from rendered SFC: '+scope)}
assert.deepEqual(chunk.imports.sort(),['@ontomato/sdk/panel','vue']);
const forbidden=mods.filter(x=>/\/src\/(api|stores)\//.test(x)&&!x.endsWith('/src/api/runtimeEventCatalog.js')&&!(/\/stores\/(ai-runtime-helpers\.ts|ai-workbench\/(runtimeLifecycle\.js|projection\.ts))$/.test(x)));
assert(!forbidden.length,forbidden.join(','));
for(const x of ['GewuBusinessQuestions','WorkbenchManualModelingWorkbench','WorkbenchChangeTodoCenter','WorkbenchSourceChangeDetailDrawer','ComposerModelChip','ChatView','AiWorkspaceEmptyState','AiQuickActions','ProjectConversationRail','ConversationList','WorkbenchWindowHost','WorkbenchResourceSidebar','OntologyModelingToolbar','WorkbenchRelationGraph','WorkbenchProcessGraph','WorkbenchDomainRail','OntologyModelTree','WorkbenchModelingReportModal','WorkbenchModelingReportPanel','WorkbenchGovernanceTodoCenter','WorkbenchGovernanceModal','WorkbenchFirstPublishModal','WorkbenchReleaseWaiverModal','WorkbenchVersionDiffCanvas','WorkbenchSqlDatasetModal','ProjectionCanvas','CanvasInspector','CanvasCardGrip','CanvasSamplePanel','CanvasAttributeEditor','CanvasAttributeRows','CanvasInstanceDataset','CanvasCompositionDataset','RowUnionEditor','JoinEditor','CanvasJointExtraction','WorkbenchCanvasZoom','ChatComposer','ChatMessage','PanelToggleIcon'])assert(mods.some(m=>m.includes(x+'.vue')),x);
for(const x of ['.mmw-steps','.mmw-source-grid','.composer-model-chip','.skill-menu','.shell-center','.shell-right','.ai-chat-body','.chat-panel','.window-tab','.workbench-ontology-graph','.wb-domain-rail','.ontology-domain-card','.modeling-report-panel','.resource-detail-panel','.inspector-info-list','.process-flow-canvas','.mcv-canvas','.mcv-card','.mcv-port','.mcv-wires','.mcv-card-grip','.sp-head','.ci','.mcv-stats','.mcv-zoom','.mcv-legend','.mcv-nav','.mcv-ctx-chip','.mcv-tools','.mcv-selbar','.mcv-pickbar','.mcv-op','.mcv-related'])assert(css.includes(x),x);
assert(css.includes('.markdown-body table')&&css.includes('max-content')&&css.includes('.markdown-table-scroll'),'Original Markdown table styles missing');
const esbuild=ui('esbuild');
const packed=await esbuild.build({stdin:{contents:`import Original from 'gewu-sfc';export default {name:'GewuModeling',inheritAttrs:false,components:{Original},setup(){return {originalStyles:${JSON.stringify(css)}}}}`,resolveDir:root},plugins:[{name:'sfc',setup(ctx){ctx.onResolve({filter:/^gewu-sfc$/},()=>({path:'view',namespace:'sfc'}));ctx.onLoad({filter:/.*/,namespace:'sfc'},()=>({contents:chunk.code,resolveDir:root}))}}],write:false,bundle:true,format:'esm',minify:true,legalComments:'none',external:chunk.imports});
const module=packed.outputFiles[0].text;
if(sdkComponentOut){
const sdkSource=["export {"+viewNames.join(",")+"} from 'gewu-sfc';","import Original from 'gewu-sfc';","import{defineComponent,h,Fragment}from'vue';","const styles="+JSON.stringify(css)+";","export const GewuModelingWorkbench=defineComponent({name:'GewuModelingWorkbench',inheritAttrs:false,setup(_,ctx){return()=>h(Fragment,null,[h('style',{type:'text/css'},styles),h(Original,{...ctx.attrs},ctx.slots)])}})"] .join('\n')
const sdkPacked=await esbuild.build({stdin:{contents:sdkSource,resolveDir:root},plugins:[{name:'sfc',setup(ctx){ctx.onResolve({filter:/^gewu-sfc$/},()=>({path:'view',namespace:'sfc'}));ctx.onLoad({filter:/.*/,namespace:'sfc'},()=>({contents:chunk.code,resolveDir:root}))}}],write:false,bundle:true,format:'esm',minify:true,legalComments:'none',external:chunk.imports});
const sdkModule=sdkPacked.outputFiles[0].text.replaceAll('from"@ontomato/sdk/panel"','from"../entries/panel"')
assert(sdkModule.includes('GewuModelingWorkbench'),'SDK component export was not generated')
assert(!sdkModule.includes('from"@ontomato/sdk/panel"'),'SDK built-in component must resolve panel primitives through this SDK package')
const sdkOut=resolve(sdkComponentOut)
mkdirSync(dirname(sdkOut),{recursive:true})
writeFileSync(sdkOut,sdkModule)
if(sdkOut.endsWith('.js'))writeFileSync(sdkOut.replace(/\.js$/,'.d.ts'),'import type { Component } from "vue";\n'+['GewuModelingWorkbench',...viewNames].map(name=>'export declare const '+name+': Component;\n').join(''))
console.log({sdkComponentOut:sdkOut,sdkComponentBytes:Buffer.byteLength(sdkModule)})
}
// Reject environment-bound code and verify the original graph filter keeps both nodes and the relationship.
// The original BusinessQuestionEvidenceChain renders with AntV X6. Its
// bundled data-URI helper contains one XMLHttpRequest for image export only.
// Keep the environment-bound guard strict for app transports while allowing
// that single verified vendor image loader.
const xhrCount=(module.match(/XMLHttpRequest/g)||[]).length;
const vendorImageLoader=module.includes('window.FileReader')&&module.includes('responseType')&&module.includes('data:image/');
assert(xhrCount===0||(xhrCount===1&&vendorImageLoader),'Modeling component must not contain environment-bound XMLHttpRequest');
assert(!/fetch\s*\(|\/api\/|\/apps\/|data_agent_(?:token|apikey)|\bapp-[0-9a-f]{8}-[0-9a-f-]{27,}\b/.test(module), 'Modeling component must not contain environment-bound APIs or IDs');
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
// SDK members require their panel placements. Never publish their slot-only
// host as the legacy, self-contained component distribution.
if(!sdkComponentOut){
const component = {
  name: '格物 · 本体建模',
  declaration,
  source: { template: `<component :is="'style'" v-text="originalStyles" /><Original />`, module },
};
const out = process.env.MODELING_BUILD_OUT ? resolve(process.env.MODELING_BUILD_OUT) : file('../dist/modeling/component.json');
mkdirSync(dirname(out), { recursive: true });
writeFileSync(out, JSON.stringify(component, null, 2));
console.log({ out, componentId: declaration.componentId, bytes: Buffer.byteLength(module), styles: css.length, imports: chunk.imports });
}
