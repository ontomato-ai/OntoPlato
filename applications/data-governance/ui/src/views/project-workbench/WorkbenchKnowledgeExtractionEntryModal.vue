<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useProjectStore } from '@/stores/project'
import { message } from 'ant-design-vue'
import api from '@/api'
import { formatProjectResourceSize } from '@/utils/projectResources.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  initialSourceKind: { type: String, default: 'datasource' },
})
const emit = defineEmits(['update:open', 'started'])

const projectStore = useProjectStore()
const route = useRoute()
const projectId = computed(() => (
  toPositiveNumber(projectStore.currentProjectId)
  || toPositiveNumber(route.params.projectId)
  || toPositiveNumber(route.query.project_id)
))

const creating = ref(false)
const createForm = ref({
  source_kind: 'datasource',
  datasource_id: undefined,
  document_file_ids: [],
})

const dataSources = ref([])
const loadingDataSources = ref(false)
const documentFiles = ref([])
const loadingDocumentFiles = ref(false)
const uploadingDocumentFile = ref(false)
const documentUploadProgress = ref(null)
const documentUploadInput = ref(null)

const visible = computed({
  get: () => props.open,
  set: value => emit('update:open', value),
})

const selectedDocumentFiles = computed(() => {
  const selectedIds = new Set(createForm.value.document_file_ids || [])
  return documentFiles.value.filter(item => selectedIds.has(item.file_id))
})

const selectedDocumentSummary = computed(() => {
  const files = selectedDocumentFiles.value
  if (!files.length) return ''
  if (files.length === 1) return files[0].file_name
  return t('{0} 个文档：{1}', [files.length, files.map(item => item.file_name).join('、')])
})

watch(
  [() => props.open, projectId, () => props.initialSourceKind],
  ([isOpen, currentProjectId, initialSourceKind]) => {
    if (isOpen && currentProjectId) {
      createForm.value.source_kind = initialSourceKind === 'document' ? 'document' : 'datasource'
      loadSelectableResources()
    }
  },
  { immediate: true },
)

function toPositiveNumber(value) {
  const numberValue = Number(value || 0)
  return Number.isFinite(numberValue) && numberValue > 0 ? numberValue : null
}

function extractList(payload, keys) {
  if (Array.isArray(payload)) return payload
  if (!payload || typeof payload !== 'object') return []
  for (const key of keys) {
    if (Array.isArray(payload[key])) return payload[key]
  }
  if (payload.data && typeof payload.data === 'object') {
    return extractList(payload.data, keys)
  }
  return []
}

function loadSelectableResources() {
  fetchDataSources()
  fetchDocumentFiles()
}

function resetCreateForm() {
  createForm.value = {
    source_kind: 'datasource',
    datasource_id: undefined,
    document_file_ids: [],
  }
}

function resetTransientState() {
  creating.value = false
  uploadingDocumentFile.value = false
}

function closeModal() {
  visible.value = false
  resetCreateForm()
  resetTransientState()
}

async function handleCreateTask() {
  if (!projectId.value) return
  if (createForm.value.source_kind === 'datasource' && !createForm.value.datasource_id) {
    message.warning(t('请选择数据来源'))
    return
  }
  if (createForm.value.source_kind === 'document' && !createForm.value.document_file_ids?.length) {
    message.warning(t('请选择文档'))
    return
  }

  creating.value = true
  try {
    const response = await api.knowledge.createExtractionJob(buildCreateTaskPayload())
    creating.value = false
    closeModal()
    // 成功提示统一由父组件（工作台 handleKnowledgeExtractionStarted）按真实结果显示：
    // 文档任务直接交给 AI 对话执行，数据来源任务只预填对话框等用户确认。
    // 这里不再自行报成功——提取进度弹框已随后台任务链路一并删除，
    // 本组件与父组件各报一次还会出现两条互相矛盾的提示。
    emit('started', response)
  } catch (error) {
    console.error('Failed to create knowledge extraction:', error)
    message.error(error?.message || t('创建知识提取失败'))
  } finally {
    creating.value = false
  }
}

function buildCreateTaskPayload() {
  if (createForm.value.source_kind === 'document') {
    return buildDocumentCreateTaskPayload()
  }
  return {
    project_id: projectId.value,
    source_kind: 'datasource',
    datasource_id: createForm.value.datasource_id,
  }
}

