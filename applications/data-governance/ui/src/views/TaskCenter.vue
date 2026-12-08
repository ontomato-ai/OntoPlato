<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import { useTaskStore } from '@/stores/task'
import { formatAppDateTime, parseAppTimestamp } from '@/utils/time.js'
import { normalizeProjectWorkbenchRouteTarget } from '@/utils/projectWorkbenchRoutes'
import { t } from '@/i18n'

const router = useRouter()
const route = useRoute()
const projectStore = useProjectStore()
const taskStore = useTaskStore()
const detailDrawerOpen = ref(false)

const pagination = reactive({
  current: 1,
  pageSize: 20,
  total: 0
})

const filters = reactive({
  project_id: route.query.project_id ? String(route.query.project_id) : undefined,
  source_module: route.query.source_module || undefined,
  status: route.query.status || undefined,
  mine_only: route.query.mine_only === '1'
})

const queryParams = computed(() => ({
  ...(filters.project_id ? { project_id: Number(filters.project_id) } : {}),
  ...(filters.source_module ? { source_module: filters.source_module } : {}),
  ...(filters.status ? { status: filters.status } : {}),
  ...(filters.mine_only ? { mine_only: true } : {}),
  page: pagination.current,
  page_size: pagination.pageSize
}))

const currentTask = computed(() => taskStore.currentTask)


const overviewItems = computed(() => {
  const task = currentTask.value
  if (!task) return []
  const status = task.status
  const endTime = (status === 'succeeded' || status === 'failed' || status === 'cancelled')
    ? (task.finished_at || task.updated_at)
    : null
  return [
    { label: t('所属项目'), value: task.project_name || '-' },
    { label: t('项目 ID'), value: task.project_id || '-' },
    { label: t('任务类型'), value: task.task_type_label || moduleLabel(task.source_module) },
    { label: t('执行对象'), value: task.execution_object_label || '-' },
    { label: t('执行方式'), value: task.execution_engine_label || task.execution_engine || '-' },
    { label: t('启动人'), value: task.starter_name || '-' },
    { label: t('启动时间'), value: formatTime(task.started_at) },
    ...(endTime ? [{ label: status === 'failed' ? t('失败时间') : status === 'cancelled' ? t('取消时间') : t('完成时间'), value: formatTime(endTime) }] : []),
    { label: t('耗时'), value: formatDuration(task) },
  ]
})

const resultSummary = computed(() => {
  const task = currentTask.value
  if (!task) return ''
  return task.result_summary || ''
})

const statusGuidance = computed(() => {
  const task = currentTask.value
  if (!task) return ''
  if (task.status === 'failed') return t('任务执行失败，可查看下方失败原因后重试。')
  if (task.status === 'running') return t('任务正在处理中，请耐心等待。')
  if (task.status === 'queued') return t('任务已排队，等待执行。')
  if (task.status === 'succeeded') return t('任务已成功完成。')
  if (task.status === 'cancelled') return t('任务已取消。')
  return ''
})

function moduleLabel(sourceModule) {
  const map = {
    ontology: '本体建模', 'data-application': t('数据同步'),
    sync: t('数据同步'), quality: t('质量评估'),
    export: t('数据导出'), import: t('数据导入'), 'project-governance': t('治理主流程'),
    knowledge: t('知识提取'), 'source-analysis': t('源数据分析')
  }
  return map[sourceModule] || sourceModule || t('治理任务')
}

function statusLabel(status) {
  const map = {
    queued: t('排队中'),
    running: t('执行中'),
    failed: t('失败'),
    succeeded: t('已完成'),
    cancelled: t('已取消')
  }
  return map[status] || status || t('处理中')
}

function statusClass(status) {
  if (status === 'failed') return 'failed'
  if (status === 'succeeded') return 'success'
  if (status === 'cancelled') return 'muted'
  return 'running'
}

function formatTime(value) {
  return value ? formatAppDateTime(value, { year: 'numeric', month: '2-digit', day: '2-digit' }) : '-'
}

