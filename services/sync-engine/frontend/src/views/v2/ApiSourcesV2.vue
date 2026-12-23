<template>
  <section class="sync-v2-page api-source-page">
    <header class="v2-page-head">
      <div>
        <h2>API 源同步</h2>
        <p>API 数据来源走独立派发通道：按源接口的增量能力建策略、定时/手动派发，结果进入同步任务。</p>
      </div>
      <a-space wrap>
        <a-button type="primary" size="small" :disabled="!canManage" @click="openCreate">新建同步策略</a-button>
        <a-button size="small" :loading="loading" @click="load">刷新</a-button>
      </a-space>
    </header>

    <a-alert
      type="info"
      show-icon
      class="api-source-channel"
      message="独立通道：API 表不会混进标准发布批次，但每次派发都会生成可追踪的同步任务与批次。"
    />

    <section class="api-source-context-bar">
      <div class="api-context-item">
        <span>API 表</span>
        <strong>{{ bindings.length }}</strong>
        <em>认证 {{ certifiedCount }} · 待认证 {{ Math.max(0, bindings.length - certifiedCount) }}</em>
      </div>
      <div class="api-context-item">
        <span>同步策略</span>
        <strong>{{ policies.length }}</strong>
        <em>启用 {{ enabledCount }} · 暂停 {{ pausedCount }}</em>
      </div>
      <div class="api-context-item">
        <span>最近派发</span>
        <strong>{{ latestDispatch ? dispatchLabel(latestDispatch.status) : '暂无' }}</strong>
        <em>{{ latestDispatch ? formatTime(apiDispatchTime(latestDispatch)) : '还没有派发记录' }}</em>
      </div>
    </section>

    <a-alert
      v-if="staleBindings.length"
      type="warning"
      show-icon
      class="api-source-stale"
      :message="`${staleBindings.length} 张 API 表的结构已变化，需要重新认证增量能力`"
      description="认证过期后，相关策略可能被阻断或只能手动全量同步；请打开策略配置重新认证。"
    >
      <template #action>
        <a-button size="small" @click="openManage">去处理</a-button>
      </template>
    </a-alert>

    <a-collapse v-if="bindings.length" class="api-capability-collapse" ghost>
      <a-collapse-panel key="capabilities" :header="`API 表能力与变更 · ${bindings.length} 张${staleBindings.length ? ` · ${staleBindings.length} 张需处理` : ''}`">
        <div class="api-binding-list">
          <div v-for="binding in bindings" :key="binding.id" class="api-binding-row">
            <strong>{{ bindingLabel(binding) }}</strong>
            <a-tag :color="binding.capability_report?.incremental_certified ? 'green' : 'orange'">
              {{ binding.capability_report?.incremental_certified ? '增量已认证' : '未认证增量' }}
            </a-tag>
            <span v-if="binding.capability_report?.certification_stale_reason" class="api-binding-change">
              结构已变化：{{ binding.capability_report.certification_stale_reason }}
            </span>
            <span v-else class="api-muted">只能手动全量同步，除非认证通过</span>
          </div>
        </div>
      </a-collapse-panel>
    </a-collapse>

    <a-alert v-if="error" type="error" show-icon :message="error" class="v2-alert">
      <template #action>
        <a-button type="link" size="small" @click="load">重试</a-button>
      </template>
    </a-alert>

    <a-tabs v-model:activeKey="activeTab" class="api-source-tabs">
      <a-tab-pane key="policies" :tab="`同步策略 ${policies.length}`">
        <div v-if="policies.length" class="api-policy-toolbar">
          <a-input v-model:value="policySearch" allow-clear placeholder="搜索策略名 / 编号 / 来源表 / 技术 ID / 批次" />
          <span class="api-muted">最近派发优先；从未派发按创建时间倒序 · {{ visiblePolicies.length }} / {{ policies.length }} 条</span>
        </div>
        <div v-if="policies.length" class="api-policy-grid">
          <article v-for="policy in visiblePolicies" :key="policy.id" class="api-policy-card">
            <header class="api-policy-head">
              <div>
                <strong>{{ policy.name }}</strong>
                <a-tag :color="policy.status === 'enabled' ? 'green' : policy.status === 'blocked' ? 'orange' : 'default'">
                  {{ policyStatusLabel(policy.status) }}
                </a-tag>
              </div>
              <a-button size="small" type="text" :loading="runningPolicyIds.has(policy.id)" @click="runNow(policy)">
                立即同步一次
              </a-button>
            </header>
            <div class="api-policy-meta">
              <span>计划：{{ scheduleText(policy) }}</span>
              <span>目标：{{ targetNames(policy) || '未选择目标' }}</span>
              <span>策略 #{{ policy.id }}</span>
              <span>Checkpoint：v{{ policy.checkpoint?.committed_version ?? 0 }}</span>
            </div>
            <div class="api-policy-sources">
              <span class="api-muted">来源表 · {{ sourcesOf(policy).length }} 张</span>
              <div v-for="source in sourcesOf(policy)" :key="source.id" class="api-policy-source">
                <strong>{{ source.label }}</strong>
                <details><summary>查看技术 ID</summary><span>{{ source.technical }}</span></details>
              </div>
              <span v-if="!sourcesOf(policy).length" class="api-muted">未提供来源表绑定</span>
            </div>
            <div v-if="policy.latest_dispatch" class="api-policy-dispatch">
              <span>最近派发</span>
              <a-tag :color="dispatchTone(policy.latest_dispatch.status)">{{ dispatchLabel(policy.latest_dispatch.status) }}</a-tag>
              <a-tag v-if="policy.latest_dispatch.row_limit" color="purple">限量 · 最多 {{ policy.latest_dispatch.row_limit }} 行</a-tag>
              <span class="api-muted">{{ formatTime(apiDispatchTime(policy.latest_dispatch)) }}</span>
              <span>派发 #{{ policy.latest_dispatch.id }}</span>
              <strong v-if="policy.latest_dispatch.release_batch_id">批次 #{{ policy.latest_dispatch.release_batch_id }}</strong>
              <span v-else class="api-muted">尚未生成批次</span>
              <a-button type="link" size="small" @click="goRuns">查看同步任务</a-button>
              <p v-if="policy.latest_dispatch.error_message" class="api-policy-error">{{ policy.latest_dispatch.error_message }}</p>
            </div>
            <div v-else class="api-policy-dispatch api-muted">还没有派发记录；保存策略后可手动同步一次。</div>
            <footer class="api-policy-actions">
              <a-button v-if="sourcesOf(policy).length === 1" type="link" size="small" :disabled="runningPolicyIds.has(policy.id)" @click="openLimitedRun(policy)">
                限量同步
              </a-button>
              <a-button type="link" size="small" @click="openEdit(policy)">编辑</a-button>
              <a-button type="link" size="small" :loading="togglingId === policy.id" @click="togglePolicy(policy)">
                {{ policy.status === 'paused' ? '启用' : '暂停' }}
              </a-button>
              <a-popconfirm title="删除该策略？历史派发记录会被清理，已写入目标的数据不受影响。" @confirm="deletePolicy(policy)">
                <a-button type="link" size="small" danger :loading="deletingId === policy.id">删除</a-button>
              </a-popconfirm>
            </footer>
          </article>
          <a-empty v-if="!visiblePolicies.length" description="没有匹配的策略，请调整搜索条件" />
        </div>
        <a-empty v-else :description="bindings.length ? '还没有 API 同步策略；新建策略即可开始闭环。' : '还没有已绑定的 API 表；请先在数据来源里完成测试并发现资源。'">
          <a-button v-if="bindings.length" type="primary" @click="openCreate">新建同步策略</a-button>
        </a-empty>
      </a-tab-pane>

      <a-tab-pane key="dispatches" :tab="`派发记录 ${dispatches.length}`">
        <a-spin :spinning="dispatchesLoading">
          <div v-if="dispatches.length" class="api-dispatch-list">
            <article v-for="item in sortedDispatches" :key="item.id" class="api-dispatch-card">
              <header>
                <strong>{{ item.policy_name || `策略 #${item.policy_id}` }}</strong>
                <a-tag :color="dispatchTone(item.status)">{{ dispatchLabel(item.status) }}</a-tag>
              </header>
              <div class="api-dispatch-meta">
                <span>策略 #{{ item.policy_id }} · 派发 #{{ item.id }}</span>
                <a-tag v-if="item.row_limit" color="purple">限量 · 最多 {{ item.row_limit }} 行</a-tag>
                <span>派发时间 {{ formatTime(apiDispatchTime(item)) }}</span>
                <span v-if="item.release_batch_id">批次 #{{ item.release_batch_id }}</span>
                <a-button type="link" size="small" @click="goRuns">打开同步任务</a-button>
              </div>
              <p v-if="item.error_message" class="api-policy-error">{{ item.error_message }}</p>
            </article>
          </div>
          <a-empty v-else description="还没有 API 派发记录；在「同步策略」里立即同步一次后会生成任务。" />
        </a-spin>
      </a-tab-pane>
    </a-tabs>

    <a-modal
      :open="Boolean(limitedPolicy)"
      title="限量同步一次"
      ok-text="确认同步"
      cancel-text="取消"
      :confirm-loading="limitedSubmitting"
      :ok-button-props="{ disabled: validRowLimit == null || limitedSubmitting }"
      :cancel-button-props="{ disabled: limitedSubmitting }"
      :closable="!limitedSubmitting"
      :mask-closable="!limitedSubmitting"
      :keyboard="!limitedSubmitting"
      @ok="submitLimitedRun"
      @cancel="limitedPolicy = null"
    >
      <p v-if="limitedPolicy">{{ limitedPolicy.name }} · {{ sourcesOf(limitedPolicy)[0]?.label }}</p>
      <a-alert
        type="warning"
        show-icon
        message="会实际写入策略配置的目标，不是预览。"
        description="本次只限制 API 源读取行数，不更新正式同步检查点（Checkpoint），也不会修改同步策略或定时计划。"
      />
      <a-form layout="vertical" style="margin-top: 12px" @submit.prevent="submitLimitedRun">
        <a-form-item
          label="读取行数上限"
          html-for="api-source-row-limit"
          :validate-status="validRowLimit == null ? 'error' : ''"
          :help="`请输入 1–${MAX_API_SOURCE_ROW_LIMIT} 的整数。`"
        >
          <a-input id="api-source-row-limit" v-model:value="limitedRowLimit" inputmode="numeric" :disabled="limitedSubmitting" @press-enter.prevent="submitLimitedRun" />
        </a-form-item>
      </a-form>
    </a-modal>

    <ApiSourceSyncModal
      :open="wizardOpen"
      :project-id="projectId"
      :targets="targets"
      :initial-action="wizardAction"
      :initial-policy-id="editingPolicyId"
      @update:open="onWizardVisibility"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import { formatTime, unwrap } from './v2Utils.js'
