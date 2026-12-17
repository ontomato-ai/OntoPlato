<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { SettingOutlined } from '@ant-design/icons-vue'
import { get, post, put, del } from '@/utils/request'
import { aiRuntime } from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import {
  defaultLlmTimeoutSeconds,
  hasEffectiveLlmTimeoutOverride,
  normalizeLlmRuntimeConfig,
  resolveEffectiveLlmTimeout,
} from '@/utils/llmRuntimeConfig.js'
import { resolveEndpointLabel } from '@/utils/llmModelCandidates.js'
import { t } from '@/i18n'
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'

const loading = ref(false)
const saving = ref(false)
const configs = ref([])
const endpointTemplates = ref([])

/**
 * 场景卡元数据（2026-10-08 用户第四次反馈：**只留事实，不写教程**）。
 *
 * 三类都能配多条模型、每类至多一条生效（后端 `uq_llm_configs_active_scene` 保证），
 * 差异不在"能不能多配"，而在**谁来选、怎么切**。但"怎么操作"属于教程，用户已明确要求删掉
 * （"这样子的话很冗余，完全没有必要，但凡看得懂字的都知道怎么做，因为下面已经明确列出了一些功能了"）：
 * 原来的 `hint` / `singleHint` / `candidateHint` 三个字段及其渲染、CSS 已整体删除。
 *
 * 卡片现在只表达**事实**：场景名 + 状态标签（`生效中`/`未启用`/`未配置`）+ `effectiveNote`
 * （说明"哪条在生效"）+ 当前模型标识 + 候选分组标题（带数量）+ 每行的主操作。
 */
const modelSceneCards = [
  {
    id: 'default',
    title: t('通用大模型'),
    addLabel: t('＋ 添加通用模型'),
    effectiveNote: t('当前生效（平台默认）'),
  },
  {
    id: 'lightweight',
    title: t('轻量模型'),
    addLabel: t('＋ 添加轻量模型'),
    effectiveNote: t('当前生效'),
  },
  {
    id: 'embedding',
    title: t('向量嵌入模型'),
    effectiveNote: t('当前生效'),
  }
]

// 添加/编辑弹窗
const modalVisible = ref(false)
const isEditing = ref(false)
const editingId = ref(null)
// 编辑时这条模型原本挂的供应商 id（null = 存量记录没有供应商）：决定模型弹框里要不要给「不使用供应商」回退项
const editingProviderId = ref(null)
const formRef = ref(null)
const activeSceneId = ref('default')
const testResultVisible = ref(false)
const testLoading = ref(false)
const testResult = ref(null)
const editingHasApiKey = ref(false)
const editingApiKeyMasked = ref('')

const runtimePolicyModalOpen = ref(false)
const runtimePolicyLoading = ref(false)
const runtimePolicySaving = ref(false)
const runtimePolicySource = ref('environment')
const runtimePolicyUpdatedAt = ref(null)
const runtimePolicyAdvancedOpen = ref([])
const runtimePolicy = reactive({
  // 单次模型请求超时（2026-10-08）：null = 不覆盖，按场景默认 300/60/30。
  model_request_timeout_seconds: null,
  model_first_token_timeout_seconds: 300,
  model_idle_timeout_seconds: 180,
  tool_idle_timeout_seconds: 300,
  queue_timeout_seconds: 1800,
  run_timeout_seconds: 3600,
  model_max_retries: 3,
  model_retry_backoff_base_seconds: 2,
  model_retry_backoff_max_seconds: 30,
})
const runtimePolicyDefaults = reactive({ ...runtimePolicy })
const runtimePolicyDraft = reactive({ ...runtimePolicy })
// 未覆盖时的场景默认（后端 `llm_service.SCENE_TIMEOUT_SECONDS`），仅用于展示。
const requestTimeoutSceneDefaults = reactive({ default: 300, lightweight: 60, embedding: 30 })

const formState = reactive({
  name: '',
  scene: 'default',
  base_url: '',
  model_name: '',
  api_key: '',
  // 供应商选择：已有供应商的 id / null（存量记录沿用自己端点，或当前一个供应商都没有）
  connectionChoice: null,
  priority: 0,
  is_active: false,
  config: {
    context_window_k: 128,
    max_input_tokens: null,
    max_tokens: 16384,
    temperature: 0.7,
    // 不预设超时：默认跟随 AI 运行策略（覆盖才写 timeout_seconds）。
    timeout_seconds: undefined,
    reasoning_effort: 'none',
    compatibility_profile: 'auto'
  }
})

// 模型供应商（API 端点 + 密钥，2026-10-08 从模型配置拆出；代码标识沿用 provider/connection*）
const providers = ref([])

/** 用户 2026-09-30：**拉取供应商支持的模型列表**（类似 DSH）：填好供应商后点一下就拉回来，选中即填模型名。 */
const fetchedModels = ref([])
const fetchingModels = ref(false)
const fetchedModelsError = ref('')
async function fetchProviderModels() {
  fetchingModels.value = true
  fetchedModelsError.value = ''
  try {
    const providerId = Number(formState.connectionChoice || 0) || null
    // 用户 2026-09-30：**必须先选供应商** —— 否则不知道去哪个端点拉（后端会回 400「缺少 API 端点」）。
    if (!providerId) {
      fetchedModels.value = []
      fetchedModelsError.value = t('请先在上面选择模型供应商，再拉取模型列表')
      return
    }
    // 用户 2026-09-30：本文件没有 import api 对象，改用文件自身的请求封装 post
    // （此前用 api.* 抛 ReferenceError，被 catch 吞成「拉取失败」）。
    // 用户 2026-09-30：改用**多口径**接口（兼容国产化私有化部署：/v1/models、/models、网关子路径等）
    const res = await post('/v1/llm-providers/models-v2', { provider_id: providerId }, { silentError: true })
    const data = res?.data ?? res ?? {}
    fetchedModels.value = Array.isArray(data.models) ? data.models : []
    if (!fetchedModels.value.length) fetchedModelsError.value = data.error || t('该供应商未返回模型列表，请手动填写模型名')
  } catch (e) {
    fetchedModels.value = []
    fetchedModelsError.value = t('拉取失败，请手动填写模型名')
  } finally {
    fetchingModels.value = false
  }
}
/**
 * 用户 2026-09-30：**按场景过滤拉回来的模型** ——
 * 向量/嵌入类模型不该出现在「通用大模型 / 轻量模型」的候选里，反之亦然（避免在对话模型里混进 text-embedding-*）。
 * 判据用模型名里的族名关键字；两端都不命中时按"非嵌入"处理（对话模型占多数）。
 */
const EMBEDDING_MODEL_RE = /embed|bge|m3e|gte|voyage|jina|rerank/i
const filteredFetchedModels = computed(() => (fetchedModels.value || []).filter((item) => {
  const isEmbedding = EMBEDDING_MODEL_RE.test(String(item?.id || ''))
  return formState.scene === 'embedding' ? isEmbedding : !isEmbedding
}))

/** 选中某个拉回来的模型：填进模型名，并立即套用该模型的上下文等默认值（能自动配就自动配）。 */
function pickFetchedModel(id) {
  // 用户 2026-09-30：若后端给了上下文提示（含国产模型族内置表），直接按它填；否则沿用按名字推断的默认值。
  const hit = (filteredFetchedModels.value || []).find(item => item.id === id)
  formState.model_name = id
  applyModelCapabilityDefaults()
  if (hit && Number(hit.context_k || 0) > 0) {
    formState.config.context_window_k = Number(hit.context_k)
  }
}

/** 用户 2026-09-30：**批量添加** —— 拉回来的模型支持多选，一次建多条配置（每条模型各自一条）。 */
const selectedModels = ref([])
const batchSaving = ref(false)
function toggleModelSelection(id) {
  const list = selectedModels.value.slice()
  const idx = list.indexOf(id)
  if (idx >= 0) list.splice(idx, 1)
  else list.push(id)
  selectedModels.value = list
  // 用户 2026-10-13：「点了模型列表里的名称，输入框没自动填充」——点选既用于多选批量添加，
  // 也要把该模型名填进「模型标识」（单选一条可直接保存，不必非走批量添加这条唯一路径）。
  // 取消选中不清空已填内容：用户可能就是要保存刚才那条。
  if (idx < 0) {
    formState.model_name = id
    applyModelCapabilityDefaults()
  }
}
async function batchAddModels() {
  if (!ensureCanManage()) return
  const ids = selectedModels.value.slice()
  if (!ids.length) { message.warning(t('请先勾选要添加的模型')); return }
  const providerId = resolveProviderId()
  if (providerId === null) { message.warning(t('请先选择模型供应商')); return }
  const scene = activeSceneId.value || formState.scene
  batchSaving.value = true
  let okCount = 0
  try {
    for (const id of ids) {
      const hit = (filteredFetchedModels.value || []).find(x => x.id === id) || {}
      const runtimeConfig = normalizeLlmRuntimeConfig(
        { ...formState.config, context_window_k: Number(hit.context_k || formState.config.context_window_k || 128) },
        scene,
      )
      if (scene === 'embedding') {
        delete runtimeConfig.context_window_k
        delete runtimeConfig.max_input_tokens
        delete runtimeConfig.max_tokens
        delete runtimeConfig.temperature
        delete runtimeConfig.reasoning_effort
      } else if (!runtimeConfig.max_input_tokens) { delete runtimeConfig.max_input_tokens }
      if (!useTimeoutOverride.value) delete runtimeConfig.timeout_seconds
      await post('/v1/llm-configs', { name: id, scene, model_name: id, priority: 0, is_active: false, config: runtimeConfig, provider_id: providerId }, { silentError: true })
      okCount += 1
    }
    message.success(t('已批量添加 {0} 条模型', [okCount]))
    selectedModels.value = []
    modalVisible.value = false
    await Promise.all([fetchConfigs(), fetchProviders()])
  } catch (e) {
    message.error(e?.message || t('批量添加失败'))
  } finally {
    batchSaving.value = false
  }
}

/** 用户 2026-09-30：页面**拆成两个 TAB**（大模型配置 / 模型供应商）—— 两件事挤在一页很奇怪。
 *  追加（同日）：TAB 上要**显示数量** —— 大模型配置 = 已配模型条数、模型供应商 = 供应商条数；
 *  用共享分段组件自带的 `count`（`.segmented-tabs__count`），不另写样式。 */
const activeTab = ref('config')
const llmTabOptions = computed(() => [
  { key: 'config', label: t('大模型配置'), count: managedConfigs.value.length },
  { key: 'providers', label: t('模型供应商'), count: providers.value.length },
])
// 各档案"被选择"的统计（服务端事实：会话绑定 + 用户个人默认），仅通用场景卡展示
const selectionUsage = ref(null)
// 能否管理模型配置（后端 `GET /v1/llm-providers` 的 `data.can_manage`）。
// 普通用户只有读权限：写端点全部是 `system.user.manage`，页面据此降级为只读，
// 不让用户白点一次再吃 403。默认 true：读取失败时不能把管理员误降级成只读。
const canManage = ref(true)
/**
 * 「不使用供应商（沿用这条模型自己的端点）」只在**编辑一条原本就没有供应商的存量模型**时出现。
 *
 * 新建时不给这个回退项：端点与密钥的唯一来源是供应商，模型弹框不再兼职新建供应商
 * （用户 2026-10-08：下拉框里点"新建连接"很奇怪；改为下方「去新增供应商」链接打开供应商弹框）。
 */
const showNoConnectionOption = computed(() => isEditing.value && editingProviderId.value === null)
const selectedProvider = computed(() => (
  typeof formState.connectionChoice === 'number'
    ? providers.value.find(item => item.id === formState.connectionChoice) || null
    : null
))
const connectionOptions = computed(() => {
  const options = providers.value.map(item => ({
    value: item.id,
    // 普通用户的供应商载荷里**没有**完整 base_url，只有 endpoint_host；端点只给主机名，不铺完整 URL
    label: t('{0}（{1} {2}{3}）', [item.name, t('端点'), resolveEndpointLabel(item) || '—', item.has_api_key ? t(' · 已配密钥') : t(' · 未配置密钥')])
  }))
  if (showNoConnectionOption.value) {
    options.push({ value: null, label: t('不使用供应商（沿用这条模型自己的端点）') })
  }
  return options
})

// ── 供应商弹框（新增/编辑共用一个）──────────────────────────────────────────
// 字段：连接名称（字段名保持不变；新建时默认取端点主机名）/ API 端点（必填）/ API Key（编辑时留空 = 不修改）。
const connectionModalVisible = ref(false)
const connectionSaving = ref(false)
const connectionFormRef = ref(null)
const editingConnectionId = ref(null)
// 从模型弹框的「去新增供应商」进来：建好后把新供应商自动选中到模型表单上
const connectionSelectAfterCreate = ref(false)
// 用户手动改过供应商名后不再用端点主机名自动覆盖
const connectionNameTouched = ref(false)
// 编辑中的供应商是否已保存过密钥 + 它的掩码（placeholder 显示"已保存 sk-****，留空则不修改"）
const connectionHasApiKey = ref(false)
const connectionApiKeyMasked = ref('')
const connectionForm = reactive({ name: '', base_url: '', api_key: '' })
const connectionRules = {
  name: [{ required: true, message: t('请输入连接名称') }],
  base_url: [{ required: true, message: t('请输入 API 端点') }]
}