function formatDuration(item) {
  const start = item.started_at ? parseAppTimestamp(item.started_at, NaN) : null
  if (!Number.isFinite(start)) return '-'
  const end = (item.status === 'succeeded' || item.status === 'failed' || item.status === 'cancelled')
    ? (item.finished_at ? parseAppTimestamp(item.finished_at, NaN) : (item.updated_at ? parseAppTimestamp(item.updated_at, NaN) : Date.now()))
    : Date.now()
  const ms = end - start
  if (ms < 0) return '-'
  const seconds = Math.floor(ms / 1000)
  if (seconds < 60) return t('{0}秒', [seconds])
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return t('{0}分{1}秒', [minutes, seconds % 60])
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return t('{0}时{1}分', [hours, minutes % 60])
  const days = Math.floor(hours / 24)
  return t('{0}天{1}时', [days, hours % 24])
}

function openTask(item) {
  const target = item.jump_target
  if (!target) return
  router.push(normalizeProjectWorkbenchRouteTarget({
    route_name: target.route_name || 'project-overview',
    route_params: target.route_params || {},
    route_query: target.route_query || {},
  }))
}

async function openTaskDetail(item) {
  const params = item?.project_id ? { project_id: item.project_id } : {}
  await taskStore.fetchItem(item.task_ref, params)
  detailDrawerOpen.value = true
}

async function retryTask(item) {
  if (!item?.task_ref) return
  const params = item?.project_id ? { project_id: item.project_id } : {}
  const payload = await taskStore.retryItem(item.task_ref, params)
  message.success(payload?.reason || t('已提交重试请求'))
  await loadData()
  if (detailDrawerOpen.value && taskStore.currentTask?.task_ref === item.task_ref) {
    await taskStore.fetchItem(item.task_ref, params)
  }
}

async function cancelTask(item) {
  if (!item?.task_ref) return
  const params = item?.project_id ? { project_id: item.project_id } : {}
  const payload = await taskStore.cancelItem(item.task_ref, params)
  message.success(payload?.reason || t('已提交取消请求'))
  await loadData()
  if (detailDrawerOpen.value && taskStore.currentTask?.task_ref === item.task_ref) {
    await taskStore.fetchItem(item.task_ref, params)
  }
}

function deleteTask(item) {
  if (!item?.task_ref) return
  Modal.confirm({
    title: t('确认删除'),
    content: t('确定要删除任务「{0}」吗？删除后不可恢复。', [item.task_name || item.task_ref]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      try {
        const params = item?.project_id ? { project_id: item.project_id } : {}
        await taskStore.deleteItem(item.task_ref, params)
        message.success(t('任务已删除'))
        if (detailDrawerOpen.value && taskStore.currentTask?.task_ref === item.task_ref) {
          detailDrawerOpen.value = false
        }
        await loadData()
      } catch (err) {
        message.error(t('删除失败: {0}', [err.message]))
      }
    }
  })
}

function closeTaskDetail() {
  detailDrawerOpen.value = false
}

async function loadData() {
  const items = await taskStore.fetchItems(queryParams.value)
  pagination.total = taskStore.pagination?.total || items.length || 0
  await Promise.all([
    projectStore.fetchProjects(),
    taskStore.fetchStats(filters.project_id ? { project_id: Number(filters.project_id) } : {})
  ])
  pagination.total = taskStore.pagination?.total || taskStore.stats?.total_count || items.length || 0
}

async function reload() {
  pagination.current = 1
  await loadData()
}

function handlePageChange(page, pageSize) {
  pagination.current = page
  pagination.pageSize = pageSize
}

function handleFiltersChanged() {
  pagination.current = 1
}

watch(
  queryParams,
  async (params) => {
    router.replace({
      name: 'task-center',
      query: {
        ...(params.project_id ? { project_id: String(params.project_id) } : {}),
        ...(params.source_module ? { source_module: params.source_module } : {}),
        ...(params.status ? { status: params.status } : {}),
        ...(params.mine_only ? { mine_only: '1' } : {})
      }
    })
    await loadData()
  },
  { deep: true }
)

