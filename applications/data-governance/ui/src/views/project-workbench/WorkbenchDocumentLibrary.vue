<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  DatabaseOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EyeOutlined,
  FileExcelOutlined,
  FileOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  NodeIndexOutlined,
  ReloadOutlined,
  SearchOutlined,
  SettingOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import { useArtifactPreviewStore } from '@/stores/artifact-preview.js'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { formatAppDateTime } from '@/utils/time.js'
import {
  formatProjectResourceSize,
  normalizeProjectResource,
  projectResourceKey,
  projectResourceTypeLabel,
} from '@/utils/projectResources.js'
import { BUSINESS_REFRESH_EVENT } from '@/utils/businessRefresh.js'
// 用户 2026-10-19：资料库是壳自有面板，工作台可能只是隐藏但仍挂载 —— 上传/删除后显式标记脏域，
// 让知识资产的「文档资料」列表与左栏统计跟着刷新（AI 事件不走这里，仍由业务刷新事件驱动）。
import {
  PROJECT_DATA_DOMAIN,
  markProjectDataDirty,
  resolveProjectDataBusinessDomains,
} from '@/utils/projectDataRefresh.js'
import WorkbenchDocumentDrilldownModal from './WorkbenchDocumentDrilldownModal.vue'
import FileIntakePlanModal from './FileIntakePlanModal.vue'
import { documentCoverageBadge } from './documentExtractionDrilldown.js'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: Number, default: 0 },
  /** 当前会话 id：只用于把「本会话产物」和其它会话的产物区分开（用户 2026-09-25）。 */
  conversationId: { type: String, default: '' },
})

/**
 * 空态能力卡里的「从数据来源导入」交给壳处理（资料库是壳自有面板）：
 * 壳会打开「数据来源」模块，那里上传的文件型数据来源解析后会作为资料汇总到资料库。
 */
const emit = defineEmits(['open-datasource'])

const artifactPreviewStore = useArtifactPreviewStore()

const loading = ref(false)
const loadError = ref('')
const query = ref('')
const resources = ref([])
/**
 * 来源筛选（用户 2026-09-25）：不再有「全部」，只分「用户上传」与「生成的产物」两类，
 * 默认停在「用户上传」。用户上传＝用户/数据来源进来的资料；产物＝AI 生成的文档与附件。
 */
const sourceFilter = ref('user_uploaded')
const uploading = ref(false)
const uploadProgress = ref(null)
const uploadInputRef = ref(null)
// 文档抽取下钻：弹框里看原文、分片、每个分片产出的知识与关联本体（列表里不再内联展开）
const drilldownOpen = ref(false)
const drilldownResource = ref(null)
const drilldownSourceId = computed(() => knowledgeSourceIdOf(drilldownResource.value) || 0)
const drilldownSourceName = computed(() => drilldownResource.value?.label || '')
// 索引策略：按知识来源设置 full/selective/structured_only/none（2026-10-28）
const policyOpen = ref(false)
const policyResource = ref(null)
const policyInfo = ref(null)
const policyDraft = ref('full')
const policyReindex = ref(false)
const policyLoading = ref(false)
const policySaving = ref(false)
// 统一摄取计划：上传完成后先确认“识别结果 + 用途 + 索引策略”
const intakeOpen = ref(false)
const intakeFileId = ref('')
const intakeFileName = ref('')
const intakePlan = ref(null)
const intakeQueue = ref([])
// 「文件行 → 抽取覆盖」索引（按 file_id）：同一份文档只显示一行
const coverageByFileId = ref({})
let requestSequence = 0
let searchTimer = null
let removeBusinessRefreshListener = null

/**
 * **兜底**用的"AI 生成"模块名单（仅当资源没有权威 `resource_kind` 时才用）——
 * 与后端 `app/api/my_files.py::_AI_GENERATED_MODULES = ("workspace_script", "workspace_output")` 保持一致。
 *
 * 用户 2026-10-16 真机问题：原来这里把 `ai_runtime` / `conversation_attachment` 也算作 AI 生成 ⇒
 * **用户在 AI 对话框里上传的附件全被归到「生成的产物」**（卡片还写着「AI 生成 · AI 对话」）。
 * 实际后端早就区分好了（`metadata.resource_kind`: `uploaded_file` / `generated_artifact`），
 * 前端不该另起一套判据。
 */
const AI_GENERATED_MODULES = new Set(['workspace_output', 'workspace_script'])

/** 模块 key → 用户看得懂的来源名（不要把 ai_runtime 这类实现 key 漏到卡片上）。 */
const MODULE_LABELS = {
  ai_runtime: t('AI 对话'),
  conversation_attachment: t('对话附件'),
  workspace_output: t('工作台产物'),
  workspace_script: t('工作台脚本'),
  knowledge_extraction: t('知识提取'),
  ontology_modeling: t('本体建模'),
  data_access: t('数据来源'),
  cleaning: t('数据映射'),
  quality: t('数据质量'),
  project_workbench: t('工作台'),
}

const categories = computed(() => [
  { key: 'user_uploaded', label: t('用户上传'), count: resources.value.filter(item => sourceOf(item) === 'user_uploaded').length },
  { key: 'ai_generated', label: t('生成的产物'), count: resources.value.filter(item => sourceOf(item) === 'ai_generated').length },
])