// 新增供应商时连接名默认跟随端点主机名（改过就不覆盖），省得每建一条都要想名字
watch(() => connectionForm.base_url, (value) => {
  if (editingConnectionId.value !== null || connectionNameTouched.value) return
  connectionForm.name = String(value || '').trim() ? defaultProviderName(value) : ''
})

const rules = {
  base_url: [{ required: true, message: t('请输入 API 端点') }],
  model_name: [{ required: true, message: t('请输入模型名称') }]
}

// 模型请求超时是否**显式覆盖**（2026-10-08 解耦）：默认关闭 = 跟随「AI 运行策略」
// （策略里的模型请求超时 → 场景默认 300/60/30），只有确有必要才为某个模型单独指定。
const useTimeoutOverride = ref(false)

const managedSceneIds = modelSceneCards.map(scene => scene.id)

const managedConfigs = computed(() => {
  return configs.value.filter(config => managedSceneIds.includes(config.scene))
})

// 概览卡已按用户要求删除（2026-10-08）：原来的"已配置 N 条"统计随 `.config-summary` 一起去掉，
// 生效状态改由每张卡片自己的 `生效中` 标签表达。
const cardItems = computed(() => {
  return modelSceneCards.map(scene => ({
    ...scene,
    config: getSceneConfig(scene.id),
    // 候选池：同场景除生效那条之外的其它档案（2026-10-08 起允许一个场景多条）。
    candidates: sceneCandidates(scene.id),
      // 用户 2026-09-30：**卡片内列表要显示"已添加的全部模型"**（哪怕只有一条）——
      // 生效那条排最前并在行内标注"启用中"，其余给"设为默认"。
      allModels: [
        ...(getSceneConfig(scene.id) ? [getSceneConfig(scene.id)] : []),
        ...sceneCandidates(scene.id),
      ],
    // 通用场景才有"被多少会话/用户选择"的事实统计（见 selectionUsage）
    usage: scene.id === 'default' ? selectionUsage.value : null,
  }))
})

/** 某条档案被选择的事实统计文案（没有数据就不显示，不编数字）。 */
function selectionUsageLabel(configId) {
  const usage = selectionUsage.value
  if (!usage || !configId) return ''
  const bound = Number(usage.conversation_bindings?.[String(configId)] || 0)
  const personal = Number(usage.user_defaults?.[String(configId)] || 0)
  if (!bound && !personal) return t('暂无会话或用户单独选它')
  const parts = []
  if (bound) parts.push(t('{0} 个会话在用', [bound]))
  if (personal) parts.push(t('{0} 人设为个人默认', [personal]))
  return parts.join(' · ')
}

const isCustomAutoEndpoint = computed(() => {
  if (formState.scene === 'embedding' || formState.config.compatibility_profile !== 'auto') {
    return false
  }
  try {
    const hostname = new URL(formState.base_url).hostname.toLowerCase()
    return Boolean(hostname) && !['api.deepseek.com', 'api.openai.com'].includes(hostname)
  } catch {
    return false
  }
})

const capacityGuidance = computed(() => {
  if (formState.scene === 'lightweight') {
    return { recommendedK: 32, minimumK: 32, label: t('轻量模型') }
  }
  return { recommendedK: 128, minimumK: 64, label: t('通用大模型') }
})

const capacitySummary = computed(() => {
  const contextWindowTokens = Math.max(0, Number(formState.config.context_window_k || 0) * 1000)
  const maxOutputTokens = Math.max(0, Number(formState.config.max_tokens || 0))
  const configuredMaxInput = Number(formState.config.max_input_tokens || 0)
  const reservedTokens = Math.min(
    Math.max(0, contextWindowTokens - 1),
    Math.max(maxOutputTokens, Math.floor(contextWindowTokens * 0.15))
  )
  const windowInputLimit = Math.max(0, contextWindowTokens - reservedTokens)
  const effectiveInputLimit = configuredMaxInput > 0
    ? Math.min(windowInputLimit, configuredMaxInput)
    : windowInputLimit
  return {
    contextWindowTokens,
    maxOutputTokens,
    configuredMaxInput,
    reservedTokens,
    windowInputLimit,
    effectiveInputLimit
  }
})

const capacityAssessment = computed(() => {
  const guidance = capacityGuidance.value
  const summary = capacitySummary.value
  const contextK = Number(formState.config.context_window_k || 0)
  if (summary.maxOutputTokens >= summary.contextWindowTokens) {
    return {
      level: 'error',
      title: t('容量配置无效'),
      description: t('最大输出必须小于总上下文窗口，否则没有空间容纳输入。')
    }
  }
  if (contextK < guidance.minimumK) {
    return {
      level: 'error',
      title: t('不建议用于{0}', [guidance.label]),
      description: t('本场景建议至少 {0}K；低于 {1}K 时，系统提示、工具定义、业务数据和历史消息很容易共同超过模型容量。', [guidance.recommendedK, guidance.minimumK])
    }
  }
  if (formState.scene === 'default' && summary.effectiveInputLimit < 16_000) {
    return {
      level: 'error',
      title: t('有效输入上限过小'),
      description: t('通用 Agent 的基础首轮请求当前约 13.7K tokens，尚未包含业务数据与历史消息；建议提高网关最大输入或改用更大上下文模型。')
    }
  }
  if (contextK < guidance.recommendedK || (
    summary.configuredMaxInput > 0
    && summary.configuredMaxInput < summary.windowInputLimit
  )) {
    return {
      level: 'warning',
      title: t('可以保存，但容量余量有限'),
      description: t('本场景推荐 {0}K 及以上。系统会按当前有效输入上限降载或在请求发出前阻断超限调用。', [guidance.recommendedK])
    }
  }
  return {
    level: 'success',
    title: t('容量满足推荐值'),
    description: t('本场景推荐 {0}K 及以上；运行时将始终采用下方计算出的有效输入上限。', [guidance.recommendedK])
  }
})

const runtimePolicySummary = computed(() => [
  t('首段等待 {0}', [formatSeconds(runtimePolicy.model_first_token_timeout_seconds)]),
  t('连续无输出 {0}', [formatSeconds(runtimePolicy.model_idle_timeout_seconds)]),
  t('整轮 {0}', [formatSeconds(runtimePolicy.run_timeout_seconds)]),
].join(' · '))

const runtimePolicyRunTimeoutValidationMessage = computed(() => {
  const value = Number(runtimePolicyDraft.run_timeout_seconds)
  if (!Number.isInteger(value) || value < 60 || value > 86400) {
    return t('整轮任务最长运行时间必须在 60 到 86400 秒之间')
  }
  const longestStage = Math.max(
    runtimePolicyDraft.model_first_token_timeout_seconds,
    runtimePolicyDraft.model_idle_timeout_seconds,
    runtimePolicyDraft.tool_idle_timeout_seconds,
  )
  return value < longestStage
    ? t('整轮任务最长运行时间不能小于任一阶段超时')
    : ''
})

const runtimePolicyValidationMessage = computed(() => {
  // 模型请求超时是可选覆盖：留空（null/''）合法；填了才校验范围与"≥ 首段等待"。
  const requestTimeoutRaw = runtimePolicyDraft.model_request_timeout_seconds
  if (requestTimeoutRaw !== null && requestTimeoutRaw !== undefined && requestTimeoutRaw !== '') {
    const value = Number(requestTimeoutRaw)
    if (!Number.isInteger(value) || value < 30 || value > 3600) {
      return t('模型请求超时必须在 30 到 3600 秒之间')
    }
    if (value < Number(runtimePolicyDraft.model_first_token_timeout_seconds)) {
      return t('模型请求超时不能小于首段有效响应等待，否则请求会先被 HTTP 超时打断')
    }
  }
  const ranges = {
    model_first_token_timeout_seconds: [30, 86400, t('首段有效响应等待')],
    model_idle_timeout_seconds: [15, 86400, t('连续无输出')],
    tool_idle_timeout_seconds: [30, 86400, t('工具无进展超时')],
    queue_timeout_seconds: [30, 86400, t('最大排队等待时间')],
    model_max_retries: [0, 10, t('模型请求最大重试次数')],
    model_retry_backoff_base_seconds: [0, 60, t('重试退避基础间隔')],
    model_retry_backoff_max_seconds: [0, 300, t('重试退避最大间隔')],
  }
  for (const [key, [minimum, maximum, label]] of Object.entries(ranges)) {
    const value = Number(runtimePolicyDraft[key])
    if (!Number.isInteger(value) || value < minimum || value > maximum) {
      return t('{0}必须在 {1} 到 {2}{3}之间', [label, minimum, maximum, key.endsWith('_seconds') ? t(' 秒') : t(' 次')])
    }
  }
  return runtimePolicyRunTimeoutValidationMessage.value
})

function formatTokenCount(value) {
  const numeric = Math.max(0, Number(value || 0))
  return numeric.toLocaleString('zh-CN')
}

function getSceneName(scene) {
  const fixedScene = modelSceneCards.find(s => s.id === scene)
  if (fixedScene) return fixedScene.title
  return scene
}

function getSceneConfig(scene) {
  return configs.value
    .filter(config => config.scene === scene)
    .sort((a, b) => {
      if (a.is_active !== b.is_active) return a.is_active ? -1 : 1
      return (a.priority || 0) - (b.priority || 0)
    })[0]
}

/** 同场景的候选档案（不含生效那条）：2026-10-08 起一个场景可以有多条。 */
function sceneCandidates(scene) {
  const active = getSceneConfig(scene)
  return configs.value
    .filter(config => config.scene === scene)
    .filter(config => !active || config.id !== active.id)
    .sort((a, b) => (a.priority || 0) - (b.priority || 0))
}

/** 候选卡片上的供应商标识：用户要能看出"同一个通用大模型名、不同地址/密钥"。 */
function candidateConnectionLabel(candidate) {
  const provider = providers.value.find(item => item.id === candidate.provider_id)
  if (!provider) {
    return candidate.provider_id ? t('供应商已删除') : t('未使用供应商')
  }
  // 端点只认主机名：普通用户拿不到完整 base_url（`endpoint_host` 才有值）。
  const host = resolveEndpointLabel(provider)
  return provider.has_api_key ? t('{0} · {1} · 已配密钥', [provider.name, host]) : t('{0} · {1}', [provider.name, host])
}

/**
 * 候选行的 hover 说明（2026-10-08 精简）。
 *
 * 供应商来源（区分"同名模型、不同地址/密钥"）与"被多少会话/用户选择"都是有用但不必常驻的信息，
 * 收进 title：卡片主体只留模型标识与切换动作，信息不丢、版面不挤。
 */
function candidateHoverTitle(card, candidate) {
  const parts = [candidateConnectionLabel(candidate)]
  if (card.usage) {
    const usage = selectionUsageLabel(candidate.id)
    if (usage) parts.push(usage)
  }
  return parts.filter(Boolean).join(' · ')
}

/** 模型请求超时：档案覆盖 → AI 运行策略 → 场景默认（与后端同口径）。 */
function effectiveTimeout(scene) {
  return resolveEffectiveLlmTimeout(formState.config, scene || formState.scene, runtimePolicy)
}

function timeoutSourceLabel(scene) {
  return {
    config: t('这条模型单独设置'),
    folded_default: t('与生效默认同值（按跟随处理）'),
    policy: t('AI 运行策略'),
    scene_default: t('场景默认')
  }[effectiveTimeout(scene).source]
}

/** 档案里存的值虽然存在、但与生效默认同值：等价于"没覆盖"，保存时会自动折掉。 */
const timeoutOverrideIsRedundant = computed(() => (
  effectiveTimeout().source === 'folded_default'
))

function formatDate(dateStr) {
  return dateStr ? formatAppDateTime(dateStr, {
    year: 'numeric', 
    month: '2-digit', 
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  }) : '—'
}

function formatSeconds(value) {
  const seconds = Math.max(0, Number(value || 0))
  if (seconds >= 3600 && seconds % 3600 === 0) return t('{0} 小时', [seconds / 3600])
  if (seconds >= 60 && seconds % 60 === 0) return t('{0} 分钟', [seconds / 60])
  return t('{0} 秒', [seconds])
}

function resetRuntimePolicyDraft() {
  Object.assign(runtimePolicyDraft, runtimePolicy)
}

