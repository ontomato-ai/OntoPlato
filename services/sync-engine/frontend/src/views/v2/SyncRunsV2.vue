<template>
  <section class="sync-v2-page">
    <header class="v2-page-head">
      <div class="v2-page-title">
        <h2>同步任务</h2>
        <p>标准同步、API 派发与流程执行统一汇总。</p>
      </div>
      <div class="v2-page-actions">
        <a-tag v-if="fusionReadOnly">平台只读</a-tag>
        <template v-else>
          <a-button type="primary" size="small" @click="goStart">发起同步</a-button>
          <a-button size="small" @click="goFlows">自定义流程</a-button>
        </template>
        <a-button size="small" :loading="refreshing" @click="refreshActive">刷新</a-button>
      </div>
    </header>

    <!-- 融合只读：当前批次来自隔离同步引擎的演练夹具，不是正式发布回执。 -->
    <p v-if="fusionReadOnly" class="v2-fusion-notice" data-fusion-notice>
      演练数据：本页批次为合成夹具，不代表正式发布结果；正式发布对象与回执待平台提供。
    </p>

    <div class="v2-filter-bar">
      <a-select
        v-if="activeSource !== 'flow'"
        v-model:value="filterTarget"
        size="small"
        class="v2-filter-target"
        :options="targetOptions"
        allow-clear
        placeholder="全部目标"
      />
      <a-select
        v-model:value="filterStatus"
        size="small"
        class="v2-filter-status"
        :options="statusOptions"
        allow-clear
        placeholder="全部状态"
      />
      <a-select
        v-if="activeSource === 'batches'"
        v-model:value="filterKind"
        size="small"
        class="v2-filter-kind"
        :options="BATCH_TYPE_OPTIONS"
        allow-clear
        placeholder="全部类型"
      />
      <span class="v2-filter-metric">
        进行中 {{ canonicalActiveCount }} · 失败历史 {{ canonicalFailedCount }}
      </span>
    </div>

    <div class="sync-source-head">
      <div class="sync-source-scroll">
        <WorkbenchSegmentedTabs :model-value="activeSource" :options="sourceOptions" size="sm" variant="pill" aria-label="同步任务来源" @change="switchSource" />
      </div>
      <a-tooltip :title="activeSourceHint"><InfoCircleOutlined class="sync-source-help" /></a-tooltip>
    </div>

    <a-alert v-if="error" type="error" show-icon :message="error" class="v2-alert">
      <template #action>
        <a-button type="link" size="small" @click="fusionReadOnly ? loadBatches() : loadTargets()">重试</a-button>
      </template>
    </a-alert>

    <section class="sync-run-cards">
      <article v-for="card in activeRunCards" :key="card.key" class="sync-run-card">
        <div class="sync-run-card__head">
          <strong>{{ card.title }}</strong>
          <a-tag :color="runStatusMeta(card.status).color">{{ runStatusMeta(card.status).label }}</a-tag>
        </div>
        <div class="sync-run-card__code">{{ card.code }}</div>
        <div class="sync-run-card__meta">
          <span>{{ card.target }}</span>
          <span>{{ card.time }}</span>
        </div>
        <SyncOverallProgress v-if="card.batch" :run="card.batch" show-activity />
        <div class="sync-run-card__actions">
          <a-tooltip v-if="card.error" title="查看错误详情">
            <a-button danger type="text" size="small" aria-label="查看错误详情" @click="openError(card.code, card.error)">
              <template #icon><ExclamationCircleFilled /></template>
            </a-button>
          </a-tooltip>
          <a-button v-if="card.action === 'detail'" type="link" size="small" @click="openDetail(card.rawId)">详情</a-button>
          <SyncBatchAction v-if="!fusionReadOnly && card.action === 'batch-detail'" :project-id="projectId" :batch="card.batch" @changed="loadBatches()" />
          <a-button v-if="card.action === 'batch-detail'" type="link" size="small" @click="openBatchDetail(card)">详情</a-button>
          <a-button v-if="card.action === 'flow'" type="link" size="small" @click="openFlowRun(card.rawId)">查看执行</a-button>
          <a-button
            v-if="card.action === 'detail' && ['pending', 'running'].includes(String(card.status))"
            type="link"
            size="small"
            danger
            @click="cancelRun(card.rawId)"
          >取消</a-button>
        </div>
      </article>
      <div v-if="!activeRunCards.length" class="sync-empty-panel">
        <a-empty :description="emptyDescription">
          <a-button v-if="hasActiveFilters" size="small" @click="clearFilters">清除筛选</a-button>
          <a-button v-else-if="!fusionReadOnly && activeSource === 'batches'" type="primary" size="small" @click="goStart">去数据发布</a-button>
          <a-button v-else-if="activeSource === 'flow'" type="primary" size="small" @click="goFlows">去自定义流程</a-button>
        </a-empty>
      </div>
    </section>


    <section v-if="activeSource === 'api'" class="v2-table-card">
      <a-table
        :columns="apiColumns"
        :data-source="filteredApiDispatches"
        :loading="apiLoading"
        row-key="id"
        size="small"
        :pagination="false"
        :scroll="{ x: 840 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'created_at'">
            <div class="v2-run-time">
              <strong>{{ formatTime(apiDispatchTime(record)) }}</strong>
              <span>派发 #{{ record.id }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'policy'">
            <div class="v2-run-title">
              <strong>{{ record.policy_name || `策略 #${record.policy_id}` }}</strong>
              <span>{{ apiDispatchScopeText(record) }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'trigger'">
            <a-tag :color="apiTriggerMeta(record).color">{{ apiTriggerMeta(record).label }}</a-tag>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag :color="runStatusMeta(record.status, record).color">{{ runStatusMeta(record.status, record).label }}</a-tag>
          </template>
          <template v-else-if="column.key === 'batch'">
            <span>{{ record.release_batch_id ? `批次 #${record.release_batch_id}` : '—' }}</span>
          </template>
          <template v-else-if="column.key === 'error'">
            <a-tooltip v-if="record.error_message" title="查看错误详情">
              <a-button danger type="text" size="small" aria-label="查看错误详情" @click="openError(record.batch_code || `#${record.id}`, record.error_message)">
                <template #icon><ExclamationCircleFilled /></template>
              </a-button>
            </a-tooltip>
            <span v-else>—</span>
          </template>
          <template v-else-if="column.key === 'actions'">
            <a-button
              v-if="record.release_batch_id"
              type="link"
              size="small"
              @click="openBatchDetail({ batchId: record.release_batch_id, typeLabel: 'API 源派发', typeColor: 'purple' })"
            >详情</a-button>
            <a-button v-else type="link" size="small" @click="dispatchDetail = record">详情</a-button>
            <a-popconfirm
              title="删除这条 API 派发记录及对应同步批次？已写入目标的数据不会删除。"
              ok-text="删除"
              cancel-text="取消"
              @confirm="deleteApiRecord(record)"
            >
              <a-button type="link" size="small" danger :loading="deletingRecordId === `api-${record.id}`">删除</a-button>
            </a-popconfirm>
          </template>
        </template>
        <template #emptyText>
          <a-empty :description="emptyDescription">
            <a-button v-if="hasActiveFilters" size="small" @click="clearFilters">清除筛选</a-button>
          </a-empty>
        </template>
      </a-table>
    </section>

    <section v-else-if="activeSource === 'batches'" class="v2-table-card">
      <a-table
        :columns="batchColumns"
        :data-source="filteredBatchRuns"
        :loading="batchLoading"
        row-key="id"
        size="small"
        :pagination="fusionReadOnly ? { current: fusionPage, total: fusionTotal, pageSize: 20, showSizeChanger: false } : false"
        @change="onBatchTableChange"
        :scroll="{ x: 1080 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'batch_name'">
            <div class="v2-run-title">
              <strong>{{ batchDisplayTitle(record) }}</strong>
              <span>{{ batchScopeSummary(record) }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'created_at'">
            <div class="v2-run-time">
              <strong>{{ formatTime(record.created_at) }}</strong>
              <span>{{ record.batch_code || `批次 #${record.id}` }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'kind'">
            <a-tag :color="batchTypeMeta(record).color">{{ batchTypeMeta(record).label }}</a-tag>
          </template>
          <template v-else-if="column.key === 'target'">
            <span>{{ batchTargetText(record) }}</span>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag :color="runStatusMeta(record.status, record).color">{{ runStatusMeta(record.status, record).label }}</a-tag>
          </template>
          <template v-else-if="column.key === 'progress'">
            <SyncOverallProgress :run="record" show-activity />
          </template>
          <template v-else-if="column.key === 'actions'">
            <SyncBatchAction v-if="!fusionReadOnly" :project-id="projectId" :batch="record" @changed="loadBatches()" />
            <a-button type="link" size="small" @click="openBatchDetail(record)">详情</a-button>
            <a-popconfirm
              v-if="!fusionReadOnly && !['running', 'pending', 'queued'].includes(record.status)"
              title="删除这条同步记录？已写入目标的数据不会删除。"
              ok-text="删除"
              cancel-text="取消"
              @confirm="deleteBatchRecord(record)"
            >
              <a-button type="link" size="small" danger :loading="deletingRecordId === `batch-${record.id}`">删除</a-button>
            </a-popconfirm>
          </template>
        </template>
        <template #emptyText>
          <a-empty :description="emptyDescription">
            <a-button v-if="hasActiveFilters" size="small" @click="clearFilters">清除筛选</a-button>
            <a-button v-else-if="!fusionReadOnly && activeSource === 'batches'" type="primary" size="small" @click="goStart">去数据发布</a-button>
            <a-button v-else-if="activeSource === 'flow'" type="primary" size="small" @click="goFlows">去自定义流程</a-button>
          </a-empty>
        </template>
      </a-table>
    </section>

    <section v-else class="v2-table-card">
      <a-table
        :columns="flowColumns"
        :data-source="filteredFlowTasks"
        :loading="flowLoading"
        row-key="id"
        size="small"
        :pagination="false"
        :scroll="{ x: 760 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'created_at'">
            <div class="v2-run-time">
              <strong>{{ formatTime(record.created_at) }}</strong>
              <span>{{ record.id }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'kind'">
            <a-tag :color="flowTriggerMeta(record).color">{{ flowTriggerMeta(record).label }}</a-tag>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-tag :color="runStatusMeta(record.status, record).color">{{ runStatusMeta(record.status, record).label }}</a-tag>
          </template>
          <template v-else-if="column.key === 'error'">
            <a-tooltip v-if="record.error_message" title="查看错误详情">
              <a-button danger type="text" size="small" aria-label="查看错误详情" @click="openError(record.batch_code || `#${record.id}`, record.error_message)">
                <template #icon><ExclamationCircleFilled /></template>
              </a-button>
            </a-tooltip>
            <span v-else>—</span>
          </template>
          <template v-else-if="column.key === 'actions'">
            <a-button type="link" size="small" @click="goFlows">去流程页</a-button>
            <a-popconfirm
              title="删除这条流程执行记录？"
              ok-text="删除"
              cancel-text="取消"
              @confirm="deleteFlowRecord(record)"
            >
              <a-button type="link" size="small" danger :loading="deletingRecordId === `flow-${record.id}`">删除</a-button>
            </a-popconfirm>
          </template>
        </template>
        <template #emptyText>
          <a-empty :description="emptyDescription">
            <a-button v-if="hasActiveFilters" size="small" @click="clearFilters">清除筛选</a-button>
            <a-button v-else type="primary" size="small" @click="goFlows">去自定义流程</a-button>
          </a-empty>
        </template>
      </a-table>
      <p class="v2-flow-limit">只展示最近 20 次脚本发布 / 试运行 / 流程执行，完整记录请到「自定义流程 → 执行记录」。</p>
    </section>

    <BatchDetailDrawer
      v-model:open="batchDetailOpen"
      :project-id="projectId"
      :batch-id="batchDetailId"
      :fusion-read-only="fusionReadOnly"
      @changed="loadBatches()"
      :type-label="batchDetailType.label"
      :type-color="batchDetailType.color"
    />

    <a-drawer
      v-model:open="detailOpen"
      title="同步详情"
      width="620"
      :body-style="{ padding: '16px 20px' }"
    >
      <a-spin :spinning="detailLoading">
        <template v-if="detail">
          <div class="v2-detail-head">
            <a-tag :color="runStatusMeta(detail.status, detail).color">{{ runStatusMeta(detail.status, detail).label }}</a-tag>
            <strong>{{ detail.run_code || `运行 #${detail.id}` }}</strong>
            <span>{{ formatTime(detail.created_at) }}</span>
          </div>
          <a-progress v-if="detailPercent !== null && runKindLabel(detail) === '问数语义'" :percent="detailPercent" size="small" />
          <SyncOverallProgress v-else :run="detail" />
          <div class="v2-detail-grid">
            <div><span>类型</span><strong>{{ runKindLabel(detail) }}</strong></div>
            <div><span>目标</span><strong>{{ targetName(detail.target_id) }}</strong></div>
            <div><span>对象</span><strong>{{ runCounts(detail).objects ?? '待核对' }}</strong></div>
            <div><span>关系</span><strong>{{ runCounts(detail).relations ?? '待核对' }}</strong></div>
            <div><span>语义资产</span><strong>{{ runCounts(detail).published }}</strong></div>
            <div><span>记录问题（次）</span><strong>{{ runCounts(detail).failures }}</strong></div>
          <div v-if="detail?.source_issue_rows != null"><span>受影响的来源行</span><strong>{{ detail.source_issue_rows.toLocaleString() }}</strong></div>
          <div v-if="detail?.target_failed_rows != null"><span>目标写入失败</span><strong>{{ detail.target_failed_rows.toLocaleString() }}</strong></div>
          <div v-if="Object.keys(detail?.absent_objects || {}).length"><span>尚未产生的对象</span><strong>{{ Object.entries(detail.absent_objects).map(([name, count]) => name + ' ' + count.toLocaleString()).join(' · ') }}</strong></div>
          </div>
          <SyncErrorDetail :text="detail.error_message || ''" :default-open="true" />
          <template v-for="step in detail.steps || []" :key="step.step_key">
            <SyncErrorDetail v-if="step.error_message && step.error_message !== detail.error_message"
              :text="step.error_message" title="执行错误" />
          </template>

          <SyncProgressDetail :project-id="projectId" :run="detail" :default-open="true" />
          <div class="v2-detail-actions">
            <a-button
              v-if="['pending', 'running'].includes(String(detail.status))"
              danger
              :loading="cancelling"
              @click="cancelRun(detail.id)"
            >
              取消运行
            </a-button>
            <a-button :loading="detailLoading" @click="openDetail(detail.id)">刷新详情</a-button>
            <a-button @click="detailOpen = false">关闭</a-button>
          </div>
        </template>
      </a-spin>
    </a-drawer>
    <a-modal :open="Boolean(dispatchDetail)" :title="`API 派发 #${dispatchDetail?.id || ''}`" @cancel="dispatchDetail = null">
      <template v-if="dispatchDetail">
        <p>策略 #{{ dispatchDetail.policy_id }} · {{ dispatchDetail.policy_name }}</p>
        <p v-if="dispatchDetail.row_limit">限量同步 · 最多读取 {{ dispatchDetail.row_limit }} 行 · 不更新正式同步检查点</p>
        <p>发布候选 #{{ dispatchDetail.release_candidate_id || '—' }} · 目标 {{ (dispatchDetail.target_ids || []).join('、') || '—' }}</p>
        <p v-if="dispatchDetail.initialization">初始化批次 #{{ dispatchDetail.initialization.batch_id }}</p>
        <SyncErrorDetail v-if="dispatchDetail.error_message" :text="dispatchDetail.error_message" default-open />
        <p v-if="dispatchDetail.target_issue?.required_action === 'prepare_rebuild_target'">
          {{ dispatchDetail.row_limit
            ? '限量同步不会初始化目标。请先完成目标初始化，再重新发起限量同步。'
            : '平台将在独立空间全量同步对象和关系。校验成功后，策略将绑定到新空间并继续本次派发。' }}
        </p>
      </template>
      <template #footer>
        <a-button @click="dispatchDetail = null">关闭</a-button>
        <a-button v-if="dispatchDetail?.initialization && !dispatchDetail.row_limit" @click="openInitialization">查看初始化批次</a-button>
        <template v-if="dispatchDetail?.status === 'failed' && !dispatchDetail.row_limit">
          <a-button v-if="dispatchDetail.target_issue?.required_action === 'prepare_rebuild_target'"
            type="primary" :loading="initializingTarget" @click="initializeTarget(false)">重建后继续</a-button>
          <a-button v-else-if="!dispatchDetail.release_batch_id" type="primary"
            :loading="initializingTarget" @click="initializeTarget(true)">按当前策略重新派发</a-button>
        </template>
      </template>
    </a-modal>
    <a-modal
      :open="Boolean(selectedError)"
      :title="selectedError?.code ? `错误详情 · ${selectedError.code}` : '错误详情'"
      @cancel="selectedError = null"
    >
      <SyncErrorDetail v-if="selectedError" :key="selectedError.code" :text="selectedError.text" default-open />
      <template #footer>
        <a-button @click="selectedError = null">关闭</a-button>
      </template>
    </a-modal>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { ExclamationCircleFilled, InfoCircleOutlined } from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import api, { scriptExecution } from '@/api'
import request from '@/utils/request'
import { apiDispatchTime } from '@/utils/apiSourcePresentation.js'
import { isSyncActive, syncOverviewPercent } from '@/utils/syncProgress.js'
import SyncBatchAction from './SyncBatchAction.vue'
import { isFusionSyncRead, readFusionSync } from '@/utils/fusionSyncRead.js'

const fusionReadOnly = isFusionSyncRead()
const fusionPage = ref(1)
const fusionTotal = ref(0)
import SyncOverallProgress from './SyncOverallProgress.vue'
import SyncProgressDetail from './SyncProgressDetail.vue'
import BatchDetailDrawer from './BatchDetailDrawer.vue'
import SyncErrorDetail from '@/components/sync/SyncErrorDetail.vue'
import WorkbenchSegmentedTabs from '@/components/WorkbenchSegmentedTabs.vue'
import {
  formatTime,
  runCounts,
  runKindLabel,
  runStatusMeta,
  unwrap,
} from './v2Utils.js'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)

const error = ref('')
const selectedError = ref(null)

const dispatchDetail = ref(null)
const initializingTarget = ref(false)

function openInitialization() {
  const batchId = dispatchDetail.value.initialization.batch_id
  dispatchDetail.value = null
  openBatchDetail({ batchId, typeLabel: '目标初始化', typeColor: 'blue' })
}

async function initializeTarget(redispatch) {
  const record = dispatchDetail.value
  if (!record || initializingTarget.value) return
  initializingTarget.value = true
  try {
    if (redispatch) await api.application.runApiSourcePolicyNow(record.policy_id, projectId.value)
    else await api.application.initializeDispatchTarget(record.id, projectId.value)
    dispatchDetail.value = null
    await refreshActive()
    message.success(redispatch ? '已重新派发' : '目标初始化已提交')
  } catch (err) {
    message.error(err?.message || '提交目标初始化失败')
  } finally {
    initializingTarget.value = false
  }
}

function openError(code, text) {
  selectedError.value = { code, text }
}

const activeSource = ref('batches')
const flowTasks = ref([])
const flowLoading = ref(false)
const batchRuns = ref([])
const batchLoading = ref(false)
const apiDispatches = ref([])
const apiLoading = ref(false)
const syncSummary = ref({})
const filterTarget = ref(undefined)
const filterStatus = ref(undefined)
const filterKind = ref(undefined)
const targets = ref([])
const detailOpen = ref(false)
const detailLoading = ref(false)
const detail = ref(null)
const detailPercent = computed(() => {
  if (!detail.value) return null
  return runKindLabel(detail.value) === '问数语义'
    ? Number(detail.value.progress_percent || 0)
    : syncOverviewPercent(detail.value)
})
const batchDetailOpen = ref(false)
const batchDetailId = ref(null)
const batchDetailType = ref({ label: '', color: 'blue' })
const cancelling = ref(false)
const deletingRecordId = ref('')
let detailPollTimer = null

const flowColumns = [
  { title: '时间 / 运行号', key: 'created_at', width: 230 },
  { title: '类型', key: 'kind', width: 120 },
  { title: '状态', key: 'status', width: 100 },
  { title: '错误 / 结果', key: 'error', ellipsis: true },
  { title: '操作', key: 'actions', width: 132 },
]
const apiColumns = [
  { title: '时间 / 派发号', key: 'created_at', width: 190 },
  { title: '同步策略', key: 'policy', width: 240, ellipsis: true },
  { title: '触发', key: 'trigger', width: 90 },
  { title: '状态', key: 'status', width: 88 },
  { title: '批次', key: 'batch', width: 120 },
  { title: '错误', key: 'error', ellipsis: true },
  { title: '操作', key: 'actions', width: 132 },
]
const batchColumns = [
  { title: '同步内容', key: 'batch_name', width: 270 },
  { title: '时间 / 批次号', key: 'created_at', width: 210 },
  { title: '类型', key: 'kind', width: 100 },
  { title: '目标', key: 'target', width: 200, ellipsis: true },
  { title: '状态', key: 'status', width: 90 },
  { title: '进度', key: 'progress', width: 140 },
  { title: '操作', key: 'actions', width: 132 },
]

const targetOptions = computed(() => targets.value.map(item => ({
  value: item.id,
  label: item.name || item.target_key || `目标 #${item.id}`,
})))
const statusOptions = [
  { value: 'completed', label: '成功' },
  { value: 'running', label: '运行中' },
  { value: 'failed', label: '失败' },
  { value: 'partially_completed', label: '部分完成' },
  { value: 'cancelled', label: '已取消' },
]
const activeSourceHint = computed(() => ({
  api: 'API 源派发按策略独立执行，每次派发会生成 ReleaseBatch；本页与「API 源」页共享同一批派发记录。',
  batches: '标准同步记录由「数据发布」创建的标准同步批次；API 源派发也会以批次形式出现在这里。',
  flow: '自定义流程执行来自同步编排：发布流程后运行或按计划触发；左栏胶囊也计入这里。',
}[activeSource.value] || ''))
const sourceOptions = computed(() => fusionReadOnly ? [{ key: 'batches', label: '标准同步记录', count: fusionTotal.value }] : [
  { key: 'batches', label: '标准同步记录', count: batchRuns.value.length },
  { key: 'api', label: 'API 源派发', count: apiDispatches.value.length },
  { key: 'flow', label: '自定义流程', count: flowTasks.value.length },
])
const hasActiveFilters = computed(() => Boolean(filterTarget.value || filterStatus.value || filterKind.value))
const emptyDescription = computed(() => {
  if (fusionReadOnly && error.value) return '未能读取平台同步记录'
  if (fusionReadOnly && batchLoading.value) return '正在读取平台同步记录'
  if (hasActiveFilters.value) return '没有符合筛选条件的记录'
  return {
    batches: '还没有标准同步记录',
    api: '还没有 API 源派发记录',
    flow: '还没有自定义流程执行记录',
  }[activeSource.value] || '还没有记录'
})

function clearFilters() {
  filterTarget.value = undefined
  filterStatus.value = undefined
  filterKind.value = undefined
}

function matchesStatus(record) {
  if (!filterStatus.value) return true
  return String(record?.status || '') === filterStatus.value
}

function batchTargetIds(record) {
  const summary = Array.isArray(record?.target_summary) ? record.target_summary : []
  const ids = summary
    .map(item => Number(item?.id || 0))
    .filter(id => id > 0)
  if (!ids.length && record?.target_id) ids.push(Number(record.target_id))
  return ids
}

function matchesTarget(record, source) {
  if (!filterTarget.value || source === 'flow') return true
  const targetId = Number(filterTarget.value)
  if (source === 'api') return Number(record?.target_id || 0) === targetId
  return batchTargetIds(record).includes(targetId)
}

const filteredBatchRuns = computed(() => batchRuns.value.filter(record => (
  matchesStatus(record)
  && matchesTarget(record, 'batches')
  && (!filterKind.value || batchTypeKey(record) === filterKind.value)
)))
const filteredApiDispatches = computed(() => apiDispatches.value.filter(record => (
  matchesStatus(record) && matchesTarget(record, 'api')
)))
const filteredFlowTasks = computed(() => flowTasks.value.filter(matchesStatus))

const BATCH_TYPE_META = {
  standard: { label: '标准同步', color: 'blue' },
  semantic: { label: '语义同步', color: 'cyan' },
  change: { label: '变更同步', color: 'orange' },
  ontology: { label: '本体变更同步', color: 'purple' },
  scheduled: { label: '定时同步', color: 'geekblue' },
  structure: { label: '结构同步', color: 'blue' },
  relation: { label: '关系数据同步', color: 'geekblue' },
  object: { label: '对象数据同步', color: 'geekblue' },
  delete: { label: '删除同步', color: 'red' },
  api: { label: 'API 源派发', color: 'purple' },
}
const BATCH_TYPE_OPTIONS = [
  { value: 'standard', label: '标准同步' },
  { value: 'semantic', label: '语义同步' },
  { value: 'change', label: '变更同步' },
  { value: 'ontology', label: '本体变更同步' },
  { value: 'scheduled', label: '定时同步' },
  { value: 'structure', label: '结构同步' },
  { value: 'relation', label: '关系数据同步' },
  { value: 'object', label: '对象数据同步' },
  { value: 'delete', label: '删除同步' },
  { value: 'api', label: 'API 源派发' },
]

function batchTypeKey(record = {}) {
  const scope = record.scope_config && typeof record.scope_config === 'object' ? record.scope_config : {}
  const trigger = String(scope.trigger_type || scope.trigger || '').trim().toLowerCase()
  const sourceType = String(record.source_type || '').trim().toLowerCase()
  const scopeType = String(record.scope_type || '').trim().toLowerCase()
  if (isApiBatch(record)) return 'api'
  if (trigger === 'auto_ontology') return 'ontology'
  if (scope.change_set_id || scopeType === 'incremental') {
    return trigger === 'auto_scheduled' ? 'scheduled' : 'change'
  }
  if (sourceType === 'jsonrule_sync' || scopeType === 'jsonrule_only') return 'semantic'
  if (sourceType === 'ontology_sync' || scopeType === 'schema_only') return 'structure'
  if (scopeType === 'relation_data') return 'relation'
  if (scopeType === 'object_data') return 'object'
  if (scopeType === 'data_delete') return 'delete'
  if (trigger === 'auto_scheduled') return 'scheduled'
  return 'standard'
}

function batchTypeMeta(record = {}) {
  return BATCH_TYPE_META[batchTypeKey(record)] || BATCH_TYPE_META.standard
}

function apiTriggerMeta(record = {}) {
  if (record.row_limit) return { label: `限量 · 最多 ${record.row_limit} 行`, color: 'purple' }
  const trigger = String(record.trigger_type || '').trim().toLowerCase()
  if (trigger === 'api_scheduled') return { label: '定时派发', color: 'geekblue' }
  if (trigger === 'api_manual') return { label: '立即派发', color: 'blue' }
  // 历史派发记录（2026-11-06 之前）没有 trigger_type；不要默认说成“立即”，
  // 否则定时派发会被误标。新记录才给精确触发。
  return { label: '派发', color: 'default' }
}

function flowTriggerMeta(record = {}) {
  if (String(record.trigger || '').trim().toLowerCase() === 'schedule') {
    return { label: '定时流程', color: 'geekblue' }
  }
  return { label: '流程执行', color: 'purple' }
}
const refreshing = computed(() => {
  if (activeSource.value === 'flow') return flowLoading.value
  if (activeSource.value === 'api') return apiLoading.value
  return batchLoading.value
})

function targetName(targetId) {
  const target = targets.value.find(item => Number(item.id) === Number(targetId))
  return target?.name || (targetId ? `目标 #${targetId}` : '-')
}

function goStart() {
  router.push({ path: '/start', query: { ...route.query } }).catch(() => {})
}

function goFlows() {
  router.push({ path: '/flows', query: { ...route.query } }).catch(() => {})
}

function isApiBatch(record) {
  return Boolean(record?.scope_config?.api_source_dispatch_key
    || record?.scope_config?.api_source_sync
    || String(record?.channel || '') === 'api_source')
}

function openFlowRun(runId) {
  router.push({ path: '/flows', query: { ...route.query, run: String(runId || '') } }).catch(() => {})
}

function batchTargetText(run) {
  const summary = Array.isArray(run?.target_summary) ? run.target_summary : []
  const names = summary
    .map(item => String(item?.name || item?.target_type || '').trim())
    .filter(Boolean)
  return names.length ? names.join('、') : '-'
}

function batchDisplayTitle(run = {}) {
  const raw = String(run?.name || '').trim()
  if (raw) return raw.replace(/\s+\d{4}-\d{2}-\d{2}T[^\s]+$/, '')
  if (isApiBatch(run)) return `API 同步${run.id ? ` #${run.id}` : ''}`
  return run.batch_code || `批次 #${run.id || '-'}`
}

function batchScopeSummary(run = {}) {
  const scope = run?.scope_config && typeof run.scope_config === 'object' ? run.scope_config : {}
  const apiSync = scope.api_source_sync && typeof scope.api_source_sync === 'object' ? scope.api_source_sync : {}
  const classes = Array.isArray(scope.selected_classes) ? scope.selected_classes.filter(Boolean) : []
  const bindingIds = [...new Set([
    ...(Array.isArray(apiSync.resource_binding_ids) ? apiSync.resource_binding_ids : []),
    ...(Array.isArray(apiSync.binding_ids) ? apiSync.binding_ids : []),
    ...(apiSync.resource_binding_id != null ? [apiSync.resource_binding_id] : []),
  ].filter(value => value != null && value !== '').map(String))]
  const parts = []
  if (classes.length) parts.push(`${classes.length} 个对象`)
  if (bindingIds.length) parts.push(`${bindingIds.length} 张表`)
  if (String(scope.trigger_type || '').toLowerCase() === 'api_manual') parts.push('手动同步')
  return parts.length ? parts.join(' · ') : (isApiBatch(run) ? 'API 源同步' : batchTargetText(run))
}

function apiDispatchScopeText(record = {}) {
  const classes = Array.isArray(record.selected_classes) ? record.selected_classes.filter(Boolean) : []
  const bindingCount = Number(record.resource_binding_count || (record.resource_binding_ids || []).length || 0)
  return [classes.length ? `${classes.length} 个对象` : '', bindingCount ? `${bindingCount} 张表` : '']
    .filter(Boolean)
    .join(' · ') || `策略 #${record.policy_id || '-'}`
}

async function switchSource(source) {
  activeSource.value = source
  if (source !== 'batches') filterKind.value = undefined
  if (source === 'flow') {
    filterTarget.value = undefined
    await loadFlow()
  }
  if (source === 'batches') await loadBatches()
  if (source === 'api') await loadApiDispatches()
}

async function refreshActive() {
  if (activeSource.value === 'flow') {
    await loadFlow()
    return
  }
  if (activeSource.value === 'api') {
    await loadApiDispatches()
    return
  }
  await loadBatches()
}

async function deleteBatchRecord(record) {
  if (fusionReadOnly || !projectId.value || !record?.id || deletingRecordId.value) return
  deletingRecordId.value = `batch-${record.id}`
  try {
    await api.application.deleteReleaseBatch(projectId.value, record.id)
    message.success('同步记录已删除')
    await loadBatches()
  } catch (err) {
    message.error(err?.message || '删除同步记录失败')
  } finally {
    deletingRecordId.value = ''
  }
}

async function deleteApiRecord(record) {
  if (!projectId.value || !record?.id || deletingRecordId.value) return
  deletingRecordId.value = `api-${record.id}`
  try {
    await api.application.deleteApiSourceDispatch(record.id, projectId.value)
    if (record.release_batch_id) {
      await api.application.deleteReleaseBatch(projectId.value, record.release_batch_id)
    }
    message.success('API 派发记录已删除')
    await loadApiDispatches()
    await loadBatches()
  } catch (err) {
    message.error(err?.message || '删除派发记录失败')
  } finally {
    deletingRecordId.value = ''
  }
}

async function deleteFlowRecord(record) {
  if (!projectId.value || !record?.id || deletingRecordId.value) return
  deletingRecordId.value = `flow-${record.id}`
  try {
    await scriptExecution.deleteRun(projectId.value, record.id)
    message.success('流程执行记录已删除')
    await loadFlow()
  } catch (err) {
    message.error(err?.message || '删除执行记录失败')
  } finally {
    deletingRecordId.value = ''
  }
}

async function loadApiDispatches() {
  if (!projectId.value) return
  apiLoading.value = true
  try {
    const payload = await api.application.listApiSourceDispatches(projectId.value, 50)
    const data = payload?.data || payload || {}
    apiDispatches.value = Array.isArray(data.items) ? data.items : []
  } catch {
    apiDispatches.value = []
  } finally {
    apiLoading.value = false
  }
}

async function loadFlow() {
  if (!projectId.value) return
  flowLoading.value = true
  try {
    const overview = unwrap(await scriptExecution.overview(projectId.value)) || {}
    flowTasks.value = Array.isArray(overview.tasks)
      ? overview.tasks
        .filter(task => String(task.kind) === 'dag')
        .slice(0, 20)
      : []
  } catch {
    flowTasks.value = []
  } finally {
    flowLoading.value = false
  }
}

let batchPollTimer
let batchRequest = 0

function onBatchTableChange(pagination) {
  const page = pagination.current
  if (!fusionReadOnly || !Number.isInteger(page) || page === fusionPage.value) return
  fusionPage.value = page
  void loadBatches()
}

async function loadBatches(silent = false) {
  clearTimeout(batchPollTimer)
  const version = ++batchRequest
  if (!projectId.value) return
  if (!silent) batchLoading.value = true
  try {
    if (fusionReadOnly && !silent) error.value = ''
    const payload = fusionReadOnly ? await readFusionSync('list', fusionPage.value) : await request({
      url: '/v1/data-sync/runs',
      method: 'get',
      params: { project_id: projectId.value, limit: 20, include_source_tables: false },
      silentError: true,
    })
    const data = unwrap(payload) || {}
    if (version !== batchRequest || (silent && data.unavailable)) return
    batchRuns.value = Array.isArray(data.items) ? data.items : []
    syncSummary.value = data
    if (fusionReadOnly) fusionTotal.value = Number(data.total || 0)
  } catch (err) {
    if (version === batchRequest && !silent) {
      batchRuns.value = []
      syncSummary.value = {}
      if (fusionReadOnly) {
        fusionTotal.value = 0
        error.value = err?.message || '平台同步记录暂不可用'
      }
    }
  } finally {
    if (version === batchRequest) {
      batchLoading.value = false
      if (activeSource.value === 'batches' && batchRuns.value.some(isSyncActive)) {
        batchPollTimer = setTimeout(() => loadBatches(true), 5000)
      }
    }
  }
}

async function loadTargets() {
  if (!projectId.value) return
  error.value = ''
  try {
    const targetsPayload = await api.application.getTargets(projectId.value)
    const targetData = unwrap(targetsPayload)
    targets.value = Array.isArray(targetData?.items) ? targetData.items : (Array.isArray(targetData) ? targetData : [])
  } catch (err) {
    error.value = err?.message || '目标系统加载失败'
  }
}

function stopDetailPoll() {
  if (detailPollTimer) {
    window.clearTimeout(detailPollTimer)
    detailPollTimer = null
  }
}

function detailIsActive(run) {
  return ['queued', 'pending', 'running'].includes(String(run?.status || '').toLowerCase())
}

function scheduleDetailPoll(runId) {
  stopDetailPoll()
  if (!detailOpen.value || !runId || !detailIsActive(detail.value)) return
  // 2026-11-06（真机项目 56）：详情打开后不再等用户手点“刷新详情”。
  // 运行中每 2 秒拉一次进度，对象表/关系/阶段/日志随执行出现。
  detailPollTimer = window.setTimeout(() => {
    void refreshDetail(runId, { silent: true })
  }, 2000)
}

async function refreshDetail(runId, { silent = false } = {}) {
  if (!silent) detailLoading.value = true
  try {
    const payload = unwrap(await api.application.getOnnSyncRun(projectId.value, runId))
    detail.value = payload || null
  } catch (err) {
    if (!silent) message.error(err?.message || '详情加载失败')
  } finally {
    if (!silent) detailLoading.value = false
    scheduleDetailPoll(runId)
  }
}

async function openDetail(runId) {
  detailOpen.value = true
  await refreshDetail(runId)
}

function openBatchDetail(recordOrId) {
  const record = (recordOrId && typeof recordOrId === 'object')
    ? recordOrId
    : batchRuns.value.find(item => Number(item.id) === Number(recordOrId))
  const raw = record?.batchId || record?.release_batch_id || record?.id || record?.rawId || recordOrId || 0
  const id = fusionReadOnly ? String(raw) : Number(raw)
  if (!id || (fusionReadOnly && !/^[1-9]\d{0,18}$/.test(id))) {
    message.warning('缺少同步批次标识，无法打开详情')
    return
  }
  const meta = record?.typeLabel
    ? { label: record.typeLabel, color: record.typeColor || 'blue' }
    : batchTypeMeta(record || {})
  batchDetailId.value = id
  batchDetailType.value = meta
  batchDetailOpen.value = true
}

watch(detailOpen, (open) => {
  if (!open) {
    stopDetailPoll()
    return
  }
  if (detail.value?.id) scheduleDetailPoll(detail.value.id)
})

async function cancelRun(runId) {
  cancelling.value = true
  try {
    await api.application.cancelOnnSyncRun(projectId.value, runId)
    message.success('已请求取消')
    await refreshActive()
    if (detail.value?.id === runId) await openDetail(runId)
  } catch (err) {
    message.error(err?.message || '取消失败')
  } finally {
    cancelling.value = false
  }
}

const canonicalActiveCount = computed(() => (
  Number(syncSummary.value.active_count || 0)
  + Number(syncSummary.value.execution_active_count || 0)
))
const activeRunCards = computed(() => {
  if (activeSource.value === 'api') {
    return filteredApiDispatches.value.map(record => ({
      key: `api-${record.id}`,
      title: record.policy_name || `策略 #${record.policy_id}`,
      code: record.release_batch_id ? `批次 #${record.release_batch_id} · ${apiTriggerMeta(record).label}` : `派发 #${record.id} · ${apiTriggerMeta(record).label}`,
      target: 'API 源派发',
      time: formatTime(apiDispatchTime(record)),
      status: record.status,
      error: record.error_message || '',
      action: record.release_batch_id ? 'batch-detail' : '',
      typeLabel: 'API 源派发',
      typeColor: 'purple',
      batchId: record.release_batch_id,
      rawId: record.id,
    }))
  }
  if (activeSource.value === 'flow') {
    return filteredFlowTasks.value.map(record => ({
      key: `dag-${record.id}`,
      title: flowTriggerMeta(record).label,
      code: String(record.id || ''),
      target: '同步编排',
      time: formatTime(record.created_at),
      status: record.status,
      error: record.error_message || '',
      action: 'flow',
      rawId: record.id,
    }))
  }
  return filteredBatchRuns.value.map(record => ({
    key: `batch-${record.id}`,
    title: batchTypeMeta(record).label,
    code: record.batch_code || `批次 #${record.id}`,
    target: batchTargetText(record),
    time: formatTime(record.created_at),
    status: record.status,
    batch: record,
    error: record.error_message || '',
    action: 'batch-detail',
    typeLabel: batchTypeMeta(record).label,
    typeColor: batchTypeMeta(record).color,
    rawId: record.id,
  }))
})

const canonicalFailedCount = computed(() => (
  Number(syncSummary.value.failed_count || 0)
  + Number(syncSummary.value.execution_failed_count || 0)
))

watch(() => route.query.batch_id, (id) => {
  if (/^[1-9]\d*$/.test(String(id || ''))) openBatchDetail(fusionReadOnly ? String(id) : Number(id))
}, { immediate: true })

watch(projectId, () => {
  batchRuns.value = []
  syncSummary.value = {}
  void loadBatches()
}, { immediate: true })

onMounted(async () => {
  if (fusionReadOnly) return
  await Promise.allSettled([loadTargets(), loadFlow(), loadApiDispatches()])
  const runId = Number(route.query.run || 0)
  if (runId) await openDetail(runId)
})
onBeforeUnmount(() => {
  batchRequest++
  clearTimeout(batchPollTimer)
  stopDetailPoll()
})
</script>

<style scoped>
.sync-v2-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.v2-page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.v2-page-title {
  min-width: 0;
  flex: 1 1 260px;
}
.v2-page-head h2 {
  margin: 0;
  font-size: 20px;
  color: #111827;
}
.v2-page-head p {
  margin: 5px 0 0;
  color: #64748b;
  font-size: 12px;
}
.v2-page-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}
.v2-filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #f8fafc;
}
.v2-filter-target {
  flex: 1 1 180px;
  width: auto;
  min-width: 160px;
  max-width: 280px;
}
.v2-filter-status {
  flex: 0 1 130px;
  width: 130px;
}
.v2-filter-kind {
  flex: 0 1 130px;
  width: 130px;
}
.v2-filter-metric {
  margin-left: auto;
  color: #64748b;
  font-size: 11px;
  white-space: nowrap;
}
.v2-alert {
  margin: 0;
}
.sync-source-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  justify-content: flex-start;
}
.sync-source-scroll {
  min-width: 0;
  max-width: 100%;
  overflow-x: auto;
}
.sync-source-help {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 14px;
  cursor: help;
}
.sync-source-help:hover {
  color: #4338ca;
}
.sync-run-cards {
  display: none;
}
.sync-empty-panel {
  grid-column: 1 / -1;
  padding: 22px 16px;
  border: 1px dashed #e2e8f0;
  border-radius: 12px;
  background: #fff;
}
.sync-empty-panel .ant-empty {
  margin: 0;
}
.sync-run-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid #e8ecf3;
  border-radius: 10px;
  background: #fff;
}
.sync-run-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.sync-run-card__head strong {
  min-width: 0;
  overflow: hidden;
  color: #111827;
  font-size: 12.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sync-run-card__code {
  color: #94a3b8;
  font-family: monospace;
  font-size: 10px;
  overflow-wrap: anywhere;
}
.sync-run-card__meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  color: #64748b;
  font-size: 10.5px;
}
.sync-run-card__meta span:first-child {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sync-run-card__meta span:last-child {
  flex: 0 0 auto;
}
.sync-run-card__actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
}
@media (max-width: 960px) {
  .sync-run-cards {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
    gap: 8px;
  }
  .v2-table-card {
    display: none;
  }
}
@media (max-width: 640px) {
  .sync-run-cards {
    grid-template-columns: 1fr;
  }
}
.v2-flow-limit {
  margin: 10px 0 0;
  color: #94a3b8;
  font-size: 11px;
}
.v2-table-card {
  padding: 14px 16px;
  background: #fff;
  border: 1px solid #e8ecf3;
  border-radius: 14px;
}
.v2-run-time {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.v2-run-title {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.v2-run-title strong {
  color: #111827;
  font-size: 12.5px;
  line-height: 1.35;
  overflow-wrap: anywhere;
}
.v2-run-title span {
  color: #64748b;
  font-size: 11px;
  line-height: 1.4;
}
.v2-run-time strong {
  font-size: 12px;
  color: #111827;
}
.v2-run-time span {
  font-size: 11px;
  color: #94a3b8;
}
.v2-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
.v2-detail-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.v2-detail-head strong {
  color: #111827;
  font-size: 14px;
}
.v2-detail-head span {
  margin-left: auto;
  color: #94a3b8;
  font-size: 12px;
}
.v2-detail-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin: 14px 0;
}
.v2-detail-grid div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.v2-detail-grid span {
  color: #94a3b8;
  font-size: 11px;
}
.v2-detail-grid strong {
  color: #111827;
  font-size: 14px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-detail-steps h4 {
  margin: 12px 0 8px;
  font-size: 12px;
  color: #334155;
}
.v2-detail-step {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-bottom: 1px solid #f1f5f9;
}
.v2-detail-step div {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.v2-detail-step strong {
  font-size: 12px;
  color: #111827;
}
.v2-detail-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 16px;
}
@media (max-width: 640px) {
  .v2-page-actions {
    width: 100%;
    justify-content: flex-start;
  }
  .v2-filter-bar {
    align-items: stretch;
    padding: 9px 10px;
  }
  .v2-filter-target,
  .v2-filter-status,
  .v2-filter-kind {
    flex: 1 1 100%;
    width: 100%;
    max-width: none;
  }
  .v2-filter-metric {
    margin-left: 0;
  }

}
</style>

.v2-fusion-notice {
  margin: 0 0 12px;
  padding: 8px 12px;
  border-radius: 6px;
  background: #fff7e6;
  color: #92400e;
  font-size: 12px;
  line-height: 1.6;
}