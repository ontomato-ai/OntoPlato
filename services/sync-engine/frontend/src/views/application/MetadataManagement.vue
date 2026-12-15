<script setup>
import { computed, h, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useProjectStore } from '@/stores/project'
import { message } from 'ant-design-vue'
import request, { formatApiErrorDetail } from '@/utils/request'
import { readableFeedbackText } from '@/utils/feedbackText.js'
import { formatAppDateTime } from '@/utils/time.js'

const router = useRouter()
const route = useRoute()
const projectStore = useProjectStore()
const currentProjectId = computed(() => Number(route.query.projectId || route.query.project_id || projectStore.currentProjectId || 0) || null)
const emit = defineEmits(['open-target-config', 'open-capability'])

const activeTab = ref('onto')
const loading = ref(false)
const pulling = ref(false)
const pushing = ref(false)
const structureSyncRunId = ref(null)
const structureSyncPollingTimer = ref(null)
const structureSyncPollingErrors = ref(0)
const previewLoading = ref(false)
const confirmVisible = ref(false)
const confirmAction = ref('structure')
const publishPreview = ref(null)
const publishResult = ref(null)
const differenceError = ref('')  // diff 查询错误消息
const differenceNoticeType = ref('error') // error | missingTarget
// 命名空间选择器
const namespaceList = ref([])
const selectedNamespaceId = ref(null)
const namespaceLoading = ref(false)
const searchText = ref('')
const ontoFilter = ref('all') // all | localChg | remoteDiff | localMissing | remoteMissing
const relFilter = ref('all')
const detailVisible = ref(false)
const detailOnto = ref(null)
const relDetailVisible = ref(false)
const detailRel = ref(null)
const logVisible = ref(false)
const postSyncVisible = ref(false)
const descVisible = ref(false)
const datasetDesc = ref('')
const lastSyncDesc = ref('')
const remoteDesc = ref('')

const remoteOntologies = ref([])
const remoteRelations = ref([])
const remoteSummary = ref(null)
const syncLog = ref([])
const operationLoading = ref(false)
const remoteOperations = ref([])
const remoteDataClasses = ref([])
const remoteDataRelations = ref([])
const remoteDataLoading = ref(false)
const operationDetailVisible = ref(false)
const operationDetail = ref(null)
const operationDetailLoading = ref(false)
const lastSyncTime = ref(null)
const version = ref(1)
const versionHistory = ref([])
const verHistoryVisible = ref(false)

// Current local data — populated from diff API
const localOntologies = ref([])
const localRelations = ref([])
const localOntologyDiffs = ref([])
const localRelationDiffs = ref([])

// Last sync snapshots — updated after each successful push
const lastSyncOntos = ref([])
const lastSyncRels = ref([])

function normalizeM3Name(value, fallback = '') {
  let text = String(value || '').trim()
  if (!text) return fallback
  if (text.includes('/')) text = text.split('/').filter(Boolean).pop() || text
  if (text.includes('.')) text = text.split('.').pop() || text
  text = text.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').replace(/_+/g, '_')
  if (!text) text = fallback
  if (/^[0-9]/.test(text)) text = `o_${text}`
  if (['order', 'group', 'select', 'from', 'to', 'where', 'limit', 'values', 'delete', 'update', 'insert', 'create', 'drop'].includes(text)) {
    text = `f_${text}`
  }
  return text
}

// ── Normalize ontology item from API ──
function normOnto(item) {
  // 本体模型 class 对象字段: class_name / class_id / class_alias / attributes / source_table
  // M3 remote 对象字段:      name / id / attrs / table
  const rawAttrs = item.attributes ?? item.attrs
  const attrDetails = Array.isArray(rawAttrs) ? rawAttrs : (item.attrs_detail || item.attributes_detail || [])
  const rawKey = item.m3_class_name || item.name_en || item.class_name || item.name || item.key || item.id || item.class_id || ''
  const displayName = item.class_alias || item.name_zh || item.class_name || item.name || item.key || ''
  return {
    key: normalizeM3Name(rawKey),
    name: displayName,
    rawKey,
    attrs: Array.isArray(rawAttrs) ? rawAttrs.length : (rawAttrs ?? item.attrCount ?? item.attributeCount ?? 0),
    attributes: attrDetails,
    attrs_detail: attrDetails,
    table: item.source_table || item.table || item.tableName || '',
    rows: item.rows ?? item.rowCount ?? null,
  }
}

function withDiff(item, diff) {
  return { ...item, localDiff: diff?.local || null, remoteDiff: diff?.remote || null }
}

function normRel(item) {
  // 本体模型 relation:     name / from / to / desc
  // M3 remote edge type:   name / fromClass / toClass / desc
  return {
    name: item.name || item.relation_name || item.edgeName || item.id || '',
    from: item.from || item.fromClass || item.source || '',
    to: item.to || item.toClass || item.target || '',
    desc: item.desc || item.description || '',
  }
}

// ── Fetch diff from API ──
async function fetchDiff() {
  loading.value = true
  differenceError.value = ''  // clear previous error
  differenceNoticeType.value = 'error'
  try {
    const projectId = currentProjectId.value
    if (!projectId) {
      message.warning('请先选择项目')
      return false
    }

    const res = await request({
      url: '/v1/application/ontology-sync/diff',
      method: 'post',
      params: { project_id: projectId, ...(selectedNamespaceId.value ? { namespace_id: selectedNamespaceId.value } : {}) },
      silentError: true,
    })

    // 防御：res 可能是 error payload（旧版兼容）
    if (res && res.error) {
      throw new Error(formatApiErrorDetail(res.error.detail || res.error, '差异查询返回了错误'))
    }

    const classes = res.classes || res.ontologies || res.onto || {}
    const relations = res.relations || res.rels || {}
    remoteSummary.value = res.remote_summary || null

    // Map diff results: added/unchanged/modified → local, removed → remote only
    const addedOntos = (classes.added || []).map(item => withDiff(normOnto(item), {
      remote: { text: '待新增', color: '#16A34A', detail: '远端 M3 当前没有此对象结构' },
      local: { text: '+ 本地新增', color: '#16A34A', detail: '本地模型中新增' },
    }))
    const modifiedPairs = (classes.modified || [])
    const modifiedOntos = modifiedPairs.map(item => withDiff(normOnto(item.local || item), {
      remote: { text: '待更新', color: '#D97706', detail: '本地与远端对象结构不一致' },
      local: { text: '结构变更', color: '#D97706', detail: '本地结构较远端有变化' },
    }))
    const unchangedOntos = (classes.unchanged || []).map(item => withDiff(normOnto(item), null))
    const removedOntos = (classes.removed || []).map(item => withDiff(normOnto(item), {
      remote: { text: '本地缺失', color: '#DC2626', detail: '远端存在但本地模型已无此对象' },
    }))
    const modifiedRemoteOntos = modifiedPairs
      .map(item => item.remote ? withDiff(normOnto(item.remote), {
        remote: { text: '远端旧结构', color: '#D97706', detail: '远端将被本地结构覆盖' },
      }) : null)
      .filter(Boolean)

    localOntologies.value = [...addedOntos, ...modifiedOntos, ...unchangedOntos]
    remoteOntologies.value = [...modifiedRemoteOntos, ...removedOntos]
    localOntologyDiffs.value = [...addedOntos, ...modifiedOntos]

    const addedRels = (relations.added || []).map(item => withDiff(normRel(item), {
      remote: { text: '待新增', color: '#16A34A', detail: '远端 M3 当前没有此关系类型' },
      local: { text: '+ 本地新增', color: '#16A34A', detail: '本地模型中新增' },
    }))
    const modifiedRelPairs = (relations.modified || [])
    const modifiedRels = modifiedRelPairs.map(item => withDiff(normRel(item.local || item), {
      remote: { text: '待更新', color: '#D97706', detail: '本地与远端关系类型不一致' },
      local: { text: '结构变更', color: '#D97706', detail: '本地关系定义较远端有变化' },
    }))
    const unchangedRels = (relations.unchanged || []).map(item => withDiff(normRel(item), null))
    const removedRels = (relations.removed || []).map(item => withDiff(normRel(item), {
      remote: { text: '本地缺失', color: '#DC2626', detail: '远端存在但本地模型已无此关系类型' },
    }))
    const modifiedRemoteRels = modifiedRelPairs
      .map(item => item.remote ? withDiff(normRel(item.remote), {
        remote: { text: '远端旧结构', color: '#D97706', detail: '远端将被本地关系定义覆盖' },
      }) : null)
      .filter(Boolean)

    localRelations.value = [...addedRels, ...modifiedRels, ...unchangedRels]
    remoteRelations.value = [...modifiedRemoteRels, ...removedRels]
    localRelationDiffs.value = [...addedRels, ...modifiedRels]

    lastSyncTime.value = res.last_sync_time || res.lastSyncTime || new Date().toISOString()
    if (res.dataset_desc || res.datasetDesc) datasetDesc.value = res.dataset_desc || res.datasetDesc
    if (res.remote_desc || res.remoteDesc) remoteDesc.value = res.remote_desc || res.remoteDesc
    if (res.last_sync_desc || res.lastSyncDesc) lastSyncDesc.value = res.last_sync_desc || res.lastSyncDesc
    if (res.version != null) version.value = res.version

    // Update last sync snapshots from diff result if provided
    if (classes.unchanged && classes.modified) {
      lastSyncOntos.value = [...unchangedOntos, ...modifiedRemoteOntos].map(o => ({
        key: o.key, attrs: o.attrs, rows: o.rows, attributes: o.attributes, attrs_detail: o.attrs_detail,
      }))
    }
    if (relations.unchanged && relations.modified) {
      lastSyncRels.value = [...unchangedRels, ...modifiedRemoteRels]
    }

    syncLog.value.unshift({
      id: Date.now(),
      action: 'pull',
      time: lastSyncTime.value,
      text: `刷新 ${localOntologies.value.length} 本体, ${localRelations.value.length} 关系`,
    })
    return true
  } catch (err) {
    console.error('fetchDiff error:', err)
    const msg = err?.response?.data?.message || err?.message || '网络错误'
    differenceError.value = readableFeedbackText(msg)
    differenceNoticeType.value = isMissingM3TargetMessage(msg) ? 'missingTarget' : 'error'
    if (differenceNoticeType.value !== 'missingTarget') {
      message.error(`获取差异数据失败: ${  msg}`)
    }
    localOntologies.value = []
    localRelations.value = []
    remoteOntologies.value = []
    remoteRelations.value = []
    localOntologyDiffs.value = []
    localRelationDiffs.value = []
    remoteSummary.value = null
    return false
  } finally {
    loading.value = false
  }
}