function applyRuntimePolicyPayload(payload) {
  const policy = payload?.policy || payload || {}
  Object.keys(runtimePolicy).forEach((key) => {
    if (key === 'model_request_timeout_seconds') {
      // 可选覆盖：null/空 = 不覆盖（不能像其它字段那样把 null 数字化成 0）。
      const raw = policy[key]
      runtimePolicy[key] = raw === null || raw === undefined || raw === ''
        ? null
        : (Number.isFinite(Number(raw)) ? Math.trunc(Number(raw)) : null)
      return
    }
    const value = Number(policy[key])
    if (Number.isFinite(value)) runtimePolicy[key] = Math.trunc(value)
  })
  resetRuntimePolicyDraft()
  const defaults = payload?.defaults || {}
  Object.keys(runtimePolicyDefaults).forEach((key) => {
    if (key === 'model_request_timeout_seconds') return
    const value = Number(defaults[key])
    if (Number.isFinite(value)) runtimePolicyDefaults[key] = Math.trunc(value)
  })
  // 未覆盖时的场景默认（后端 SCENE_TIMEOUT_SECONDS），用于"当前跟随策略：X 秒"提示。
  const sceneDefaults = payload?.model_request_timeout_scene_defaults
  if (sceneDefaults && typeof sceneDefaults === 'object') {
    Object.assign(requestTimeoutSceneDefaults, sceneDefaults)
  }
  runtimePolicySource.value = payload?.source || 'environment'
  runtimePolicyUpdatedAt.value = payload?.updated_at || null
}

async function loadRuntimePolicy() {
  runtimePolicyLoading.value = true
  try {
    const res = await aiRuntime.getRuntimePolicy()
    applyRuntimePolicyPayload(res?.data || res)
  } catch (error) {
    console.warn(t('读取 AI 运行策略失败'), error)
  } finally {
    runtimePolicyLoading.value = false
  }
}

async function openRuntimePolicyModal() {
  resetRuntimePolicyDraft()
  runtimePolicyModalOpen.value = true
  await loadRuntimePolicy()
}

function closeRuntimePolicyModal() {
  resetRuntimePolicyDraft()
  runtimePolicyModalOpen.value = false
}

async function saveRuntimePolicy() {
  if (!ensureCanManage()) return
  if (runtimePolicyValidationMessage.value) {
    message.warning(runtimePolicyValidationMessage.value)
    return
  }
  runtimePolicySaving.value = true
  try {
    const res = await aiRuntime.updateRuntimePolicy({ ...runtimePolicyDraft })
    applyRuntimePolicyPayload(res?.data || res)
    message.success(t('AI 运行策略已保存'))
    runtimePolicyModalOpen.value = false
  } catch (error) {
    console.warn(t('保存 AI 运行策略失败'), error)
  } finally {
    runtimePolicySaving.value = false
  }
}

async function fetchEndpointTemplates() {
  try {
    const res = await get('/v1/llm-configs/endpoint-templates')
    endpointTemplates.value = res.data?.templates || res?.templates || res || []
  } catch (e) {
    console.error('Failed to fetch endpoint templates:', e)
    endpointTemplates.value = []
  }
}

async function fetchConfigs() {
  loading.value = true
  try {
    const res = await get('/v1/llm-configs')
    configs.value = res.data || res || []
  } catch (e) {
    console.error('Failed to fetch LLM configs:', e)
    configs.value = []
  } finally {
    loading.value = false
  }
}

async function fetchProviders() {
  try {
    const res = await aiRuntime.listLlmProviders()
    // 供应商列表形如 { items, total, can_manage }（can_manage=能否改模型配置）
    providers.value = res?.items || res?.data?.items || []
    if (typeof res?.can_manage === 'boolean') {
      canManage.value = res.can_manage
    } else if (typeof res?.data?.can_manage === 'boolean') {
      canManage.value = res.data.can_manage
    }
  } catch (e) {
    console.error('Failed to fetch LLM providers:', e)
    providers.value = []
    // 读失败保持原值（默认 true）：不能因为一次请求失败把管理员误降级成只读。
  }
}

/**
 * 各档案"被谁选择"的统计（只读聚合，不含身份信息）。
 *
 * 通用模型卡的差异化版式要如实回答"这条档案到底有没有人在用"，数据取服务端事实
 * （会话级绑定 + 用户个人默认）；拿不到就不显示，绝不在界面里编数字。
 */
async function fetchSelectionUsage() {
  try {
    const res = await get('/v1/llm-configs/selection-usage')
    const payload = res?.data?.data ?? res?.data ?? res
    selectionUsage.value = payload?.conversation_bindings ? payload : null
  } catch (e) {
    // 普通用户 / 接口异常：静默降级为不显示统计
    selectionUsage.value = null
  }
}

/** 供应商名默认取端点主机名，运维一眼能认出是哪台网关。 */
function defaultProviderName(baseUrl) {
  try {
    return new URL(baseUrl).hostname
  } catch {
    return t('模型供应商')
  }
}

/**
 * 保存时把「供应商选择」落成 provider_id：选中已有供应商 → 它的 id；否则 null。
 *
 * 2026-10-08 简化：模型弹框不再"兼职新增供应商"（下拉里没有「➕ 新建连接」选项了），
 * 新增供应商统一走供应商弹框，所以这里不再需要"先建供应商再拿 id"的分支。
 */
function resolveProviderId() {
  return typeof formState.connectionChoice === 'number' ? formState.connectionChoice : null
}

function applyTemplate(tpl) {
  formState.base_url = tpl.base_url
  if (!formState.model_name) formState.model_name = ''
}

function inferModelCapability() {
  return { context_window_k: 128, max_tokens: 16384 }
}

function applyModelCapabilityDefaults(force = false) {
  const defaults = inferModelCapability()
  if (force || !formState.config.context_window_k || formState.config.context_window_k === 128) {
    formState.config.context_window_k = defaults.context_window_k
  }
  if (force || !formState.config.max_tokens || formState.config.max_tokens === 16384) {
    formState.config.max_tokens = defaults.max_tokens
  }
}

function openAddModal(scene = 'default') {
  // 只读态不给任何写入口：后端写端点要 `system.user.manage`，让用户白填一遍再 403 没意义。
  if (!canManage.value) return
  activeSceneId.value = scene
  isEditing.value = false
  editingId.value = null
  // 新建没有历史供应商：下拉里不给「不使用供应商」回退项
  editingProviderId.value = null
  editingHasApiKey.value = false
  editingApiKeyMasked.value = ''
  const sceneName = getSceneName(scene)
  const hasSceneDefault = Boolean(getSceneConfig(scene))
  Object.assign(formState, {
    // 同场景再加一条时，名字默认带「（新）」避免在对话框里与默认那条同名混淆
    name: hasSceneDefault ? t('{0}（新）', [sceneName]) : sceneName,
    scene,
    base_url: '',
    model_name: '',
    api_key: '',
    priority: 0,
    is_active: true,
    // 新建默认选第一条已有供应商；一条供应商都没有时保持 null（保存前会被拦下并引导去新增供应商）
    connectionChoice: providers.value.length ? providers.value[0].id : null,
    config: {
      context_window_k: 128,
      max_input_tokens: null,
      max_tokens: 16384,
      temperature: 0.7,
      // 不预设超时：默认跟随 AI 运行策略（覆盖才写 timeout_seconds）。
      timeout_seconds: undefined,
      reasoning_effort: 'none',
      compatibility_profile: 'auto'
    }
  })
  useTimeoutOverride.value = false
  modalVisible.value = true
}

function openEditModal(cfg) {
  if (!canManage.value) return
  activeSceneId.value = cfg.scene || 'default'
  isEditing.value = true
  editingId.value = cfg.id
  // 记住原本挂的供应商：为空（存量模型）时才在下拉里给「不使用供应商」回退项
  editingProviderId.value = cfg.provider_id ?? null
  editingHasApiKey.value = Boolean(cfg.has_api_key)
  editingApiKeyMasked.value = cfg.api_key_masked || ''

  const savedConfig = normalizeLlmRuntimeConfig(cfg.config, cfg.scene || 'default')
  Object.assign(formState, {
    name: cfg.name || '',
    scene: cfg.scene || 'default',
    base_url: cfg.base_url || '',
    model_name: cfg.model_name || '',
    api_key: '',
    priority: cfg.priority || 0,
    is_active: cfg.is_active,
    // 存量模型可能没挂供应商（provider_id 为空）→ 显示"不使用供应商"，端点照旧可编辑
    connectionChoice: cfg.provider_id ?? null,
    config: {
      ...savedConfig,
      max_tokens: savedConfig.max_tokens || 16384,
      context_window_k: savedConfig.context_window_k || 128,
      max_input_tokens: savedConfig.max_input_tokens ?? null,
      temperature: savedConfig.temperature ?? 0.7,
      timeout_seconds: savedConfig.timeout_seconds,
      compatibility_profile: savedConfig.compatibility_profile || 'auto',
      reasoning_effort: cfg.scene === 'embedding'
        ? 'none'
        : (savedConfig.reasoning_effort || 'none')
    }
  })
  useTimeoutOverride.value = hasEffectiveLlmTimeoutOverride(
    savedConfig,
    cfg.scene || 'default',
    runtimePolicy,
  )
  modalVisible.value = true
}

function openCardModal(card) {
  if (card.config) {
    openEditModal(card.config)
  } else {
    openAddModal(card.id)
  }
}

/** 写操作统一闸门：只读态（`can_manage=false`）直接挡回并说明原因，不让用户白点。 */
function ensureCanManage() {
  if (canManage.value) return true
  message.warning(t('只有系统管理员可以修改模型配置'))
  return false
}

async function handleSave() {
  if (!ensureCanManage()) return
  try {
    await formRef.value.validate()
  } catch {
    return
  }

  saving.value = true
  try {
    const runtimeConfig = normalizeLlmRuntimeConfig(
      formState.config,
      activeSceneId.value || formState.scene,
    )
    if (formState.scene === 'embedding') {
      delete runtimeConfig.context_window_k
      delete runtimeConfig.max_input_tokens
      delete runtimeConfig.max_tokens
      delete runtimeConfig.temperature
      delete runtimeConfig.reasoning_effort
    } else if (!runtimeConfig.max_input_tokens) {
      delete runtimeConfig.max_input_tokens
    }
    if (!useTimeoutOverride.value) {
      // 跟随 AI 运行策略：不写 timeout_seconds（写了就等于把当前默认值钉死在档案上）。
      delete runtimeConfig.timeout_seconds
    }
    const providerId = resolveProviderId()
    if (providerId === null && !showNoConnectionOption.value) {
      // 没有供应商就没有端点与密钥的来源：先引导用户去建一条，别让保存变成一次注定失败的请求
      message.warning(t('还没有供应商，点下方「去新增供应商」'))
      return
    }
    const payload = {
      // 「显示名称」现在可编辑：留空时回落到场景名，避免卡片标题变空白
      name: formState.name || getSceneName(activeSceneId.value || formState.scene),
      scene: activeSceneId.value || formState.scene,
      model_name: formState.model_name,
      priority: formState.priority,
      is_active: formState.is_active,
      config: runtimeConfig
    }
    if (providerId !== null) {
      // 端点/密钥来自供应商：只送引用，不再重复送端点（避免两处口径）
      payload.provider_id = providerId
    } else {
      payload.base_url = formState.base_url
      payload.api_key = formState.api_key || undefined
    }

    if (isEditing.value) {
      await put(`/v1/llm-configs/${editingId.value}`, payload)
      message.success(t('配置已更新'))
    } else {
      await post('/v1/llm-configs', payload)
      message.success(t('配置已添加'))
    }

    modalVisible.value = false
    await Promise.all([fetchConfigs(), fetchProviders()])
  } catch (e) {
    console.warn(t('保存失败'), e)
  } finally {
    saving.value = false
  }
}

async function handleDelete(cfg) {
  if (!ensureCanManage()) return
  Modal.confirm({
    title: t('确认删除'),
    content: t('确定要删除配置「{0}」吗？', [cfg.name || cfg.model_name]),
    okText: t('确定'),
    cancelText: t('取消'),
    async onOk() {
      try {
        await del(`/v1/llm-configs/${cfg.id}`)
        message.success(t('配置已删除'))
        await fetchConfigs()
      } catch (e) {
        console.warn(t('删除失败'), e)
      }
    }
  })
}

async function handleSetActive(cfg) {
  if (!ensureCanManage()) return
  try {
    await post(`/v1/llm-configs/set-default/${cfg.id}`)
    message.success(t('「{0}」已设为默认', [cfg.name || cfg.model_name]))
    await fetchConfigs()
  } catch (e) {
    console.warn(t('操作失败'), e)
  }
}

/**
 * 打开供应商弹框（新增与编辑共用一套字段与保存链路）。
 *
 * - 不传 provider = 新增：连接名默认取端点主机名（改过就不覆盖）；
 * - 传入 provider = 编辑：API Key 输入框 placeholder 显示已保存掩码，留空 = 不修改；
 * - `selectOnCreate`：从模型弹框的「去新增供应商」进来，建好后把新供应商自动选中到模型表单上。
 */
function openConnectionModal(provider = null, options = {}) {
  if (!ensureCanManage()) return
  editingConnectionId.value = provider ? provider.id : null
  connectionSelectAfterCreate.value = Boolean(options.selectOnCreate) && !provider
  connectionNameTouched.value = Boolean(provider)
  connectionHasApiKey.value = Boolean(provider?.has_api_key)
  connectionApiKeyMasked.value = provider?.api_key_masked || ''
  Object.assign(connectionForm, {
    name: provider?.name || '',
    base_url: provider?.base_url || '',
    api_key: '',
  })
  connectionModalVisible.value = true
}

