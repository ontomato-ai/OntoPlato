<template>
  <section class="smartqa-semantic-page">
    <header class="smartqa-semantic-header">
      <div>
        <span>ONN 绑定问数能力</span>
        <h2>{{ pageTitle }}同步</h2>
        <p>{{ pageDescription }}</p>
      </div>
      <div class="smartqa-semantic-actions">
        <a-button
          @click="openUploadModal"
        >
          <template #icon><UploadOutlined /></template>
          上传{{ pageTitle }}
        </a-button>
        <a-button
          :loading="loading"
          @click="loadDiff"
        >
          刷新差异
        </a-button>
        <a-button
          :loading="pullLoading"
          @click="pullFromSmartqa"
        >
          从问数系统更新
        </a-button>
        <a-button
          type="primary"
          :loading="publishLoading"
          :disabled="!publishableRows.length"
          @click="publishRows(publishableRows)"
        >
          发布到问数
        </a-button>
      </div>
    </header>

    <a-alert
      v-if="errorMessage"
      class="smartqa-semantic-alert"
      type="warning"
      show-icon
      :message="errorMessage"
    />

    <section class="smartqa-semantic-summary">
      <article
        v-for="item in semanticSummaryItems"
        :key="item.label"
      >
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
      </article>
    </section>

    <section
      v-if="targetInfo"
      class="smartqa-semantic-target"
    >
      <span>目标问数系统</span>
      <strong>{{ targetInfo.name || 'ONN 绑定问数系统' }}</strong>
      <em>{{ targetInfo.endpoint }}</em>
    </section>

    <section class="smartqa-semantic-toolbar">
      <a-segmented
        v-model:value="stateFilter"
        :options="stateFilterOptions"
      />
      <a-input-search
        v-model:value="keyword"
        allow-clear
        :placeholder="`搜索${pageTitle}名称、说明或远端 ID`"
      />
    </section>

    <a-spin :spinning="loading">
      <div v-if="filteredRows.length">
        <section class="smartqa-semantic-list">
          <article
            v-for="row in paginatedRows"
            :key="row.key"
            class="smartqa-semantic-item"
          >
          <div class="smartqa-semantic-item-head">
            <div class="smartqa-semantic-title">
              <strong>{{ row.name || '-' }}</strong>
              <span>
                {{ recommendedActionText(row) }}
                <b v-if="matchBasisText(row)">{{ matchBasisText(row) }}</b>
              </span>
            </div>
            <em :class="`state-${row.visible_sync_state}`">{{ stateText(row.visible_sync_state) }}</em>
          </div>

          <div
            v-if="isIdentityIssue(row)"
            class="smartqa-semantic-identity-issue"
          >
            <strong>{{ row.identity?.message || '无法安全匹配问数系统记录。' }}</strong>
            <span v-if="row.identity?.candidate_ids?.length">
              候选远端 ID：{{ row.identity.candidate_ids.join('、') }}
            </span>
          </div>

          <div class="smartqa-semantic-compare">
            <section>
              <header>
                <span>本系统</span>
                <b>{{ localMetaText(row) }}</b>
              </header>
              <dl>
                <template
                  v-for="field in displayFields(row.local?.payload)"
                  :key="`local-${row.key}-${field.label}`"
                >
                  <dt>{{ field.label }}</dt>
                  <dd>{{ field.value || '-' }}</dd>
                </template>
              </dl>
            </section>

            <section>
              <header>
                <span>问数系统</span>
                <b>{{ row.remote?.external_id || '无远端记录' }}</b>
              </header>
              <dl>
                <template
                  v-for="field in displayFields(row.remote?.payload)"
                  :key="`remote-${row.key}-${field.label}`"
                >
                  <dt>{{ field.label }}</dt>
                  <dd>{{ field.value || '-' }}</dd>
                </template>
              </dl>
            </section>
          </div>

          <div
            v-if="row.visible_diffs?.length"
            class="smartqa-semantic-diffs"
          >
            <span
              v-for="diff in row.visible_diffs"
              :key="`${row.key}-${diff.field}`"
            >
              {{ diff.field }} 不一致
            </span>
          </div>

          <footer class="smartqa-semantic-item-actions">
            <a-button
              v-if="canPublish(row)"
              size="small"
              type="primary"
              :loading="rowActionLoading === row.key"
              @click="publishRows([row])"
            >
              {{ publishActionText(row) }}
            </a-button>
            <a-button
              v-if="row.sync_state === 'remote_only'"
              size="small"
              :loading="pullLoading"
              @click="pullFromSmartqa"
            >
              从问数回填
            </a-button>
            <a-button
              v-if="canDeleteRemote(row)"
              size="small"
              danger
              :loading="rowActionLoading === `delete-${row.key}`"
              @click="deleteRemote(row)"
            >
              删除问数端
            </a-button>
          </footer>
        </article>
      </section>
      <a-pagination
        v-if="filteredRows.length > pageSize"
        v-model:current="currentPage"
        v-model:pageSize="pageSize"
        class="smartqa-semantic-pagination"
        :total="filteredRows.length"
        :page-size-options="pageSizeOptions"
        :show-size-changer="true"
        :show-total="total => `共 ${total} 条`"
        show-less-items
      />
      </div>
      <SyncEmptyState
        v-else
        class="smartqa-semantic-empty"
        :title="emptyTitle"
        :description="emptyDescription"
      />
    </a-spin>

    <a-modal
      v-model:open="uploadModalOpen"
      :title="`上传${pageTitle}`"
      :width="640"
      :confirm-loading="uploadSaving"
      :ok-text="uploadPublishNow ? '上传并发布到问数' : '上传到本系统'"
      @ok="saveUpload"
    >
      <a-alert
        class="smartqa-upload-guide"
        type="info"
        show-icon
        :message="`${pageTitle}只依赖您维护的内容，不依赖本体模型与数据；上传后可直接发布到问数系统，无需等待数据发布。`"
      />

      <a-alert
        v-if="uploadError"
        class="smartqa-upload-guide"
        type="warning"
        show-icon
        :message="uploadError"
      />

      <a-tabs
        v-model:active-key="uploadTab"
        class="smartqa-upload-tabs"
      >
        <a-tab-pane
          key="form"
          tab="单个录入"
        >
          <div class="smartqa-upload-form">
            <div class="smartqa-upload-field">
              <label>{{ isTerm ? '术语名称' : '知识标题' }}<b>*</b></label>
              <a-input
                v-model:value="uploadForm.name"
                :placeholder="isTerm ? '例如：客户' : '例如：退款流程'"
              />
            </div>
            <div
              v-if="isTerm"
              class="smartqa-upload-field"
            >
              <label>别名</label>
              <a-input
                v-model:value="uploadForm.aliases"
                placeholder="多个别名用逗号分隔，可留空"
              />
            </div>
            <div class="smartqa-upload-field">
              <label>{{ isTerm ? '说明' : '知识内容' }}</label>
              <a-textarea
                v-model:value="uploadForm.description"
                :rows="isTerm ? 2 : 4"
                :placeholder="isTerm ? '用一句话说明该术语的业务含义' : '描述这条业务知识的具体内容'"
              />
            </div>
            <div
              v-if="isTerm"
              class="smartqa-upload-field"
            >
              <label>示例</label>
              <a-textarea
                v-model:value="uploadForm.example"
                :rows="2"
                placeholder="问数时的用法示例，可留空"
              />
            </div>
            <div
              v-else
              class="smartqa-upload-field"
            >
              <label>标签</label>
              <a-input
                v-model:value="uploadForm.tags"
                placeholder="多个标签用逗号分隔，可留空"
              />
            </div>
          </div>
        </a-tab-pane>
        <a-tab-pane
          key="batch"
          tab="批量导入"
        >
          <div class="smartqa-upload-batch">
            <a-upload
              :before-upload="readBatchFile"
              accept=".json,application/json"
              :show-upload-list="false"
            >
              <a-button>
                <template #icon><UploadOutlined /></template>
                选择 JSON 文件
              </a-button>
            </a-upload>
            <a-textarea
              v-model:value="uploadBatchText"
              :rows="10"
              :placeholder="`粘贴 JSON 数组，每个元素一条${pageTitle}`"
            />
            <pre class="smartqa-upload-template">{{ uploadBatchTemplate }}</pre>
          </div>
        </a-tab-pane>
      </a-tabs>

      <a-checkbox v-model:checked="uploadPublishNow">
        保存后立即发布到问数系统
      </a-checkbox>
    </a-modal>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { UploadOutlined } from '@ant-design/icons-vue'