function sourceOf(resource) {
  /**
   * 判定顺序（用户 2026-10-16：以**后端权威判据**为准，前端不再自己另推一套）：
   *  ① `metadata.resource_kind`：`generated_artifact` = AI 产物、`uploaded_file` = 用户上传；
   *  ② 兼容：`type/category === 'artifact'` ⇒ 产物（资源目录里 artifact 就是产物）；
   *  ③ 兜底（老数据没有 resource_kind）：只按后端同款模块名单判产物，其余一律算用户上传 ——
   *     **绝不能**把 `ai_runtime` / `conversation_attachment` 当产物：那是"用户在对话里上传的附件"。
   */
  const resourceKind = String(resource.metadata?.resource_kind || '').toLowerCase()
  if (resourceKind === 'generated_artifact') return 'ai_generated'
  if (resourceKind === 'uploaded_file') return 'user_uploaded'
  if (resource.category === 'artifact' || resource.resourceType === 'artifact') return 'ai_generated'
  const module = String(resource.metadata?.module || '').toLowerCase()
  if (AI_GENERATED_MODULES.has(module)) return 'ai_generated'
  return 'user_uploaded'
}

/** 当前分类下的卡片（来源二选一，始终有筛选；搜索走服务端 query）。 */
const visibleResources = computed(() => resources.value.filter(item => sourceOf(item) === sourceFilter.value))