import ApiSourceSyncModal from '@/components/sync/ApiSourceSyncModal.vue'
import { apiBindingPresentation, apiDispatchTime, matchesApiSourcePolicy, policySourceBindings, sortApiSourceDispatches, sortApiSourcePolicies } from '@/utils/apiSourcePresentation.js'
import { DEFAULT_API_SOURCE_ROW_LIMIT, MAX_API_SOURCE_ROW_LIMIT, parseApiSourceRowLimit } from '@/utils/apiSourceRun.js'

const router = useRouter()
const projectStore = useProjectStore()
const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)
const canManage = computed(() => Boolean(projectId.value))

const loading = ref(false)
const error = ref('')
const activeTab = ref('policies')
const bindings = ref([])
const policies = ref([])
const dispatches = ref([])
const targets = ref([])
const dispatchesLoading = ref(false)
const wizardOpen = ref(false)
const wizardAction = ref('')
const editingPolicyId = ref(null)
const runningPolicyIds = ref(new Set())
const limitedPolicy = ref(null)
const limitedRowLimit = ref(String(DEFAULT_API_SOURCE_ROW_LIMIT))
const validRowLimit = computed(() => parseApiSourceRowLimit(limitedRowLimit.value))
const limitedSubmitting = computed(() => runningPolicyIds.value.has(limitedPolicy.value?.id))
const togglingId = ref(null)
const deletingId = ref(null)