onMounted(async () => {
  await loadData()
})
</script>

<template>
  <div class="task-center-page">
    <div class="page-header">
            <!-- 用户 2026-10-09：**去掉「任务中心」标题**（与页面/标签标题重复）。 -->
      <div class="header-actions">
        <div class="stats-badges">
          <span class="stat-chip">{{ $t('执行中 \u007b0\u007d', [taskStore.inProgressCount]) }}</span>
          <span class="stat-chip warning">{{ $t('失败 \u007b0\u007d', [taskStore.failedCount]) }}</span>
        </div>
                <!-- 用户 2026-10-09：**去掉刷新按钮**（进入/切筛选都会重新拉取，按钮冗余）。 -->
      </div>
    </div>

    <div class="toolbar">
      <a-select
        v-model:value="filters.project_id"
        :placeholder="$t('全部项目')"
        style="width: 180px"
        allow-clear
      >
        <a-select-option
          v-for="project in projectStore.projects"
          :key="project.id"
          :value="String(project.id)"
        >
          {{ project.name }}
        </a-select-option>
      </a-select>

      <a-select
        v-model:value="filters.source_module"
        :placeholder="$t('全部模块')"
        style="width: 140px"
        allow-clear
      >
        <a-select-option value="project-governance"> {{ $t('治理主流程') }} </a-select-option>
      </a-select>

      <a-select
        v-model:value="filters.status"
        :placeholder="$t('全部状态')"
        style="width: 120px"
        allow-clear
      >
        <a-select-option value="queued"> {{ $t('排队中') }} </a-select-option>
        <a-select-option value="running"> {{ $t('执行中') }} </a-select-option>
        <a-select-option value="failed"> {{ $t('失败') }} </a-select-option>
        <a-select-option value="succeeded"> {{ $t('已完成') }} </a-select-option>
        <a-select-option value="cancelled"> {{ $t('已取消') }} </a-select-option>
      </a-select>

      <a-checkbox v-model:checked="filters.mine_only"> {{ $t('仅看我发起的') }} </a-checkbox>
    </div>

    <div class="task-table-card">
      <div class="table-head">
        <span>{{ $t('共 \u007b0\u007d 条任务', [pagination.total]) }}</span>
        <span v-if="taskStore.loading">{{ $t('加载中...') }}</span>
      </div>

      <div
        v-if="taskStore.tasks.length"
        class="task-table"
      >
        <div class="task-row task-row-head">
          <div>{{ $t('任务') }}</div>
          <div>{{ $t('模块') }}</div>
          <div>{{ $t('状态') }}</div>
          <div>{{ $t('启动时间') }}</div>
          <div>{{ $t('耗时') }}</div>
          <div>{{ $t('启动人') }}</div>
          <div>{{ $t('项目') }}</div>
          <div>{{ $t('操作') }}</div>
        </div>

        <div
          v-for="item in taskStore.tasks"
          :key="item.task_ref"
          class="task-row"
          @click="openTaskDetail(item)"
        >
          <div class="task-primary">
            <div class="task-name">
              {{ item.task_name }}
            </div>
            <div
              v-if="item.context_summary"
              class="task-context"
            >
              {{ item.context_summary }}
            </div>
            <div class="task-execution-meta">
              <span>{{ item.task_type_label || moduleLabel(item.source_module) }}</span>
              <span v-if="item.execution_object_label">{{ item.execution_object_label }}</span>
              <span v-if="item.execution_engine_label">{{ item.execution_engine_label }}</span>
            </div>
          </div>
          <div>{{ moduleLabel(item.source_module) }}</div>
          <div>
            <span
              class="status-pill"
              :class="statusClass(item.status)"
            >{{ statusLabel(item.status) }}</span>
          </div>
          <div class="time-cell">
            {{ formatTime(item.started_at) }}
          </div>
          <div class="duration-cell">
            {{ formatDuration(item) }}
          </div>
          <div>{{ item.starter_name || '-' }}</div>
          <div class="project-cell">
            <span class="project-name">{{ item.project_name || '-' }}</span>
            <span class="project-id">ID: {{ item.project_id || '-' }}</span>
          </div>
          <div>
            <button
              class="link-btn"
              @click.stop="openTaskDetail(item)"
            > {{ $t('查看') }} </button>
            <button
              v-if="(item.available_actions || []).includes('cancel')"
              class="link-btn"
              @click.stop="cancelTask(item)"
            > {{ $t('取消') }} </button>
            <button
              v-if="(item.available_actions || []).includes('retry')"
              class="link-btn"
              @click.stop="retryTask(item)"
            > {{ $t('重试') }} </button>
            <button
              v-if="(item.available_actions || []).includes('delete')"
              class="link-btn danger"
              @click.stop="deleteTask(item)"
            > {{ $t('删除') }} </button>
          </div>
        </div>
      </div>

      <div
        v-else
        class="empty-state"
      > {{ $t('暂无符合条件的任务') }} </div>
    </div>

    <div
      v-if="taskStore.tasks.length"
      class="pagination-bar"
    >
      <div class="pagination-total"> {{ $t('共 \u007b0\u007d 条', [pagination.total]) }} </div>
      <a-pagination
        :current="pagination.current"
        v-model:page-size="pagination.pageSize"
        :total="pagination.total"
        :show-size-changer="true"
        :page-size-options="['10', '20', '50', '100']"
        :show-total="(total) => $t('共 \u007b0\u007d 条', [total])"
        @change="handlePageChange"
        @show-size-change="handlePageChange"
      />
    </div>

    <div
      v-if="detailDrawerOpen"
      class="drawer-mask"
      @click="closeTaskDetail"
    />
    <aside
      v-if="detailDrawerOpen"
      class="detail-drawer"
    >
      <div class="detail-header">
        <div>
          <h2>{{ taskStore.currentTask?.task_name || $t('任务详情') }}</h2>
          <p>{{ moduleLabel(taskStore.currentTask?.source_module) }} · {{ taskStore.currentTask?.project_name || $t('未知项目') }} · ID:{{ taskStore.currentTask?.project_id || '-' }}</p>
        </div>
        <button
          class="icon-close-btn"
          @click="closeTaskDetail"
        > {{ $t('关闭') }} </button>
      </div>

      <div
        v-if="taskStore.currentTask"
        class="detail-body"
      >
        <div class="task-status-panel">
          <div class="task-status-head">
            <span
              class="status-pill"
              :class="statusClass(taskStore.currentTask.status)"
            >{{ statusLabel(taskStore.currentTask.status) }}</span>
            <span class="status-duration">{{ $t('耗时 \u007b0\u007d', [formatDuration(taskStore.currentTask)]) }}</span>
          </div>
          <p class="status-hint">
            {{ statusGuidance }}
          </p>
        </div>

        <div class="detail-section">
          <h3>{{ $t('任务内容') }}</h3>
          <div class="detail-context">
            {{ taskStore.currentTask.context_summary || taskStore.currentTask.task_name }}
          </div>
        </div>

        <div class="detail-section">
          <h3>{{ $t('基本信息') }}</h3>
          <div class="overview-list">
            <div
              v-for="item in overviewItems"
              :key="item.label"
              class="overview-row"
            >
              <span>{{ item.label }}</span>
              <strong>{{ item.value }}</strong>
            </div>
          </div>
        </div>

        <div
          v-if="resultSummary"
          class="detail-section"
        >
          <h3>{{ $t('执行结果') }}</h3>
          <div class="detail-context">
            {{ resultSummary }}
          </div>
        </div>

        <div
          v-if="taskStore.currentTask.latest_error || taskStore.currentTask.error_summary"
          class="detail-section"
        >
          <h3>{{ $t('失败原因') }}</h3>
          <div class="error-box">
            {{ taskStore.currentTask.latest_error || taskStore.currentTask.error_summary }}
          </div>
        </div>
      </div>

      <div class="detail-footer">
        <button
          class="btn btn-secondary"
          @click="closeTaskDetail"
        > {{ $t('关闭') }} </button>
        <button
          v-if="(taskStore.currentTask?.available_actions || []).includes('retry')"
          class="btn btn-secondary"
          @click="retryTask(taskStore.currentTask)"
        > {{ $t('重试') }} </button>
        <button
          v-if="(taskStore.currentTask?.available_actions || []).includes('cancel')"
          class="btn btn-secondary"
          @click="cancelTask(taskStore.currentTask)"
        > {{ $t('取消') }} </button>
          <button
            v-if="(taskStore.currentTask?.available_actions || []).includes('delete')"
            class="btn btn-danger"
            @click="deleteTask(taskStore.currentTask)"
          > {{ $t('删除') }} </button>
        <button
          class="btn btn-primary"
          @click="openTask(taskStore.currentTask)"
        > {{ $t('进入来源模块') }} </button>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.task-center-page {
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.page-header,
.toolbar,
.task-table-card {
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}

.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 20px;
  gap: 16px;
}