import { Modal, message } from 'ant-design-vue'
import request from '@/utils/request'
import SyncEmptyState from '@/components/sync/SyncEmptyState.vue'
import { useProjectStore } from '@/stores/project'
import { isPendingSemanticState, pendingSemanticCount } from './smartQaSemanticSyncUtils.js'

const props = defineProps({
  assetType: {
    type: String,
    default: 'term',
  },
})

const projectStore = useProjectStore()
const diffRows = ref([])
const counts = ref({})
const targetInfo = ref(null)
const loading = ref(false)
const publishLoading = ref(false)
const pullLoading = ref(false)
const rowActionLoading = ref('')
const errorMessage = ref('')
const stateFilter = ref('pending')
const keyword = ref('')
const pageSize = ref(20)
const currentPage = ref(1)
const pageSizeOptions = ['10', '20', '50', '100']
const ignoredDiffFields = new Set(['status'])
const uploadModalOpen = ref(false)
const uploadSaving = ref(false)
const uploadTab = ref('form')
const uploadPublishNow = ref(true)
const uploadError = ref('')
const uploadForm = ref({ name: '', aliases: '', description: '', example: '', tags: '' })
const uploadBatchText = ref('')

const isTerm = computed(() => props.assetType === 'term')
const pageTitle = computed(() => (isTerm.value ? '业务术语' : '业务知识'))
const pageDescription = computed(() => (isTerm.value
  ? '对比本系统业务术语与问数系统业务术语，处理新增、更新和远端 ID 绑定。'
  : '对比本系统业务知识与问数系统业务知识，标签会按问数系统接口同步。'))