/** 用户 2026-09-30：**统一分页**（布局规范第 4 条）—— 每页 10/20/50/100，底部右对齐，「共 N 项」。 */
const page = ref(1)
const pageSize = ref(20)
const pagedResources = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return visibleResources.value.slice(start, start + pageSize.value)
})
watch([sourceFilter, pageSize], () => { page.value = 1 })
watch(() => visibleResources.value.length, (len) => {
  const maxPage = Math.max(1, Math.ceil(len / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
})

/** 卡片上的「生成方式」：AI 生成的写清来源（对话产物/数据来源/分组），用户上传的标注来源模块。 */
function cardOriginLabel(resource) {
  const moduleLabel = MODULE_LABELS[String(resource.metadata?.module || '').toLowerCase()] || ''
  if (sourceOf(resource) === 'ai_generated') {
    const detail = resource.metadata?.datasource_name
      || resource.metadata?.group_title
      || resource.metadata?.generated_by
      || moduleLabel
    return detail ? t('AI 生成 · {0}', [detail]) : t('AI 生成')
  }
  const detail = resource.resourceType === 'source_material'
    ? (resource.metadata?.source_kind || t('原始资料'))
    : moduleLabel
  return detail ? t('用户上传 · {0}', [detail]) : t('用户上传')
}

function cardTypeLabel(resource) {
  return projectResourceTypeLabel(resource) || t('资料')
}

function cardTimeLabel(resource) {
  return resource.created_at ? formatAppDateTime(resource.created_at) : ''
}

function cardSizeLabel(resource) {
  return formatProjectResourceSize(resource.file_size) || ''
}

/**
 * 会话归属标签（用户 2026-09-25）：产物/工作区文件按会话隔离，但资料库列表**全展示**，
 * 所以每张卡必须能看出它属于哪个会话；没有会话归属（用户上传的项目文件）就不显示。
 */
function cardConversationLabel(resource) {
  const label = String(resource.conversation_label || '').trim()
  if (!label) return ''
  const conversationId = String(resource.conversation_id || '').trim()
  if (conversationId && conversationId === String(props.conversationId || '').trim()) return t('本会话产物')
  return t('会话：{0}', [label])
}

function cardConversationTooltip(resource) {
  const conversationId = String(resource.conversation_id || '').trim()
  const label = String(resource.conversation_label || '').trim()
  if (conversationId && conversationId === String(props.conversationId || '').trim()) {
    return t('这份产物由当前会话生成')
  }
  return conversationId ? t('属于会话 {0}（{1}）；可在该会话中继续使用', [label, conversationId]) : t('属于会话 {0}', [label])
}

function stopSearchTimer() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = null
}

/**
 * 智能默认分类（用户 2026-09-25）：两个分类都没有「全部」，所以进入时必须落在有内容的那一类，
 * 否则默认停在「用户上传」而该分类为空时，用户会以为资料库是空的。
 * 只在**没有匹配结果**时切到另一类，且每个项目只自动切一次（用户手动选的分类不被反复抢走）。
 */
let sourceAutoPicked = false
function applySmartSourceDefault() {
  if (sourceAutoPicked) return
  if (String(query.value || '').trim()) return
  const hasUploaded = resources.value.some(item => sourceOf(item) === 'user_uploaded')
  const hasGenerated = resources.value.some(item => sourceOf(item) === 'ai_generated')
  if (sourceFilter.value === 'user_uploaded' && !hasUploaded && hasGenerated) sourceFilter.value = 'ai_generated'
  else if (sourceFilter.value === 'ai_generated' && !hasGenerated && hasUploaded) sourceFilter.value = 'user_uploaded'
  sourceAutoPicked = true
}

async function loadResources() {
  const projectId = Number(props.projectId)
  if (!Number.isFinite(projectId) || projectId <= 0) return
  const sequence = ++requestSequence
  loading.value = true
  loadError.value = ''
  try {
    const payload = await api.projects.listResources(projectId, {
      kind: 'all',
      limit_per_type: 100,
      // 只取文件与产物：原始资料（知识来源）按 file_id 折叠到同一行，避免同一份文档出现两行
      resource_types: ['file', 'artifact'],
      query: query.value.trim(),
    })
    if (sequence !== requestSequence) return
    const items = Array.isArray(payload?.resources) ? payload.resources : []
    coverageByFileId.value = await loadCoverageByFileId(projectId, sequence)
    if (sequence !== requestSequence) return
    resources.value = items.map(item => ({
      ...normalizeProjectResource(item),
      resourceType: item.type,
    }))
    applySmartSourceDefault()
  } catch (error) {
    if (sequence !== requestSequence) return
    resources.value = []
    loadError.value = error?.message || t('文档资料加载失败')
  } finally {
    if (sequence === requestSequence) loading.value = false
  }
}

/** 抽取覆盖按 file_id 建索引：列表行的分片数/覆盖率徽标与下钻入口都靠它。 */
async function loadCoverageByFileId(projectId, sequence) {
  try {
    const payload = await api.knowledge.listDocumentCoverage(projectId, { limit: 200 })
    if (sequence !== requestSequence) return {}
    const documents = Array.isArray(payload?.documents) ? payload.documents : []
    const map = {}
    for (const doc of documents) {
      const fileId = String(doc?.file_id || '').trim()
      if (!fileId) continue
      map[fileId] = doc
    }
    return map
  } catch {
    // 覆盖信息拉取失败不影响资料列表本身：只是没有徽标与下钻入口
    return {}
  }
}

function scheduleSearch() {
  stopSearchTimer()
  searchTimer = setTimeout(loadResources, 220)
}

function openPreview(resource) {
  if (!resource.preview_url && !resource.download_url) {
    message.warning(t('该资料暂不支持预览'))
    return
  }
  artifactPreviewStore.openArtifact(resource)
}

async function downloadResource(resource) {
  if (!resource.download_url) return
  try {
    await downloadProtectedFile(resource, resource.file_name)
  } catch (error) {
    message.error(error?.message || t('资料下载失败'))
  }
}

function resourceIcon(resource) {
  const value = String(resource.file_name || '').toLowerCase()
  if (value.endsWith('.xls') || value.endsWith('.xlsx') || value.endsWith('.csv')) return FileExcelOutlined
  if (resource.category === 'artifact' || value.endsWith('.pdf') || value.endsWith('.md')) return FileTextOutlined
  return FileOutlined
}

/** 卡片「分片」字段（用户 2026-09-25）：优先取抽取覆盖里的分片总数，其次取元数据。 */
function cardChunkLabel(resource) {
  const coverage = coverageOf(resource)
  const total = Number(coverage?.chunk_total ?? resource?.metadata?.chunk_count)
  return Number.isFinite(total) && total > 0 ? t('{0} 个', [total]) : ''
}

const EXTRACTION_LABELS = {
  objects_count: t('对象'),
  terms_count: t('术语'),
  rules_count: t('规则'),
  relations_count: t('关系'),
  flows_count: t('流程'),
}

function extractionSummary(resource) {
  const counts = resource.metadata?.extraction_counts
  if (!counts) return null
  const parts = Object.entries(EXTRACTION_LABELS)
    .filter(([key]) => Number(counts[key]) > 0)
    .map(([key, label]) => `${label} ${counts[key]}`)
  return parts.length ? t('已提取 {0}', [parts.join(' · ')]) : null
}

/** 只有登记了知识来源（原始资料）的行才有分片级抽取结果可下钻。 */
function knowledgeSourceIdOf(resource) {
  const direct = Number(resource?.metadata?.source_id)
  if (Number.isFinite(direct) && direct > 0) return direct
  const fileId = String(resource?.metadata?.file_id || '').trim()
  const coverage = fileId ? coverageByFileId.value[fileId] : null
  const sourceId = Number(coverage?.source_id)
  return Number.isFinite(sourceId) && sourceId > 0 ? sourceId : null
}

function coverageOf(resource) {
  const fileId = String(resource?.metadata?.file_id || '').trim()
  return fileId ? coverageByFileId.value[fileId] || null : null
}

function canDrilldown(resource) {
  return knowledgeSourceIdOf(resource) !== null
}

function openDrilldown(resource) {
  if (knowledgeSourceIdOf(resource) === null) return
  drilldownResource.value = resource
  drilldownOpen.value = true
}

const POLICY_OPTIONS = [
  { value: 'full', label: '全量索引', hint: '所有分片都进向量索引，兼容存量行为。' },
  { value: 'selective', label: '选择性索引', hint: '只索引信息密度高的分片；其余保留原文，可字面检索。' },
  { value: 'structured_only', label: '仅结构化', hint: '原文分片不做向量化，由 XML/JSON/Excel 解析器消费。' },
  { value: 'none', label: '不索引', hint: '只归档原文/事实，不做语义检索。' },
]

async function openPolicy(resource) {
  const sourceId = knowledgeSourceIdOf(resource)
  const projectId = Number(props.projectId) || 0
  if (!sourceId || !projectId) return
  policyResource.value = resource
  policyInfo.value = null
  policyReindex.value = false
  policyOpen.value = true
  policyLoading.value = true
  try {
    const data = await api.knowledge.getDocumentIndexPolicy(projectId, sourceId)
    if (data?.found === false) {
      message.warning(t('未找到该资料的知识来源'))
      policyOpen.value = false
      return
    }
    policyInfo.value = data
    policyDraft.value = data?.index_policy || 'full'
  } catch (error) {
    message.error(error?.message || t('索引策略读取失败'))
    policyOpen.value = false
  } finally {
    policyLoading.value = false
  }
}

async function savePolicy() {
  const sourceId = knowledgeSourceIdOf(policyResource.value)
  const projectId = Number(props.projectId) || 0
  if (!sourceId || !projectId) return
  policySaving.value = true
  try {
    await api.knowledge.updateDocumentIndexPolicy(projectId, sourceId, {
      index_policy: policyDraft.value,
      reindex: policyReindex.value,
    })
    message.success(t('索引策略已保存'))
    policyOpen.value = false
    await loadResources()
  } catch (error) {
    message.error(error?.message || t('索引策略保存失败'))
  } finally {
    policySaving.value = false
  }
}

function policyHint(value) {
  return POLICY_OPTIONS.find(item => item.value === value)?.hint || ''
}


function coverageBadge(resource) {
  const coverage = coverageOf(resource)
  if (!coverage?.coverage) return null
  return documentCoverageBadge(coverage.coverage)
}

function canDelete(resource) {
  // 只有 File 记录（storage_kind=file_record）能通过文件接口软删除；
  // 产物（artifact_item）与原始资料（source_material）走各自治理流，不在此处删除。
  return resource.metadata?.storage_kind === 'file_record' && Boolean(resource.metadata?.file_id)
}

function confirmDelete(resource) {
  const fileId = String(resource.metadata?.file_id || '')
  if (!fileId) {
    message.warning(t('该资料缺少可删除标识'))
    return
  }
  Modal.confirm({
    title: t('删除文档资料'),
    content: t('确定删除「{0}」吗？删除后不可恢复。', [resource.label]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.files.delete(fileId)
        message.success(t('已删除'))
        await loadResources()
        notifyProjectDataChanged('document-library-delete')
      } catch (error) {
        message.error(error?.message || t('删除失败'))
      }
    },
  })
}