function isMissingM3TargetMessage(msg) {
  return String(msg || '').includes('当前项目没有可用的 M3 发布目标')
}

function goProjectDataAccessSettings() {
  emit('open-target-config')
}

// ── 汇总变更 ──
function summarizeDetail(detail) {
  if (!detail?.length) return ''
  const m = {}
  detail.forEach(d => { m[d.type] = (m[d.type]||0) + 1 })
  return Object.entries(m).map(([k,v])=>`${k} ${v} 项`).join('，')
}

// ── 构建变更明细 ──
function buildSyncDetail() {
  const items = []
  for (const o of localOntologies.value) {
    const d = remoteDiffMap.value[o.key]
    if (d) items.push({ type: d.text==='待新增'?'新增到远端':d.text==='本地缺失'?'从远端删除':'更新', name:o.name, detail:d.text })
  }
  for (const o of remoteOntologies.value) {
    if (!localOntologies.value.find(l=>l.key===o.key)) items.push({ type:'远端独有', name:o.name, detail:'本地缺失，同步后需补全' })
  }
  for (const r of localRelations.value) {
    const d = remoteRelDiffMap.value[r.name]
    if (d) items.push({ type: d.text==='待新增'?'新增到远端':'更新', name:`关系:${r.name}`, detail:d.text })
  }
  for (const r of remoteRelations.value) {
    if (!localRelations.value.find(l=>l.name===r.name)) items.push({ type:'远端独有', name:`关系:${r.name}`, detail:'本地缺失' })
  }
  return items
}

// ── 差异计算（本地 vs 上次同步） ──
const localDiffMap = computed(() => {
  const m = {}
  for (const o of localOntologyDiffs.value) {
    if (o.localDiff) m[o.key] = o.localDiff
  }
  return m
})
const localRelDiffMap = computed(() => {
  const m = {}
  for (const r of localRelationDiffs.value) {
    if (r.localDiff) m[r.name] = r.localDiff
  }
  return m
})

// ── 差异计算（本地 vs 远端） ──
const remoteDiffMap = computed(() => {
  const m = {}
  for (const o of localOntologies.value) {
    if (o.remoteDiff) m[o.key] = o.remoteDiff
  }
  for (const r of remoteOntologies.value) {
    if (r.remoteDiff) m[r.key] = r.remoteDiff
  }
  return m
})
const remoteRelDiffMap = computed(() => {
  const m = {}
  for (const r of localRelations.value) {
    if (r.remoteDiff) m[r.name] = r.remoteDiff
  }
  for (const r of remoteRelations.value) {
    if (r.remoteDiff) m[r.name] = r.remoteDiff
  }
  return m
})

// ── 表格数据 ──
const ontoData = computed(() => {
  const q = searchText.value.toLowerCase()
  const lMap = new Map(localOntologies.value.map(o=>[o.key,o]))
  const merged = localOntologies.value.map(o=>{
    const ld = localDiffMap.value[o.key]
    const rd = remoteDiffMap.value[o.key]
    const hr = remoteOntologies.value.find(r=>r.key===o.key)
    return { ...o, remoteAttrs:hr?.attrs??null, remoteRows:hr?.rows??null, localDiff:ld, remoteDiff:rd, isRemoteOnly:false, hasDiff:!!(ld||rd) }
  })
  for (const r of remoteOntologies.value) {
    if (!lMap.has(r.key)) {
      merged.push({ key:r.key, name:r.name, attrs:null, rows:null, table:null, remoteAttrs:r.attrs, remoteRows:r.rows, localDiff:null, remoteDiff:{ text:'本地缺失', color:'#DC2626', detail:`远端有 ${r.attrs} 属性` }, isRemoteOnly:true, hasDiff:true })
    }
  }
  let list = merged
  if (q) list = list.filter(o=>o.name.includes(q)||o.key.toLowerCase().includes(q))
  if (ontoFilter.value==='localChg') return list.filter(o=>o.localDiff)
  if (ontoFilter.value==='remoteDiff') return list.filter(o=>o.remoteDiff)
  if (ontoFilter.value==='localMissing') return list.filter(o=>o.isRemoteOnly)
  if (ontoFilter.value==='remoteMissing') return list.filter(o=>o.remoteDiff?.text==='待新增')
  return list
})
const relData = computed(() => {
  const lMap = new Map(localRelations.value.map(r=>[r.name,r]))
  const merged = localRelations.value.map(r=>{
    const rd = remoteRelDiffMap.value[r.name]
    const ld = localRelDiffMap.value[r.name]
    const hr = remoteRelations.value.find(rr=>rr.name===r.name)
    return { ...r, remoteFrom:hr?.from??null, remoteTo:hr?.to??null, remoteDesc:hr?.desc??null, remoteDiff:rd, localDiff:ld, isRemoteOnly:false, hasDiff:!!(ld||rd) }
  })
  for (const r of remoteRelations.value) {
    if (!lMap.has(r.name)) {
      merged.push({ name:r.name, from:null, to:null, desc:null, remoteFrom:r.from, remoteTo:r.to, remoteDesc:r.desc, remoteDiff:{ text:'本地缺失', color:'#DC2626' }, localDiff:null, isRemoteOnly:true, hasDiff:true })
    }
  }
  const list = merged
  if (relFilter.value==='localChg') return list.filter(r=>r.localDiff)
  if (relFilter.value==='remoteDiff') return list.filter(r=>r.remoteDiff)
  if (relFilter.value==='localMissing') return list.filter(r=>r.isRemoteOnly)
  if (relFilter.value==='remoteMissing') return list.filter(r=>r.remoteDiff?.text==='待新增')
  return list
})

// ── 统计 ──
const ontoStats = computed(()=>{
  const all = localOntologies.value
  const remoteOnly = remoteOntologies.value.filter(r=>!all.find(o=>o.key===r.key)).length
  const missing = all.filter(o=>remoteDiffMap.value[o.key]?.text==='待新增').length
  return {
    total: all.length + remoteOnly,
    localChg: all.filter(o=>localDiffMap.value[o.key]).length,
    remoteChg: all.filter(o=>remoteDiffMap.value[o.key]).length,
    localMissing: remoteOnly,
    remoteMissing: missing
  }
})
const relStats = computed(()=>{
  const remoteOnly = remoteRelations.value.filter(r=>!localRelations.value.find(l=>l.name===r.name)).length
  const missing = localRelations.value.filter(r=>remoteRelDiffMap.value[r.name]?.text==='待新增').length
  return {
    total: localRelations.value.length + remoteOnly,
    localChg: localRelations.value.filter(r=>localRelDiffMap.value[r.name]).length,
    remoteChg: localRelations.value.filter(r=>remoteRelDiffMap.value[r.name]).length,
    localMissing: remoteOnly,
    remoteMissing: missing
  }
})

