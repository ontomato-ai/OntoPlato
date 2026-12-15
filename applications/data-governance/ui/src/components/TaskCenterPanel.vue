<script setup>
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import { useTaskStore } from '@/stores/task'
import ProjectScheduledTasksPanel from '@/components/scheduled-tasks/ProjectScheduledTasksPanel.vue'
import { formatAppDateTime, parseAppTimestamp } from '@/utils/time.js'
import { normalizeProjectWorkbenchRouteTarget } from '@/utils/projectWorkbenchRoutes'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  projectId: {
    type: [Number, String],
    default: undefined
  },
  initialTab: {
    type: String,
    default: 'runs'
  },
  /**
   * 嵌入式形态（用户 2026-09-25）：作为右栏标签渲染时不再铺浮层，
   * 去掉遮罩与关闭按钮，内容（运行记录 / 定时任务两个视图）完全保留。
   */
  embedded: {
    type: Boolean,
    default: false,
  },
})
const emit = defineEmits(['close'])

const router = useRouter()
const projectStore = useProjectStore()
const taskStore = useTaskStore()
const detailDrawerOpen = ref(false)
const classProgressDetail = ref(null)
const classProgressDetailLoading = ref(false)
const scheduledPanelRef = ref(null)
const activePanelTab = ref(props.initialTab === 'scheduled' ? 'scheduled' : 'runs')
const projectMode = computed(() => Boolean(Number(props.projectId)))
/** 统一分段 TAB 的 options（把 {label,value} 映射成组件的 {key,label}）。 */
// 用户 2026-10-09：计数放到 TAB 文字右侧（运行记录=任务总数；定时任务=计划总数，由子面板 expose 提供）。
const segmentedTabOptions = computed(() => projectPanelTabs.map((tab) => ({
  key: tab.value,
  label: tab.label,
  count: tab.value === 'scheduled'
    ? Number(scheduledPanelRef.value?.totalCount || 0)
    : Number(pagination.total || 0),
})))
const projectPanelTabs = [
  { label: t('运行记录'), value: 'runs' },
  { label: t('定时任务'), value: 'scheduled' },
]

/** 供宿主（右栏标签）切换视图：重复点入口时也能切回目标视图。 */
function setTab(tab) {
  activePanelTab.value = tab === 'scheduled' ? 'scheduled' : 'runs'
}

defineExpose({ setTab, reload })

const pagination = reactive({
  current: 1,
  pageSize: 20,
  total: 0
})