/** 资料库变更后通知刷新中枢：左栏统计（资料库/知识资产）与隐藏中的工作台知识树都会按域刷新。 */
function notifyProjectDataChanged(reason) {
  const pid = Number(props.projectId || 0)
  if (!pid) return
  markProjectDataDirty(
    pid,
    [PROJECT_DATA_DOMAIN.RESOURCES, PROJECT_DATA_DOMAIN.KNOWLEDGE],
    { origin: 'manual', reason },
  )
}

function pickUpload() {
  uploadInputRef.value?.click()
}

async function onUploadSelected(event) {
  const files = Array.from(event?.target?.files || [])
  if (event?.target) event.target.value = ''
  if (!files.length) return
  const projectId = Number(props.projectId)
  if (!Number.isFinite(projectId) || projectId <= 0) {
    message.warning(t('请先进入项目'))
    return
  }
  uploading.value = true
  uploadProgress.value = null
  const uploadedFiles = []
  try {
    for (const [index, file] of files.entries()) {
      const uploaded = await api.files.upload(projectId, file, {
        module: 'knowledge_extraction',
        entity_type: 'document',
        onProgress: (event = {}) => {
          uploadProgress.value = {
            fileName: event.fileName || file.name,
            index: index + 1,
            total: files.length,
            loaded: Number(event.loaded || 0),
            totalBytes: Number(event.total || file.size || 0),
            percent: Math.max(0, Math.min(100, Math.round(Number(event.percent || 0)))),
          }
        },
      })
      if (uploaded?.file_id) uploadedFiles.push(uploaded)
    }
    message.success(t('已上传 {0} 个文档', [files.length]))
    await loadResources()
    notifyProjectDataChanged('document-library-upload')
    // 统一摄取：逐个确认分类/用途/索引策略（默认取上传响应里的 plan）
    intakeQueue.value = uploadedFiles
    showNextIntake()
  } catch (error) {
    message.error(error?.message || t('文档上传失败'))
  } finally {
    uploading.value = false
    uploadProgress.value = null
  }
}

function showNextIntake() {
  const next = intakeQueue.value.shift()
  if (!next) {
    intakeOpen.value = false
    return
  }
  intakeFileId.value = next.file_id
  intakeFileName.value = next.file_name || ''
  intakePlan.value = next.intake_plan || null
  intakeOpen.value = true
}

function handleIntakeSaved() {
  showNextIntake()
}

const uploadProgressLabel = computed(() => {
  const info = uploadProgress.value
  if (!info) return ''
  const position = Number(info.total) > 1 ? t('（第 {0}/{1} 个）', [info.index, info.total]) : ''
  return t('正在上传{0}：{1}', [position, info.fileName])
})

const uploadProgressDetail = computed(() => {
  const info = uploadProgress.value
  if (!info) return ''
  const loaded = formatProjectResourceSize(info.loaded) || '0 B'
  const total = formatProjectResourceSize(info.totalBytes)
  return `${info.percent}%${total ? ` · ${loaded} / ${total}` : ''}`
})

watch(query, scheduleSearch)
function handleProjectChange() {
  requestSequence += 1
  query.value = ''
  resources.value = []
  sourceFilter.value = 'user_uploaded'
  sourceAutoPicked = false
  loadResources()
}
watch(() => props.projectId, handleProjectChange, { immediate: true })

/** 资料库只关心会改变文件/产物列表的数据域；本体/映射/问数语义事件不再顺带重拉列表。 */
const LIBRARY_RELEVANT_DOMAINS = new Set([
  PROJECT_DATA_DOMAIN.RESOURCES,
  PROJECT_DATA_DOMAIN.KNOWLEDGE,
  PROJECT_DATA_DOMAIN.DATASOURCES,
])

function handleBusinessRefresh(event) {
  const payload = event?.detail || {}
  const eventProjectId = payload.project_id
  if (
    eventProjectId !== null
    && eventProjectId !== undefined
    && Number(eventProjectId) !== Number(props.projectId)
  ) return
  const events = Array.isArray(payload.events) ? payload.events : []
  const { domains, unknown } = resolveProjectDataBusinessDomains(events)
  // 未登记事件保守刷新（与旧行为一致）；其余只刷与文件/产物/知识文档相关的域。
  if (!unknown.length && !domains.some(domain => LIBRARY_RELEVANT_DOMAINS.has(domain))) return
  loadResources()
}