const selectedNamespace = computed(() => namespaceList.value.find(ns => Number(ns.id) === Number(selectedNamespaceId.value)))
const selectedNamespaceName = computed(() => selectedNamespace.value?.name || '')
const localDiffCount = computed(()=>Object.keys(localDiffMap.value).length+Object.keys(localRelDiffMap.value).length)
const remoteDiffCount = computed(()=>Object.keys(remoteDiffMap.value).length+Object.keys(remoteRelDiffMap.value).length)
const structureDiffCount = computed(()=>localDiffCount.value + remoteDiffCount.value)
const hasChanges = computed(()=>structureDiffCount.value > 0)
const remoteSummaryText = computed(() => {
  const summary = remoteSummary.value
  if (!summary) return ''
  if (summary.namespace_empty) {
    return `远端 M3 命名空间 ${summary.namespace || '-'} 暂无对象结构，本次会按本地本体进行首次结构同步。`
  }
  const incomplete = summary.schema_complete === false || summary.relation_schema_complete === false
  return `远端 M3 已读取 ${summary.class_count || 0} 个对象、${summary.relation_type_count || 0} 个关系类型${incomplete ? '，部分远端详情不可读，已按名称匹配避免误判' : ''}。`
})

function openDetail(record) { detailOnto.value=record; detailVisible.value=true }
function buildAttrDiff(ontoKey) {
  // Use actual attribute data from ontology objects if available
  const localO = localOntologies.value.find(o => o.key === ontoKey)
  const remoteO = remoteOntologies.value.find(o => o.key === ontoKey)
  const lastO = lastSyncOntos.value.find(o => o.key === ontoKey)
  const items = []

  // If the ontology has detailed attributes array, use it; otherwise show summary
  const localAttrs = localO?.attributes || localO?.attrs_detail || []
  const remoteAttrs = remoteO?.attributes || remoteO?.attrs_detail || []
  const lastAttrs = lastO?.attributes || lastO?.attrs_detail || []

  if (localAttrs.length || remoteAttrs.length || lastAttrs.length) {
    const lNames = new Set(localAttrs.map(a => a.name || a.field))
    const rNames = new Set(remoteAttrs.map(a => a.name || a.field))
    for (const a of localAttrs) {
      const aname = a.name || a.field
      const ra = remoteAttrs.find(x => (x.name || x.field) === aname)
      const sa = lastAttrs.find(x => (x.name || x.field) === aname)
      items.push({
        name: aname, label: a.label || aname, type: a.type,
        localPK: a.pk || a.is_pk, localReq: a.required || a.is_required,
        remotePK: ra?.pk ?? ra?.is_pk ?? null, remoteReq: ra?.required ?? ra?.is_required ?? null, remoteType: ra?.type ?? null,
        syncPK: sa?.pk ?? sa?.is_pk ?? null, syncReq: sa?.required ?? sa?.is_required ?? null, syncType: sa?.type ?? null,
        status: !ra ? 'added' : (a.type !== ra.type || (a.pk || a.is_pk) !== (ra.pk || ra.is_pk) || (a.required || a.is_required) !== (ra.required || ra.is_required)) ? 'mod' : 'same',
        syncStatus: !sa ? 'added' : (a.type !== sa.type || (a.pk || a.is_pk) !== (sa.pk || sa.is_pk) || (a.required || a.is_required) !== (sa.required || sa.is_required)) ? 'mod' : 'same',
      })
    }
    for (const a of remoteAttrs) {
      const aname = a.name || a.field
      if (!lNames.has(aname)) {
        items.push({ name: aname, label: a.label || aname, type: null, localPK: null, localReq: null, remotePK: a.pk || a.is_pk, remoteReq: a.required || a.is_required, remoteType: a.type, syncPK: null, syncReq: null, syncType: null, status: 'deleted', syncStatus: 'same' })
      }
    }
  }
  return items
}
function tagCls(s) { return s==='added'?'added':s==='mod'?'modified':s==='deleted'?'deleted':'same' }

// ── Attribute summary for ontology ──
function getAttrSummary(ontoKey) {
  const localO = localOntologies.value.find(o => o.key === ontoKey)
  const remoteO = remoteOntologies.value.find(o => o.key === ontoKey)
  return {
    localCount: localO?.attrs ?? 0,
    remoteCount: remoteO?.attrs ?? 0,
    hasDetail: !!(localO?.attributes?.length || localO?.attrs_detail?.length),
  }
}


// ── 列 ──
const ontoCols = [
  { title:'本体名称', dataIndex:'name', width:140, sorter:(a,b)=>a.name.localeCompare(b.name,'zh') },
  { title:'本地属性', dataIndex:'attrs', width:80, align:'center', sorter:(a,b)=>(a.attrs||0)-(b.attrs||0), customRender:({text})=>text!=null?text:'-' },
  { title:'远端属性', key:'remoteAttrs', width:80, align:'center', customRender:({record})=>record.remoteAttrs!=null?record.remoteAttrs:'-' },
  { title:'本地变更', key:'localDiff', width:140, customRender:({record})=>record.localDiff?h('span',{style:{fontSize:'12px',color:record.localDiff.color}},record.localDiff.text):'-' },
  { title:'远端差异', key:'remoteDiff', width:140, customRender:({record})=>record.remoteDiff?h('span',{style:{fontSize:'12px',color:record.remoteDiff.color}},record.remoteDiff.text):'-' },
  { title:'远端数据量', dataIndex:'rows', width:110, align:'right', customRender:({text})=>text!=null?fmt(text):'未获取' },
  { title:'操作', key:'action', width:80, align:'center', customRender:({record})=>h('a',{onClick:()=>openDetail(record),style:{fontSize:'12px',cursor:'pointer'}},'详情') },
]
const relCols = [
  { title:'关系名', dataIndex:'name', width:180 },
  { title:'源本体', dataIndex:'from', width:90 },
  { title:'目标本体', dataIndex:'to', width:90 },
  { title:'描述', dataIndex:'desc', width:140, ellipsis:true },
  { title:'本地变更', key:'localDiff', width:90, customRender:({record})=>record.localDiff?h('span',{style:{fontSize:'12px',color:record.localDiff.color}},record.localDiff.text):'-' },
  { title:'远端差异', key:'remoteDiff', width:90, customRender:({record})=>record.remoteDiff?h('span',{style:{fontSize:'12px',color:record.remoteDiff.color}},record.remoteDiff.text):'-' },
  { title:'操作', key:'action', width:80, align:'center', customRender:({record})=>h('a',{onClick:()=>{detailRel.value=record;relDetailVisible.value=true},style:{fontSize:'12px',cursor:'pointer'}},'详情') },
]

const operationCols = [
  { title:'操作ID', dataIndex:'operation_code', width:130 },
  { title:'操作', dataIndex:'operation_name', width:140 },
  { title:'命名空间', dataIndex:'namespace_name', width:110, customRender:({text})=>text||'-' },
  { title:'目标', dataIndex:'target_name', width:120, customRender:({text})=>text||'-' },
  { title:'风险', dataIndex:'risk_level', width:70 },
  { title:'状态', dataIndex:'status', width:80 },
  { title:'摘要', key:'summary', ellipsis:true, customRender:({record})=>formatOperationSummary(record) },
  { title:'时间', dataIndex:'created_at', width:150, customRender:({text})=>fmtTime(text) },
  { title:'操作', key:'action', width:130, align:'center', customRender:({record})=>h('div',{style:{display:'flex',gap:'8px',justifyContent:'center'}},[
    h('a',{onClick:()=>openOperationDetail(record),style:{fontSize:'12px',cursor:'pointer'}},'详情'),
    record.preview_text ? h('a',{onClick:()=>downloadOperationPreview(record),style:{fontSize:'12px',cursor:'pointer'}},'下载') : null,
  ]) },
]


const remoteDataCols = [
  { title:'对象类', dataIndex:'name', width:180 },
  { title:'字段数', dataIndex:'field_count', width:90, align:'center' },
  { title:'别名', dataIndex:'alias', width:160, customRender:({text})=>text||'-' },
  { title:'数据量', key:'count', width:90, align:'right', customRender:()=>'-' },
  { title:'操作', key:'action', width:80, align:'center', customRender:({record})=>h('a',{onClick:()=>router.push({ name:'project-application-preview', query:{ class: record.name, namespaceId: selectedNamespaceId.value } }),style:{fontSize:'12px',cursor:'pointer'}},'预览') },
]

const remoteRelationDataCols = [
  { title:'关系类型', dataIndex:'name', width:180 },
  { title:'源对象', dataIndex:'from', width:120, customRender:({text})=>text||'-' },
  { title:'目标对象', dataIndex:'to', width:120, customRender:({text})=>text||'-' },
  { title:'数据量', key:'count', width:90, align:'right', customRender:()=>'-' },
]

function formatOperationSummary(record) {
  const s = record?.summary || {}
  if (record?.operation_type === 'm3_structure_publish') return `对象 ${s.created ?? s.class_created ?? s.class_total ?? 0}，失败 ${s.failed ?? s.class_failed ?? 0}`
  return record?.error_message || '-'
}
const pag = { pageSize:12, showTotal:t=>`${t} 条`, size:'small' }