/** 模型弹框里的「去新增供应商」：打开同一个供应商弹框，建好后自动选中（不回填旧端点，避免看起来像已有供应商）。 */
function openConnectionModalFromModel() {
  openConnectionModal(null, { selectOnCreate: true })
}

function closeConnectionModal() {
  connectionModalVisible.value = false
  connectionSelectAfterCreate.value = false
  connectionFormRef.value?.clearValidate?.()
}

/** 保存供应商：新增走 createLlmProvider，编辑走 updateLlmProvider（留空 = 不改密钥）。 */
async function saveConnection() {
  if (!ensureCanManage()) return
  try {
    await connectionFormRef.value.validate()
  } catch {
    return
  }
  const isEdit = editingConnectionId.value !== null
  const baseUrl = String(connectionForm.base_url || '').trim()
  const name = String(connectionForm.name || '').trim() || defaultProviderName(baseUrl)
  const apiKey = String(connectionForm.api_key || '').trim()
  connectionSaving.value = true
  try {
    let created = null
    if (isEdit) {
      const payload = { name, base_url: baseUrl }
      // 留空 = 不修改：空串送上去会把已保存的密钥清掉
      if (apiKey) payload.api_key = apiKey
      await aiRuntime.updateLlmProvider(editingConnectionId.value, payload)
      message.success(t('供应商已更新'))
    } else {
      created = await aiRuntime.createLlmProvider({
        name,
        base_url: baseUrl,
        api_key: apiKey || undefined,
      })
      message.success(t('供应商已创建'))
    }
    await fetchProviders()
    connectionModalVisible.value = false
    // 从模型弹框进来的新增：自动选中刚建好的供应商，用户不用再去下拉里找一遍
    const createdId = created?.id ?? created?.data?.id ?? null
    if (!isEdit && connectionSelectAfterCreate.value && createdId !== null) {
      formState.connectionChoice = createdId
    }
  } catch (e) {
    // 后端消息必须原样显示（同端点同密钥 → 409、缺端点 → 400），不静默、不改写
    console.warn(t('保存供应商失败'), e)
  } finally {
    connectionSaving.value = false
    connectionSelectAfterCreate.value = false
  }
}

async function removeProvider(provider) {
  if (!ensureCanManage()) return
  try {
    await aiRuntime.deleteLlmProvider(provider.id)
    message.success(t('供应商已删除'))
    // 供应商计数变了：模型卡片上的供应商标识也要跟着刷新
    await Promise.all([fetchProviders(), fetchConfigs()])
  } catch (e) {
    // 仍被模型引用的供应商后端返回 409：把后端消息显示出来，不要静默失败
    console.warn(t('删除供应商失败'), e)
  }
}

async function handleTestOne(cfg) {
  testResult.value = null
  testResultVisible.value = true
  testLoading.value = true

  try {
    const res = await post('/v1/llm-configs/test', {
      config_id: cfg.id,
      scene: cfg.scene,
      // 端点与密钥一律由后端按 config_id 走**运行时口径**解析（连接优先、档案快照回退）：
      // 传档案行的 base_url 会在"连接端点改过、档案快照过期"时测错端点（用户 2026-10-13 反馈
      // 拉取模型列表成功但测试连接全失败，根因之一就是端/钥解析两边不一致）。
      model_name: cfg.model_name
    })
    const result = res.data || res
    testResult.value = {
      ...result,
      message: result.message || (result.success ? t('连接成功') : t('连接失败'))
    }
  } catch (e) {
    testResult.value = { success: false, message: e.message || t('连接测试失败') }
  } finally {
    testLoading.value = false
  }
}

onMounted(() => {
  fetchEndpointTemplates()
  fetchConfigs()
  fetchProviders()
  fetchSelectionUsage()
  loadRuntimePolicy()
})
</script>