const certifiedCount = computed(() => bindings.value.filter(binding => binding.capability_report?.incremental_certified).length)
const staleBindings = computed(() => bindings.value.filter(binding => binding.capability_report?.certification_stale_reason))
const enabledCount = computed(() => policies.value.filter(policy => policy.status === 'enabled').length)
const pausedCount = computed(() => policies.value.filter(policy => policy.status === 'paused').length)
const policySearch = ref('')
const visiblePolicies = computed(() => sortApiSourcePolicies(policies.value).filter(policy => matchesApiSourcePolicy(policy, bindings.value, policySearch.value)))
const sortedDispatches = computed(() => sortApiSourceDispatches(dispatches.value))
const latestDispatch = computed(() => sortApiSourceDispatches([
  ...dispatches.value, ...policies.value.map(policy => policy.latest_dispatch).filter(Boolean),
])[0] || null)
const sourcesOf = policy => policySourceBindings(policy, bindings.value)

async function load() {
  if (!projectId.value) return
  loading.value = true
  error.value = ''
  try {
    const [bindingsPayload, policiesPayload, dispatchesPayload, targetsPayload] = await Promise.all([
      api.application.listApiSourceBindings(projectId.value),
      api.application.listApiSourcePolicies(projectId.value),
      api.application.listApiSourceDispatches(projectId.value, 50),
      api.application.getTargets(projectId.value),
    ])
    bindings.value = unwrap(bindingsPayload)?.items || []
    policies.value = unwrap(policiesPayload)?.items || []
    dispatches.value = unwrap(dispatchesPayload)?.items || []
    const targetData = unwrap(targetsPayload)
    targets.value = Array.isArray(targetData?.items) ? targetData.items : (Array.isArray(targetData) ? targetData : [])
  } catch (err) {
    error.value = err?.message || 'API 源同步加载失败'
  } finally {
    loading.value = false
  }
}