const filters = reactive({
  project_id: props.projectId ? String(props.projectId) : undefined,
  source_module: undefined,
  status: undefined,
  mine_only: false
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
  if (task.status === 'running') return t('任务正在后台处理中，请耐心等待。')
  if (task.status === 'queued') return t('任务已排队，等待后台执行。')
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
  const map = { queued: t('排队中'), running: t('执行中'), failed: t('失败'), succeeded: t('已完成'), cancelled: t('已取消') }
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

const isDataSyncTask = computed(() => {
  const task = currentTask.value
  if (!task) return false
  return task.source_module === 'data-application' || task.source_module === 'application' || task.source_module === 'sync'
})

const classProgressTopClasses = computed(() => {
  if (!classProgressDetail.value) return []
  return classProgressDetail.value.class_progress_summary?.top_classes || []
})

const classProgressSummary = computed(() => {
  if (!classProgressDetail.value) return null
  return classProgressDetail.value.class_progress_summary || null
})

async function fetchClassProgressForTask() {
  const task = currentTask.value
  if (!task || !isDataSyncTask.value) {
    classProgressDetail.value = null
    return
  }
  classProgressDetailLoading.value = true
  try {
    classProgressDetail.value = null
  } catch {
    classProgressDetail.value = null
  } finally {
    classProgressDetailLoading.value = false
  }
}

function openTask(item) {
  const target = item.jump_target
  if (!target) return
  emit('close')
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
  // 数据同步任务：异步加载类级进度
  fetchClassProgressForTask()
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
  if (projectMode.value && activePanelTab.value === 'scheduled') return
  const items = await taskStore.fetchItems(queryParams.value)
  pagination.total = taskStore.pagination?.total || items.length || 0
  await Promise.all([
    projectStore.fetchProjects(),
    taskStore.fetchStats(filters.project_id ? { project_id: Number(filters.project_id) } : {})
  ])
  pagination.total = taskStore.pagination?.total || taskStore.stats?.total_count || items.length || 0
}

async function reload() {
  if (projectMode.value && activePanelTab.value === 'scheduled') {
    await scheduledPanelRef.value?.reload?.()
    return
  }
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

watch(queryParams, async () => {
  if (!projectMode.value || activePanelTab.value === 'runs') await loadData()
}, { deep: true })

watch(
  () => props.projectId,
  (projectId) => {
    filters.project_id = projectId ? String(projectId) : undefined
    pagination.current = 1
    activePanelTab.value = props.initialTab === 'scheduled' ? 'scheduled' : 'runs'
  }
)

watch(
  () => props.initialTab,
  (tab) => {
    if (!projectMode.value) return
    activePanelTab.value = tab === 'scheduled' ? 'scheduled' : 'runs'
  }
)

function handleScheduledResultOpened() {
  emit('close')
}

onMounted(async () => { await loadData() })
</script>

<template>
  <div
    :class="embedded ? 'task-panel-embedded' : 'task-panel-overlay'"
    @click.self="embedded ? undefined : emit('close')"
  >
    <div
      class="task-panel"
      :role="embedded ? 'region' : 'dialog'"
      :aria-modal="embedded ? undefined : 'true'"
      aria-labelledby="task-center-title"
    >
      <!-- 面板顶栏 -->
      <div class="panel-header">
        <div class="panel-header-left">
                    <!-- 用户 2026-10-09：**去掉「任务中心」标题**（与右栏标签标题重复）。 -->
          
        </div>
        <div class="panel-header-right">
                    <!-- 用户 2026-10-09：**去掉刷新按钮**（面板每次进入/切视图都会重新拉取，按钮属冗余）。 -->
          <!-- 嵌入式（右栏标签）不显示关闭按钮：关标签由标签栏负责 -->
          <button
            v-if="!embedded"
            class="panel-close-btn"
            :aria-label="$t('关闭任务中心')"
            @click="emit('close')"
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
            ><line
              x1="18"
              y1="6"
              x2="6"
              y2="18"
            /><line
              x1="6"
              y1="6"
              x2="18"
              y2="18"
            /></svg>
          </button>
        </div>
      </div>

      <div
        v-if="projectMode"
        class="project-task-tabs"
      >
        <!-- 用户 2026-10-09：**统一分段 TAB**（平台共享组件），不再手写 .task-tab。
             规范：组件自身 inline-flex，居中由父级 .project-task-tabs 负责。 -->
        <WorkbenchSegmentedTabs
          class="task-center-segmented"
          :options="segmentedTabOptions"
          :model-value="activePanelTab"
          :aria-label="$t('任务中心视图')"
          @update:model-value="activePanelTab = $event"
        />

                <!-- 用户 2026-10-09：去掉「执行中 / 失败」统计（TAB 右侧已有计数，重复）。 -->
      </div>

      <template v-if="activePanelTab === 'runs'">
        <!-- 筛选工具栏 -->
        <div class="panel-toolbar">
        <a-select
          v-if="!projectMode"
          v-model:value="filters.project_id"
          :placeholder="$t('全部项目')"
          style="width: 180px"
          allow-clear
          @change="handleFiltersChanged"
        >
          <a-select-option
            v-for="p in projectStore.projects"
            :key="p.id"
            :value="String(p.id)"
          >
            {{ p.name }}
          </a-select-option>
        </a-select>
                <!-- 用户 2026-10-09：去掉「当前项目」区块（面板本就在该项目上下文里）。 -->

        <a-select
          v-model:value="filters.source_module"
          :placeholder="$t('全部模块')"
          style="width: 140px"
          allow-clear
          @change="handleFiltersChanged"
        >
          <a-select-option value="ontology"> {{ $t('本体建模') }} </a-select-option>
          <a-select-option value="knowledge"> {{ $t('知识提取') }} </a-select-option>
          <a-select-option value="sync"> {{ $t('数据同步') }} </a-select-option>
          <a-select-option value="quality"> {{ $t('质量评估') }} </a-select-option>
          <a-select-option value="export"> {{ $t('数据导出') }} </a-select-option>
          <a-select-option value="import"> {{ $t('数据导入') }} </a-select-option>
          <a-select-option value="source-analysis"> {{ $t('源数据分析') }} </a-select-option>
        </a-select>

        <a-select
          v-model:value="filters.status"
          :placeholder="$t('全部状态')"
          style="width: 120px"
          allow-clear
          @change="handleFiltersChanged"
        >
          <a-select-option value="queued"> {{ $t('排队中') }} </a-select-option>
          <a-select-option value="running"> {{ $t('执行中') }} </a-select-option>
          <a-select-option value="failed"> {{ $t('失败') }} </a-select-option>
          <a-select-option value="succeeded"> {{ $t('已完成') }} </a-select-option>
          <a-select-option value="cancelled"> {{ $t('已取消') }} </a-select-option>
        </a-select>

        <a-checkbox
          v-model:checked="filters.mine_only"
          @change="handleFiltersChanged"
        > {{ $t('仅看我发起的') }} </a-checkbox>
        </div>

        <!-- 任务列表 -->
        <div class="panel-table-wrap">
                <!-- 用户 2026-10-09：去掉「共 N 条任务」行（TAB 右侧已有计数，重复；顺带去掉 sticky 白条）。 -->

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
            <div>{{ $t('所属项目') }}</div>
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
              <div
                v-if="(item.source_module === 'data-application' || item.source_module === 'application' || item.source_module === 'sync') && item.progress_percent > 0"
                class="task-mini-progress"
              >
                <span class="task-mini-progress-bar"><i :style="{ width: item.progress_percent + '%' }" /></span>
                <span>{{ item.progress_percent }}%</span>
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
            <div class="action-cell">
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
              <button
                v-if="(item.available_actions || []).includes('jump') && item.jump_target"
                class="link-btn primary"
                @click.stop="openTask(item)"
              > {{ $t('进入') }} </button>
            </div>
          </div>
        </div>

        <div
          v-else
          class="empty-state"
        > {{ taskStore.loading ? $t('加载中…') : $t('暂无符合条件的任务') }} </div>
        </div>

        <!-- 分页 -->
        <div
          v-if="taskStore.tasks.length"
          class="panel-pagination"
        >
          <a-pagination
            :current="pagination.current"
            v-model:page-size="pagination.pageSize"
            :total="pagination.total"
            :show-size-changer="true"
            :page-size-options="['10', '20', '50', '100']"
            size="small"
            @change="handlePageChange"
            @show-size-change="handlePageChange"
          />
        </div>
      </template>

      <ProjectScheduledTasksPanel
        v-else-if="projectMode"
        ref="scheduledPanelRef"
        :project-id="projectId"
        @result-opened="handleScheduledResultOpened"
      />

      <!-- 详情抽屉（全局右侧弹框） -->
      <teleport to="body">
        <div
          v-if="detailDrawerOpen"
          class="task-drawer-mask"
          @click="closeTaskDetail"
        />
        <aside
          v-if="detailDrawerOpen"
          class="task-detail-drawer"
        >
          <div class="detail-header">
            <div>
              <h2>{{ taskStore.currentTask?.task_name || $t('任务详情') }}</h2>
              <p>
                <span>{{ moduleLabel(taskStore.currentTask?.source_module) }}</span>
                <span class="detail-header-sep">·</span>
                <span>{{ taskStore.currentTask?.project_name || $t('未知项目') }}</span>
              </p>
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
            <!-- 状态卡片 -->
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

            <!-- 任务内容 -->
            <div class="detail-section">
              <h3>{{ $t('任务内容') }}</h3>
              <div class="detail-context">
                {{ taskStore.currentTask.context_summary || taskStore.currentTask.task_name }}
              </div>
            </div>

            <!-- 基本信息 -->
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

            <!-- 执行结果 -->
            <div
              v-if="resultSummary"
              class="detail-section"
            >
              <h3>{{ $t('执行结果') }}</h3>
              <div class="detail-context">
                {{ resultSummary }}
              </div>
            </div>

            <!-- 类级进度（仅数据同步任务） -->
            <div
              v-if="isDataSyncTask && classProgressSummary"
              class="detail-section"
            >
              <h3>{{ $t('类级进度') }}</h3>
              <div class="class-progress-mini">
                <div class="class-progress-mini-summary">
                  <span>{{ $t('\u007b0\u007d/\u007b1\u007d 类完成', [classProgressSummary.completed_classes, classProgressSummary.total_classes]) }}</span>
                  <span v-if="classProgressSummary.running_classes > 0"> {{ $t('· \u007b0\u007d 个进行中', [classProgressSummary.running_classes]) }}</span>
                  <span
                    v-if="classProgressSummary.failed_classes > 0"
                    style="color: #ef4444;"
                  > {{ $t('· \u007b0\u007d 个失败', [classProgressSummary.failed_classes]) }}</span>
                </div>
                <div class="class-progress-mini-bar">
                  <i :style="{ width: (classProgressSummary.total_classes > 0 ? Math.round(classProgressSummary.completed_classes / classProgressSummary.total_classes * 100) : 0) + '%' }" />
                </div>
                <div
                  v-if="classProgressTopClasses.length"
                  class="class-progress-mini-list"
                >
                  <div
                    v-for="c in classProgressTopClasses"
                    :key="c.class_name"
                    class="class-progress-mini-item"
                    :class="{ 'class-progress-mini-item--affected': c.affected_by_ddl }"
                  >
                    <span class="class-progress-mini-name">{{ c.class_label || c.class_name }}</span>
                    <span class="class-progress-mini-status">
                      <span
                        class="class-progress-mini-dot"
                        :class="'dot--' + c.status"
                      />
                      {{ c.progress_percent }}%
                    </span>
                    <span class="class-progress-mini-rows">{{ (c.processed_rows || 0).toLocaleString() }}/{{ (c.total_rows || 0).toLocaleString() }}</span>
                    <a-tag
                      v-if="c.affected_by_ddl"
                      color="warning"
                      size="small"
                    >
                      &#9888;
                    </a-tag>
                  </div>
                </div>
              </div>
            </div>

            <!-- 失败原因 -->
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
              class="btn btn-primary"
              @click="openTask(taskStore.currentTask)"
            > {{ $t('进入来源模块') }} </button>
          </div>
        </aside>
      </teleport>
    </div>
  </div>
</template>

<style scoped>
/* 遮罩层 */
.task-panel-overlay {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
  overflow: auto;
  background: rgba(15, 23, 42, 0.3);
  backdrop-filter: blur(3px);
  animation: fadeIn .15s ease;
}
@keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }

/* 嵌入式（右栏标签，用户 2026-09-25）：不铺遮罩、不固定定位，填满标签内容区；
   里面 .task-panel 去掉固定尺寸/边框/圆角/阴影/入场动画，变成普通面板。 */
.task-panel-embedded {
  display: flex;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}
.task-panel-embedded .task-panel {
  width: 100%;
  height: 100%;
  max-height: none;
  border: 0;
  border-radius: 0;
  box-shadow: none;
  animation: none;
  background: #fff;
}

/* 面板主体 */
.task-panel {
  width: min(1320px, calc(100vw - 64px));
  height: min(820px, calc(100vh - 64px));
  max-height: calc(100vh - 64px);
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #f8fafc;
  border: 1px solid rgba(148, 163, 184, 0.35);
  border-radius: 12px;
  box-shadow: 0 24px 70px rgba(15, 23, 42, 0.24), 0 4px 16px rgba(15, 23, 42, 0.08);
  animation: modalEnter .2s ease;
}
@keyframes modalEnter {
  from { transform: translateY(-8px) scale(.985); opacity: 0.8; }
  to { transform: translateY(0) scale(1); opacity: 1; }
}

/* 面板顶栏 */
.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 24px;
  background: #fff;
  border-bottom: 1px solid #e2e8f0;
  flex-shrink: 0;
}
.panel-header-left {
  display: flex;
  align-items: center;
  gap: 16px;
}
.panel-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #0f172a;
}
.panel-stats {
  display: flex;
  gap: 8px;
}
.stat-chip {
  padding: 2px 10px;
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
.panel-header-right {
  display: flex;
  align-items: center;
  gap: 12px;
}
.project-task-tabs {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  padding: 8px 24px;
  background: #fff;
  border-bottom: 1px solid #e2e8f0;
}
.task-tab-list { display: flex; align-items: stretch; gap: 4px; min-width: 220px; }
.task-tab {
  position: relative;
  min-width: 96px;
  height: 40px;
  padding: 0 14px;
  border: 0;
  background: transparent;
  color: #64748b;
  font-size: 13px;
  cursor: pointer;
}
.task-tab::after {
  position: absolute;
  right: 12px;
  bottom: 0;
  left: 12px;
  height: 2px;
  border-radius: 2px 2px 0 0;
  background: transparent;
  content: '';
}
.task-tab:hover { color: #4f46e5; }
.task-tab.active { color: #4f46e5; font-weight: 600; }
.task-tab.active::after { background: #4f46e5; }
.panel-close-btn {
  width: 32px; height: 32px;
  display: flex; align-items: center; justify-content: center;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
}
.panel-close-btn:hover { background: #f1f5f9; color: #334155; }

/* 筛选工具栏 */
.panel-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 10px 24px;
  background: #fff;
  border-bottom: 1px solid #e2e8f0;
  flex-shrink: 0;
}
.fixed-project-filter {
  width: 180px;
  min-width: 0;
  display: grid;
  gap: 1px;
  padding: 4px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}
.fixed-project-filter span { color: #94a3b8; font-size: 10px; }
.fixed-project-filter strong { overflow: hidden; color: #334155; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }

/* 表格区域 */
.panel-table-wrap {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 0 24px;
  background: #fff;
  margin: 0;
}
.table-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 0;
  font-size: 13px;
  color: #64748b;
  position: sticky;
  top: 0;
  background: #fff;
  z-index: 1;
}
.task-table {
  padding: 0;
}
.task-row {
  display: grid;
  grid-template-columns: 2fr 0.8fr 0.7fr 1fr 0.7fr 0.7fr 1fr 100px;
  padding: 12px 0;
  border-top: 1px solid #f1f5f9;
  align-items: center;
  cursor: pointer;
  transition: background .15s;
  font-size: 13px;
}
.task-row:hover { background: #f8fafc; }
.task-row-head {
  border-top: none;
  padding-top: 0;
  font-size: 12px;
  font-weight: 600;
  color: #94a3b8;
  cursor: default;
  padding-bottom: 8px;
}
.task-row-head:hover { background: transparent; }
.task-primary { min-width: 0; }
.task-name {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-context {
  margin-top: 2px;
  font-size: 12px;
  color: #64748b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-execution-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
  font-size: 11px;
  color: #64748b;
}
.task-execution-meta span {
  padding: 1px 6px;
  border-radius: 999px;
  background: #f1f5f9;
}
.task-error {
  margin-top: 2px;
  font-size: 12px;
  color: #b91c1c;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 项目列 */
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

/* 操作列 */
.action-cell {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}
.link-btn {
  background: none;
  border: none;
  color: #4F46E5;
  font-size: 12px;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 4px;
}
.link-btn:hover { background: #eef2ff; }
.link-btn.primary { font-weight: 600; }
.link-btn.danger { color: #dc2626; }
.link-btn.danger:hover { background: #fef2f2; }

/* 状态 */
.status-pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.status-pill.running { background: #dbeafe; color: #1d4ed8; }
.status-pill.success { background: #dcfce7; color: #16a34a; }
.status-pill.failed { background: #fef2f2; color: #b91c1c; }
.status-pill.muted { background: #f1f5f9; color: #94a3b8; }

.time-cell { font-size: 12px; color: #64748b; }
.duration-cell { font-size: 12px; color: #64748b; font-weight: 500; }

/* 分页 */
.panel-pagination {
  display: flex;
  justify-content: center;
  padding: 12px 24px;
  background: #fff;
  border-top: 1px solid #e2e8f0;
  flex-shrink: 0;
}

.empty-state {
  padding: 48px 0;
  text-align: center;
  color: #94a3b8;
  font-size: 14px;
}

@media (max-width: 900px) {
  .task-panel-overlay { padding: 16px; }
  .task-panel {
    width: 100%;
    height: calc(100vh - 32px);
    max-height: calc(100vh - 32px);
  }
  .panel-header, .panel-toolbar { padding-left: 16px; padding-right: 16px; }
  .project-task-tabs { padding-left: 16px; padding-right: 16px; }
  .panel-table-wrap { padding-left: 16px; padding-right: 16px; }
  .panel-pagination { padding-left: 16px; padding-right: 16px; }
}

@media (max-width: 640px) {
  .task-panel-overlay { padding: 8px; }
  .task-panel {
    height: calc(100vh - 16px);
    max-height: calc(100vh - 16px);
    border-radius: 8px;
  }
  .panel-header { padding: 10px 12px; }
  .panel-header-left { min-width: 0; gap: 8px; }
  .panel-title { font-size: 15px; }
  .panel-header-right { gap: 6px; }
  .panel-header-right .ant-btn { padding-inline: 8px; }
  .project-task-tabs, .panel-toolbar { padding-left: 12px; padding-right: 12px; }
  .panel-table-wrap { padding-left: 12px; padding-right: 12px; }
  .panel-pagination { padding-left: 12px; padding-right: 12px; }
}
</style>

<!-- 抽屉样式（非 scoped，teleport 到 body 后需要全局样式） -->
<style>
@keyframes task-drawer-fadeIn { from { opacity: 0; } to { opacity: 1; } }
@keyframes task-drawer-slideIn { from { transform: translateX(40px); opacity: 0.8; } to { transform: translateX(0); opacity: 1; } }

.task-drawer-mask {
  position: fixed;
  inset: 0;
  z-index: 1000;
  background: rgba(15, 23, 42, 0.3);
  animation: task-drawer-fadeIn .15s ease;
}
.task-detail-drawer {
  position: fixed;
  top: 0; right: 0;
  width: 520px;
  max-width: 100vw;
  height: 100vh;
  background: #fff;
  z-index: 1001;
  display: flex;
  flex-direction: column;
  box-shadow: -8px 0 30px rgba(0,0,0,.12);
  animation: task-drawer-slideIn .2s ease;
}

.task-detail-drawer .detail-header {
  display: flex; align-items: flex-start; justify-content: space-between;
  padding: 16px 20px; border-bottom: 1px solid #e2e8f0; flex-shrink: 0;
}
.task-detail-drawer .detail-header h2 { margin: 0 0 4px 0; font-size: 16px; font-weight: 600; color: #0f172a; }
.task-detail-drawer .detail-header p { margin: 0; font-size: 12px; color: #94a3b8; }
.task-detail-drawer .detail-header-sep { margin: 0 4px; color: #cbd5e1; }
.task-detail-drawer .icon-close-btn {
  padding: 4px 12px; border: 1px solid #e2e8f0; border-radius: 6px;
  background: #fff; font-size: 12px; color: #64748b; cursor: pointer;
}
.task-detail-drawer .icon-close-btn:hover { background: #f1f5f9; }

.task-detail-drawer .detail-body {
  flex: 1; overflow-y: auto; padding: 16px 20px;
  display: flex; flex-direction: column; gap: 16px;
}

.task-detail-drawer .task-status-panel {
  padding: 16px; background: #f8fafc; border-radius: 8px; border: 1px solid #e2e8f0;
}
.task-detail-drawer .task-status-head { display: flex; align-items: center; gap: 12px; margin-bottom: 6px; }
.task-detail-drawer .status-duration { font-size: 13px; font-weight: 500; color: #64748b; }
.task-detail-drawer .status-hint { margin: 0; font-size: 13px; color: #64748b; }

.task-detail-drawer .detail-section h3 {
  margin: 0 0 8px 0; font-size: 13px; font-weight: 600; color: #64748b;
}
.task-detail-drawer .detail-context {
  font-size: 13px; color: #334155; line-height: 1.6;
  padding: 12px; background: #f8fafc; border-radius: 6px;
}

.task-detail-drawer .overview-list { display: flex; flex-direction: column; gap: 6px; }
.task-detail-drawer .overview-row {
  display: flex; justify-content: space-between; align-items: center;
  padding: 6px 0; font-size: 13px; color: #64748b;
}
.task-detail-drawer .overview-row strong {
  color: #334155; font-weight: 500; text-align: right;
  max-width: 60%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}

.task-detail-drawer .error-box {
  padding: 12px; background: #fef2f2; border-radius: 6px;
  font-size: 13px; color: #b91c1c; line-height: 1.6; white-space: pre-wrap;
}

.task-detail-drawer .detail-footer {
  display: flex; gap: 8px; padding: 12px 20px;
  border-top: 1px solid #e2e8f0; flex-shrink: 0;
}
.task-detail-drawer .btn {
  padding: 6px 16px; border-radius: 6px; font-size: 13px;
  cursor: pointer; border: 1px solid #e2e8f0;
}
.task-detail-drawer .btn-secondary { background: #fff; color: #475569; }
.task-detail-drawer .btn-secondary:hover { background: #f8fafc; }
.task-detail-drawer .btn-primary { background: #4F46E5; color: #fff; border-color: #4F46E5; }
.task-detail-drawer .btn-primary:hover { background: #4338CA; }

.task-detail-drawer .status-pill {
  display: inline-block; padding: 2px 8px; border-radius: 999px;
  font-size: 12px; font-weight: 500; white-space: nowrap;
}
.task-detail-drawer .status-pill.running { background: #dbeafe; color: #1d4ed8; }
.task-detail-drawer .status-pill.success { background: #dcfce7; color: #16a34a; }
.task-detail-drawer .status-pill.failed { background: #fef2f2; color: #b91c1c; }
.task-detail-drawer .status-pill.muted { background: #f1f5f9; color: #94a3b8; }

/* 类级进度迷你版 */
.class-progress-mini { margin-top: 4px; }
.class-progress-mini-summary {
  font-size: 13px; color: #475569; margin-bottom: 8px;
}
.class-progress-mini-bar {
  height: 6px; background: #e2e8f0; border-radius: 3px; margin-bottom: 10px;
  overflow: hidden;
}
.class-progress-mini-bar i {
  display: block; height: 100%; background: linear-gradient(90deg, #4F46E5, #7C3AED);
  border-radius: 3px; transition: width 0.5s ease;
}
.class-progress-mini-list { display: flex; flex-direction: column; gap: 6px; }
.class-progress-mini-item {
  display: flex; align-items: center; gap: 8px; padding: 6px 10px;
  background: #f8fafc; border-radius: 6px; font-size: 12px;
  border: 1px solid #e2e8f0;
}
.class-progress-mini-item--affected {
  border-color: #fbbf24; background: #fffbeb;
}
.class-progress-mini-name { flex: 1; font-weight: 500; color: #1e293b; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.class-progress-mini-status { color: #64748b; white-space: nowrap; }
.class-progress-mini-rows { color: #94a3b8; white-space: nowrap; }
.class-progress-mini-dot {
  display: inline-block; width: 6px; height: 6px; border-radius: 50%; margin-right: 3px;
  vertical-align: middle;
}
.class-progress-mini-dot.dot--completed { background: #22c55e; }
.class-progress-mini-dot.dot--running { background: #3b82f6; animation: pulse 1.5s infinite; }
.class-progress-mini-dot.dot--queued { background: #94a3b8; }
.class-progress-mini-dot.dot--failed { background: #ef4444; }
@keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.3; } }

/* 任务列表行内迷你进度 */
.task-mini-progress {
  display: flex; align-items: center; gap: 6px; margin-top: 4px;
  font-size: 11px; color: #64748b;
}
.task-mini-progress-bar {
  flex: 1; height: 4px; background: #e2e8f0; border-radius: 2px;
  max-width: 80px; overflow: hidden;
}
.task-mini-progress-bar i {
  display: block; height: 100%; background: #4F46E5;
  border-radius: 2px; transition: width 0.5s ease;
}
</style>


<style scoped>
/* 用户 2026-10-09：统一 TAB 的容器 —— 分段控件自身 inline-flex，**居中由父级负责**（布局规范 §2）。 */
.project-task-tabs {
  display: flex;
  justify-content: center;
  padding-top: 14px;
  padding-bottom: 12px;
}
</style>


<style scoped>
/* 用户 2026-10-09：状态行（TAB 之后）+ TAB 容器居中/留白，符合布局规范 §1/§2。 */
.panel-stats-row {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding-bottom: 10px;
}
</style>

<style scoped>
/* 用户 2026-10-09（用户视角）：把「任务中心」标题与刷新按钮去掉后，嵌入右栏时的顶栏**已无任何内容**
   （关闭按钮在嵌入式下本就不显示，关闭由标签栏负责）→ 整条隐藏，避免"空条 + 分隔线"白占约 48px，
   同时让统一 TAB 上移到规范位置（距顶 ≈14px，布局规范 §2）。 */
.task-panel-embedded .panel-header {
  display: none;
}
</style>


<style scoped>
/* 用户 2026-10-09：运行记录空态与系统统一（极简一行灰字，去掉厚重占位）。 */
.task-panel-embedded .empty-state,
.empty-state {
  padding: 22px 0;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
  background: transparent;
  border: 0;
}
</style>