function fmt(n) { if (!n) return '0'; return n>=10000?`${(n/10000).toFixed(1)}万`:n>=1000?`${(n/1000).toFixed(1)}K`:n.toLocaleString() }
function fmtTime(iso) { return iso ? formatAppDateTime(iso) : '-' }


const previewTitle = computed(() => '同步目标结构预览')
const previewSummary = computed(() => publishPreview.value?.summary || {})
const previewContentText = computed(() => publishPreview.value?.text_content || '')
const previewDownloadName = computed(() => publishPreview.value?.filename || 'ontology-structure.json')
const previewRelationLabel = computed(() => '待同步关系类型')
function downloadPreviewContent() {
  if (!previewContentText.value) return
  const blob = new Blob([previewContentText.value], { type: publishPreview.value?.content_type || 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = previewDownloadName.value
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

async function openPublishConfirm(action) {
  const projectId = currentProjectId.value
  if (!projectId) { message.warning('请先选择项目'); return }
  if (!hasChanges.value) { message.info('无变更'); return }
  confirmAction.value = action
  previewLoading.value = true
  confirmVisible.value = true
  publishPreview.value = null
  try {
    const res = await request({
      url: '/v1/application/ontology-sync/preview',
      method: 'get',
      params: { project_id: projectId, ...(selectedNamespaceId.value ? { namespace_id: selectedNamespaceId.value } : {}) },
    })
    publishPreview.value = res?.data || res || {}
  } catch (err) {
    confirmVisible.value = false
    message.error(`同步预览生成失败: ${  err?.message || err?.response?.data?.detail || '网络错误'}`)
  } finally {
    previewLoading.value = false
  }
}

async function confirmPublish() {
  try {
    await doPush()
    confirmVisible.value = false
  } catch (err) {
    // 子函数已展示错误，保留弹窗方便用户继续查看预览
  }
}

// ── 操作 ──
async function doPull() {
  pulling.value = true
  try {
    if (await fetchDiff()) message.success('拉取完成')
  } catch (err) {
    console.error('doPull error:', err)
    message.error(`拉取失败: ${  err?.message || '网络错误'}`)
  } finally {
    pulling.value = false
  }
}

async function doPush() {
  if (!hasChanges.value) { message.info('无变更'); return }
  pushing.value = true
  try {
    const projectId = currentProjectId.value
    if (!projectId) { pushing.value = false; message.warning('请先选择项目'); return }
    const res = await request({
      url: '/v1/application/onn-sync-runs',
      method: 'post',
      data: {
        steps: ['ontology'],
        run_mode: 'single_step',
        namespace_id: selectedNamespaceId.value,
      },
      params: { project_id: projectId },
    })
    const payload = res?.data || res || {}
    if (!payload.id) throw new Error('结构同步未返回可跟踪的运行记录')
    structureSyncRunId.value = payload.id
    structureSyncPollingErrors.value = 0
    syncLog.value.unshift({
      id: Date.now(),
      action: 'push',
      time: new Date().toISOString(),
      text: `结构同步已开始：${payload.run_code || `#${payload.id}`}`,
    })
    message.success('结构同步已开始，离开当前页面不会中断任务')
    scheduleStructureSyncPoll(projectId, payload.id, 0)
    return payload
  } catch (err) {
    pushing.value = false
    console.error('doPush error:', err)
    message.error(`结构同步创建失败: ${  err?.message || err?.response?.data?.detail || '网络错误'}`)
    throw err
  }
}

function clearStructureSyncPolling() {
  if (structureSyncPollingTimer.value) {
    window.clearTimeout(structureSyncPollingTimer.value)
    structureSyncPollingTimer.value = null
  }
}

function scheduleStructureSyncPoll(projectId, runId, delay = 1200) {
  clearStructureSyncPolling()
  structureSyncPollingTimer.value = window.setTimeout(() => pollStructureSyncRun(projectId, runId), delay)
}

async function pollStructureSyncRun(projectId, runId) {
  if (structureSyncRunId.value !== runId) return
  try {
    const res = await request({
      url: `/v1/application/onn-sync-runs/${runId}/progress`,
      method: 'get',
      params: { project_id: projectId },
      silentError: true,
    })
    const payload = res?.data || res || {}
    const status = String(payload.status || '').toLowerCase()
    structureSyncPollingErrors.value = 0
    if (['pending', 'running'].includes(status)) {
      scheduleStructureSyncPoll(projectId, runId)
      return
    }

    clearStructureSyncPolling()
    structureSyncRunId.value = null
    pushing.value = false
    const ontologyStep = (payload.steps || []).find(step => step.step_key === 'ontology') || {}
    const result = ontologyStep.result_payload || {}
    const summary = result.summary || {}
    if (!['completed', 'partially_completed'].includes(status)) {
      message.error(ontologyStep.error_message || payload.error_message || '结构同步失败')
      await Promise.allSettled([fetchDiff(), loadOperations()])
      return
    }

    publishResult.value = {
      type: 'structure',
      title: '结构同步完成',
      namespace: result.namespace || selectedNamespaceId.value,
      status,
      summary,
      operationId: result.operation_id,
      operationCode: result.operation_code,
    }
    syncLog.value.unshift({
      id: Date.now(),
      action: 'push',
      time: new Date().toISOString(),
      text: `结构同步完成：对象 ${summary.created ?? summary.class_created ?? summary.class_total ?? summary.class_count ?? 0}，关系 ${summary.relationship_count ?? summary.added_relationship_count ?? 0}`,
    })
    message.success('结构同步完成')
    postSyncVisible.value = true
    await Promise.allSettled([fetchDiff(), loadOperations(), loadRemoteDataClasses()])
  } catch (err) {
    if (structureSyncRunId.value !== runId) return
    structureSyncPollingErrors.value += 1
    if (structureSyncPollingErrors.value <= 3) {
      scheduleStructureSyncPoll(projectId, runId, 2500)
      return
    }
    clearStructureSyncPolling()
    structureSyncRunId.value = null
    pushing.value = false
    message.error(`结构同步进度读取失败: ${err?.message || '请到运行历史查看真实结果'}`)
  }
}


// ── 加载命名空间列表 ──
async function loadNamespaces() {
  const projectId = currentProjectId.value
  if (!projectId) return
  namespaceLoading.value = true
  try {
    const res = await request({ url: `/v1/projects/${projectId}/namespaces`, method: 'get' })
    namespaceList.value = res?.items || []
    // 自动选中默认
    const def = namespaceList.value.find(n => n.is_default)
    if (def && !selectedNamespaceId.value) {
      selectedNamespaceId.value = def.id
    }
  } catch (e) {
    // 静默
  } finally {
    namespaceLoading.value = false
  }
}

async function openOperationDetail(record) {
  const projectId = currentProjectId.value
  if (!projectId || !record?.id) return
  operationDetailVisible.value = true
  operationDetailLoading.value = true
  operationDetail.value = null
  try {
    const res = await request({
      url: `/v1/application/ontology-sync/operations/${record.id}`,
      method: 'get',
      params: { project_id: projectId },
    })
    operationDetail.value = res?.data || res || {}
  } catch (err) {
    message.error(`操作详情加载失败: ${  err?.message || '网络错误'}`)
    operationDetailVisible.value = false
  } finally {
    operationDetailLoading.value = false
  }
}

function downloadOperationPreview(record) {
  const projectId = currentProjectId.value
  if (!projectId || !record?.id) return
  const url = `/api/v1/application/ontology-sync/operations/${record.id}/preview-file?project_id=${projectId}`
  const a = document.createElement('a')
  a.href = url
  a.download = record.preview_filename || `${record.operation_code || 'operation-preview'}.txt`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

async function loadRemoteDataClasses() {
  const projectId = currentProjectId.value
  if (!projectId || !selectedNamespaceId.value) return
  remoteDataLoading.value = true
  try {
    const res = await request({
      url: `/v1/projects/${projectId}/m3/preview/classes`,
      method: 'get',
      params: { namespace_id: selectedNamespaceId.value },
    })
    remoteDataClasses.value = res?.classes || res?.data?.classes || []
    remoteDataRelations.value = relData.value || []
  } catch (err) {
    console.error('loadRemoteDataClasses error:', err)
    remoteDataClasses.value = []
  } finally {
    remoteDataLoading.value = false
  }
}

async function loadOperations() {
  const projectId = currentProjectId.value
  if (!projectId) return
  operationLoading.value = true
  try {
    const res = await request({
      url: '/v1/application/ontology-sync/operations',
      method: 'get',
      params: { project_id: projectId, ...(selectedNamespaceId.value ? { namespace_id: selectedNamespaceId.value } : {}) },
    })
    remoteOperations.value = res?.data?.items || res?.items || []
  } catch (err) {
    console.error('loadOperations error:', err)
  } finally {
    operationLoading.value = false
  }
}

onMounted(() => {
  loadNamespaces().then(() => { fetchDiff(); loadOperations(); loadRemoteDataClasses() })
})

onBeforeUnmount(clearStructureSyncPolling)
</script>

<template>
  <div class="ontology-sync-page">
    <header class="ontology-sync-header">
      <div>
        <span>ONN / M3</span>
        <h2>
          本体同步
        </h2>
      </div>
      <div class="ontology-sync-actions">
        <a-button
          :loading="pulling"
          @click="doPull"
        >
          拉取差异
        </a-button>
        <a-button
          type="primary"
          :loading="pushing"
          :disabled="!hasChanges"
          @click="openPublishConfirm('structure')"
        >
          同步结构
        </a-button>
      </div>
    </header>

    <div
      v-if="loading"
      style="text-align:center;padding:40px;color:#94A3B8"
    >
      <a-spin />
      <p style="margin-top:8px">
        正在加载差异数据...
      </p>
    </div>

    <div
      v-else-if="differenceError"
      :class="['diff-notice', differenceNoticeType === 'missingTarget' ? 'diff-notice-info' : 'diff-notice-error']"
    >
      <div style="display:flex;align-items:flex-start;gap:8px">
        <span class="diff-notice-icon">⚠</span>
        <div>
          <div class="diff-notice-title">
            {{ differenceNoticeType === 'missingTarget' ? '需要配置 M3 发布目标' : '差异查询失败' }}
          </div>
          <div class="diff-notice-body">
            {{ differenceError }}
          </div>
          <button
            v-if="differenceNoticeType === 'missingTarget'"
            class="diff-notice-action"
            type="button"
            @click="goProjectDataAccessSettings"
          >
            配置 ONN 目标
          </button>
        </div>
      </div>
    </div>

    <template v-else>
      <section class="ontology-sync-summary">
        <div class="ontology-sync-namespace-compact">
          <span class="ontology-sync-summary-label">命名空间</span>
          <a-select
            v-model:value="selectedNamespaceId"
            class="ontology-sync-namespace-select"
            :loading="namespaceLoading"
            :disabled="namespaceLoading || namespaceList.length === 0"
            placeholder="选择命名空间"
            @change="() => { fetchDiff(); loadOperations(); loadRemoteDataClasses() }"
          >
            <a-select-option
              v-for="ns in namespaceList"
              :key="ns.id"
              :value="ns.id"
            >
              {{ ns.display_name || ns.name }}
            </a-select-option>
          </a-select>
        </div>
        <div class="ontology-sync-metrics-compact">
          <span class="ontology-sync-metric-chip">
            <em>本体结构</em>
            <strong>{{ ontoStats.total }}</strong>
          </span>
          <span class="ontology-sync-metric-chip">
            <em>关系定义</em>
            <strong>{{ relStats.total }}</strong>
          </span>
          <span class="ontology-sync-metric-chip">
            <em>结构差异</em>
            <strong>{{ structureDiffCount }}</strong>
          </span>
          <span class="ontology-sync-metric-chip ontology-sync-metric-chip-wide">
            <em>最近刷新</em>
            <strong>{{ lastSyncTime ? fmtTime(lastSyncTime) : '-' }}</strong>
          </span>
        </div>
      </section>

      <div
        v-if="remoteSummaryText"
        class="ontology-sync-inline-note"
      >
        {{ remoteSummaryText }}
      </div>

      <div class="ontology-sync-card">
        <a-tabs
          v-model:active-key="activeTab"
          size="small"
        >
          <a-tab-pane key="onto">
            <template #tab>
              本体结构<span
                v-if="remoteDiffCount"
                class="tab-num"
              >{{ ontoStats.remoteChg }}</span>
            </template>
            <div class="toolbar">
              <a-input-search
                v-model:value="searchText"
                placeholder="搜索本体名称或路径"
                style="width:240px"
                size="small"
                allow-clear
              />
              <span class="stat">共 {{ ontoStats.total }} 个本体</span>
              <span
                v-if="ontoStats.localChg"
                class="stat sep"
              >本地变更 {{ ontoStats.localChg }}</span>
              <span
                v-if="ontoStats.remoteChg"
                class="stat sep"
              >远端差异 {{ ontoStats.remoteChg }}</span>
              <span
                v-if="ontoStats.localMissing"
                class="stat sep"
                style="color:#DC2626"
              >本地缺失 {{ ontoStats.localMissing }}</span>
              <span
                v-if="ontoStats.remoteMissing"
                class="stat sep"
                style="color:#DC2626"
              >远端缺失 {{ ontoStats.remoteMissing }}</span>
              <a-radio-group
                v-model:value="ontoFilter"
                size="small"
                style="margin-left:auto"
              >
                <a-radio-button value="all">
                  全部
                </a-radio-button>
                <a-radio-button
                  value="localChg"
                  :disabled="!ontoStats.localChg"
                >
                  本地变更
                </a-radio-button>
                <a-radio-button
                  value="remoteDiff"
                  :disabled="!ontoStats.remoteChg"
                >
                  远端差异
                </a-radio-button>
                <a-radio-button
                  value="localMissing"
                  :disabled="!ontoStats.localMissing"
                >
                  本地缺失
                </a-radio-button>
                <a-radio-button
                  value="remoteMissing"
                  :disabled="!ontoStats.remoteMissing"
                >
                  远端缺失
                </a-radio-button>
              </a-radio-group>
            </div>
            <a-table
              :data-source="ontoData"
              :columns="ontoCols"
              :pagination="pag"
              :row-key="r=>r.key"
              size="small"
              :scroll="{ x: 760, y: 400 }"
              :row-class-name="(r)=>r.isRemoteOnly?'remote-only-row':r.hasDiff?'diff-row':''"
            />
          </a-tab-pane>
          <a-tab-pane key="rel">
            <template #tab>
              关系定义<span
                v-if="relStats.total"
                class="tab-num"
              >{{ relStats.total }}</span>
            </template>
            <div class="toolbar">
              <span class="stat">共 {{ relStats.total }} 个关系</span>
              <span
                v-if="relStats.localChg"
                class="stat sep"
              >本地变更 {{ relStats.localChg }}</span>
              <span
                v-if="relStats.remoteChg"
                class="stat sep"
              >远端差异 {{ relStats.remoteChg }}</span>
              <span
                v-if="relStats.localMissing"
                class="stat sep"
                style="color:#DC2626"
              >本地缺失 {{ relStats.localMissing }}</span>
              <span
                v-if="relStats.remoteMissing"
                class="stat sep"
                style="color:#DC2626"
              >远端缺失 {{ relStats.remoteMissing }}</span>
              <a-radio-group
                v-model:value="relFilter"
                size="small"
                style="margin-left:auto"
              >
                <a-radio-button value="all">
                  全部
                </a-radio-button>
                <a-radio-button
                  value="localChg"
                  :disabled="!relStats.localChg"
                >
                  本地变更
                </a-radio-button>
                <a-radio-button
                  value="remoteDiff"
                  :disabled="!relStats.remoteChg"
                >
                  远端差异
                </a-radio-button>
                <a-radio-button
                  value="localMissing"
                  :disabled="!relStats.localMissing"
                >
                  本地缺失
                </a-radio-button>
                <a-radio-button
                  value="remoteMissing"
                  :disabled="!relStats.remoteMissing"
                >
                  远端缺失
                </a-radio-button>
              </a-radio-group>
            </div>
            <a-table
              :data-source="relData"
              :columns="relCols"
              :pagination="pag"
              :row-key="r=>r.name"
              size="small"
              :scroll="{ x: 760, y: 400 }"
              :row-class-name="(r)=>r.isRemoteOnly?'remote-only-row':r.hasDiff?'diff-row':''"
            />
          </a-tab-pane>
          <a-tab-pane key="remote-data">
            <template #tab>
              远端数据<span
                v-if="remoteDataClasses.length"
                class="tab-num"
              >{{ remoteDataClasses.length }}</span>
            </template>
            <div class="toolbar">
              <span class="stat">对象类 {{ remoteDataClasses.length }} 个 / 关系 {{ remoteDataRelations.length }} 个</span>
              <a-button
                size="small"
                style="margin-left:auto"
                :loading="remoteDataLoading"
                @click="loadRemoteDataClasses"
              >
                刷新
              </a-button>
            </div>
            <div class="remote-section-title">
              对象数据
            </div>
            <a-table
              :data-source="remoteDataClasses"
              :columns="remoteDataCols"
              :pagination="pag"
              :row-key="r=>r.name"
              size="small"
              :loading="remoteDataLoading"
              :scroll="{ x: 620, y: 220 }"
            />
            <div
              class="remote-section-title"
              style="margin-top:12px"
            >
              关系数据
            </div>
            <a-table
              :data-source="remoteDataRelations"
              :columns="remoteRelationDataCols"
              :pagination="pag"
              :row-key="r=>r.name"
              size="small"
              :loading="remoteDataLoading"
              :scroll="{ x: 620, y: 180 }"
            />
          </a-tab-pane>
          <a-tab-pane key="ops">
            <template #tab>
              操作记录<span
                v-if="remoteOperations.length"
                class="tab-num"
              >{{ remoteOperations.length }}</span>
            </template>
            <div class="toolbar">
              <span class="stat">共 {{ remoteOperations.length }} 条轻量操作</span>
              <a-button
                size="small"
                style="margin-left:auto"
                :loading="operationLoading"
                @click="loadOperations"
              >
                刷新
              </a-button>
            </div>
            <a-table
              :data-source="remoteOperations"
              :columns="operationCols"
              :pagination="pag"
              :row-key="r=>r.id"
              size="small"
              :loading="operationLoading"
              :scroll="{ x: 760, y: 400 }"
            />
          </a-tab-pane>
        </a-tabs>
      </div>
    </template>

    <!-- 属性详情弹窗 -->
    <a-modal
      v-model:open="detailVisible"
      :title="`${detailOnto?.name} — 属性对比`"
      width="1000px"
      :footer="null"
      destroy-on-close
    >
      <div class="modal-bar">
        <span>{{ detailOnto?.key }}</span>
        <span class="dim">本地 {{ getAttrSummary(detailOnto?.key).localCount }} 属性 / 远端 {{ getAttrSummary(detailOnto?.key).remoteCount }} 属性</span>
        <span
          v-if="detailOnto?.remoteDiff"
          :style="{marginLeft:'auto',fontSize:'12px',color:detailOnto.remoteDiff.color}"
        >{{ detailOnto.remoteDiff.detail }}</span>
      </div>
      <div
        v-if="buildAttrDiff(detailOnto?.key).length"
        class="attr-grid three"
      >
        <div class="attr-col">
          <div class="attr-hd">
            上次同步
          </div>
          <div
            v-for="a in buildAttrDiff(detailOnto?.key)"
            :key="'s'+a.name"
            class="attr-row"
            :class="tagCls(a.syncStatus)"
          >
            <span v-if="a.syncType"><span class="a-name">{{ a.label }}</span><span class="a-type">{{ a.syncType }}</span><span
              v-if="a.syncPK"
              class="a-tag pk"
            >PK</span><span
              v-if="a.syncReq"
              class="a-tag req"
            >必填</span></span>
            <span
              v-else
              class="dim"
              style="font-size:11px"
            >—</span>
          </div>
        </div>
        <div class="attr-col">
          <div class="attr-hd">
            本地（当前）
          </div>
          <div
            v-for="a in buildAttrDiff(detailOnto?.key)"
            :key="'l'+a.name"
            class="attr-row"
            :class="tagCls(a.syncStatus)"
          >
            <span v-if="a.type"><span class="a-name">{{ a.label }}</span><span class="a-type">{{ a.type }}</span><span
              v-if="a.localPK"
              class="a-tag pk"
            >PK</span><span
              v-if="a.localReq"
              class="a-tag req"
            >必填</span></span>
            <span
              v-else
              class="dim"
              style="font-size:11px"
            >—</span>
          </div>
        </div>
        <div class="attr-col">
          <div class="attr-hd">
            远端
          </div>
          <div
            v-for="a in buildAttrDiff(detailOnto?.key)"
            :key="'r'+a.name"
            class="attr-row"
            :class="tagCls(a.status)"
          >
            <span v-if="a.remoteType"><span class="a-name">{{ a.label }}</span><span class="a-type">{{ a.remoteType }}</span><span
              v-if="a.remotePK"
              class="a-tag pk"
            >PK</span><span
              v-if="a.remoteReq"
              class="a-tag req"
            >必填</span></span>
            <span
              v-else
              class="dim"
              style="font-size:11px"
            >—</span>
          </div>
        </div>
      </div>
      <div
        v-else
        style="text-align:center;color:#94A3B8;padding:24px 0"
      >
        暂无属性明细数据
      </div>
      <div class="modal-legend">
        <span class="leg"><span class="leg-dot add" /> 新增</span><span class="leg"><span class="leg-dot del" /> 删除</span><span class="leg"><span class="leg-dot mod" /> 变更</span>
      </div>
    </a-modal>

    <!-- 关系详情弹窗 -->
    <a-modal
      v-model:open="relDetailVisible"
      :title="`${detailRel?.name} — 关系详情`"
      width="800px"
      :footer="null"
      destroy-on-close
    >
      <div class="rel-row three">
        <div class="rel-col">
          <div class="rel-col-hd">
            上次同步
          </div>
          <div v-if="lastSyncRels.find(s=>s.name===detailRel?.name)">
            <div class="rel-field">
              <span class="dim">源本体</span><b>{{ lastSyncRels.find(s=>s.name===detailRel?.name)?.from }}</b>
            </div>
            <div class="rel-field">
              <span class="dim">目标本体</span><b>{{ lastSyncRels.find(s=>s.name===detailRel?.name)?.to }}</b>
            </div>
            <div class="rel-field">
              <span class="dim">描述</span>{{ lastSyncRels.find(s=>s.name===detailRel?.name)?.desc }}
            </div>
          </div>
          <div
            v-else
            class="rel-empty"
          >
            上次同步后新增
          </div>
        </div>
        <div class="rel-col">
          <div class="rel-col-hd">
            本地（当前）
          </div>
          <div class="rel-field">
            <span class="dim">源本体</span><b>{{ detailRel?.from }}</b>
          </div>
          <div class="rel-field">
            <span class="dim">目标本体</span><b>{{ detailRel?.to }}</b>
          </div>
          <div class="rel-field">
            <span class="dim">描述</span>{{ detailRel?.desc }}
          </div>
        </div>
        <div
          class="rel-col"
          :class="{missing:!detailRel?.remoteFrom}"
        >
          <div class="rel-col-hd">
            远端
          </div>
          <div v-if="detailRel?.remoteFrom">
            <div
              class="rel-field"
              :class="{diff:detailRel?.from!==detailRel?.remoteFrom}"
            >
              <span class="dim">源本体</span><b>{{ detailRel?.remoteFrom }}</b>
            </div>
            <div
              class="rel-field"
              :class="{diff:detailRel?.to!==detailRel?.remoteTo}"
            >
              <span class="dim">目标本体</span><b>{{ detailRel?.remoteTo }}</b>
            </div>
            <div
              class="rel-field"
              :class="{diff:detailRel?.desc!==detailRel?.remoteDesc}"
            >
              <span class="dim">描述</span>{{ detailRel?.remoteDesc }}
            </div>
          </div>
          <div
            v-else
            class="rel-empty"
          >
            远端无此关系
          </div>
        </div>
      </div>
      <div
        v-if="detailRel?.remoteDiff"
        :style="{marginTop:'12px',padding:'8px 12px',background:'#FFFBEB',border:'1px solid #FDE68A',borderRadius:4,fontSize:'12px',color:'#92400E'}"
      >
        {{ detailRel.remoteDiff.detail }}
      </div>
      <div
        class="modal-legend"
        style="margin-top:12px"
      >
        <span class="leg"><span class="leg-dot add" /> 新增</span><span class="leg"><span class="leg-dot del" /> 缺失</span><span class="leg"><span class="leg-dot mod" /> 不一致</span>
      </div>
    </a-modal>



    <!-- 同步预览弹窗 -->
    <a-modal
      v-model:open="confirmVisible"
      :title="previewTitle"
      width="900px"
      :confirm-loading="pushing"
      ok-text="确认同步"
      cancel-text="取消"
      destroy-on-close
      @ok="confirmPublish"
    >
      <a-spin :spinning="previewLoading">
        <div
          v-if="publishPreview"
          class="publish-preview"
        >
          <div class="preview-summary">
            <div><span>命名空间</span><b>{{ publishPreview.namespace || '-' }}</b></div>
            <div><span>结构增量对象</span><b>{{ previewSummary.class_count || 0 }}</b></div>
            <div><span>{{ previewRelationLabel }}</span><b>{{ previewSummary.relationship_count || 0 }}</b></div>
            <div><span>对象数据量</span><b>{{ fmt(previewSummary.object_row_count || 0) }}</b></div>
            <div><span>关系数据量</span><b>{{ fmt(previewSummary.relation_row_count || 0) }}</b></div>
            <div>
              <span>新增/变更对象</span><b>{{ (previewSummary.added_class_count || 0) + (previewSummary.modified_class_count || 0) }}</b>
            </div>
            <div>
              <span>业务关系总数</span><b>{{ previewSummary.business_relationship_count || 0 }}</b>
            </div>
            <div>
              <span>M3 关系类型总数</span><b>{{ previewSummary.local_relationship_type_count || 0 }}</b>
            </div>
            <div>
              <span>已存在于远端</span><b>{{ previewSummary.unchanged_relationship_type_count || 0 }}</b>
            </div>
          </div>
          <div class="preview-toolbar">
            <span>即将提交到 M3 /mxobject/mql 的 MQL 语句预览（仅显示增量）</span>
            <a-button
              size="small"
              @click="downloadPreviewContent"
            >
              下载预览文件
            </a-button>
          </div>
          <pre class="preview-code">{{ previewContentText }}</pre>
        </div>
        <div
          v-else
          class="preview-empty"
        >
          正在生成预览...
        </div>
      </a-spin>
    </a-modal>


    <!-- 操作记录详情弹窗 -->
    <a-modal
      v-model:open="operationDetailVisible"
      title="操作记录详情"
      width="860px"
      :footer="null"
      destroy-on-close
    >
      <a-spin :spinning="operationDetailLoading">
        <div
          v-if="operationDetail"
          class="delete-preview"
        >
          <div class="preview-summary">
            <div><span>操作ID</span><b>{{ operationDetail.operation_code }}</b></div>
            <div><span>类型</span><b>{{ operationDetail.operation_type }}</b></div>
            <div><span>命名空间</span><b>{{ operationDetail.namespace_name || '-' }}</b></div>
            <div><span>目标</span><b>{{ operationDetail.target_name || '-' }}</b></div>
            <div><span>风险</span><b>{{ operationDetail.risk_level || '-' }}</b></div>
            <div><span>状态</span><b>{{ operationDetail.status || '-' }}</b></div>
          </div>
          <div
            v-if="operationDetail.error_message"
            class="danger-note"
          >
            {{ operationDetail.error_message }}
          </div>
          <div class="preview-toolbar">
            <span>预览内容</span><a-button
              v-if="operationDetail.preview_text"
              size="small"
              @click="downloadOperationPreview(operationDetail)"
            >
              下载预览文件
            </a-button>
          </div>
          <pre class="preview-code">{{ operationDetail.preview_text || JSON.stringify(operationDetail.preview_payload || {}, null, 2) }}</pre>
          <div class="preview-toolbar">
            <span>执行结果</span>
          </div>
          <pre class="preview-code">{{ JSON.stringify(operationDetail.result_payload || operationDetail.summary || {}, null, 2) }}</pre>
        </div>
      </a-spin>
    </a-modal>

    <!-- 同步日志弹窗 -->
    <a-modal
      v-model:open="logVisible"
      title="同步日志"
      width="480px"
      :footer="null"
    >
      <div
        v-if="!syncLog.length"
        style="text-align:center;color:#94A3B8;padding:20px"
      >
        暂无记录
      </div>
      <div
        v-for="r in syncLog"
        :key="r.id"
        style="padding:10px 0;border-bottom:1px solid #F1F5F9"
      >
        <div style="display:flex;align-items:center;gap:8px">
          <span
            class="log-badge"
            :class="r.action"
          >{{ r.action==='pull'?'拉取':'推送' }}</span>
          <span style="font-size:13px;color:#1E293B;font-weight:500">{{ r.text }}</span>
          <span style="margin-left:auto;font-size:11px;color:#94A3B8;white-space:nowrap">{{ fmtTime(r.time) }}</span>
        </div>
        <div
          v-if="r.detail?.length"
          style="font-size:12px;color:#64748B;padding-left:52px;padding-top:2px"
        >
          {{ summarizeDetail(r.detail) }}
        </div>
      </div>
    </a-modal>

    <!-- 同步完成结果弹窗 -->
    <a-modal
      v-model:open="postSyncVisible"
      :title="publishResult?.title || '同步完成'"
      width="460px"
      :footer="null"
    >
      <div style="padding:4px 0">
        <div class="result-summary">
          <div><span>状态</span><b>{{ publishResult?.status || '-' }}</b></div>
          <div><span>命名空间</span><b>{{ publishResult?.namespace || '-' }}</b></div>
          <div v-if="publishResult?.batchCode">
            <span>操作ID</span><b>{{ publishResult.batchCode }}</b>
          </div>
        </div>
        <div class="result-note">
          M3 结构同步已执行，已自动刷新远端差异。
        </div>
        <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
          <a-button @click="postSyncVisible=false">
            关闭
          </a-button>
          <a-button
            type="primary"
            @click="postSyncVisible=false; fetchDiff()"
          >
            刷新差异
          </a-button>
        </div>
      </div>
    </a-modal>

    <!-- 数据集描述弹窗 -->
    <a-modal
      v-model:open="descVisible"
      title="数据集描述（datasetDesc）"
      width="700px"
      @ok="descVisible=false"
    >
      <template #footer>
        <a-button @click="descVisible=false">
          取消
        </a-button>
        <a-button
          type="primary"
          @click="descVisible=false; message.success('数据集描述已保存')"
        >
          保存
        </a-button>
      </template>
      <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;margin-bottom:12px">
        <div>
          <div style="font-size:11px;font-weight:600;color:#64748B;margin-bottom:4px">
            上次同步
          </div>
          <div style="padding:8px 12px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;font-size:13px;color:#1E293B;min-height:80px">
            {{ lastSyncDesc || '尚未同步' }}
          </div>
        </div>
        <div>
          <div style="font-size:11px;font-weight:600;color:#64748B;margin-bottom:4px">
            本地（当前）
          </div>
          <a-textarea
            v-model:value="datasetDesc"
            :rows="4"
            placeholder="输入数据集描述"
            style="font-size:13px"
          />
        </div>
        <div>
          <div style="font-size:11px;font-weight:600;color:#64748B;margin-bottom:4px">
            远端
          </div>
          <div style="padding:8px 12px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;font-size:13px;color:#1E293B;min-height:80px">
            {{ remoteDesc || '尚未拉取' }}
          </div>
        </div>
      </div>
    </a-modal>

    <!-- 版本变更历史弹窗 -->
    <a-modal
      v-model:open="verHistoryVisible"
      title="本体模型变更历史"
      width="500px"
      :footer="null"
    >
      <div
        v-if="!versionHistory.length"
        style="text-align:center;color:#94A3B8;padding:20px"
      >
        暂无同步记录
      </div>
      <div
        v-for="vh in versionHistory"
        :key="vh.ver"
        style="padding:10px 0;border-bottom:1px solid #F1F5F9"
      >
        <div style="display:flex;align-items:center;gap:8px">
          <span style="font-size:14px;font-weight:600;color:#6366F1;min-width:32px">v{{ vh.ver }}</span>
          <span style="font-size:13px;color:#1E293B;font-weight:500">{{ vh.ontos }} 本体, {{ vh.rels }} 关系</span>
          <span style="margin-left:auto;font-size:11px;color:#94A3B8;white-space:nowrap">{{ fmtTime(vh.time) }}</span>
        </div>
        <div style="font-size:12px;color:#64748B;padding-left:40px;padding-top:2px">
          {{ summarizeDetail(vh.detail) }}
        </div>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
/* 页面留白由宿主卡片给一次（对齐主系统「页面与列表布局规范」）。 */
.ontology-sync-page { min-height:100%; display:grid; grid-template-columns:minmax(0,1fr); align-content:start; gap:14px; padding:0; background:transparent; color:#0F172A; }
.ontology-sync-header { min-width:0; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px 16px; }
.ontology-sync-header span { color:#64748B; font-size:12px; font-weight:700; }
.ontology-sync-header h2 { margin:2px 0 0; color:#0F172A; font-size:20px; font-weight:780; }
.ontology-sync-actions { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
.ontology-sync-summary { min-width:0; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; padding:8px 12px; border:1px solid #E2E8F0; border-radius:8px; background:#FFF; }
.ontology-sync-namespace-compact { min-width:260px; display:flex; align-items:center; gap:8px; }
.ontology-sync-summary-label { flex:0 0 auto; color:#64748B; font-size:12px; font-weight:600; }
.ontology-sync-namespace-select { width:260px; }
.ontology-sync-namespace-compact :deep(.ant-select-selector) { min-height:32px; border-color:#DBE3EF !important; border-radius:8px !important; }
.ontology-sync-metrics-compact { min-width:0; display:flex; align-items:center; justify-content:flex-end; gap:8px; flex-wrap:wrap; }
.ontology-sync-metric-chip { display:inline-flex; align-items:center; gap:6px; min-height:28px; padding:4px 9px; border:1px solid #E2E8F0; border-radius:999px; background:#F8FAFC; white-space:nowrap; }
.ontology-sync-metric-chip em { color:#64748B; font-size:12px; font-style:normal; }
.ontology-sync-metric-chip strong { max-width:118px; overflow:hidden; color:#0F172A; font-size:13px; font-weight:700; text-overflow:ellipsis; white-space:nowrap; }
.ontology-sync-metric-chip-wide strong { max-width:150px; }
.ontology-sync-inline-note { padding:10px 12px; border:1px solid #E2E8F0; border-radius:8px; background:#FFF; color:#64748B; font-size:12px; line-height:20px; }
.ontology-sync-card { min-width:0; display:grid; grid-template-columns:minmax(0,1fr); gap:10px; padding:14px; border:1px solid #E2E8F0; border-radius:8px; background:#FFF; }
.page { display:flex; flex-direction:column; gap:8px; }
.top { display:flex; align-items:center; gap:12px; padding:10px 16px; background:#FFF; border:1px solid #E2E8F0; border-radius:8px; font-size:13px; color:#1E293B; flex-wrap:nowrap; }
.slim-top { min-height:54px; }
.top-title { display:flex; flex-direction:column; gap:2px; min-width:220px; }
.top-title-main { font-size:15px; font-weight:600; color:#1E293B; }
.top-title-sub { font-size:12px; color:#94A3B8; }
.top-actions { margin-left:auto; display:flex; align-items:center; gap:8px; }
.top-stats { display:flex; align-items:center; gap:6px; flex-shrink:0 }
.top-stat { display:flex; align-items:center; gap:4px }
.top-stat-num { font-size:15px; font-weight:600; color:#1E293B }
.top-stat-lbl { font-size:12px; color:#94A3B8 }
.top-stat-sep { color:#CBD5E1; font-size:12px; margin:0 2px }
.top-stat-link { cursor:pointer; text-decoration:none; display:flex; align-items:center; gap:4px; padding:3px 8px; border-radius:4px; transition:all .2s }
.top-stat-link:hover { background:#EEF2FF }
.dim { color:#94A3B8; font-size:12px; }
.dim b { color:#64748B; }
.diff-bar { padding:7px 12px; background:#FFFBEB; border:1px solid #FDE68A; border-radius:4px; font-size:12px; color:#92400E; }
.remote-summary-bar { padding:7px 12px; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:4px; font-size:12px; color:#475569; }
.diff-notice { padding:24px; border-radius:8px; margin-bottom:16px; }
.diff-notice-info { background:#EEF2FF; border:1px solid #C7D2FE; }
.diff-notice-error { background:#FEF2F2; border:1px solid #FECACA; }
.diff-notice-icon { color:#4F46E5; font-size:16px; }
.diff-notice-error .diff-notice-icon { color:#DC2626; }
.diff-notice-title { font-weight:600; color:#1E3A8A; margin-bottom:4px; }
.diff-notice-error .diff-notice-title { color:#991B1B; }
.diff-notice-body { color:#1E40AF; font-size:13px; }
.diff-notice-error .diff-notice-body { color:#7F1D1D; }
.diff-notice-action { margin-top:12px; border:1px solid #A5B4FC; background:#FFF; color:#4338CA; border-radius:6px; padding:6px 12px; cursor:pointer; }
.diff-notice-action:hover { background:#E0E7FF; }
.tab-num { margin-left:4px; color:#F59E0B; font-size:11px; }
.log-link { font-size:12px; color:#64748B; cursor:pointer; text-decoration:none }
.log-link:hover { color:#6366F1; text-decoration:underline }
:deep(.diff-row) { background:#FFFDF5; }
:deep(.remote-only-row) { background:#FFF5F5; }

.content-card { background:#FFF; border:1px solid #E2E8F0; border-radius:8px; padding:12px 20px 16px }

.toolbar { display:flex; align-items:center; gap:16px; padding:8px 0; margin-bottom:4px }
.stat { font-size:12px; color:#64748B; white-space:nowrap }
.stat.sep::before { content:'·'; margin-right:16px; color:#CBD5E1 }

.modal-bar { display:flex; align-items:center; gap:8px; padding:8px 0 12px; font-size:13px; color:#1E293B; border-bottom:1px solid #E2E8F0; margin-bottom:8px; }
.attr-grid { display:grid; grid-template-columns:1fr 1fr; gap:1px; background:#E2E8F0; border:1px solid #E2E8F0; border-radius:6px; overflow:hidden; max-height:480px; overflow-y:auto; }
.attr-grid.three { grid-template-columns:1fr 1fr 1fr; }
.attr-col { background:#FFF; }
.attr-hd { font-size:11px; font-weight:600; color:#64748B; padding:6px 10px; background:#F8FAFC; border-bottom:1px solid #E2E8F0; position:sticky; top:0; z-index:1; }
.attr-row { display:flex; align-items:center; gap:6px; padding:4px 10px; border-bottom:1px solid #F1F5F9; font-size:12px; min-height:28px; }
.attr-row:last-child { border-bottom:none; }
.attr-row.added { background:#F0FDF4; }
.attr-row.deleted { background:#FFF5F5; }
.attr-row.modified { background:#FFFDF5; }
.a-name { flex:1; color:#1E293B; }
.a-type { font-size:10px; color:#94A3B8; background:#F1F5F9; padding:0 4px; border-radius:2px; font-family:monospace; }
.a-tag { font-size:9px; padding:0 3px; border-radius:2px; font-weight:600; }
.a-tag.pk { background:#E0E7FF; color:#4338CA; }
.a-tag.req { background:#FEF3C7; color:#92400E; }
.modal-legend { display:flex; gap:16px; padding-top:10px; font-size:11px; color:#64748B; }
.leg { display:flex; align-items:center; gap:4px; }
.leg-dot { width:10px; height:10px; border-radius:2px; }
.leg-dot.add { background:#DCFCE7; border:1px solid #86EFAC; }
.leg-dot.del { background:#FEE2E2; border:1px solid #FCA5A5; }
.leg-dot.mod { background:#FEF9C3; border:1px solid #FDE047; }

.rel-row { display:grid; grid-template-columns:1fr 1fr; gap:1px; background:#E2E8F0; border:1px solid #E2E8F0; border-radius:6px; overflow:hidden; }
.rel-row.three { grid-template-columns:1fr 1fr 1fr; }
.rel-col { background:#FFF; padding:0; }
.rel-col.missing { background:#FFF5F5; }
.rel-col-hd { font-size:11px; font-weight:600; color:#64748B; padding:6px 12px; background:#F8FAFC; border-bottom:1px solid #E2E8F0; }
.rel-field { display:flex; gap:8px; align-items:center; padding:8px 12px; border-bottom:1px solid #F1F5F9; font-size:13px; }
.rel-field:last-child { border-bottom:none; }
.rel-field.diff { background:#FFFDF5; }
.rel-field b { color:#1E293B; }
.rel-empty { padding:20px; text-align:center; color:#DC2626; font-size:13px; }

.log-row { display:flex; align-items:center; gap:10px; padding:6px 0; border-bottom:1px solid #F1F5F9; font-size:13px }
.log-row:last-child { border-bottom:none }
.log-badge { font-size:10px; padding:1px 6px; border-radius:3px; font-weight:600 }
.log-badge.pull { background:#E0F2FE; color:#0284C7 }
.log-badge.push { background:#DCFCE7; color:#16A34A }
.log-text { flex:1; color:#475569 }
.log-time { font-size:11px; color:#94A3B8; white-space:nowrap }

.result-summary { display:grid; grid-template-columns:repeat(3,1fr); gap:8px; }
.result-summary div { padding:10px 12px; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:6px; display:flex; flex-direction:column; gap:4px; }
.result-summary span { font-size:12px; color:#64748B; }
.result-summary b { font-size:13px; color:#1E293B; word-break:break-all; }
.result-note { margin-top:12px; padding:10px 12px; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:6px; font-size:13px; color:#475569; }
.delete-preview { display:flex; flex-direction:column; gap:10px; }
.danger-note { padding:10px 12px; background:#FEF2F2; border:1px solid #FECACA; color:#991B1B; border-radius:6px; font-size:13px; }
.publish-preview { display:flex; flex-direction:column; gap:10px; }
.preview-summary { display:grid; grid-template-columns:repeat(4,1fr); gap:8px; }
.preview-summary div { padding:10px 12px; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:6px; display:flex; justify-content:space-between; align-items:center; }
.preview-summary span { font-size:12px; color:#64748B; }
.preview-summary b { font-size:16px; color:#1E293B; }
.preview-toolbar { display:flex; align-items:center; justify-content:space-between; font-size:12px; color:#64748B; }
.preview-code { margin:0; padding:12px; max-height:420px; overflow:auto; background:#0F172A; color:#E2E8F0; border-radius:6px; font-size:12px; line-height:1.5; white-space:pre-wrap; word-break:break-word; }
.preview-empty { text-align:center; color:#94A3B8; padding:40px 0; }

.remote-section-title{font-size:12px;font-weight:600;color:#334155;margin:4px 0 8px;}
</style>