const effectiveRows = computed(() => diffRows.value.map(row => {
  const visibleDiffs = meaningfulDiffs(row)
  const visibleState = row.sync_state === 'different' && !visibleDiffs.length ? 'same' : row.sync_state
  return {
    ...row,
    visible_diffs: visibleDiffs,
    visible_sync_state: visibleState,
  }
}))
const effectiveCounts = computed(() => effectiveRows.value.reduce((acc, row) => {
  const state = row.visible_sync_state || 'unknown'
  acc.total += 1
  acc[state] = (acc[state] || 0) + 1
  return acc
}, { total: 0 }))
const publishableRows = computed(() => effectiveRows.value.filter(canPublish))
const stateFilterOptions = computed(() => [
  { label: '待处理', value: 'pending' },
  { label: '全部', value: 'all' },
  { label: '一致', value: 'same' },
  { label: '本系统新增', value: 'local_only' },
  { label: '内容不同', value: 'different' },
  { label: '问数独有', value: 'remote_only' },
])
const pendingLocalCount = computed(() => pendingSemanticCount(effectiveRows.value))
const semanticSummaryItems = computed(() => [
  { label: '全部', value: effectiveCounts.value.total || counts.value.total || 0 },
  { label: '一致', value: effectiveCounts.value.same || 0 },
  { label: '待处理', value: pendingLocalCount.value },
  { label: '问数独有', value: effectiveCounts.value.remote_only || 0 },
  { label: 'ID 待绑定', value: effectiveCounts.value.unbound_remote_match || 0 },
])
const filteredRows = computed(() => {
  const query = keyword.value.trim().toLowerCase()
  return effectiveRows.value.filter(row => {
    const state = row.visible_sync_state
    if (stateFilter.value === 'pending' && !isPendingSemanticState(state)) return false
    if (stateFilter.value !== 'pending' && stateFilter.value !== 'all' && state !== stateFilter.value) return false
    if (!query) return true
    const haystack = [
      row.name,
      state,
      recommendedActionText(row),
      row.local?.external_id,
      row.remote?.external_id,
      ...(row.identity?.candidate_ids || []),
      ...displayFields(row.local?.payload).map(item => item.value),
      ...displayFields(row.remote?.payload).map(item => item.value),
    ].filter(Boolean).join(' ').toLowerCase()
    return haystack.includes(query)
  })
})
const paginatedRows = computed(() => {
  const total = filteredRows.value.length
  const maxPage = Math.max(1, Math.ceil(total / pageSize.value))
  const page = Math.min(currentPage.value, maxPage)
  const start = (page - 1) * pageSize.value
  return filteredRows.value.slice(start, start + pageSize.value)
})
const emptyTitle = computed(() => (diffRows.value.length ? '当前筛选没有结果' : `暂无可对比的${pageTitle.value}`))
const emptyDescription = computed(() => (diffRows.value.length
  ? '可以切换状态筛选，或搜索其他名称、说明、远端 ID。'
  : `暂无本系统的${pageTitle.value}。可以点击「上传${pageTitle.value}」直接录入并发布到问数系统，或在数治工作台维护、从问数系统更新。`))