function openCreate() {
  wizardAction.value = 'create'
  editingPolicyId.value = null
  wizardOpen.value = true
}

function openManage() {
  wizardAction.value = ''
  editingPolicyId.value = null
  wizardOpen.value = true
}

function openEdit(policy) {
  wizardAction.value = 'edit'
  editingPolicyId.value = policy.id
  wizardOpen.value = true
}

function onWizardVisibility(open) {
  wizardOpen.value = open
  if (!open) {
    wizardAction.value = ''
    editingPolicyId.value = null
    load()
  }
}

function openLimitedRun(policy) {
  limitedRowLimit.value = String(DEFAULT_API_SOURCE_ROW_LIMIT)
  limitedPolicy.value = policy
}

async function submitLimitedRun() {
  const policy = limitedPolicy.value
  const limit = validRowLimit.value
  if (!policy || limit == null || sourcesOf(policy).length !== 1) return
  if (await runNow(policy, limit)) limitedPolicy.value = null
}

async function runNow(policy, rowLimit) {
  if (!projectId.value || runningPolicyIds.value.has(policy.id)) return false
  runningPolicyIds.value.add(policy.id)
  try {
    const response = await api.application.runApiSourcePolicyNow(policy.id, projectId.value, rowLimit)
    const data = unwrap(response) || {}
    const limit = data.row_limit ?? rowLimit
    const taskLabel = limit == null ? '同步任务' : `限量同步任务（最多 ${limit} 行）`
    if (data.release_batch_id) message.success(`已生成${taskLabel}，批次 #${data.release_batch_id}`)
    else if (data.error_message) message.error(data.error_message)
    else message.success(limit == null ? '已发起 API 源派发' : `已发起${taskLabel}`)
    await load()
    return true
  } catch (err) {
    message.error(err?.message || (rowLimit == null ? 'API 源立即同步失败' : 'API 源限量同步失败'))
    return false
  } finally {
    runningPolicyIds.value.delete(policy.id)
  }
}

async function togglePolicy(policy) {
  if (!projectId.value) return
  togglingId.value = policy.id
  try {
    await api.application.updateApiSourcePolicy(policy.id, {
      project_id: projectId.value,
      enabled: policy.status === 'paused',
    })
    message.success(policy.status === 'paused' ? '策略已启用' : '策略已暂停')
    await load()
  } catch (err) {
    message.error(err?.message || '策略状态更新失败')
  } finally {
    togglingId.value = null
  }
}

async function deletePolicy(policy) {
  if (!projectId.value) return
  deletingId.value = policy.id
  try {
    await api.application.deleteApiSourcePolicy(policy.id, projectId.value, true)
    message.success('策略已删除')
    await load()
  } catch (err) {
    message.error(err?.message || '策略删除失败')
  } finally {
    deletingId.value = null
  }
}

function bindingLabel(binding) {
  return apiBindingPresentation(binding).label
}

function policyStatusLabel(status) {
  return { enabled: '已启用', paused: '已暂停', blocked: '已阻断' }[String(status || '')] || String(status || '-')
}

function dispatchLabel(status) {
  return { pending: '待派发', queued: '排队中', running: '同步中', completed: '已完成', failed: '失败', coalesced: '已合并' }[String(status || '')] || String(status || '-')
}

function dispatchTone(status) {
  const key = String(status || '')
  if (key === 'completed') return 'green'
  if (key === 'failed') return 'red'
  if (key === 'running' || key === 'queued') return 'blue'
  return 'default'
}

