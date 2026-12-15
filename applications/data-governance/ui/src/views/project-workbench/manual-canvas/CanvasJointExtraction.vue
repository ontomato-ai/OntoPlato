<template>
  <a-button size="small" @click="openEditor"><BranchesOutlined aria-hidden="true" />联合抽取血缘</a-button>
  <a-modal v-model:open="open" centered width="min(920px, calc(100vw - 24px))" wrap-class-name="joint-extraction-modal">
    <template #title>
      <div class="joint-title"><span class="title-icon"><BranchesOutlined /></span>
        <div><h3>联合抽取血缘</h3>
          <p><span>{{ table.datasourceName }}</span><span aria-hidden="true">/</span><strong :title="table.tableName">{{ table.alias || table.tableName }}</strong></p>
        </div>
      </div>
    </template>
    <nav v-if="deps" class="joint-tabs">
      <WorkbenchSegmentedTabs :model-value="active" :options="tabs" aria-label="联合抽取视图" @update:model-value="showView" />
    </nav>
    <div ref="body" class="joint-body" :aria-busy="!!pending" @keydown.esc.capture="rememberOpenSelect" @keydown.esc="closeSelectOnly">
      <a-alert v-if="error" type="error" :message="error" show-icon class="joint-error">
        <template v-if="conflict || !deps || (active==='rules' && !plan)" #action><a-button size="small" @click="reloadDraft">{{ conflict ? '重新读取共享草稿' : '重新加载' }}</a-button></template>
      </a-alert>
      <div v-if="pending==='load' || pending==='rules'" class="joint-loading"><a-spin /> {{ pending==='rules' ? '正在读取规则' : '正在读取血缘' }}</div>
      <template v-if="deps && active==='rules' && plan">
        <JointExtractionPlanEditor :plan="plan" :tables="tables" :disabled="!!pending || advanced!==null" />
        <details class="advanced"><summary>高级设置 · 完整计划 JSON</summary>
          <a-textarea :value="advanced ?? pretty(plan)" aria-label="完整抽取计划" :rows="10" @update:value="advanced=$event" />
          <a-space v-if="advanced!==null"><a-button size="small" @click="applyAdvanced">应用编辑</a-button><a-button size="small" type="text" @click="advanced=null">撤销 JSON 编辑</a-button></a-space>
        </details>
      </template>
      <template v-else-if="active==='lineage' && deps">
        <section class="joint-card">
          <header class="section-head"><h4>上游来源</h4></header>
          <div v-if="upstream.length" class="lineage-list">
            <button v-for="link in upstream" :key="link.role" type="button" @click="navigate(link.ref)">
              <span class="node-icon"><DatabaseOutlined /></span><span class="node-name"><strong>{{ tableLabel(link.ref) }}</strong><small>{{ link.label }}</small></span>
              <RightOutlined />
            </button>
          </div>
          <p v-else class="muted">当前表是此抽取链路的来源。</p>
        </section>
        <section class="joint-card">
          <header class="section-head"><h4>下游使用</h4></header>
          <div v-if="children.length" class="lineage-list">
            <button v-for="item in children" :key="item.table_name" type="button" @click="navigate(item)">
              <span class="node-icon"><BranchesOutlined /></span><span class="node-name"><strong>{{ item.name || tableLabel(item) }}</strong><small>派生结果表</small></span><RightOutlined />
            </button>
          </div>
          <div v-for="m in consumers" :key="m.mapping_key || m.relationship_key" class="mapping-row">
            <span>{{ m.field_name || table.alias || table.tableName }}</span><ArrowRightOutlined />
            <strong>{{ [m.target_object,m.target_attribute].filter(Boolean).join(' · ') || m.predicate_zh || m.mapping_key || m.relationship_key }}</strong>
          </div>
          <a-tag v-for="candidate in deps.downstream?.frozen_plan_references?.items || []" :key="candidate.id">发布版本 {{ candidate.version }}</a-tag>
          <p v-if="!children.length && !consumers.length && !deps.downstream?.frozen_plan_references?.items?.length" class="muted">当前页没有下游结果表、映射或发布引用。</p>
        </section>
        <a-pagination v-if="maxTotal > 10" class="lineage-pager" size="small" :current="page" :page-size="pageSize" :total="maxTotal"
          :show-size-changer="true" :page-size-options="['10','20','50','100']" :show-total="n=>'最大类别共 '+n+' 项'" @change="pageDependencies" />
      </template>
      <template v-else-if="active==='evidence'">
        <form class="filter-bar" @submit.prevent="readEvidence">
          <label v-for="key in deps.key_fields" :key="key"><span>{{ key }}</span><a-input v-model:value="searchKeys[key]" :aria-label="key" placeholder="输入业务键" allow-clear /></label>
          <a-button html-type="submit" :loading="pending==='evidence'"><SearchOutlined />查询</a-button>
          <a-button v-if="hasFilter || appliedFilter" type="text" :disabled="!!pending" @click="resetSearch">重置</a-button>
        </form>
        <JointExtractionEvidence v-if="rows.length" :rows="rows" :key-fields="deps.key_fields" />
        <a-empty v-else-if="sample && !pending" :image="Empty.PRESENTED_IMAGE_SIMPLE" description="没有匹配的结果记录" />
        <div v-else-if="pending" class="joint-loading"><a-spin /> 正在读取结果</div>
      </template>
      <JointMemberProjection v-else-if="active==='projection'" v-model="projectionText" :disabled="!!pending" :preview="projectionPreview" />
      <template v-else-if="active==='report' && report">
        <section class="joint-card">
          <header class="section-head"><h4>{{ reportTitle }}</h4><span v-if="job && report===job" class="status-chip">{{ jobLabel }}</span></header>
          <div v-if="metrics.length" class="metrics"><div v-for="[label,value] in metrics" :key="label"><small>{{ label }}</small><strong>{{ value }}</strong></div></div>
          <p v-if="report.mode==='trial'" class="muted">试抽样本仅供核验规则。{{ report.evidence_complete === true ? '所选样本的来源证据齐全。' : report.evidence_complete === false ? '所选样本的来源证据尚不完整。' : '' }}</p>
          <p v-if="report.mode==='preflight'" class="muted">{{ report.formal_ready===false ? '请检查下方的来源问题。' : '已检查来源能力和抽取范围，可以继续试抽。' }}</p>
          <a-alert v-for="(issue,i) in reportIssues" :key="i" type="warning" show-icon :message="issue.message" :description="issue.next_step" />
          <a-button v-if="job && report!==job" type="link" size="small" @click="report=job">查看正式作业 {{ job.run_id }}</a-button>
          <a-space v-if="job && report===job" wrap>
            <a-button size="small" :loading="pending==='status'" @click="run('status')"><ReloadOutlined />刷新作业</a-button>
            <a-button v-if="job.retry_action" size="small" @click="run('retry')">续跑失败组</a-button>
            <a-button v-if="job.final_delivery" size="small" @click="navigate(job.final_delivery)">查看结果表</a-button>
          </a-space>
        </section>
        <JointExtractionEvidence v-if="report.mode==='trial' && report.sample?.length" :rows="report.sample" :key-fields="report.key_fields || plan.key_fields" />
        <a-empty v-else-if="report.mode==='trial' && !report.failed_groups" :image="Empty.PRESENTED_IMAGE_SIMPLE" description="本次试抽没有结果行" />
        <details class="advanced"><summary>查看完整回执</summary><pre>{{ pretty(report) }}</pre></details>
      </template>
    </div>
    <template #footer>
      <div class="joint-footer">
        <div class="footer-secondary">
          <a-button v-if="active==='rules' && plan && ontologyId" type="text" :loading="pending==='draft'" :disabled="!!pending" @click="run('draft')"><SaveOutlined />保存共享草稿</a-button>
          <a-button v-else-if="active==='report'" type="text" @click="active='rules'">返回规则</a-button>
        </div>
        <div class="footer-actions">
          <template v-if="(active==='rules' || (active==='report' && report?.mode)) && plan">
            <a-button v-if="active==='rules'" :loading="pending==='preflight'" :disabled="!!pending" @click="run('preflight')">预检</a-button>
            <a-button :loading="pending==='trial'" :disabled="!!pending" @click="run('trial')">试抽</a-button>
            <a-button type="primary" :loading="pending==='start'" :disabled="!!pending" @click="run('start')">正式执行</a-button>
          </template>
          <template v-else-if="active==='projection'">
            <a-button :disabled="!!pending" @click="projectMembers(true)">验证成员投影</a-button>
            <a-button type="primary" :disabled="!!pending || !projectionPreview?.result_fingerprint" @click="projectMembers(false)">生成成员版本</a-button>
          </template>
          <a-button v-else @click="open=false">关闭</a-button>
        </div>
      </div>
    </template>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Empty, message } from 'ant-design-vue'