const uploadBatchTemplate = computed(() => JSON.stringify(
  isTerm.value
    ? [{ name: '客户', aliases: ['客户名称'], description: '平台服务的对象', example: '例如：本月新增客户 1200 家' }]
    : [{ name: '退款流程', description: '退款申请的处理流程', tags: ['售后', '退款'] }],
  null,
  2,
))

function currentProjectId() {
  return projectStore.currentProjectId || Number(localStorage.getItem('currentProjectId') || 0)
}

function stateText(state = '') {
  const map = {
    same: '已一致',
    different: '内容不同',
    local_only: '本系统新增',
    remote_only: '问数独有',
    remote_missing: '远端缺失',
    unbound_remote_match: 'ID 待绑定',
    identity_conflict: '匹配冲突',
    ambiguous_name: '远端重名',
  }
  return map[state] || '待检查'
}

function publishActionText(row = {}) {
  const state = row.visible_sync_state || row.sync_state
  const map = {
    local_only: '新增到问数',
    remote_missing: '重新同步',
    unbound_remote_match: '绑定并更新',
    different: '更新问数',
  }
  return map[state] || '同步到问数'
}

function recommendedActionText(row = {}) {
  if ((row.visible_sync_state || row.sync_state) === 'same') return '无需处理'
  return row.recommended_action || publishActionText(row)
}

function matchBasisText(row = {}) {
  const matchKind = row.identity?.match_kind || row.remote?.match_kind || ''
  if (matchKind === 'external_id') return 'ID 精确匹配'
  if (matchKind === 'name') return '名称兼容匹配'
  return ''
}

function isIdentityIssue(row = {}) {
  return ['identity_conflict', 'ambiguous_name'].includes(row.visible_sync_state || row.sync_state)
}

function localMetaText(row = {}) {
  const localId = row.local?.id ? `#${row.local.id}` : '无本地记录'
  if (!row.local?.external_id) return localId
  return `${localId} · 远端 ID ${row.local.external_id}`
}

function meaningfulDiffs(row = {}) {
  return (Array.isArray(row.diffs) ? row.diffs : []).filter(diff => {
    const field = String(diff?.field || '').trim().toLowerCase()
    return field && !ignoredDiffFields.has(field)
  })
}

function displayValue(value) {
  if (Array.isArray(value)) return value.join('，')
  if (value === 0) return '0'
  return value || ''
}

function displayFields(payload = {}) {
  const source = payload || {}
  const fields = isTerm.value
    ? [
        ['termName', '术语名称'],
        ['termAlias', '别名'],
        ['termDescription', '说明'],
        ['termExample', '示例'],
      ]
    : [
        ['knowledgeTitle', '知识标题'],
        ['knowledgeText', '知识内容'],
        ['knowledgeTags', '标签'],
      ]
  return fields.map(([name, label]) => ({ label, value: displayValue(source[name]) }))
}

async function loadDiff() {
  const projectId = currentProjectId()
  if (!projectId) {
    message.warning('请先选择项目')
    return
  }
  loading.value = true
  errorMessage.value = ''
  try {
    const response = await request({
      url: '/v1/analytics-semantics/smartqa/diff',
      method: 'post',
      data: {
        project_id: projectId,
        asset_type: props.assetType,
      },
      silentError: true,
    })
    diffRows.value = Array.isArray(response?.items) ? response.items : []
    counts.value = response?.counts || {}
    targetInfo.value = response?.target || null
  } catch (err) {
    diffRows.value = []
    counts.value = {}
    targetInfo.value = null
    errorMessage.value = err?.message || `${pageTitle.value}差异查询失败`
  } finally {
    loading.value = false
  }
}

