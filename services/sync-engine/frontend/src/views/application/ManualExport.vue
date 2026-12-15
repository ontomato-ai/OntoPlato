<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { DownOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import request from '@/utils/request'
import { useProjectStore } from '@/stores/project'
import { formatAppDateTime } from '@/utils/time.js'

const projectStore = useProjectStore()
const currentProjectId = computed(() => projectStore.currentProjectId)

// --- namespace select（从项目命名空间选择；支持快捷新建） ---
const namespaceInput = ref('')
const namespaces = ref([])
const namespaceLoading = ref(false)
const namespaceCreateOpen = ref(false)
const namespaceCreating = ref(false)
const namespaceForm = ref({
  name: '',
  display_name: '',
  description: '',
  is_default: false,
  create_on_m3: true,
})
const namespaceOptions = computed(() => namespaces.value.map(item => ({
  value: item.name,
  label: `${
    item.display_name && item.display_name !== item.name
      ? `${item.display_name}（${item.name}）`
      : item.name
  }${item.is_default ? ' · 默认' : ''}`,
})))

// --- generate ---
const generating = ref(false)
const generateError = ref(null)
const excludeIdentityConflicts = ref(false)

// --- history ---
const history = ref([])
const historyLoading = ref(false)
const archiveDownloadingId = ref(null)
const archiveDownloadNotice = ref(null)
const pendingAutoDownloadIds = new Set()
let historyPollTimer = null
let archiveDownloadNoticeTimer = null
let archiveDownloadRequestToken = 0

const hasActiveExport = computed(() => history.value.some(record => (
  ['queued', 'running'].includes(record.status)
  && String(record.namespace || '') === String(namespaceInput.value || '').trim()
)))

async function fetchNamespaces() {
  const projectId = currentProjectId.value
  if (!projectId) return
  namespaceLoading.value = true
  try {
    const response = await request({
      url: `/v1/projects/${projectId}/namespaces`,
      method: 'get',
      silentError: true,
    })
    const data = response?.data || response
    namespaces.value = Array.isArray(data?.items) ? data.items : (Array.isArray(data) ? data : [])
    if (!namespaceInput.value && namespaces.value.length) {
      const preferred = namespaces.value.find(item => item.is_default) || namespaces.value[0]
      namespaceInput.value = preferred.name
    }
  } catch {
    namespaces.value = []
  } finally {
    namespaceLoading.value = false
  }
}

function openNamespaceCreate() {
  namespaceForm.value = {
    name: '',
    display_name: '',
    description: '',
    is_default: false,
    create_on_m3: true,
  }
  namespaceCreateOpen.value = true
}

async function createNamespace() {
  const name = String(namespaceForm.value.name || '').trim()
  if (!name) {
    message.warning('请输入命名空间名称')
    return
  }
  if (!/^[a-z][a-z0-9_]*$/.test(name)) {
    message.warning('命名空间名称需以小写字母开头，只能包含小写字母、数字和下划线')
    return
  }
  namespaceCreating.value = true
  try {
    await request({
      url: `/v1/projects/${currentProjectId.value}/namespaces`,
      method: 'post',
      data: { ...namespaceForm.value, name },
    })
    message.success('命名空间已创建')
    namespaceCreateOpen.value = false
    await fetchNamespaces()
    namespaceInput.value = name
  } catch (error) {
    message.error(error?.message || '创建命名空间失败')
  } finally {
    namespaceCreating.value = false
  }
}

onMounted(async () => {
  if (currentProjectId.value) {
    await Promise.all([loadHistory(), fetchNamespaces()])
  }
  historyPollTimer = window.setInterval(() => {
    if (history.value.some(record => ['queued', 'running'].includes(record.status))) {
      loadHistory({ silent: true })
    }
  }, 2000)
})

onBeforeUnmount(() => {
  if (historyPollTimer) window.clearInterval(historyPollTimer)
  if (archiveDownloadNoticeTimer) window.clearTimeout(archiveDownloadNoticeTimer)
  historyPollTimer = null
  archiveDownloadNoticeTimer = null
  archiveDownloadRequestToken += 1
})

watch(currentProjectId, async projectId => {
  generateError.value = null
  namespaceInput.value = ''
  namespaces.value = []
  history.value = []
  if (projectId) fetchNamespaces()
  pendingAutoDownloadIds.clear()
  archiveDownloadingId.value = null
  archiveDownloadNotice.value = null
  archiveDownloadRequestToken += 1
  if (archiveDownloadNoticeTimer) window.clearTimeout(archiveDownloadNoticeTimer)
  archiveDownloadNoticeTimer = null
  if (!projectId) return
  await loadHistory()
})

async function loadHistory({ silent = false } = {}) {
  const projectId = currentProjectId.value
  if (!projectId) return
  if (!silent) historyLoading.value = true
  try {
    const res = await api.application.getManualExportHistory(projectId)
    const items = Array.isArray(res) ? res : (res?.items || [])
    history.value = items
    items.forEach(record => {
      if (record.status === 'completed' && pendingAutoDownloadIds.has(record.id)) {
        pendingAutoDownloadIds.delete(record.id)
        downloadArchive(record)
      }
      if (record.status === 'failed' && pendingAutoDownloadIds.has(record.id)) {
        pendingAutoDownloadIds.delete(record.id)
        const detail = record.error_detail || {}
        generateError.value = {
          message: String(detail.message || record.error_message || 'MQL 导出失败').trim(),
          code: String(detail.code || '').trim(),
          stage: String(detail.stage || '').trim(),
          reasons: Array.isArray(detail.blockers)
            ? [...new Set(detail.blockers.map(item => String(item?.reason || '').trim()).filter(Boolean))]
            : [],
        }
      }
      if (record.status === 'cancelled') pendingAutoDownloadIds.delete(record.id)
    })
  } catch {
    // Keep the last successful snapshot; a transient proxy error must not erase history.
  } finally {
    if (!silent) historyLoading.value = false
  }
}

function downloadFile(url, filename) {
  const token = localStorage.getItem('accessToken')
  fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
    .then(resp => {
      if (!resp.ok) throw new Error(`下载失败: ${resp.status}`)
      return resp.blob()
    })
    .then(blob => {
      const blobUrl = window.URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = blobUrl
      a.download = filename
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      window.URL.revokeObjectURL(blobUrl)
    })
    .catch(e => message.error(e.message))
}

function scheduleArchiveNoticeClear(delay = 4000) {
  if (archiveDownloadNoticeTimer) window.clearTimeout(archiveDownloadNoticeTimer)
  archiveDownloadNoticeTimer = window.setTimeout(() => {
    archiveDownloadNotice.value = null
    archiveDownloadNoticeTimer = null
  }, delay)
}

async function downloadArchive(record) {
  const projectId = currentProjectId.value
  const artifacts = record.artifacts || []
  if (!projectId || !artifacts.length) {
    message.warning('该记录无可下载文件')
    return
  }
  if (archiveDownloadingId.value === record.id) return
  archiveDownloadingId.value = record.id
  const requestToken = ++archiveDownloadRequestToken
  if (archiveDownloadNoticeTimer) window.clearTimeout(archiveDownloadNoticeTimer)
  archiveDownloadNotice.value = {
    recordId: record.id,
    phase: 'preparing',
  }
  // Paint the feedback before the potentially slow archive-preparation request.
  await nextTick()
  const url = `/api/v1/application/manual-export/${record.id}/archive?project_id=${projectId}`
  const token = localStorage.getItem('accessToken')
  try {
    const response = await fetch(url, {
      method: 'HEAD',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    })
    if (!response.ok) throw new Error(`归档准备失败: ${response.status}`)
    if (requestToken !== archiveDownloadRequestToken) return

    archiveDownloadNotice.value = {
      recordId: record.id,
      phase: 'starting',
    }
    await nextTick()
    // Let the browser stream the ZIP directly instead of materializing a
    // large Blob in the renderer process.
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `manual-export-${record.id}.zip`
    anchor.rel = 'noopener'
    document.body.appendChild(anchor)
    anchor.click()
    document.body.removeChild(anchor)
    message.success('归档已准备，下载已开始')
    scheduleArchiveNoticeClear()
  } catch (error) {
    if (requestToken !== archiveDownloadRequestToken) return
    const detail = error?.message || '归档下载失败'
    archiveDownloadNotice.value = {
      recordId: record.id,
      phase: 'error',
      message: detail,
    }
    message.error(detail)
    scheduleArchiveNoticeClear(6000)
  } finally {
    if (requestToken === archiveDownloadRequestToken) {
      archiveDownloadingId.value = null
    }
  }
}

async function generateExport() {
  const projectId = currentProjectId.value
  if (!projectId) { message.warning('请先从顶栏选择项目'); return }
  const namespace = String(namespaceInput.value || '').trim()
  if (!namespace) { message.warning('请选择命名空间'); return }

  generating.value = true
  generateError.value = null
  try {
    const record = await api.application.manualExportGenerate(projectId, {
      project_id: projectId,
      namespace,
      identity_conflict_policy: excludeIdentityConflicts.value
        ? 'exclude_conflicting_objects'
        : 'block',
    })
    pendingAutoDownloadIds.add(record.id)
    message.success('MQL 导出任务已创建，完成后将自动下载')
    await loadHistory()
  } catch (e) {
    const detail = e?.apiDetail && typeof e.apiDetail === 'object' ? e.apiDetail : {}
    const reasons = Array.isArray(detail.blockers)
      ? [...new Set(detail.blockers.map(item => String(item?.reason || '').trim()).filter(Boolean))]
      : []
    generateError.value = {
      message: String(detail.message || e?.message || 'MQL 导出失败').trim(),
      code: String(detail.code || '').trim(),
      stage: String(detail.stage || '').trim(),
      reasons,
      identityConflictFilter: detail.identity_conflict_filter || {},
    }
    message.error('MQL 导出未生成，请查看页面中的具体原因')
    await loadHistory({ silent: true })
  } finally {
    generating.value = false
  }
}

function handleGenerate() {
  return generateExport()
}

async function handleCancelExport(recordId) {
  if (generating.value) return
  const projectId = currentProjectId.value
  if (!projectId || !recordId) return
  generating.value = true
  try {
    await api.application.cancelManualExport(projectId, recordId)
    pendingAutoDownloadIds.delete(recordId)
    message.info('已取消本次 MQL 导出')
    await loadHistory({ silent: true })
  } catch (e) {
    message.error(e?.message || '取消失败，请稍后重试')
  } finally {
    generating.value = false
  }
}

function handleDownload(recordId, fileKey, filename) {
  const projectId = currentProjectId.value
  if (!projectId) return
  const url = `/api/v1/application/manual-export/${recordId}/download/${fileKey}?project_id=${projectId}`
  downloadFile(url, filename)
}

function isSchemaArtifact(file) {
  return String(file?.type || file?.key || '').includes('schema')
}

function schemaArtifacts(record) {
  return (record.artifacts || []).filter(isSchemaArtifact)
}

function dataArtifacts(record) {
  return (record.artifacts || []).filter(file => !isSchemaArtifact(file))
}

function formatDateTime(value) {
  return value ? formatAppDateTime(value) : '--'
}

const fileLabelMap = {
  namespace_ddl: '命名空间 DDL',
  class_ddl: '对象类 DDL',
  edge_ddl: '关系类 DDL',
  object_data: '对象数据 INSERT',
  relation_data: '关系数据 INSERT',
  m3_object_data_mql: '对象数据 INSERT',
  m3_relation_data_mql: '关系数据 INSERT',
}

const columns = [
  { title: 'ID', dataIndex: 'id', key: 'id', width: 60 },
  { title: '命名空间', key: 'namespace', width: 140 },
  { title: '状态', key: 'status', width: 120 },
  // 窄栏里「文件列表」原来宽度自适应，被压到只剩一个字宽 → 表头竖排。
  // 给定宽度并配合表格横向滚动，列宽才稳定可读。
  { title: '文件列表', key: 'files', width: 220 },
  { title: '导出时间', key: 'created_at', width: 150 },
  { title: '操作', key: 'action', width: 120, align: 'center' },
]

const statusConfig = {
  queued: { color: 'default', label: '等待执行' },
  running: { color: 'processing', label: '生成中' },
  completed: { color: 'success', label: '已完成' },
  failed: { color: 'error', label: '失败' },
  cancelled: { color: 'default', label: '已取消' },
}

function exportStatus(record) {
  return statusConfig[record.status] || statusConfig.completed
}
</script>

<template>
  <div class="manual-export">
    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="toolbar-left">
        <a-select
          v-model:value="namespaceInput"
          :options="namespaceOptions"
          :loading="namespaceLoading"
          placeholder="选择导出命名空间"
          style="width: 260px"
          show-search
          allow-clear
          option-filter-prop="label"
        >
          <template #notFoundContent>
            <span>当前项目还没有命名空间，请先新建</span>
          </template>
        </a-select>
        <a-button size="small" @click="openNamespaceCreate">+ 新建命名空间</a-button>
        <a-button
          type="primary"
          :loading="generating || hasActiveExport"
          :disabled="hasActiveExport || !namespaceInput"
          @click="handleGenerate"
        >
          一键生成并下载
        </a-button>
        <a-checkbox v-model:checked="excludeIdentityConflicts">
          仅过滤身份冲突对象及关联关系，保留原始数据
        </a-checkbox>
      </div>
    </div>

    <a-alert
      v-if="archiveDownloadNotice"
      :type="archiveDownloadNotice.phase === 'error' ? 'error' : 'info'"
      show-icon
      closable
      class="archive-download-notice"
      @close="archiveDownloadNotice = null"
    >
      <template #icon>
        <a-spin
          v-if="archiveDownloadNotice.phase !== 'error'"
          size="small"
        />
      </template>
      <template #message>
        <span v-if="archiveDownloadNotice.phase === 'preparing'">
          正在准备打包文件，请稍候
        </span>
        <span v-else-if="archiveDownloadNotice.phase === 'starting'">
          归档已准备，正在启动浏览器下载
        </span>
        <span v-else>
          打包下载失败
        </span>
      </template>
      <template #description>
        <span v-if="archiveDownloadNotice.phase === 'preparing'">
          文件较多时准备过程可能需要一些时间，页面会在准备完成后自动开始下载。
        </span>
        <span v-else-if="archiveDownloadNotice.phase === 'starting'">
          请留意浏览器下载栏；如果没有出现下载记录，请稍后重试。
        </span>
        <span v-else>
          {{ archiveDownloadNotice.message || '请稍后重试。' }}
        </span>
      </template>
    </a-alert>

    <a-alert
      v-if="generateError"
      type="error"
      show-icon
      closable
      message="MQL 导出未生成"
      @close="generateError = null"
    >
      <template #description>
        <div class="export-error-detail">
          <p>{{ generateError.message }}</p>
          <ul v-if="generateError.reasons.length">
            <li
              v-for="reason in generateError.reasons"
              :key="reason"
            >
              {{ reason }}
            </li>
          </ul>
          <p v-if="generateError.identityConflictFilter?.conflicting_identity_count">
            已识别 {{ generateError.identityConflictFilter.conflicting_identity_count }} 个冲突对象身份，
            涉及 {{ generateError.identityConflictFilter.affected_source_row_count || 0 }} 行。
            如需保留其他可用数据，可勾选“仅过滤身份冲突对象及关联关系，保留原始数据”后重试。
          </p>
          <span v-if="generateError.code || generateError.stage" class="export-error-meta">
            {{ [generateError.code && `错误码：${generateError.code}`, generateError.stage && `阶段：${generateError.stage}`].filter(Boolean).join(' · ') }}
          </span>
        </div>
      </template>
    </a-alert>

    <!-- 历史记录表格 -->
    <a-table
      :columns="columns"
      :data-source="history"
      :loading="historyLoading"
      row-key="id"
      :pagination="{ pageSize: 10, showSizeChanger: true, showTotal: total => `共 ${total} 条` }"
      size="middle"
      class="export-table"
      :scroll="{ x: 810 }"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'namespace'">
          <span class="ns-text">{{ record.namespace }}</span>
        </template>
        <template v-if="column.key === 'status'">
          <a-tag :color="exportStatus(record).color">
            {{ exportStatus(record).label }}<template v-if="record.status === 'running'"> {{ record.progress_percent || 0 }}%</template>
          </a-tag>
        </template>
        <template v-if="column.key === 'files'">
          <span
            v-if="record.status === 'failed'"
            class="export-row-error"
            :title="record.error_message || '导出失败'"
          >
            {{ record.error_message || '导出失败' }}
          </span>
          <a-space
            v-else
            wrap
            :size="4"
          >
            <a-button
              v-for="f in schemaArtifacts(record)"
              :key="f.key"
              type="link"
              size="small"
              :disabled="record.status !== 'completed'"
              @click="handleDownload(record.id, f.key, f.filename || `${f.key}.mql`)"
            >
              {{ f.label || fileLabelMap[f.type] || fileLabelMap[f.key] }}
            </a-button>
            <a-button
              v-if="dataArtifacts(record).length === 1"
              type="link"
              size="small"
              :disabled="record.status !== 'completed'"
              @click="handleDownload(record.id, dataArtifacts(record)[0].key, dataArtifacts(record)[0].filename || `${dataArtifacts(record)[0].key}.mql`)"
            >
              {{ dataArtifacts(record)[0].label || fileLabelMap[dataArtifacts(record)[0].type] || fileLabelMap[dataArtifacts(record)[0].key] }}
            </a-button>
            <a-dropdown
              v-if="dataArtifacts(record).length > 1"
              :disabled="record.status !== 'completed'"
            >
              <a-button
                type="link"
                size="small"
                :disabled="record.status !== 'completed'"
              >
                数据文件 ({{ dataArtifacts(record).length }})
                <DownOutlined />
              </a-button>
              <template #overlay>
                <a-menu class="export-files-menu">
                  <a-menu-item
                    v-for="f in dataArtifacts(record)"
                    :key="f.key"
                    @click="handleDownload(record.id, f.key, f.filename || `${f.key}.mql`)"
                  >
                    {{ f.label || fileLabelMap[f.type] || fileLabelMap[f.key] }}
                  </a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </a-space>
          <a-tag
            v-if="record.quality_filter?.mode === 'exclude_conflicting_objects'"
            color="orange"
          >
            已过滤 {{ record.quality_filter.excluded_object_count || 0 }} 个对象、
            {{ record.quality_filter.excluded_relation_count || 0 }} 条关系
          </a-tag>
        </template>
        <template v-if="column.key === 'created_at'">
          <span class="meta-text">{{ formatDateTime(record.created_at) }}</span>
        </template>
        <template v-if="column.key === 'action'">
          <a-button
            v-if="['queued', 'running'].includes(record.status)"
            type="link"
            danger
            size="small"
            :loading="generating"
            @click="handleCancelExport(record.id)"
          >
            取消
          </a-button>
          <a-button
            v-else
            type="link"
            size="small"
            :disabled="record.status !== 'completed' || !(record.artifacts || []).length"
            :loading="archiveDownloadingId === record.id"
            @click="downloadArchive(record)"
          >
            打包下载
          </a-button>
        </template>
      </template>
      <template #emptyText>
        <div style="padding: 40px 0; color: #94a3b8">
          暂无导出记录，请选择命名空间后点击「一键生成并下载」
        </div>
      </template>
    </a-table>

    <a-modal
      v-model:open="namespaceCreateOpen"
      title="新建命名空间"
      :width="480"
      :confirm-loading="namespaceCreating"
      ok-text="创建并选中"
      @ok="createNamespace"
    >
      <a-form layout="vertical" :disabled="namespaceCreating">
        <a-form-item label="命名空间名称" required>
          <a-input v-model:value="namespaceForm.name" placeholder="小写字母+数字+下划线，如 ns_project2" />
        </a-form-item>
        <a-form-item label="展示名称">
          <a-input v-model:value="namespaceForm.display_name" placeholder="中文名称（选填）" />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea v-model:value="namespaceForm.description" placeholder="用途说明（选填）" :rows="2" />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="namespaceForm.is_default">设为默认命名空间</a-checkbox>
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="namespaceForm.create_on_m3">同时在 M3 上创建</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.manual-export {
  display: flex;
  flex-direction: column;
  gap: 16px;
  height: 100%;
}

.export-row-error {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  color: #cf1322;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 12px;
}

.toolbar-left {
  /* 窄栏修正（2026-10-11）：输入框 + 按钮 + 长文案复选框并排会顶出卡片被裁，
     改为可折行；复选框文案允许换行，不再横向溢出。 */
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  min-width: 0;
}

.toolbar-left :deep(.ant-checkbox-wrapper) {
  align-items: flex-start;
  max-width: 100%;
  white-space: normal;
  line-height: 18px;
}

.archive-download-notice {
  margin-bottom: 0;
}

.export-table :deep(.ant-table-thead > tr > th) {
  background: #fafafa;
  font-weight: 500;
}

.ns-text {
  font-weight: 500;
  color: #1e293b;
  font-size: 13px;
}

.meta-text {
  color: #64748b;
  font-size: 12px;
}

.export-error-detail p {
  margin: 0;
}

.export-error-detail ul {
  margin: 8px 0 0;
  padding-left: 18px;
}

.export-error-meta {
  display: inline-block;
  margin-top: 8px;
  color: #8c8c8c;
  font-size: 12px;
}

.export-files-menu {
  max-height: 320px;
  overflow-y: auto;
}

</style>
