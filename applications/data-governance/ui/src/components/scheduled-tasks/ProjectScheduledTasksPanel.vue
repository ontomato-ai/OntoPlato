<template>
  <section class="scheduled-task-panel">
    <div class="scheduled-toolbar">
      <div>
        <a-select v-model:value="statusFilter" allow-clear :placeholder="$t('全部计划状态')" style="width: 140px" @change="reload">
          <a-select-option value="enabled">{{ $t('已启用') }}</a-select-option>
          <a-select-option value="paused">{{ $t('已暂停') }}</a-select-option>
          <a-select-option value="blocked">{{ $t('已阻断') }}</a-select-option>
        </a-select>
        <!-- 用户 2026-10-09：去掉这句说明文案（界面自解释，无需旁白）。 -->
      </div>
      <a-button v-if="canManage" type="primary" @click="openCreate"><PlusOutlined />{{ $t('新建定时任务') }}</a-button>
    </div>

    <a-spin :spinning="loading">
      <a-table
        class="scheduled-plan-table"
        row-key="plan_id"
        size="small"
        :columns="columns"
        :data-source="plans"
        :pagination="false"
        :scroll="{ x: 1120 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'name'">
            <div class="plan-name-cell">
              <strong>{{ record.name }}</strong>
              <span>{{ templateLabel(record.template_key) }}</span>
            </div>
          </template>
          <template v-else-if="column.key === 'status'">
            <div class="status-cell">
              <a-switch
                v-if="canManage && record.status !== 'blocked'"
                :checked="record.status === 'enabled'"
                size="small"
                :loading="actionPlanId === record.plan_id"
                @change="togglePlan(record)"
              />
              <a-tag :color="statusTagColor(planStatusMeta(record.status).tone)">{{ planStatusMeta(record.status).label }}</a-tag>
            </div>
          </template>
          <template v-else-if="column.key === 'schedule'">
            <div class="schedule-cell"><span>{{ scheduleSummary(record) }}</span><small>{{ record.timezone }}</small></div>
          </template>
          <template v-else-if="column.key === 'next'">
            <div class="next-window-cell"><strong>{{ formatTime(record.next_run_at) }}</strong><small v-if="record.next_run_at">{{ windowDeadline(record) }}</small><span v-else>-</span></div>
          </template>
          <template v-else-if="column.key === 'latest'">
            <div v-if="record.last_run_status" class="latest-run-cell">
              <a-tag :color="statusTagColor(runStatusMeta(record.last_run_status).tone)">{{ runStatusMeta(record.last_run_status).label }}</a-tag>
              <small>{{ formatTime(record.last_finished_at || record.last_started_at) }}</small>
            </div>
            <span v-else>-</span>
          </template>
          <template v-else-if="column.key === 'blocked'">
            <a-tooltip v-if="record.blocked_reason" :title="record.blocked_reason"><span class="blocked-reason">{{ record.blocked_reason }}</span></a-tooltip>
            <span v-else>-</span>
          </template>
          <template v-else-if="column.key === 'actions'">
            <div class="plan-actions">
              <a-button v-if="actions(record).includes('run_now')" type="link" size="small" @click="runNow(record)"><PlayCircleOutlined />{{ $t('立即运行') }}</a-button>
              <a-button type="link" size="small" @click="openHistory(record)"><HistoryOutlined />{{ $t('运行记录') }}</a-button>
              <a-dropdown v-if="actions(record).some(action => ['edit', 'validate', 'pause', 'resume', 'delete'].includes(action))" trigger="click">
                <a-button type="link" size="small">{{ $t('管理') }}<DownOutlined /></a-button>
                <template #overlay>
                  <a-menu @click="({ key }) => handleMoreAction(key, record)">
                    <a-menu-item v-if="actions(record).includes('edit')" key="edit"><EditOutlined />{{ $t('编辑任务') }}</a-menu-item>
                    <a-menu-item v-if="actions(record).includes('pause')" key="pause"><PauseCircleOutlined />{{ $t('暂停计划') }}</a-menu-item>
                    <a-menu-item v-if="actions(record).includes('resume')" key="resume"><PlayCircleOutlined />{{ $t('启用计划') }}</a-menu-item>
                    <a-menu-item v-if="actions(record).includes('validate')" key="validate"><SafetyCertificateOutlined />{{ $t('重新校验') }}</a-menu-item>
                    <a-menu-divider />
                    <a-menu-item key="delete" danger><DeleteOutlined />{{ $t('删除任务') }}</a-menu-item>
                  </a-menu>
                </template>
              </a-dropdown>
            </div>
          </template>
        </template>
        <!-- 用户 2026-10-09：空态与系统统一（极简一行灰字）。 -->
        <template #emptyText><div class="table-empty-hint">{{ $t('暂无定时任务') }}</div></template>
      </a-table>
    </a-spin>

    <div v-if="pagination.total > pagination.page_size" class="plan-pagination">
      <a-pagination size="small" :current="pagination.page" v-model:page-size="pagination.page_size" :total="pagination.total" @change="changePage" />
    </div>

    <ScheduledTaskEditorDrawer
      :open="editorOpen"
      :project-id="projectId"
      :plan="editingPlan"
      @close="closeEditor"
      @saved="handleSaved"
    />
    <ScheduledTaskRunDrawer
      :open="runDrawerOpen"
      :project-id="projectId"
      :plan="historyPlan"
      :can-run="canRun"
      @close="runDrawerOpen = false"
      @result-opened="emit('result-opened', $event)"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  DeleteOutlined, DownOutlined, EditOutlined, HistoryOutlined, PauseCircleOutlined,
  PlayCircleOutlined, PlusOutlined, SafetyCertificateOutlined,
} from '@ant-design/icons-vue'
import { useScheduledTaskStore } from '@/stores/scheduled-task'
import { useAuthzStore } from '@/stores/authz'
import { useUserStore } from '@/stores/user'
import { formatAppDateTime } from '@/utils/time.js'
import ScheduledTaskEditorDrawer from './ScheduledTaskEditorDrawer.vue'
import ScheduledTaskRunDrawer from './ScheduledTaskRunDrawer.vue'
import {
  planActionKeys,
  planStatusMeta,
  runStatusMeta,
  scheduleSummary,
  statusTagColor,
} from './scheduledTaskModel.js'
import { t } from '@/i18n'