onMounted(() => {
  if (typeof window === 'undefined') return
  window.addEventListener(BUSINESS_REFRESH_EVENT, handleBusinessRefresh)
  removeBusinessRefreshListener = () => {
    window.removeEventListener(BUSINESS_REFRESH_EVENT, handleBusinessRefresh)
    removeBusinessRefreshListener = null
  }
})

onBeforeUnmount(() => {
  requestSequence += 1
  stopSearchTimer()
  removeBusinessRefreshListener?.()
})
</script>

<template>
  <section class="document-library" :aria-label="$t('文档资料库')">
    <header class="document-library__toolbar">
      <a-input
        v-model:value="query"
        allow-clear
        class="document-library__search"
        :placeholder="$t('搜索文档、访谈纪要、需求文档或产物')"
      >
        <template #prefix><SearchOutlined /></template>
      </a-input>
      <input
        ref="uploadInputRef"
        class="document-library__upload-input"
        type="file"
        multiple
        :aria-label="$t('上传文档')"
        @change="onUploadSelected"
      >
      <a-button class="document-library__upload" :loading="uploading" @click="pickUpload">
        <UploadOutlined /> {{ $t('上传文档') }} </a-button>
    </header>

    <div
      v-if="uploading && uploadProgress"
      class="document-library__progress"
      data-testid="document-upload-progress"
    >
      <div class="document-library__progress-head">
        <span class="document-library__progress-title">{{ uploadProgressLabel }}</span>
        <span class="document-library__progress-meta">{{ uploadProgressDetail }}</span>
      </div>
      <a-progress :percent="uploadProgress.percent" :show-info="false" size="small" />
    </div>

    <!-- 来源二选一（用户 2026-09-25）：不再有「全部」，用户上传与生成产物分开看 -->
    <div class="document-library__tabs" role="tablist" :aria-label="$t('资料来源')">
      <button
        v-for="category in categories"
        :key="category.key"
        type="button"
        role="tab"
        :aria-selected="sourceFilter === category.key"
        :class="{ active: sourceFilter === category.key }"
        @click="sourceFilter = category.key"
      >
        {{ category.label }} <span>{{ category.count }}</span>
      </button>
    </div>

    <div class="document-library__body" :aria-busy="loading">
      <div v-if="loading && !resources.length" class="document-library__state">
        <a-spin size="small" />
        <span>{{ $t('正在加载文档资料') }}</span>
      </div>
      <div v-else-if="loadError" class="document-library__state document-library__state--error">
        <span>{{ loadError }}</span>
        <a-button size="small" @click="loadResources">{{ $t('重试') }}</a-button>
      </div>
      <!-- 整库为空（用户 2026-09-25）：与数据来源/知识资产等模块的空态同一口径——
           不给一句干巴巴的提示，直接展示平台能力 + 点击快捷添加（两张卡都是真实动作）。 -->
      <section
        v-else-if="!resources.length && !query"
        class="document-library__onboarding"
        :aria-label="$t('资料库接入引导')"
      >
        <header class="document-library__onboarding-head">
          <strong>{{ $t('还没有资料') }}</strong>
          </header>
        <div class="document-library__onboarding-grid">
          <button
            type="button"
            class="document-library__onboarding-card"
            :aria-label="$t('上传文档')"
            :disabled="uploading"
            @click="pickUpload"
          >
            <span class="document-library__onboarding-icon"><UploadOutlined /></span>
            <span class="document-library__onboarding-body">
              <strong>{{ $t('上传文档') }}</strong>
              <em>{{ $t('Word / PDF / Excel / CSV / 文本，上传后可预览、查看分片与抽取结果') }}</em>
            </span>
            <span class="document-library__onboarding-cta">{{ $t('上传') }}</span>
          </button>
          <button
            type="button"
            class="document-library__onboarding-card"
            :aria-label="$t('从数据来源导入资料')"
            @click="emit('open-datasource')"
          >
            <span class="document-library__onboarding-icon"><DatabaseOutlined /></span>
            <span class="document-library__onboarding-body">
              <strong>{{ $t('从数据来源导入') }}</strong>
              <em>{{ $t('在「数据来源」里上传文件型数据来源，解析后的表与字段会作为资料汇总到这里') }}</em>
            </span>
            <span class="document-library__onboarding-cta">{{ $t('去数据来源') }}</span>
          </button>
        </div>
      </section>
      <a-empty
        v-else-if="!visibleResources.length"
        :description="query
          ? $t('没有匹配的文档资料')
          : (sourceFilter === 'user_uploaded'
            ? $t('还没有用户上传的资料。点右上角「上传文档」，或从数据来源导入。')
            : $t('还没有生成的产物。在 AI 对话里生成访谈纪要、需求文档或流程文档后会出现在这里。'))"
        class="document-library__empty"
      />
      <!-- 卡片视图（用户 2026-09-25）：每张卡展示 名称/类型/时间/生成方式/分片/大小 + 图标 + 操作 -->
      <div v-else class="document-library__cards">
        <article
          v-for="resource in pagedResources"
          :key="projectResourceKey(resource)"
          class="document-card"
          :class="[`kind-${resource.category}`, { 'is-ai': sourceOf(resource) === 'ai_generated' }]"
        >
          <header class="document-card__head">
            <span class="document-card__icon">
              <component :is="resourceIcon(resource)" />
            </span>
            <div class="document-card__title-wrap">
              <button
                class="document-card__title"
                type="button"
                :title="$t('预览：\u007b0\u007d', [resource.label])"
                @click="openPreview(resource)"
              >
                {{ resource.label }}
              </button>
              <span class="document-card__origin" :title="cardOriginLabel(resource)">
                {{ cardOriginLabel(resource) }}
              </span>
            </div>
          </header>

          <dl class="document-card__meta">
            <div>
              <dt>{{ $t('类型') }}</dt>
              <dd>{{ cardTypeLabel(resource) }}</dd>
            </div>
            <div>
              <dt>{{ $t('时间') }}</dt>
              <dd>{{ cardTimeLabel(resource) || '—' }}</dd>
            </div>
            <div>
              <dt>{{ $t('分片') }}</dt>
              <dd>{{ cardChunkLabel(resource) || '—' }}</dd>
            </div>
            <div>
              <dt>{{ $t('大小') }}</dt>
              <dd>{{ cardSizeLabel(resource) || '—' }}</dd>
            </div>
          </dl>

          <div
            v-if="extractionSummary(resource) || coverageBadge(resource) || cardConversationLabel(resource)"
            class="document-card__tags"
          >
            <span
              v-if="cardConversationLabel(resource)"
              class="document-card__tag"
              :title="cardConversationTooltip(resource)"
            >
              {{ cardConversationLabel(resource) }}
            </span>
            <span
              v-if="extractionSummary(resource)"
              class="document-card__tag"
              :title="extractionSummary(resource)"
            >
              {{ extractionSummary(resource) }}
            </span>
            <span
              v-if="coverageBadge(resource)"
              class="document-card__tag"
              :class="`tone-${coverageBadge(resource).tone}`"
              :title="`${coverageBadge(resource).label} · ${coverageBadge(resource).detail}`"
            >
              {{ coverageBadge(resource).label }}
            </span>
          </div>

          <footer class="document-card__actions">
            <a-tooltip v-if="canDrilldown(resource)" :title="$t('查看分片与抽取结果')">
              <button
                type="button"
                :aria-label="$t('查看分片与抽取结果')"
                @click="openDrilldown(resource)"
              >
                <NodeIndexOutlined />
                <span>{{ $t('分片与抽取') }}</span>
              </button>
            </a-tooltip>
            <a-tooltip v-if="canDrilldown(resource)" :title="$t('索引策略')">
              <button
                type="button"
                :aria-label="$t('索引策略')"
                @click="openPolicy(resource)"
              >
                <SettingOutlined />
                <span>{{ $t('索引策略') }}</span>
              </button>
            </a-tooltip>
            <a-tooltip :title="$t('预览')">
              <button
                type="button"
                :aria-label="$t('预览资料')"
                :disabled="!resource.preview_url && !resource.download_url"
                @click="openPreview(resource)"
              >
                <EyeOutlined />
              </button>
            </a-tooltip>
            <a-tooltip :title="$t('下载')">
              <button
                type="button"
                :aria-label="$t('下载资料')"
                :disabled="!resource.download_url"
                @click="downloadResource(resource)"
              >
                <DownloadOutlined />
              </button>
            </a-tooltip>
            <a-tooltip :title="canDelete(resource) ? $t('删除') : $t('该资料由其来源模块管理，不在此处删除')">
              <button
                class="document-card__delete"
                type="button"
                :aria-label="$t('删除资料')"
                :disabled="!canDelete(resource)"
                @click="confirmDelete(resource)"
              >
                <DeleteOutlined />
              </button>
            </a-tooltip>
          </footer>
        </article>
      </div>

        <!-- 用户 2026-09-30：系统统一分页（布局规范第 4 条：a-pagination + 页大小 + 共 N 项 + 右对齐） -->
        <div class="document-library__pager">
          <a-pagination
            v-model:current="page"
            v-model:page-size="pageSize"
            :total="visibleResources.length"
            size="small"
            :show-size-changer="true"
            :page-size-options="['10', '20', '50', '100']"
            :show-quick-jumper="false"
            :show-total="(total) => $t('共 {0} 项', [total])"
          />
        </div>
    </div>

    <!-- 抽取结果弹框：原文 + 分片 + 每片产出的知识 + 关联本体，一屏看完 -->
    <WorkbenchDocumentDrilldownModal
      v-model:open="drilldownOpen"
      :project-id="Number(projectId) || 0"
      :source-id="drilldownSourceId"
      :source-name="drilldownSourceName"
    />

    <FileIntakePlanModal
      v-model:open="intakeOpen"
      :file-id="intakeFileId"
      :project-id="Number(projectId) || 0"
      entry="knowledge_asset"
      :file-name="intakeFileName"
      :initial-plan="intakePlan"
      @saved="handleIntakeSaved"
    />

    <!-- 索引策略：按来源选 full/selective/structured_only/none（2026-10-28） -->
    <a-modal
      v-model:open="policyOpen"
      :title="$t('索引策略')"
      :confirm-loading="policySaving"
      :ok-text="$t('保存策略')"
      :cancel-text="$t('取消')"
      @ok="savePolicy"
    >
      <a-spin :spinning="policyLoading">
        <div v-if="policyInfo" class="index-policy">
          <p class="index-policy__source">
            {{ policyInfo.source_name || policyResource?.label }}
          </p>
          <p class="index-policy__meta">
            {{ $t('分片 {0} 个 · 已建向量 {1} 条', [policyInfo.chunk_total, policyInfo.vector_total]) }}
          </p>
          <a-radio-group v-model:value="policyDraft" class="index-policy__options">
            <a-radio-button
              v-for="option in POLICY_OPTIONS"
              :key="option.value"
              :value="option.value"
            >
              {{ $t(option.label) }}
            </a-radio-button>
          </a-radio-group>
          <p class="index-policy__hint">{{ $t(policyHint(policyDraft)) }}</p>
          <a-checkbox v-model:checked="policyReindex" class="index-policy__reindex">
            {{ $t('同时清空已有向量并等待后台重建（会短暂失去语义检索）') }}
          </a-checkbox>
        </div>
      </a-spin>
    </a-modal>
  </section>