<template>
  <div class="llm-config-page">
    <!-- 用户 2026-09-30：**去掉页面标题「大模型配置」**（右栏页签/面板名已经表达了，纯冗余）；
         「AI 运行策略」从原来独占一行的页头，移到 **TAB 同一行的右侧** —— 省掉一整行，
         且它管的正是下面这些模型配置，位置更贴近。TAB 仍在容器内居中（布局规范第 2 条）。 -->
    <div class="llm-toolbar">
      <div class="llm-tabs-wrap">
        <WorkbenchSegmentedTabs
          v-model="activeTab"
          :options="llmTabOptions"
          size="sm"
        />
      </div>
      <a-button
        class="runtime-policy-trigger"
        :title="runtimePolicySummary"
        @click="openRuntimePolicyModal"
      >
        <template #icon>
          <SettingOutlined />
        </template> {{ $t('AI 运行策略') }} </a-button>
    </div>

    <!-- 只读态（can_manage=false，普通用户）：写端点全部是 system.user.manage，
         页面降级为只读并在顶部说明原因，不让用户白点一次再吃 403。 -->
    <div
      v-if="!canManage"
      class="readonly-notice"
    >
      {{ $t('只有系统管理员可以修改模型配置') }}
    </div>

    <div
      v-if="loading && managedConfigs.length === 0"
      class="loading-state"
    >
      <a-spin /> {{ $t('加载中...') }} </div>
    <div
      v-else
      v-show="activeTab === 'config'"
      class="config-card-grid"
    >
      <div
        v-for="card in cardItems"
        :key="card.id"
        :role="canManage ? 'button' : undefined"
        :tabindex="canManage ? 0 : undefined"
        class="model-config-card"
        :class="{ configured: card.config, active: card.config?.is_active, readonly: !canManage }"
        @click="openCardModal(card)"
        @keydown.enter="openCardModal(card)"
      >
        <div class="card-main">
          <!-- 用户 2026-09-30：卡片进一步"去模型化" —— 卡片只表达**类别**（通用大模型/轻量模型/向量嵌入模型），
               模型名 / 端点 / 上下文都移到下方「已添加的模型」**列表行**里（那才是"某个模型"的信息）。
               状态字眼同样不在这里（列表行内用「启用中」表达）。 -->
          <div class="card-topline">
            <span class="card-title">{{ card.title }}</span>
          </div>

          <div
            v-if="!card.config && canManage"
            class="card-empty"
          > {{ $t('点击卡片完成 \u007b0\u007d 配置', [card.title]) }} </div>
        </div>

        <div
          v-if="card.config"
          class="card-actions"
          @click.stop
        >
          <!-- 关键入口（用户 2026-10-08）：通用大模型可以配**多个不同地址/密钥**的档案，
               这里给一条"再挂一个模型"的路，新增的那条自然成为候选。 -->
          <a-button
            v-if="canManage"
            type="link"
            size="small"
            @click="openAddModal(card.id)"
          > {{ card.addLabel || $t('＋ 添加模型') }} </a-button>
          <!-- 用户 2026-09-30：**卡片级不再放"测试/编辑/删除"** —— 它们作用的只是"当前生效那一条"，
               而那条**已经在下面的「已添加的模型」列表里**（行内自带 设为默认/测试/编辑/删除）→ 卡片级属重复入口。
               卡片只保留"再挂一个模型"这一个卡片级动作。（原先还有个 `!is_active` 才显示的「设为默认」，
               逻辑上不会出现——卡片的 config 本身就是生效那条——一并去掉。） -->
        </div>

        <div
          v-else
          class="card-actions"
        >
          <a-button
            v-if="canManage"
            type="primary"
            ghost
            size="small"
          > {{ $t('配置模型') }} </a-button>
        </div>

        <!-- 候选（同场景的其他模型）：生效的在上面，其余在这里，一键"设为默认"即切换；
             供应商来源与被选择统计收进 hover title，不占版面。 -->
        <div
          class="card-candidates"
          @click.stop
        >
          <span class="card-candidates-title">{{ $t('已添加的模型（{0}）', [card.allModels.length]) }}</span>
          <div
            v-for="candidate in card.allModels"
            :key="candidate.id"
            class="card-candidate-row"
            :class="{ 'is-active': candidate.is_active }"
          >
            <span class="card-candidate-name" :title="candidateHoverTitle(card, candidate)">
              {{ candidate.model_name || candidate.name }}
            </span>
            <!-- 用户 2026-09-30：模型级信息（端点 / 上下文）从卡片搬到这里 —— 它们属于"某个具体模型"，
                 卡片层面只说类别。 -->
            <span class="card-candidate-meta">
              <span v-if="resolveEndpointLabel(candidate)">{{ resolveEndpointLabel(candidate) }}</span>
              <span v-if="candidate.config?.context_window_k">{{ $t('上下文 {0}K', [candidate.config.context_window_k]) }}</span>
            </span>
            <div class="card-candidate-actions">
              <!-- 切换动作是这一行的主操作；测试连接只要求登录（不是管理权限），只读态照样可用 -->
              <span v-if="candidate.is_active" class="card-candidate-active">{{ $t('启用中') }}</span>
              <a-button v-else-if="canManage" type="primary" size="small" @click="handleSetActive(candidate)">{{ $t('设为默认') }}</a-button>
              <a-button type="link" size="small" @click="handleTestOne(candidate)">{{ $t('测试') }}</a-button>
              <a-button v-if="canManage" type="link" size="small" @click="openEditModal(candidate)">{{ $t('编辑') }}</a-button>
              <a-button v-if="canManage" type="link" size="small" danger @click="handleDelete(candidate)">{{ $t('删除') }}</a-button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 模型供应商（API 端点 + 密钥，2026-10-08 从模型配置拆出；用户第四次反馈：
         术语从"模型连接"改为"模型供应商"）：同一端点下的多个模型共用一个供应商。
         2026-10-08 第二次调整（用户："至少有个地方可以显示所有已经配置好的东西，去修改删除"）：
         供应商是配置页的**第一等公民**——区块始终渲染（没有供应商时也要有新增入口）、不用折叠面板
         （默认展开，省一次点击）、标题带数量、右侧给「＋ 新增供应商」。位置仍在三张模型卡**下面**：
         用户进这张页面首先要知道"现在哪条模型在生效"，而不是先看供应商清单。 -->
    <!-- 用户 2026-09-30：**新增供应商按钮移到列表上方**、独立一行（原来在灰色区块卡片内部）。 -->
    <div
      v-show="activeTab === 'providers'"
      class="provider-add-row"
    >
      <a-button
        v-if="canManage"
        class="connection-add-btn"
        type="primary"
        size="small"
        @click="openConnectionModal()"
      >
        {{ $t('＋ 新增供应商') }}
      </a-button>
    </div>
    <!-- 用户 2026-09-30：供应商区块外层透明（不再是灰底大卡片），列表项各自是白卡片。 -->
    <div
      v-show="activeTab === 'providers'"
      class="provider-section connection-section"
    >
      <div class="connection-section-header">
        <span class="connection-section-title">{{ $t('模型供应商（{0}）', [providers.length]) }}</span>
      </div>

      <div
        v-if="!providers.length"
        class="connection-empty"
      >
        {{ canManage ? $t('还没有供应商。点右上角「＋ 新增供应商」添加第一条，之后配置模型时直接选它。') : $t('还没有配置任何供应商。') }}
      </div>

      <div
        v-for="provider in providers"
        :key="provider.id"
        class="provider-row connection-row"
      >
        <div class="provider-head">
          <!-- 用户 2026-09-30：给卡片一个正经图标（此前试过 emoji 字符，渲染成怪方块）——内联 SVG，软靛蓝底方块。 -->
          <span class="provider-icon" aria-hidden="true">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
              <path d="M4 7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z" />
              <path d="M8 13h8M8 16h5" />
            </svg>
          </span>
          <span class="provider-name">{{ provider.name }}</span>
          <span class="provider-count">{{ $t('{0} 个模型在用', [provider.model_count || 0]) }}</span>
        </div>
        <div class="provider-info">
          <!-- 端点只给主机名：完整 URL 是运维面信息，普通用户也拿不到 base_url -->
          <span class="provider-endpoint" :title="resolveEndpointLabel(provider)">{{ resolveEndpointLabel(provider) || '—' }}</span>
          <span class="provider-key" :title="provider.has_api_key ? provider.api_key_masked : $t('未配置密钥')">
            {{ provider.has_api_key ? provider.api_key_masked : $t('未配置密钥') }}
          </span>
        </div>
        <div
          v-if="canManage"
          class="provider-actions"
        >
          <a-button type="link" size="small" @click="openConnectionModal(provider)">{{ $t('编辑') }}</a-button>
          <!-- 被模型引用时不能删：禁用按钮不派发鼠标事件，title 要挂在包裹层上才悬停可见 -->
          <span :title="provider.model_count > 0 ? $t('还有 {0} 条模型在用这个供应商，请先改成别的供应商或删除那些模型', [provider.model_count]) : $t('删除这个供应商')">
            <a-button
              type="link"
              size="small"
              danger
              :disabled="provider.model_count > 0"
              @click="removeProvider(provider)"
            >{{ $t('删除') }}</a-button>
          </span>
        </div>
      </div>
    </div>

    <!-- 供应商弹框（新增/编辑共用）：连接名 / API 端点 / API Key（编辑留空 = 不修改） -->
    <a-modal
      v-model:open="connectionModalVisible"
      class="connection-modal"
      :title="editingConnectionId !== null ? $t('编辑供应商') : $t('新增供应商')"
      :width="520"
      :confirm-loading="connectionSaving"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      @ok="saveConnection"
      @cancel="closeConnectionModal"
    >
      <a-form
        ref="connectionFormRef"
        :model="connectionForm"
        :rules="connectionRules"
        layout="vertical"
        class="connection-form"
      >
        <a-form-item :label="$t('连接名称')" name="name">
          <a-input
            v-model:value="connectionForm.name"
            :placeholder="$t('例如：内网网关')"
            @input="connectionNameTouched = true"
          />
          <div class="form-hint"> {{ $t('新建时默认取端点主机名，可改成你认得出的名字') }} </div>
        </a-form-item>
        <a-form-item :label="$t('API 端点')" name="base_url">
          <a-input
            v-model:value="connectionForm.base_url"
            placeholder="https://<your-llm-gateway>/v1"
            class="base-url-input"
          />
          <div class="form-hint"> {{ $t('OpenAI-compatible 格式的端点地址，含 /v1 路径') }} </div>
        </a-form-item>
        <a-form-item label="API Key" name="api_key">
          <a-input-password
            v-model:value="connectionForm.api_key"
            :placeholder="editingConnectionId !== null && connectionHasApiKey ? $t('已保存 {0}，留空则不修改', [connectionApiKeyMasked || $t('API Key')]) : $t('如有认证需求请填写，否则留空')"
          />
          <div class="form-hint">
            <template v-if="editingConnectionId !== null"> {{ $t('留空 = 沿用已保存的密钥；输入新值将覆盖') }} </template>
            <template v-else> {{ $t('官方接口需要填写；无认证的内网接口可留空。密钥会加密存储') }} </template>
          </div>
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="runtimePolicyModalOpen"
      :title="$t('AI 运行策略')"
      :width="720"
      :destroy-on-close="false"
      class="runtime-policy-modal"
      @cancel="closeRuntimePolicyModal"
    >
      <a-spin :spinning="runtimePolicyLoading">
        <div class="runtime-policy-intro">
          <strong>{{ $t('统一 Harness Agent 超时') }}</strong>
          <p> {{ $t('这些阈值与使用通用大模型还是轻量模型无关，约束的是排队、模型响应阶段和整轮任务。单次模型请求超时默认也在策略里统一给（按场景 300/60/30 秒）；只有在确有必要时才给某个模型单独覆盖。') }} </p>
          <span>
            {{ runtimePolicySource === 'database' ? $t('已保存自定义策略') : $t('当前使用部署默认值') }}
            <template v-if="runtimePolicyUpdatedAt"> {{ $t('· 更新于 \u007b0\u007d', [formatDate(runtimePolicyUpdatedAt)]) }}</template>
          </span>
        </div>

        <a-form layout="vertical" class="runtime-policy-form">
          <div class="runtime-policy-section-title"> {{ $t('模型响应策略') }} </div>
          <div class="runtime-policy-grid">
            <a-form-item :label="$t('模型请求超时')">
              <a-input-number
                v-model:value="runtimePolicyDraft.model_request_timeout_seconds"
                :min="30"
                :max="3600"
                :step="30"
                :placeholder="$t('留空=按场景默认')"
                style="width: 100%"
              />
              <div class="form-hint"> {{ $t('单次物理请求的硬上限。留空表示按场景默认（通用 {0}s / 轻量 {1}s / 嵌入 {2}s）；设置了就不能小于「首段有效响应等待」。', [requestTimeoutSceneDefaults.default, requestTimeoutSceneDefaults.lightweight, requestTimeoutSceneDefaults.embedding]) }} </div>
            </a-form-item>
            <a-form-item :label="$t('首段有效响应等待')">
              <a-input-number
                v-model:value="runtimePolicyDraft.model_first_token_timeout_seconds"
                :min="30"
                :max="86400"
                :step="30"
                style="width: 100%"
              />
              <div class="form-hint"> {{ $t('模型请求发出后，等待首段有效内容的最长时间；适用于通用模型和轻量模型。') }} </div>
            </a-form-item>
            <a-form-item :label="$t('连续无输出')">
              <a-input-number
                v-model:value="runtimePolicyDraft.model_idle_timeout_seconds"
                :min="15"
                :max="86400"
                :step="15"
                style="width: 100%"
              />
              <div class="form-hint"> {{ $t('已开始输出后，连续没有新内容才会触发超时；正常慢速输出不会被误判。') }} </div>
            </a-form-item>
          </div>

          <div class="runtime-policy-section-title"> {{ $t('Agent 任务策略') }} </div>
          <div class="runtime-policy-grid">
            <a-form-item
              :label="$t('整轮任务最长运行时间')"
              :validate-status="runtimePolicyRunTimeoutValidationMessage ? 'error' : undefined"
              :help="runtimePolicyRunTimeoutValidationMessage || undefined"
            >
              <a-input-number
                v-model:value="runtimePolicyDraft.run_timeout_seconds"
                :min="60"
                :max="86400"
                :step="60"
                style="width: 100%"
              />
              <div class="form-hint"> {{ $t('从任务开始到结束的总上限，包含工具调用和模型多轮交互。') }} </div>
            </a-form-item>
            <a-form-item :label="$t('最大排队等待时间')">
              <a-input-number
                v-model:value="runtimePolicyDraft.queue_timeout_seconds"
                :min="30"
                :max="86400"
                :step="60"
                style="width: 100%"
              />
              <div class="form-hint"> {{ $t('任务进入队列后等待 Worker 领取的最长时间。') }} </div>
            </a-form-item>
          </div>

          <div class="runtime-policy-section-title"> {{ $t('模型请求自动重试') }} </div>
          <div class="runtime-policy-grid">
            <a-form-item :label="$t('最大重试次数')">
              <a-input-number
                v-model:value="runtimePolicyDraft.model_max_retries"
                :min="0"
                :max="10"
                :step="1"
                style="width: 100%"
              />
              <div class="form-hint"> {{ $t('单个模型请求在遇到连接失败、限流（429）、服务端错误（5xx）等可重试错误时，最多自动重试的次数。0 表示不重试，立即失败。') }} </div>
            </a-form-item>
            <a-form-item :label="$t('重试退避基础间隔')">
              <a-input-number
                v-model:value="runtimePolicyDraft.model_retry_backoff_base_seconds"
                :min="0"
                :max="60"
                :step="1"
                style="width: 100%"
                :addon-after="$t('秒')"
              />
              <div class="form-hint"> {{ $t('第一次重试前的等待时间；后续每次重试间隔翻倍（指数退避），直到达到最大间隔上限。') }} </div>
            </a-form-item>
            <a-form-item :label="$t('重试退避最大间隔')">
              <a-input-number
                v-model:value="runtimePolicyDraft.model_retry_backoff_max_seconds"
                :min="0"
                :max="300"
                :step="5"
                style="width: 100%"
                :addon-after="$t('秒')"
              />
              <div class="form-hint"> {{ $t('指数退避的上限，避免重试间隔无限增长。当服务器需要较长时间恢复时，建议设置在 30-60 秒。') }} </div>
            </a-form-item>
          </div>

          <a-collapse
            v-model:active-key="runtimePolicyAdvancedOpen"
            :bordered="false"
            class="runtime-policy-advanced"
          >
            <a-collapse-panel key="advanced" :header="$t('高级：工具无进展超时')">
              <a-form-item :label="$t('工具无进展超时')">
                <a-input-number
                  v-model:value="runtimePolicyDraft.tool_idle_timeout_seconds"
                  :min="30"
                  :max="86400"
                  :step="30"
                  style="width: 100%"
                />
                <div class="form-hint"> {{ $t('工具执行期间没有状态更新的最长时间。只有工具阶段会使用此值。') }} </div>
              </a-form-item>
            </a-collapse-panel>
          </a-collapse>

          <div class="runtime-policy-defaults"> {{ $t('部署默认：首段 \u007b0\u007d、 无输出 \u007b1\u007d、 整轮 \u007b2\u007d', [formatSeconds(runtimePolicyDefaults.model_first_token_timeout_seconds), formatSeconds(runtimePolicyDefaults.model_idle_timeout_seconds), formatSeconds(runtimePolicyDefaults.run_timeout_seconds)]) }}
          </div>
          <a-alert
            v-if="runtimePolicyValidationMessage && !runtimePolicyRunTimeoutValidationMessage"
            class="runtime-policy-validation"
            type="error"
            show-icon
            :message="runtimePolicyValidationMessage"
          />
        </a-form>
      </a-spin>
      <template #footer>
        <div class="runtime-policy-footer">
          <span v-if="!canManage">{{ $t('只有系统管理员可以修改模型配置') }}</span>
          <span v-else>{{ $t('保存后由 API、Worker、watchdog 与运行诊断统一读取。') }}</span>
          <a-space>
            <a-button @click="closeRuntimePolicyModal"> {{ $t('取消') }} </a-button>
            <a-button
              v-if="canManage"
              type="primary"
              :loading="runtimePolicySaving"
              :disabled="runtimePolicyLoading || Boolean(runtimePolicyValidationMessage)"
              @click="saveRuntimePolicy"
            > {{ $t('保存策略') }} </a-button>
          </a-space>
        </div>
      </template>
    </a-modal>

    <!-- 添加/编辑弹窗 -->
    <a-modal
      v-model:open="modalVisible"
      :title="isEditing ? $t('编辑大模型配置') : $t('添加大模型配置')"
      width="820px"
      :confirm-loading="saving"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      @ok="handleSave"
    >
      <a-form
        ref="formRef"
        :model="formState"
        :rules="rules"
        layout="vertical"
        class="llm-form"
      >
        <div class="model-config-context">
          <div class="context-title">
            {{ isEditing ? $t('编辑') : $t('配置') }} {{ getSceneName(activeSceneId) }}
          </div>
          <div class="context-desc"> {{ $t('场景由当前模型卡片确定，配置名称由系统自动生成，可在「显示名称」里改；这里只需要填写模型供应商信息。') }} </div>
        </div>

        <!-- 用户 2026-09-30：**先选供应商，再填/拉取模型**（原来供应商在最后，顺序不合直觉）。
             供应商决定"去哪里拉模型列表、用哪把密钥"，所以它必须是第一步。 -->
        <a-form-item :label="$t('模型供应商（API 端点与密钥）')">
          <a-select
            v-model:value="formState.connectionChoice"
            :options="connectionOptions"
            :placeholder="$t('选择一个供应商')"
          >
            <template #notFoundContent>
              <div class="connection-empty-option"> {{ $t('还没有供应商，点下方「去新增供应商」') }} </div>
            </template>
          </a-select>
          <div
            v-if="selectedProvider"
            class="form-hint"
          >
            {{ $t('端点：{0}；密钥沿用供应商上已保存的值（{1}），无需重填。', [resolveEndpointLabel(selectedProvider), selectedProvider.has_api_key ? selectedProvider.api_key_masked : $t('未配置密钥')]) }}
          </div>
          <!-- 一条供应商都没有：明确说明"去哪里建"，并且保存前会被拦下提示（不给注定失败的表单） -->
          <div
            v-if="!providers.length"
            class="form-hint connection-link-hint"
          >
            {{ $t('还没有供应商，点下方') }}<a class="connection-create-link" @click="openConnectionModalFromModel">{{ $t('「去新增供应商」') }}</a>
          </div>
          <div
            v-else
            class="form-hint connection-link-hint"
          >
            {{ $t('没有合适的供应商？') }}<a class="connection-create-link" @click="openConnectionModalFromModel">{{ $t('去新增供应商') }}</a>
          </div>
        </a-form-item>

        <!-- 第一行 2 列：模型标识（真正发给接口的模型名）| 显示名称（列表里怎么称呼这条模型） -->
        <div class="form-grid form-grid-2">
          <a-form-item
            :label="$t('模型标识')"
            name="model_name"
            :rules="[{ required: true, message: $t('请输入模型名称') }]"
          >
            <a-input
              v-model:value="formState.model_name"
              :placeholder="$t('例如：your-chat-model')"
              @blur="applyModelCapabilityDefaults()"
            />
            <div class="form-hint"> {{ $t('发送给接口的模型名，例如 deepseek-chat') }} </div>
          <!-- 用户 2026-09-30：**从供应商拉取模型列表**（拉不到就手填，不阻塞）。 -->
          <div class="model-fetch-row">
            <a-button size="small" :loading="fetchingModels" @click="fetchProviderModels">
              {{ $t('拉取模型列表') }}
            </a-button>
            <span v-if="fetchedModelsError" class="model-fetch-error">{{ fetchedModelsError }}</span>
            <span v-else-if="filteredFetchedModels.length" class="model-fetch-hint">
              {{ $t('点一下模型名会填到上面的「模型标识」（共 {0} 个，可多选；多选后点「批量添加所选」）', [filteredFetchedModels.length]) }}
            </span>
          </div>
          <div v-if="filteredFetchedModels.length" class="model-fetch-chips">
            <button
              v-for="item in filteredFetchedModels"
              :key="item.id"
              type="button"
              class="model-fetch-chip"
              :class="{ active: selectedModels.includes(item.id) }"
              :title="$t('点一下选中/取消（可多选）')"
              @click="toggleModelSelection(item.id)"
            >
              {{ item.id }}
            </button>
          </div>
          <!-- 用户 2026-09-30：**批量添加**（可多选；每条模型各建一条配置，上下文按内置提示自动预填）。
               仅"新增"模式提供 —— 编辑单条配置时不该出现批量入口。 -->
          <div
            v-if="!isEditing && filteredFetchedModels.length"
            class="model-batch-row"
          >
            <a-button
              type="primary"
              size="small"
              :loading="batchSaving"
              :disabled="!selectedModels.length"
              @click="batchAddModels"
            >
              {{ $t('批量添加所选（{0}）', [selectedModels.length]) }}
            </a-button>
            <span class="model-fetch-hint">{{ $t('可多选；每条模型各建一条配置') }}</span>
          </div>
          </a-form-item>
          <a-form-item :label="$t('显示名称')">
            <a-input
              v-model:value="formState.name"
              :placeholder="$t('例如：内网 DeepSeek 通用')"
            />
            <div class="form-hint"> {{ $t('默认用场景名，可改成你认得出的名字') }} </div>
          </a-form-item>
        </div>

        <!-- 单独一行：模型供应商（2026-10-08 拆表）——选一条已有供应商即可，**不用重填 API Key**；
             下拉里不再有「➕ 新建连接」选项（用户觉得在选供应商的地方新建供应商很奇怪），
             要新增就点下面这行链接打开供应商弹框。 -->

        <!-- 端点 / 密钥输入只在**编辑存量模型（原本没挂供应商）**时出现：新模型一律走供应商 -->
        <div
          v-if="!selectedProvider && showNoConnectionOption"
          class="form-grid form-grid-2"
        >
          <a-form-item
            :label="$t('API 端点')"
            name="base_url"
            :rules="[{ required: !selectedProvider, message: $t('请输入 API 端点') }]"
          >
            <a-input
              v-model:value="formState.base_url"
              placeholder="https://<your-llm-gateway>/v1"
              class="base-url-input"
            />
            <div class="form-hint"> {{ $t('这条模型自己的端点地址，') }} <a-popover
                :title="$t('选择模板')"
                trigger="click"
                placement="bottomLeft"
              >
                <template #content>
                  <div class="template-list">
                    <div
                      v-for="tpl in endpointTemplates"
                      :key="tpl.id"
                      class="template-item"
                      @click="applyTemplate(tpl)"
                    >
                      <div class="template-name">
                        {{ tpl.name }}
                      </div>
                      <div class="template-url">
                        {{ tpl.base_url }}
                      </div>
                    </div>
                  </div>
                </template>
                <a class="template-link">{{ $t('查看常用端点模板') }}</a>
              </a-popover>
            </div>
          </a-form-item>
          <a-form-item label="API Key" name="api_key">
            <a-input-password
              v-model:value="formState.api_key"
              :placeholder="isEditing && editingHasApiKey ? $t('已保存 API Key，留空则保持不变') : $t('如有认证需求请填写，否则留空')"
            />
            <div class="form-hint">
              <template v-if="isEditing && editingHasApiKey"> {{ $t('当前已保存：\u007b0\u007d；留空保持不变', [editingApiKeyMasked || $t('已保存 API Key')]) }} </template>
              <template v-else> {{ $t('官方接口需要填写；无认证的内网接口可留空。API Key 会加密存储') }} </template>
            </div>
          </a-form-item>
        </div>

        <!-- 高级设置（2026-10-08 用户第四次反馈："高级配置现在形同虚设，不要把本来是高级的
             给搞到默认的表单中去了"）：默认态只留**用户自己一定知道的事**——模型标识 / 显示名称 /
             模型供应商；容量、采样、协议兼容、超时这些"调优项"全部收进这里，默认态弹框明显更矮。 -->
        <a-collapse
          class="advanced-settings"
          :bordered="false"
        >
          <a-collapse-panel
            key="advanced"
            :header="$t('高级设置')"
          >
            <!-- 2 列：上下文窗口 | 最大输出 -->
            <div
              v-if="formState.scene !== 'embedding'"
              class="form-grid form-grid-2"
            >
              <a-form-item :label="$t('总上下文窗口(K)')">
                <a-input-number
                  v-model:value="formState.config.context_window_k"
                  :min="8"
                  :max="10000"
                  :step="32"
                  style="width: 100%"
                />
                <div class="form-hint"> {{ $t('输入与输出的总容量；1K 约等于 1000 tokens') }} </div>
              </a-form-item>
              <a-form-item :label="$t('最大输出 Token')">
                <a-input-number
                  v-model:value="formState.config.max_tokens"
                  :min="256"
                  :max="262144"
                  :step="1024"
                  style="width: 100%"
                />
                <div class="form-hint"> {{ $t('单次生成上限，同时为输出预留上下文空间') }} </div>
              </a-form-item>
            </div>

            <!-- 2 列：温度 | 推理强度 -->
            <div
              v-if="formState.scene !== 'embedding'"
              class="form-grid form-grid-2"
            >
              <a-form-item :label="$t('温度')">
                <a-input-number
                  v-model:value="formState.config.temperature"
                  :min="0"
                  :max="2"
                  :step="0.1"
                  style="width: 100%"
                />
                <div class="form-hint"> {{ $t('越高越随机 (0-2)') }} </div>
              </a-form-item>
              <!-- 推理强度是聊天模型的核心运行选项；其余参数保留默认值即可。 -->
              <a-form-item :label="$t('推理强度')">
                <a-select v-model:value="formState.config.reasoning_effort">
                  <a-select-option value="maximum"> {{ $t('最大') }} </a-select-option>
                  <a-select-option value="high"> {{ $t('高') }} </a-select-option>
                  <a-select-option value="medium"> {{ $t('中') }} </a-select-option>
                  <a-select-option value="low"> {{ $t('低') }} </a-select-option>
                  <a-select-option value="none"> {{ $t('关闭') }} </a-select-option>
                </a-select>

              </a-form-item>
            </div>

            <!-- 2 列：接口兼容方式 | 网关最大输入（可空） -->
            <div class="form-grid form-grid-2">
              <a-form-item
                v-if="formState.scene !== 'embedding'"
                :label="$t('接口兼容方式')"
              >
                <a-select v-model:value="formState.config.compatibility_profile">
                  <a-select-option value="auto"> {{ $t('自动识别（仅官方域名）') }} </a-select-option>
                  <a-select-option value="openai_compat"> {{ $t('OpenAI 兼容接口') }} </a-select-option>
                  <a-select-option value="chat_template_kwargs"> {{ $t('Chat Template 参数接口') }} </a-select-option>
                  <a-select-option value="deepseek"> {{ $t('DeepSeek 协议接口') }} </a-select-option>
                  <a-select-option value="openai"> {{ $t('OpenAI 协议接口') }} </a-select-option>
                </a-select>
                <div class="form-hint" :title="$t('自动识别仅识别官方域名；仅当服务端明确要求 chat_template_kwargs.enable_thinking 参数时选择“Chat Template 参数接口”')"> {{ $t('自动识别仅识别官方域名') }} </div>
                <div
                  v-if="isCustomAutoEndpoint"
                  class="form-warning"
                > {{ $t('当前是自定义域名，系统不会根据模型名称猜测协议。请按网关实际协议选择 OpenAI 兼容、Chat Template、DeepSeek 或 OpenAI 协议接口。') }} </div>
              </a-form-item>
              <a-form-item
                v-if="formState.scene !== 'embedding'"
                :label="$t('网关最大输入 Token')"
              >
                <a-input-number
                  v-model:value="formState.config.max_input_tokens"
                  :min="256"
                  :max="10000000"
                  :step="1024"
                  :placeholder="$t('留空则自动计算')"
                  style="width: 100%"
                />
                <div class="form-hint"> {{ $t('仅当模型服务另有限制时填写，不会发送给模型接口') }} </div>
              </a-form-item>
            </div>

            <!-- 模型请求超时：开关 + 秒数压缩成一行，来源提示只占一行 -->
            <a-form-item :label="$t('模型请求超时')">
              <div class="timeout-control">
                <a-switch
                  v-model:checked="useTimeoutOverride"
                  size="small"
                  :checked-children="$t('覆盖')"
                  :un-checked-children="$t('跟随策略')"
                />
                <a-input-number
                  v-if="useTimeoutOverride"
                  v-model:value="formState.config.timeout_seconds"
                  :min="30"
                  :max="3600"
                  :step="30"
                  class="timeout-seconds-input"
                />
              </div>
              <div class="form-hint">
                {{
                  useTimeoutOverride
                    ? $t('只给这个模型单独指定请求超时（30-3600 秒）')
                    : $t('当前跟随 AI 运行策略：{0} 秒（来源：{1}）', [effectiveTimeout(formState.scene).seconds, timeoutSourceLabel(formState.scene)])
                }}
              </div>
              <div
                v-if="!useTimeoutOverride && timeoutOverrideIsRedundant"
                class="form-hint form-hint-muted"
              >
                {{ $t('这条模型上存着与默认相同的值，等于没覆盖；保存后会折成"跟随策略"。') }}
              </div>
            </a-form-item>

            <!-- 容量评估（系统自己算的东西）+ 生效说明，同样并排两列 -->
            <div class="form-grid form-grid-2">
              <div
                v-if="formState.scene !== 'embedding'"
                class="capacity-settings"
              >
                <div
                  class="capacity-summary"
                  :class="`capacity-summary--${capacityAssessment.level}`"
                >
                  <div class="capacity-summary-header">
                    <strong>{{ capacityAssessment.title }}</strong>
                    <span>{{ $t('有效输入上限 \u007b0\u007d tokens', [formatTokenCount(capacitySummary.effectiveInputLimit)]) }}</span>
                  </div>
                  <div class="capacity-formula"> {{ $t('总窗口 \u007b0\u007d − 输出/安全预留 \u007b1\u007d', [formatTokenCount(capacitySummary.contextWindowTokens), formatTokenCount(capacitySummary.reservedTokens)]) }} <template v-if="capacitySummary.configuredMaxInput > 0"> {{ $t('，再与网关输入上限 \u007b0\u007d 取较小值', [formatTokenCount(capacitySummary.configuredMaxInput)]) }} </template>
                  </div>
                  <div class="capacity-description">
                    {{ capacityAssessment.description }}
                  </div>
                </div>
              </div>
              <div class="form-hint form-persistence-hint"> {{ $t('系统会自动使用这一类模型当前的生效配置；历史优先级和启用状态会继续保留。') }} </div>
            </div>
          </a-collapse-panel>
        </a-collapse>
      </a-form>
    </a-modal>

    <!-- 测试连接结果弹窗 -->
    <a-modal
      v-model:open="testResultVisible"
      :title="$t('连接测试结果')"
      width="480px"
      :footer="null"
    >
      <div
        v-if="testLoading"
        class="test-loading"
      >
        <a-spin /> {{ $t('正在测试连接，请稍候...') }} </div>
      <div
        v-else-if="testResult"
        class="test-result"
        :class="testResult.success ? 'is-ok' : 'is-fail'"
      >
        <div class="result-content">
          <div class="result-title">
            {{ testResult.success ? $t('连接成功') : $t('连接失败') }}
          </div>
          <div v-if="!testResult.success" class="result-message">
            {{ testResult.message }}
          </div>
          <!-- 用户 2026-09-30：展示四件事 —— 我们用什么话术测的、模型真实回复、耗时、输出 token 与速度。 -->
          <div
            v-if="testResult.prompt"
            class="result-row"
          >
            <span class="result-row-key">{{ $t('测试话术') }}</span>
            <span class="result-row-val">{{ testResult.prompt }}</span>
          </div>
          <div
            v-if="testResult.response"
            class="result-row"
          >
            <span class="result-row-key">{{ $t('模型回复') }}</span>
            <span class="result-row-val is-reply">{{ testResult.response }}</span>
          </div>
          <!-- 用户 2026-09-30：速度/用量从"一串内联文字"改为**结构化指标格子**（每项 label + value），便于一眼对比。 -->
          <div class="test-stat-grid">
            <div
              v-if="testResult.first_token_ms"
              class="test-stat"
            >
              <span class="test-stat-label">{{ $t('首 token 延迟') }}</span>
              <span class="test-stat-value">{{ testResult.first_token_ms }} ms</span>
            </div>
            <div
              v-if="testResult.generation_tokens_per_second"
              class="test-stat"
            >
              <span class="test-stat-label">{{ $t('生成速度') }}</span>
              <span class="test-stat-value is-key">{{ testResult.generation_tokens_per_second }} tok/s</span>
            </div>
            <div
              v-if="testResult.overall_tokens_per_second"
              class="test-stat"
            >
              <span class="test-stat-label">{{ $t('整体吞吐') }}</span>
              <span class="test-stat-value">{{ testResult.overall_tokens_per_second }} tok/s</span>
            </div>
            <div
              v-if="testResult.completion_tokens"
              class="test-stat"
            >
              <span class="test-stat-label">{{ $t('输出 tokens') }}</span>
              <span class="test-stat-value">{{ testResult.completion_tokens }}</span>
            </div>
            <div
              v-if="testResult.elapsed_ms"
              class="test-stat"
            >
              <span class="test-stat-label">{{ $t('总耗时') }}</span>
              <span class="test-stat-value">{{ testResult.elapsed_ms }} ms</span>
            </div>
          </div>
        </div>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.llm-config-page {
  /* 2026-10-08：宿主 `SystemSettings` 的 `.panel-body` 已经给了 24px 内边距，
     本页面再补一次会白吃 48px —— 在 ~690px 的项目右栏标签里就是把三张卡挤到截断/压叠的元凶之一。 */
  padding: 0;
}