const props = defineProps({ projectId: { type: [Number, String], required: true } })
const emit = defineEmits(['result-opened'])
const store = useScheduledTaskStore()
const authzStore = useAuthzStore()
const userStore = useUserStore()
const statusFilter = ref(undefined)
const page = ref(1)
const editorOpen = ref(false)
const editingPlan = ref(null)
const runDrawerOpen = ref(false)
const historyPlan = ref(null)
const actionPlanId = ref('')
const projectState = computed(() => store.stateFor(props.projectId))
const plans = computed(() => projectState.value.plans)
const pagination = computed(() => projectState.value.pagination)
const loading = computed(() => projectState.value.loading)
const canManage = computed(() => userStore.isSuperuser || authzStore.hasProjectPermission(props.projectId, 'project.ai_schedule.manage'))
const canRun = computed(() => userStore.isSuperuser || authzStore.hasProjectPermission(props.projectId, 'project.ai_schedule.run'))

const columns = [
  { title: t('任务'), key: 'name', width: 210 },
  { title: t('状态'), key: 'status', width: 125 },
  { title: t('执行计划'), key: 'schedule', width: 230 },
  { title: t('下一执行窗口'), key: 'next', width: 160 },
  { title: t('最近运行'), key: 'latest', width: 125 },
  { title: t('阻断原因'), key: 'blocked', width: 150 },
  { title: t('操作'), key: 'actions', width: 250, fixed: 'right' },
]

function actions(plan) {
  return planActionKeys(plan).filter(action => {
    if (action === 'history') return true
    if (action === 'run_now') return canRun.value
    return canManage.value
  })
}
function formatTime(value) { return value ? formatAppDateTime(value, { year: 'numeric', hour12: false }) : '-' }
function windowDeadline(plan) {
  const end = plan.window_end_time || '--:--'
  return end <= (plan.local_time || '') ? t('最晚次日 {0}', [end]) : t('最晚 {0}', [end])
}
function templateLabel(key) { return projectState.value.templates.find(item => item.key === key)?.label || key || t('AI 任务') }

async function reload() {
  if (!Number(props.projectId)) return
  store.activateProject(props.projectId)
  try {
    await Promise.all([
      store.fetchPlans(props.projectId, { page: page.value, page_size: 20, ...(statusFilter.value ? { status: statusFilter.value } : {}) }),
      projectState.value.templates.length ? Promise.resolve() : store.fetchTemplates(props.projectId),
    ])
  } catch (error) {
    message.error(error?.message || t('加载定时任务失败'))
  }
}