</template>

<style scoped>
.document-library {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 14px 16px 12px;
  box-sizing: border-box;
  /* 与右栏同为白色主题（用户 2026-09-25）：面板底色透明，露出右栏的白。 */
  background: transparent;
  color: #1f2937;
}

.document-library__toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.document-library__search {
  flex: 1;
  min-width: 0;
}


.document-library__upload-input {
  display: none;
}

.document-library__upload {
  flex: 0 0 auto;
}

.document-library__refresh {
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
}

.document-library__refresh:hover:not(:disabled) {
  border-color: #c7d2fe;
  color: #4f46e5;
  background: #f1f5ff;
}

.document-library__tabs {
  height: 36px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 10px;
  padding: 3px;
  border-radius: 8px;
  background: #f1f5f9;
  align-self: flex-start;
}

.document-library__tabs button {
  min-width: 72px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 12px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  font-size: 13px;
}

.document-library__tabs button.active {
  background: #fff;
  color: #4338ca;
  font-weight: 600;
  border: 1px solid #c7d2fe;
}

.document-library__tabs span {
  color: #94a3b8;
  font-size: 11px;
}

.document-library__body {
  flex: 1;
  min-height: 0;
  margin-top: 12px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

/* 上传进度：分片上传按分片回传，直传按 HTTP 上传事件回传 */
.document-library__progress {
  display: grid;
  gap: 4px;
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #f8fafc;
}

.document-library__progress-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
}