function buildDocumentCreateTaskPayload() {
  const files = selectedDocumentFiles.value
  const selectedDocumentFile = files[0] || {}
  const fileNames = files.map(item => item.file_name).filter(Boolean)
  return {
    project_id: projectId.value,
    source_kind: 'document',
    source_name: files.length > 1 ? t('{0} 个文档', [files.length]) : selectedDocumentFile.file_name,
    options: {
      file_id: selectedDocumentFile.file_id,
      file_name: selectedDocumentFile.file_name,
      file_path: selectedDocumentFile.file_path,
      file_type: selectedDocumentFile.file_type,
      file_ids: selectedDocumentFiles.value.map(item => item.file_id),
      file_names: fileNames,
      files: selectedDocumentFiles.value.map(item => ({
        file_id: item.file_id,
        file_name: item.file_name,
        file_path: item.file_path,
        file_type: item.file_type,
        file_size: item.file_size,
      })),
      source_kind: 'document',
    },
  }
}

function triggerDocumentUpload() {
  documentUploadInput.value?.click()
}

async function handleDocumentUploadChange(event) {
  const target = event.target
  const selectedFiles = Array.from(target?.files || []).filter(Boolean)
  if (target) target.value = ''
  if (!selectedFiles.length || !projectId.value) return
  const supportedFiles = selectedFiles.filter(file => isSupportedDocumentFile({ file_name: file.name, file_type: file.type }))
  const unsupportedCount = selectedFiles.length - supportedFiles.length
  if (!supportedFiles.length) {
    message.warning(t('当前文件类型暂不支持作为知识文档'))
    return
  }
  uploadingDocumentFile.value = true
  documentUploadProgress.value = null
  try {
    const uploadedFiles = []
    for (const [index, file] of supportedFiles.entries()) {
      const response = await api.files.upload(projectId.value, file, {
        module: 'knowledge_extraction',
        entity_type: 'knowledge_extraction_task',
        onProgress: (event = {}) => {
          documentUploadProgress.value = {
            fileName: event.fileName || file.name,
            index: index + 1,
            total: supportedFiles.length,
            loaded: Number(event.loaded || 0),
            totalBytes: Number(event.total || file.size || 0),
            percent: Math.max(0, Math.min(100, Math.round(Number(event.percent || 0)))),
          }
        },
      })
      const data = response.data || response
      uploadedFiles.push({
        file_id: data.file_id,
        file_name: data.file_name || file.name,
        file_path: data.file_path,
        file_type: data.file_type || file.type,
        file_size: data.file_size || file.size,
        module: data.module || 'knowledge_extraction',
        entity_type: data.entity_type || 'knowledge_extraction_task',
        uploaded_at: data.uploaded_at,
      })
    }
    documentFiles.value = [
      ...uploadedFiles,
      ...documentFiles.value.filter(item => !uploadedFiles.some(file => file.file_id === item.file_id)),
    ]
    createForm.value.document_file_ids = uploadedFiles.map(item => item.file_id)
    message.success(t('{0} 个文档已上传并选中{1}', [uploadedFiles.length, unsupportedCount ? t('，{0} 个文件类型不支持已跳过', [unsupportedCount]) : '']))
  } catch (error) {
    console.error('Failed to upload document file:', error)
    message.error(error?.message || t('上传文档失败'))
  } finally {
    uploadingDocumentFile.value = false
    documentUploadProgress.value = null
  }
}

const documentUploadProgressLabel = computed(() => {
  const info = documentUploadProgress.value
  if (!info) return ''
  const position = Number(info.total) > 1 ? t('（第 {0}/{1} 个）', [info.index, info.total]) : ''
  return t('正在上传{0}：{1}', [position, info.fileName])
})

const documentUploadProgressDetail = computed(() => {
  const info = documentUploadProgress.value
  if (!info) return ''
  const loaded = formatProjectResourceSize(info.loaded) || '0 B'
  const total = formatProjectResourceSize(info.totalBytes)
  return `${info.percent}%${total ? ` · ${loaded} / ${total}` : ''}`
})

async function fetchDataSources() {
  if (!projectId.value) return
  loadingDataSources.value = true
  try {
    const response = await api.dataAccess.listSources({ project_id: projectId.value })
    dataSources.value = extractList(response, ['sources', 'items', 'data_sources'])
  } catch (error) {
    console.error('Failed to fetch data sources:', error)
    dataSources.value = []
  } finally {
    loadingDataSources.value = false
  }
}