function openCreate() { editingPlan.value = null; editorOpen.value = true }
function openEdit(plan) { editingPlan.value = plan; editorOpen.value = true }
function closeEditor() { editorOpen.value = false; editingPlan.value = null }
function openHistory(plan) { historyPlan.value = plan; runDrawerOpen.value = true }
function handleSaved() { void reload() }
function changePage(nextPage) { page.value = nextPage; void reload() }

async function withPlanAction(plan, action, successText) {
  actionPlanId.value = plan.plan_id
  try {
    await store[action](props.projectId, plan.plan_id)
    message.success(successText)
    await reload()
  } finally { actionPlanId.value = '' }
}

function togglePlan(plan) {
  return plan.status === 'enabled'
    ? withPlanAction(plan, 'pausePlan', t('定时任务已暂停'))
    : withPlanAction(plan, 'resumePlan', t('定时任务已启用'))
}
function pausePlan(plan) { return withPlanAction(plan, 'pausePlan', t('定时任务已暂停')) }
function resumePlan(plan) { return withPlanAction(plan, 'resumePlan', t('定时任务已启用')) }
function validatePlan(plan) { return withPlanAction(plan, 'validatePlan', t('计划已重新校验')) }
async function runNow(plan) { await store.runNow(props.projectId, plan.plan_id, { reason: '用户从计划列表立即运行' }); message.success(t('运行已进入调度队列')); await reload() }

function deletePlan(plan) {
  Modal.confirm({
    title: t('删除定时任务？'), content: t('计划「{0}」将停止后续触发，历史运行仍会保留。', [plan.name]),
    okText: t('删除'), okType: 'danger', cancelText: t('取消'),
    async onOk() { await store.deletePlan(props.projectId, plan.plan_id); message.success(t('定时任务已删除')); await reload() },
  })
}

function handleMoreAction(key, plan) {
  if (key === 'edit') openEdit(plan)
  if (key === 'pause') void pausePlan(plan)
  if (key === 'resume') void resumePlan(plan)
  if (key === 'validate') void validatePlan(plan)
  if (key === 'delete') deletePlan(plan)
}

watch(() => props.projectId, () => { page.value = 1; statusFilter.value = undefined; void reload() })
onMounted(() => void reload())
// 用户 2026-10-09：把计划总数抛给宿主，用于 TAB 文字右侧的计数。
const totalCount = computed(() => Number(pagination.value?.total || 0))
defineExpose({ reload, totalCount })
</script>

<style scoped>
.scheduled-task-panel { flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column; overflow: hidden; padding: 14px 18px 18px; }
.scheduled-toolbar { flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.scheduled-toolbar > div { display: flex; align-items: center; gap: 12px; }.scheduled-toolbar span { color: #6b778c; font-size: 12px; }
.scheduled-task-panel > :deep(.ant-spin-nested-loading) { flex: 1 1 auto; min-height: 0; overflow: auto; }
.scheduled-plan-table { min-height: 0; }
.plan-name-cell, .schedule-cell, .next-window-cell, .latest-run-cell { min-width: 0; display: grid; gap: 3px; }
.plan-name-cell strong { overflow: hidden; color: #172033; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.plan-name-cell span, .schedule-cell small, .next-window-cell small, .latest-run-cell small { color: #7a8599; font-size: 11px; }
.schedule-cell span { color: #334155; font-size: 12px; line-height: 18px; }.next-window-cell strong { color: #263248; font-size: 12px; }
.status-cell { display: flex; align-items: center; gap: 7px; }.latest-run-cell :deep(.ant-tag) { width: fit-content; }
.blocked-reason { display: block; overflow: hidden; color: #b42318; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.plan-actions { display: flex; align-items: center; gap: 2px; white-space: nowrap; }.plan-actions :deep(.ant-btn) { height: 28px; padding: 0 5px; }
.plan-pagination { display: flex; justify-content: flex-end; padding-top: 12px; }
</style>



<style scoped>
/* 用户 2026-10-09：`#emptyText` 插槽内容渲染在 a-table 内部，scoped 属性不会带进去 →
   必须用 :deep() 才能真正命中（否则空态仍是 antd 默认的 14px 灰字）。 */
.scheduled-task-panel :deep(.table-empty-hint),
:deep(.ant-table-placeholder .table-empty-hint) {
  padding: 22px 0;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}
</style>