function canPublish(row = {}) {
  const state = row.visible_sync_state || row.sync_state
  return Boolean(row.asset_id && ['different', 'local_only', 'remote_missing', 'unbound_remote_match'].includes(state))
}

function canDeleteRemote(row = {}) {
  return Boolean(row.sync_state === 'remote_only' && row.remote?.external_id)
}

async function publishRows(rows = []) {
  const projectId = currentProjectId()
  const assetIds = rows.map(row => row.asset_id).filter(Boolean)
  if (!projectId || !assetIds.length) return
  publishLoading.value = rows.length > 1
  rowActionLoading.value = rows.length === 1 ? rows[0].key : ''
  errorMessage.value = ''
  try {
    const response = await request({
      url: '/v1/analytics-semantics/publish-to-smartqa',
      method: 'post',
      data: {
        project_id: projectId,
        asset_type: props.assetType,
        asset_ids: assetIds,
      },
      silentError: true,
    })
    const skippedCount = Number(response?.skipped_identity_count || 0)
    if (skippedCount > 0) {
      const names = (response?.skipped_identity || [])
        .map(item => item.name || item.asset_id)
        .filter(Boolean)
        .join('、')
      message.warning(
        `已同步到问数系统；另有 ${skippedCount} 条因问数系统存在同名/冲突记录已跳过，未做修改${names ? `：${names}` : ''}。`,
        6,
      )
    } else {
      message.success('已同步到问数系统')
    }
    await loadDiff()
  } catch (err) {
    errorMessage.value = err?.message || `${pageTitle.value}发布失败`
  } finally {
    publishLoading.value = false
    rowActionLoading.value = ''
  }
}

async function deleteRemote(row = {}) {
  const projectId = currentProjectId()
  const externalId = row.remote?.external_id || row.local?.external_id || ''
  if (!projectId || !externalId) return
  Modal.confirm({
    title: '删除问数端记录',
    content: row.asset_id
      ? `确定删除问数系统中的“${row.name || pageTitle.value}”吗？本系统记录会保留，但远端 ID 会解除绑定。`
      : `确定删除问数系统中的“${row.name || pageTitle.value}”吗？`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      rowActionLoading.value = `delete-${row.key}`
      errorMessage.value = ''
      try {
        await request({
          url: '/v1/analytics-semantics/publish-to-smartqa',
          method: 'post',
          data: {
            project_id: projectId,
            asset_type: props.assetType,
            asset_ids: row.asset_id ? [row.asset_id] : [],
            external_id: externalId,
            delete_remote: true,
          },
          silentError: true,
        })
        message.success('问数端记录已删除')
        await loadDiff()
      } catch (err) {
        errorMessage.value = err?.message || '删除问数端记录失败'
      } finally {
        rowActionLoading.value = ''
      }
    },
  })
}

async function pullFromSmartqa() {
  const projectId = currentProjectId()
  if (!projectId) return
  pullLoading.value = true
  errorMessage.value = ''
  try {
    const response = await request({
      url: '/v1/analytics-semantics/sync-from-smartqa',
      method: 'post',
      data: {
        project_id: projectId,
        asset_type: props.assetType,
      },
      silentError: true,
    })
    if (response?.status === 'completed_with_conflicts' || Number(response?.conflict_count || 0) > 0) {
      message.warning(`已更新可安全匹配的内容，${Number(response?.conflict_count || 0)} 条同名或 ID 冲突需人工处理`)
    } else {
      message.success('已从问数系统更新本系统')
    }
    await loadDiff()
  } catch (err) {
    errorMessage.value = err?.message || '从问数系统更新失败'
  } finally {
    pullLoading.value = false
  }
}

onMounted(loadDiff)
watch(() => props.assetType, () => {
  diffRows.value = []
  counts.value = {}
  targetInfo.value = null
  uploadModalOpen.value = false
  currentPage.value = 1
  loadDiff()
})
watch([stateFilter, keyword], () => {
  currentPage.value = 1
})
watch(pageSize, () => {
  currentPage.value = 1
})

function splitDelimited(raw) {
  return String(raw || '').split(/[,，、;；\n]/).map(item => item.trim()).filter(Boolean)
}