async function fetchDocumentFiles() {
  if (!projectId.value) return
  loadingDocumentFiles.value = true
  try {
    const response = await api.files.list(projectId.value, {
      module: 'knowledge_extraction',
      entity_type: 'knowledge_extraction_task',
    })
    const files = extractList(response, ['files', 'items'])
    documentFiles.value = files.filter(isSupportedDocumentFile)
  } catch (error) {
    console.error('Failed to fetch document files:', error)
    documentFiles.value = []
  } finally {
    loadingDocumentFiles.value = false
  }
}

function isSupportedDocumentFile(file) {
  const fileName = String(file?.file_name || '').toLowerCase()
  const fileType = String(file?.file_type || '').toLowerCase()
  return [
    '.docx',
    '.doc',
    '.pdf',
    '.txt',
    '.md',
    '.pptx',
    '.ppt',
    '.json',
    '.jsonl',
    '.xlsx',
    '.xls',
    '.csv',
    '.tsv',
    '.zip',
  ].some(ext => fileName.endsWith(ext) || fileType.includes(ext.slice(1)))
}
</script>

<template>
  <a-modal
    v-model:open="visible"
    :title="$t('提取知识')"
    :confirm-loading="creating"
    width="600px"
    @ok="handleCreateTask"
    @cancel="closeModal"
  >
    <a-form layout="vertical">
      <a-tabs
        v-model:active-key="createForm.source_kind"
        size="small"
        class="knowledge-source-tabs"
      >
        <a-tab-pane
          key="datasource"
          :tab="$t('数据来源')"
        >
          <a-form-item
            :label="$t('数据来源')"
            required
          >
            <a-select
              v-model:value="createForm.datasource_id"
              :placeholder="$t('请选择数据来源')"
              :loading="loadingDataSources"
              style="width: 100%"
            >
              <a-select-option
                v-for="ds in dataSources"
                :key="ds.id"
                :value="ds.id"
              >
                {{ ds.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <div class="source-feature-panel">
            <div class="source-feature-title"> {{ $t('从数据来源提取什么') }} </div>
            <ul class="source-feature-list">
              <li><strong>{{ $t('语义') }}</strong>{{ $t('：表与字段的中文名、注释、码表枚举 → 术语与属性语义。') }}</li>
              <li><strong>{{ $t('关系') }}</strong>{{ $t('：主键、唯一键、外键，加上全量值的重叠核验 → 可验证的来源关系（只提名候选，核验通过才落库，不按 ID 后缀猜关系）。') }}</li>
              <li><strong>{{ $t('数据') }}</strong>{{ $t('：受控样本与已解析的业务行 → 业务对象、口径与约束规则、状态流转（流程）、业务问题依据。') }}</li>
            </ul>
            <div class="source-feature-foot"> {{ $t('产出对象 / 关系 / 术语 / 规则 / 流程与业务问题，每条都带依据、可回溯可修改。 新产出的资产状态是「候选」；建模真正引用它之后会自动变成「已采纳」，人工也可以把它标记为「已废弃」。') }} </div>
          </div>
        </a-tab-pane>

        <a-tab-pane
          key="document"
          :tab="$t('文档')"
        >
          <a-form-item
            :label="$t('文档')"
            required
          >
            <a-select
              v-model:value="createForm.document_file_ids"
              :placeholder="$t('请选择一个或多个已上传文档')"
              :loading="loadingDocumentFiles"
              mode="multiple"
              show-search
              option-filter-prop="label"
              :max-tag-count="3"
              style="width: 100%"
            >
              <a-select-option
                v-for="file in documentFiles"
                :key="file.file_id"
                :value="file.file_id"
                :label="file.file_name"
              >
                {{ file.file_name }}
              </a-select-option>
            </a-select>
            <div class="document-upload-panel">
              <div class="document-upload-copy">
                <div class="document-upload-title"> {{ $t('上传新文档') }} </div>
                <div class="document-upload-desc"> {{ $t('Word / PDF / PPT / Markdown / TXT，ZIP 压缩包自动展开') }} </div>
                <div
                  v-if="selectedDocumentFiles.length"
                  class="document-selected-file"
                > {{ $t('已选择：\u007b0\u007d', [selectedDocumentSummary]) }}
                </div>
                <div
                  v-if="uploadingDocumentFile && documentUploadProgress"
                  class="document-upload-progress"
                  data-testid="knowledge-document-upload-progress"
                >
                  <div class="document-upload-progress-head">
                    <span class="document-upload-progress-title">{{ documentUploadProgressLabel }}</span>
                    <span class="document-upload-progress-meta">{{ documentUploadProgressDetail }}</span>
                  </div>
                  <a-progress :percent="documentUploadProgress.percent" :show-info="false" size="small" />
                </div>
              </div>
              <a-button
                type="primary"
                ghost
                size="small"
                :loading="uploadingDocumentFile"
                @click="triggerDocumentUpload"
              > {{ $t('选择多个文件') }} </a-button>
              <input
                ref="documentUploadInput"
                class="visually-hidden-file-input"
                type="file"
                accept=".doc,.docx,.pdf,.txt,.md,.json,.jsonl,.xlsx,.xls,.csv,.tsv,.zip"
                multiple
                tabindex="-1"
                aria-hidden="true"
                @change="handleDocumentUploadChange"
              >
            </div>
            <div
              v-if="!loadingDocumentFiles && !documentFiles.length"
              class="form-help"
            > {{ $t('暂无可选文档。可以在这里上传新文档，或直接在 AI 工作台上传文件并说明要提取的知识。') }} </div>
          </a-form-item>
          <div class="source-feature-panel">
            <div class="source-feature-title"> {{ $t('从文档提取什么') }} </div>
            <ul class="source-feature-list">
              <li><strong>{{ $t('对象与属性') }}</strong>{{ $t('：可独立指认的业务概念及其字段含义。') }}</li>
              <li><strong>{{ $t('关系、术语、规则') }}</strong>{{ $t('：业务连接，口径与同义表达，条件与约束。') }}</li>
              <li><strong>{{ $t('流程与业务问题') }}</strong>{{ $t('：有序业务活动，以及依据中明确表达的业务问题。') }}</li>
            </ul>
            <div class="source-feature-title"> {{ $t('支持哪些文档') }} </div>
            <div class="source-feature-foot"> {{ $t('Word（.doc/.docx）、PDF、PPT（.ppt/.pptx）、Markdown / TXT（.md/.markdown/.txt），ZIP 压缩包自动展开为多份文档；每条结论都保留文档分块依据，可回溯原文。') }} </div>
            <div class="source-feature-highlight">
              <strong>{{ $t('带图 / 扫描件 PDF') }}</strong>{{ $t('：平台先用本地离线 OCR 把页面上的文字取出来，再交给纯文本大模型萃取——不需要多模态大模型，同一套文本模型即可完成多种格式文档的知识萃取。') }} </div>
          </div>
        </a-tab-pane>
      </a-tabs>
    </a-form>
  </a-modal>
</template>

<style scoped>
/* 提取来源用全站通用的下划线页签（antd line 型），不再用 segmented */
.knowledge-source-tabs :deep(.ant-tabs-nav) {
  margin-bottom: 12px;
}
.knowledge-source-tabs :deep(.ant-tabs-tab) {
  padding: 8px 0;
  font-size: 13px;
}
.knowledge-source-tabs :deep(.ant-tabs-tab + .ant-tabs-tab) {
  margin-left: 24px;
}
.source-feature-panel {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}
.source-feature-title {
  color: #1f2937;
  font-size: 12px;
  font-weight: 600;
  line-height: 18px;
}
.source-feature-list {
  margin: 0;
  padding-left: 18px;
  color: #475569;
  font-size: 12px;
  line-height: 19px;
}
.source-feature-list strong {
  color: #1f2937;
  font-weight: 600;
}
.source-feature-foot {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.source-feature-highlight {
  padding: 8px 10px;
  border-radius: 6px;
  background: #eef4ff;
  color: #1e3a8a;
  font-size: 12px;
  line-height: 18px;
}
.source-feature-highlight strong {
  font-weight: 600;
}
.document-upload-panel {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid #d9e2ec;
  border-radius: 8px;
  background: #f8fafc;
}
.document-upload-copy {
  min-width: 0;
}
.document-upload-title {
  color: #1f2937;
  font-size: 13px;
  font-weight: 600;
  line-height: 20px;
}
.document-upload-desc {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.document-selected-file {
  margin-top: 2px;
  color: #2563eb;
  font-size: 12px;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 上传进度：分片上传按分片回传，直传按 HTTP 上传事件回传 */
.document-upload-progress {
  display: grid;
  gap: 4px;
  margin-top: 6px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #f8fafc;
}
.document-upload-progress-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
}
.document-upload-progress-title {
  min-width: 0;
  overflow: hidden;
  color: #1f2937;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.document-upload-progress-meta {
  flex: none;
  color: #64748b;
  font-size: 11px;
}
.visually-hidden-file-input {
  position: fixed;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
  overflow: hidden;
}
.form-help {
  margin-top: 8px;
  color: #7b8794;
  font-size: 12px;
}
</style>