.page-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: #0f172a;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 16px;
}

.stats-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.stat-chip {
  padding: 4px 10px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 12px;
  font-weight: 500;
}

.stat-chip.warning {
  background: #fef2f2;
  color: #b91c1c;
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
}

.task-table-card {
  padding: 0;
}

.pagination-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 20px;
  margin-top: 16px;
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}

.pagination-total {
  font-size: 13px;
  color: #64748b;
}

.table-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 20px;
  border-bottom: 1px solid #e5e7eb;
  font-size: 13px;
  color: #64748b;
}

.task-table {
  padding: 0 20px;
}

.task-row {
  display: grid;
  grid-template-columns: 2fr 0.8fr 0.7fr 1fr 0.7fr 0.7fr 1fr 100px;
  padding: 14px 0;
  border-top: 1px solid #f1f5f9;
  align-items: center;
  cursor: pointer;
  transition: background 0.15s;
}

.task-row:hover {
  background: #f8fafc;
}

.task-row-head {
  border-top: none;
  padding-top: 0;
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  cursor: default;
}

.task-row-head:hover {
  background: transparent;
}

.task-primary {
  min-width: 0;
}

.task-name {
  font-size: 14px;
  font-weight: 600;
  color: #0f172a;
}

.project-cell {
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.project-name {
  font-size: 13px;
  color: #334155;
  font-weight: 500;
}
.project-id {
  font-size: 11px;
  color: #94a3b8;
}

.task-context {
  margin-top: 4px;
  font-size: 12px;
  color: #64748b;
}

.task-execution-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 5px;
  font-size: 11px;
  color: #64748b;
}

