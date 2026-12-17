<template>
  <section class="sync-ws">
    <header class="sync-ws-head">
      <div class="sync-ws-title">
        <strong>同步工作区</strong>
        <span>AI 对话里发布的脚本、流程和运行结果会出现在这里</span>
      </div>
      <div class="sync-ws-head-actions">
        <a-tag v-if="pluginEnabled" color="success">执行器在线</a-tag>
        <a-tag v-else color="default">未启用</a-tag>
        <a-tag v-if="activeRunCount" color="processing">运行中 {{ activeRunCount }}</a-tag>
        <a-button size="small" :loading="loading" @click="load">刷新</a-button>
      </div>
    </header>

    <a-alert v-if="error" type="error" show-icon :message="error" class="sync-ws-alert">
      <template #action>
        <a-button type="link" size="small" @click="load">重试</a-button>
      </template>
    </a-alert>

    <div class="sync-ws-body">
      <aside class="sync-ws-tree">
        <section class="sync-ws-tree-group">
          <header>
            <span>脚本</span>
            <em>{{ scripts.length }}</em>
          </header>
          <button
            v-for="asset in scripts"
            :key="asset.id"
            type="button"
            :class="['sync-ws-tree-item', { active: selectedAsset?.id === asset.id && activeTab === 'code' }]"
            @click="selectAsset(asset)"
          >
            <span class="sync-ws-dot" :class="`is-${asset.status}`" />
            <span class="sync-ws-tree-label">{{ asset.name || '未命名脚本' }}</span>
          </button>
          <p v-if="!scripts.length" class="sync-ws-tree-empty">暂无脚本</p>
        </section>

        <section class="sync-ws-tree-group">
          <header>
            <span>流程</span>
            <em>{{ flows.length }}</em>
          </header>
          <button
            v-for="asset in flows"
            :key="asset.id"
            type="button"
            :class="['sync-ws-tree-item', { active: selectedFlow?.id === asset.id && activeTab === 'flow' }]"
            @click="selectFlow(asset)"
          >
            <span class="sync-ws-dot" :class="`is-${asset.status}`" />
            <span class="sync-ws-tree-label">{{ asset.name || '未命名流程' }}</span>
          </button>
          <p v-if="!flows.length" class="sync-ws-tree-empty">暂无流程</p>
        </section>

        <section class="sync-ws-tree-group">
          <header>
            <span>运行</span>
            <em>{{ tasks.length }}</em>
          </header>
          <button
            v-for="task in tasks.slice(0, 12)"
            :key="task.id"
            type="button"
            :class="['sync-ws-tree-item', { active: selectedRunId === task.id && activeTab === 'run' }]"
            @click="selectRun(task)"
          >
            <span class="sync-ws-dot" :class="`is-${task.status}`" />
            <span class="sync-ws-tree-label">{{ task.id.slice(0, 8) }} · {{ runStatusLabel(task.status) }}</span>
          </button>
          <p v-if="!tasks.length" class="sync-ws-tree-empty">暂无执行记录</p>
        </section>

        <section class="sync-ws-tree-group">
          <header><span>上下文</span><em>{{ targets.length }}</em></header>
          <div v-for="target in targets" :key="target.id" class="sync-ws-context-item">
            <strong>{{ target.name || target.target_key || target.id }}</strong>
            <span>{{ target.target_type }}</span>
          </div>
          <p v-if="!targets.length" class="sync-ws-tree-empty">暂无目标</p>
        </section>
      </aside>

      <main class="sync-ws-main">
        <nav class="sync-ws-tabs">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            :class="{ active: activeTab === tab.key }"
            @click="activeTab = tab.key"
          >
            {{ tab.label }}
          </button>
        </nav>

        <div v-if="!assets.length && !tasks.length" class="sync-ws-empty">
          <strong>还没有可查看的同步资产</strong>
          <span>在中间 AI 对话框描述要做的同步脚本或流程；发布后的版本会出现在左侧，运行结果会进入「运行」。</span>
          <a-space>
            <a-button type="primary" size="small" @click="askStart">让 AI 开始</a-button>
            <a-button size="small" @click="goSyncModule">打开数据同步模块</a-button>
          </a-space>
        </div>

        <template v-else>
          <section v-if="activeTab === 'code'" class="sync-ws-content">
            <template v-if="selectedAsset">
              <div class="sync-ws-content-head">
                <div>
                  <strong>{{ selectedAsset.name || selectedAsset.id }}</strong>
                  <span>{{ selectedAsset.id }} · {{ selectedAsset.status }}</span>
                </div>
                <a-space>
                  <a-button size="small" @click="askScript('explain')">AI 解释</a-button>
                  <a-button type="primary" ghost size="small" @click="askScript('edit')">AI 修改</a-button>
                  <a-button size="small" :loading="testLoading" @click="testScript">试运行</a-button>
                  <a-button size="small" @click="copySource">复制代码</a-button>
                  <a-button size="small" :loading="assetLoading" @click="loadAsset(selectedAsset.id)">重新读取</a-button>
                </a-space>
              </div>
              <div class="sync-ws-code-meta">
                <a-tag>{{ assetPayload?.language || '脚本' }}</a-tag>
                <span v-if="assetPayload?.timeout_seconds">超时 {{ assetPayload.timeout_seconds }}s</span>
                <span v-if="assetPayload?.checksum">校验和 {{ String(assetPayload.checksum).slice(0, 12) }}</span>
              </div>
              <pre class="sync-ws-code">{{ assetPayload?.source || '正在读取源码…' }}</pre>
            </template>
            <a-empty v-else description="从左侧选择一个脚本版本" />
          </section>

          <section v-else-if="activeTab === 'flow'" class="sync-ws-content">
            <template v-if="selectedFlow">
              <div class="sync-ws-content-head">
                <div>
                  <strong>{{ selectedFlow.name || selectedFlow.id }}</strong>
                  <span>{{ selectedFlow.id }} · {{ selectedFlow.status }}</span>
                </div>
                <a-space>
                  <a-button size="small" @click="askFlow('check')">AI 检查</a-button>
                  <a-button type="primary" ghost size="small" @click="askFlow('edit')">AI 调整</a-button>
                  <a-button size="small" :loading="assetLoading" @click="loadFlow(selectedFlow.id)">重新读取</a-button>
                </a-space>
              </div>
              <div v-if="flowNodes.length" class="sync-ws-flow-list">
                <article v-for="node in flowNodes" :key="node.id" class="sync-ws-flow-node">
                  <div>
                    <strong>{{ node.id }}</strong>
                    <a-tag>{{ node.kind || 'script' }}</a-tag>
                  </div>
                  <span v-if="node.script_id">脚本 {{ String(node.script_id).slice(0, 8) }}</span>
                  <span v-if="node.run_id">内置同步 {{ node.run_id }}</span>
                  <span v-if="node.depends_on?.length">依赖 {{ node.depends_on.join('、') }}</span>
                  <span v-if="node.condition">条件 {{ node.condition.source }} / {{ (node.condition.path || []).join('.') }}</span>
                </article>
              </div>
              <a-empty v-else description="流程还没有节点" />
            </template>
            <a-empty v-else description="从左侧选择一个流程版本" />
          </section>

          <section v-else-if="activeTab === 'run'" class="sync-ws-content">
            <template v-if="runDetail">
              <div class="sync-ws-content-head">
                <div>
                  <strong>{{ runDetail.id }}</strong>
                  <span>
                    {{ runStatusLabel(runDetail.status) }} ·
                    {{ runDetail.kind === 'build' ? '脚本发布' : (runDetail.result?.dry_run ? '连接校验' : '流程执行') }}
                  </span>
                </div>
                <a-space>
                  <a-button type="primary" ghost size="small" @click="askRun">AI 分析</a-button>
                  <a-button size="small" :loading="runLoading" @click="loadRun(runDetail.id)">刷新</a-button>
                </a-space>
              </div>
              <a-progress
                v-if="runDetail.kind !== 'build'"
                :percent="runProgressPercent"
                :status="runDetail.status === 'failed' ? 'exception' : (runDetail.status === 'completed' ? 'success' : 'active')"
                size="small"
                :format="percent => `${percent}%（${runStatusLabel(runDetail.status)}）`"
                class="sync-ws-progress"
              />
              <div v-if="runNodeEntries.length" class="sync-ws-run-summary">
                <span>{{ runNodeEntries.length }} 个节点</span>
                <span>完成 {{ runCompletedNodeCount }}</span>
                <span v-if="runFailedNodeCount">失败 {{ runFailedNodeCount }}</span>
              </div>
              <a-alert
                v-if="runDetail.error_message"
                type="error"
                show-icon
                :message="runDetail.error_message"
                class="sync-ws-alert"
              />
              <a-alert
                v-else-if="runDetail.result?.dry_run"
                type="success"
                show-icon
                :message="runDetail.result.message || '连接校验通过，未执行用户 SQL'"
                class="sync-ws-alert"
              />
              <div v-if="runNodeEntries.length" class="sync-ws-run-nodes">
                <article v-for="[nodeId, node] in runNodeEntries" :key="nodeId" class="sync-ws-run-node">
                  <header>
                    <strong>{{ nodeId }}</strong>
                    <a-tag :color="runStatusColor(node.status || (node.exit_code === 0 ? 'completed' : 'failed'))">
                      {{ runStatusLabel(node.status || (node.exit_code === 0 ? 'completed' : 'failed')) }}
                    </a-tag>
                  </header>
                  <a-alert v-if="node.error_message" type="error" show-icon :message="node.error_message" />
                  <pre v-if="node.log" class="sync-ws-log">{{ node.log }}</pre>
                </article>
              </div>
              <a-empty v-else-if="!runDetail.result?.dry_run" description="暂无节点日志" />
            </template>
            <a-empty v-else description="从左侧选择一次运行" />
          </section>

          <section v-else-if="activeTab === 'version'" class="sync-ws-content">
            <div class="sync-ws-content-head">
              <strong>版本</strong>
              <span>{{ assets.length }} 个脚本/流程版本</span>
            </div>
            <div class="sync-ws-version-list">
              <article v-for="asset in assets" :key="asset.id" class="sync-ws-version">
                <div>
                  <strong>{{ asset.name || asset.id }}</strong>
                  <span>{{ asset.kind === 'dag' ? '流程' : '脚本' }} · {{ asset.id.slice(0, 8) }}</span>
                </div>
                <a-tag :color="asset.status === 'ready' ? 'success' : (asset.status === 'failed' ? 'error' : 'default')">
                  {{ asset.status }}
                </a-tag>
              </article>
            </div>
          </section>

          <section v-else class="sync-ws-content">
            <div class="sync-ws-content-head">
              <div>
                <strong>定时计划</strong>
                <span>{{ schedules.filter(item => item.enabled).length }} 个启用计划 · 后台调度每 15 秒扫描一次</span>
              </div>
              <a-button type="primary" ghost size="small" @click="openScheduleModal">新建计划</a-button>
            </div>
            <div v-if="schedules.length" class="sync-ws-schedule-list">
              <article v-for="item in schedules" :key="item.id" class="sync-ws-schedule">
                <div class="sync-ws-schedule-main">
                  <div class="sync-ws-schedule-title">
                    <strong>{{ item.name || item.dag_name || item.id }}</strong>
                    <a-tag :color="item.enabled ? 'success' : 'default'">{{ item.enabled ? '启用' : '停用' }}</a-tag>
                  </div>
                  <span class="sync-ws-schedule-meta">
                    {{ item.dag_name || item.asset_id }} · 每 {{ formatInterval(item.interval_seconds) }} ·
                    下次 {{ formatScheduleTime(item.next_run_at) }}
                  </span>
                  <span v-if="item.last_error" class="sync-ws-schedule-error">上次错误：{{ item.last_error }}</span>
                  <span v-else-if="item.last_status" class="sync-ws-schedule-meta">
                    上次运行 {{ runStatusLabel(item.last_status) }} · {{ item.last_run_id?.slice(0, 8) }}
                  </span>
                </div>
                <div class="sync-ws-schedule-actions">
                  <a-switch
                    size="small"
                    :checked="item.enabled"
                    @change="checked => toggleSchedule(item, checked)"
                  />
                  <a-button size="small" :disabled="!item.enabled" @click="runScheduleNow(item)">立即运行</a-button>
                </div>
              </article>
            </div>
            <a-empty v-else description="还没有定时计划。选择流程后点击「新建计划」，后台会按间隔自动运行。" />
          </section>
        </template>
      </main>
    </div>

    <a-modal
      v-model:open="scheduleModalOpen"
      title="新建定时计划"
      ok-text="创建计划"
      cancel-text="取消"
      :confirm-loading="scheduleSaving"
      @ok="createSchedule"
    >
      <a-form layout="vertical" class="sync-ws-schedule-form">
        <a-form-item label="流程">
          <a-select v-model:value="scheduleForm.flow_id" placeholder="选择已发布流程">
            <a-select-option v-for="flow in flows" :key="flow.id" :value="flow.id">
              {{ flow.name || flow.id }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="计划名称">
          <a-input v-model:value="scheduleForm.name" placeholder="例如：每小时同步一次" maxlength="100" />
        </a-form-item>
        <a-form-item label="执行间隔（分钟）">
          <a-input-number v-model:value="scheduleForm.interval_minutes" :min="1" :max="43200" style="width: 100%" />
        </a-form-item>
      </a-form>
    </a-modal>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { useRouter } from 'vue-router'
import api from '@/api'
import { useAiRuntimeStore } from '@/stores/ai-runtime'

const props = defineProps({
  projectId: { type: Number, default: 0 },
  active: { type: Boolean, default: true },
})
const router = useRouter()
const aiStore = useAiRuntimeStore()

const loading = ref(false)
const error = ref('')
const overview = ref({})
const targets = ref([])
const assets = ref([])
const tasks = ref([])
const schedules = ref([])
const activeTab = ref('code')
const selectedAsset = ref(null)
const selectedFlow = ref(null)
const selectedRunId = ref('')
const runDetail = ref(null)
const assetLoading = ref(false)
const testLoading = ref(false)
const runLoading = ref(false)
const assetPayload = ref(null)
const scheduleModalOpen = ref(false)
const scheduleSaving = ref(false)
const scheduleForm = reactive({ flow_id: '', name: '', interval_minutes: 60 })
let refreshTimer = null

const pluginEnabled = computed(() => Boolean(overview.value?.plugin_enabled))
const scripts = computed(() => assets.value.filter(asset => asset.kind === 'script'))
const flows = computed(() => assets.value.filter(asset => asset.kind === 'dag'))
const tabs = [
  { key: 'code', label: '代码' },
  { key: 'flow', label: '流程' },
  { key: 'run', label: '运行' },
  { key: 'version', label: '版本' },
  { key: 'schedule', label: '计划' },
]
const flowNodes = computed(() => {
  const nodes = assetPayload.value?.nodes
  return Array.isArray(nodes) ? nodes : []
})
const runNodeEntries = computed(() => {
  const nodes = runDetail.value?.result?.nodes
  return nodes && typeof nodes === 'object' ? Object.entries(nodes) : []
})
const activeRunCount = computed(() => tasks.value.filter(task => ['queued', 'running'].includes(String(task.status || '').toLowerCase())).length)
const runCompletedNodeCount = computed(() => runNodeEntries.value.filter(([, node]) => {
  const status = String(node?.status || '').toLowerCase()
  return status === 'completed' || (!status && node?.exit_code === 0)
}).length)
const runFailedNodeCount = computed(() => runNodeEntries.value.filter(([, node]) => {
  const status = String(node?.status || '').toLowerCase()
  return status === 'failed' || (!status && typeof node?.exit_code === 'number' && node.exit_code !== 0)
}).length)
const runProgressPercent = computed(() => {
  const status = String(runDetail.value?.status || '').toLowerCase()
  if (status === 'completed' || runDetail.value?.result?.dry_run) return 100
  if (status === 'failed' || status === 'cancelled' || status === 'interrupted') return 100
  const total = runNodeEntries.value.length
  if (!total) return status === 'running' ? 5 : 0
  return Math.min(99, Math.round((runCompletedNodeCount.value / total) * 100))
})

function unwrap(res) {
  return res && typeof res === 'object' && Object.prototype.hasOwnProperty.call(res, 'data') ? res.data : res
}

function runStatusLabel(status) {
  return {
    pending: '等待中',
    queued: '排队中',
    running: '运行中',
    completed: '完成',
    failed: '失败',
    cancelled: '已取消',
    interrupted: '已中断',
    ready: '可用',
    building: '编译中',
  }[String(status || '').toLowerCase()] || status || '未知'
}

function runStatusColor(status) {
  return {
    completed: 'success',
    running: 'processing',
    failed: 'error',
    cancelled: 'default',
  }[String(status || '').toLowerCase()] || 'default'
}

async function load() {
  if (!props.projectId || !props.active) return
  loading.value = true
  error.value = ''
  try {
    const [overviewPayload, targetPayload, schedulePayload] = await Promise.all([
      api.syncDevelopment.overview(props.projectId).catch(() => null),
      api.syncDevelopment.listTargets(props.projectId).catch(() => null),
      api.syncDevelopment.listSchedules(props.projectId).catch(() => null),
    ])
    overview.value = unwrap(overviewPayload) || {}
    assets.value = Array.isArray(overview.value.assets) ? overview.value.assets : []
    tasks.value = Array.isArray(overview.value.tasks) ? overview.value.tasks : []
    const targetData = unwrap(targetPayload)
    targets.value = Array.isArray(targetData?.items) ? targetData.items : []
    const scheduleData = unwrap(schedulePayload)
    schedules.value = Array.isArray(scheduleData?.items) ? scheduleData.items : []
    if (!selectedAsset.value && scripts.value.length) await selectAsset(scripts.value[0])
    if (!selectedFlow.value && flows.value.length) selectedFlow.value = flows.value[0]
  } catch (err) {
    error.value = err?.message || '同步工作区加载失败'
  } finally {
    loading.value = false
  }
}

async function selectAsset(asset) {
  activeTab.value = 'code'
  selectedAsset.value = asset
  await loadAsset(asset.id)
}

function normalizeAssetPackage(payload) {
  const pkg = payload?.payload ?? payload
  if (pkg && typeof pkg === 'object' && pkg.manifest && typeof pkg.manifest === 'object') {
    return { ...pkg.manifest, artifacts: pkg.artifacts || {}, checksum: pkg.checksum || pkg.manifest.checksum }
  }
  return pkg || null
}

async function loadAsset(assetId) {
  assetLoading.value = true
  assetPayload.value = null
  try {
    const payload = unwrap(await api.syncDevelopment.asset(props.projectId, assetId))
    assetPayload.value = normalizeAssetPackage(payload)
  } catch (err) {
    message.error(err?.message || '脚本版本读取失败')
  } finally {
    assetLoading.value = false
  }
}

function selectFlow(asset) {
  activeTab.value = 'flow'
  selectedFlow.value = asset
  loadFlow(asset.id)
}

async function loadFlow(assetId) {
  assetLoading.value = true
  assetPayload.value = null
  try {
    const payload = unwrap(await api.syncDevelopment.asset(props.projectId, assetId))
    assetPayload.value = normalizeAssetPackage(payload)
  } catch (err) {
    message.error(err?.message || '流程版本读取失败')
  } finally {
    assetLoading.value = false
  }
}

function selectRun(task) {
  activeTab.value = 'run'
  selectedRunId.value = task.id
  loadRun(task.id)
}

async function loadRun(runId) {
  runLoading.value = true
  try {
    runDetail.value = unwrap(await api.syncDevelopment.readRun(props.projectId, runId))
  } catch (err) {
    message.error(err?.message || '运行详情读取失败')
  } finally {
    runLoading.value = false
  }
}

function formatInterval(seconds) {
  const total = Number(seconds || 0)
  if (total >= 86400 && total % 86400 === 0) return `${total / 86400} 天`
  if (total >= 3600 && total % 3600 === 0) return `${total / 3600} 小时`
  if (total >= 60 && total % 60 === 0) return `${total / 60} 分钟`
  return `${total} 秒`
}

function formatScheduleTime(value) {
  if (!value) return '未安排'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

function openScheduleModal() {
  scheduleForm.flow_id = selectedFlow.value?.id || flows.value[0]?.id || ''
  scheduleForm.name = selectedFlow.value ? `${selectedFlow.value.name || '流程'} 定时运行` : ''
  scheduleForm.interval_minutes = 60
  scheduleModalOpen.value = true
}

async function createSchedule() {
  if (!scheduleForm.flow_id) {
    message.warning('请先选择流程')
    return
  }
  const minutes = Number(scheduleForm.interval_minutes || 0)
  if (!Number.isFinite(minutes) || minutes < 1) {
    message.warning('执行间隔至少 1 分钟')
    return
  }
  scheduleSaving.value = true
  try {
    const created = unwrap(await api.syncDevelopment.scheduleFlow(props.projectId, scheduleForm.flow_id, {
      name: scheduleForm.name,
      interval_seconds: Math.round(minutes * 60),
    }))
    schedules.value = [created, ...schedules.value.filter(item => item.id !== created?.id)]
    scheduleModalOpen.value = false
    message.success('定时计划已创建，后台调度器会在到期后运行')
    await load()
  } catch (err) {
    message.error(err?.message || '创建定时计划失败')
  } finally {
    scheduleSaving.value = false
  }
}

async function toggleSchedule(schedule, enabled) {
  try {
    await api.syncDevelopment.setScheduleEnabled(props.projectId, schedule.id, Boolean(enabled))
    message.success(enabled ? '计划已启用' : '计划已停用')
    await load()
  } catch (err) {
    message.error(err?.message || '更新计划状态失败')
  }
}

async function runScheduleNow(schedule) {
  try {
    const created = unwrap(await api.syncDevelopment.runScheduleNow(props.projectId, schedule.id))
    if (!created?.id) throw new Error('调度运行创建失败')
    selectedRunId.value = created.id
    activeTab.value = 'run'
    await loadRun(created.id)
    message.success('已按计划立即运行')
  } catch (err) {
    message.error(err?.message || '立即运行失败')
  }
}

function prefillForAi(text, workspace = {}) {
  aiStore.prefillWorkbenchInput(text, {
    // 不要用 `source`：发布脚本等工具也有 source 参数，上下文合并会把它当源码。
    origin: 'sync_workspace',
    module: 'data_sync',
    sync_workspace: workspace,
  })
  message.success('已在 AI 对话框填入请求，请继续补充后发送')
}

function askScript(mode) {
  const asset = selectedAsset.value
  if (!asset) return
  const workspace = {
    kind: 'script',
    asset_id: asset.id,
    name: asset.name,
    status: asset.status,
    language: assetPayload.value?.language,
    target_ids: assetPayload.value?.target_ids || [],
  }
  const text = mode === 'explain'
    ? `请解释同步脚本「${asset.name || asset.id}」（版本 ${asset.id}）的作用、输入输出和风险点。`
    : `请基于同步脚本「${asset.name || asset.id}」（版本 ${asset.id}）修改：`
  prefillForAi(text, workspace)
}

function askFlow(mode) {
  const asset = selectedFlow.value
  if (!asset) return
  const workspace = {
    kind: 'flow',
    asset_id: asset.id,
    name: asset.name,
    status: asset.status,
    node_ids: flowNodes.value.map(node => node.id),
  }
  const text = mode === 'check'
    ? `请检查同步流程「${asset.name || asset.id}」（版本 ${asset.id}）的节点、依赖和失败风险，并给出优化建议。`
    : `请调整同步流程「${asset.name || asset.id}」（版本 ${asset.id}）：`
  prefillForAi(text, workspace)
}

function askRun() {
  const run = runDetail.value
  if (!run) return
  prefillForAi(
    `请分析同步运行 ${run.id}（状态：${runStatusLabel(run.status)}）：哪些节点失败或可优化？给出恢复/修复建议。`,
    { kind: 'run', run_id: run.id, status: run.status, dry_run: Boolean(run.result?.dry_run) },
  )
}

function askStart() {
  prefillForAi(
    '我想在数据同步里做一个自定义流程。请先读取当前项目的同步开发上下文，再问我目标系统、转换要求和运行方式。',
    { kind: 'start', project_id: props.projectId },
  )
}

async function testScript() {
  const asset = selectedAsset.value
  if (!asset) return
  testLoading.value = true
  try {
    const created = unwrap(await api.syncDevelopment.testRunScript(props.projectId, asset.id, { inputs: {} }))
    if (!created?.id) throw new Error('试运行任务创建失败')
    selectedRunId.value = created.id
    activeTab.value = 'run'
    await loadRun(created.id)
    message.success('脚本试运行已提交，执行器正在执行')
  } catch (err) {
    message.error(err?.message || '脚本试运行失败')
  } finally {
    testLoading.value = false
  }
}

async function copySource() {
  const source = assetPayload.value?.source
  if (!source) return
  try {
    await navigator.clipboard.writeText(source)
    message.success('源码已复制')
  } catch {
    message.error('复制失败，请手动选择源码')
  }
}

function goSyncModule() {
  router.push(`/project/${props.projectId}/plugins/project-data-sync`).catch(() => {})
}

function startRefresh() {
  stopRefresh()
  refreshTimer = window.setInterval(() => {
    if (!props.active) return
    if (!loading.value) load()
    if (activeTab.value === 'run' && selectedRunId.value) loadRun(selectedRunId.value)
  }, 8000)
}

function stopRefresh() {
  if (refreshTimer) {
    window.clearInterval(refreshTimer)
    refreshTimer = null
  }
}

watch(() => [props.active, props.projectId], ([active]) => {
  if (active) {
    load()
    startRefresh()
  } else {
    stopRefresh()
  }
}, { immediate: true })

onBeforeUnmount(stopRefresh)
</script>

<style scoped>
.sync-ws {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: #f8fafc;
}
.sync-ws-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  background: #fff;
  border-bottom: 1px solid #e8ecf3;
}
.sync-ws-title {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.sync-ws-title strong {
  color: #111827;
  font-size: 14px;
}
.sync-ws-title span {
  color: #94a3b8;
  font-size: 12px;
}
.sync-ws-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
}
.sync-ws-alert {
  margin: 10px 14px 0;
}
.sync-ws-body {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
}
.sync-ws-tree {
  width: 210px;
  flex: 0 0 210px;
  overflow-y: auto;
  padding: 12px 10px;
  border-right: 1px solid #eef2f7;
  background: #fff;
}
.sync-ws-tree-group {
  margin-bottom: 14px;
}
.sync-ws-tree-group header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 6px 6px;
  color: #64748b;
  font-size: 11px;
}
.sync-ws-tree-group header em {
  font-style: normal;
  color: #94a3b8;
}
.sync-ws-tree-item {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 6px 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #334155;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.sync-ws-tree-item:hover {
  background: #f1f5f9;
}
.sync-ws-tree-item.active {
  background: #eef2ff;
  color: #4338ca;
}
.sync-ws-tree-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sync-ws-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: #cbd5e1;
  flex: 0 0 auto;
}
.sync-ws-dot.is-ready,
.sync-ws-dot.is-completed {
  background: #22c55e;
}
.sync-ws-dot.is-failed {
  background: #ef4444;
}
.sync-ws-dot.is-building,
.sync-ws-dot.is-running {
  background: #f59e0b;
}
.sync-ws-tree-empty {
  margin: 0;
  padding: 2px 8px 6px;
  color: #cbd5e1;
  font-size: 11px;
}
.sync-ws-context-item {
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 4px 8px;
}
.sync-ws-context-item strong {
  color: #475569;
  font-size: 11.5px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sync-ws-context-item span {
  color: #94a3b8;
  font-size: 10.5px;
}
.sync-ws-main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: #f8fafc;
}
.sync-ws-tabs {
  display: flex;
  gap: 2px;
  padding: 8px 14px 0;
  border-bottom: 1px solid #eef2f7;
  background: #fff;
}
.sync-ws-tabs button {
  height: 30px;
  padding: 0 12px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  cursor: pointer;
}
.sync-ws-tabs button.active {
  border-bottom-color: #4f46e5;
  color: #4338ca;
  font-weight: 600;
}
.sync-ws-content {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: 14px 16px;
}
.sync-ws-empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  margin: 18px;
  padding: 24px;
  border: 1px dashed #cbd5e1;
  border-radius: 12px;
  background: #fff;
}
.sync-ws-empty strong {
  color: #111827;
  font-size: 14px;
}
.sync-ws-empty span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.7;
}
.sync-ws-content-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.sync-ws-content-head div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.sync-ws-content-head strong {
  color: #111827;
  font-size: 13px;
}
.sync-ws-content-head span {
  color: #94a3b8;
  font-size: 11px;
}
.sync-ws-code-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  color: #64748b;
  font-size: 11px;
  flex-wrap: wrap;
}
.sync-ws-code {
  margin: 0;
  padding: 14px;
  border-radius: 10px;
  background: #0f172a;
  color: #d1fae5;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.sync-ws-flow-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sync-ws-flow-node {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.sync-ws-flow-node div {
  display: flex;
  align-items: center;
  gap: 8px;
}
.sync-ws-flow-node strong {
  font-size: 12px;
  color: #111827;
}
.sync-ws-flow-node span {
  color: #64748b;
  font-size: 11px;
}
.sync-ws-progress {
  margin: 0 0 8px;
}
.sync-ws-run-summary {
  display: flex;
  gap: 12px;
  margin-bottom: 8px;
  color: #64748b;
  font-size: 11px;
}
.sync-ws-run-nodes {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.sync-ws-run-node {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  overflow: hidden;
  background: #fff;
}
.sync-ws-run-node header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  background: #f8fafc;
  border-bottom: 1px solid #eef2f7;
}
.sync-ws-run-node header strong {
  font-size: 12px;
  color: #111827;
}
.sync-ws-log {
  margin: 0;
  padding: 10px 12px;
  max-height: 200px;
  overflow: auto;
  background: #0f172a;
  color: #d1fae5;
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.sync-ws-schedule-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sync-ws-schedule {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.sync-ws-schedule-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.sync-ws-schedule-title {
  display: flex;
  align-items: center;
  gap: 8px;
}
.sync-ws-schedule-title strong {
  color: #111827;
  font-size: 12px;
}
.sync-ws-schedule-meta {
  color: #64748b;
  font-size: 11px;
}
.sync-ws-schedule-error {
  color: #dc2626;
  font-size: 11px;
  word-break: break-all;
}
.sync-ws-schedule-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
}
.sync-ws-version-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sync-ws-version {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.sync-ws-version div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.sync-ws-version strong {
  font-size: 12px;
  color: #111827;
}
.sync-ws-version span {
  font-size: 11px;
  color: #94a3b8;
}
@media (max-width: 900px) {
  .sync-ws-tree {
    width: 170px;
    flex-basis: 170px;
  }
}
</style>