function scheduleText(policy) {
  const cron = String(policy.cron_expression || '').trim()
  if (!cron) return '只手动同步'
  const parts = cron.split(/\s+/)
  if (parts.length !== 5) return cron
  if (parts[0] === '0' && parts[1] === '*') return '每小时整点'
  if (parts[2] === '*' && parts[3] === '*' && parts[4] === '*') {
    return `每天 ${String(parts[1]).padStart(2, '0')}:${String(parts[0]).padStart(2, '0')}`
  }
  return cron
}

function targetNames(policy) {
  const ids = Array.isArray(policy.target_ids) ? policy.target_ids.map(Number) : []
  return targets.value.filter(item => ids.includes(Number(item.id))).map(item => item.name || item.target_key || item.id).join('、')
}

function goRuns() {
  router.push({ path: '/runs' }).catch(() => {})
}

onMounted(load)
</script>

<style scoped>
.api-source-page {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.api-source-page .v2-page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.api-source-page .v2-page-head > div {
  flex: 1 1 420px;
  min-width: 0;
}
.api-source-page .v2-page-head > .ant-space {
  flex: 0 0 auto;
  margin-left: auto;
}
.api-source-channel {
  margin: 0;
}
.api-source-channel :deep(.ant-alert-message) {
  font-size: 12px;
  line-height: 1.5;
}
.api-source-context-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 20px;
  padding: 10px 14px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
}
.api-context-item {
  display: inline-flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 3px 6px;
  min-width: 0;
  color: #64748b;
  font-size: 11.5px;
}
.api-context-item > span {
  color: #94a3b8;
}
.api-context-item > strong {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
}
.api-context-item > em {
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 1.45;
  overflow-wrap: anywhere;
}
.api-source-tabs :deep(.ant-tabs-nav) {
  margin-bottom: 10px;
}
.api-capability-collapse {
  border: 1px solid #e8ecf3;
  border-radius: 10px;
  background: #fff;
}
.api-binding-list {
  display: grid;
  gap: 6px;
}
.api-binding-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  padding: 7px 8px;
  border-radius: 7px;
  background: #f8fafc;
  font-size: 10.5px;
}
.api-binding-row strong {
  min-width: 0;
  color: #334155;
  font-size: 11px;
  overflow-wrap: anywhere;
}
.api-binding-change {
  color: #b45309;
  overflow-wrap: anywhere;
}
.api-policy-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 12px; }
.api-policy-toolbar .ant-input-affix-wrapper { max-width: 420px; }
.api-policy-sources { display: grid; gap: 6px; min-width: 0; font-size: 12px; }
.api-policy-source { display: grid; gap: 3px; padding: 7px 9px; border-radius: 7px; background: #f8fafc; overflow-wrap: anywhere; }
.api-policy-source strong { font-weight: 500; color: #334155; }
.api-policy-source details { color: #64748b; font-size: 11px; }
.api-policy-source summary { cursor: pointer; }
.api-policy-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 10px;
}
.api-policy-card,
.api-dispatch-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
  padding: 12px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
}
.api-policy-head,
.api-policy-head > div,
.api-dispatch-card header {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.api-policy-head {
  justify-content: space-between;
}
.api-policy-head strong,
.api-dispatch-card strong {
  min-width: 0;
  overflow: hidden;
  color: #111827;
  font-size: 12.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.api-policy-meta,
.api-dispatch-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  color: #64748b;
  font-size: 10.5px;
  line-height: 1.55;
}
.api-policy-dispatch {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 7px;
  color: #64748b;
  font-size: 10.5px;
}
.api-muted {
  color: #94a3b8;
}
.api-policy-error {
  flex: 1 1 100%;
  margin: 0;
  color: #be123c;
  font-size: 10.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.api-policy-actions {
  display: flex;
  justify-content: flex-end;
  gap: 2px;
  padding-top: 2px;
  border-top: 1px solid #f1f5f9;
}
.api-dispatch-card header {
  justify-content: space-between;
}
.api-dispatch-list {
  display: grid;
  gap: 8px;
}
.api-source-stale :deep(.ant-alert-action) {
  align-self: center;
}
@media (max-width: 760px) {
  .api-policy-grid {
    grid-template-columns: 1fr;
  }
  .api-policy-head {
    align-items: flex-start;
    flex-direction: column;
  }
  .api-policy-head > .ant-btn {
    align-self: flex-start;
  }
}
@media (max-width: 560px) {
  .api-context-item {
    width: 100%;
  }
}
</style>