function openUploadModal() {
  uploadForm.value = { name: '', aliases: '', description: '', example: '', tags: '' }
  uploadBatchText.value = ''
  uploadTab.value = 'form'
  uploadPublishNow.value = true
  uploadError.value = ''
  uploadModalOpen.value = true
}

function readBatchFile(file) {
  const reader = new FileReader()
  reader.onload = () => {
    uploadBatchText.value = String(reader.result || '')
    message.success('已读取 JSON 文件，请确认内容后保存')
  }
  reader.onerror = () => message.error('读取文件失败')
  reader.readAsText(file)
  return false
}

function normalizeBatchRow(row) {
  if (!row || typeof row !== 'object') return null
  const name = String(row.name || row.title || '').trim()
  if (!name) return null
  return {
    name,
    aliases: Array.isArray(row.aliases) ? row.aliases.map(String) : splitDelimited(row.aliases || row.alias),
    description: String(row.description || row.text || '').trim(),
    example: Array.isArray(row.examples)
      ? row.examples.map(String).join('\n')
      : String(row.example || row.examples || '').trim(),
    tags: Array.isArray(row.tags) ? row.tags.map(String) : splitDelimited(row.tags),
  }
}

function collectUploadEntries() {
  if (uploadTab.value === 'form') {
    const name = uploadForm.value.name.trim()
    if (!name) {
      message.warning(`请填写${isTerm.value ? '术语名称' : '知识标题'}`)
      return null
    }
    return [{
      name,
      aliases: splitDelimited(uploadForm.value.aliases),
      description: uploadForm.value.description.trim(),
      example: uploadForm.value.example.trim(),
      tags: splitDelimited(uploadForm.value.tags),
    }]
  }
  const raw = uploadBatchText.value.trim()
  if (!raw) {
    message.warning('请粘贴 JSON 内容或选择 JSON 文件')
    return null
  }
  let parsed
  try {
    parsed = JSON.parse(raw)
  } catch {
    message.error('JSON 解析失败，请检查内容格式')
    return null
  }
  const list = Array.isArray(parsed) ? parsed : [parsed]
  const entries = list.map(normalizeBatchRow).filter(Boolean)
  if (!entries.length) {
    message.warning(`没有可导入的内容，请检查 JSON 中的名称（name/title）字段`)
    return null
  }
  if (entries.length < list.length) {
    message.warning(`已忽略 ${list.length - entries.length} 条缺少名称的记录`)
  }
  return entries
}

function uploadEntryPayload(entry) {
  const metadata = {}
  if (isTerm.value) {
    if (entry.example) {
      metadata.examples = entry.example.split('\n').map(item => item.trim()).filter(Boolean)
    }
  } else if (entry.tags.length) {
    metadata.tags = entry.tags
  }
  return {
    project_id: currentProjectId(),
    asset_type: props.assetType,
    name: entry.name,
    description: entry.description,
    aliases: isTerm.value ? entry.aliases : [],
    metadata,
  }
}