.document-library__progress-title {
  min-width: 0;
  overflow: hidden;
  color: #1f2937;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.document-library__progress-meta {
  flex: none;
  color: #64748b;
  font-size: 11px;
}

.document-library__state {
  min-height: 180px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #94a3b8;
  font-size: 12px;
}

.document-library__state--error {
  flex-direction: column;
  color: #b45309;
}

.document-library__empty {
  padding: 42px 0;
}

/* 整库为空时的能力页（用户 2026-09-25）：白卡 + 1px 均匀 hairline + 极简双层阴影；无左侧竖条装饰。 */
.document-library__onboarding {
  display: grid;
  gap: 12px;
  align-content: start;
  width: 100%;
  max-width: 720px;
  margin: 8px 0 0;
  padding: 18px 20px 20px;
  border: 1px solid #e8ecf3;
  border-radius: 14px;
  background: #fff;
}
.document-library__onboarding-head {
  display: grid;
  gap: 4px;
}
.document-library__onboarding-head strong {
  color: #1f2937;
  font-size: 15px;
  font-weight: 600;
  line-height: 22px;
}
.document-library__onboarding-head span {
  color: #94a3b8;
  font-size: 12.5px;
  line-height: 20px;
}
.document-library__onboarding-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 10px;
}
.document-library__onboarding-card {
  display: grid;
  grid-template-columns: 34px 1fr auto;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04), 0 2px 8px -4px rgba(15, 23, 42, 0.06);
  cursor: pointer;
  text-align: left;
  transition: border-color .14s ease, box-shadow .14s ease, transform .14s ease;
}
.document-library__onboarding-card:hover:not(:disabled) {
  border-color: #c7d2fe;
  transform: translateY(-1px);
  box-shadow: 0 2px 4px rgba(15, 23, 42, 0.05), 0 8px 18px -10px rgba(79, 70, 229, 0.28);
}
.document-library__onboarding-card:disabled { opacity: .6; cursor: default; }
.document-library__onboarding-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 16px;
}
.document-library__onboarding-body {
  display: grid;
  gap: 2px;
  min-width: 0;
}
.document-library__onboarding-body strong {
  color: #1f2937;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 20px;
}
.document-library__onboarding-body em {
  color: #94a3b8;
  font-size: 12px;
  font-style: normal;
  line-height: 18px;
}
.document-library__onboarding-cta {
  color: #4f46e5;
  font-size: 12.5px;
  font-weight: 600;
}

/* 卡片视图（用户 2026-09-25）：响应式网格，每张卡一屏可读 */
.document-library__cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(238px, 1fr));
  gap: 10px;
  padding-bottom: 4px;
}

.document-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 11px 12px 9px;
  /* 面板底色改成白之后，单靠 1px #eef2f7 描边已经分不出卡片（用户 2026-09-25）：
     描边加深一档 + 加**极简**双层投影（近距离淡勾边 + 远处极淡落影），hover 再抬一点。 */
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04), 0 2px 8px -4px rgba(15, 23, 42, 0.06);
  transition: border-color .14s ease, box-shadow .14s ease, transform .14s ease;
}
.document-card:hover {
  border-color: #c7d2fe;
  transform: translateY(-1px);
  box-shadow: 0 2px 4px rgba(15, 23, 42, 0.05), 0 8px 18px -10px rgba(79, 70, 229, 0.28);
}