/* 页面头部 */
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 24px;
}

.page-title {
  margin: 0 0 8px 0;
  font-size: 18px;
  font-weight: 600;
  color: #1f2937;
}

.page-desc {
  margin: 0;
  font-size: 14px;
  color: #6b7280;
}

/* 页面第一问题的答案（"现在生效的是哪个模型"）：一行浅色文字，不做卡片、不加边框 */
.page-effective {
  margin: 4px 0 0;
  color: #475569;
  font-size: 12px;
}

.runtime-policy-trigger {
  flex-shrink: 0;
}

/* 只读态说明（2026-10-08）：用浅底圆角块，不用左侧竖条强调（平台前端规范） */
.readonly-notice {
  margin-bottom: 16px;
  padding: 10px 14px;
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  color: #475569;
  font-size: 13px;
}

:global(.runtime-policy-modal .ant-modal-body) {
  max-height: calc(100vh - 240px);
  overflow-y: auto;
}

/* 模型供应商（API 端点 + 密钥，2026-10-08 从模型配置拆出）：圆角浅底分组。
   2026-10-08 第二次调整：区块常驻可见（不再是折叠面板、不再 `v-if providers.length`），
   标题带数量 + 右侧「＋ 新增供应商」；供应商是配置页的第一等公民，不再是"藏在折叠区里的附属品"。 */