async function saveUpload() {
  const projectId = currentProjectId()
  if (!projectId) {
    message.warning('请先选择项目')
    return
  }
  const entries = collectUploadEntries()
  if (!entries) return
  // 预检：与本系统已有条目重名（忽略大小写与首尾空格）会打断创建，避免重名资产。
  const existingNames = new Set(
    diffRows.value
      .filter(row => row.asset_id)
      .map(row => String(row.name || '').trim().toLowerCase())
      .filter(Boolean),
  )
  const duplicateNames = []
  const batchSeen = new Set()
  for (const entry of entries) {
    const key = entry.name.trim().toLowerCase()
    if (existingNames.has(key) || batchSeen.has(key)) duplicateNames.push(entry.name)
    batchSeen.add(key)
  }
  if (duplicateNames.length) {
    uploadError.value = `以下${pageTitle.value}名称在本系统已存在或本次上传内容中重复，请修改或直接对已有条目执行发布：${[...new Set(duplicateNames)].join('、')}`
    return
  }
  uploadSaving.value = true
  uploadError.value = ''
  errorMessage.value = ''
  let createdIds = []
  try {
    for (const entry of entries) {
      const response = await request({
        url: '/v1/analytics-semantics',
        method: 'post',
        data: uploadEntryPayload(entry),
        silentError: true,
      })
      const asset = response?.asset || {}
      if (asset.id) createdIds.push(asset.id)
    }
  } catch (err) {
    uploadSaving.value = false
    if (createdIds.length) {
      // 已创建部分条目：关闭弹窗并刷新列表，避免重试造成重复创建。
      uploadModalOpen.value = false
      errorMessage.value = `${err?.message || '上传中断'}（已创建 ${createdIds.length} 条，可在列表继续上传剩余内容）`
      await loadDiff()
      return
    }
    uploadError.value = err?.message || `${pageTitle.value}上传失败`
    return
  }
  if (uploadPublishNow.value && createdIds.length) {
    try {
      await request({
        url: '/v1/analytics-semantics/publish-to-smartqa',
        method: 'post',
        data: {
          project_id: projectId,
          asset_type: props.assetType,
          asset_ids: createdIds,
        },
        silentError: true,
      })
      message.success(`已上传 ${createdIds.length} 条${pageTitle.value}并发布到问数系统`)
    } catch (err) {
      // 条目已保存到本系统：关闭弹窗并刷新列表，让用户看到新行后单独重试发布。
      uploadModalOpen.value = false
      uploadSaving.value = false
      errorMessage.value = `${err?.message || '发布失败'}（${createdIds.length} 条${pageTitle.value}已保存到本系统，可在列表单独发布）`
      await loadDiff()
      return
    }
  } else {
    message.success(`已上传 ${createdIds.length} 条${pageTitle.value}到本系统`)
  }
  uploadModalOpen.value = false
  uploadSaving.value = false
  await loadDiff()
}
</script>

<style scoped>
.smartqa-semantic-page {
  min-height: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-content: start;
  gap: 14px;
  /* 页面留白由宿主卡片给一次（对齐主系统「页面与列表布局规范」）。 */
  padding: 0;
  background: transparent;
  color: #0f172a;
}

.smartqa-semantic-header {
  /* 窄栏修正（2026-10-11）：4 个动作挤在标题右侧会被卡片裁掉/折到奇怪的位置，
     改成两行：标题一行、动作一行（动作可折行）。 */
  display: grid;
  gap: 10px;
  min-width: 0;
}

.smartqa-semantic-header span,
.smartqa-semantic-target span {
  color: #64748b;
  font-size: 12px;
  font-weight: 700;
}

.smartqa-semantic-header h2 {
  margin: 2px 0 0;
  color: #0f172a;
  font-size: 20px;
  font-weight: 780;
}

.smartqa-semantic-header p {
  max-width: 680px;
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.6;
}

.smartqa-semantic-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-start;
  gap: 8px;
}

.smartqa-semantic-item-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.smartqa-semantic-alert {
  border-radius: 8px;
}

.smartqa-semantic-summary {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0;
  padding: 5px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
}

.smartqa-semantic-target,
.smartqa-semantic-item {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
}

.smartqa-semantic-summary article {
  min-width: 0;
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  min-height: 22px;
  padding: 0 12px;
  border-right: 1px solid #e2e8f0;
}

.smartqa-semantic-summary article:first-child {
  padding-left: 2px;
}

.smartqa-semantic-summary article:last-child {
  border-right: 0;
  padding-right: 2px;
}

.smartqa-semantic-summary span,
.smartqa-semantic-item-head span,
.smartqa-semantic-compare dt {
  color: #64748b;
  font-size: 12px;
}

.smartqa-semantic-summary strong {
  color: #0f172a;
  font-size: 15px;
  line-height: 20px;
}

.smartqa-semantic-target {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
}

.smartqa-semantic-toolbar {
  min-width: 0;
  /* 窄栏修正（2026-10-11）：状态分段最多 6 项，写死列宽会被卡片裁掉右端；
     改为可折行 + 分段自身横向滚动。 */
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 12px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
}

.smartqa-semantic-toolbar :deep(.ant-segmented) {
  min-width: 0;
  max-width: 100%;
  overflow-x: auto;
  scrollbar-width: none;
}

.smartqa-semantic-toolbar :deep(.ant-input-search) {
  flex: 1 1 220px;
  min-width: 180px;
}

.smartqa-semantic-target strong {
  color: #0f172a;
  font-size: 13px;
}

.smartqa-semantic-target em {
  color: #64748b;
  font-size: 12px;
  font-style: normal;
}