.document-card__head { display: flex; align-items: flex-start; gap: 9px; min-width: 0; }
.document-card__icon {
  flex: 0 0 auto;
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 9px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 16px;
}
.document-card.is-ai .document-card__icon { background: #f5f3ff; color: #7c3aed; }
.document-card__title-wrap { min-width: 0; flex: 1; display: grid; gap: 2px; }
.document-card__title {
  min-width: 0;
  padding: 0;
  border: 0;
  background: transparent;
  color: #1f2937;
  font: inherit;
  font-size: 13.5px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.document-card__title:hover { color: #4338ca; }
.document-card__origin {
  color: #94a3b8;
  font-size: 11.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 字段区：类型 / 时间 / 分片 / 大小，两列 */
.document-card__meta {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px 10px;
  margin: 0;
  padding: 8px 0 0;
  border-top: 1px solid #f1f5f9;
}
.document-card__meta > div { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.document-card__meta dt { flex: 0 0 auto; color: #94a3b8; font-size: 11.5px; }
.document-card__meta dd {
  margin: 0;
  min-width: 0;
  color: #334155;
  font-size: 12.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.document-card__tags { display: flex; flex-wrap: wrap; gap: 5px; }
/* 标签收成自适应宽的浅底圆角标签（口径沿用列表时代：不用整块彩色底，状态用圆点表达） */
.document-card__tag {
  width: auto;
  align-self: flex-start;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  padding: 2px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.document-card__tag::before {
  content: '';
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #94a3b8;
}
.document-card__tag.tone-good::before { background: #16a34a; }
.document-card__tag.tone-partial::before { background: #d97706; }
.document-card__tag.tone-low::before { background: #dc2626; }

.document-card__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: auto;
  padding-top: 7px;
  border-top: 1px solid #f1f5f9;
}
.document-card__actions button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.document-card__actions button:hover:not(:disabled) { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }
.document-card__actions .document-card__delete:hover:not(:disabled) { background: #fef2f2; border-color: #fecaca; color: #b91c1c; }
.document-card__actions button:disabled { opacity: .45; cursor: not-allowed; }

.document-library__footer {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid #eef2f7;
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
}
</style>





<style scoped>
/* 用户 2026-09-25：资料库的来源 TAB 改用**知识资产/本体模型顶部那套分段控件**——
   灰底轨道 + 白色活动胶囊（不再是下划线/纯文字选中的做法），与另外两个模块视觉统一。 */
.document-library__tabs {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 8px;
  background: #f1f5f9;
}
.document-library__tabs > button {
  min-height: 28px;
  padding: 0 12px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease;
}
.document-library__tabs > button:hover:not(.active) { background: rgba(255, 255, 255, .7); color: #4338ca; }
.document-library__tabs > button.active {
  background: #fff;
  color: #4f46e5;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .06);
}
.document-library__tabs > button span { color: inherit; opacity: .75; }
</style>

<style scoped>
/* 用户 2026-09-25 ②：TAB 放最上，搜索/上传在其下（三个子块平级 → 用 order 调整视觉顺序，不动模板）。
   TAB=1、工具栏=2、上传进度=3、列表=4。 */
.document-library { display: flex; flex-direction: column; }
/* 用户 2026-09-29：TAB 改成置顶后间距要重排 —— 原来"距顶 24px（容器 14 + 自身 margin 10）偏松、
   与下方搜索框之间 0px 贴在一起"。现在统一为：距顶 14px（容器内边距）、与搜索框 10px、搜索框与列表 12px。 */
.document-library__tabs { order: 1; align-self: center; margin-top: 0; margin-bottom: 10px; }
.document-library__toolbar { order: 2; }
.document-library__progress { order: 3; }
.document-library__body { order: 4; }

/* 用户 2026-09-25 ③：卡片行内四个动作按钮收窄，保证同一行放得下（原来是各自 padding 偏宽会折行）。 */
.document-card__actions {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 4px;
}
.document-card__actions > button {
  flex: 0 0 auto;
  height: 24px;
  padding: 0 7px;
  border-radius: 6px;
  font-size: 11.5px;
  line-height: 1;
  white-space: nowrap;
}
</style>



<style scoped>
/* 用户 2026-09-30：资料库列表的**统一分页**（布局规范第 4 条）—— 底部右对齐、与列表间距 12px。 */
.document-library__pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.index-policy__source {
  margin: 0 0 4px;
  font-weight: 600;
  color: #1f2937;
}

.index-policy__meta {
  margin: 0 0 14px;
  font-size: 12px;
  color: #64748b;
}

.index-policy__options {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.index-policy__hint {
  margin: 12px 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  line-height: 1.6;
}

.index-policy__reindex {
  font-size: 12px;
  color: #64748b;
}
</style>

<style scoped>
/* 用户 2026-09-30：修**卡片底部按钮溢出**，并把三个简单动作改成纯图标（悬停有 tooltip）。
   根因（按布局规范第 5 条 grep 全部声明后定位）：本文件后段又写了一次
   `.document-card__actions { flex-wrap: nowrap }` 且按钮 `flex: 0 0 auto`
   —— **后写的赢**，于是 4 个"图标+文字"按钮在最小卡宽 238px 下既不能换行也不能收缩，必然溢出。
   修法：① 预览/下载/删除只留图标（正方形、居中）；② 在最末恢复可换行，彻底消除溢出。 */
.document-card__actions { flex-wrap: wrap !important; }
.document-card__actions > button { min-width: 0; }
.document-card__actions > button.is-icon-only,
.document-card__actions .document-card__delete {
  width: 26px;
  padding: 0;
  justify-content: center;
}
</style>



<style scoped>
/* 用户 2026-09-30 修：删除图标看不见的根因 —— 上一轮那条"隐藏文字 span"的规则
   `.document-card__actions .document-card__delete > span { display: none }` **误伤了图标容器**：
   AntDV 的 `DeleteOutlined` 渲染为 `<span class="anticon"><svg/></span>`，于是图标被整块隐藏（实测 svg 尺寸 0×0）。
   而三个按钮的文字在上一步已经从**模板**里删掉了，这条 CSS 本就多余 —— 直接移除即修复。
   这里只保留"纯图标按钮压成方形"的规则（不再碰 span）。 */
.document-card__actions > button.is-icon-only,
.document-card__actions .document-card__delete {
  width: 26px;
  padding: 0;
  justify-content: center;
}
</style>