.connection-section {
  margin-bottom: 16px;
  padding: 12px 14px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #f8fafc;
}
.connection-section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.connection-section-title { color: #334155; font-size: 13px; font-weight: 600; }

<style scoped>

<style scoped>

<style scoped>
/* 用户 2026-09-30：模型供应商卡片 —— 三行结构（名称+计数 / 端点+密钥 / 操作），
   **不使用绝对定位**（上一版把操作按钮绝对定位到未定位的祖先上，直接飞到了页面最右边）。
   全部走正常文档流，靠 flex 排列。 */
.provider-row.connection-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  padding: 12px 14px;
  border-radius: 12px;
}
.provider-head { display: flex; align-items: center; gap: 8px; flex: 1 1 auto; min-width: 0; }
.provider-name { font-size: 14px; font-weight: 600; color: #0f172a; }
.provider-count {
  padding: 1px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11.5px;
  line-height: 18px;
  white-space: nowrap;
}
.provider-info { flex: 1 1 100%; display: flex; align-items: center; gap: 10px; min-width: 0; }
.provider-endpoint { font-size: 12px; color: #64748b; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.provider-key {
  font-size: 11.5px;
  color: #94a3b8;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  max-width: 240px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.provider-actions { flex: 0 0 auto; margin-left: auto; display: inline-flex; align-items: center; gap: 2px; }
</style>

<style scoped>
/* 用户 2026-09-30 修：**工具栏与"新增供应商"行的样式此前被误删**（我后续"删自己那段 style 块"时删过头），
   导致 TAB 左对齐、「AI 运行策略」与「＋ 新增供应商」各自掉到单独一行。这里补回最小正确版本：
   ① 工具栏居中（TAB 真正居中），「AI 运行策略」绝对定位到该行右端（右栏 720px，二者不会重叠）；
   ② 「＋ 新增供应商」右对齐、位于供应商列表上方。 */
.llm-toolbar {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 12px;
}
.llm-toolbar .llm-tabs-wrap {
  flex: 0 0 auto;
  display: flex;
  justify-content: center;
  margin-bottom: 0;
}
.llm-toolbar .runtime-policy-trigger {
  position: absolute;
  right: 0;
  top: 50%;
  transform: translateY(-50%);
}
.provider-add-row {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 10px;
}
</style>

<style scoped>
/* 用户 2026-09-30：供应商卡片的图标 + 一点"分量"（用户反馈卡片太弱）。
   注意：只用背景色/圆角/图标表达，**不用左侧竖条**（平台规范）。 */
.provider-icon {
  flex: 0 0 auto;
  width: 30px;
  height: 30px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: #eef2ff;
  color: #4f46e5;
}
.provider-row.connection-row:hover .provider-icon { background: #e0e7ff; }
/* 卡片再厚一点：内边距 + 更明显的悬停描边（与"已添加模型"卡片的视觉重量对齐） */
.provider-row.connection-row:hover { border-color: #c7d2fe; box-shadow: 0 3px 10px rgba(79, 70, 229, .10); }
</style>

<style scoped>
/* 用户 2026-09-30 **事故修复**：`df3193aaa` 那次我删"自己那段 style"时删过了头，
   把卡片相关的整段样式一起删掉了（2707 → 1944 行、卡片样式 11 → 0 条），表现为
   "大模型配置"页的卡片没有外框、列表行的名称/端点/上下文糊成一串、操作掉到下一行。
   这里从**事故前最后一个完好提交 `bc019f580`** 中把含卡片样式的块**原样捞回并追加**（forward-merge，不做文件级 checkout，
   以免回退并发会话在该文件里的其它改动）。 */
<style scoped>
.llm-config-page {
  /* 2026-10-08：宿主 `SystemSettings` 的 `.panel-body` 已经给了 24px 内边距，
     本页面再补一次会白吃 48px —— 在 ~690px 的项目右栏标签里就是把三张卡挤到截断/压叠的元凶之一。 */
  padding: 0;
}

/* 页面头部 */
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 24px;
}

.page-title {
  margin: 0 0 8px 0;
  font-size: 18px;
  font-weight: 600;
  color: #1f2937;
}

.page-desc {
  margin: 0;
  font-size: 14px;
  color: #6b7280;
}

/* 页面第一问题的答案（"现在生效的是哪个模型"）：一行浅色文字，不做卡片、不加边框 */
.page-effective {
  margin: 4px 0 0;
  color: #475569;
  font-size: 12px;
}

.runtime-policy-trigger {
  flex-shrink: 0;
}

/* 只读态说明（2026-10-08）：用浅底圆角块，不用左侧竖条强调（平台前端规范） */
.readonly-notice {
  margin-bottom: 16px;
  padding: 10px 14px;
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  color: #475569;
  font-size: 13px;
}

:global(.runtime-policy-modal .ant-modal-body) {
  max-height: calc(100vh - 240px);
  overflow-y: auto;
}

/* 模型供应商（API 端点 + 密钥，2026-10-08 从模型配置拆出）：圆角浅底分组。
   2026-10-08 第二次调整：区块常驻可见（不再是折叠面板、不再 `v-if providers.length`），
   标题带数量 + 右侧「＋ 新增供应商」；供应商是配置页的第一等公民，不再是"藏在折叠区里的附属品"。 */
.connection-section {
  margin-bottom: 16px;
  padding: 12px 14px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #f8fafc;
}
.connection-section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.connection-section-title { color: #334155; font-size: 13px; font-weight: 600; }
.connection-section-hint { margin: 4px 0 0; color: #94a3b8; font-size: 12px; line-height: 1.6; }
.connection-empty {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px dashed #cbd5e1;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  font-size: 12px;
}
.provider-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 12px;
  min-width: 0;
  padding: 6px 0;
  border-top: 1px solid #eef2f7;
}
.provider-name { color: #334155; font-size: 12px; font-weight: 600; }
.provider-url { flex: 1 1 160px; min-width: 0; overflow: hidden; color: #64748b; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.provider-meta { flex: 0 1 auto; color: #94a3b8; font-size: 11px; }
.provider-actions { margin-left: auto; flex: 0 0 auto; display: flex; flex-wrap: wrap; gap: 4px; }

/* 供应商弹框：与模型弹框同一套视觉，字段少所以单列 */
.connection-form :deep(.ant-form-item) { margin-bottom: 14px; }
.connection-empty-option { padding: 4px 2px; color: #94a3b8; font-size: 12px; }

/* 模型弹框里的「去新增供应商」：文案一行 + 可点链接（不再让下拉框兼职新增供应商） */
.connection-link-hint { color: #94a3b8; }
.connection-create-link { margin-left: 2px; color: #1677ff; cursor: pointer; }
.connection-create-link:hover { text-decoration: underline; }

.runtime-policy-intro {
  margin-bottom: 20px;
  padding: 14px;
  border: 1px solid #dbeafe;
  border-radius: 6px;
  background: #f8fbff;
}

.runtime-policy-intro strong {
  color: #1f2937;
  font-size: 14px;
}

.runtime-policy-intro p {
  margin: 6px 0;
  color: #475569;
  font-size: 13px;
  line-height: 1.65;
}

.runtime-policy-intro span,
.runtime-policy-defaults {
  color: #64748b;
  font-size: 12px;
}

.runtime-policy-validation {
  margin-top: 12px;
}

.runtime-policy-section-title {
  margin: 20px 0 14px;
  padding-bottom: 8px;
  border-bottom: 1px solid #e5e7eb;
  color: #1f2937;
  font-size: 14px;
  font-weight: 600;
}

.runtime-policy-form :deep(.ant-form-item) {
  margin-bottom: 18px;
}

.runtime-policy-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
}

.runtime-policy-advanced {
  margin-top: 4px;
  background: transparent;
}

.runtime-policy-advanced :deep(.ant-collapse-header) {
  padding: 10px 0 !important;
  color: #475569;
  font-size: 13px;
}

.runtime-policy-advanced :deep(.ant-collapse-content-box) {
  padding: 10px 0 0 !important;
}

.runtime-policy-defaults {
  margin-top: 16px;
  padding: 10px 12px;
  border-radius: 6px;
  background: #f8fafc;
  line-height: 1.6;
}

.runtime-policy-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.runtime-policy-footer > span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.5;
}

/* 加载状态 */
.loading-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 64px;
  color: #9ca3af;
  gap: 8px;
}

.config-card-grid {
  display: grid;
  /* 2026-10-08：改为**按容器宽度自适应**，不再用固定 3 列 + 视口媒体查询。
     原因：本页常驻项目右栏标签（宽 ~690px），而视口是 1920px —— `@media (max-width:1200px)`
     永远不会触发，三张卡被硬塞进 690px（每张 ~200px），导致标题/取值截断、按钮互相压叠。
     auto-fit + minmax 让列数只取决于**实际可用宽度**：≥1120px 三列、≥760px 两列、更窄单列。
     `align-items: start`：各卡按自身内容高度排布，不被同行最高的一张拉出大片空白。 */
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 360px), 1fr));
  /* 行高不要被容器剩余高度拉伸：否则右栏单列时第二、三张卡之间会出现大片空白 */
  align-content: start;
  align-items: start;
  gap: 16px;
}

@media (max-width: 768px) {
  .page-header {
    align-items: stretch;
    flex-direction: column;
    gap: 14px;
  }

  .runtime-policy-trigger {
    align-self: flex-start;
  }

  :global(.runtime-policy-modal) {
    top: 16px;
    padding-bottom: 16px;
  }

  :global(.runtime-policy-modal .ant-modal-body) {
    max-height: calc(100vh - 190px);
  }

  .runtime-policy-footer {
    align-items: stretch;
    flex-direction: column;
  }

  .runtime-policy-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }

  .config-card-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

.model-config-card {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  /* 2026-10-08：不再强制 320px 高，内容自己决定高度更紧凑 */
  min-height: 0;
  padding: 16px;
  background: #fff;
  /* 中性 1px 边框只表达"这是一个区块"；"哪条生效"由 `生效中` 标签说，
     不再用彩色边框（用户 2026-10-08：每张卡都带绿色边框很奇怪） */
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s, transform 0.2s;
}

/* hover/focus 也只加深中性灰 + 轻阴影，不用蓝色描边抢状态标签的语义 */
.model-config-card:hover,
.model-config-card:focus {
  outline: none;
  border-color: #d5dbe3;
  box-shadow: 0 6px 16px rgba(15, 23, 42, 0.06);
  transform: translateY(-1px);
}

/* 只读态（普通用户）：卡片不再像可点的写入口 */
.model-config-card.readonly {
  cursor: default;
}

.model-config-card.readonly:hover,
.model-config-card.readonly:focus {
  border-color: #e5e7eb;
  box-shadow: none;
  transform: none;
}

.card-main {
  min-width: 0;
}

/* 第一行：场景名 + 状态标签 + 一句"当前生效…"（同一行，不折成区块） */
.card-topline {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}




.card-title {
  font-size: 14px;
  font-weight: 600;
  color: #475569;
}


/* 主信息：当前生效的模型标识（卡片里最重的视觉层级，与候选行形成层级差） */
.card-model-name {
  min-width: 0;
  color: #0f172a;
  font-size: 18px;
  font-weight: 700;
  line-height: 1.35;
  overflow-wrap: anywhere;
}

.card-model-name.is-empty {
  color: #94a3b8;
  font-size: 15px;
  font-weight: 500;
}

/* 次要信息一行：端点主机名 + 上下文 */
.card-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 6px;
  color: #64748b;
  font-size: 12px;
}

/* 未配置：一句"点哪里能配上"，不做成大占位块 */
.card-empty {
  margin-top: 10px;
  padding: 8px 12px;
  background: #f8fafc;
  border: 1px dashed #cbd5e1;
  border-radius: 6px;
  color: #64748b;
  font-size: 12px;
}

.card-actions {
  display: flex;
  /* 窄卡片里 4-5 个操作按钮必须能换行，否则会溢出到相邻卡片上（真机截图里就是压叠的） */
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-start;
  gap: 8px;
  row-gap: 2px;
  margin-top: 14px;
  min-height: 24px;
}

/* 候选（2026-10-08 精简）：同场景的其它模型列在卡片下方，一键"设为默认"即切换。
   用圆角浅底分组，不用左侧竖条强调（平台前端规范）。 */
.card-candidates {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
}
.card-candidates-title {
  display: block;
  color: #475569;
  font-size: 12px;
  font-weight: 600;
}
.card-candidate-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
  padding: 6px 0;
  min-width: 0;
  border-top: 1px solid #eef2f7;
}
.card-candidate-name {
  min-width: 0;
  overflow: hidden;
  color: #334155;
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.card-candidate-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

/* 表单 */
.llm-form {
  padding-top: 8px;
}

/* 2026-10-08 紧凑化：字段并排后把逐项间距从 antd 默认 24px 收到 14px，
   否则 2 列也救不回弹框总高（原来在 1080px 高的屏幕上展开高级设置就要滚动）。 */
.llm-form :deep(.ant-form-item) {
  margin-bottom: 14px;
}

.model-config-context {
  margin-bottom: 14px;
  padding: 10px 14px;
  background: #f7f8ff;
  border: 1px solid #e4e7ff;
  border-radius: 6px;
}

.context-title {
  color: #1f2937;
  font-size: 15px;
  font-weight: 600;
}

.context-desc {
  margin-top: 4px;
  color: #6b7280;
  font-size: 12px;
  line-height: 1.6;
}

.advanced-settings {
  margin: 4px 0 8px;
  background: transparent;
}

.advanced-settings :deep(.ant-collapse-header) {
  padding: 8px 0 !important;
  color: #4b5563;
  font-size: 13px;
}

.advanced-settings :deep(.ant-collapse-content-box) {
  padding: 8px 0 0 !important;
}

/* 高级设置里只剩"系统自己算的东西"：容量评估 + 生效说明，同样并排两列 */
.capacity-settings {
  min-width: 0;
}

/* 表单多列紧凑布局（2026-10-08 第二次调整）：原来每个字段独占一行，弹框被堆到 1081px，
   在 1080px 高的屏幕上展开高级设置就必须滚动。现在按 2 列并排 + 提示只留一行。
   窄屏回落单列只能用视口断点：弹框宽 820px，视口 <720px 时它已接近全屏，单列更可读。 */
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 20px;
  align-items: start;
}

.form-grid-3 {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.form-grid :deep(.ant-form-item) {
  min-width: 0;
  margin-bottom: 14px;
}

/* 模型请求超时：开关 + 秒数压成一行（原来是竖着堆三个块） */
.timeout-control {
  display: flex;
  align-items: center;
  gap: 10px;
}

.timeout-seconds-input {
  width: 160px;
}

.capacity-summary {
  padding: 10px 12px;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  background: #f9fafb;
  color: #4b5563;
  font-size: 12px;
  line-height: 1.55;
}

/* 容量评估块：**不用彩色边框**（用户明确讨厌彩色描边），严重程度靠浅色底 + 标题颜色 + 图标表达 */
.capacity-summary--success {
  border-color: #e5e7eb;
  background: #f0fdf4;
}

.capacity-summary--success .capacity-summary-header strong { color: #047857; }

.capacity-summary--warning {
  border-color: #e5e7eb;
  background: #fffbeb;
}

.capacity-summary--warning .capacity-summary-header strong { color: #b45309; }

.capacity-summary--error {
  border-color: #e5e7eb;
  background: #fef2f2;
}

.capacity-summary--error .capacity-summary-header strong { color: #b91c1c; }

.capacity-summary-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: #1f2937;
}

.capacity-summary-header span {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.capacity-formula {
  margin-top: 4px;
  color: #4b5563;
  font-variant-numeric: tabular-nums;
}

.capacity-description {
  margin-top: 2px;
  color: #6b7280;
}

.form-persistence-hint {
  padding-top: 2px;
  line-height: 1.7;
}

.base-url-input {
  font-family: 'Courier New', monospace;
}

.template-link {
  color: #1890ff;
  cursor: pointer;
}

.template-link:hover {
  text-decoration: underline;
}

.template-list {
  max-height: 300px;
  overflow-y: auto;
  min-width: 320px;
}

.template-item {
  padding: 8px 12px;
  cursor: pointer;
  border-bottom: 1px solid #f0f0f0;
  transition: background 0.2s;
}

.template-item:hover {
  background: #f5f5f5;
}

.template-item:last-child {
  border-bottom: none;
}

.template-name {
  font-weight: 500;
  color: #1e293b;
  margin-bottom: 2px;
}

.template-url {
  font-size: 12px;
  color: #94a3b8;
  font-family: 'Courier New', monospace;
}

.form-hint {
  font-size: 12px;
  color: #94a3b8;
  margin-top: 4px;
}
/* 补充说明（例如"存档值与默认同值、保存后会折成跟随"）：比主提示更弱 */
.form-hint-muted {
  color: #b6c0cd;
  font-size: 11px;
  margin-top: 2px;
}

.form-warning {
  margin-top: 6px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #fffbeb;
  color: #92400e;
  font-size: 12px;
  line-height: 1.6;
}

.switch-hint {
  font-size: 12px;
  color: #94a3b8;
  margin-left: 8px;
}

/* 测试结果 */
.test-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 32px;
  color: #64748b;
}

.test-result {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  padding: 20px;
  border-radius: 12px;
}

.test-result.success {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
}

.test-result.error {
  background: #fef2f2;
  border: 1px solid #fecaca;
}

.result-icon {
  flex-shrink: 0;
}

.result-content {
  flex: 1;
}

.result-title {
  font-size: 15px;
  font-weight: 600;
  color: #1e293b;
  margin-bottom: 4px;
}

.result-message {
  font-size: 13px;
  color: #64748b;
}

.result-response {
  font-size: 12px;
  color: #64748b;
  margin-top: 8px;
  padding: 8px;
  background: rgba(255,255,255,0.6);
  border-radius: 6px;
  font-family: 'Courier New', monospace;
}

@media (max-width: 720px) {
  /* 窄屏：多列并排回落单列（弹框此时已接近全屏） */
  .form-grid,
  .form-grid-3 {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }

  .timeout-control {
    flex-wrap: wrap;
  }

  .timeout-seconds-input {
    width: 100%;
  }

  .capacity-summary-header {
    align-items: stretch;
    flex-direction: column;
  }

  .capacity-summary-header span {
    white-space: normal;
  }
}
</style>

<style scoped>
/* 用户 2026-09-30：两个 TAB（大模型配置 / 模型供应商）—— 按布局规范第 2 条：共享组件、sm、父级居中、下距 12px。 */
.llm-tabs-wrap {
  display: flex;
  justify-content: center;
  margin-bottom: 12px;
}
/* 卡片内"已添加的模型"列表：生效那行加一条淡底与"启用中"标签，形成层级。 */
.card-candidate-row.is-active { background: #f5f7ff; border-radius: 6px; }
.card-candidate-active {
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  line-height: 18px;
  flex: 0 0 auto;
}
</style>

<style scoped>
/* 用户 2026-09-30：卡片改"**通栏列表**"形态 ——
   ① 网格固定单列（原来 auto-fit minmax(360px) 在宽屏会变两/三列，像瀑布流）；三张卡**上下通栏**排列。
   ② 卡片只表达类别（标题 + 添加动作 + 已添加模型列表），模型名/端点/上下文都在列表行内。
   ③ 列表行加"模型级信息"（端点 · 上下文）一栏，与名称、操作分列对齐。 */
.config-card-grid {
  grid-template-columns: 1fr;
  gap: 12px;
}
.card-candidate-row {
  display: flex;
  align-items: center;
  gap: 10px;
}
.card-candidate-name { flex: 0 0 auto; min-width: 0; }
.card-candidate-meta {
  flex: 1 1 auto;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: #94a3b8;
  font-size: 11.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.card-candidate-actions { flex: 0 0 auto; margin-left: auto; }
/* 卡片主信息区已"去模型化"：只剩标题行（未配置时才有一句空态提示） */
.card-main { padding: 0; }
</style>


<style scoped>
/* 用户 2026-09-30：**连接测试结果改为结构化呈现 + 彻底去绿底**（用户两次反馈绿色背景）。
   本块自包含（不依赖其它块），覆盖旧版 `.test-result.success/.error` 的浅绿/浅红底与右侧大图标：
   ① 容器恒为白底 + 1px 中性描边 + 圆角；
   ② 标题前只留一个**小圆点**表示成败（`.is-ok`/`.is-fail`），不再用大号彩色图标与大色块；
   ③ 「测试话术 / 模型回复」两行 label + value；「模型回复」用浅灰衬底；
   ④ 速度与用量改为**指标格子**（首 token / 生成速度 / 整体吞吐 / 输出 tokens / 总耗时），每格 label + value。 */
.test-result {
  display: block !important;
  padding: 14px 16px !important;
  border-radius: 10px !important;
  background: #fff !important;
  border: 1px solid #e5e7eb !important;
}
.test-result.success,
.test-result.error { background: #fff !important; border-color: #e5e7eb !important; }
.test-result .result-icon { display: none !important; }
.result-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  color: #334155;
  margin-bottom: 10px;
}
.test-result.is-ok .result-title::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: #16a34a; }
.test-result.is-fail .result-title::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: #dc2626; }
.result-message { font-size: 12.5px; line-height: 19px; color: #b91c1c; }
.result-row { display: flex; gap: 10px; margin-top: 8px; font-size: 12.5px; line-height: 19px; }
.result-row-key { flex: 0 0 64px; color: #94a3b8; }
.result-row-val { flex: 1 1 auto; min-width: 0; color: #334155; word-break: break-word; }
.result-row-val.is-reply {
  color: #0f172a;
  background: #f8fafc;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  padding: 8px 10px;
}
.test-stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(112px, 1fr));
  gap: 8px;
  margin-top: 12px;
}
.test-stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #f8fafc;
}
.test-stat-label { font-size: 11px; color: #94a3b8; }
.test-stat-value { font-size: 13px; font-weight: 600; color: #334155; }
.test-stat-value.is-key { color: #4338ca; }
</style>

<style scoped>
/* 用户 2026-09-30：批量添加行（与拉取按钮同风格）。 */
.model-batch-row { display: flex; align-items: center; gap: 10px; margin-top: 8px; flex-wrap: wrap; }
</style>

<style scoped>
/* 用户 2026-09-30：**拉取模型列表区样式补齐**（用户截图反馈"样式不对"）——
   此前这些样式在我那次"删自己那段 style"的事故里一起丢失，表现为：
   ①「拉取模型列表」按钮退化成**纯文字**（无边框无底色）；②多选胶囊**紧贴成一串**（无 gap）。
   本块自包含、不依赖其它块。 */
.model-fetch-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 8px;
}
.model-fetch-row :deep(.ant-btn) {
  border: 1px solid #d9d9d9;
  background: #fff;
}
.model-fetch-row :deep(.ant-btn:hover) {
  border-color: #4f46e5;
  color: #4338ca;
}
.model-fetch-hint { font-size: 12px; color: #94a3b8; }
.model-fetch-error { font-size: 12px; color: #b45309; }
.model-fetch-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.model-fetch-chip {
  padding: 3px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
  cursor: pointer;
  transition: border-color .14s ease, color .14s ease, background-color .14s ease;
}
.model-fetch-chip:hover { border-color: #c7d2fe; color: #4338ca; }
.model-fetch-chip.active { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; font-weight: 600; }
</style>

<style scoped>
/* 用户 2026-09-30：**供应商列表 hover 改为轻量方案**。
   原实现是"整行加投影 + 图标底色变深"(`box-shadow: 0 3px 10px …`) —— 688px 宽的整行挂投影视觉很重、像浮起来，
   与系统其它列表的悬停口径不一致。现在统一为：浅底 + 描边微加深，不加投影、不做位移。 */
.provider-row.connection-row:hover {
  background: #f8fafc;
  border-color: #c7d2fe;
  box-shadow: none;
}
.provider-row.connection-row:hover .provider-icon { background: #eef2ff; }
</style>