import { ArrowRightOutlined, BranchesOutlined, DatabaseOutlined, ReloadOutlined, RightOutlined, SaveOutlined, SearchOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import WorkbenchSegmentedTabs from '../components/WorkbenchSegmentedTabs.vue'
import JointExtractionEvidence from './JointExtractionEvidence.vue'
import JointExtractionPlanEditor from './JointExtractionPlanEditor.vue'
import JointMemberProjection from './JointMemberProjection.vue'

const props = defineProps({ projectId:[Number,String], ontologyId:[Number,String], table:Object, tables:Array })
const emit = defineEmits(['navigate','created'])
const open=ref(false), active=ref('rules'), body=ref(null), pending=ref(''), error=ref(''), conflict=ref(false)
const deps=ref(null), plan=ref(null), report=ref(null), job=ref(null), sample=ref(null)
const projectionText=ref(''), projectionPreview=ref(null), advanced=ref(null)
const revision=ref(0), submission=ref(null), notifiedRun=ref(null)
const page=ref(1), pageSize=ref(10), searchKeys=ref({}), appliedFilter=ref(false)
const pretty = value => JSON.stringify(value,null,2)
const unwrap = response => response?.data ?? response
const findTable = ref => props.tables.find(t => String(t.datasourceId)===String(ref?.datasource_id) && t.tableName===ref?.table_name)
const tableLabel = ref => findTable(ref)?.alias || ref.table_name
const draftKey=computed(() => deps.value?.draft_key || `joint-${props.table.datasourceId}-${props.table.tableName}`)
const frozen=computed(() => deps.value?.kind?.startsWith('frozen_'))
const tabs=computed(() => [
  {key:'lineage',label:'血缘关系'}, ...(frozen.value ? [{key:'evidence',label:'结果证据'}] : []),
  {key:'rules',label:'抽取规则'}, ...(deps.value?.projection_plan ? [{key:'projection',label:'成员投影'}] : []),
  ...(report.value || job.value ? [{key:'report',label:'运行结果'}] : []),
].map(tab => ({...tab, disabled: !!pending.value && tab.key !== active.value})))
const upstream=computed(() => {
  if (deps.value?.frozen_parent) return [{role:'parent',label:'上游数组表',ref:deps.value.frozen_parent}]
  return Object.entries(deps.value?.input_evidence?.roles || {}).map(([role,ref])=>({role,ref,label:role==='anchor'?'主表 · anchor':'证据角色 · '+role}))
})
const children=computed(() => deps.value?.dependent_versions?.items || [])
const consumers=computed(() => Object.entries(deps.value?.downstream || {}).filter(([key])=>key!=='frozen_plan_references').flatMap(([,value])=>value.items || []))
const maxTotal=computed(() => Math.max(0,...[deps.value?.dependent_versions,...Object.values(deps.value?.downstream || {})].map(p=>p?.total || 0)))
const hasFilter=computed(() => Object.values(searchKeys.value).some(v=>v!=null && v!==''))
const rows=computed(() => {
  const columns=(sample.value?.columns || []).map(c => typeof c==='string'?c:c.name)
  return (sample.value?.rows || []).map(r => Array.isArray(r)?Object.fromEntries(columns.map((k,i)=>[k,r[i]])):r)
})
const jobLabel=computed(() => ({queued:'已排队',ready:'正在处理',complete:'已完成',partial:'部分完成',failed:'失败'})[job.value?.status] || job.value?.status)
const reportTitle=computed(() => ({preflight:'预检结果',trial:'试抽结果'})[report.value?.mode] || '正式作业 '+(job.value?.run_id || ''))
const metrics=computed(() => {
  const r=report.value || {}
  const values=r.mode==='preflight' ? [['来源表',r.sources?.length],['读取行数',r.rows_examined],['模型调用',r.model_calls]]
    : [['业务组',r.total_groups ?? r.group_count],['已完成',r.completed_groups],['失败组',r.failed_groups],['结果行',r.final_delivery?.row_count ?? r.row_count]]
  return values.filter(([,value])=>value!=null)
})
const reportIssues=computed(() => {
  const r=report.value || {}
  return [...(r.blockers || []), ...(r.group_issues || []), ...(r.failure?[r.failure]:[])]
    .map(item => typeof item==='string'?{message:item}:item)
})
watch(active,()=>{ if(body.value) body.value.scrollTop=0 },{flush:'post'})
watch(projectionText,()=>{ projectionPreview.value=null },{flush:'sync'})
watch(plan,()=>{ submission.value=null; report.value=job.value },{deep:true,flush:'sync'})

let selectEscape
function rememberOpenSelect(event) {
  // Ant may close the list before the same keypress bubbles up to the modal.
  selectEscape = event.target.closest?.('.ant-select-open, [role="combobox"][aria-expanded="true"]') ? event : null
}
function closeSelectOnly(event) {
  if (event === selectEscape) event.stopPropagation()
}
function newPlan() {
  return {source_datasource_id:Number(props.table.datasourceId),name:'',key_fields:[],instance_derivation:{
    kind:'joint_extract',table_name:props.table.tableName,source_key_fields:[],columns:{},
    extraction:{input_fields:[],fields:[],outputs:{}},joint_extraction:{sources:[],group_fields:[],instructions:''}}}
}
function applyAdvanced() {
  try {
    const p=JSON.parse(advanced.value)
    if (!p?.instance_derivation?.joint_extraction || !p.instance_derivation.extraction || !Array.isArray(p.key_fields)) throw Error('缺少联合抽取计划或结果键')
    plan.value=p; advanced.value=null; error.value=''
    return true
  } catch(e) { error.value=e.message; body.value?.scrollTo({top:0}); return false }
}
function navigate(ref) {
  const t=findTable(ref)
  if (!t) return message.info('请在画布的数据来源中载入该表')
  open.value=false; emit('navigate',t.key)
}
async function checked(action,fn) {
  if (pending.value) return
  pending.value=action; error.value=''
  try { await fn() } catch(e) {
    if (action==='draft' && (e.response?.status===409 || e.status===409)) conflict.value=true
    const detail=e.response?.data?.detail || e.response?.data?.message || e.message
    error.value=typeof detail==='string'?detail:pretty(detail)
    body.value?.scrollTo({top:0})
  } finally { pending.value='' }
}
async function loadRows() {
  const filters=Object.entries(searchKeys.value).filter(([,v])=>v!=null && v!=='').map(([column,value])=>({column,op:'eq',value}))
  const data=await api.dataAccess.previewData(props.table.datasourceId,{project_id:props.projectId,table_name:props.table.tableName,
    limit:5,filters:filters.length?JSON.stringify(filters):undefined},{noCache:true})
  sample.value=unwrap(data); appliedFilter.value=!!filters.length
}
function readEvidence() { return checked('evidence',loadRows) }
function resetSearch() { searchKeys.value={}; return readEvidence() }
function reloadDraft() {
  plan.value=null; advanced.value=null; conflict.value=false
  return openEditor()
}
async function loadPlan() {
  const draft=props.ontologyId && unwrap(await api.ontology.readModelingDraft(props.projectId,props.ontologyId,{draftKey:draftKey.value}))?.draft
  revision.value=draft?.revision || 0
  plan.value=JSON.parse(pretty(draft?.payload?.joint_preparation || deps.value.preparation_plan || newPlan()))
}
async function showView(key) {
  if (pending.value) return
  active.value=key
  error.value=''
  if (key==='rules' && !plan.value) await checked('rules',loadPlan)
  if (key==='evidence' && !sample.value) await readEvidence()
}
async function openEditor() {
  open.value=true
  if (deps.value) return showView(active.value)
  await checked('load',async()=>{
    deps.value=unwrap(await api.dataAccess.extractionDependencies(props.projectId,props.table.datasourceId,props.table.tableName,0,pageSize.value))
    page.value=1
    if (deps.value.projection_plan) {
      projectionText.value=pretty({source_datasource_id:deps.value.frozen_parent.datasource_id,name:props.table.alias || props.table.tableName,
        key_fields:deps.value.key_fields,instance_derivation:deps.value.projection_plan})
    }
    active.value=frozen.value?'evidence':'rules'
  })
  if (open.value && deps.value && !error.value) await showView(active.value)
}
function pageDependencies(current,size) {
  return checked('lineage',async()=>{
    const next=size!==pageSize.value?1:current
    deps.value=unwrap(await api.dataAccess.extractionDependencies(props.projectId,props.table.datasourceId,props.table.tableName,(next-1)*size,size))
    page.value=next; pageSize.value=size
  })
}
function projectMembers(preview) {
  return checked('projection',async()=>{
    const p=JSON.parse(projectionText.value)
    const data=unwrap(await api.dataAccess.createSqlDataset(props.projectId,{...p,preview,expected_result:projectionPreview.value?.result_fingerprint}))
    if (preview) projectionPreview.value=data
    else { message.success('已生成成员版本'); emit('created',data) }
  })
}
function run(mode) {
  return checked(mode,async()=>{
    if (advanced.value!==null && !applyAdvanced()) return
    const p=JSON.parse(pretty(plan.value)), pid=props.projectId
    if (mode==='draft') {
      const saved=unwrap(await api.ontology.saveModelingDraft(pid,props.ontologyId,{draftKey:draftKey.value,title:p.name,payload:{joint_preparation:p},expectedRevision:revision.value}))
      revision.value=saved?.draft?.revision || saved?.revision
      conflict.value=false; message.success('联合抽取草稿已保存')
      return
    }
    if (mode==='preflight' || mode==='trial') {
      report.value=unwrap(await api.dataAccess.inspectJointPreparation(pid,{...p,mode}))
    } else {
      if (mode==='start') {
        submission.value ||= globalThis.crypto?.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
        job.value=unwrap(await api.dataAccess.startJointPreparation(pid,{...p,idempotency_key:submission.value}))
      } else if (mode==='retry') job.value=unwrap(await api.dataAccess.retryJointPreparation(pid,job.value.run_id))
      else job.value=unwrap(await api.dataAccess.jointPreparationStatus(pid,job.value.run_id))
      report.value=job.value
      if (job.value.final_delivery && notifiedRun.value!==job.value.run_id) {
        notifiedRun.value=job.value.run_id
        emit('created',{...job.value.final_delivery,dataset_name:p.name || job.value.final_delivery.table_name})
      }
    }
    active.value='report'
    body.value?.scrollTo({top:0})
  })
}
</script>

<style scoped>
:global(.joint-extraction-modal .ant-modal) { max-width:calc(100vw - 24px); margin:0 auto; padding:0 }
:global(.joint-extraction-modal .ant-modal-content) { display:flex; flex-direction:column; max-height:calc(100dvh - 32px); padding:0; overflow:hidden; border-radius:12px }
:global(.joint-extraction-modal .ant-modal-header) { flex:none; margin:0; padding:18px 48px 16px 20px }
:global(.joint-extraction-modal .ant-modal-body) { display:flex; flex-direction:column; min-height:0 }
:global(.joint-extraction-modal .ant-modal-footer) { flex:none; padding:10px 18px; margin:0; border-top:1px solid var(--color-border) }
.joint-title { display:flex; align-items:center; gap:11px; min-width:0 }
.joint-title > div { min-width:0 }
.title-icon,.node-icon { flex:none; display:inline-grid; place-items:center; border-radius:8px; background:var(--color-accent-soft); color:var(--color-accent) }
.title-icon { width:36px; height:36px; font-size:18px }
.joint-title h3 { font-size:17px; font-weight:600; line-height:1.4; color:var(--text-primary); margin:0 }
.joint-title p { display:flex; gap:6px; align-items:center; line-height:1.5; font-size:12px; color:var(--text-secondary); margin:2px 0 0; font-weight:400 }
.joint-title p strong { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-weight:500 }
.joint-tabs { flex:none; display:flex; justify-content:center; padding:0 14px 12px }
.joint-tabs :deep(.segmented-tabs) { max-width:100% }
.joint-body { min-height:0; height:min(59dvh,590px); overflow:auto; overscroll-behavior:contain; scrollbar-gutter:stable; border-top:1px solid var(--color-border); background:var(--color-background); padding:14px 16px 12px; color:var(--text-primary); font-size:13px }
.joint-loading { display:flex; padding:44px 10px; align-items:center; justify-content:center; gap:10px; color:var(--text-secondary) }
.joint-error { margin:0 0 12px; white-space:pre-wrap; overflow-wrap:anywhere }
.joint-card,.advanced { background:white; border:1px solid var(--color-border); border-radius:8px; padding:14px 16px; margin-bottom:12px }
.section-head { display:flex; align-items:center; justify-content:space-between; gap:8px; margin:0 0 10px }
.section-head h4 { margin:0; font-weight:600; color:var(--text-primary); font-size:14px }
.node-icon { width:30px; height:30px; font-size:15px }
.lineage-list { display:grid; gap:6px }
.lineage-list button { display:flex; text-align:start; align-items:center; gap:10px; border:1px solid var(--color-border); border-radius:6px; padding:8px 10px; background:white; cursor:pointer; font:inherit }
.lineage-list button:hover { border-color:var(--color-accent-border); background:var(--color-accent-soft) }
.lineage-list button > .anticon:last-child { color:var(--text-tertiary); margin-left:auto }
.node-name { display:grid; min-width:0; overflow-wrap:anywhere }
.node-name small,.muted,.filter-bar label span { color:var(--text-secondary); font-size:12px }
.muted { margin:0; line-height:1.6 }
.mapping-row { display:flex; align-items:center; flex-wrap:wrap; gap:8px; overflow-wrap:anywhere; padding:6px 0 }
.lineage-pager { text-align:right }
.filter-bar { display:flex; align-items:flex-end; flex-wrap:wrap; gap:8px; margin:0 0 12px }
.filter-bar label { display:grid; gap:3px; min-width:0; width:clamp(120px,25%,200px); overflow-wrap:anywhere }
.filter-bar label > span { font-weight:500 }
.joint-footer,.footer-actions,.footer-secondary { display:flex; align-items:center; gap:8px }
.joint-footer { flex-wrap:wrap; justify-content:space-between }
.footer-actions { margin-left:auto; flex-wrap:wrap; justify-content:flex-end }
.metrics { display:flex; flex-wrap:wrap; gap:12px 30px; margin:8px 0 }
.metrics div { display:grid; gap:2px }
.metrics small { color:var(--text-secondary); font-size:12px }
.metrics strong { font-size:18px; font-variant-numeric:tabular-nums }
.status-chip { font-size:12px; color:var(--color-neutral-strong); background:var(--color-neutral-soft); border-radius:4px; padding:2px 8px }
.advanced { margin:12px 0 0 }
.advanced summary { cursor:pointer; font-size:12px; color:var(--text-secondary) }
.advanced textarea,.advanced pre { margin:8px 0; font:12px/1.6 ui-monospace,monospace }
.advanced pre { max-height:280px; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere }
.joint-card :deep(.ant-alert) { margin-top:8px }
@media(max-width:650px) {
  :global(.joint-extraction-modal .ant-modal-header) { padding:14px 42px 12px 14px }
  :global(.joint-extraction-modal .ant-modal-footer) { padding:8px }
  .joint-body { height:64dvh; padding:12px }
  .joint-tabs { padding-inline:8px }
  .joint-tabs :deep(.segmented-tabs__item) { min-width:0; padding:0 8px; white-space:nowrap }
  .joint-footer,.footer-actions { gap:4px }
  .joint-footer :deep(.ant-btn) { padding-inline:9px }
  .filter-bar label { flex:1 1 95px }
}
</style>