.task-execution-meta span {
  padding: 1px 6px;
  border-radius: 999px;
  background: #f1f5f9;
}

.task-result {
  margin-top: 4px;
  font-size: 12px;
  color: #1d4ed8;
}

.task-error {
  margin-top: 4px;
  font-size: 12px;
  color: #b91c1c;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
}

.status-pill.running {
  background: #eef2ff;
  color: #4338ca;
}

.status-pill.success {
  background: #ecfdf5;
  color: #047857;
}

.status-pill.failed {
  background: #fef2f2;
  color: #b91c1c;
}

.time-cell { font-size: 12px; color: #64748b; }
.duration-cell { font-size: 12px; color: #64748b; font-weight: 500; }

.progress-bar {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: #e2e8f0;
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  background: linear-gradient(90deg, #6366f1, #4f46e5);
}

.empty-state {
  padding: 32px 12px 8px;
  text-align: center;
  color: #94a3b8;
}

.drawer-mask {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.28);
  z-index: 1000;
}

.detail-drawer {
  position: fixed;
  top: 0;
  right: 0;
  width: 520px;
  max-width: 90vw;
  height: 100vh;
  background: #fff;
  box-shadow: -12px 0 30px rgba(15, 23, 42, 0.12);
  z-index: 1001;
  display: flex;
  flex-direction: column;
}

.detail-header,
.detail-footer {
  padding: 20px;
}

.detail-header {
  border-bottom: 1px solid #e5e7eb;
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.detail-footer {
  margin-top: auto;
  border-top: 1px solid #e5e7eb;
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}

.detail-header h2 {
  margin: 0;
  font-size: 18px;
  color: #0f172a;
  line-height: 1.35;
}

.detail-header p {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
}

.detail-body {
  padding: 20px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 20px;
  background: #ffffff;
}

.task-status-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.task-status-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.task-status-panel h3 {
  margin: 0;
  color: #0f172a;
  font-size: 16px;
  line-height: 1.45;
}

.task-status-panel p {
  margin: 0;
  color: #475569;
  font-size: 13px;
  line-height: 1.7;
}

.status-duration {
  font-size: 13px;
  font-weight: 500;
  color: #64748b;
}
.status-hint {
  margin: 6px 0 0 0;
  font-size: 13px;
  color: #64748b;
}

.detail-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.detail-section h3 {
  margin: 0;
  font-size: 14px;
  color: #0f172a;
}

.detail-context {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  color: #475569;
  font-size: 13px;
  line-height: 1.6;
}

.summary-row,
.overview-row,
.event-item {
  border-bottom: 1px solid #f1f5f9;
  padding: 10px 0;
}

.detail-label {
  display: block;
  font-size: 12px;
  color: #94a3b8;
  margin-bottom: 6px;
}

.summary-list,
.event-list,
.overview-list,
.timeline-list {
  display: flex;
  flex-direction: column;
}

.summary-row,
.overview-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.summary-row span,
.overview-row span {
  color: #64748b;
  font-size: 13px;
  flex: 0 0 auto;
}

.summary-row strong,
.overview-row strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  text-align: right;
  min-width: 0;
  word-break: break-word;
}

.event-title {
  font-size: 13px;
  color: #0f172a;
  font-weight: 600;
}

.event-time {
  margin-top: 6px;
  font-size: 12px;
  color: #94a3b8;
}

.error-box {
  padding: 12px;
  border-radius: 8px;
  background: #fff7f7;
  border: 1px solid #fecaca;
  color: #b91c1c;
  font-size: 13px;
  line-height: 1.6;
}

.timeline-list {
  gap: 0;
}

.timeline-item {
  position: relative;
  padding: 0 0 14px 18px;
  border-left: 1px solid #e2e8f0;
}

.timeline-item:last-child {
  padding-bottom: 0;
}

.timeline-dot {
  position: absolute;
  left: -4px;
  top: 4px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #64748b;
}

.technical-details {
  border-top: 1px solid #e5e7eb;
  padding-top: 14px;
}

.technical-details summary {
  cursor: pointer;
  color: #64748b;
  font-size: 13px;
  font-weight: 600;
}

.technical-details .summary-list {
  margin-top: 10px;
}

.technical-row strong {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  color: #475569;
}

.section-empty {
  color: #94a3b8;
  font-size: 13px;
}

.icon-close-btn {
  border: none;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}

.btn,
.link-btn {
  cursor: pointer;
}

.btn {
  border: 1px solid #d1d5db;
  background: #fff;
  padding: 10px 14px;
  border-radius: 10px;
}

.link-btn {
  border: none;
  background: transparent;
  color: #4f46e5;
  font-weight: 600;
}

.link-btn.danger {
  color: #dc2626;
}

.btn-danger {
  border-color: #fecaca;
  background: #fef2f2;
  color: #dc2626;
}
</style>



<style scoped>
/* 用户 2026-10-09：标题与刷新去掉后，页头只承载状态胶囊 → 收紧留白，避免"空一大块"。 */
.task-center-page .page-header {
  padding-top: 14px;
  padding-bottom: 10px;
}
</style>