.smartqa-semantic-list {
  display: grid;
  gap: 10px;
}

.smartqa-semantic-pagination {
  display: flex;
  justify-content: center;
  margin-top: 12px;
}

.smartqa-semantic-item {
  display: grid;
  gap: 7px;
  padding: 10px 12px;
}

.smartqa-semantic-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.smartqa-semantic-title {
  min-width: 0;
}

.smartqa-semantic-title span {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.smartqa-semantic-title span b {
  color: #475569;
  font-size: 11px;
  font-weight: 650;
}

.smartqa-semantic-item-head strong {
  display: block;
  color: #0f172a;
  font-size: 14px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.smartqa-semantic-item-head em {
  flex: 0 0 auto;
  padding: 3px 9px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
  font-style: normal;
  font-weight: 700;
}

.smartqa-semantic-item-head em.state-same {
  background: #ecfdf5;
  color: #047857;
}

.smartqa-semantic-item-head em.state-different,
.smartqa-semantic-item-head em.state-unbound_remote_match {
  background: #fff7ed;
  color: #c2410c;
}

.smartqa-semantic-item-head em.state-local_only,
.smartqa-semantic-item-head em.state-remote_missing {
  background: #EEF2FF;
  color: #4338CA;
}

.smartqa-semantic-item-head em.state-remote_only {
  background: #fef2f2;
  color: #b91c1c;
}

.smartqa-semantic-item-head em.state-identity_conflict,
.smartqa-semantic-item-head em.state-ambiguous_name {
  background: #fef2f2;
  color: #b91c1c;
}

.smartqa-semantic-identity-issue {
  display: grid;
  gap: 2px;
  padding: 7px 9px;
  border-radius: 8px;
  background: #fff7f7;
}

.smartqa-semantic-identity-issue strong,
.smartqa-semantic-identity-issue span {
  color: #991b1b;
  font-size: 12px;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.smartqa-semantic-compare {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.smartqa-semantic-compare section {
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid #edf2f7;
  border-radius: 8px;
  background: #ffffff;
}

.smartqa-semantic-compare header {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 5px;
}

.smartqa-semantic-compare header span {
  color: #0f172a;
  font-size: 13px;
  font-weight: 760;
}

.smartqa-semantic-compare header b {
  min-width: 0;
  color: #64748b;
  font-size: 12px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.smartqa-semantic-compare dl {
  display: grid;
  grid-template-columns: 78px minmax(0, 1fr);
  gap: 3px 8px;
  margin: 0;
}

.smartqa-semantic-compare dd {
  min-width: 0;
  margin: 0;
  color: #334155;
  font-size: 12px;
  line-height: 18px;
  overflow: hidden;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 1;
  -webkit-box-orient: vertical;
}

.smartqa-semantic-diffs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.smartqa-semantic-diffs span {
  padding: 2px 8px;
  border-radius: 999px;
  background: #fff7ed;
  color: #c2410c;
  font-size: 12px;
}

.smartqa-semantic-item-actions {
  justify-content: flex-end;
}

.smartqa-semantic-empty {
  /* 空态视觉由共享件 SyncEmptyState 负责，这里只保留最小高度。 */
  min-height: 220px;
}

.smartqa-upload-guide {
  border-radius: 8px;
  margin-bottom: 10px;
}

.smartqa-upload-tabs {
  margin-bottom: 10px;
}

.smartqa-upload-form {
  display: grid;
  gap: 12px;
  padding: 4px 2px 10px;
}

.smartqa-upload-field {
  display: grid;
  gap: 6px;
}

.smartqa-upload-field label {
  color: #334155;
  font-size: 13px;
  font-weight: 650;
}

.smartqa-upload-field label b {
  margin-left: 3px;
  color: #dc2626;
}

.smartqa-upload-batch {
  display: grid;
  gap: 10px;
  padding: 4px 2px 10px;
}

.smartqa-upload-template {
  max-height: 220px;
  overflow: auto;
  margin: 0;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

@media (max-width: 980px) {
  .smartqa-semantic-header {
    flex-direction: column;
  }

  .smartqa-semantic-toolbar,
  .smartqa-semantic-compare {
    grid-template-columns: 1fr;
  }
}
</style>
